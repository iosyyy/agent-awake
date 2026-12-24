"""Keep a closed MacBook awake while a session runs: turn the kernel's switch (lid.py) on, and above all off again.

The switch outlives the program that set it, so a marker file is written before it is turned on and removed
only after it is off. Whoever finds the marker without a reason to stay awake turns the switch off: a hook,
the watchdog (launchd starts it again when it dies) or `uninstall`. A restart of the Mac clears the switch too.

macOS's power daemon writes the same switch: it clears it a few seconds after the lid was opened, and when
an external display comes or goes. So while it is wanted, the watchdog sets it again every other second. With
the lid shut the Mac falls asleep before that; only the optional lid guard (lid_guard.py) prevents it.

macOS uses the switch for a closed Mac with an external display, too. Turning it off there would put the
Mac to sleep under the user's hands, so with an external display connected it is left alone, and one of
ours is turned off once the display is gone."""

from __future__ import annotations

import json
import os

from . import clock, lid, lid_guard, paths
from .log import log

CHECK_SECONDS = 50  # how often a pass sets the switch again; the watchdog does it far more often


def _marker():
    return paths.home() / "lid.json"


def is_on() -> bool:
    """Did we turn it on, and not off again yet?"""
    return _marker().exists()


def _marked_boot() -> str:
    try:
        return json.loads(_marker().read_text(encoding="utf-8"))["boot"]
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def _from_another_boot(boot: str) -> bool:
    marked = _marked_boot()  # in doubt it is from now
    return bool(boot and marked and marked != boot)


def turn_on(boot: str) -> str:
    """Returns what went wrong, or an empty string."""
    was_on = is_on()
    try:
        if not (boot and _marked_boot() == boot):
            tmp = _marker().with_suffix(".tmp")
            tmp.write_text(json.dumps({"boot": boot}), encoding="utf-8")
            os.replace(tmp, _marker())
    except OSError as exc:
        return f"could not write {_marker().name}: {exc}"  # without the marker nobody would turn it off
    try:
        lid.stay_awake_when_closed(True)
    except lid.LidError as exc:
        turn_off(boot, even_docked=False)
        return str(exc)
    if not was_on:
        log("closed-lid switch on")
    return ""


def turn_off(boot: str, even_docked: bool) -> bool:
    """False when it is still on; the marker stays and the next pass tries again."""
    if not is_on():
        return True
    if not _from_another_boot(boot):
        if not even_docked and lid.external_display_online():
            return False
        try:
            lid.stay_awake_when_closed(False)
        except lid.LidError as exc:
            log(f"could not turn the closed-lid switch off: {exc}")
            return False
        log("closed-lid switch off")
    _marker().unlink(missing_ok=True)
    return True


def ask_guard(docked: bool | None) -> None:
    """Before the lid is shut, too, when a display could be unplugged right afterwards."""
    closed = lid.lid_closed()
    if closed or (closed is False and docked):  # None: a Mac without a lid
        lid_guard.ask(True)
    else:
        lid_guard.run_out()


def settle(state) -> None:
    """Nobody works any more, and the guard was still holding. The kernel decides about a closed Mac only when the lid,
    the display or the switch changes, so a lid shut before the guard let go would leave it awake. Once the guard has
    let go, switch on and off to make it decide again."""
    if lid_guard.holds():
        return
    if lid.lid_closed():
        docked = lid.external_display_online()
        if docked is None:
            return  # not known just now; the watchdog asks again
        if not docked:
            log("closed without work: letting macOS decide about sleep again")
            turn_on(state.boot)
            turn_off(state.boot, even_docked=False)
    state.lid_unsettled = False


def align(state, wanted: bool) -> None:
    """Bring the switch in line. `state` is the engine's; called with the session lock held."""
    state.lid_wanted = wanted
    if not wanted:
        state.lid_checked_at, state.lid_problem = -1e18, ""
        state.lid_unsettled = state.lid_unsettled or lid_guard.holds()
        lid_guard.ask(False)
        if lid.lid_closed():
            lid_guard.wait_until_released()  # first: it goes to sleep when the switch goes off, or not at all
        turn_off(state.boot, even_docked=False)
        return
    state.lid_unsettled = False
    if lid.lid_closed():
        lid_guard.ask(True)
    now = clock.mono()
    if now - state.lid_checked_at < CHECK_SECONDS:
        return
    state.lid_checked_at = now
    docked = lid.external_display_online()
    ask_guard(docked)
    if docked:
        state.lid_problem = ""
        return
    problem = turn_on(state.boot)
    if problem and problem != state.lid_problem:
        log(f"closed-lid switch: {problem}")
    state.lid_problem = problem
