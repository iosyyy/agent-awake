"""Looking at processes: which one is the agent, and is it still the same one?"""

from __future__ import annotations

import os
import re
import subprocess
from typing import NamedTuple

from .agents import AGENTS, Agent

PID_MAX = 2**31 - 1
# The same date strings in hooks and under launchd, also after the Mac moves to another time zone.
C_LOCALE = {**os.environ, "LC_ALL": "C", "LANG": "C", "TZ": "UTC"}
SCRIPT_RUNTIMES = {"node", "bun", "deno"}
SHELLS = {"zsh", "bash", "sh", "dash", "ksh", "fish"}
# npm / bun installs: the agent runs as a script from one of these packages. Others are known by name.
WRAPPED_AGENT_PATTERNS = {
    "claude": re.compile(r"(@anthropic-ai/claude-code/|/claude-code/cli\.m?js|/bin/claude(\s|$))"),
    "codex": re.compile(r"(@openai/codex/|/codex-cli/|/bin/codex(\.js)?(\s|$))"),
}
# Claude Code runs every Bash tool command in a shell that sources its snapshot (any config dir).
CLAUDE_TASK_SHELL = re.compile(r"(?:^|\s)(?:source|\.)\s+['\"]?\S*/shell-snapshots/snapshot-(?:zsh|bash|sh)-")


def run(args: list[str], timeout: float, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """Run a system command (absolute path) and capture its output.

    close_fds=False makes subprocess use posix_spawn instead of fork + exec. A forked Python child
    runs system-library fork handlers with our stderr still attached, and some macOS setups print a
    "MallocStackLogging" line there for every fork, which grows the watchdog's stderr file without
    limit. It is faster too. Nothing leaks: Python opens files non-inheritable."""
    return subprocess.run(
        args,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        close_fds=False,
    )


class Proc(NamedTuple):
    ppid: int
    path: str  # executable path (may contain spaces)
    start: str  # start time in the C locale, guards against pid reuse
    pgid: int = 0  # process group; 0 when unknown


class PsFailed(Exception):
    """ps itself did not work, which says nothing about the process."""


def _parse_ps_line(line: str) -> tuple[int, Proc] | None:
    parts = line.split(None, 8)  # pid, ppid, pgid, 5 lstart tokens, path
    if len(parts) == 9 and parts[0].isdigit() and parts[1].isdigit() and parts[2].isdigit():
        return int(parts[0]), Proc(int(parts[1]), parts[8].strip(), " ".join(parts[3:8]), int(parts[2]))
    return None


def _ps(args: list[str]) -> str | None:
    """ps output; "" when it ran but matched nothing; None when ps itself failed."""
    try:
        out = run(["/bin/ps", *args], timeout=3, env=C_LOCALE)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode not in (0, 1) or (out.returncode == 1 and out.stderr.strip()):
        return None  # 1 with no message just means "no such process"
    return out.stdout


def process_table() -> dict[int, Proc]:
    table = {}
    for line in (_ps(["-axo", "pid=,ppid=,pgid=,lstart=,comm="]) or "").splitlines():
        parsed = _parse_ps_line(line)
        if parsed:
            table[parsed[0]] = parsed[1]
    return table


def proc_info(pid: int) -> Proc | None:
    """One process, cheaper than a full table. None = no such process; PsFailed = could not tell."""
    out = _ps(["-o", "pid=,ppid=,pgid=,lstart=,comm=", "-p", str(pid)])
    if out is None:
        raise PsFailed
    for line in out.splitlines():
        parsed = _parse_ps_line(line)
        if parsed and parsed[0] == pid:
            return parsed[1]
    return None


def command_line(pid: int) -> str:
    return _ps(["-o", "command=", "-p", str(pid)]) or ""


def runs(pid: int, program: str) -> bool | None:
    """Is `program` part of that process's command line? None = ps could not tell."""
    out = _ps(["-o", "command=", "-p", str(pid)])
    return None if out is None else program in out


def valid_pid(value) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if 1 < number <= PID_MAX else None


def pid_alive(pid: int, path: str | None, start: str | None, table: dict[int, Proc] | None) -> bool:
    if valid_pid(pid) is None:
        return False
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, OverflowError):
        return False
    except PermissionError:
        pass
    if table is not None and pid in table:
        proc = table[pid]
        if path and proc.path != path:
            return False
        if start and proc.start != start:
            return False
    return True


def same_process(pid: int, path: str | None, start: str | None) -> bool:
    """Is `pid` still the very process that was recorded (not a reused pid)?
    When ps cannot answer, fall back to "the pid exists" rather than forgetting it."""
    try:
        info = proc_info(pid)
    except PsFailed:
        return pid_alive(pid, None, None, None)
    return info is not None and (not path or info.path == path) and (not start or info.start == start)


def runs_script_of(agent: Agent, cmd: str) -> bool:
    if agent.id in WRAPPED_AGENT_PATTERNS:
        return WRAPPED_AGENT_PATTERNS[agent.id].search(cmd) is not None
    names = "|".join(re.escape(name) for name in agent.names)
    return re.search(rf"\s\S*/(?:{names})(?:\.[cm]?js|\.py)?(?:\s|$)", cmd) is not None


def is_agent_process(agent: Agent, pid: int, proc: Proc) -> bool:
    path = proc.path.lower()
    name = os.path.basename(path)
    if name in agent.names:
        return True
    # A native installer (~/.local/share/claude/versions/<version>), or a helper inside the agent's app.
    if any(f"/{own}/versions/" in path or f"/{own}.app/" in path for own in agent.names):
        return True
    if name in SCRIPT_RUNTIMES or name.startswith("python"):
        return runs_script_of(agent, command_line(pid).lower())
    return False


def find_agent_process(agent_id: str, start_pid: int, table: dict[int, Proc]) -> tuple[int, Proc] | None:
    """Walk up from the hook process to the nearest ancestor that is the agent."""
    agent = AGENTS[agent_id]
    if agent.plugin:  # started by the agent itself, whatever its process is called
        return (start_pid, table[start_pid]) if start_pid in table else None
    pid, seen = start_pid, set()
    while pid > 1 and pid not in seen and pid in table:
        seen.add(pid)
        proc = table[pid]
        if is_agent_process(agent, pid, proc):
            return pid, proc
        pid = proc.ppid
    return None


def children(pid: int, table: dict[int, Proc]) -> dict[int, Proc]:
    return {child: proc for child, proc in table.items() if proc.ppid == pid}


def is_task_shell_command(cmd: str) -> bool:
    return "SNAPSHOT_FILE=" not in cmd and CLAUDE_TASK_SHELL.search(cmd) is not None


def marked_task_shells(agent: str, agent_pid: int, table: dict[int, Proc]) -> tuple:
    """Claude task shells (snapshot-sourcing shells) still running under the agent. Codex shares one
    app-server across threads, so its shells cannot be told apart per session."""
    if agent != "claude":
        return ()
    found = []
    for pid, proc in children(agent_pid, table).items():
        if os.path.basename(proc.path).lower() in SHELLS and is_task_shell_command(command_line(pid)):
            found.append((pid, proc.start))
    return tuple(sorted(found))
