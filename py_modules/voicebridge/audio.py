"""PipeWire capture and playback, plus simple end-of-speech detection."""
import array
import asyncio
import io
import math
import signal
import wave

from .env import child_env

RECORD_RATE = 16000
PLAY_RATE = 24000
CHUNK_SECONDS = 0.1
CHUNK_BYTES = int(RECORD_RATE * CHUNK_SECONDS) * 2


class AudioError(Exception):
    pass


def rms(pcm: bytes) -> float:
    samples = array.array("h", pcm[: len(pcm) & ~1])
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


def to_wav(pcm: bytes, rate: int = RECORD_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def tone(*notes: tuple[float, float], volume: float = 0.15) -> bytes:
    """Short cue made of (frequency, seconds) notes, faded to avoid clicks."""
    out = array.array("h")
    fade = int(PLAY_RATE * 0.008)
    for freq, seconds in notes:
        n = int(PLAY_RATE * seconds)
        for i in range(n):
            gain = min(1.0, i / fade, (n - i) / fade)
            out.append(int(32767 * volume * gain * math.sin(2 * math.pi * freq * i / PLAY_RATE)))
    return out.tobytes()


class SilenceDetector:
    """Decides when a hands-free recording is over, relative to the background noise."""

    MIN_SPEECH_RMS = 350.0
    NO_SPEECH_SECONDS = 8.0
    # Skip the start cue, which the microphone can pick up.
    SKIP_SECONDS = 0.3

    def __init__(self, silence_seconds: float):
        self.silence_seconds = silence_seconds
        self.heard_speech = False
        self._floor: float | None = None
        self._elapsed = 0.0
        self._quiet = 0.0
        self._loud_chunks = 0

    def feed(self, level: float) -> bool:
        """Add one chunk's level. Returns True when recording should stop."""
        self._elapsed += CHUNK_SECONDS
        if self._elapsed <= self.SKIP_SECONDS:
            return False
        self._floor = level if self._floor is None else min(level, self._floor * 1.01 + 0.1)
        if level > max(self.MIN_SPEECH_RMS, self._floor * 2.5):
            self._loud_chunks += 1
            self._quiet = 0.0
            if self._loud_chunks >= 2:
                self.heard_speech = True
        else:
            self._loud_chunks = 0
            self._quiet += CHUNK_SECONDS
        if self.heard_speech:
            return self._quiet >= self.silence_seconds
        return self._elapsed >= self.NO_SPEECH_SECONDS


class Recorder:
    """Records from the default microphone until stopped. Audio stays in memory."""

    def __init__(self, command: list[str] | None = None):
        self._command = command or [
            "pw-record", "--raw", "--rate", str(RECORD_RATE), "--channels", "1", "--format", "s16", "-",
        ]
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    @property
    def stopped(self) -> bool:
        """Whether the user ended the recording, rather than silence or the time limit."""
        return self._stop.is_set()

    async def record(self, max_seconds: float, detector: SilenceDetector | None = None) -> bytes:
        try:
            proc = await asyncio.create_subprocess_exec(
                *self._command, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, env=child_env(),
            )
        except OSError as e:
            raise AudioError(f"Could not start recording: {e}") from e
        pcm = bytearray()
        stopper = asyncio.create_task(self._stop.wait())
        reader = asyncio.create_task(self._read(proc.stdout, pcm, max_seconds, detector))
        try:
            await asyncio.wait({stopper, reader}, return_when=asyncio.FIRST_COMPLETED)
            if proc.returncode is None:
                try:
                    proc.send_signal(signal.SIGINT)
                except ProcessLookupError:
                    pass
            # Collect what was still buffered when recording stopped.
            try:
                await asyncio.wait_for(reader, 1)
                tail, err = await asyncio.wait_for(proc.communicate(), 2)
                pcm += tail
            except asyncio.TimeoutError:
                err = b""
        finally:
            stopper.cancel()
            reader.cancel()
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
        if not pcm and not self._stop.is_set():
            detail = err.decode(errors="replace").strip()[-200:]
            raise AudioError(f"No audio from the microphone. {detail}".strip())
        return bytes(pcm[: len(pcm) & ~1])

    @staticmethod
    async def _read(stream, pcm: bytearray, max_seconds: float, detector: SilenceDetector | None) -> None:
        limit = int(max_seconds * RECORD_RATE) * 2
        while len(pcm) < limit:
            try:
                chunk = await stream.readexactly(CHUNK_BYTES)
            except asyncio.IncompleteReadError as e:
                pcm += e.partial
                return
            pcm += chunk
            if detector and detector.feed(rms(chunk)):
                return


async def play(pcm: bytes, command: list[str] | None = None) -> None:
    """Play 24 kHz mono PCM. Cancelling stops the sound at once."""
    if not pcm:
        return
    command = command or [
        "pw-play", "--raw", "--rate", str(PLAY_RATE), "--channels", "1", "--format", "s16", "-",
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE, env=child_env(),
        )
    except OSError as e:
        raise AudioError(f"Could not start playback: {e}") from e
    try:
        _, err = await proc.communicate(pcm)
    except BaseException:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        raise
    if proc.returncode:
        raise AudioError(f"Playback failed. {err.decode(errors='replace').strip()[-200:]}".strip())
