import asyncio
import json
import logging
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from test_engine import rig, stub, turn  # noqa: F401
from voicebridge import agents, approvals
from voicebridge.approvals import AdminServer, Approvals

HELPER = str(Path(__file__).parent.parent / "scripts" / "voicemode-admin")
FAKE_SUDO = r"""#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
if "-k" not in args: sys.exit("would remember the password")
if sys.stdin.readline() != "right\n": sys.exit(1)
if "-v" in args: sys.exit(0)
os.execvp(args[args.index("--") + 1], args[args.index("--") + 1:])
"""


async def until(check):
    async with asyncio.timeout(5):
        while not check():
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("allow", [True, False])
def test_claude_waits_for_the_answer(rig, monkeypatch, allow):  # noqa: F811
    monkeypatch.setenv("FAKE_AGENT", "asks")
    rig.config.update({"claude_permission": "ask"})

    async def run():
        task = asyncio.create_task(turn(rig.engine))
        await until(lambda: rig.engine.approvals.pending)
        question = rig.engine.snapshot()["approval"]
        rig.engine.approvals.answer(question["id"] - 1, True)  # A late answer to something else.
        await asyncio.sleep(0.05)
        assert rig.engine.approvals.pending
        rig.engine.approvals.answer(question["id"], allow)
        await task
        return question

    question = asyncio.run(run())
    assert rig.engine.error == "" and rig.engine.approvals.pending is None
    assert question["detail"] == "rm -r old\\u202e" and not question["password"]
    assert rig.engine.history[1]["text"].startswith(f"I was told {'allow' if allow else 'deny'} for r1")
    assert rig.stub.spoken[0] == "Claude wants to run something. Is that OK?"
    assert rig.calls()[0]["prompt"] == "run the tests"


def test_interrupting_takes_the_question_down(rig, monkeypatch):  # noqa: F811
    monkeypatch.setenv("FAKE_AGENT", "asks")
    rig.config.update({"claude_permission": "ask"})

    async def run():
        await rig.engine.start(hands_free=False)
        await until(lambda: rig.engine.approvals.pending)
        assert rig.engine.admin_asker() == "Claude"
        await rig.engine.cancel()

    asyncio.run(run())
    assert rig.engine.approvals.pending is None and rig.engine.admin_asker() is None
    assert rig.events[-1][1][0]["approval"] is None


def test_prompts_match_the_access_level():
    for agent in agents.AGENTS.values():
        for level in agent.PERMISSIONS:
            sent = " ".join(agent.command(level, "s", "")) + str(agent.environment(level))
            assert "two at most" in sent
            assert ("voicemode-admin" in sent) == (level in agents.ADMIN_LEVELS)
    claude = agents.AGENTS["claude"].command("read", "s", "")
    assert claude[claude.index("--system-prompt-snapshot") + 1] == "off"
    assert claude[claude.index("--permission-prompts") + 1] == "none"


def test_only_a_plain_helper_call_skips_the_first_question():
    call = f"python3 {agents.shlex.quote(agents.ADMIN_HELPER)}"
    assert agents.is_admin_request(f"{call} pacman -S 'some thing'")
    for bad in (f"{call} ls; rm x", f"{call} ls > x", f"{call} $(rm x)", f"{call} `rm x`", f"{call} ls\nrm x",
                f"{call} ls & rm x", f"X=1 {call} ls", "python3 other.py", f"{call} 'ls", "sudo ls"):
        assert not agents.is_admin_request(bad)


def test_queued_questions_end_with_the_turn():
    async def run():
        seen = []

        async def notify():
            seen.append(a.pending and a.pending["title"])

        a = Approvals(notify)
        asks = [asyncio.create_task(a.ask(t, "")) for t in ("one", "two")]
        await until(lambda: a.pending)
        a.refuse()
        assert await asyncio.gather(*asks) == [None, None]
        assert seen == ["one", None]

    asyncio.run(run())


def test_no_answer_means_no(monkeypatch):
    monkeypatch.setattr(approvals, "ANSWER_SECONDS", 0.05)
    assert asyncio.run(Approvals(lambda: asyncio.sleep(0)).ask("t", "d")) is None


def admin(monkeypatch, tmp_path, argv, answers, asker="Claude", passwd="P", kill=False):
    """Run the real helper against the server. Returns (exit code, output, questions asked)."""
    sudo, state = tmp_path / "sudo", tmp_path / "passwd"
    sudo.write_text(FAKE_SUDO.replace("/usr/bin/env python3", sys.executable))
    state.write_text(f"#!/bin/sh\necho deck {passwd}\n")
    sudo.chmod(0o755), state.chmod(0o755)
    monkeypatch.setattr(approvals, "SUDO", str(sudo))
    monkeypatch.setattr(approvals, "PASSWD", str(state))
    questions = []

    async def run():
        async def notify():
            if a.pending:
                questions.append(a.pending)
                if answers:
                    allow, password = answers.pop(0)
                    asyncio.get_running_loop().call_soon(a.answer, a.pending["id"], allow, password)

        a = Approvals(notify)
        with tempfile.TemporaryDirectory(dir="/tmp") as folder:  # Socket paths must be short.
            path = os.path.join(folder, "decky-voicemode.sock")
            server = AdminServer(path, a, lambda: asker, logging.getLogger("test"))
            await server.start()
            assert os.stat(path).st_mode & 0o077 == 0
            proc = await asyncio.create_subprocess_exec(
                sys.executable, HELPER, *argv, env={**os.environ, "XDG_RUNTIME_DIR": folder}, cwd=tmp_path,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            if kill:
                await until(lambda: a.pending)
                proc.kill()
                await until(lambda: not a.pending)
            out, _ = await asyncio.wait_for(proc.communicate(), 5)
            await server.close()
            assert not os.path.exists(path)
            return proc.returncode, out.decode()

    code, out = asyncio.run(run())
    return code, out, questions


def test_admin_command_runs_once_approved(monkeypatch, tmp_path):
    script = "import os,sys; print(os.getcwd(), repr(sys.stdin.read()), sys.argv[1]); sys.exit(7)"
    code, out, asked = admin(monkeypatch, tmp_path, [sys.executable, "-c", script, "a b; $x"], [(True, "right")])
    assert code == 7
    # Its stdin is empty, so it cannot read the password.
    assert out == f"{os.path.realpath(tmp_path)} '' a b; $x\n"
    assert asked[0]["title"] == "Claude wants to run this as admin" and asked[0]["password"]
    assert asked[0]["detail"].endswith("'a b; $x'")


@pytest.mark.parametrize("answers,options,expected,count", [
    ([(False, "")], {}, "did not allow", 1),
    ([(True, "bad"), (True, "bad"), (True, "right")], {}, "password was wrong", 2),
    ([], {"asker": None}, "not allowed at this access level", 0),
    ([], {"passwd": "NP"}, "has no password", 0),
])
def test_admin_command_is_refused(monkeypatch, tmp_path, answers, options, expected, count):
    code, out, asked = admin(monkeypatch, tmp_path, ["touch", "made"], answers, **options)
    assert code == 1 and expected in out and len(asked) == count
    assert not (tmp_path / "made").exists()


def test_mistyped_password_can_be_corrected(monkeypatch, tmp_path):
    code, out, asked = admin(monkeypatch, tmp_path, ["echo", "hi"], [(True, "bad"), (True, "right")])
    assert (code, out) == (0, "hi\n") and asked[1]["problem"]


def test_question_goes_away_with_the_agent(monkeypatch, tmp_path):
    _, _, asked = admin(monkeypatch, tmp_path, ["touch", "made"], [], kill=True)
    assert len(asked) == 1 and not (tmp_path / "made").exists()


def test_oversized_request_is_refused(monkeypatch, tmp_path):
    code, out, asked = admin(monkeypatch, tmp_path, ["echo", "x" * 20000], [])
    assert code == 1 and not asked


def test_helper_explains_when_the_plugin_is_not_running(tmp_path):
    done = subprocess.run([sys.executable, HELPER, "ls"], env={**os.environ, "XDG_RUNTIME_DIR": str(tmp_path)},
                          capture_output=True, text=True)
    assert done.returncode == 1 and "not running" in done.stderr
