"""Leases: one small file per agent session that is working right now.

A lease names the agent process, when it was last active, and any background tasks it left running.
The user's own timer is a lease too: it has no process, only an end (see timer.py).
The Mac is kept awake while at least one lease is live. Callers that change leases hold the lock."""

from __future__ import annotations

import calendar
import contextlib
import json
import math
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from . import activity, clock, paths, procs
from .log import log

LEASE_TTL_SECONDS = 3600  # a lease without activity for this long is stale
VERIFY_EVERY_SECONDS = 60  # check that a pid is still the same process at most this often
REDISCOVER_EVERY_SECONDS = 60  # retry finding an unknown agent process at most this often
BACKGROUND_MAX_SECONDS = 2 * 3600  # background tasks keep the Mac awake at most this long after a turn
REBOOT_SLACK_SECONDS = 60  # the monotonic clock only goes backwards across a reboot
UNREADABLE_GRACE_SECONDS = 120  # a torn lease may belong to a live agent whose hook was killed mid-write
LEASE_BYTES = 2048  # fixed size, so an in-place refresh overwrites without ever truncating
FOLDER_CHARS = 100
TIMER_MAX_SECONDS = 24 * 3600
ANY_BOOT = "*"  # placeholder lease for a torn file: no boot to compare


def num(value, default: float) -> float:
    try:
        number = float(value)
        return number if math.isfinite(number) else default
    except (TypeError, ValueError, OverflowError):
        return default


@dataclass
class Lease:
    path: Path
    agent: str
    session: str
    pid: int | None
    process_path: str | None
    process_start: str | None
    boot: str
    touched: float  # monotonic
    rediscover_after: float  # monotonic; only for leases without a known pid
    verified_at: float = -1e18  # monotonic time the pid's identity was last confirmed
    tasks: tuple = ()  # ((pid, start), ...) background tasks the agent started
    tasks_until: float = -1e18  # monotonic cap: tasks keep the Mac awake at most until then
    stopped: bool = False  # the agent's turn ended; only its tasks (if any) keep the lease alive
    pre_children: tuple = ()  # agent's children just before a background Bash call
    folder: str = ""  # name of the folder the agent works in, to tell agents apart in the status
    until: float = 0.0  # only for the timer: monotonic end
    length: float = 0.0  # only for the timer: how long it was set for
    began: float = -1e18  # monotonic start of this turn
    waiting: str = ""  # "approval" or "answer" while the agent waits for the user (see activity.py)
    waiting_since: float = 0.0  # monotonic
    waiting_for: tuple = ("", "")  # which helper asked, and a fingerprint of the tool call
    waiting_shells: tuple = ()  # the agent's shells when it asked (see activity.was_answered)
    doing: str = ""  # the kind of work: "command", "edit", "read", "search", "think" or unknown

    def body(self) -> dict:
        return {
            "agent": self.agent,
            "session": self.session,
            "pid": self.pid,
            "process_path": self.process_path,
            "process_start": self.process_start,
            "boot": self.boot,
            "touched": self.touched,
            "rediscover_after": self.rediscover_after,
            "verified_at": self.verified_at,
            "tasks": [list(item) for item in self.tasks],
            "tasks_until": self.tasks_until,
            "stopped": self.stopped,
            "pre_children": list(self.pre_children),
            "folder": self.folder,
            "until": self.until,
            "length": self.length,
            "began": self.began,
            "waiting": self.waiting,
            "waiting_since": self.waiting_since,
            "waiting_for": list(self.waiting_for),
            "waiting_shells": list(self.waiting_shells),
            "doing": self.doing,
        }


def _background(value) -> tuple:
    items = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, list) and len(item) == 2 and procs.valid_pid(item[0]) and isinstance(item[1], str):
                items.append((procs.valid_pid(item[0]), item[1]))
    return tuple(items)


def _pair(value) -> tuple:
    return tuple(str(x) for x in value) if isinstance(value, list) and len(value) == 2 else ("", "")


def lease_path(agent: str, session: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", session)[:120] or "unknown"
    return paths.leases_dir() / f"{agent}-{safe}.json"


def read_lease(path: Path) -> Lease | None:
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    return Lease(
        path,
        str(raw.get("agent", "?")),
        str(raw.get("session", "?")),
        procs.valid_pid(raw.get("pid")),
        raw.get("process_path") if isinstance(raw.get("process_path"), str) else None,
        raw.get("process_start") if isinstance(raw.get("process_start"), str) else None,
        str(raw.get("boot", "")),
        num(raw.get("touched"), -1e18),
        num(raw.get("rediscover_after"), -1e18),
        num(raw.get("verified_at"), -1e18),
        _background(raw.get("tasks")),
        num(raw.get("tasks_until"), -1e18),
        raw.get("stopped") is True,
        tuple(p for p in (procs.valid_pid(x) for x in raw.get("pre_children") or [] if not isinstance(x, bool)) if p),
        raw["folder"][:FOLDER_CHARS] if isinstance(raw.get("folder"), str) else "",
        num(raw.get("until"), 0.0),
        num(raw.get("length"), 0.0),
        num(raw.get("began"), num(raw.get("touched"), -1e18)),
        raw["waiting"] if raw.get("waiting") in ("approval", "answer") else "",
        num(raw.get("waiting_since"), 0.0),
        _pair(raw.get("waiting_for")),
        tuple(p for p in (procs.valid_pid(x) for x in raw.get("waiting_shells") or []) if p),
        raw["doing"][:20] if isinstance(raw.get("doing"), str) else "",
    )


def read_leases(drop_unreadable: bool = False) -> list[Lease]:
    """Only callers holding the lock may drop unreadable files (others might see a write in progress).
    A recently written unreadable file is kept and counts as a live agent until the grace runs out."""
    leases = []
    for path in sorted(paths.leases_dir().glob("*.json")):
        lease = read_lease(path)
        if lease is not None:
            leases.append(lease)
            continue
        try:
            age = time.time() - path.stat().st_mtime
        except OSError:
            continue
        if age < 0 and drop_unreadable:
            with contextlib.suppress(OSError):
                os.utime(path)  # dated in the future (the clock was set back): start its grace period now
        if age < UNREADABLE_GRACE_SECONDS:
            leases.append(Lease(path, "?", path.stem, None, None, None, ANY_BOOT, clock.mono(), -1e18))
        elif drop_unreadable:
            log(f"drop unreadable lease {path.name}")
            path.unlink(missing_ok=True)
    return leases


def _lease_bytes(lease: Lease) -> bytes:
    data = json.dumps(lease.body()).encode()
    if len(data) < LEASE_BYTES:
        data += b" " * (LEASE_BYTES - len(data))  # JSON allows trailing whitespace
    return data  # an oversized body stays as is and is always written by replace


def _replace_lease(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def write_lease(lease: Lease, in_place: bool) -> None:
    data = _lease_bytes(lease)
    fixed = len(data) == LEASE_BYTES
    if in_place and fixed and lease.path.exists() and lease.path.stat().st_size == LEASE_BYTES:
        # One pwrite of the same length over the same inode: no truncation, so a reader sees the old
        # or the new body, and the directory is not touched, so the watchdog is not woken.
        written = -1
        try:
            fd = os.open(lease.path, os.O_WRONLY)
            try:
                written = os.pwrite(fd, data, 0)
            finally:
                os.close(fd)
        except OSError as exc:
            log(f"in-place lease write failed ({exc}); replacing")
        if written == LEASE_BYTES:
            return
        # Short or failed write: never leave a half-updated body behind.
    _replace_lease(lease.path, data)


def tasks_alive(lease: Lease, now: float, table: dict[int, procs.Proc] | None) -> bool:
    return now < lease.tasks_until and any(procs.pid_alive(pid, None, start, table) for pid, start in lease.tasks)


def lease_is_live(lease: Lease, now: float, boot: str, table: dict[int, procs.Proc] | None) -> bool:
    if boot and lease.boot not in (boot, ANY_BOOT):
        return False  # from before a reboot
    if lease.until:  # a timer; the second half catches a restart that the boot id did not reveal
        return now < lease.until <= lease.touched + TIMER_MAX_SECONDS and lease.touched <= now + REBOOT_SLACK_SECONDS
    if tasks_alive(lease, now, table):
        return True  # background work keeps it alive whatever the agent itself does
    if lease.stopped:
        return False  # the turn ended and no task is left
    if now - lease.touched > LEASE_TTL_SECONDS or lease.touched > now + REBOOT_SLACK_SECONDS:
        return False
    if lease.pid is not None and not procs.pid_alive(lease.pid, lease.process_path, lease.process_start, table):
        return False
    return True


def prune_leases(now: float, boot: str, table: dict[int, procs.Proc]) -> list[Lease]:
    """`table` is taken before the lock, so hooks do not wait for ps. A process missing from it still
    counts as alive while its pid exists."""
    live = []
    for lease in read_leases(drop_unreadable=True):
        if lease_is_live(lease, now, boot, table):
            if table and lease.tasks:
                running = tuple(t for t in lease.tasks if procs.pid_alive(t[0], None, t[1], table))
                if running != lease.tasks:  # finished tasks would wake the watchdog forever (ESRCH)
                    lease.tasks = running
                    write_lease(lease, in_place=True)
            live.append(lease)
        else:
            log(f"drop stale lease {lease.path.name} (pid={lease.pid})")
            lease.path.unlink(missing_ok=True)
    prune_ended(now)
    return live


def folder_name(cwd) -> str:
    """The project's name rather than its path. A Claude Code worktree is named after its repository."""
    if not isinstance(cwd, str):
        return ""
    return os.path.basename(cwd.split("/.claude/worktrees/")[0].rstrip("/"))[:FOLDER_CHARS]


def touch_lease(
    agent: str,
    session: str,
    boot: str,
    parent: int | None = None,
    started: float | None = None,
    folder: str = "",
) -> bool:
    """Returns False when no lease was written (orphaned hook, or activity older than the last stop)."""
    if parent is not None and (parent <= 1 or os.getppid() != parent):
        # Our parent changed while we waited for the lock: the agent exited and we were orphaned.
        # Writing a lease now would describe a process that no longer exists.
        log(f"agent exited before its hook ran; no lease for {agent}-{session[:40]}")
        return False
    if started is not None and started < ended_at(agent, session, boot):
        return False  # this hook belongs to a turn whose stop already ran
    path = lease_path(agent, session)
    now = clock.mono()
    existing = read_lease(path) if path.exists() else None
    # When the hook fired, not when it got the lock: the Stop that follows compares itself with this,
    # and an activity hook that waited would otherwise look newer than that Stop and outlive it.
    touched = now if started is None else min(started, now)
    if existing is not None and existing.boot == boot:
        touched = max(touched, min(existing.touched, now))
    if existing is not None and existing.boot == boot:
        # Full identity check (one ps) at most once a minute; in between only "is the pid alive".
        # Trade-off: a crash + same-path pid reuse + resume inside that minute is caught by the next check.
        recently_verified = now - existing.verified_at < VERIFY_EVERY_SECONDS
        known = existing.pid is not None and (
            procs.pid_alive(existing.pid, None, None, None)
            if recently_verified
            else procs.same_process(existing.pid, existing.process_path, existing.process_start)
        )
        unknown_and_waiting = existing.pid is None and now < existing.rediscover_after
        if known or unknown_and_waiting:
            existing.touched = touched
            existing.folder = existing.folder or folder  # the first one: agents change directory as they work
            existing.stopped = False  # active again; recorded tasks stay recorded
            if known and not recently_verified:
                existing.verified_at = now
            write_lease(existing, in_place=True)
            return True
    # New lease, a resumed session in a new process, or time to look for an unknown agent again.
    paths.leases_dir().mkdir(parents=True, exist_ok=True)
    table = procs.process_table()
    if not table and existing is not None and existing.pid is not None:
        existing.touched = touched  # ps failed: keep the identity we had rather than erase it
        write_lease(existing, in_place=True)
        return True
    found = procs.find_agent_process(agent, os.getppid(), table)
    lease = Lease(
        path,
        agent,
        session,
        found[0] if found else None,
        found[1].path if found else None,
        found[1].start if found else None,
        boot,
        touched,
        -1e18 if found else now + REDISCOVER_EVERY_SECONDS,
        now if found else -1e18,
        folder=(existing.folder if existing is not None else "") or folder,
        began=existing.began if existing is not None and existing.boot == boot else touched,
    )
    pid_changed = existing is None or existing.pid != lease.pid
    if existing is not None:
        lease.tasks, lease.tasks_until = existing.tasks, existing.tasks_until  # never forget running tasks
        if existing.boot == boot:
            lease.waiting, lease.waiting_since = existing.waiting, existing.waiting_since
            lease.waiting_for, lease.waiting_shells = existing.waiting_for, existing.waiting_shells
            lease.doing = existing.doing
    if agent == "codex" and lease.process_start:
        _note_codex(lease.process_start)
    write_lease(lease, in_place=not pid_changed)  # a new pid must wake the watchdog to watch it
    if pid_changed:
        log(f"{'new' if existing is None else 'refreshed'} lease {path.name} pid={lease.pid}")
    return True


def codex_started() -> float:
    """When the newest Codex that ever ran our hooks was started (seconds since 1970); 0 when none did."""
    with contextlib.suppress(OSError, ValueError):
        body = json.loads((paths.home() / "codex.json").read_text(encoding="utf-8"))
        return num(body.get("started"), 0.0) if isinstance(body, dict) else 0.0
    return 0.0


def _note_codex(start: str) -> None:
    with contextlib.suppress(OSError, ValueError):
        started = calendar.timegm(time.strptime(start, "%a %b %d %H:%M:%S %Y"))  # see procs.C_LOCALE
        if started > codex_started():
            (paths.home() / "codex.json").write_text(json.dumps({"started": started}), encoding="utf-8")


def note_activity(agent: str, session: str, event: str, payload: dict, started: float) -> None:
    path = lease_path(agent, session)
    lease = read_lease(path)
    if lease is None:
        return
    before = lease.body()
    # Replacing the file wakes whoever watches the directory: the app shows a waiting agent at once.
    news = activity.note(lease, event, payload, started)
    if lease.body() != before:
        write_lease(lease, in_place=not news)


def is_background_bash(payload: dict) -> bool:
    tool_input = payload.get("tool_input")
    if payload.get("tool_name") != "Bash" or not isinstance(tool_input, dict):
        return False
    return tool_input.get("run_in_background") is True


def note_background_call(agent: str, session: str, event: str) -> None:
    """Around a background Bash call, the agent's new child is the task, even if it later execs."""
    if agent != "claude":
        return
    path = lease_path(agent, session)
    lease = read_lease(path) if path.exists() else None
    if lease is None or lease.pid is None:
        return
    table = procs.process_table()
    if not table:
        return
    now_children = procs.children(lease.pid, table)
    if event == "PreToolUse":
        lease.pre_children = tuple(sorted(now_children))
        write_lease(lease, in_place=True)
        return
    mine, pid = set(), os.getpid()  # this hook and its ancestors are children of the agent too
    while pid > 1 and pid in table and pid not in mine:
        mine.add(pid)
        pid = table[pid].ppid
    new = [
        (child, proc.start)
        for child, proc in now_children.items()
        if child not in set(lease.pre_children)
        and child not in mine
        and proc.pgid in (0, child)  # task shells are spawned detached: they lead their own group
        and procs.is_task_shell_command(procs.command_line(child))  # still the snapshot shell right after spawning
    ]
    if not new:
        return
    lease.tasks = tuple(sorted(set(lease.tasks) | set(new)))
    lease.tasks_until = clock.mono() + BACKGROUND_MAX_SECONDS
    lease.pre_children = ()
    write_lease(lease, in_place=False)  # a directory event, so the watchdog starts watching the task
    log(f"background task(s) {[p for p, _ in new]} recorded for {path.name}")


def end_turn(agent: str, session: str, started: float) -> bool:
    """At the end of a turn keep the lease only for still-running background tasks.
    Returns True when the lease was kept (or must not be touched)."""
    path = lease_path(agent, session)
    lease = read_lease(path) if path.exists() else None
    if lease is None:
        return False
    if lease.touched > started:
        return True  # a newer turn's activity got the lock first; this Stop is stale
    table = procs.process_table()
    if not table:
        log(f"ps failed at turn end; keeping {path.name} for the next sweep")
        return True
    now = clock.mono()
    alive = tuple(t for t in lease.tasks if now < lease.tasks_until and procs.pid_alive(t[0], None, t[1], table))
    marked = ()
    if lease.pid is not None and procs.pid_alive(lease.pid, lease.process_path, lease.process_start, table):
        marked = procs.marked_task_shells(agent, lease.pid, table)  # only from the very agent process
    tasks = tuple(sorted(set(alive) | set(marked)))
    if not tasks:
        return False
    lease.tasks, lease.stopped, lease.waiting, lease.doing = tasks, True, "", ""
    if set(marked) - set(alive) or lease.tasks_until < now:
        lease.tasks_until = now + BACKGROUND_MAX_SECONDS
    write_lease(lease, in_place=False)
    log(f"turn ended with {len(tasks)} background task(s); lease {path.name} kept for them")
    return True


def ended_path(agent: str, session: str) -> Path:
    return paths.ended_dir() / lease_path(agent, session).name


def mark_ended(agent: str, session: str, boot: str, started: float) -> None:
    """Remember when this session's latest stop event fired, so an activity hook of the same turn
    that runs later (hooks are async) cannot bring the lease back. Caller holds the lock."""
    path = ended_path(agent, session)
    previous = ended_at(agent, session, boot)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"boot": boot, "at": max(started, previous)}))
    os.replace(tmp, path)


def ended_at(agent: str, session: str, boot: str) -> float:
    try:
        body = json.loads(ended_path(agent, session).read_text())
    except (OSError, ValueError):
        return -1e18
    if not isinstance(body, dict) or body.get("boot") != boot:
        return -1e18
    return num(body.get("at"), -1e18)


def prune_ended(now: float) -> None:
    folder = paths.ended_dir()
    if not folder.is_dir():
        return
    for path in folder.glob("*.json"):
        try:
            body = json.loads(path.read_text())
            stale = not isinstance(body, dict) or now - num(body.get("at"), -1e18) > LEASE_TTL_SECONDS
        except (OSError, ValueError):
            stale = True
        if stale:
            path.unlink(missing_ok=True)


def drop_lease(agent: str, session: str, started: float) -> None:
    path = lease_path(agent, session)
    lease = read_lease(path) if path.exists() else None
    if lease is not None and lease.touched > started:
        return  # the session is already working again; this end is stale
    if path.exists():
        path.unlink(missing_ok=True)
        log(f"released lease {path.name}")
