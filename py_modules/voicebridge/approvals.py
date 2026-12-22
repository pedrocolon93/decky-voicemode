"""Questions only the user can answer: may an agent do this, and may this command run as admin?

Agents ask for admin commands through scripts/voicemode-admin, which talks to AdminServer. The password
goes from the pop-up to sudo's stdin and nowhere else; the agent only sees the command's output.
"""
import asyncio
import contextlib
import json
import logging
import os
import shlex
import signal
from typing import Any, Awaitable, Callable

from .env import child_env

ANSWER_SECONDS = 120
PASSWORD_TRIES = 2  # SteamOS locks the account for a while after three wrong passwords.
MAX_REQUEST = 16 * 1024
SUDO = "/usr/bin/sudo"
PASSWD = "/usr/bin/passwd"


def visible(text: str) -> str:
    """Escape characters that could make a command look like a different one."""
    return "".join(c if c.isprintable() or c == "\n" else c.encode("unicode_escape").decode() for c in text)


class Approvals:
    """Holds the one question on screen. No answer, or an interrupted turn, means no."""

    def __init__(self, notify: Callable[[], Awaitable[None]], announce: Callable[[str], None] = lambda text: None):
        self.pending: dict[str, Any] | None = None
        self._notify = notify
        self._announce = announce
        self._answer: asyncio.Future | None = None
        self._turn = asyncio.Lock()
        self._next = 0
        self._round = 0

    async def ask(self, title: str, detail: str, password: bool = False, problem: str = "") -> str | None:
        """Return None if refused, otherwise the password (empty when none was asked for)."""
        started = self._round
        async with self._turn:
            if self._round != started:
                return None  # The turn ended while this waited behind another question.
            self._next += 1
            self._answer = asyncio.get_running_loop().create_future()
            self.pending = {"id": self._next, "title": title, "detail": visible(detail), "password": password,
                            "problem": problem}
            try:
                self._announce(title)
                await self._notify()
                return await asyncio.wait_for(self._answer, ANSWER_SECONDS)
            except asyncio.TimeoutError:
                return None
            finally:
                self.pending = self._answer = None
                await self._notify()

    def answer(self, question: int, allow: bool, password: str = "") -> None:
        # A late answer to an earlier question must not approve the current one.
        if self.pending and self.pending["id"] == question and not self._answer.done():
            self._answer.set_result(password if allow else None)

    def refuse(self) -> None:
        """Refuse the current question and any waiting behind it."""
        self._round += 1
        if self._answer and not self._answer.done():
            self._answer.set_result(None)


class AdminServer:
    """Runs admin commands for the agent, each one only after the user approves it with their password."""

    def __init__(self, path: str, approvals: Approvals, asker: Callable[[], str | None], log: logging.Logger):
        self.path = path
        self.approvals = approvals
        self.asker = asker  # The name of the agent that may ask right now, if any.
        self.log = log
        self._server: asyncio.Server | None = None
        self._jobs: set[asyncio.Task] = set()

    async def start(self) -> None:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(self.path)
        old = os.umask(0o177)
        try:
            self._server = await asyncio.start_unix_server(self._serve, self.path, limit=MAX_REQUEST)
        finally:
            os.umask(old)

    async def close(self) -> None:
        if self._server:
            self._server.close()
            with contextlib.suppress(FileNotFoundError):
                os.unlink(self.path)
        for job in list(self._jobs):
            job.cancel()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        job = asyncio.current_task()
        self._jobs.add(job)

        def send(**message: Any) -> None:
            # Once approved, a command finishes even if the agent has gone away.
            if not writer.is_closing():
                writer.write(json.dumps(message).encode() + b"\n")

        try:
            code = 1
            try:
                request = json.loads(await reader.readline())
                argv, cwd = request["argv"], request["cwd"]
                if not argv or not all(isinstance(a, str) and "\0" not in a for a in [*argv, cwd]):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                send(out="That request could not be read, or is too long. Nothing ran.\n")
            else:
                code = await self._handle(argv, cwd, send, reader)
            send(exit=code)
            await writer.drain()
        except ConnectionError:
            pass
        finally:
            self._jobs.discard(job)
            writer.close()

    async def _handle(self, argv: list[str], cwd: str, send: Callable[..., None],
                      reader: asyncio.StreamReader) -> int:
        agent = self.asker()
        if not agent:
            send(out="Admin commands are not allowed at this access level. Nothing ran.\n")
            return 1
        if not os.path.isdir(cwd):
            send(out="The current folder no longer exists. Nothing ran.\n")
            return 1
        if await self._no_password_set():
            send(out="This Deck has no password, so admin commands cannot run. The user can set one by "
                     "running passwd in Konsole, in Desktop Mode.\n")
            return 1
        problem = ""
        for _ in range(PASSWORD_TRIES):
            password = await self._ask_while_connected(
                reader, f"{agent} wants to run this as admin", shlex.join(argv), problem)
            if password is None:
                send(out="The user did not allow this. Nothing ran.\n")
                return 1
            if await self._password_works(password):
                self.log.info("Running an approved admin command")
                return await self._run(argv, cwd, password, send)
            problem = "That password didn't work."
        send(out="The password was wrong. Nothing ran.\n")
        return 1

    async def _ask_while_connected(self, reader: asyncio.StreamReader, title: str, detail: str,
                                   problem: str) -> str | None:
        """Take the question down if the agent stops waiting for the answer."""
        question = asyncio.create_task(self.approvals.ask(title, detail, password=True, problem=problem))
        gone = asyncio.create_task(reader.read(1))
        try:
            await asyncio.wait({question, gone}, return_when=asyncio.FIRST_COMPLETED)
            return question.result() if question.done() else None
        finally:
            for task in (question, gone):
                task.cancel()
            await asyncio.gather(question, gone, return_exceptions=True)

    async def _no_password_set(self) -> bool:
        proc = await asyncio.create_subprocess_exec(
            PASSWD, "-S", env=child_env(), stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await proc.communicate()
        return out.split()[1:2] == [b"NP"]

    async def _password_works(self, password: str) -> bool:
        if not password or "\n" in password:
            return False
        proc = await asyncio.create_subprocess_exec(
            SUDO, "-k", "-S", "-p", "", "-v", env=child_env(), stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        with contextlib.suppress(ConnectionError):
            await proc.communicate(password.encode() + b"\n")
        return proc.returncode == 0

    async def _run(self, argv: list[str], cwd: str, password: str, send: Callable[..., None]) -> int:
        # -k: nothing is remembered, so approving one command never covers the next.
        # The shell only replaces stdin, so a command can never read the password from it.
        proc = await asyncio.create_subprocess_exec(
            SUDO, "-k", "-S", "-p", "", "--", "/bin/sh", "-c", 'exec "$@" </dev/null', "sh", *argv,
            cwd=cwd, env=child_env(), stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, start_new_session=True)
        with contextlib.suppress(ConnectionError):
            proc.stdin.write(password.encode() + b"\n")
            await proc.stdin.drain()
        proc.stdin.close()
        while chunk := await proc.stdout.read(8192):
            send(out=chunk.decode(errors="replace"))
        code = await proc.wait()
        return code if code >= 0 else 128 + signal.Signals(-code)
