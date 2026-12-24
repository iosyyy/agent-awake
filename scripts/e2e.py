#!/usr/bin/env python3
"""End to end on a real Mac: install into a temp home, let a pretend agent work, crash and stop, uninstall.

Really asks macOS to stay awake, for a few seconds. Never touches your own hooks or another copy of
agent-awake. The real launchd job is only used with --launchd,
which is meant for CI machines."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
WITH_LAUNCHD = "--launchd" in sys.argv


def check(what: str, ok: bool) -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {what}", flush=True)
    if not ok:
        raise SystemExit(1)


def eventually(condition, seconds: float = 20) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.2)
    return False


def main() -> None:
    root = Path(os.path.realpath(tempfile.mkdtemp(prefix="agent-awake-e2e-")))
    home = root / "home"
    (home / ".claude").mkdir(parents=True)
    settings = home / ".claude" / "settings.json"
    settings.write_text('{\n  "model": "opus"\n}\n')
    for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "AGENT_AWAKE_HOME"):
        os.environ.pop(name, None)
    os.environ["HOME"] = str(home)

    from agent_awake import core, installer, lid_guard, paths

    if not WITH_LAUNCHD:
        installer.stop_watchdog = installer.start_watchdog = lambda: None
        print("note: launchd is not used (pass --launchd on a CI machine)")
    command = str(paths.home() / "bin" / "agent-awake")

    def session_pid() -> int | None:
        try:
            return json.loads((paths.home() / "session.json").read_text())["pid"]
        except (OSError, ValueError):
            return None

    def asserted(pid: int | None) -> bool:
        out = subprocess.run(["/usr/bin/pmset", "-g", "assertions"], capture_output=True, text=True).stdout
        return pid is not None and any(
            f"pid {pid}(" in line and "agent-awake" in line and "PreventUserIdleSystemSleep" in line
            for line in out.splitlines()
        )

    def agent(session: str) -> subprocess.Popen:
        """A process called `claude` that fires a prompt hook, waits for a line, then fires Stop."""
        name = root / "claude"
        if not name.exists():
            name.symlink_to("/bin/bash")

        def fire(event: str) -> str:
            payload = json.dumps({"hook_event_name": event, "session_id": session})
            return f"echo '{payload}' | '{command}' hook --agent claude"

        script = f"{fire('UserPromptSubmit')}; echo ready; read x; {fire('Stop')}; echo stopped; read x"
        process = subprocess.Popen([str(name), "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        process.stdout.readline()
        return process

    for how in ("is killed", "hangs past its time"):
        command_line = core.Keeper(keep_display_on=True).command(60 if how == "is killed" else 2)
        holder = subprocess.Popen(command_line, stdout=subprocess.PIPE, text=True)
        try:
            check("macOS agrees to a session", holder.stdout.readline() == "ok\n" and asserted(holder.pid))
            holder.send_signal(signal.SIGKILL if how == "is killed" else signal.SIGSTOP)
            check(f"macOS lets go when the holder {how}", eventually(lambda pid=holder.pid: not asserted(pid)))
        finally:
            holder.kill()
            holder.wait()

    try:
        check("install", installer.install(["claude"], False) == 0)
        check("hooks are in settings.json", "Stop" in json.loads(settings.read_text())["hooks"])

        first = agent("one")
        check("a working agent starts a power assertion", eventually(lambda: asserted(session_pid())))
        pid = session_pid()
        status = json.loads(subprocess.run([command, "status", "--json"], capture_output=True, text=True).stdout)
        check("status shows the session", 0 < status["session_remaining"] <= 3600 and not status["problem"])
        check("the agent process was recognised", status["leases"][0]["pid"] == first.pid)
        first.stdin.write("\n")
        first.stdin.flush()
        first.stdout.readline()
        check("the end of the turn releases it", eventually(lambda: not asserted(pid)))
        first.kill()

        second = agent("two")
        check("a second turn starts a new one", eventually(lambda: asserted(session_pid())))
        pid = session_pid()
        second.send_signal(signal.SIGKILL)
        second.wait()
        if not WITH_LAUNCHD:
            subprocess.run([command, "sweep"], check=True, capture_output=True)
        check("a crashed agent is noticed and released", eventually(lambda: not asserted(pid)))

        subprocess.run([command, "timer", "1h"], check=True, capture_output=True)
        check("a timer keeps it awake without an agent", eventually(lambda: asserted(session_pid())))
        pid = session_pid()
        subprocess.run([command, "timer", "off"], check=True, capture_output=True)
        check("and releases it when stopped", eventually(lambda: not asserted(pid)))
    finally:
        lid_guard.ours = lambda: False  # never the one of this Mac: it would ask for a password
        code = installer.uninstall(False)
    check("uninstall", code == 0)
    check("settings.json is back to what it was", settings.read_text() == '{\n  "model": "opus"\n}\n')
    check("nothing is left behind", not paths.home().exists() and not installer.plist_path().exists())
    print("all good")


if __name__ == "__main__":
    main()
