"""The lid guard: keeps a closed Mac awake at the moment a display is plugged in or out. Optional, needs an
administrator once.

macOS clears the closed-lid switch (lid.py) at that moment and goes to sleep at once, before anybody can set it
again. Only `pmset disablesleep` is checked before that, and only root may change it. So a small shell script runs
as root when, and only when, the file REQUEST below was just written. We write it every other second while the session
wants it and the lid is shut or an external display is connected. Waiting for the lid would be too late: people shut it
and pull the cable in the same second.

The setting blocks every kind of sleep, survives crashes and may survive a restart. So the script turns it off by
itself when the request is gone or old, at a nearly empty battery, at critical heat, when it cannot read either of
them, when it is stopped, and when the Mac starts. It reads nothing else of the user than the age of the request: no
program of the user can make it do anything else."""

from __future__ import annotations

import contextlib
import plistlib
import shlex
import subprocess
import time
from pathlib import Path

from . import paths, procs
from .log import log

LABEL = "agent-awake.lid-guard"
SCRIPT = Path("/Library/PrivilegedHelperTools/agent-awake-lid-guard")
PLIST = Path("/Library/LaunchDaemons/agent-awake.lid-guard.plist")
MARK = Path("/var/db/agent-awake-lid-guard.on")  # there while the script has turned sleep off
FRESH_SECONDS = 30  # FRESH in the script
LET_GO_SECONDS = 8  # the script looks every 2 seconds

TEXT = """#!/bin/sh
# The lid guard of agent-awake. Runs as root, started by launchd when the Mac starts and when $REQUEST changes.
# It turns sleep off while that file is fresh, and on again afterwards. It reads only the file's age.
PATH=/usr/bin:/bin:/usr/sbin:/sbin
export PATH
REQUEST=@REQUEST@
MARK=@MARK@
FRESH=30      # seconds; agent-awake writes the file every other second
LOW=5         # percent; below agent-awake's own limit, in case that failed
TOO_HOT=3     # com.apple.system.thermalpressurelevel

say() { logger -t agent-awake-lid-guard "$1"; }

# While sleep is off, macOS cannot protect the Mac by itself. So what cannot be read counts as bad.
power_is_fine() {
  charge=$(pmset -g batt) || return 1
  case $charge in
  *"'AC Power'"*) ;;
  *"'Battery Power'"* | *"'UPS Power'"*)
    percent=$(printf '%s' "$charge" | sed -n 's/.*[^0-9]\\([0-9][0-9]*\\)%.*/\\1/p' | head -1)
    [ -n "$percent" ] && [ "$percent" -gt "$LOW" ] || return 1 ;;
  *) return 1 ;;
  esac
  heat=$(notifyutil -g com.apple.system.thermalpressurelevel | sed -n 's/.* \\([0-9][0-9]*\\)$/\\1/p')
  [ -n "$heat" ] && [ "$heat" -lt "$TOO_HOT" ]
}

requested() {
  written=$(stat -f %m "$REQUEST" 2>/dev/null) || return 1
  age=$(($(date +%s) - written))
  [ "$age" -ge -5 ] && [ "$age" -le "$FRESH" ]
}

let_go() {
  [ -e "$MARK" ] || return 0
  pmset -a disablesleep 0 && rm -f "$MARK" && say "sleep is allowed again"
}

trap 'let_go; exit' TERM INT HUP

# When this fails, launchd starts the script again.
requested && power_is_fine || { let_go; exit; }
if [ ! -e "$MARK" ]; then
  pmset -g | grep -q 'SleepDisabled[[:space:]]*1' && exit 0  # somebody else's setting: leave it alone
  : >"$MARK" || exit 1
fi
pmset -a disablesleep 1 || { let_go; exit 1; }
say "no sleep while the lid is shut"
round=0
while requested; do
  sleep 2
  round=$(((round + 1) % 5))
  [ "$round" -ne 0 ] || power_is_fine || break
done
let_go
"""


class GuardError(Exception):
    """It could not be installed or removed."""


def request() -> Path:
    return paths.home() / "lid-request"


def script_text() -> str:
    return TEXT.replace("@REQUEST@", shlex.quote(str(request()))).replace("@MARK@", shlex.quote(str(MARK)))


def plist_text() -> str:
    job = {
        "Label": LABEL,
        "ProgramArguments": ["/bin/sh", str(SCRIPT)],
        "RunAtLoad": True,  # the setting may have survived a crash of the Mac
        "WatchPaths": [str(request())],
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 2,
    }
    return plistlib.dumps(job).decode()


def installed() -> str:
    """ "yes", "no", or "broken": from another version, listening to another user, or launchd does not know it."""
    try:
        there = SCRIPT.read_text(encoding="utf-8"), PLIST.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return "broken" if SCRIPT.exists() or PLIST.exists() else "no"
    return "yes" if there == (script_text(), plist_text()) and _loaded() else "broken"


def _loaded() -> bool:
    """The user can switch it off in System Settings, under Login Items."""
    return procs.run(["/bin/launchctl", "print", f"system/{LABEL}"], timeout=10).returncode == 0


def ours() -> bool:
    """False when it listens to another user or another copy of agent-awake: an uninstall must leave that one alone."""
    try:
        return f"\nREQUEST={shlex.quote(str(request()))}\n" in SCRIPT.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False


def holds() -> bool:
    return MARK.exists()


def ask(wanted: bool) -> None:
    """Has to be repeated: a request is only good for some seconds."""
    if not wanted:
        with contextlib.suppress(FileNotFoundError):
            request().unlink()
            log("lid guard: no longer needed")
        return
    if not SCRIPT.exists():
        return
    fresh = not request().exists()
    try:
        request().write_text("awake\n", encoding="utf-8")
    except OSError as exc:
        log(f"lid guard: could not write the request: {exc}")
        return
    if fresh:
        log("lid guard: asked to keep the closed Mac awake")


def run_out() -> None:
    """Not needed right now, but do not withdraw it: it holds for the rest of its 30 seconds. The lid may be shut just
    after the display was unplugged."""
    with contextlib.suppress(OSError):
        if abs(time.time() - request().stat().st_mtime) > FRESH_SECONDS:
            ask(False)


def wait_until_released() -> None:
    """While it holds, turning the closed-lid switch off does not let a closed Mac sleep."""
    for _ in range(LET_GO_SECONDS * 5):
        if not holds():
            return
        time.sleep(0.2)
    log("lid guard: still holds; it lets go by itself")


def _as_admin(command: str, prompt: str) -> None:
    """macOS asks for the password in its own window; we never see it."""
    script = "do shell script (item 1 of argv) with prompt (item 2 of argv) with administrator privileges"
    lines = ["-e", "on run argv", "-e", script, "-e", "end run"]
    try:
        done = procs.run(["/usr/bin/osascript", *lines, command, prompt], timeout=170)
    except subprocess.TimeoutExpired:
        raise GuardError("nobody entered a password; nothing was changed") from None
    if done.returncode != 0:
        cancelled = "-128" in done.stderr
        raise GuardError("cancelled; nothing was changed" if cancelled else done.stderr.strip() or "macOS refused")


def _put(path: Path, text: str, mode: str) -> str:
    new = shlex.quote(f"{path}.new")
    return (
        f"printf %s {shlex.quote(text)} > {new} && chown root:wheel {new} && chmod {mode} {new}"
        f" && mv -f {new} {shlex.quote(str(path))}"
    )


def install_command() -> str:
    """Everything root does, in one piece: no file of the user is run or copied. All of it, or nothing."""
    plist, script = shlex.quote(str(PLIST)), shlex.quote(str(SCRIPT))
    return "\n".join(
        (
            "PATH=/usr/bin:/bin:/usr/sbin:/sbin; umask 022",
            f"launchctl bootout system/{LABEL} 2>/dev/null",
            f"mkdir -p {shlex.quote(str(SCRIPT.parent))} || exit 1",
            f"{{ {_put(SCRIPT, script_text(), '755')}; }} || exit 1",
            f"{{ {_put(PLIST, plist_text(), '644')}; }} || exit 1",
            # The old job may need a moment to go.
            f"launchctl enable system/{LABEL}",
            f"for i in 1 2 3 4 5 6; do launchctl bootstrap system {plist} && exit 0; sleep 1; done",
            f"rm -f {script} {plist}; exit 1",
        )
    )


def remove_command() -> str:
    mark = shlex.quote(str(MARK))
    return "\n".join(
        (
            "PATH=/usr/bin:/bin:/usr/sbin:/sbin",
            f"launchctl bootout system/{LABEL} 2>/dev/null",
            f"if [ -e {mark} ]; then pmset -a disablesleep 0 && rm -f {mark} || exit 1; fi",
            f"rm -f {shlex.quote(str(SCRIPT))} {shlex.quote(str(PLIST))}",
        )
    )


def allow(prompt: str = "") -> None:
    paths.ensure_home()
    _as_admin(
        install_command(), prompt or "agent-awake wants to keep your closed Mac awake when a display comes or goes."
    )
    if installed() != "yes":
        raise GuardError("macOS reported success, but the lid guard is not there")


def remove(prompt: str = "") -> None:
    if installed() == "no" and not holds():
        return
    ask(False)
    _as_admin(remove_command(), prompt or "agent-awake wants to remove its lid guard.")
