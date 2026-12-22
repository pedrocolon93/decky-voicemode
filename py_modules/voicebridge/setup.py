"""Install speech and agents from the panel, and sign in to Codex with a phone."""
import asyncio
import os
import re
import signal
from typing import Any, Awaitable, Callable

from . import agents, speech
from .config import LOCAL_STT_URL, LOCAL_TTS_URL
from .env import child_env

HOME = os.path.expanduser("~")
SPEECH_DIR = f"{HOME}/.local/share/decky-voicemode"
AGENT_DIR = f"{HOME}/.local/share/decky-voicemode-agents"
CACHE_DIR = f"{HOME}/.cache/decky-voicemode-setup/dl"
MB = 1024 * 1024
# What each step runs, the folders that grow while it runs, and by roughly how much in total.
STEPS: dict[str, tuple[list[str], list[str], int]] = {
    "speech": (["install-voice.sh", "--no-voicemode"], [SPEECH_DIR], 1500 * MB),
    "claude": (["install-agents.sh", "claude"], [f"{HOME}/.claude/downloads", f"{HOME}/.local/share/claude"], 500 * MB),
    "codex": (["install-agents.sh", "codex"], [AGENT_DIR, CACHE_DIR], 670 * MB),
    "opencode": (["install-agents.sh", "opencode"], [AGENT_DIR, CACHE_DIR], 385 * MB),
}
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_URL = re.compile(r"https://\S+")
_CODE = re.compile(r"^\s*([A-Z0-9]{4}-[A-Z0-9]{4,6})\s*$")


def _size(paths: list[str]) -> int:
    total = 0
    for path in paths:
        for folder, _, files in os.walk(path):
            for name in files:
                try:
                    total += os.lstat(os.path.join(folder, name)).st_size
                except OSError:
                    pass
    return total


class Setup:
    """Runs one step at a time and reports progress."""

    def __init__(self, scripts: str, notify: Callable[[dict[str, Any]], Awaitable[None]]):
        self._scripts = scripts
        self._notify = notify
        self._task: asyncio.Task | None = None
        self.state: dict[str, Any] = self._idle()

    @staticmethod
    def _idle(error: str = "") -> dict[str, Any]:
        return {"step": "", "percent": 0, "message": "", "error": error, "url": "", "code": ""}

    @property
    def busy(self) -> bool:
        return bool(self._task and not self._task.done())

    async def _set(self, **changes: Any) -> None:
        self.state = {**self.state, **changes}
        await self._notify(self.state)

    def install(self, step: str) -> None:
        if step not in STEPS:
            raise ValueError(f"Unknown setup step: {step}")
        self._begin(self._install(step))

    def sign_in_codex(self) -> None:
        self._begin(self._sign_in_codex())

    def _begin(self, work: Awaitable[None]) -> None:
        if self.busy:
            work.close()  # type: ignore[attr-defined]
            raise ValueError("Setup is already running")
        self._task = asyncio.create_task(self._guard(work))

    async def cancel(self) -> None:
        if self.busy:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _guard(self, work: Awaitable[None]) -> None:
        self.state = self._idle()
        error = ""
        try:
            await work
        except (agents.AgentError, OSError) as e:
            error = str(e)
        finally:
            self.state = self._idle(error)
            await self._notify(self.state)

    async def _follow(self, args: list[str], on_line: Callable[[str], Awaitable[None]]) -> int:
        proc = await asyncio.create_subprocess_exec(
            *args, env=child_env(), stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT, start_new_session=True,
        )
        try:
            async for raw in proc.stdout:
                line = _ANSI.sub("", raw.decode(errors="replace")).strip()
                if line:
                    await on_line(line)
            return await proc.wait()
        finally:
            # Stops downloads the script started, too.
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass

    async def _install(self, step: str) -> None:
        (script, *args), folders, expected = STEPS[step]
        await self._set(step=step, message="Starting")
        before = await asyncio.to_thread(_size, folders)
        last = ""

        async def on_line(line: str) -> None:
            nonlocal last
            last = line[-200:]
            await self._set(message=last)

        async def measure() -> None:
            while True:
                await asyncio.sleep(2)
                grown = await asyncio.to_thread(_size, folders) - before
                percent = max(0, min(99, grown * 100 // expected))
                # Archives are deleted after unpacking; never let the bar go backwards.
                if percent > self.state["percent"]:
                    await self._set(percent=percent)

        meter = asyncio.create_task(measure())
        try:
            code = await self._follow(["bash", os.path.join(self._scripts, script), *args], on_line)
        finally:
            meter.cancel()
        if code:
            raise agents.AgentError(f"Setup did not finish. {last}".strip())

    async def _sign_in_codex(self) -> None:
        await self._set(step="codex-sign-in", message="Getting a code")
        last = ""

        async def on_line(line: str) -> None:
            nonlocal last
            last = line[-200:]
            if url := _URL.search(line):
                await self._set(url=url.group())
            elif code := _CODE.match(line):
                await self._set(code=code.group(1), message="Waiting for you to sign in")

        if await self._follow([agents.AGENTS["codex"].binary(), "login", "--device-auth"], on_line):
            raise agents.AgentError(f"Codex sign-in did not finish. {last}".strip())


async def status() -> dict[str, dict[str, Any]]:
    """Whether each part is installed, and what is still missing."""
    async def local_speech() -> dict[str, Any]:
        problems = await asyncio.gather(
            *(speech.check({"url": url, "key": ""}) for url in (LOCAL_STT_URL, LOCAL_TTS_URL)))
        return {"installed": not any(problems), "problem": ""}

    async def agent(a: agents.Agent) -> dict[str, Any]:
        try:
            a.binary()
        except agents.AgentError:
            return {"installed": False, "problem": ""}
        return {"installed": True, "problem": await a.check() or ""}

    names = ["speech", *agents.AGENTS]
    results = await asyncio.gather(local_speech(), *(agent(a) for a in agents.AGENTS.values()))
    return dict(zip(names, results))
