"""What kept the Mac awake during the last days, and whether it slept while an agent worked.

Holds the names of agents and times, nothing about what they did. The engine writes it with the session
lock held, and only when an agent starts or stops, so a hook on every tool call costs nothing here."""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from datetime import datetime

from . import clock, paths, procs
from .log import log

KEEP_SECONDS = 8 * 24 * 3600
JOIN_SECONDS = 60  # turns of the same agent with less than this between them are one stretch
JOIN_SLEEP_SECONDS = 600  # a sleeping Mac wakes for moments; that is still the same sleep
SLEPT_SECONDS = 5  # the two clocks are read one after the other: less than this is not a sleep
LOST_SECONDS = 180  # nobody looked for this long (watchdog gone, Mac off): the work ended when last seen
CAUSE_WITHIN_SECONDS = 180

_SLEEP_LINE = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [+-]\d{4}) .*?Entering Sleep state due to '([^']+)'")
_CAUSES = (("clamshell", "lid"), ("software", "chosen"), ("idle", "idle"), ("low power", "battery"))


def wall() -> float:
    return time.time()


def _path():
    return paths.home() / "history.json"


def read() -> dict:
    """{"spans": [[agent, start, end], ...], "sleeps": [[start, end, cause], ...]}, oldest first."""
    try:
        raw = json.loads(_path().read_text(encoding="utf-8"))
        spans = [[str(a), float(b), float(c)] for a, b, c in raw["spans"]]
        sleeps = [[float(a), float(b), str(c)] for a, b, c in raw["sleeps"]]
    except (OSError, ValueError, KeyError, TypeError):
        return {"spans": [], "sleeps": []}
    return {"spans": spans, "sleeps": sleeps}


def _write(body: dict) -> None:
    oldest = wall() - KEEP_SECONDS
    body = {
        "spans": [x for x in body["spans"] if x[2] > oldest],
        "sleeps": [x for x in body["sleeps"] if x[1] > oldest],
    }
    tmp = _path().with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(body), encoding="utf-8")
        os.replace(tmp, _path())
    except OSError as exc:
        log(f"could not write {_path().name}: {exc}")  # only a record: never a reason to fail


def _add_span(body: dict, agent: str, start: float, end: float) -> None:
    if end <= start:
        return
    for span in reversed(body["spans"]):
        if span[0] == agent:
            if 0 <= start - span[2] < JOIN_SECONDS:
                span[2] = end
                return
            break
    body["spans"].append([agent, start, end])


def note(state, agents: set[str]) -> None:
    """`agents` keep the Mac awake right now. `state` is the engine's and remembers since when."""
    now, asleep = wall(), clock.asleep()
    before = state.working
    slept = asleep - state.asleep if state.asleep >= 0 else 0.0
    state.asleep = asleep
    if not before and not agents:
        return
    seen, state.seen_at = state.seen_at or now, now
    slept = slept if before and slept > SLEPT_SECONDS else 0.0
    lost = not 0 <= now - seen <= LOST_SECONDS
    if set(before) == agents and not slept and not lost:
        return
    body = read()
    cut = slept or lost
    for agent, since in before.items():
        if cut or agent not in agents:
            _add_span(body, agent, since, seen if cut else now)
    if slept:
        start, last = max(seen, now - slept), body["sleeps"][-1] if body["sleeps"] else None
        if last and 0 <= start - last[1] < JOIN_SLEEP_SECONDS:
            last[1] = now
        else:
            body["sleeps"].append([start, now, ""])
        log(f"the Mac slept for {slept:.0f} s while an agent worked")
    state.working = {agent: now if cut else before.get(agent, now) for agent in agents}
    _write(body)


def cause_in(power_log: str, start: float) -> str:
    """Why the Mac went to sleep around `start`: lid, chosen, idle, battery, or "other"."""
    best, distance = "other", float(CAUSE_WITHIN_SECONDS)
    for stamp, reason in _SLEEP_LINE.findall(power_log):
        away = abs(datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S %z").timestamp() - start)
        if away <= distance and "maintenance" not in reason.lower():
            distance = away
            best = next((name for text, name in _CAUSES if text in reason.lower()), "other")
    return best


def explain_sleeps(locked) -> None:
    """Fill in the causes that are missing, from macOS's own log. That takes seconds, so only the watchdog
    does it, and it holds the lock (`locked` makes it) only to write."""
    if not any(not cause for *_, cause in read()["sleeps"]):
        return
    try:
        power_log = procs.run(["/usr/bin/pmset", "-g", "log"], timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        power_log = ""
    with locked():
        body = read()
        for sleep in body["sleeps"]:
            sleep[2] = sleep[2] or cause_in(power_log, sleep[0])
        _write(body)


def report(state) -> dict:
    """The record with the work that is still going on; "working" says which span of an agent that is."""
    now, body = wall(), read()
    lost = not 0 <= now - (state.seen_at or now) <= LOST_SECONDS
    for agent, since in state.working.items():
        _add_span(body, agent, since, state.seen_at if lost else now)
    going_on = () if lost else state.working
    body["working"] = {agent: i for i, (agent, *_) in enumerate(body["spans"]) if agent in going_on}
    return body
