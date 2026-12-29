#!/usr/bin/env python3
"""The real agent-awake on a pretend Mac: hours of idling, closed lids and dead batteries in a few seconds.

    python3 scripts/simulate.py            every scenario, PASS or FAIL
    python3 scripts/simulate.py -v         with what happened when

Hooks, engine, watchdog passes, settings and sessions are the real code. Pretended are the clock,
the processes, the battery, the lid and the kernel: nothing on this Mac is changed, and no real sleep or
closed-lid switch is involved. So this shows that agent-awake does the right thing on a Mac that behaves like
`Mac` below. Whether a real one does is what scripts/lid_test.py is for."""

from __future__ import annotations

import contextlib
import io
import math
import os
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent_awake import (  # noqa: E402
    cli,
    clock,
    closed_lid,
    core,
    engine,
    history,
    hooks,
    installer,
    leases,
    lid,
    lid_guard,
    power,
    procs,
    watchdog,
)

IDLE_SLEEP = 10 * 60  # "turn off after 10 minutes" in the system settings, for display and Mac alike
HOOK_EVERY = 30  # a working agent uses a tool this often
MINUTE, HOUR = 60, 3600
LID_OPEN_SECONDS = 15  # how long macOS itself keeps the switch on after the lid was opened


class Mac:
    """What we take macOS to do, from Apple's published sources (docs/closed-lid.md) and IOPMLib.h:

    - lid shut: sleeps at once, unless the closed-lid switch is on, or a display and the charger are connected
    - nobody at the keyboard for IDLE_SLEEP: display off and Mac asleep, unless a program of ours says no
    - Sleep in the Apple menu, and a battery at 2%: sleeps whatever anybody says
    - docking and undocking: macOS sets and clears the closed-lid switch itself
    - undocked with the lid shut: a stand-in display that does not exist takes the place of the real one, until the lid
      is opened or a display connected
    - lid opened: macOS sets the switch, and clears it a few seconds later, whoever else wanted it
    - switch cleared by a program while the lid is shut: sleeps at once, docked or not
    - `pmset disablesleep`, which the lid guard uses: no sleep at all, not even with an empty battery
    - asleep, no program runs, but time passes"""

    def __init__(self, root: Path):
        self.root, self.now, self.boot = root, 1_000_000.0, "boot-1"
        self.shut = self.switch = self.asleep = False
        self.charger, self.display = True, False
        self.battery = self.battery_when_asleep = 100.0
        self.drain, self.heat = 0.0, 0  # drain: percent per minute without the charger
        self.stand_in = self.others_say_no_sleep = False
        self.kernel_refuses = False
        self.guard_script = self.root / "lid-guard"  # there = an administrator allowed it
        self.guard_runs, self.no_sleep, self.asked_at = True, False, -math.inf
        self.guard_slow, self.guard_due = 0, None  # seconds from the request until the script has started
        self.clears_switch_at = math.inf
        self.touched = self.now  # when somebody last used the keyboard
        self.programs: dict[int, tuple[procs.Proc, float, list[str]]] = {}  # pid -> process, end, command
        self.next_pid = 100
        self.agents: dict[str, tuple[int, float]] = {}  # session -> pid, next hook
        self.watchdog_runs = True
        self.next_pass = self.now
        self.began, self.story, self.slept, self.slept_since_start = self.now, [], 0.0, 0.0
        self.power_log: list[tuple[float, str]] = []

    # -- what the real code asks and does

    def patches(self):
        def same(pid, path, start, *_):
            entry = self.programs.get(pid)
            return entry is not None and entry[0].path == path and entry[0].start == start

        def stop(pid):
            self.programs.pop(pid, None)
            return True

        ask = lid_guard.ask

        def asked(wanted):
            ask(wanted)
            if wanted and lid_guard.request().exists():
                self.asked_at = self.now
                os.utime(lid_guard.request(), (self.wall(), self.wall()))

        level = {"HOME": str(self.root), "AGENT_AWAKE_HOME": str(self.root / "state")}
        yield mock.patch.dict(os.environ, level)
        for target, name, fake in (
            (clock, "mono", lambda: self.now),
            (clock, "boot_id", lambda: self.boot),
            (clock, "asleep", lambda: self.slept_since_start),
            (history, "wall", self.wall),
            (procs, "run", self.pmset),
            (procs, "process_table", lambda: {pid: entry[0] for pid, entry in self.programs.items()}),
            (procs, "pid_alive", lambda pid, path, start, table: same(pid, path, start)),
            (procs, "proc_info", lambda pid: self.programs[pid][0] if pid in self.programs else None),
            (procs, "command_line", lambda pid: ""),
            (procs, "same_process", same),
            (procs, "runs", lambda pid, program: pid in self.programs and program in self.programs[pid][2]),
            (power, "battery", lambda: power.Battery(int(self.battery), self.charger)),
            (power, "thermal_level", lambda: self.heat),
            (lid, "stay_awake_when_closed", self.set_switch),
            (lid, "lid_closed", lambda: self.shut),
            (lid, "can_connect", lambda: True),
            (lid_guard, "SCRIPT", self.guard_script),
            (lid_guard, "PLIST", self.root / "lid-guard.plist"),
            (lid_guard, "ask", asked),
            (lid_guard, "time", types.SimpleNamespace(time=self.wall)),
            (lid_guard, "holds", lambda: self.no_sleep),
            (lid_guard, "wait_until_released", self.guard),
            (lid_guard, "_as_admin", lambda command, prompt: self.guard_script.unlink()),
            (lid, "online_displays", self.displays),
            (installer, "launchd_loaded", lambda: self.watchdog_runs),
            (os, "posix_spawn", self.hold),
            (core, "_stop", stop),
            (core, "_reap", lambda pid: None),
        ):
            yield mock.patch.object(target, name, fake)

    def wall(self) -> float:
        return 1_900_000_000.0 + self.now - self.began

    def pmset(self, command, **_):
        """Only macOS's own record of when it went to sleep, and why."""
        assert command[1:] == ["-g", "log"], command
        lines = (
            f"{time.strftime('%Y-%m-%d %H:%M:%S +0000', time.gmtime(when))} Sleep  Entering Sleep state due to '{why}'"
            for when, why in self.power_log
        )
        return subprocess.CompletedProcess(command, 0, "\n".join(lines), "")

    def hold(self, path: str, command: list[str], env: dict, file_actions: list, **_) -> int:
        """hold.py starts, and macOS agrees."""
        os.write(file_actions[1][1], b"ok\n")
        seconds = int(command[command.index(str(core.HOLDER)) + 1])
        return self.spawn(path, self.now + seconds, command)

    def spawn(self, path: str, end: float = math.inf, command: list[str] | None = None, parent: int = 1) -> int:
        self.next_pid += 1
        self.programs[self.next_pid] = (procs.Proc(parent, path, f"t{self.next_pid}"), end, command or [path])
        return self.next_pid

    def displays(self) -> list[lid.Display]:
        """Numbers as a real Mac gives them."""
        if self.stand_in:
            return [lid.Display(False, 0x756E6B6E, 0x76697274)]
        real = [lid.Display(False, 0x1234, 0x5678)] if self.display else []
        return real if real and self.shut else [lid.Display(True, 0x610, 0xA050), *real]

    def set_switch(self, on: bool) -> None:
        if self.kernel_refuses:
            raise lid.LidError("the kernel refused the closed-lid switch (0xe00002c1)")
        if on != self.switch:
            self.note(f"closed-lid switch {'on' if on else 'off'}")
        went_off = self.switch and not on
        self.switch = on
        if went_off:
            self.look_at_lid()

    def guard(self) -> None:
        """What the script in lid_guard.py does as root. The script itself is run in tests/test_lid_guard.py."""
        if not self.guard_runs or not self.guard_script.exists():
            return
        fresh = lid_guard.request().exists() and self.now - self.asked_at <= 30
        if not fresh:
            self.guard_due = None
        elif self.guard_due is None:
            self.guard_due = self.now + self.guard_slow
        started = self.guard_due is not None and self.now >= self.guard_due
        on = fresh and started and (self.charger or self.battery > 5) and self.heat < 3
        if on != self.no_sleep:
            self.note(f"lid guard: {'no sleep' if on else 'sleep allowed'}")
        self.no_sleep = on

    # -- what the kernel does

    def note(self, text: str) -> None:
        self.story.append((self.now - self.began, text))

    def holders(self) -> list[list[str]]:
        return [command for _, _, command in self.programs.values() if str(core.HOLDER) in command]

    def display_on(self) -> bool:
        held = any("display" in command for command in self.holders())
        return not self.asleep and (held or self.now - self.touched < IDLE_SLEEP)

    def docked(self) -> bool:
        return self.display and self.charger

    def reason_to_sleep(self) -> str:
        if not self.charger and self.battery <= 2:
            return "the battery is empty"
        if not self.holders() and self.now - self.touched >= IDLE_SLEEP:
            return "nobody is using it"
        return ""

    def lid_forbids_waking(self) -> bool:
        return self.shut and not self.switch and not self.docked()

    def look_at_lid(self) -> None:
        """The kernel does this only when the lid, the display or the switch changes. If sleep is blocked in that
        moment, it does not look again when the block ends."""
        if self.lid_forbids_waking():
            self.maybe_sleep("the lid is shut")

    def maybe_sleep(self, reason: str = "") -> None:
        reason = reason or self.reason_to_sleep()
        if reason and not self.asleep and not (self.no_sleep or self.others_say_no_sleep):
            self.asleep = True
            self.note(f"asleep: {reason}")
            why = "Clamshell Sleep" if self.shut else "Low Power Sleep" if "battery" in reason else "Idle Sleep"
            self.power_log.append((self.wall(), why))
            self.battery_when_asleep = self.battery

    # -- what people do

    def agent_starts(self, session: str) -> None:
        self.agents[session] = (self.spawn("/opt/claude/bin/claude"), self.now)
        self.note(f"agent {session} starts working")
        self._agents_work()

    def hook(self, session: str, event: str) -> None:
        shell = self.spawn("/bin/zsh", parent=self.agents[session][0])
        with mock.patch.object(os, "getppid", lambda: shell):
            hooks.handle_hook("claude", {"hook_event_name": event, "session_id": session}, core.current())
        self.programs.pop(shell, None)
        self.next_pass = min(self.next_pass, self.now + 1)

    def agent_finishes(self, session: str) -> None:
        self.note(f"agent {session} is done")
        self.hook(session, "Stop")
        self.programs.pop(self.agents.pop(session)[0])
        self.maybe_sleep()

    def agent_crashes(self, session: str) -> None:
        self.note(f"agent {session} crashes")
        self.programs.pop(self.agents.pop(session)[0])
        self.next_pass = self.now + 1  # the watchdog waits for exactly this

    def command(self, *words: str) -> int:
        self.note("agent-awake " + " ".join(words))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(list(words))
        self.next_pass = min(self.next_pass, self.now + 1)
        return code

    def shut_lid(self) -> None:
        self.shut = True
        self.note("lid shut")
        self.look_at_lid()

    def open_lid(self) -> None:
        self.shut = self.stand_in = False
        self.note("lid opened")
        self.wake()
        self.switch, self.clears_switch_at = True, self.now + LID_OPEN_SECONDS

    def wake(self) -> None:
        self.touched = self.now
        if self.asleep and not self.lid_forbids_waking():
            self.asleep = False
            self.note("awake again")

    def sleep_from_menu(self) -> None:
        self.asleep = True
        self.power_log.append((self.wall(), "Software Sleep pid=1"))
        self.note("asleep: the user chose Sleep")

    def connect(self, display: bool | None = None, charger: bool | None = None) -> None:
        before, had_display = self.docked(), self.display or self.stand_in
        self.display = self.display if display is None else display
        self.charger = self.charger if charger is None else charger
        self.note(f"display {'connected' if self.display else 'gone'}, charger {'in' if self.charger else 'out'}")
        self.stand_in = self.shut and had_display and not self.display
        if self.docked() != before:
            self.switch = self.docked()  # macOS does this, not agent-awake
            if self.shut:  # and for a moment it is off, also when a display arrives
                self.maybe_sleep("a display came or went with the lid shut")
        self.look_at_lid()
        self.maybe_sleep()

    def restart(self) -> None:
        self.note("the Mac restarts")
        self.boot, self.now = self.boot + "+", 1000.0
        self.began = self.now - self.story[-1][0]
        self.programs, self.agents, self.slept_since_start = {}, {}, 0.0
        self.switch = self.asleep = False
        self.touched = self.next_pass = self.now

    # -- time

    def _agents_work(self) -> None:
        for session, (pid, due) in list(self.agents.items()):
            if self.now >= due:
                self.agents[session] = (pid, self.now + HOOK_EVERY)
                self.hook(session, "PreToolUse")

    def _second(self) -> None:
        self.now += 1
        for pid, (_, end, _) in list(self.programs.items()):
            if self.now >= end:
                del self.programs[pid]
        if not self.charger:
            self.battery = max(0.0, self.battery - self.drain / 60)
        if self.asleep:
            self.slept += 1
            self.slept_since_start += 1
            return
        if self.now >= self.clears_switch_at:
            self.clears_switch_at = math.inf
            self.switch = self.docked()
            self.look_at_lid()
        self._agents_work()
        if self.watchdog_runs and self.now % watchdog.LID_SECONDS < 1:
            engine.keep_lid_switch()
        if self.watchdog_runs and self.now >= self.next_pass:
            watchdog.one_pass()
            self.next_pass = self.now + max(1.0, watchdog.next_sweep(leases.read_leases(), self.now))
        if self.now % 2 < 1:
            self.guard()
        self.maybe_sleep()

    def run(self, seconds: float) -> None:
        for _ in range(int(seconds)):
            self._second()


class Failed(Exception):
    pass


def expect(what: str, ok: bool) -> None:
    if not ok:
        raise Failed(what)


def awake(mac: Mac, what: str) -> None:
    expect(f"should be awake {what}", not mac.asleep and mac.slept == 0)


def lets_go(mac: Mac, what: str) -> None:
    expect(f"should be asleep {what}", mac.asleep)
    expect("the closed-lid switch should be off", not mac.switch and not closed_lid.is_on())
    expect("no program of ours should be left", not mac.holders())


# Ordinary sleep, lid open.


def nobody_works(mac):
    """No agent: the Mac falls asleep as always"""
    mac.run(IDLE_SLEEP + MINUTE)
    lets_go(mac, "after ten idle minutes")


def agent_works_for_hours(mac):
    """An agent works for 5 hours, nobody at the keyboard: no sleep, the display may go off; then sleep"""
    mac.agent_starts("a")
    mac.run(5 * HOUR)
    awake(mac, "while the agent works")
    expect("the display should be off", not mac.display_on())
    mac.agent_finishes("a")
    mac.run(MINUTE)
    lets_go(mac, "once the agent is done")


def display_kept_on(mac):
    """Setting keep_display_on: the display stays on too, until the agent is done"""
    mac.command("config", "keep_display_on", "true")
    mac.agent_starts("a")
    mac.run(2 * HOUR)
    expect("the display should be on", mac.display_on())
    mac.agent_finishes("a")
    mac.run(MINUTE)
    lets_go(mac, "once the agent is done")


def two_agents(mac):
    """Two agents: the Mac stays awake until the second one is done"""
    mac.agent_starts("a")
    mac.agent_starts("b")
    mac.run(HOUR)
    mac.agent_finishes("a")
    mac.run(HOUR)
    awake(mac, "while the second agent works")
    mac.agent_finishes("b")
    mac.run(MINUTE)
    lets_go(mac, "once both are done")


def agent_crashes(mac):
    """An agent crashes: the Mac may sleep again"""
    mac.agent_starts("a")
    mac.run(HOUR)
    mac.agent_crashes("a")
    mac.run(MINUTE)
    lets_go(mac, "after the crash")


def user_chooses_sleep(mac):
    """The user chooses Sleep while an agent works: it sleeps; 3 hours later the agent goes on, no sleep"""
    mac.command("config", "closed_lid", "true")
    mac.agent_starts("a")
    mac.run(HOUR)
    mac.sleep_from_menu()
    mac.run(3 * HOUR)
    expect("the user's Sleep should be respected", mac.asleep and mac.slept == 3 * HOUR)
    mac.wake()
    mac.slept = 0
    mac.run(2 * HOUR)
    awake(mac, "after waking up, while the agent works")


def timer(mac):
    """A timer for 2 hours without an agent: awake for 2 hours, then asleep"""
    mac.command("timer", "2h")
    mac.run(2 * HOUR - MINUTE)
    awake(mac, "until the timer ends")
    mac.run(3 * MINUTE)
    lets_go(mac, "after the timer")


def turned_off(mac):
    """Turned off while an agent works: the Mac sleeps as usual; turned on again: awake while it still works"""
    mac.agent_starts("a")
    mac.run(HOUR)
    mac.command("config", "enabled", "false")
    mac.run(MINUTE)
    lets_go(mac, "although the agent works")
    mac.wake()
    mac.slept = 0
    mac.command("config", "enabled", "true")
    mac.run(HOUR)
    awake(mac, "after turning it on again")


def waits_for_the_next_task(mac):
    """Setting wait_minutes 15: awake for 15 minutes after the last agent, then asleep"""
    mac.command("config", "wait_minutes", "15")
    mac.agent_starts("a")
    mac.run(HOUR)
    mac.agent_finishes("a")
    mac.run(14 * MINUTE)
    awake(mac, "14 minutes after the agent")
    mac.run(3 * MINUTE)
    lets_go(mac, "17 minutes after the agent")


def higher_battery_limit(mac):
    """Setting low_battery_percent 30: the Mac may sleep at 30%"""
    mac.command("config", "low_battery_percent", "30")
    mac.connect(charger=False)
    mac.battery, mac.drain = 40, 0.5
    mac.agent_starts("a")
    mac.run(17 * MINUTE)
    awake(mac, "above 30%")
    mac.run(4 * MINUTE)
    lets_go(mac, "at 30%")
    expect("it should stop close to 30%", 29 <= mac.battery_when_asleep < 31)


def only_on_the_charger(mac):
    """Setting only_while_charging: unplugged, the Mac sleeps within two minutes; a timer still counts"""
    mac.command("config", "only_while_charging", "true")
    mac.agent_starts("a")
    mac.run(HOUR)
    awake(mac, "on the charger")
    mac.connect(charger=False)
    mac.run(2 * MINUTE)
    lets_go(mac, "without the charger")
    mac.wake()
    mac.slept = 0
    mac.command("timer", "1h")
    mac.run(HOUR - MINUTE)
    awake(mac, "while the timer runs")


def sleep_goes_on_record(mac):
    """The user chooses Sleep while an agent works: the record says when, for how long and why"""
    mac.agent_starts("a")
    mac.run(HOUR)
    mac.sleep_from_menu()
    mac.run(9 * MINUTE)
    mac.wake()
    mac.run(HOUR)
    mac.agent_finishes("a")
    record = history.read()
    expect(f"one sleep, chosen, not {record['sleeps']}", [x[2] for x in record["sleeps"]] == ["chosen"])
    start, end, _ = record["sleeps"][0]
    expect("nine minutes", 8 * MINUTE <= end - start <= 11 * MINUTE)
    worked = sum(span[2] - span[1] for span in record["spans"])
    expect(f"about two hours of work, not {worked / HOUR:.2f}", 1.95 * HOUR <= worked <= 2.02 * HOUR)


# Lid shut.


def lid_setting_off(mac):
    """Lid shut, setting off (the default): sleeps, and the switch is never touched"""
    mac.agent_starts("a")
    mac.run(MINUTE)
    mac.shut_lid()
    mac.run(MINUTE)
    expect("should be asleep", mac.asleep)
    expect("nobody asked for the switch", not any("switch" in text for _, text in mac.story))


def lid_shut(mac):
    """Lid shut for 5 hours while an agent works: awake; asleep as soon as the agent is done"""
    mac.command("config", "closed_lid", "true")
    mac.agent_starts("a")
    mac.run(MINUTE)
    mac.shut_lid()
    mac.run(5 * HOUR)
    awake(mac, "with the lid shut")
    mac.agent_finishes("a")
    mac.run(2)
    lets_go(mac, "at once when the agent is done")


def lid_shut_nobody_works(mac):
    """Lid shut, setting on, but no agent works: sleeps at once"""
    mac.command("config", "closed_lid", "true")
    mac.run(MINUTE)
    mac.shut_lid()
    lets_go(mac, "at once")


def lid_shut_agent_crashes(mac):
    """Lid shut and the agent crashes: asleep within seconds"""
    mac.command("config", "closed_lid", "true")
    mac.agent_starts("a")
    mac.shut_lid()
    mac.run(HOUR)
    awake(mac, "before the crash")
    mac.agent_crashes("a")
    mac.run(5)
    lets_go(mac, "after the crash")


def lid_shut_battery(mac):
    """Lid shut on battery: stops at 10% and lets the Mac sleep"""
    mac.command("config", "closed_lid", "true")
    mac.connect(charger=False)
    mac.battery, mac.drain = 30, 0.5
    mac.agent_starts("a")
    mac.shut_lid()
    mac.run(38 * MINUTE)
    awake(mac, "above 10%")
    mac.run(5 * MINUTE)
    lets_go(mac, "at 10%")
    left = mac.battery_when_asleep
    expect(f"should stop near 10%, was {left:.1f}%", 10 <= left <= 11)


def lid_shut_heat(mac):
    """Lid shut and overheating: lets the Mac sleep within a minute"""
    mac.command("config", "closed_lid", "true")
    mac.agent_starts("a")
    mac.shut_lid()
    mac.run(HOUR)
    mac.heat = 3
    mac.run(MINUTE)
    lets_go(mac, "when too hot")


def lid_shut_timer(mac):
    """Lid shut with a timer and no agent: awake until it ends, then asleep"""
    mac.command("config", "closed_lid", "true")
    mac.command("timer", "3h")
    mac.shut_lid()
    mac.run(3 * HOUR - MINUTE)
    awake(mac, "until the timer ends")
    mac.run(2 * MINUTE)
    lets_go(mac, "after the timer")


def watchdog_dies(mac):
    """Agent and watchdog die together with the lid shut: launchd restarts the watchdog, which clears up"""
    mac.command("config", "closed_lid", "true")
    mac.agent_starts("a")
    mac.shut_lid()
    mac.run(HOUR)
    mac.watchdog_runs = False
    mac.agent_crashes("a")
    mac.run(10)
    expect("nobody is there to turn it off yet", mac.switch)
    mac.watchdog_runs = True
    mac.run(2)
    lets_go(mac, "after the watchdog is back")


def macos_clears_the_switch(mac):
    """macOS clears the switch while the lid is open: it is set again within seconds"""
    mac.command("config", "closed_lid", "true")
    mac.agent_starts("a")
    mac.run(5 * MINUTE)
    mac.switch = False
    mac.run(3)
    mac.shut_lid()
    mac.run(HOUR)
    awake(mac, "with the lid shut")


def shut_again(mac):
    """Lid opened, and shut again half a minute later: awake"""
    mac.command("config", "closed_lid", "true")
    mac.agent_starts("a")
    mac.shut_lid()
    mac.run(HOUR)
    mac.open_lid()
    mac.run(LID_OPEN_SECONDS + 5)
    mac.shut_lid()
    mac.run(HOUR)
    awake(mac, "with the lid shut")


def undocked_then_shut(mac):
    """Undocked with the lid open, and shut a few seconds later: awake"""
    mac.command("config", "closed_lid", "true")
    mac.connect(display=True)
    mac.agent_starts("a")
    mac.run(HOUR)
    mac.connect(display=False)
    mac.run(5)
    mac.shut_lid()
    mac.run(HOUR)
    awake(mac, "with the lid shut")


def docked(mac):
    """Docked with the lid shut: macOS's own switch is left alone when the agent is done"""
    mac.command("config", "closed_lid", "true")
    mac.connect(display=True)
    mac.shut_lid()
    mac.agent_starts("a")
    mac.run(HOUR)
    mac.touched = mac.now
    mac.agent_finishes("a")
    mac.run(MINUTE)
    awake(mac, "because the user is working on the external display")
    expect("macOS's switch should be untouched", mac.switch and not closed_lid.is_on())


def docked_again(mac):
    """Lid shut, a display connected while the agent works: awake for the user who sits at it when the agent is done"""
    guarded(mac)
    mac.connect(display=True)
    mac.run(HOUR)
    mac.touched = mac.now
    mac.agent_finishes("a")
    mac.run(5 * MINUTE)
    awake(mac, "because the user is working on the external display")
    mac.connect(display=False)
    expect("should be asleep once the display is gone", mac.asleep)


def docked_later(mac):
    """Docked after our switch went on: not cleared under the user's hands, but once undocked"""
    mac.command("config", "closed_lid", "true")
    mac.agent_starts("a")
    mac.run(MINUTE)
    mac.connect(display=True)
    mac.shut_lid()
    mac.agent_finishes("a")
    mac.touched = mac.now
    mac.run(5 * MINUTE)
    awake(mac, "while docked")
    mac.open_lid()
    mac.connect(display=False)
    mac.run(MINUTE + 5)
    expect("the switch should be off after undocking", not mac.switch and not closed_lid.is_on())


def undocked_while_shut(mac):
    """KNOWN LIMIT without the lid guard: undocked with the lid shut: the Mac sleeps in that moment"""
    mac.command("config", "closed_lid", "true")
    mac.connect(display=True)
    mac.agent_starts("a")
    mac.shut_lid()
    mac.run(HOUR)
    awake(mac, "while docked")
    mac.connect(display=False)
    expect("macOS clears its switch, faster than anybody can set it again", mac.asleep)
    mac.open_lid()
    mac.slept = 0
    mac.run(LID_OPEN_SECONDS + 5)
    mac.shut_lid()
    mac.run(HOUR)
    awake(mac, "after the lid was opened once")


def guarded(mac, display=False):
    mac.command("config", "closed_lid", "true")
    mac.guard_script.touch()
    mac.connect(display=display)
    mac.agent_starts("a")
    mac.shut_lid()
    mac.run(MINUTE)


def guard_undocked_while_shut(mac):
    """Lid guard: display and charger out and in again with the lid shut: awake; asleep when the agent is done"""
    guarded(mac, display=True)
    for display in (False, True, False):
        mac.connect(display=display, charger=display)
        awake(mac, "in that moment")
        mac.run(HOUR)
        awake(mac, "afterwards")
    mac.touched = mac.now  # or it would fall asleep anyway, because nobody has used it for so long
    mac.agent_finishes("a")
    mac.run(10)
    lets_go(mac, "when nobody works")


def undocked_without_a_guard(mac):
    """Undocked while shut and awake again, no lid guard: macOS's stand-in for the display does not count as one"""
    mac.command("config", "closed_lid", "true")
    mac.others_say_no_sleep = True  # so that it survives the moment of undocking
    mac.connect(display=True)
    mac.agent_starts("a")
    mac.shut_lid()
    mac.run(MINUTE)
    mac.connect(display=False)
    mac.run(5)
    expect("our switch should be on again", mac.switch and closed_lid.is_on())
    mac.others_say_no_sleep = False
    mac.run(HOUR)
    awake(mac, "while the agent works")
    mac.touched = mac.now
    mac.agent_finishes("a")
    mac.run(10)
    lets_go(mac, "when nobody works")


def sleep_turned_off_by_others(mac):
    """Undocked while shut, and someone else has turned sleep off altogether: awake when our agent is done"""
    mac.others_say_no_sleep = True
    guarded(mac, display=True)
    mac.connect(display=False)
    mac.run(HOUR)
    mac.agent_finishes("a")
    mac.run(HOUR)
    awake(mac, "because someone else wants it")


def guard_docked(mac):
    """Lid guard, docked with the lid shut: awake for the user who sits at the display when the agent is done"""
    guarded(mac, display=True)
    mac.touched = mac.now
    mac.agent_finishes("a")
    mac.run(5 * MINUTE)
    awake(mac, "because the user is working on the external display")
    expect("macOS's switch should be untouched", mac.switch and not closed_lid.is_on())


def guard_cable_pulled_at_once(mac):
    """Lid guard: lid shut and the display unplugged a second later, and the script takes 25 s to start: awake"""
    mac.command("config", "closed_lid", "true")
    mac.guard_script.touch()
    mac.guard_slow = 25
    mac.connect(display=True)
    mac.agent_starts("a")
    mac.run(5 * MINUTE)
    mac.shut_lid()
    mac.run(1)
    mac.connect(display=False, charger=False)
    awake(mac, "in that moment")
    mac.run(HOUR)
    awake(mac, "afterwards")


def guard_undocked_then_shut(mac):
    """Lid guard: the display unplugged first, and the lid shut a second later: awake"""
    mac.command("config", "closed_lid", "true")
    mac.guard_script.touch()
    mac.guard_slow = 25
    mac.connect(display=True)
    mac.agent_starts("a")
    mac.run(5 * MINUTE)
    mac.connect(display=False)
    mac.run(10)
    mac.shut_lid()
    mac.run(HOUR)
    awake(mac, "afterwards")


def guard_shut_as_the_work_ends(mac):
    """Lid guard: the work ends, and the display is unplugged and the lid shut before the guard has let go: asleep"""
    mac.command("config", "closed_lid", "true")
    mac.guard_script.touch()
    mac.connect(display=True)
    mac.agent_starts("a")
    mac.run(5 * MINUTE)
    mac.agent_finishes("a")
    mac.connect(display=False, charger=False)
    mac.shut_lid()
    expect("the guard should still hold", mac.no_sleep)
    mac.run(10)
    lets_go(mac, "soon after")


def guard_undocked_and_shut_as_the_work_ends(mac):
    """Lid guard: unplugged first, then the work ends and the lid is shut in the same moment: asleep"""
    mac.command("config", "closed_lid", "true")
    mac.guard_script.touch()
    mac.connect(display=True)
    mac.agent_starts("a")
    mac.run(5 * MINUTE)
    mac.connect(display=False)
    mac.run(10)
    mac.agent_finishes("a")
    mac.shut_lid()
    expect("the guard should still hold", mac.no_sleep)
    mac.run(10)
    lets_go(mac, "soon after")


def guard_not_with_only_the_lid_open(mac):
    """Lid guard: with the lid open and no display sleep stays possible, and soon again after either"""
    mac.command("config", "closed_lid", "true")
    mac.guard_script.touch()
    mac.agent_starts("a")
    mac.run(HOUR)
    expect("nothing should be blocked with the lid open", not mac.no_sleep)
    mac.shut_lid()
    mac.run(5)
    expect("sleep should be blocked with the lid shut", mac.no_sleep)
    mac.open_lid()
    mac.run(40)
    expect("nothing should be blocked any more", not mac.no_sleep)
    mac.connect(display=True)
    mac.run(MINUTE)
    expect("sleep should be blocked with a display", mac.no_sleep)
    mac.connect(display=False)
    mac.run(40)
    expect("nothing should be blocked any more", not mac.no_sleep)
    mac.connect(display=True)
    mac.run(MINUTE)
    mac.agent_finishes("a")
    mac.run(5)
    expect("nothing should be blocked when nobody works", not mac.no_sleep)


def guard_watchdog_gone(mac):
    """Lid guard: agent and watchdog die for good: sleep is allowed again within half a minute"""
    guarded(mac)
    mac.agent_crashes("a")
    mac.watchdog_runs = False
    mac.run(35)
    expect("nothing should be blocked any more", not mac.no_sleep)


def guard_heat(mac):
    """Lid guard: critical heat still lets the Mac sleep"""
    guarded(mac)
    mac.heat = 3
    mac.run(MINUTE + 5)
    lets_go(mac, "when too hot")


def guard_battery(mac):
    """Lid guard: on battery it stops at 10%, too"""
    guarded(mac)
    mac.drain = 1
    mac.connect(charger=False)
    mac.run(3 * HOUR)
    lets_go(mac, "at a low battery")
    expect(f"should have stopped near 10%, not at {mac.battery_when_asleep:.0f}%", mac.battery_when_asleep >= 8)


def guard_setting_turned_off(mac):
    """Lid guard: the setting is turned off with the lid shut and docked: nothing is blocked any more"""
    guarded(mac, display=True)
    mac.command("config", "closed_lid", "false")
    mac.run(5)
    expect("nothing should be blocked any more", not mac.no_sleep)


def charger_unplugged(mac):
    """Lid shut, no display, charger out and in again: awake"""
    mac.command("config", "closed_lid", "true")
    mac.agent_starts("a")
    mac.shut_lid()
    mac.run(HOUR)
    mac.connect(charger=False)
    mac.run(HOUR)
    mac.connect(charger=True)
    mac.run(HOUR)
    awake(mac, "with the lid shut")


def setting_turned_off(mac):
    """Setting turned off while an agent works: the switch goes off, the Mac still does not idle to sleep"""
    mac.command("config", "closed_lid", "true")
    mac.agent_starts("a")
    mac.run(MINUTE)
    expect("the switch should be on", mac.switch)
    mac.command("config", "closed_lid", "false")
    expect("the switch should be off", not mac.switch and not closed_lid.is_on())
    mac.run(HOUR)
    awake(mac, "with the lid open")


def restart(mac):
    """The Mac restarts with the switch on: nothing is left of it"""
    mac.command("config", "closed_lid", "true")
    mac.agent_starts("a")
    mac.run(HOUR)
    mac.restart()
    mac.run(MINUTE)
    expect("nothing should be left", not mac.switch and not closed_lid.is_on())
    mac.run(IDLE_SLEEP)
    lets_go(mac, "when idle")


def kernel_refuses(mac):
    """macOS refuses the switch: status says so, and idle sleep is still prevented"""
    mac.command("config", "closed_lid", "true")
    mac.kernel_refuses = True
    mac.agent_starts("a")
    mac.run(HOUR)
    awake(mac, "with the lid open")
    expect("the problem should be reported", "refused" in engine.State.load().lid_problem)


def no_watchdog(mac):
    """Without the watchdog the setting cannot be turned on"""
    mac.watchdog_runs = False
    expect("should be refused", mac.command("config", "closed_lid", "true") != 0)
    mac.agent_starts("a")
    expect("the switch should be off", not mac.switch)


ORDINARY = (
    nobody_works,
    agent_works_for_hours,
    display_kept_on,
    two_agents,
    agent_crashes,
    user_chooses_sleep,
    timer,
    turned_off,
    waits_for_the_next_task,
    higher_battery_limit,
    only_on_the_charger,
    sleep_goes_on_record,
)
LID = (
    lid_setting_off,
    lid_shut,
    lid_shut_nobody_works,
    lid_shut_agent_crashes,
    lid_shut_battery,
    lid_shut_heat,
    lid_shut_timer,
    watchdog_dies,
    macos_clears_the_switch,
    shut_again,
    undocked_then_shut,
    docked,
    docked_again,
    docked_later,
    undocked_while_shut,
    undocked_without_a_guard,
    sleep_turned_off_by_others,
    charger_unplugged,
    setting_turned_off,
    restart,
    kernel_refuses,
    no_watchdog,
    guard_undocked_while_shut,
    guard_docked,
    guard_cable_pulled_at_once,
    guard_undocked_then_shut,
    guard_shut_as_the_work_ends,
    guard_undocked_and_shut_as_the_work_ends,
    guard_not_with_only_the_lid_open,
    guard_watchdog_gone,
    guard_heat,
    guard_battery,
    guard_setting_turned_off,
)


def play(scenario) -> tuple[str, Mac]:
    """Returns what went wrong, or an empty string."""
    with tempfile.TemporaryDirectory(prefix="agent-awake-sim-") as folder, contextlib.ExitStack() as stack:
        mac = Mac(Path(os.path.realpath(folder)))
        for patch in mac.patches():
            stack.enter_context(patch)
        (mac.root / "state").mkdir()
        try:
            scenario(mac)
        except Failed as exc:
            return f"{exc} ({(mac.now - mac.began) / 60:.0f} min in)", mac
        return "", mac


def main() -> int:
    failed = 0
    for title, scenarios in (("Ordinary sleep", ORDINARY), ("Lid shut", LID)):
        print(f"\n{title}")
        for scenario in scenarios:
            problem, mac = play(scenario)
            failed += bool(problem)
            print(f"{'FAIL' if problem else 'PASS'}  {scenario.__doc__}{': ' + problem if problem else ''}")
            if problem or "-v" in sys.argv:
                for at, text in mac.story:
                    print(f"        {int(at) // 3600}:{int(at) // 60 % 60:02d}:{int(at) % 60:02d}  {text}")
    print(f"\n{len(ORDINARY) + len(LID) - failed} passed, {failed} failed. Simulated: no real lid, no real sleep.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
