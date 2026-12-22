import asyncio
import time

import pytest

from voicebridge import agents, setup


def make(tmp_path, monkeypatch, script, expected=1000):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "go.sh").write_text(script)
    grow = tmp_path / "grow"
    grow.mkdir()
    monkeypatch.setenv("GROW", str(grow))
    monkeypatch.setattr(setup, "STEPS", {"speech": (["go.sh", "arg"], [str(grow)], expected)})
    seen = []

    async def notify(state):
        seen.append(dict(state))

    return setup.Setup(str(tmp_path / "scripts"), notify), seen


def test_install_reports_progress_and_finishes(tmp_path, monkeypatch):
    s, seen = make(tmp_path, monkeypatch, 'echo "got $1"; head -c 500 /dev/zero > "$GROW/f"; sleep 2.5')

    async def run():
        s.install("speech")
        await asyncio.sleep(0)
        with pytest.raises(ValueError, match="already running"):
            s.install("speech")
        await asyncio.wait_for(s._task, 10)

    asyncio.run(run())
    assert any(x["message"] == "got arg" for x in seen) and any(x["percent"] == 50 for x in seen)
    assert seen[-1]["step"] == "" and seen[-1]["error"] == ""


def test_install_failure_shows_the_reason(tmp_path, monkeypatch):
    s, seen = make(tmp_path, monkeypatch, "echo Checksum mismatch >&2; exit 1")

    async def run():
        s.install("speech")
        await s._task

    asyncio.run(run())
    assert "Checksum mismatch" in seen[-1]["error"] and not s.busy


def test_cancel_stops_everything_the_script_started(tmp_path, monkeypatch):
    s, seen = make(tmp_path, monkeypatch, '(sleep 1.5; touch "$GROW/leaked") & echo up; wait')

    async def run():
        s.install("speech")
        while not any(x["message"] == "up" for x in seen):
            await asyncio.sleep(0.02)
        start = time.monotonic()
        await s.cancel()
        assert time.monotonic() - start < 1
        await asyncio.sleep(1.7)

    asyncio.run(run())
    assert not (tmp_path / "grow" / "leaked").exists() and seen[-1]["step"] == ""


def test_unknown_step_is_refused(tmp_path, monkeypatch):
    s, _ = make(tmp_path, monkeypatch, "")
    with pytest.raises(ValueError):
        s.install("../../evil")


def test_codex_sign_in_shows_the_link_and_code(tmp_path, monkeypatch):
    s, seen = make(tmp_path, monkeypatch, "")
    fake = tmp_path / "codex"
    # Copied from codex 0.179.0, colours included.
    fake.write_text(r"""#!/bin/sh
printf '1. Open this link in your browser\n   \033[94mhttps://auth.openai.com/codex/device\033[0m\n\n'
printf '2. Enter this one-time code \033[90m(expires in 15 minutes)\033[0m\n   \033[94mAB12-CD345\033[0m\n'
""")
    fake.chmod(0o755)
    monkeypatch.setattr(agents.Agent, "binary", lambda self: str(fake))

    async def run():
        s.sign_in_codex()
        await s._task

    asyncio.run(run())
    assert any(x["url"] == "https://auth.openai.com/codex/device" and x["code"] == "AB12-CD345" for x in seen)
    assert seen[-1]["code"] == "" and seen[-1]["error"] == ""


def test_every_step_uses_a_packaged_script():
    root = __import__("pathlib").Path(__file__).resolve().parent.parent
    package = (root / "scripts" / "package.sh").read_text()
    for (script, *_), _, _ in setup.STEPS.values():
        assert (root / "scripts" / script).exists() and f"scripts/{script}" in package
