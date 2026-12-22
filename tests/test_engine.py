import asyncio
import fnmatch
import json
import logging
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import main
from voicebridge import agents, audio, speech
from voicebridge.config import Config
from voicebridge.engine import Engine

FAKE = str(Path(__file__).with_name("fake_agent.py"))
NOISE = b"\x00\x10" * audio.RECORD_RATE


class SpeechStub:
    def __init__(self):
        self.text = "run the tests"
        self.spoken = []
        self.headers = []
        self.status = 200
        stub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                stub.headers.append(dict(self.headers))
                if self.path.endswith("/speech"):
                    stub.spoken.append(json.loads(body)["input"])
                    data = b"\x00\x00" * 100
                else:
                    assert b"RIFF" in body
                    data = json.dumps({"text": stub.text}).encode()
                self.send_response(stub.status)
                if stub.status == 302:
                    self.send_header("Location", "http://127.0.0.1:1/steal")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()


@pytest.fixture
def stub():
    s = SpeechStub()
    yield s
    s.server.shutdown()
    s.server.server_close()


@pytest.fixture
def rig(tmp_path, monkeypatch, stub):
    log = tmp_path / "agent.log"
    log.touch()
    monkeypatch.setenv("FAKE_AGENT_LOG", str(log))
    monkeypatch.setattr(agents.Agent, "binary", lambda self: FAKE)
    monkeypatch.setattr(audio.Recorder, "record", lambda self, *a: asyncio.sleep(0, NOISE))
    played = []

    async def play(pcm, command=None):
        played.append(pcm)

    monkeypatch.setattr(audio, "play", play)
    config = Config(str(tmp_path / "settings.json"))
    config.update({"stt_provider": "lan", "tts_provider": "lan", "stt_lan_url": stub.url, "tts_lan_url": stub.url,
                   "cwd": str(tmp_path)})
    events = []

    async def emit(name, *args):
        events.append((name, args))

    class Rig:
        pass

    r = Rig()
    r.config, r.events, r.stub, r.tmp, r.played = config, events, stub, tmp_path, played
    r.engine = Engine(config, emit, logging.getLogger("test"))
    r.calls = lambda: [json.loads(line) for line in log.read_text().splitlines()]
    r.phases = lambda: [a[0]["phase"] for n, a in events if n == "voicemode_state"]
    return r


async def turn(engine):
    await engine.start(hands_free=False)
    await asyncio.wait_for(asyncio.shield(engine._task), 10)


def test_full_turn_then_resume(rig):
    async def run():
        await turn(rig.engine)
        await turn(rig.engine)

    asyncio.run(run())
    assert rig.engine.error == ""
    first, second = rig.calls()
    assert first["prompt"] == "run the tests" and "--resume" not in first["args"]
    assert "run the tests" not in first["args"]
    assert Path(first["cwd"]).resolve() == rig.tmp.resolve()
    assert second["args"][second["args"].index("--resume") + 1] == "sess-1"
    assert first["args"][first["args"].index("--permission-mode") + 1] == "manual"
    assert rig.stub.spoken[0].startswith("The build passed") and "Nothing else" in rig.stub.spoken[-1]
    assert [h["role"] for h in rig.engine.history] == ["user", "assistant"] * 2
    seen = list(dict.fromkeys(rig.phases()))
    assert seen == ["recording", "transcribing", "thinking", "speaking", "idle"]
    assert rig.engine.phase == "idle"


def test_missing_session_starts_fresh(rig, monkeypatch):
    monkeypatch.setenv("FAKE_AGENT", "gone")
    rig.config.set_session("claude", rig.config.cwd, "old")
    asyncio.run(turn(rig.engine))
    assert rig.engine.error == "" and len(rig.calls()) == 2
    assert rig.config.session("claude") == "sess-1"


def test_signed_out_is_explained(rig, monkeypatch):
    monkeypatch.setenv("FAKE_AGENT", "login")
    asyncio.run(turn(rig.engine))
    assert rig.engine.error == agents.Claude.sign_in and rig.engine.phase == "idle"


RESUME = {"codex": ["resume", "sess-1", "-"], "opencode": ["--session", "sess-1"]}


@pytest.mark.parametrize("name", ["codex", "opencode"])
def test_other_agents_talk_and_resume(rig, name):
    rig.config.update({"target": name, f"{name}_model": "some/model", "claude_permission": "full"})
    rig.config.set_session("claude", rig.config.cwd, "claude-session")

    async def run():
        await turn(rig.engine)
        await turn(rig.engine)

    asyncio.run(run())
    assert rig.engine.error == ""
    first, second = rig.calls()
    assert first["prompt"] == "run the tests" and "claude-session" not in first["args"]
    assert first["args"][first["args"].index("--model") + 1] == "some/model"
    assert "--dangerously-bypass-approvals-and-sandbox" not in first["args"]
    if name == "opencode":
        rules = json.loads(first["config"])["agents"]["voicemode"]["permissions"]
        assert rules[0] == {"action": "*", "resource": "*", "effect": "deny"}
    assert second["args"][-len(RESUME[name]):] == RESUME[name]
    assert rig.config.session("claude") == "claude-session"
    reply = rig.engine.history[1]
    assert reply["name"] == agents.AGENTS[name].label and reply["text"].startswith("The build passed")
    assert "check first" not in " ".join(rig.stub.spoken)


@pytest.mark.parametrize("name,mode,expected", [
    ("codex", "login", "codex login --device-auth"),
    ("codex", "badmodel", "'x' model is not supported"),
    ("opencode", "badmodel", "Model unavailable: x"),
])
def test_other_agents_explain_failures(rig, monkeypatch, name, mode, expected):
    monkeypatch.setenv("FAKE_AGENT", mode)
    rig.config.update({"target": name})
    asyncio.run(turn(rig.engine))
    assert expected in rig.engine.error


def test_codex_missing_session_starts_fresh(rig, monkeypatch):
    monkeypatch.setenv("FAKE_AGENT", "gone")
    rig.config.update({"target": "codex"})
    rig.config.set_session("codex", rig.config.cwd, "old")
    asyncio.run(turn(rig.engine))
    assert rig.engine.error == "" and rig.config.session("codex") == "sess-1"


def test_permission_levels():
    codex, opencode = agents.AGENTS["codex"], agents.AGENTS["opencode"]
    bypass = "--dangerously-bypass-approvals-and-sandbox"
    for level, sandbox in (("read", "read-only"), ("edit", "workspace-write")):
        args = codex.command(level, None, "")
        assert args[args.index("--sandbox") + 1] == sandbox
        assert bypass not in args and "--ignore-user-config" in args and 'approval_policy="never"' in args
    assert bypass in codex.command("full", None, "")

    def allowed(level, action, resource="x"):
        config = json.loads(opencode.environment(level)["OPENCODE_CONFIG_CONTENT"])
        effect = "allow"  # OpenCode's own default.
        for rule in config["agents"]["voicemode"]["permissions"]:
            if rule["action"] in ("*", action) and fnmatch.fnmatch(resource, rule["resource"]):
                effect = rule["effect"]
        return effect == "allow"

    assert allowed("read", "read") and not allowed("read", "read", "a/.env")
    for action in ("edit", "shell", "webfetch", "external_directory", "subagent", "gmail_send"):
        assert not allowed("read", action) and allowed("full", action)
    assert allowed("edit", "edit") and not allowed("edit", "shell")
    assert {"--standalone", "--agent"} <= set(opencode.command("read", None, ""))


def test_model_lists(monkeypatch):
    replies = {
        "debug": json.dumps({"models": [{"slug": "a", "display_name": "A", "visibility": "list"},
                                        {"slug": "b", "visibility": "hide"}]}),
        "models": "opencode/free-one\nlmstudio/meta/x\nsome notice here\n",
    }

    async def run(args, timeout):
        return 0, replies[args[1]]

    monkeypatch.setattr(agents, "_run", run)
    monkeypatch.setattr(agents.Agent, "binary", lambda self: "x")

    async def go():
        assert await agents.AGENTS["codex"].models() == [{"id": "a", "label": "A"}]
        assert [m["id"] for m in await agents.AGENTS["opencode"].models()] == ["opencode/free-one", "lmstudio/meta/x"]
        replies["debug"] = "oops"
        with pytest.raises(agents.AgentError):
            await agents.AGENTS["codex"].models()

    asyncio.run(go())


def test_speech_lists(monkeypatch):
    replies = {}
    monkeypatch.setattr(speech, "_request", lambda url, *a: json.dumps(replies[url.split("/v1")[1]]))
    end = {"url": "http://x/v1", "key": ""}

    async def go():
        replies["/models"] = {"data": [{"id": "gpt-9"}, {"id": "whisper-1"}, {"id": "tts-1"}]}
        assert await speech.list_models(end, "stt") == ["whisper-1"]
        assert await speech.list_models(end, "tts") == ["tts-1"]
        replies["/models"] = {"data": [{"id": "mystery"}]}
        assert await speech.list_models(end, "stt") == ["mystery"]
        replies["/audio/voices"] = {"voices": ["b", {"id": "a"}, {"name": "c"}]}
        assert await speech.list_voices(end) == ["a", "b", "c"]
        replies["/audio/voices"] = {"error": 1}
        assert await speech.list_voices(end) == speech.OPENAI_VOICES

    asyncio.run(go())


def test_cancel_kills_claude_quickly(rig, monkeypatch):
    monkeypatch.setenv("FAKE_AGENT", "slow")

    async def run():
        await rig.engine.start(hands_free=False)
        while not rig.engine.history or rig.engine.history[-1]["role"] != "assistant":
            await asyncio.sleep(0.02)
        start = time.monotonic()
        await rig.engine.cancel()
        assert time.monotonic() - start < 2
        assert not rig.engine.busy and rig.engine.phase == "idle"

    asyncio.run(asyncio.wait_for(run(), 10))


def test_speech_failure_does_not_hang(rig):
    rig.stub.status = 500
    asyncio.run(turn(rig.engine))
    assert "500" in rig.engine.error and rig.calls() == []


def test_tts_failure_is_reported(rig, monkeypatch):
    async def broken(*a):
        raise speech.SpeechError("no voice")

    monkeypatch.setattr(speech, "synthesize", broken)
    asyncio.run(turn(rig.engine))
    assert rig.engine.error == "no voice"
    assert rig.engine.history[-1]["text"].startswith("The build passed")


def test_dictation_does_not_call_claude(rig):
    rig.config.update({"target": "dictation"})
    asyncio.run(turn(rig.engine))
    assert ("voicemode_dictate", ("run the tests",)) in rig.events and rig.calls() == []


def test_orca_refuses_the_screen_reader_and_sends_literal_text(rig, tmp_path):
    rig.config.update({"target": "orca", "orca_cli": "/usr/bin/orca", "orca_terminal": "t1"})
    asyncio.run(turn(rig.engine))
    assert "screen reader" in rig.engine.error
    cli = tmp_path / "orca"
    cli.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > {tmp_path}/args\n')
    cli.chmod(0o755)
    rig.stub.text = "--help me; $(id)"
    rig.config.update({"orca_cli": str(cli)})
    asyncio.run(turn(rig.engine))
    assert rig.engine.error == ""
    assert "--text=--help me; $(id)" in (tmp_path / "args").read_text().splitlines()


def test_silence_is_not_transcribed(rig, monkeypatch):
    monkeypatch.setattr(audio.Recorder, "record", lambda self, *a: asyncio.sleep(0, bytes(64000)))
    asyncio.run(turn(rig.engine))
    assert "didn't hear" in rig.engine.error and rig.stub.headers == []


def test_accidental_tap_is_ignored(rig, monkeypatch):
    monkeypatch.setattr(audio.Recorder, "record", lambda self, *a: asyncio.sleep(0, NOISE[:3200]))
    asyncio.run(turn(rig.engine))
    assert rig.engine.error == "" and rig.stub.headers == []


def test_redirects_are_refused(stub):
    stub.status = 302
    with pytest.raises(speech.SpeechError, match="302"):
        asyncio.run(speech.synthesize({"url": stub.url, "key": "k", "model": "m", "voice": "v"}, "hi"))
    assert stub.headers[0]["Authorization"] == "Bearer k"


def test_recorder_stops_keeps_audio_and_reports_failure():
    source = [sys.executable, "-c",
              "import sys,time\nwhile 1: sys.stdout.buffer.write(b'\\1\\0'*1600); sys.stdout.flush(); time.sleep(.02)"]

    async def run():
        r = audio.Recorder(source)
        task = asyncio.create_task(r.record(60))
        await asyncio.sleep(0.5)
        r.stop()
        assert len(await asyncio.wait_for(task, 3)) > 3200
        assert len(await audio.Recorder(source).record(0.3)) >= 9600
        with pytest.raises(audio.AudioError, match="boom"):
            await audio.Recorder(["sh", "-c", "echo boom >&2; exit 1"]).record(1)

    asyncio.run(run())


def test_playback_errors_and_cancel():
    async def run():
        await audio.play(b"\0\0", ["cat"])
        with pytest.raises(audio.AudioError, match="nope"):
            await audio.play(b"\0\0", ["sh", "-c", "cat >/dev/null; echo nope >&2; exit 3"])
        task = asyncio.create_task(audio.play(b"\0\0", ["sleep", "20"]))
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 2)

    asyncio.run(run())


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    events = []

    async def emit(name, *args):
        events.append((name, args))

    decky = main.decky
    monkeypatch.setattr(decky, "DECKY_PLUGIN_SETTINGS_DIR", str(tmp_path), raising=False)
    monkeypatch.setattr(decky, "DECKY_PLUGIN_DIR", str(tmp_path), raising=False)
    monkeypatch.setattr(decky, "logger", logging.getLogger("decky"), raising=False)
    monkeypatch.setattr(decky, "emit", emit, raising=False)
    p = main.Plugin()
    p.events = events
    return p


def test_plugin_hold_and_learn(plugin, monkeypatch):
    async def run():
        await plugin._main()
        log = []

        async def start(hands_free):
            log.append(("start", hands_free))

        monkeypatch.setattr(plugin.engine, "start", start)
        monkeypatch.setattr(plugin.engine, "stop", lambda: log.append("stop"))
        await plugin.set_config({"combo_source": "steam"})
        for name, down in (("L4", True), ("R4", True), ("R4", False), ("L4", False)):
            await plugin.steam_button(name, down)
            await asyncio.sleep(0.01)
        assert log == [("start", False), "stop"]

        await plugin.learn_combo()
        for name, down in (("L1", True), ("R1", True), ("L1", False), ("R1", False)):
            await plugin.steam_button(name, down)
        await asyncio.sleep(0.01)
        assert plugin.events[-1] == ("voicemode_learned", (["L1", "R1"], ""))

        await plugin.learn_combo()
        await plugin.steam_button("A", True)
        await plugin.steam_button("A", False)
        await asyncio.sleep(0.01)
        assert plugin.events[-1][1][0] == ["L1", "R1"] and plugin.events[-1][1][1]
        await plugin._unload()

    asyncio.run(run())


def test_plugin_quick_tap_does_not_leave_recording_on(plugin, monkeypatch):
    async def run():
        await plugin._main()
        stops = []

        async def slow_start(hands_free):
            await asyncio.sleep(0.05)
            stops.clear()

        monkeypatch.setattr(plugin.engine, "start", slow_start)
        monkeypatch.setattr(plugin.engine, "stop", lambda: stops.append(1))
        plugin.matcher.update(frozenset({"L4", "R4"}))
        plugin.matcher.update(frozenset())
        await asyncio.sleep(0.1)
        assert stops == [1]
        await plugin._unload()

    asyncio.run(run())
