#!/usr/bin/env python3
"""Round-trip check of a speech server: speak a sentence, transcribe it, compare, and time it.

Makes no sound. Usage: check_speech.py [STT_URL] [TTS_URL]
"""
import asyncio
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "py_modules"))
from voicebridge import audio, speech  # noqa: E402

SENTENCE = "The tests are passing, and I updated the project readme for you."


def words(text):
    return re.findall(r"[a-z]+", text.lower())


async def main():
    stt = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:2022/v1"
    tts = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8880/v1"
    ok = True
    clip = b""
    for voice in ("piper_lessac", "af_sky"):
        for run in ("cold", "warm"):
            start = time.monotonic()
            clip = await speech.synthesize({"url": tts, "key": "", "model": "tts-1", "voice": voice}, SENTENCE)
            took = time.monotonic() - start
            print(f"speak   {voice:13} {run}: {took:5.2f}s for {len(clip) / 2 / audio.PLAY_RATE:.1f}s of audio")
        for model in ("base.en", "small.en"):
            for run in ("cold", "warm"):
                start = time.monotonic()
                try:
                    text = await speech.transcribe({"url": stt, "key": "", "model": model},
                                                   audio.to_wav(clip, audio.PLAY_RATE))
                except speech.SpeechError as e:
                    print(f"listen  {model:13} {run}: {e}")
                    ok = False
                    break
                missed = set(words(SENTENCE)) - set(words(text)) - {"readme"}
                ok &= not missed
                print(f"listen  {model:13} {run}: {time.monotonic() - start:5.2f}s {text!r}")
    print("OK" if ok else "FAILED")
    return 0 if ok else 1


sys.exit(asyncio.run(main()))
