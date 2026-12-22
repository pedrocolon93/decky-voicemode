"""Local OpenAI-compatible speech server: faster-whisper for STT, Kokoro and Piper for TTS.

Listens on VoiceMode's default ports so both the plugin and VoiceMode can use it.
Models load on first use and unload after a quiet period, to leave memory for games.
"""
import argparse
import gc
import io
import json
import logging
import os
import re
import subprocess
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

log = logging.getLogger("speech")
RATE = 24000
MAX_BODY = 64 * 1024 * 1024
MAX_TEXT = 5000
WHISPER_MODELS = ("base.en", "small.en")
PIPER_VOICE = "piper_lessac"
KOKORO_VOICES = (
    "af_alloy", "af_aoede", "af_bella", "af_heart", "af_jessica", "af_kore", "af_nicole", "af_nova",
    "af_river", "af_sarah", "af_sky", "am_adam", "am_echo", "am_eric", "am_fenrir", "am_liam", "am_michael",
    "am_onyx", "am_puck", "am_santa", "bf_alice", "bf_emma", "bf_isabella", "bf_lily", "bm_daniel",
    "bm_fable", "bm_george", "bm_lewis",
)
FFMPEG_FORMATS = {
    "mp3": ("mp3", "audio/mpeg"),
    "opus": ("ogg", "audio/ogg"),
    "flac": ("flac", "audio/flac"),
    "aac": ("adts", "audio/aac"),
}


class BadRequest(Exception):
    pass


def parse_multipart(content_type: str, body: bytes) -> dict[str, bytes]:
    match = re.search(r'boundary="?([^";]+)"?', content_type or "")
    if not match:
        raise BadRequest("Expected multipart form data")
    fields = {}
    for part in (b"\r\n" + body).split(b"\r\n--" + match.group(1).encode())[1:]:
        if part.startswith(b"--"):
            break
        head, sep, value = part.partition(b"\r\n\r\n")
        name = re.search(rb'\bname="?([^";\r\n]+)"?', head)
        if sep and name:
            fields[name.group(1).decode(errors="replace")] = value
    return fields


class Lazy:
    """A model that is loaded on demand and dropped when idle. Calls are serialized."""

    def __init__(self, name, load):
        self.name = name
        self._load = load
        self._model = None
        self._lock = threading.Lock()
        self._used = 0.0

    def use(self, work):
        with self._lock:
            if self._model is None:
                start = time.monotonic()
                self._model = self._load()
                log.info("Loaded %s in %.1fs", self.name, time.monotonic() - start)
            try:
                return work(self._model)
            finally:
                self._used = time.monotonic()

    def unload_if_idle(self, seconds):
        with self._lock:
            if self._model is None or time.monotonic() - self._used < seconds:
                return False
            self._model = None
        log.info("Unloaded %s", self.name)
        return True


class Speech:
    def __init__(self, models_dir, threads):
        self.dir = models_dir
        self.threads = threads
        self.whisper = {m: Lazy(f"whisper {m}", lambda m=m: self._load_whisper(m)) for m in WHISPER_MODELS}
        self.kokoro = Lazy("kokoro", self._load_kokoro)
        self.piper = Lazy("piper", self._load_piper)

    def _path(self, *parts):
        path = os.path.join(self.dir, *parts)
        if not os.path.exists(path):
            raise BadRequest(f"Model not installed: {parts[-1]}. Run install-voice.sh again.")
        return path

    def _load_whisper(self, name):
        from faster_whisper import WhisperModel
        return WhisperModel(self._path(f"whisper-{name}"), device="cpu", compute_type="int8",
                            cpu_threads=self.threads)

    def _load_kokoro(self):
        import onnxruntime
        from kokoro_onnx import Kokoro
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = self.threads
        session = onnxruntime.InferenceSession(self._path("kokoro.onnx"), options,
                                               providers=["CPUExecutionProvider"])
        return Kokoro.from_session(session, self._path("kokoro-voices.bin"))

    def _load_piper(self):
        from piper_tts import PiperVoice
        return PiperVoice.load(self._path("piper-lessac.onnx"))

    def transcribe(self, audio, model):
        model = model if model in WHISPER_MODELS else WHISPER_MODELS[0]

        def work(whisper):
            segments, _ = whisper.transcribe(io.BytesIO(audio), language="en", beam_size=1, vad_filter=True,
                                             condition_on_previous_text=False)
            return " ".join(s.text.strip() for s in segments).strip()

        return self.whisper[model].use(work)

    def synthesize(self, text, voice, speed=1.0):
        import numpy as np
        if voice == PIPER_VOICE:
            from piper_tts import SynthesisConfig

            def work(piper):
                config = SynthesisConfig(length_scale=1 / speed)
                chunks = list(piper.synthesize(text, config))
                return np.concatenate([c.audio_float_array for c in chunks]), chunks[0].sample_rate
            samples, rate = self.piper.use(work)
        elif voice in KOKORO_VOICES:
            lang = "en-gb" if voice.startswith("b") else "en-us"
            samples, rate = self.kokoro.use(lambda k: k.create(text, voice=voice, speed=speed, lang=lang))
        else:
            raise BadRequest(f"Unknown voice: {voice}")
        if rate != RATE:
            count = int(len(samples) * RATE / rate)
            samples = np.interp(np.arange(count) * rate / RATE, np.arange(len(samples)), samples)
        return (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()

    def unload_idle(self, seconds):
        if any([m.unload_if_idle(seconds) for m in (*self.whisper.values(), self.kokoro, self.piper)]):
            gc.collect()


def encode(pcm, fmt):
    if fmt == "pcm":
        return pcm, "audio/pcm"
    if fmt == "wav":
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(pcm)
        return buf.getvalue(), "audio/wav"
    if fmt not in FFMPEG_FORMATS:
        raise BadRequest(f"Unsupported format: {fmt}")
    container, mime = FFMPEG_FORMATS[fmt]
    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "s16le", "-ar", str(RATE), "-ac", "1", "-i", "-", "-f", container, "-"],
        input=pcm, stdout=subprocess.PIPE, check=True, timeout=60)
    return out.stdout, mime


class Handler(BaseHTTPRequestHandler):
    speech: Speech
    protocol_version = "HTTP/1.1"
    timeout = 30

    def log_message(self, *args):
        pass  # Requests are not logged: they contain what the user says.

    def _send(self, code, body, mime="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _fail(self, code, message):
        self.close_connection = True
        self._send(code, {"error": {"message": message, "type": "speech_error"}})

    def do_GET(self):
        if self.path == "/health":
            self._send(200, {"status": "ok"})
        elif self.path == "/v1/models":
            ids = ("whisper-1", *WHISPER_MODELS, "tts-1")
            self._send(200, {"object": "list", "data": [
                {"id": i, "object": "model", "created": 0, "owned_by": "local"} for i in ids]})
        elif self.path == "/v1/audio/voices":
            self._send(200, {"voices": [PIPER_VOICE, *KOKORO_VOICES]})
        else:
            self._fail(404, "Not found")

    def do_POST(self):
        # Browsers send Origin on cross-site posts; no local client does.
        if self.headers.get("Origin"):
            return self._fail(403, "Browser requests are not allowed")
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= MAX_BODY:
                raise BadRequest("Missing or oversized request body")
            body = self.rfile.read(length)
            start = time.monotonic()
            if self.path == "/v1/audio/transcriptions":
                self._transcribe(body)
            elif self.path == "/v1/audio/speech":
                self._speak(body)
            else:
                return self._fail(404, "Not found")
            log.info("%s took %.1fs", self.path, time.monotonic() - start)
        except (BadRequest, ValueError) as e:
            self._fail(400, str(e))
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except Exception as e:
            log.exception("Request failed")
            self._fail(500, f"{type(e).__name__}: {e}")

    def _transcribe(self, body):
        fields = parse_multipart(self.headers.get("Content-Type"), body)
        if not fields.get("file"):
            raise BadRequest("Missing audio file")
        text = self.speech.transcribe(fields["file"], fields.get("model", b"").decode(errors="replace"))
        if fields.get("response_format") == b"text":
            self._send(200, text.encode(), "text/plain; charset=utf-8")
        else:
            self._send(200, {"text": text})

    def _speak(self, body):
        data = json.loads(body)
        if not isinstance(data, dict):
            raise BadRequest("Expected a JSON object")
        text = str(data.get("input") or "").strip()
        if not text or len(text) > MAX_TEXT:
            raise BadRequest(f"Text must be 1 to {MAX_TEXT} characters")
        speed = min(2.0, max(0.5, float(data.get("speed") or 1)))
        pcm = self.speech.synthesize(text, data.get("voice") or PIPER_VOICE, speed)
        self._send(200, *encode(pcm, data.get("response_format") or "mp3"))


def make_server(speech, host, port):
    handler = type("BoundHandler", (Handler,), {"speech": speech})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--stt-port", type=int, default=2022)
    parser.add_argument("--tts-port", type=int, default=8880)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--idle-seconds", type=int, default=600)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    speech = Speech(args.models, args.threads)
    for port in (args.stt_port, args.tts_port):
        threading.Thread(target=make_server(speech, args.host, port).serve_forever, daemon=True).start()
    log.info("Listening on %s, ports %d and %d", args.host, args.stt_port, args.tts_port)
    while True:
        time.sleep(30)
        speech.unload_idle(args.idle_seconds)


if __name__ == "__main__":
    main()
