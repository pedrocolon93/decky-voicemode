import http.client
import json
import threading

import pytest

import speech_server as srv
from voicebridge import speech


class FakeSpeech:
    def transcribe(self, audio, model):
        return f"{model}:{audio.decode('latin1')}"

    def synthesize(self, text, voice, speed=1.0):
        if voice == "bad":
            raise srv.BadRequest("Unknown voice: bad")
        return b"\x01\x02" * 10


@pytest.fixture
def server():
    s = srv.make_server(FakeSpeech(), "127.0.0.1", 0)
    threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    yield s.server_port
    s.shutdown()
    s.server_close()


def request(port, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request(method, path, body, headers or {})
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data


def test_multipart_keeps_binary_audio_intact():
    wav = bytes(range(256)) + b"\r\n--\r\n\n\r"
    body, content_type = speech._multipart({"model": "small.en"}, wav)
    assert srv.parse_multipart(content_type, body) == {"model": b"small.en", "file": wav}


def test_endpoints(server):
    assert request(server, "GET", "/health")[0] == 200
    assert request(server, "GET", "/nope")[0] == 404
    assert "whisper-1" in request(server, "GET", "/v1/models")[1].decode()
    body, content_type = speech._multipart({"model": "small.en"}, b"abc")
    status, data = request(server, "POST", "/v1/audio/transcriptions", body, {"Content-Type": content_type})
    assert status == 200 and json.loads(data) == {"text": "small.en:abc"}
    ask = lambda **k: request(server, "POST", "/v1/audio/speech", json.dumps(k))
    assert ask(input="hi", response_format="pcm") == (200, b"\x01\x02" * 10)
    assert ask(input="hi", response_format="wav")[1][:4] == b"RIFF"
    assert ask(input="")[0] == 400 and ask(input="hi", voice="bad")[0] == 400
    assert ask(input="hi", response_format="xyz")[0] == 400
    assert request(server, "POST", "/v1/audio/speech", "[]")[0] == 400
    assert request(server, "POST", "/v1/audio/speech", '{"input":"hi"}', {"Origin": "http://evil"})[0] == 403


def test_lazy_model_unloads_and_reloads():
    loads = []
    lazy = srv.Lazy("x", lambda: loads.append(1) or "model")
    assert lazy.use(lambda m: m) == "model" and lazy.use(lambda m: m) == "model"
    assert len(loads) == 1
    assert not lazy.unload_if_idle(60) and lazy.unload_if_idle(0) and not lazy.unload_if_idle(0)
    lazy.use(lambda m: m)
    assert len(loads) == 2


def test_plugin_and_server_offer_the_same_voices():
    assert [v["id"] for v in speech.local_voices()] == [srv.PIPER_VOICE, *srv.KOKORO_VOICES]
    labels = [v["label"] for v in speech.local_voices()]
    assert "Emma (British woman)" in labels and len(set(labels)) == len(labels)
