"""The watchdog: notices what hooks cannot, such as an agent that crashed.

It sleeps in kqueue until a lease appears or disappears, a watched process exits, or a minute passes
(five when no agent works). While the closed-lid switch is wanted it also sets that every other second."""

from __future__ import annotations

import errno
import os
import select
import time

from . import clock, closed_lid, config, core, engine, history, leases, paths
from .log import bound_stderr, log

SWEEP_SECONDS = 300  # safety sweep while nobody works
WORKING_SWEEP_SECONDS = 60  # while an agent works: the session may have been ended by the user or lost
LID_SECONDS = 2  # macOS clears the closed-lid switch now and then: set it again this often
MIN_PASS_SECONDS = 1.0  # however often it is woken, never reconcile more often than this


_GONE_SEEN: set[int] = set()  # pids already found gone once: they must not wake the watchdog again


def _register(kq, ident: int, kind: int, flags: int, notes: int) -> None:
    kq.control([select.kevent(ident, filter=kind, flags=select.KQ_EV_ADD | flags, fflags=notes)], 0, 0)


def next_sweep(working: list[leases.Lease], now: float) -> float:
    """Seconds until the next pass is due even if nothing happens."""
    state = engine.State.load()
    if not config.load().enabled or not (working or state.wait_until > now):
        return WORKING_SWEEP_SECONDS if closed_lid.is_on() else SWEEP_SECONDS  # it still has to be turned off
    timeout = WORKING_SWEEP_SECONDS
    if state.wait_until > now:
        timeout = min(timeout, max(1.0, state.wait_until - now))
    timeout = min(timeout, max(1.0, state.power_checked_at + engine.POWER_CHECK_SECONDS - now))
    for lease in working:
        if lease.until:
            timeout = min(timeout, max(1.0, lease.until - now))
        if lease.tasks and lease.tasks_until > now:
            timeout = min(timeout, max(1.0, lease.tasks_until - now))
    return timeout


def wait_and_keep_lid(kq, timeout: float) -> None:
    """Wait for an event on `kq`. The switch stays off for at most LID_SECONDS when macOS cleared it."""
    began, left = time.monotonic(), timeout
    while True:
        state = engine.State.load()
        step = min(left, LID_SECONDS) if state.lid_wanted or state.lid_unsettled else left
        if kq.control(None, 8, step) or step >= left:
            return
        engine.keep_lid_switch()
        left = max(0.0, timeout - (time.monotonic() - began))


def wait_for_change(before=lambda: None) -> None:
    """Block until a lease is added or removed, a lease's agent exits, or the sweep is due.

    `before` runs once the folder is watched, so a lease that changes during it is not missed: the hook
    that changed it may have found the session lock taken and left the rest to the watchdog."""
    paths.leases_dir().mkdir(parents=True, exist_ok=True)
    kq = dir_fd = None
    try:
        try:
            kq = select.kqueue()
            dir_fd = os.open(paths.leases_dir(), os.O_RDONLY)
            _register(kq, dir_fd, select.KQ_FILTER_VNODE, select.KQ_EV_CLEAR, select.KQ_NOTE_WRITE)
        except OSError:
            before()  # without a watch there is still the pass itself
            raise
        before()
        gone = set()
        working = leases.read_leases()
        timeout = next_sweep(working, clock.mono())
        for lease in working:
            pids = [pid for pid, _ in lease.tasks] + ([] if lease.stopped else [lease.pid])
            for pid in pids:
                if pid is None:
                    continue
                try:
                    _register(kq, pid, select.KQ_FILTER_PROC, select.KQ_EV_ONESHOT, select.KQ_NOTE_EXIT)
                except OSError as exc:
                    if exc.errno == errno.ESRCH:
                        gone.add(pid)
                        if pid not in _GONE_SEEN:
                            _GONE_SEEN.update(gone)
                            return  # just gone: reconcile right away
                        continue  # reconciled once already and still listed: wait for a real change
                    log(f"cannot watch pid {pid}: {exc}; relying on the sweep")
        _GONE_SEEN.intersection_update(gone)  # forget pids no lease mentions any more
        wait_and_keep_lid(kq, timeout)
        time.sleep(0.5)  # let a burst of lease writes settle
    finally:
        if dir_fd is not None:
            os.close(dir_fd)
        if kq is not None:
            kq.close()


def one_pass() -> None:
    engine.reconcile(core.current())  # read the settings again: they may have changed
    history.explain_sleeps(engine.locked)
    bound_stderr()


def watch() -> None:
    log("watchdog started")
    while True:
        began = time.monotonic()
        try:
            wait_for_change(one_pass)
        except Exception as exc:  # the watchdog must never die on one bad pass
            log(f"watchdog pass failed: {exc!r}")
            time.sleep(5)
        time.sleep(max(0.0, MIN_PASS_SECONDS - (time.monotonic() - began)))
