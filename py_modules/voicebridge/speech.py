"""Client for OpenAI-compatible speech endpoints, using only the standard library."""
import asyncio
import json
import os
import ssl
import urllib.error
import urllib.request
import uuid

SYSTEM_CA = "/etc/ssl/certs/ca-certificates.crt"


class SpeechError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would forward the API key to another host."""

    def redirect_request(self, *args, **kwargs):
        return None


def _opener() -> urllib.request.OpenerDirector:
    # Decky's bundled OpenSSL does not know where SteamOS keeps its certificates.
    context = ssl.create_default_context(cafile=SYSTEM_CA if os.path.exists(SYSTEM_CA) else None)
    return urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=context))


def _request(url: str, key: str, timeout: float, data: bytes | None = None,
             content_type: str | None = None) -> bytes:
    headers = {"User-Agent": "decky-voicemode"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    if content_type:
        headers["Content-Type"] = content_type
    try:
        with _opener().open(urllib.request.Request(url, data=data, headers=headers), timeout=timeout) as res:
            return res.read()
    except urllib.error.HTTPError as e:
        body = e.read(2000).decode(errors="replace")
        try:
            body = json.loads(body)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            pass
        if e.code == 401:
            raise SpeechError("The speech service rejected the API key") from e
        raise SpeechError(f"Speech service error {e.code}: {str(body)[:200]}") from e
    except (OSError, ValueError) as e:
        reason = getattr(e, "reason", e)
        raise SpeechError(f"Cannot reach the speech service at {url}: {reason}") from e


def _multipart(fields: dict[str, str], wav: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        for k, v in fields.items()
    ]
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="speech.wav"\r\n'
        "Content-Type: audio/wav\r\n\r\n".encode() + wav + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


async def transcribe(endpoint: dict[str, str], wav: bytes) -> str:
    body, content_type = _multipart({"model": endpoint["model"], "response_format": "json"}, wav)
    raw = await asyncio.to_thread(
        _request, endpoint["url"] + "/audio/transcriptions", endpoint["key"], 90, body, content_type)
    try:
        return str(json.loads(raw)["text"]).strip()
    except (ValueError, KeyError, TypeError) as e:
        raise SpeechError("The transcription service sent an unexpected reply") from e


async def synthesize(endpoint: dict[str, str], text: str) -> bytes:
    """Return 24 kHz mono 16-bit PCM."""
    body = json.dumps({
        "model": endpoint["model"], "voice": endpoint["voice"], "input": text, "response_format": "pcm",
    }).encode()
    return await asyncio.to_thread(
        _request, endpoint["url"] + "/audio/speech", endpoint["key"], 90, body, "application/json")


async def check(endpoint: dict[str, str]) -> str | None:
    """Return a problem description, or None if the endpoint answers."""
    try:
        await asyncio.to_thread(_request, endpoint["url"] + "/models", endpoint["key"], 5)
    except SpeechError as e:
        return str(e)
    return None


# The voices speech_server.py offers. Kept here so the list shows even while the server is down.
KOKORO_VOICES = (
    "af_alloy", "af_aoede", "af_bella", "af_heart", "af_jessica", "af_kore", "af_nicole", "af_nova",
    "af_river", "af_sarah", "af_sky", "am_adam", "am_echo", "am_eric", "am_fenrir", "am_liam", "am_michael",
    "am_onyx", "am_puck", "am_santa", "bf_alice", "bf_emma", "bf_isabella", "bf_lily", "bm_daniel",
    "bm_fable", "bm_george", "bm_lewis",
)

OPENAI_VOICES = ["alloy", "ash", "ballad", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer", "verse"]
_KINDS = {"stt": ("whisper", "transcri", "asr", "parakeet"), "tts": ("tts", "kokoro", "piper", "speech")}


async def list_models(endpoint: dict[str, str], kind: str) -> list[str]:
    """Models the endpoint offers, narrowed to the relevant ones when their names give it away."""
    raw = await asyncio.to_thread(_request, endpoint["url"] + "/models", endpoint["key"], 10)
    try:
        names = sorted({str(m["id"]) for m in json.loads(raw)["data"]})
    except (ValueError, KeyError, TypeError) as e:
        raise SpeechError("The speech service sent an unexpected model list") from e
    return [n for n in names if any(k in n.lower() for k in _KINDS[kind])] or names


async def list_voices(endpoint: dict[str, str]) -> list[str]:
    try:
        raw = await asyncio.to_thread(_request, endpoint["url"] + "/audio/voices", endpoint["key"], 10)
        voices = json.loads(raw)["voices"]
        # Servers differ: some list names, others objects.
        return sorted({v if isinstance(v, str) else str(v.get("id") or v["name"]) for v in voices})
    except (SpeechError, ValueError, KeyError, TypeError, AttributeError):
        return OPENAI_VOICES  # OpenAI has no endpoint that lists them.


def local_voices() -> list[dict[str, str]]:
    kinds = {"af": "American woman", "am": "American man", "bf": "British woman", "bm": "British man"}
    return [{"id": "piper_lessac", "label": "Lessac (American woman, fastest)"}] + [
        {"id": v, "label": f"{v[3:].capitalize()} ({kinds[v[:2]]})"} for v in KOKORO_VOICES
    ]
