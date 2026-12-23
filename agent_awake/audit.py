"""Did the Mac sleep, or the display turn off, right after agent-awake ended or renewed a session?

Compares agent-awake's log with `pmset -g log`. Reads only."""

from __future__ import annotations

import re
import subprocess
import sys
from datetime import datetime

from . import paths, procs

STAMP = r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)"
FORMAT = "%Y-%m-%d %H:%M:%S"
OURS = re.compile(STAMP + r" .*?(ended session|renewed session|closed-display mode \w+)")
SYSTEM = re.compile(STAMP + r" [+-]\d{4} .*?(Display is turned off|Entering Sleep state due to '[^']+')")
LINK_SECONDS = 3

Event = tuple[datetime, str]


def events(text: str, pattern: re.Pattern, since: datetime) -> list[Event]:
    found = []
    for line in text.splitlines():
        match = pattern.match(line)
        if match and "Maintenance" not in match.group(2):
            when = datetime.strptime(match.group(1), FORMAT)
            if when >= since:
                found.append((when, match.group(2)))
    return found


def linked(system: list[Event], ours: list[Event]) -> list[tuple[Event, Event]]:
    return [(s, o) for s in system for o in ours if abs((s[0] - o[0]).total_seconds()) <= LINK_SECONDS]


def main(since_text: str | None) -> int:
    try:
        since = datetime.strptime(since_text or datetime.now().strftime("%Y-%m-%d 00:00:00"), FORMAT)
    except ValueError:
        print('agent-awake: --since must look like "2026-01-31 09:00:00"', file=sys.stderr)
        return 2
    try:
        own_log = (paths.home() / "log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        own_log = ""
    try:
        power_log = procs.run(["/usr/bin/pmset", "-g", "log"], timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"agent-awake: could not read the power log: {exc}", file=sys.stderr)
        return 1
    ours, system = events(own_log, OURS, since), events(power_log, SYSTEM, since)
    print(f"since {since}: {len(ours)} session change(s), {len(system)} display-off or sleep event(s)")
    pairs = linked(system, ours)
    if not pairs:
        print(f"OK: none of them within {LINK_SECONDS} s of each other")
    for (when, what), (own_when, own_what) in pairs:
        print(f"LINKED: {when:%H:%M:%S} {what}  <-  {own_when:%H:%M:%S} {own_what}")
    return 1 if pairs else 0
