"""When not to keep the Mac awake although an agent works: a low battery, real overheating, or, if the user
wants that, whenever it is not on power."""

from __future__ import annotations

import ctypes
import re
import subprocess
from typing import NamedTuple

from . import procs

# com.apple.system.thermalpressurelevel: 0 nominal, 1 moderate, 2 heavy, 3 trapping, 4 sleeping
TOO_HOT, COOL_AGAIN_BELOW = 3, 2
BATTERY, HEAT, UNPLUGGED = "battery", "heat", "unplugged"


class Battery(NamedTuple):
    percent: int
    charging: bool  # connected to power


def battery() -> Battery | None:
    """None when pmset did not answer. A Mac without a battery counts as full and on power."""
    try:
        out = procs.run(["/usr/bin/pmset", "-g", "batt"], timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    percent = re.search(r"InternalBattery.*?(\d+)%", out)
    on_power = "'AC Power'" in out
    if percent:
        return Battery(int(percent[1]), on_power)
    return Battery(100, True) if on_power else None


def thermal_level() -> int | None:
    """None when unknown."""
    try:
        libc = ctypes.CDLL(None)
        token, level = ctypes.c_int(), ctypes.c_uint64()
        if libc.notify_register_check(b"com.apple.system.thermalpressurelevel", ctypes.byref(token)) != 0:
            return None
        failed = libc.notify_get_state(token, ctypes.byref(level))
        libc.notify_cancel(token)
        return None if failed else level.value
    except (OSError, AttributeError):
        return None


def reasons_to_stop(before: list[str], low_percent: int, only_while_charging: bool) -> list[str]:
    """Any of BATTERY, HEAT and UNPLUGGED. `before` is the previous answer: once too hot, the Mac has to cool down
    properly, and a reading that failed changes nothing."""
    charge, heat = battery(), thermal_level()
    low = BATTERY in before if charge is None else not charge.charging and charge.percent <= low_percent
    hot = HEAT in before if heat is None else heat >= (COOL_AGAIN_BELOW if HEAT in before else TOO_HOT)
    unplugged = only_while_charging and (UNPLUGGED in before if charge is None else not charge.charging)
    return [reason for reason, there in ((BATTERY, low), (HEAT, hot), (UNPLUGGED, unplugged)) if there]
