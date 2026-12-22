"""The voice turn: record, transcribe, act, speak. One turn runs at a time."""
import asyncio
import contextlib
import logging
import os
from collections import deque
from typing import Any, Awaitable, Callable

from . import agents, audio, speech
from .approvals import Approvals
from .config import Config
from .text import Speakable

START_CUE = audio.tone((660, 0.07), (880, 0.09))
STOP_CUE = audio.tone((880, 0.07), (660, 0.09))
ERROR_CUE = audio.tone((330, 0.12), (247, 0.18))
MIN_SECONDS = 0.4
SILENT_RMS = 40.0
Emit = Callable[..., Awaitable[None]]


class Engine:
    def __init__(self, config: Config, emit: Emit, log: logging.Logger):
        self.config = config
        self.log = log
        self.phase = "idle"
        self.error = ""
        self.activity = ""
        self.history: deque[dict[str, str]] = deque(maxlen=20)
        self._emit = emit
        self._task: asyncio.Task | None = None
        self._recorder: audio.Recorder | None = None
        self._cues: set[asyncio.Task] = set()
        self.approvals = Approvals(self.notify, self._announce)
        self._agent: agents.Agent | None = None  # Set while an agent is working.
        self._sentences: asyncio.Queue | None = None

    def snapshot(self) -> dict[str, Any]:
        return {
            "phase": self.phase,
            "error": self.error,
            "activity": self.activity,
            "approval": self.approvals.pending,
            "history": list(self.history),
            "has_session": bool(self.config.session(self.config["target"])),
        }

    async def notify(self) -> None:
        await self._emit("voicemode_state", self.snapshot())

    def _announce(self, title: str) -> None:
        """Say that a question is waiting, since the pop-up may be behind a game."""
        if self._sentences:
            self._sentences.put_nowait(f"{title.replace(' this', ' something')}. Is that OK?")
        else:
            self._cue(START_CUE)

    def admin_asker(self) -> str | None:
        """The agent that may ask to run admin commands right now."""
        agent = self._agent
        allowed = agent and self.config[f"{agent.name}_permission"] in agents.ADMIN_LEVELS
        return agent.label if allowed else None

    async def _approve(self, title: str, detail: str) -> bool:
        return await self.approvals.ask(title, detail) is not None

    async def _set(self, phase: str, activity: str = "") -> None:
        self.phase = phase
        self.activity = activity
        await self.notify()

    def _cue(self, pcm: bytes) -> None:
        if not self.config["cues"]:
            return

        async def run() -> None:
            with contextlib.suppress(audio.AudioError):
                await audio.play(pcm)

        task = asyncio.create_task(run())
        self._cues.add(task)
        task.add_done_callback(self._cues.discard)

    @property
    def busy(self) -> bool:
        return bool(self._task and not self._task.done())

    async def start(self, hands_free: bool) -> None:
        """Start listening, interrupting whatever is in progress."""
        await self.cancel()
        # Another start may have won the race while the old turn was shutting down.
        if self.busy:
            return
        self._recorder = audio.Recorder()
        self._task = asyncio.create_task(self._turn(self._recorder, hands_free))

    def stop(self) -> None:
        """Finish recording and act on it."""
        if self._recorder:
            self._recorder.stop()

    async def toggle(self) -> None:
        if self.busy and self._recorder:
            self.stop()
        else:
            await self.start(hands_free=True)

    async def cancel(self) -> None:
        task = self._task
        if task and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def close(self) -> None:
        await self.cancel()
        for task in list(self._cues):
            task.cancel()

    async def say(self, text: str) -> None:
        """Speak a phrase, to test the voice settings."""
        await self.cancel()
        if not self.busy:
            self._task = asyncio.create_task(self._guard(self._say(text)))

    async def _say(self, text: str) -> None:
        await self._set("speaking")
        await audio.play(await speech.synthesize(self.config.tts(), text))

    async def _turn(self, recorder: audio.Recorder, hands_free: bool) -> None:
        await self._guard(self._run_turn(recorder, hands_free))

    async def _guard(self, work: Awaitable[None]) -> None:
        self.error = ""
        try:
            await work
        except (audio.AudioError, speech.SpeechError, agents.AgentError, ValueError) as e:
            self.error = str(e)
            self.log.warning("Turn failed: %s", e)
            self._cue(ERROR_CUE)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self.error = f"Something went wrong: {e}"
            self.log.exception("Turn failed")
            self._cue(ERROR_CUE)
        finally:
            self._recorder = None
            await self._set("idle")

    async def _run_turn(self, recorder: audio.Recorder, hands_free: bool) -> None:
        await self._set("recording")
        self._cue(START_CUE)
        detector = audio.SilenceDetector(self.config["silence_seconds"]) if hands_free else None
        pcm = await recorder.record(self.config["max_seconds"], detector)
        self._recorder = None
        seconds = len(pcm) / 2 / audio.RECORD_RATE
        if seconds < MIN_SECONDS:
            return  # An accidental tap.
        self._cue(STOP_CUE)
        timed_out = detector and not detector.heard_speech and not recorder.stopped
        if timed_out or audio.rms(pcm) < SILENT_RMS:
            raise audio.AudioError("I didn't hear anything. Is the microphone muted?")

        await self._set("transcribing")
        text = await speech.transcribe(self.config.stt(), audio.to_wav(pcm))
        if not text:
            raise speech.SpeechError("I didn't catch that")
        self.history.append({"role": "user", "text": text})

        target = self.config["target"]
        if target == "dictation":
            await self._emit("voicemode_dictate", text)
        elif target == "orca":
            await self._set("thinking", "Sending to Orca")
            await agents.send_to_orca(self.config["orca_cli"], self.config["orca_terminal"], text)
        else:
            await self._converse(agents.AGENTS[target], text)

    async def _converse(self, agent: agents.Agent, prompt: str) -> None:
        cwd = self.config.cwd
        if self.config["cwd"] == "~/voicemode":
            os.makedirs(cwd, exist_ok=True)
        if not os.path.isdir(cwd):
            raise agents.AgentError(f"Folder not found: {cwd}")
        await self._set("thinking")
        reply = {"role": "assistant", "name": agent.label, "text": ""}
        sentences: asyncio.Queue[str | None] = asyncio.Queue()
        speaker = asyncio.create_task(self._speak(sentences)) if self.config["speak"] else None
        self._agent = agent
        self._sentences = sentences if speaker else None
        try:
            try:
                await self._stream(agent, prompt, cwd, self.config.session(agent.name), reply, sentences)
            except agents.SessionMissing:
                self.log.info("Saved session is gone; starting a new one")
                self.config.set_session(agent.name, cwd, None)
                await self._stream(agent, prompt, cwd, None, reply, sentences)
            self._agent = self._sentences = None
            if speaker:
                sentences.put_nowait(None)
                await self._set("speaking")
                await speaker
        finally:
            self._agent = self._sentences = None
            self.approvals.refuse()
            if speaker:
                speaker.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await speaker

    async def _stream(self, agent: agents.Agent, prompt: str, cwd: str, session: str | None,
                      reply: dict[str, str], sentences: asyncio.Queue) -> None:
        speakable = Speakable()
        stream = agent.ask(prompt, cwd, self.config[f"{agent.name}_permission"], session,
                           self.config[f"{agent.name}_model"], self._approve)
        async with contextlib.aclosing(stream):
            async for kind, value in stream:
                if kind == "session":
                    self.config.set_session(agent.name, cwd, value)
                elif kind == "tool":
                    await self._set("thinking", value)
                else:
                    if not reply["text"]:
                        self.history.append(reply)
                    reply["text"] += value
                    ready = speakable.feed(value)
                    for sentence in ready:
                        sentences.put_nowait(sentence)
                    if ready:
                        await self.notify()
        for sentence in speakable.flush():
            sentences.put_nowait(sentence)
        await self.notify()

    async def _speak(self, sentences: asyncio.Queue) -> None:
        """Synthesize ahead while the previous sentence plays, to keep gaps short."""
        clips: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=2)

        async def synthesize() -> None:
            while (sentence := await sentences.get()) is not None:
                await clips.put(await speech.synthesize(self.config.tts(), sentence))
            await clips.put(None)

        async def play() -> None:
            while (clip := await clips.get()) is not None:
                await audio.play(clip)

        tasks = [asyncio.create_task(synthesize()), asyncio.create_task(play())]
        try:
            # gather() raises as soon as either side fails, so neither waits forever.
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
