import asyncio
import json
import logging
import os
import stat

import pytest

from voicebridge import audio, env
from voicebridge.buttons import ComboMatcher, DeckController, decode_report, find_deck_devices, valid_combo
from voicebridge.config import Config
from voicebridge.text import Speakable, clean


def report(*bits):
    return b"\x01\x00\x09\x40" + bytes(4) + sum(1 << b for b in bits).to_bytes(8, "little") + bytes(48)


def test_decode_report():
    assert decode_report(report(41, 42)) == {"L4", "R4"}
    # Captured from a Deck: only the left stick's touch sensor, which is not a button.
    assert decode_report(b"\x01\x00\x09\x40" + bytes(4) + bytes.fromhex("0000000000400000")) == set()
    assert decode_report(b"\x01\x00\x04\x40" + bytes(60)) is None
    assert decode_report(b"\x01") is None


def test_valid_combo():
    assert valid_combo(["L4"]) and valid_combo(["L1", "R1"])
    assert not valid_combo(["A"]) and not valid_combo([]) and not valid_combo(["L4", "Nope"])


def test_combo_presses_once_and_releases_when_any_button_lifts():
    events = []
    m = ComboMatcher(lambda: events.append("down"), lambda: events.append("up"))
    m.set_combo(["L4", "R4"])
    for pressed in ({"L4"}, {"L4", "R4"}, {"L4", "R4", "A"}, {"R4"}, set()):
        m.update(frozenset(pressed))
    assert events == ["down", "up"]


def test_empty_combo_never_fires():
    m = ComboMatcher(lambda: pytest.fail("fired"), lambda: None)
    m.set_combo([])
    m.update(frozenset({"A"}))


def test_learning_collects_buttons_without_triggering():
    learned = []
    m = ComboMatcher(lambda: pytest.fail("fired"), lambda: None)
    m.set_combo(["L4"])
    m.learn(learned.append)
    for pressed in (set(), {"L4"}, {"L4", "L1"}, {"L1"}, set()):
        m.update(frozenset(pressed))
    assert learned == [["L4", "L1"]]


def test_find_deck_devices(tmp_path):
    for name, hid in (("hidraw0", "0003:000028DE:00001205"), ("hidraw1", "0018:00002808:00001015")):
        (tmp_path / name / "device").mkdir(parents=True)
        (tmp_path / name / "device" / "uevent").write_text(f"HID_ID={hid}\n")
    assert find_deck_devices(str(tmp_path)) == ["/dev/hidraw0"]


def test_controller_reads_and_survives_disconnect():
    reader, writer = os.pipe()
    seen = []

    async def run():
        controller = DeckController(seen.append, logging.getLogger(), lambda: [f"/dev/fd/{reader}"])
        controller.start()
        await asyncio.sleep(0.05)
        os.close(reader)
        for data in (report(41), report(41), report()):
            os.write(writer, data)
            await asyncio.sleep(0.05)
        os.close(writer)
        await asyncio.sleep(0.05)
        assert not controller.connected
        controller.stop()

    asyncio.run(run())
    assert seen == [{"L4"}, set(), set()]


def test_config_round_trip_and_permissions(tmp_path):
    path = str(tmp_path / "s" / "settings.json")
    c = Config(path)
    assert c.load() == []
    c.update({"cloud_api_key": "sk-secret", "combo": ["R1", "L1"], "tts_lan_url": "http://10.0.0.2:8880/v1/"})
    c.set_session("codex", "/x", "abc")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    again = Config(path)
    assert again.load() == []
    assert again["combo"] == ["L1", "R1"] and again["tts_lan_url"] == "http://10.0.0.2:8880/v1"
    assert again.sessions == {"codex:/x": "abc"}
    assert "sk-secret" not in json.dumps(again.public()) and again.public()["has_api_key"]


@pytest.mark.parametrize("patch", [
    {"nope": 1}, {"codex_permission": "root"}, {"combo": ["A"]}, {"speak": "yes"}, {"silence_seconds": 99},
    {"stt_lan_url": "10.0.0.2"}, {"stt_cloud_url": "http://api.example.com/v1"}, {"max_seconds": True},
])
def test_config_rejects_bad_values_without_changing_anything(tmp_path, patch):
    c = Config(str(tmp_path / "s.json"))
    before = dict(c.values)
    with pytest.raises(ValueError):
        c.update({"speak": False, **patch})
    assert c.values == before


@pytest.mark.parametrize("content", ["{", "[]", '{"settings": 3}', '{"settings": {"permission": "root"}}'])
def test_config_survives_a_damaged_file(tmp_path, content):
    path = tmp_path / "s.json"
    path.write_text(content)
    c = Config(str(path))
    assert c.load()
    assert c["claude_permission"] == "read"


def test_config_from_the_first_version_is_kept(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"settings": {"model": "opus", "permission": "full", "cwd": "/x"}, "sessions": {"/x": "abc"}}))
    c = Config(str(path))
    assert c.load() == [] and c["claude_model"] == "opus"
    # Full access given to Claude must not reach agents added later.
    assert [c[f"{a}_permission"] for a in ("claude", "codex", "opencode")] == ["full", "read", "read"]
    assert c.sessions == {"claude:/x": "abc"}


def test_api_key_only_goes_to_the_cloud(tmp_path):
    c = Config(str(tmp_path / "s.json"))
    c.update({"cloud_api_key": "k", "stt_provider": "lan", "stt_lan_url": "http://h:1/v1", "tts_provider": "cloud"})
    assert c.stt()["key"] == "" and c.tts()["key"] == "k"
    c.update({"stt_lan_url": ""})
    with pytest.raises(ValueError):
        c.stt()


def test_child_env_undoes_pyinstaller(monkeypatch):
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/_MEIx")
    monkeypatch.setenv("PYTHONHOME", "/tmp/_MEIx")
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)
    e = env.child_env()
    assert "LD_LIBRARY_PATH" not in e and "PYTHONHOME" not in e
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/mine")
    assert env.child_env()["LD_LIBRARY_PATH"] == "/mine"


@pytest.mark.parametrize("raw,spoken", [
    ("## The **bold** plan", "The bold plan"),
    ("- see [the docs](https://x.y/z) or https://a.b", "see the docs or a link"),
    ("run `foo_bar_baz` in my_dir", "run foo_bar_baz in my_dir"),
    ("|---|:--|", ""),
    ("2 * 3 is *six*", "2 3 is six"),
])
def test_clean(raw, spoken):
    assert clean(raw) == spoken


def test_speakable_streams_sentences_and_skips_code():
    s = Speakable()
    text = ("The first sentence is long enough to be spoken. The second one follows it.\n\n"
            "```python\nprint('never. spoken. aloud.')\n```\nDone")
    early = s.feed(text[:60])
    assert early == ["The first sentence is long enough to be spoken."]
    out = list(early)
    for ch in text[60:]:
        out += s.feed(ch)
    out += s.flush()
    spoken = " ".join(out)
    assert "print" not in spoken and "code on screen" in spoken
    assert spoken.endswith("Done.") and "The second one follows it." in spoken


def test_speakable_splits_huge_text():
    s = Speakable()
    out = s.feed("word " * 500 + "\n") + s.flush()
    assert max(map(len, out)) <= 600 and " ".join(out).count("word") == 500


def test_silence_detector():
    def run(levels, silence=0.5):
        d = audio.SilenceDetector(silence)
        for i, level in enumerate(levels):
            if d.feed(level):
                return i, d.heard_speech
        return None, d.heard_speech

    quiet, talk = [100.0], [3000.0]
    end, heard = run(quiet * 10 + talk * 10 + quiet * 20)
    assert heard and end == 24
    assert run(quiet * 10 + talk * 10 + quiet * 3 + talk * 10)[0] is None
    end, heard = run(quiet * 200)
    assert not heard and end in (79, 80)  # Eight seconds, give or take rounding.
    # Steady loud background noise is not speech.
    assert run([1500.0] * 200)[1] is False


def test_rms_and_tone():
    assert audio.rms(b"") == 0 and audio.rms(b"\x00\x10" * 100) == 4096
    assert len(audio.tone((440, 0.1))) == 4800
