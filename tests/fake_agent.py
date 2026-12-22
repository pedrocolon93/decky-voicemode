#!/usr/bin/env python3
"""Stands in for the claude, codex and opencode commands. FAKE_AGENT selects the behaviour.

The codex and opencode events are trimmed copies of real output (0.179.0 and 2.6.6).
"""
import json
import os
import sys
import time

args = sys.argv[1:]
asking = "--permission-prompt-tool" in args
prompt = json.loads(sys.stdin.readline())["message"]["content"] if asking else sys.stdin.read()
mode = os.environ.get("FAKE_AGENT", "ok")
kind = "codex" if args[0] == "exec" else "opencode" if args[0] == "run" else "claude"
resumed = {"claude": "--resume", "codex": "resume", "opencode": "--session"}[kind] in args
with open(os.environ["FAKE_AGENT_LOG"], "a") as f:
    f.write(json.dumps({"args": args, "prompt": prompt, "cwd": os.getcwd(),
                        "config": os.environ.get("OPENCODE_CONFIG_CONTENT")}) + "\n")
FIRST, SECOND = "The build passed on the first try. ", "Nothing else needs doing right now."


def out(**event):
    print(json.dumps(event), flush=True)


def delta(text):
    out(type="stream_event", event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}})


def claude():
    if mode == "login":
        out(type="result", is_error=True, result="Not logged in · Please run /login")
        sys.exit(1)
    if mode == "gone" and resumed:
        out(type="result", is_error=True, errors=["No conversation found with session ID: x"])
        sys.exit(1)
    if mode == "slow":
        delta("Starting now, this will take a very long while. ")
        time.sleep(30)
    if mode == "asks":
        out(type="control_request", request_id="r1", request={
            "subtype": "can_use_tool", "tool_name": "Bash", "input": {"command": "rm -r old\u202e"}})
        answer = json.loads(sys.stdin.readline())["response"]
        delta(f"I was told {answer['response']['behavior']} for {answer['request_id']}. ")
        out(type="result", is_error=False, result="x", session_id="sess-1")
        sys.stdin.read()  # Like Claude, stay until stdin closes.
        return
    print("not json")
    out(type="stream_event",
        event={"type": "content_block_start", "content_block": {"type": "tool_use", "name": "Read"}})
    delta(FIRST)
    delta(SECOND)
    out(type="result", is_error=False, result="x", session_id="sess-1")


def codex():
    if mode == "login":
        sys.exit("Error: Not logged in. Run `codex login` or set CODEX_API_KEY.")
    if mode == "gone" and resumed:
        sys.exit("Error: thread/resume: thread/resume failed: no rollout found for thread id x (code -32600)")
    out(type="thread.started", thread_id="sess-1")
    out(type="item.completed", item={"type": "error", "message": "Just a warning", "severity": "warning"})
    out(type="turn.started")
    if mode == "badmodel":
        out(type="turn.failed", error={"message": "The 'x' model is not supported"})
        sys.exit(1)
    out(type="item.completed", item={"type": "agent_message", "text": "I'll check first.", "phase": "commentary"})
    out(type="item.started", item={"type": "command_execution", "command": "ls"})
    out(type="item.completed", item={"type": "agent_message", "text": FIRST + SECOND, "phase": "final_answer"})
    out(type="turn.completed", usage={})


def opencode():
    if mode == "badmodel":
        out(type="error", sessionID="sess-1", error={"type": "provider.no-route", "message": "Model unavailable: x"})
        sys.exit(1)
    out(type="step_start", sessionID="sess-1", part={})
    out(type="tool_use", sessionID="sess-1", part={"tool": "read"})
    out(type="step_finish", sessionID="sess-1", part={"reason": "tool-calls"})
    out(type="text", sessionID="sess-1", part={"text": FIRST + SECOND})
    out(type="step_finish", sessionID="sess-1", part={"reason": "stop"})


{"claude": claude, "codex": codex, "opencode": opencode}[kind]()
