"""What an agent's hook does: note activity, or note that a turn ended.

Hooks run on every tool call, so they are quick, never print, never fail, and never wait long."""

from __future__ import annotations

import json
import os
import select
import sys
import time

from . import clock, engine, leases
from .agents import AGENTS
from .core import Keeper
from .log import log

ACTIVITY_EVENTS = {
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "PostToolUseFailure",
    "PermissionRequest",
    "PreCompact",
    "PostCompact",
}
TURN_END_EVENTS = {"Stop", "StopFailure", "Interrupt"}  # background tasks may still be running
SESSION_END_EVENTS = {"SessionEnd"}
STDIN_TIMEOUT_SECONDS = 2
HOOK_LOCK_WAIT_SECONDS = 3  # an activity hook gives up writing its lease after this; the next one retries
STOP_LOCK_WAIT_SECONDS = 8  # a stop hook waits longer: a lease it fails to drop lingers until it expires
SHORT_STOP_LOCK_WAIT_SECONDS = 1  # but agents give these hooks only 1.5-3 seconds in all
SHORT_STOP_EVENTS = {"SessionEnd", "Interrupt"}


def read_payload(timeout: float = STDIN_TIMEOUT_SECONDS) -> dict:
    """Read the hook payload; return as soon as it parses, never block past `timeout`."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
        fd = sys.stdin.fileno()
        raw, deadline = b"", time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([fd], [], [], left)[0]:
                break
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            raw += chunk
            try:
                payload = json.loads(raw.decode("utf-8-sig", "replace"))
                return payload if isinstance(payload, dict) else {}
            except ValueError:
                continue  # incomplete; keep reading
        payload = json.loads(raw.decode("utf-8-sig", "replace")) if raw.strip() else {}
        return payload if isinstance(payload, dict) else {}
    except (OSError, ValueError):
        return {}


def understand(agent_id: str, payload: dict, event_arg: str | None) -> tuple[str, str, object]:
    """What happened (in Claude Code's words), in which session, in which folder. Agents spell these differently."""
    agent = AGENTS[agent_id]
    named = payload.get("hook_event_name")
    if agent_id not in ("claude", "codex"):  # others run Claude Code's hooks too and call themselves by other keys
        named = named if agent.plugin else event_arg or named or payload.get("hookEventName") or payload.get("event")
    event = agent.events.get(str(named), str(named)) if named else event_arg or ""
    keys = ("session_id", "thread_id", "conversation_id", "sessionId", "conversationId")
    session = next((payload[key] for key in keys if payload.get(key)), "") or os.environ.get(agent.session_env, "")
    folder = payload.get("cwd") or os.environ.get(agent.folder_env, "")
    roots = payload.get("workspace_roots") or payload.get("workspacePaths")
    if not folder and isinstance(roots, list) and roots:
        folder = roots[0]
    return event, str(session), folder


def handle_hook(
    agent: str, payload: dict, keeper: Keeper, event_arg: str | None = None, started: float | None = None
) -> None:
    started = clock.mono() if started is None else started  # before waiting for the lock
    event, session, where = understand(agent, payload, event_arg)
    if not session:
        return
    if event in ACTIVITY_EVENTS:
        parent = os.getppid()  # before waiting for the lock
        try:
            with engine.leases_locked(HOOK_LOCK_WAIT_SECONDS):
                folder = leases.folder_name(where)
                if not leases.touch_lease(agent, session, engine.State.load().boot, parent, started, folder):
                    return
                leases.note_activity(agent, session, event, payload, started)
                if event in ("PreToolUse", "PostToolUse") and leases.is_background_bash(payload):
                    leases.note_background_call(agent, session, event)
        except engine.LockBusy:
            log(f"lock busy; {event} for {agent}-{session[:40]} skipped (the next hook retries)")
            return
        engine.reconcile(keeper, prune=False, wait=False)
    elif event in TURN_END_EVENTS or event in SESSION_END_EVENTS:
        wait = SHORT_STOP_LOCK_WAIT_SECONDS if event in SHORT_STOP_EVENTS else STOP_LOCK_WAIT_SECONDS
        try:
            with engine.leases_locked(wait):
                leases.mark_ended(agent, session, engine.State.load().boot, started)
                if not (event in TURN_END_EVENTS and leases.end_turn(agent, session, started)):
                    leases.drop_lease(agent, session, started)
        except engine.LockBusy:
            log(f"lock busy; {event} for {agent}-{session[:40]} not recorded (lease expires on its own)")
            return
        engine.reconcile(keeper, wait=False)
