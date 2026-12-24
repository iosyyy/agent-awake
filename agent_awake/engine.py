"""Bring the session in line with the live leases: start, renew or end it."""

from __future__ import annotations

import fcntl
import json
import math
import os
import sys
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field

from . import clock, closed_lid, config, history, leases, lid, lid_guard, paths, power, procs
from .core import NO_SESSION, Keeper
from .leases import REBOOT_SLACK_SECONDS, num
from .log import log

SESSION_MINUTES = 60
SESSION_SECONDS = SESSION_MINUTES * 60
RENEW_BELOW_SECONDS = 45 * 60  # renew our session once less than this is left
VERIFY_EVERY_SECONDS = 50  # look at the session at most this often on the fast path, but on every sweep of the watchdog
FAILURE_BACKOFF_SECONDS = 60  # after a session could not be started, wait this long
POWER_CHECK_SECONDS = 55  # look at battery and heat at most this often, so the watchdog does on every sweep
TOLERANCE_SECONDS = 5  # start-up time plus integer rounding
LOCK_HELD_WARN_SECONDS = 1.0  # log any holder slower than this: every hook may be waiting behind it


@dataclass
class State:
    boot: str = ""
    owned: bool = False  # a session was running at the last look
    expires_at: float = 0.0  # monotonic time it ends
    checked_at: float = -1e18  # monotonic time of the last successful check
    failed_at: float = -1e18  # monotonic time a session last could not be started
    problem: str = ""  # why it could not be started
    held_back: list[str] = field(default_factory=list)  # why the Mac may sleep although an agent works
    power_checked_at: float = -1e18  # monotonic time battery and heat were last looked at
    lid_wanted: bool = False  # at the last pass: should the closed-lid switch be on?
    lid_unsettled: bool = False  # nobody works, but the lid guard may not have let go yet
    lid_checked_at: float = -1e18  # monotonic time the closed-lid switch was last set
    lid_problem: str = ""  # why it could not be set
    agent_worked: bool = False  # at the last pass
    wait_until: float = 0.0  # monotonic: the last agent is done, but the user wants this much longer
    # For the record of what kept the Mac awake (history.py). These two are on the wall clock.
    working: dict[str, float] = field(default_factory=dict)  # agent -> since when
    seen_at: float = 0.0  # the last pass that found one
    asleep: float = -1.0  # seconds this Mac had slept since it started, at the last pass

    @classmethod
    def load(cls) -> State:
        try:
            raw = json.loads((paths.home() / "state.json").read_text())
            if not isinstance(raw, dict):
                raise ValueError
            state = cls(
                boot=str(raw.get("boot", "")),
                owned=raw.get("owned") is True,
                expires_at=num(raw.get("expires_at"), 0.0),
                checked_at=num(raw.get("checked_at"), -1e18),
                failed_at=num(raw.get("failed_at"), -1e18),
                problem=str(raw.get("problem", "")),
                held_back=[
                    x for x in (power.BATTERY, power.HEAT, power.UNPLUGGED) if x in (raw.get("held_back") or ())
                ],
                power_checked_at=num(raw.get("power_checked_at"), -1e18),
                lid_wanted=raw.get("lid_wanted") is True,
                lid_unsettled=raw.get("lid_unsettled") is True,
                lid_checked_at=num(raw.get("lid_checked_at"), -1e18),
                lid_problem=str(raw.get("lid_problem", "")),
                agent_worked=raw.get("agent_worked") is True,
                wait_until=num(raw.get("wait_until"), 0.0),
                working={str(k): num(v, 0.0) for k, v in dict(raw.get("working") or {}).items()},
                seen_at=num(raw.get("seen_at"), 0.0),
                asleep=num(raw.get("asleep"), -1.0),
            )
        except (OSError, ValueError, OverflowError, TypeError):
            state = cls()
        current = clock.boot_id()
        now = clock.mono()
        clock_went_back = max(
            state.checked_at, state.failed_at, state.power_checked_at, state.lid_checked_at
        ) > now + REBOOT_SLACK_SECONDS or (state.owned and state.expires_at - now > SESSION_SECONDS + TOLERANCE_SECONDS)
        if clock_went_back or (current and state.boot and state.boot != current):
            # Another boot: its monotonic times mean nothing. What worked until then still goes on record.
            return cls(boot=current, working=state.working, seen_at=state.seen_at)
        if current:
            state.boot = current  # also adopts the id after an earlier failed lookup
        return state

    def save(self) -> None:
        path = paths.home() / "state.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self)))
        os.replace(tmp, path)


class LockBusy(Exception):
    """The lock stayed taken for the whole wait."""


@contextmanager
def locked(timeout: float | None = None, name: str = "lock"):
    """Exclusive lock. timeout None waits without limit (watchdog); otherwise raise LockBusy after
    `timeout` seconds (0 = one try).

    There are two. "lock" guards the session and may be held for a while when a session starts slowly.
    "leases.lock" guards the lease files and is never held meanwhile, so a hook can always
    record that its agent is working. Taken in this order when both are needed."""
    paths.ensure_home()
    with open(paths.home() / name, "w") as fh:
        if timeout is None:
            fcntl.flock(fh, fcntl.LOCK_EX)
        else:
            deadline = time.monotonic() + timeout  # plain monotonic: a wait, not a record
            while True:
                try:
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise LockBusy() from None
                    time.sleep(0.05)
        took = time.monotonic()
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)
            held = time.monotonic() - took
            if held > LOCK_HELD_WARN_SECONDS:
                log(f"held the lock {held:.1f}s ({' '.join(sys.argv[1:4])})")


def leases_locked(timeout: float | None = None):
    return locked(timeout, "leases.lock")


def wanted_session(live: list[leases.Lease], now: float) -> tuple[float, float, float]:
    """How long a new session should be, and how much of a running one may be left before it is replaced.
    When only a timer is left and it ends within one session, that session ends with it."""
    left = max(lease.until for lease in live) - now
    if left > SESSION_SECONDS or any(not lease.until for lease in live):
        return SESSION_SECONDS, RENEW_BELOW_SECONDS, math.inf
    return left, left - TOLERANCE_SECONDS, left + 60 + TOLERANCE_SECONDS


def start_session(keeper: Keeper, state: State, seconds: float) -> bool:
    minutes = max(1, math.ceil(seconds / 60))
    began = clock.mono()
    if not keeper.start(minutes):
        state.failed_at, state.problem = clock.mono(), keeper.problem
        return False
    state.owned, state.expires_at, state.problem = True, began + minutes * 60, ""
    return True


def ensure_awake(keeper: Keeper, state: State, live: list[leases.Lease]) -> None:
    now = clock.mono()
    needed, renew_below, renew_above = wanted_session(live, now)
    if now - state.failed_at < FAILURE_BACKOFF_SECONDS:
        return  # it did not work a moment ago; do not slow every tool call down
    if now - state.checked_at < VERIFY_EVERY_SECONDS:
        if state.owned and renew_below < state.expires_at - now < renew_above:
            return  # fast path: the session was there moments ago and has plenty of time left
    remaining, state.checked_at = keeper.remaining(), clock.mono()
    if remaining == NO_SESSION:
        state.owned = False
        if start_session(keeper, state, needed):
            log(f"started session ({math.ceil(needed / 60)} min)")
        return
    if not state.owned:  # our record was lost, the session was not
        state.owned, state.expires_at = True, state.checked_at + remaining
    if not renew_below <= remaining <= renew_above and start_session(keeper, state, needed):
        log(f"renewed session ({remaining}s were left)")


def check_power(state: State, settings: config.Config) -> None:
    now = clock.mono()
    if now - state.power_checked_at < POWER_CHECK_SECONDS:
        return
    before, state.held_back, state.power_checked_at = state.held_back, state.held_back, now
    state.held_back = power.reasons_to_stop(before, settings.low_battery_percent, settings.only_while_charging)
    if state.held_back != before:
        log(f"held back: {', '.join(state.held_back)}" if state.held_back else "power and heat are fine again")


def release_if_idle(keeper: Keeper, state: State, why: str = "") -> None:
    state.problem = ""
    remaining, state.checked_at = keeper.remaining(), clock.mono()
    if remaining != NO_SESSION:
        if not keeper.end():
            log("could not end session; will retry")  # it also ends on its own
            return
        log(f"{why}; ended session" if why else "ended session")
    state.owned, state.expires_at = False, 0.0


def end_session(keeper: Keeper, for_good: bool = False) -> bool:
    """End the session now, whatever the leases say (settings changed, or uninstall). False = it could
    not be ended; it still expires on its own. `for_good`: nobody will look after the closed-lid switch
    later, so turn it off even with an external display connected."""
    with locked(10):
        state = State.load()
        state.failed_at = -1e18
        release_if_idle(keeper, state)
        closed_lid.align(state, False)
        if for_good:
            closed_lid.turn_off(state.boot, even_docked=True)
        ended = not state.owned
        state.save()
        return ended


def keep_lid_switch() -> None:
    """macOS may have cleared the closed-lid switch: set it again if the last pass wanted it on. If it did not, see to
    it that a closed Mac goes to sleep."""
    try:
        with locked(0):
            state = State.load()
            if state.lid_unsettled and not state.lid_wanted:
                closed_lid.settle(state)
                state.save()
                return
            if not state.lid_wanted or state.expires_at <= clock.mono():
                return
            if lid.lid_closed():
                lid_guard.ask(True)  # first: macOS answers slowly while a display comes or goes
            docked = lid.external_display_online()
            closed_lid.ask_guard(docked)
            if not docked:
                closed_lid.turn_on(state.boot)  # what goes wrong is reported by the next pass
    except LockBusy:
        pass  # whoever holds it decides about the switch, too


def update_wait(state: State, settings: config.Config, agent_works: bool) -> None:
    """The last agent is done: does the user want the Mac to stay awake a little longer?"""
    now, longest = clock.mono(), settings.wait_minutes * 60
    if agent_works or not settings.enabled:
        state.wait_until = 0.0
    elif state.agent_worked and longest:
        state.wait_until = now + longest
        log(f"no agent working; staying awake for {settings.wait_minutes} min more")
    state.wait_until = min(state.wait_until, now + longest)  # the setting may have been made shorter
    if state.wait_until <= now:
        state.wait_until = 0.0
    state.agent_worked = agent_works


def reasons_to_stay_awake(
    state: State, settings: config.Config, live: list[leases.Lease]
) -> tuple[list[leases.Lease], bool]:
    """What the session has to last for, and whether battery, heat or the charger stand against it."""
    if not settings.enabled:
        return [], False
    wanted = list(live)
    if state.wait_until:
        path = paths.leases_dir() / "wait"  # never written: it only lives in this pass
        wanted.append(leases.Lease(path, "wait", "", None, None, None, state.boot, 0.0, 0.0, until=state.wait_until))
    if not state.held_back:
        return wanted, False
    if state.held_back == [power.UNPLUGGED]:  # that is about agents; a timer is the user's own word
        timers = [lease for lease in live if lease.until]
        return timers, bool(wanted) and not timers
    return [], bool(wanted)


def reconcile(keeper: Keeper, prune: bool = True, wait: bool = True, new_settings: bool = False) -> int:
    """Bring the session in line with the live leases. Returns the live lease count, or -1 when
    wait=False and the lock was taken (whoever holds it reconciles after our lease change, and the
    watchdog wakes on every lease file added or removed).

    The whole decision runs under one lock on purpose: serializing it is what keeps
    concurrent agents from starting or ending sessions over each other.

    `new_settings`: look at battery and charger again now, not at the next regular check.
    """
    try:
        with locked(None if wait else 0):
            return _reconcile_locked(keeper, prune, new_settings)
    except LockBusy:
        return -1


def _reconcile_locked(keeper: Keeper, prune: bool, new_settings: bool) -> int:
    state, settings = State.load(), config.load()
    # Read again under the lock: the user may have changed them since this hook started.
    keeper.keep_display_on, keeper.closed_lid = settings.keep_display_on, settings.closed_lid
    if new_settings:
        state.power_checked_at = -1e18
    live: list[leases.Lease] = []
    for _ in range(3):
        if prune:
            table = procs.process_table()
            with leases_locked():
                live = leases.prune_leases(clock.mono(), state.boot, table)
        else:
            live = leases.read_leases()
        update_wait(state, settings, any(not lease.until for lease in live))
        if settings.enabled and (live or state.wait_until):
            check_power(state, settings)
        elif state.held_back:
            state.held_back, state.power_checked_at = [], -1e18  # whoever works next is checked at once
        wanted, held_back = reasons_to_stay_awake(state, settings, live)
        if wanted:
            ensure_awake(keeper, state, wanted)
        else:
            idle = "" if state.held_back else "no agent working"
            release_if_idle(keeper, state, idle if settings.enabled else "agent-awake is turned off")
        session = state.owned and state.expires_at > clock.mono()
        closed_lid.align(state, keeper.closed_lid and bool(wanted) and session)
        awake = wanted if session else []
        history.note(state, {lease.agent for lease in awake if lease.agent != "wait"})
        state.save()
        if bool(leases.read_leases()) == bool(live):
            break  # otherwise an agent started or stopped meanwhile: decide again
    return len(live)
