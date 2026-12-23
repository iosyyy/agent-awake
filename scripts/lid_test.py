#!/usr/bin/env python3
"""Does this Mac stay awake with the lid shut when the kernel's closed-lid switch is on? You close the lid.

    python3 scripts/lid_test.py --check    look only, change nothing
    python3 scripts/lid_test.py            the test, about three minutes

Needs a MacBook with the lid open, no external display, the charger connected. No root.
Quit every other app that keeps a Mac awake first: some set the same switch, so the result would be theirs.

Round 1 changes nothing: the Mac should sleep. If it does not, something else keeps it awake, the test
would prove nothing, and it stops there. Rounds 2 and 3 turn the switch on; round 3 also unplugs the charger.
The switch is turned off at the end, on Ctrl-C, on an error, and by a second process if this one is killed
or the test takes longer than ten minutes. A restart clears it as well."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent_awake import config, core, lid, procs  # noqa: E402

LIMIT_SECONDS = 600
SHUT_SECONDS = 10  # shorter than this proves nothing
ASLEEP_SECONDS = 3  # less than this is measuring noise


def asleep_clock() -> float:
    """Grows only while the Mac sleeps: one clock counts sleep, the other does not."""
    return time.clock_gettime(time.CLOCK_MONOTONIC_RAW) - time.clock_gettime(time.CLOCK_UPTIME_RAW)


def on_charger() -> bool:
    return "AC Power" in procs.run(["/usr/bin/pmset", "-g", "ps"], timeout=5).stdout


def obstacles() -> list[str]:
    found = []
    properties = lid.power_properties()
    if "AppleClamshellState" not in properties:
        return ["this Mac has no lid"]
    if properties["AppleClamshellState"]:
        found.append("the lid is shut: open it")
    if lid.external_display_online() is not False:
        found.append("an external display is connected: unplug it")
    if properties.get("SleepDisabled"):
        found.append("sleep is already turned off system-wide (pmset disablesleep, maybe by another app)")
    if config.load().closed_lid:
        found.append("agent-awake uses the same switch: run `agent-awake config closed_lid false`")
    if not on_charger():
        found.append("the charger is not connected")
    if not lid.can_connect():
        found.append("the kernel does not let this user talk to the power management")
    return found


def raw() -> float:
    return time.clock_gettime(time.CLOCK_MONOTONIC_RAW)


def round_trip(instructions: str) -> tuple[float, float]:
    """The user shuts and opens the lid. Returns (seconds shut, seconds of them asleep)."""
    print(f"\n{instructions}\a", flush=True)
    asleep_before, shut_at, limit = asleep_clock(), raw(), raw() + 90
    while True:
        now = raw()
        if lid.lid_closed() or asleep_clock() - asleep_before > 1:
            break  # the second case: it fell asleep before we saw the lid move
        if raw() > limit:
            raise SystemExit("the lid was not shut within 90 seconds; stopped")
        time.sleep(0.3)
        shut_at = now
    limit = raw() + 180
    while lid.lid_closed():
        if raw() > limit:
            raise SystemExit("the lid was not opened again; stopped")
        time.sleep(0.3)
    shut, slept = raw() - shut_at, max(0.0, asleep_clock() - asleep_before)
    print(f"  shut for {shut:.0f} s, asleep for {slept:.0f} s")
    if shut < SHUT_SECONDS:
        raise SystemExit(f"that was too short (at least {SHUT_SECONDS} s are needed); run the test again")
    return shut, slept


def guard(parent: int) -> None:
    """The second process: turns the switch off if the test is killed or hangs."""
    for name in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
        signal.signal(name, signal.SIG_IGN)
    end = raw() + LIMIT_SECONDS
    while raw() < end and os.getppid() == parent:
        time.sleep(1)
    lid.stay_awake_when_closed(False)


def test() -> int:
    print(__doc__.split("\n\n")[-1])
    _, slept = round_trip("ROUND 1 of 3, nothing changed yet. Shut the lid, wait 30 seconds, open it.")
    if slept < ASLEEP_SECONDS:
        print("\nINCONCLUSIVE: the Mac stayed awake although the switch is off. Something else keeps it awake,")
        print("maybe another app for that purpose. Turn it off and run the test again.")
        return 2

    me = str(os.getpid())
    subprocess.Popen([sys.executable, __file__, "--guard", me], start_new_session=True)
    holder = subprocess.Popen(core.Keeper().command(LIMIT_SECONDS))  # no idle sleep either, as in real use
    for name in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(name, lambda *_: sys.exit(1))  # so that `finally` runs
    results = []
    try:
        lid.stay_awake_when_closed(True)
        results.append(round_trip("ROUND 2 of 3, the switch is on. Shut the lid, wait 30 seconds, open it."))
        lid.stay_awake_when_closed(True)
        results.append(
            round_trip(
                "ROUND 3 of 3. Shut the lid, wait 15 seconds, unplug the charger, wait 15 seconds,\n"
                "plug it in again, wait 15 seconds, open the lid."
            )
        )
    finally:
        lid.stay_awake_when_closed(False)
        holder.terminate()
        print("\nThe switch is off again.")
    names = ("lid shut, on the charger", "lid shut, charger unplugged and plugged in")
    failed = False
    for name, (_, slept) in zip(names, results):
        failed |= slept >= ASLEEP_SECONDS
        print(f"{'FAIL' if slept >= ASLEEP_SECONDS else 'PASS'}  {name}")
    return 1 if failed else 0


def main() -> int:
    if sys.argv[1:2] == ["--guard"]:
        guard(int(sys.argv[2]))
        return 0
    found = obstacles()
    for text in found:
        print(f"NOT READY: {text}")
    if found or "--check" in sys.argv:
        print("nothing was changed" if found else "ready; nothing was changed")
        return 1 if found else 0
    return test()


if __name__ == "__main__":
    sys.exit(main())
