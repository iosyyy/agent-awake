"""What an agent is doing right now, and whether it waits for the user.

Only the kind of work is kept ("command", "edit"), never the command, the file or the question."""

from __future__ import annotations

import hashlib
import json

from . import procs
from .agents import AGENTS

APPROVAL, ANSWER = "approval", "answer"
SIBLINGS_SECONDS = 3  # tool calls of one step may start together; a later one is a new step, so the wait is over
_ASKING_TOOLS = {"AskUserQuestion", "ExitPlanMode", "request_user_input"}
_KINDS = {
    "command": ("Bash", "BashOutput", "shell", "local_shell", "exec_command", "write_stdin"),
    "edit": ("Edit", "MultiEdit", "Write", "NotebookEdit", "apply_patch"),
    "read": ("Read", "NotebookRead", "LS", "view_image"),
    "search": ("Grep", "Glob", "WebSearch", "WebFetch", "ToolSearch", "web_search"),
}
_KIND_OF = {tool: kind for kind, tools in _KINDS.items() for tool in tools}


def _call(payload: dict) -> str:
    """Tells one tool call from another without keeping what is in it."""
    tool = str(payload.get("tool_name"))
    if tool in _ASKING_TOOLS:
        return tool  # its input comes back with the answers added
    content = json.dumps([tool, payload.get("tool_input")], sort_keys=True, default=str)
    return hashlib.sha256(content.encode()).hexdigest()[:12]


def note(lease, event: str, payload: dict, started: float) -> bool:
    """Bring the lease up to date. True when the agent began or stopped waiting for the user."""
    tool, before = payload.get("tool_name"), lease.waiting
    # A session can have helpers that go on while one of them, or the main agent, waits.
    who, what = str(payload.get("agent_id") or ""), _call(payload) if tool else ""
    if event == "PermissionRequest" or (event == "PreToolUse" and tool in _ASKING_TOOLS):
        if not lease.waiting:
            lease.waiting_since = started
            if tool == "Bash" and lease.pid is not None:
                table = procs.process_table()
                lease.waiting_shells = tuple(p for p, _ in procs.marked_task_shells(lease.agent, lease.pid, table))
        lease.waiting, lease.waiting_for = ANSWER if tool in _ASKING_TOOLS else APPROVAL, (who, what)
    elif lease.waiting and started >= lease.waiting_since:  # hooks can overtake each other
        same_agent, same_call = who == lease.waiting_for[0], what == lease.waiting_for[1]
        if (
            event == "UserPromptSubmit"
            or (event == "PreToolUse" and same_agent and started - lease.waiting_since > SIBLINGS_SECONDS)
            or (event in ("PostToolUse", "PostToolUseFailure") and same_agent and same_call)
        ):
            lease.waiting, lease.waiting_since, lease.waiting_for = "", 0.0, ("", "")
    if "PreToolUse" in AGENTS[lease.agent].events.values():  # the others only report when a tool is done
        if event == "PreToolUse":
            lease.doing = _KIND_OF.get(str(tool), "")
        elif event in ("UserPromptSubmit", "PostToolUse", "PostToolUseFailure"):
            lease.doing = "think"
    return lease.waiting != before


def was_answered(lease, table: dict) -> bool:
    """No hook tells that the user said yes, only that the tool is done, and a command can run for long.
    A shell that was not there when the agent asked is that command."""
    if lease.waiting != APPROVAL or lease.doing != "command" or lease.pid is None:
        return False
    shells = {pid for pid, _ in procs.marked_task_shells(lease.agent, lease.pid, table)}
    return bool(shells - set(lease.waiting_shells))
