"""Time that neither sleep nor wall-clock changes can bend."""

from __future__ import annotations

import time


def mono() -> float:
    """Seconds since boot, counting time asleep. time.monotonic() stops while a Mac sleeps."""
    return time.clock_gettime(time.CLOCK_MONOTONIC_RAW)


def asleep() -> float:
    """How many seconds since boot the Mac has slept."""
    return mono() - time.clock_gettime(time.CLOCK_UPTIME_RAW)


def process_started() -> float:
    """When this process was spawned, on the mono() clock. For a hook that is the moment its event fired:
    Python's own start-up can take long on a busy Mac, and hooks that overtake each other are ordered by it."""
    now = mono()
    try:
        import ctypes
        import os

        libc = ctypes.CDLL(None, use_errno=True)
        query = (ctypes.c_int * 4)(1, 14, 1, os.getpid())  # CTL_KERN, KERN_PROC, KERN_PROC_PID
        size = ctypes.c_size_t(4096)
        buffer = ctypes.create_string_buffer(size.value)
        if libc.sysctl(query, 4, buffer, ctypes.byref(size), None, ctypes.c_size_t(0)) != 0 or size.value < 16:
            return now
        # struct kinfo_proc starts with the start time: a struct timeval on the wall clock.
        seconds = ctypes.c_int64.from_buffer(buffer, 0).value
        micros = ctypes.c_int32.from_buffer(buffer, 8).value
        age = time.time() - (seconds + micros / 1e6)
    except (ImportError, OSError, AttributeError, ValueError):
        return now
    return now - age if 0 <= age <= 60 else now  # anything else means the wall clock was changed


def boot_id() -> str:
    """Identifies this boot; "" when unknown. Unlike kern.boottime it does not move when the clock is set.
    Read in-process: hooks run on every tool call, so a `sysctl` child each time would add up."""
    try:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        size = ctypes.c_size_t(128)
        buffer = ctypes.create_string_buffer(size.value)
        if libc.sysctlbyname(b"kern.bootsessionuuid", buffer, ctypes.byref(size), None, ctypes.c_size_t(0)) != 0:
            return ""
        return buffer.value.decode("ascii", "replace")
    except (ImportError, OSError, AttributeError):
        return ""
