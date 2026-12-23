"""The program that holds the Mac awake: agent-awake's own, on Apple's public power management interface.

    python -I -S hold.py <seconds> [display]

It asks macOS directly (IOKit's IOPMAssertionCreateWithDescription) not to sleep because nobody uses the
Mac, says "ok" on its output once macOS has agreed, and then only waits. The request ends in three
independent ways: this program ends when the time is up, macOS drops the request at the same time even if
this program hangs, and macOS drops it at once when this program is killed or crashes.

It covers idle sleep only. Apple's IOPMLib.h says the system "may still sleep for lid close, Apple menu, low
battery, or other sleep reasons"; for the lid see closed_lid.py.

It stands alone, without the rest of the package, so that a session costs as little memory as possible."""

import ctypes
import os
import sys
import time

FRAMEWORKS = "/System/Library/Frameworks/"
UTF8 = 0x08000100
IDLE_SLEEP = "PreventUserIdleSystemSleep"  # kIOPMAssertPreventUserIdleSystemSleep
DISPLAY_SLEEP = "PreventUserIdleDisplaySleep"  # kIOPMAssertPreventUserIdleDisplaySleep


def mono() -> float:
    return time.clock_gettime(time.CLOCK_MONOTONIC_RAW)  # goes on while the Mac sleeps


def ask(kind: str, seconds: int) -> None:
    """macOS ties the request to this process; there is nothing to hand back."""
    foundation = ctypes.CDLL(FRAMEWORKS + "CoreFoundation.framework/CoreFoundation")
    foundation.CFStringCreateWithCString.restype = ctypes.c_void_p
    foundation.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
    create = ctypes.CDLL(FRAMEWORKS + "IOKit.framework/IOKit").IOPMAssertionCreateWithDescription
    text = ctypes.c_void_p
    create.restype = ctypes.c_int32
    # type, name, details, reason, bundle path, timeout, timeout action, -> id
    create.argtypes = [text, text, text, text, text, ctypes.c_double, text, ctypes.POINTER(ctypes.c_uint32)]

    def string(value: str) -> int:
        return foundation.CFStringCreateWithCString(None, value.encode(), UTF8)

    number = ctypes.c_uint32(0)
    name, action = string("agent-awake: an agent is working or a timer runs"), string("TimeoutActionRelease")
    code = create(string(kind), name, None, None, None, float(seconds), action, ctypes.byref(number))
    if code != 0:
        raise OSError(f"macOS refused {kind} (0x{code & 0xFFFFFFFF:08x})")


def main(arguments: list) -> int:
    seconds = int(arguments[0])
    if not 0 < seconds <= 24 * 3600:
        raise ValueError("a session needs an end")
    until = mono() + seconds
    try:
        ask(IDLE_SLEEP, seconds)
        if "display" in arguments[1:]:
            ask(DISPLAY_SLEEP, seconds)
    except (OSError, AttributeError) as exc:
        print(exc, flush=True)
        return 1
    print("ok", flush=True)
    os.dup2(os.open(os.devnull, os.O_WRONLY), 1)  # whoever started it may stop listening
    while (left := until - mono()) > 0:
        time.sleep(min(left, 60))  # in steps: sleep() stands still while the Mac sleeps
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
