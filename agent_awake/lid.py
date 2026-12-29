"""The kernel's closed-lid switch: "do not sleep because the lid is shut". See docs/closed-lid.md, route A.

Undocumented by Apple. The switch is global, has no owner, and stays on when the program that set it
dies, until it is cleared or the Mac restarts. So whoever turns it on must make sure it is turned off."""

from __future__ import annotations

import ctypes
import re
from typing import NamedTuple

from . import procs

SET_CLAMSHELL_SLEEP_STATE = 12  # kPMSetClamshellSleepState in IOKit/pwr_mgt/IOPMLibDefs.h
STAND_IN = (0x756E6B6E, 0x76697274)  # vendor "unkn", model "virt"; see external_display_online()


class LidError(Exception):
    """The kernel did not accept the call."""


def _connect(iokit: ctypes.CDLL) -> int:
    iokit.IOPMFindPowerManagement.restype = ctypes.c_uint32
    iokit.IOPMFindPowerManagement.argtypes = [ctypes.c_uint32]
    connection = iokit.IOPMFindPowerManagement(0)
    if not connection:
        raise LidError("could not open a connection to the kernel's power management")
    return connection


def _iokit() -> ctypes.CDLL:
    iokit = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
    iokit.IOServiceClose.argtypes = [ctypes.c_uint32]
    iokit.IOConnectCallScalarMethod.restype = ctypes.c_int32
    iokit.IOConnectCallScalarMethod.argtypes = [
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint64),
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint64),
        ctypes.POINTER(ctypes.c_uint32),
    ]
    return iokit


def can_connect() -> bool:
    """Read-only: may this user talk to the power management at all?"""
    try:
        iokit = _iokit()
        iokit.IOServiceClose(_connect(iokit))
        return True
    except (LidError, OSError, AttributeError):
        return False


def stay_awake_when_closed(on: bool) -> None:
    """Turning it off while the lid is shut can put the Mac to sleep at once."""
    try:
        iokit = _iokit()
        connection = _connect(iokit)
    except (OSError, AttributeError) as exc:
        raise LidError(str(exc)) from None
    try:
        value = ctypes.c_uint64(1 if on else 0)
        code = iokit.IOConnectCallScalarMethod(
            connection, SET_CLAMSHELL_SLEEP_STATE, ctypes.byref(value), 1, None, None
        )
    finally:
        iokit.IOServiceClose(connection)
    if code != 0:
        raise LidError(f"the kernel refused the closed-lid switch (0x{code & 0xFFFFFFFF:08x})")


def power_properties() -> dict[str, bool]:
    """The kernel's yes/no properties, such as AppleClamshellState (Yes = lid shut) and SleepDisabled."""
    out = procs.run(["/usr/sbin/ioreg", "-r", "-k", "AppleClamshellState", "-d", "1"], timeout=5).stdout
    return {name: value == "Yes" for name, value in re.findall(r'"(\w+)" = (Yes|No)\b', out)}


def lid_closed() -> bool | None:
    """None on a Mac without a lid. Asked every other second, so without starting a program."""
    try:
        iokit = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        iokit.IORegistryEntryFromPath.restype = ctypes.c_uint32
        iokit.IORegistryEntryFromPath.argtypes = [ctypes.c_uint32, ctypes.c_char_p]
        iokit.IORegistryEntryCreateCFProperty.restype = ctypes.c_void_p
        iokit.IORegistryEntryCreateCFProperty.argtypes = [
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint32,
        ]
        iokit.IOObjectRelease.argtypes = [ctypes.c_uint32]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFBooleanGetValue.restype = ctypes.c_ubyte
        cf.CFBooleanGetValue.argtypes = cf.CFRelease.argtypes = [ctypes.c_void_p]
    except (OSError, AttributeError):
        return None
    root = iokit.IORegistryEntryFromPath(0, b"IOPower:/IOPowerConnection/IOPMrootDomain")
    if not root:
        return power_properties().get("AppleClamshellState")
    name = cf.CFStringCreateWithCString(None, b"AppleClamshellState", 0x08000100)
    value = iokit.IORegistryEntryCreateCFProperty(root, name, None, 0)
    closed = bool(cf.CFBooleanGetValue(value)) if value else None
    for ref in filter(None, (name, value)):
        cf.CFRelease(ref)
    iokit.IOObjectRelease(root)
    return closed


class Display(NamedTuple):
    builtin: bool
    vendor: int
    model: int


def online_displays() -> list[Display] | None:
    """None when macOS does not answer."""
    try:
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        for function in (cg.CGDisplayIsBuiltin, cg.CGDisplayVendorNumber, cg.CGDisplayModelNumber):
            function.restype, function.argtypes = ctypes.c_uint32, [ctypes.c_uint32]
        ids, count = (ctypes.c_uint32 * 32)(), ctypes.c_uint32(0)
        if cg.CGGetOnlineDisplayList(32, ids, ctypes.byref(count)) != 0:
            return None
        return [
            Display(bool(cg.CGDisplayIsBuiltin(i)), cg.CGDisplayVendorNumber(i), cg.CGDisplayModelNumber(i))
            for i in ids[: count.value]
        ]
    except (OSError, AttributeError):
        return None


def external_display_online() -> bool | None:
    """True when a display other than the built-in one is online; None when it cannot be told.

    When the last display is unplugged while the lid is shut, macOS puts one that does not exist in its place. It does
    not count. Both numbers have to match: a real display may have an unknown vendor, too, and taking a real one for the
    stand-in could put the Mac to sleep while somebody uses it."""
    displays = online_displays()
    if displays is None:
        return None
    return any(not display.builtin and (display.vendor, display.model) != STAND_IN for display in displays)
