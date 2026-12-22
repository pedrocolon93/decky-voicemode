"""Where a transcript goes: a coding agent's session or an Orca terminal."""
import asyncio
import contextlib
import json
import os
import shlex
import shutil
import signal
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Iterator

from .env import child_env

# Levels where the agent can run commands, so it may also ask to run one as admin.
ADMIN_LEVELS = ("ask", "full")
ADMIN_HELPER = str(Path(__file__).resolve().parents[2] / "scripts" / "voicemode-admin")
VOICE_PROMPT = (
    "You are being used by voice on a Steam Deck. Your replies are read aloud, so answer in one short "
    "sentence, two at most, unless the user asks for more detail. Give the outcome in plain spoken words: "
    "no lists, tables, code, links or file paths. Work silently, without announcing or narrating steps. "
    "The user's messages are speech transcripts and may contain recognition mistakes; ask if a request is "
    "ambiguous or risky. "
)
DENIED_PROMPT = (
    "Nobody can answer permission prompts. If an action is denied, say so and mention that access can be "
    "changed in the VoiceMode plugin settings."
)
ADMIN_PROMPT = (
    "Never use sudo or ask for a password. To run a command as admin, run: "
    f"python3 {shlex.quote(ADMIN_HELPER)} COMMAND ARGUMENTS. The user sees that exact command in a pop-up and "
    "allows or refuses it, so keep it short and readable, ask for one thing at a time, and allow several "
    "minutes for it to finish. If the user refuses, do not try another way."
)


def voice_prompt(permission: str) -> str:
    return VOICE_PROMPT + (ADMIN_PROMPT if permission in ADMIN_LEVELS else DENIED_PROMPT)


def is_admin_request(command: str) -> bool:
    """Whether a shell command does nothing but call the admin helper, which asks the user itself."""
    if any(c in command for c in ";&|<>$`\\\n\r(){}*?~#!["):
        return False
    try:
        return shlex.split(command)[:2] == ["python3", ADMIN_HELPER]
    except ValueError:
        return False


Event = tuple[str, str]
# Called with a title and the details; returns whether the user allowed it.
Approve = Callable[[str, str], Awaitable[bool]]


class AgentError(Exception):
    pass


class SessionMissing(AgentError):
    pass


def _signal_group(proc: asyncio.subprocess.Process, sig: int) -> None:
    if proc.returncode is None:
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            pass


async def _finish(proc: asyncio.subprocess.Process) -> None:
    """Stop the process and any tools it started."""
    _signal_group(proc, signal.SIGTERM)
    try:
        await asyncio.wait_for(proc.wait(), 3)
    except asyncio.TimeoutError:
        _signal_group(proc, signal.SIGKILL)


async def _run(args: list[str], timeout: float) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *args, env=child_env(), stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, start_new_session=True,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        return proc.returncode or 0, out.decode(errors="replace")
    finally:
        _signal_group(proc, signal.SIGTERM)


class Agent:
    """A command-line agent that reads a prompt on stdin and prints JSON events."""

    name = ""
    label = ""
    sign_in = ""

    def binary(self) -> str:
        path = shutil.which(self.name, path=child_env()["PATH"])
        if not path:
            raise AgentError(f"{self.label} is not installed on this Deck")
        return path

    def command(self, permission: str, session: str | None, model: str) -> list[str]:
        raise NotImplementedError

    def environment(self, permission: str) -> dict[str, str]:
        return {}

    def encode(self, prompt: str, permission: str) -> bytes:
        return prompt.encode()

    async def respond(self, event: dict[str, Any], approve: Approve) -> bytes | None:
        """Answer a permission question from the agent, or return None if the event is not one."""
        return None

    def parse(self, event: dict[str, Any], turn: dict[str, Any]) -> Iterator[Event]:
        """Yield ("text", words), ("tool", activity) or ("session", id).

        Set turn["done"] when the agent finishes and turn["error"] if it reports a failure.
        """
        raise NotImplementedError

    async def models(self) -> list[dict[str, str]]:
        raise NotImplementedError

    async def check(self) -> str | None:
        """Return a problem description, or None if ready."""
        try:
            self.binary()
        except AgentError as e:
            return str(e)
        return None

    def explain(self, detail: str) -> AgentError:
        low = detail.lower()
        if any(s in low for s in ("no conversation found", "no rollout found")):
            return SessionMissing(detail)
        if self.sign_in and any(s in low for s in ("/login", "not logged in", "authentication", "codex login")):
            return AgentError(self.sign_in)
        return AgentError(f"{self.label} stopped: {detail[-300:] or 'no reply'}")

    async def ask(self, prompt: str, cwd: str, permission: str, session: str | None = None,
                  model: str = "", approve: Approve | None = None) -> AsyncIterator[Event]:
        args = [self.binary(), *self.command(permission, session, model)]
        try:
            proc = await asyncio.create_subprocess_exec(
                *args, cwd=cwd, env={**child_env(), **self.environment(permission)},
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, start_new_session=True, limit=32 * 1024 * 1024,
            )
        except OSError as e:
            raise AgentError(f"Could not start {self.label}: {e}") from e
        stderr = asyncio.create_task(proc.stderr.read())
        turn: dict[str, Any] = {"done": False, "error": ""}
        try:
            try:
                # stdin keeps the transcript out of the process list and away from option parsing.
                proc.stdin.write(self.encode(prompt, permission))
                await proc.stdin.drain()
                # At the "ask" level, stdin stays open to carry the user's answers.
                if permission != "ask":
                    proc.stdin.close()
            except (BrokenPipeError, ConnectionResetError):
                pass
            async for line in proc.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                if approve and (answer := await self.respond(event, approve)):
                    with contextlib.suppress(ConnectionError):
                        proc.stdin.write(answer)
                        await proc.stdin.drain()
                    continue
                for item in self.parse(event, turn):
                    yield item
                if turn["done"] or turn["error"]:
                    proc.stdin.close()
            await proc.wait()
            err = (await stderr).decode(errors="replace").strip()
            if turn["error"] or not turn["done"]:
                raise self.explain(f"{turn['error']} {'' if turn['error'] else err}".strip())
        finally:
            stderr.cancel()
            await _finish(proc)


class Claude(Agent):
    name = "claude"
    label = "Claude"
    sign_in = "Claude Code is not signed in. In a terminal on the Deck, run claude and sign in."
    READ_TOOLS = "Read,Glob,Grep,WebSearch"
    PERMISSIONS = {
        "read": ["--permission-mode", "manual", "--allowedTools", READ_TOOLS],
        "ask": ["--permission-mode", "manual", "--allowedTools", READ_TOOLS],
        "edit": ["--permission-mode", "acceptEdits", "--allowedTools", READ_TOOLS],
        "full": ["--permission-mode", "bypassPermissions"],
    }
    ASK = ["--input-format", "stream-json", "--permission-prompts", "host", "--permission-prompt-tool", "stdio"]

    def command(self, permission, session, model):
        args = [
            "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
            "--append-system-prompt", voice_prompt(permission),
            # Otherwise a resumed conversation keeps the instructions it started with.
            "--system-prompt-snapshot", "off",
            *(self.ASK if permission == "ask" else ["--permission-prompts", "none"]), *self.PERMISSIONS[permission],
            # The plugin already speaks replies; VoiceMode's own tool would talk over it. Questions with
            # several choices cannot be answered from the pop-up, so Claude has to say them instead.
            "--disallowedTools", "mcp__voicemode,AskUserQuestion",
        ]
        return args + (["--model", model] if model else []) + (["--resume", session] if session else [])

    def environment(self, permission):
        # Commands normally stop after two minutes, which is short for a pop-up plus an update.
        return {"BASH_DEFAULT_TIMEOUT_MS": "600000"} if permission in ADMIN_LEVELS else {}

    def encode(self, prompt, permission):
        if permission != "ask":
            return prompt.encode()
        return json.dumps({"type": "user", "message": {"role": "user", "content": prompt}}).encode() + b"\n"

    async def respond(self, event, approve):
        if event.get("type") != "control_request":
            return None
        request = event.get("request") or {}
        reply: dict[str, Any] = {"subtype": "error", "request_id": event.get("request_id"), "error": "Not supported"}
        if request.get("subtype") == "can_use_tool":
            allowed = await self._allowed(request, approve)
            decision = ({"behavior": "allow", "updatedInput": request.get("input") or {}} if allowed else
                        {"behavior": "deny", "message": "The user did not allow this. Do not try another way."})
            reply = {"subtype": "success", "request_id": event.get("request_id"), "response": decision}
        return json.dumps({"type": "control_response", "response": reply}).encode() + b"\n"

    async def _allowed(self, request: dict[str, Any], approve: Approve) -> bool:
        tool, given = request.get("tool_name") or "a tool", request.get("input") or {}
        if tool == "Bash":
            command = str(given.get("command", ""))
            return is_admin_request(command) or await approve("Claude wants to run this", command)
        path = given.get("file_path") or given.get("notebook_path")
        if path and tool in ("Edit", "Write", "NotebookEdit"):
            words = given.get("new_string") or given.get("content") or given.get("new_source") or ""
            return await approve("Claude wants to change this file", f"{path}\n\n{words}")
        name = request.get("display_name") or tool
        return await approve(f"Claude wants to use {name}", json.dumps(given, indent=2, ensure_ascii=False))

    def parse(self, event, turn):
        kind = event.get("type")
        if kind == "result":
            if event.get("is_error"):
                parts = [event.get("result"), *(event.get("errors") or [])]
                turn["error"] = " ".join(str(p) for p in parts if p) or "unknown error"
                return
            turn["done"] = True
            if event.get("session_id"):
                yield "session", event["session_id"]
        elif kind == "stream_event" and not event.get("parent_tool_use_id"):
            inner = event.get("event", {})
            if inner.get("type") == "content_block_start":
                block = inner.get("content_block", {})
                if block.get("type") == "tool_use":
                    yield "tool", f"Using {block.get('name', 'a tool')}"
                elif block.get("type") == "text" and turn.get("spoke"):
                    yield "text", "\n\n"
            elif inner.get("type") == "content_block_delta":
                delta = inner.get("delta", {})
                if delta.get("type") == "text_delta":
                    turn["spoke"] = True
                    yield "text", delta.get("text", "")

    async def models(self):
        # Claude Code has no command that lists models. These aliases always mean the latest version.
        return [{"id": m, "label": m.capitalize()} for m in ("fable", "opus", "sonnet", "haiku")]

    async def check(self):
        try:
            _, out = await _run([self.binary(), "auth", "status"], 15)
            return None if json.loads(out).get("loggedIn") else self.sign_in
        except AgentError as e:
            return str(e)
        except (OSError, ValueError, AttributeError, asyncio.TimeoutError):
            return "Could not check whether Claude Code is signed in"


class Codex(Agent):
    name = "codex"
    label = "Codex"
    sign_in = "Codex is not signed in. In a terminal on the Deck, run: codex login --device-auth"
    # Without the user's config there are no MCP servers, whose tools the sandbox does not cover.
    PERMISSIONS = {
        "read": ["--sandbox", "read-only", "--ignore-user-config", "--disable", "apps"],
        "edit": ["--sandbox", "workspace-write", "--ignore-user-config", "--disable", "apps"],
        "full": ["--dangerously-bypass-approvals-and-sandbox"],
    }

    def command(self, permission, session, model):
        args = [
            "exec", "--json", "--skip-git-repo-check", *self.PERMISSIONS[permission],
            "-c", f"developer_instructions={json.dumps(voice_prompt(permission))}",
        ]
        if permission != "full":
            args += ["-c", 'approval_policy="never"']
        if model:
            args += ["--model", model]
        return args + (["resume", session, "-"] if session else ["-"])

    def parse(self, event, turn):
        kind = event.get("type")
        item = event.get("item") or {}
        if kind == "thread.started" and event.get("thread_id"):
            turn["session"] = event["thread_id"]
        elif kind == "turn.completed":
            turn["done"] = True
            if turn.get("session"):
                yield "session", turn["session"]
        elif kind == "turn.failed":
            turn["error"] = str((event.get("error") or {}).get("message") or "unknown error")
        elif kind == "item.started" and item.get("type") == "command_execution":
            yield "tool", "Running a command"
        elif kind == "item.started" and item.get("type") == "web_search":
            yield "tool", "Searching the web"
        elif kind == "item.completed" and item.get("type") == "agent_message":
            text = item.get("text", "")
            # Progress notes repeat what the final answer says, so they are shown but not spoken.
            if item.get("phase") == "commentary":
                yield "tool", text if len(text) <= 120 else text[:119] + "…"
            elif text:
                yield "text", text + "\n\n"

    async def models(self):
        try:
            _, out = await _run([self.binary(), "debug", "models"], 20)
            return [
                {"id": m["slug"], "label": m.get("display_name") or m["slug"]}
                for m in json.loads(out)["models"] if m.get("visibility") == "list"
            ]
        except (OSError, ValueError, KeyError, TypeError, asyncio.TimeoutError) as e:
            raise AgentError("Could not get the list of Codex models") from e

    async def check(self):
        try:
            code, _ = await _run([self.binary(), "login", "status"], 15)
            return self.sign_in if code else None
        except AgentError as e:
            return str(e)
        except (OSError, asyncio.TimeoutError):
            return "Could not check whether Codex is signed in"


def _rule(action: str, effect: str, resource: str = "*") -> dict[str, str]:
    return {"action": action, "resource": resource, "effect": effect}


class OpenCode(Agent):
    name = "opencode"
    label = "OpenCode"
    AGENT = "voicemode"
    # OpenCode allows everything by default, so start from "deny". The last matching rule wins.
    READ = [
        _rule("*", "deny"),
        *(_rule(a, "allow") for a in ("read", "glob", "grep", "websearch")),
        _rule("read", "deny", "*.env"), _rule("read", "deny", "*.env.*"),
    ]
    PERMISSIONS = {
        "read": READ,
        "edit": [*READ, _rule("edit", "allow")],
        "full": [_rule("*", "allow")],
    }

    def command(self, permission, session, model):
        # OpenCode refuses to run if this agent is missing, so the rules cannot be silently skipped.
        # --standalone makes sure they reach the process; a shared server would not see them.
        args = ["run", "--standalone", "--format", "json", "--agent", self.AGENT]
        return args + (["--model", model] if model else []) + (["--session", session] if session else [])

    def environment(self, permission):
        agent = {"mode": "primary", "system": voice_prompt(permission), "permissions": self.PERMISSIONS[permission]}
        return {"OPENCODE_CONFIG_CONTENT": json.dumps({"agents": {self.AGENT: agent}})}

    def parse(self, event, turn):
        kind = event.get("type")
        part = event.get("part") or {}
        if kind == "error":
            error = event.get("error") or {}
            turn["error"] = str(error.get("message") or error.get("type") or "unknown error")
        elif kind == "text" and part.get("text"):
            yield "text", part["text"] + "\n\n"
        elif kind == "tool_use":
            yield "tool", f"Used {part.get('tool', 'a tool')}"
        elif kind == "step_finish" and part.get("reason") != "tool-calls":
            turn["done"] = True
            if event.get("sessionID"):
                yield "session", event["sessionID"]

    async def models(self):
        try:
            code, out = await _run([self.binary(), "models"], 30)
        except (OSError, asyncio.TimeoutError) as e:
            raise AgentError("Could not get the list of OpenCode models") from e
        names = [line.strip() for line in out.splitlines() if "/" in line and " " not in line.strip()]
        if code or not names:
            raise AgentError("Could not get the list of OpenCode models")
        return [{"id": n, "label": n.removeprefix("opencode/")} for n in names]


AGENTS: dict[str, Agent] = {a.name: a for a in (Claude(), Codex(), OpenCode())}


async def send_to_orca(cli: str, terminal: str, text: str) -> None:
    if not cli or not terminal:
        raise AgentError("Set the Orca command and terminal in settings first")
    cli = os.path.expanduser(cli)
    if os.path.realpath(cli) == "/usr/bin/orca":
        raise AgentError("/usr/bin/orca is the screen reader, not the Orca app's command")
    try:
        code, out = await _run([cli, "terminal", "send", "--terminal", terminal, f"--text={text}", "--enter"], 20)
    except asyncio.TimeoutError as e:
        raise AgentError("Orca did not respond") from e
    except OSError as e:
        raise AgentError(f"Could not run Orca: {e}") from e
    if code:
        raise AgentError(f"Orca could not send the message: {out.strip()[-200:]}")
