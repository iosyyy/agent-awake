"""The user's timer, and stopping when the battery is almost empty or the Mac is too hot."""

import contextlib
import io
import json
import os
import subprocess
import time
import unittest
from datetime import datetime
from unittest import mock

from agent_awake import cli, core, engine, installer, leases, power, procs, timer, watchdog
from agent_awake.power import Battery

from .support import Base


class TestParse(unittest.TestCase):
    NOW = datetime(2030, 5, 6, 16, 6, 30)

    def test_lengths_and_times(self):
        for text, seconds in (("30m", 1800), ("4h", 14400), (" 90 min ", 5400), ("24h", 86400)):
            self.assertEqual(timer.parse(text, self.NOW), seconds, text)
        self.assertEqual(timer.parse("17:30", self.NOW), 83 * 60 + 30)
        self.assertEqual(timer.parse("9:00", self.NOW), 16 * 3600 + 53 * 60 + 30)  # tomorrow
        self.assertEqual(timer.parse("16:06", self.NOW), 86400 - 30)

    @unittest.skipUnless(hasattr(time, "tzset"), "needs tzset")
    def test_a_day_with_an_extra_hour_does_not_stretch_the_limit(self):
        with mock.patch.dict(os.environ, {"TZ": "America/New_York"}):
            time.tzset()
            try:
                with self.assertRaises(ValueError):
                    timer.parse("16:00", datetime(2026, 10, 31, 16, 15))
                self.assertEqual(timer.parse("15:00", datetime(2026, 10, 31, 16, 15)), 23 * 3600 + 45 * 60)
            finally:
                os.environ.pop("TZ")
                time.tzset()
        time.tzset()

    def test_nonsense_is_refused(self):
        for text in ("", "soon", "0m", "25h", "9999h", "24:00", "12:60", "-5m", "1.5h", "5"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                timer.parse(text, self.NOW)


class TestTimer(Base):
    watchdog = True

    def cli(self, *args):
        out = io.StringIO()
        with (
            mock.patch.object(installer, "launchd_loaded", lambda: self.watchdog),
            mock.patch.object(core, "current", lambda: self.keeper),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(out),
        ):
            code = cli.main(list(args))
        return code, out.getvalue()

    def status(self):
        with mock.patch.object(core, "current", lambda: self.keeper):
            return cli.status_report()

    def test_it_keeps_the_mac_awake_without_an_agent_and_then_stops(self):
        self.assertEqual(self.cli("timer", "4h")[0], 0)
        for _ in range(7):  # longer than one session: the watchdog renews it
            self.assertGreater(self.keeper.remaining(), 0)
            self.now += 2000
            engine.reconcile(self.keeper)
        self.assertGreater(self.keeper.remaining(), 0)
        self.now += 401
        engine.reconcile(self.keeper)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)
        self.assertEqual(leases.read_leases(), [])

    def test_status_shows_it_apart_from_the_agents(self):
        self.hook("claude", "UserPromptSubmit", "s1", self.spawn_agent(500), cwd="/work/web-shop")
        self.cli("timer", "1h")
        self.now += 60
        report = self.status()
        self.assertEqual((report["timer"]["remaining"], report["timer"]["length"]), (3540, 3600))
        self.assertEqual([(x["agent"], x["folder"]) for x in report["leases"]], [("claude", "web-shop")])

    def test_off_leaves_working_agents_alone(self):
        self.hook("claude", "UserPromptSubmit", "s1", self.spawn_agent(500))
        self.cli("timer", "1h")
        self.assertIn("no timer", self.cli("timer", "off")[1])
        self.assertGreater(self.keeper.remaining(), 0)
        self.hook("claude", "Stop", "s1", 501)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_the_end_of_a_turn_leaves_the_timer_alone(self):
        sh = self.spawn_agent(500)
        self.cli("timer", "1h")
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.hook("claude", "Stop", "s1", sh)
        self.assertGreater(self.keeper.remaining(), 0)

    def test_the_session_ends_with_the_timer_even_if_no_watchdog_ends_it(self):
        self.cli("timer", "10m")
        self.assertEqual(self.keeper.remaining(), 600)
        self.assertEqual(self.keeper.calls.count("start:10"), 1)
        for _ in range(9):
            self.now += 61
            engine.reconcile(self.keeper)
        self.assertEqual([c for c in self.keeper.calls if c.startswith("start")], ["start:10"])  # no renewals

    def test_the_last_renewal_of_a_long_timer_ends_with_it(self):
        self.cli("timer", "2h")
        end = self.now + 7200
        while self.now < end - 60:
            self.now += 60
            engine.reconcile(self.keeper)
            self.assertGreater(self.keeper.remaining(), 0)
        self.assertLessEqual(self.now + self.keeper.remaining(), end + 60)

    def test_an_agent_gets_a_full_session_beside_a_short_timer(self):
        self.cli("timer", "10m")
        self.hook("claude", "UserPromptSubmit", "s1", self.spawn_agent(500))
        self.assertEqual(self.keeper.remaining(), 3600)

    def test_a_longer_timer_replaces_a_shorter_one(self):
        self.cli("timer", "50m")
        self.now += 5
        self.cli("timer", "60m")
        self.assertGreaterEqual(self.keeper.remaining(), 3600)

    def test_the_session_shrinks_to_the_timer_when_the_last_agent_stops(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.cli("timer", "10m")
        self.assertGreater(self.keeper.remaining(), 3500)
        self.hook("claude", "Stop", "s1", sh)
        self.assertLessEqual(self.keeper.remaining(), 660)
        self.assertGreaterEqual(self.keeper.remaining(), 600)

    def test_a_long_timer_is_refused_without_the_watchdog(self):
        self.watchdog = False
        code, text = self.cli("timer", "4h")
        self.assertEqual((code, leases.read_leases()), (1, []))
        self.assertIn("watchdog", text)
        self.assertEqual(self.cli("timer", "1h")[0], 0)

    def test_a_restart_ends_it_even_without_a_boot_id(self):
        self.boot = ""
        self.now = 864_000.0
        self.cli("timer", "24h")
        self.now = 100.0
        self.assertEqual(engine.reconcile(self.keeper), 0)

    def test_a_restart_ends_it(self):
        self.cli("timer", "1h")
        self.boot = "boot-2"
        engine.reconcile(self.keeper)
        self.assertEqual(leases.read_leases(), [])

    def test_the_watchdog_wakes_at_its_end(self):
        self.cli("timer", "1m")
        self.now += 50
        engine.reconcile(self.keeper)
        self.now += 6
        engine.reconcile(self.keeper)  # looks at the battery, so the end of the timer is what comes next
        asked = []

        class Queue:
            def control(self, changes, count, timeout):
                if count:
                    asked.append(timeout)

            def close(self):
                pass

        with mock.patch.object(watchdog.select, "kqueue", Queue), mock.patch.object(watchdog.time, "sleep"):
            watchdog.wait_for_change()
        self.assertAlmostEqual(asked[0], 4)

    def test_bad_input_changes_nothing(self):
        self.assertEqual(self.cli("timer", "soon")[0], 2)
        self.assertNotIn("start:60", self.keeper.calls)


class TestFolder(Base):
    def test_names(self):
        for cwd, name in (
            ("/work/web-shop/", "web-shop"),
            ("/work/web-shop/.claude/worktrees/brave-fox", "web-shop"),
            ("/", ""),
            (None, ""),
            ("/x/" + "a" * 300, "a" * leases.FOLDER_CHARS),
        ):
            self.assertEqual(leases.folder_name(cwd), name)

    def test_the_first_folder_stays(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh, cwd="/work/web-shop")
        self.hook("claude", "PreToolUse", "s1", sh, cwd="/work/web-shop/src")
        self.now += 120
        self.hook("claude", "PreToolUse", "s1", sh, cwd="/work/web-shop/src")
        self.assertEqual(self.lease("claude", "s1")["folder"], "web-shop")


class TestHeldBack(Base):
    def work(self):
        self.sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", self.sh)

    def sweep(self):
        self.now += 60
        engine.reconcile(self.keeper)
        return self.keeper.remaining() > 0

    def test_a_low_battery_ends_the_session_until_power_is_back(self):
        self.battery = Battery(11, False)
        self.work()
        self.assertTrue(self.sweep())
        self.battery = Battery(10, False)
        self.assertFalse(self.sweep())
        self.keeper.calls.clear()
        self.hook("claude", "PreToolUse", "s1", self.sh)  # hooks must not start it again
        self.assertNotIn("start:60", self.keeper.calls)
        with mock.patch.object(core, "current", lambda: self.keeper):
            report = cli.status_report()
        self.assertEqual((report["held_back"], report["battery_percent"]), ("battery", 10))
        self.battery = Battery(10, True)
        self.assertTrue(self.sweep())

    def test_heat_needs_a_real_cool_down(self):
        self.work()
        for level, awake in ((2, True), (3, False), (2, False), (1, True)):
            self.heat = level
            self.assertEqual(self.sweep(), awake, level)

    def test_whoever_starts_next_is_checked_at_once(self):
        self.battery = Battery(6, False)
        self.work()
        self.hook("claude", "Stop", "s1", self.sh)
        self.now += 2
        self.hook("claude", "UserPromptSubmit", "s2", self.spawn_agent(600))
        self.assertNotIn("start:60", self.keeper.calls)

    def test_a_session_is_ended_even_if_our_record_of_it_is_lost(self):
        self.work()
        (self.state / "state.json").unlink()
        self.battery = Battery(6, False)
        self.assertFalse(self.sweep())

    def test_a_failed_reading_changes_nothing(self):
        self.battery, self.heat = Battery(6, False), 3
        self.work()
        self.battery = self.heat = None
        self.assertFalse(self.sweep())
        self.battery = Battery(6, True)  # on power again, but the heat is still unknown
        self.assertFalse(self.sweep())
        self.heat = 2
        self.assertFalse(self.sweep())
        self.heat = 0
        self.assertTrue(self.sweep())
        self.battery = self.heat = None
        self.assertTrue(self.sweep())

    def test_the_watchdog_looks_again_as_soon_as_a_check_is_due(self):
        self.work()
        self.now += 50
        asked = []

        class Queue:
            def control(self, changes, count, timeout):
                if count:
                    asked.append(timeout)

            def close(self):
                pass

        with mock.patch.object(watchdog.select, "kqueue", Queue), mock.patch.object(watchdog.time, "sleep"):
            with mock.patch.object(watchdog, "_register", lambda *a: None):
                watchdog.wait_for_change()
        self.assertAlmostEqual(asked[0], engine.POWER_CHECK_SECONDS - 50)

    def test_nothing_is_held_back_when_nobody_works(self):
        self.battery = Battery(5, False)
        self.work()
        self.hook("claude", "Stop", "s1", self.sh)
        self.assertEqual(json.loads((self.state / "state.json").read_text())["held_back"], [])


class TestNoLostWakeUp(Base):
    def test_a_lease_removed_while_the_watchdog_reconciles_wakes_it(self):
        """The hook finds the session lock taken, so only the watchdog can end the session."""
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        began = time.monotonic()

        def before():
            with engine.locked():
                self.hook("claude", "Stop", "s1", sh)

        with mock.patch.object(watchdog, "SWEEP_SECONDS", 20):
            watchdog.wait_for_change(before)
        self.assertLess(time.monotonic() - began, 10)
        engine.reconcile(self.keeper)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)


class TestWatchdogWithoutKqueue(Base):
    def test_it_still_reconciles(self):
        passes = []
        with mock.patch.object(watchdog.select, "kqueue", side_effect=OSError("no descriptors")):
            with self.assertRaises(OSError):
                watchdog.wait_for_change(lambda: passes.append(1))
        self.assertEqual(passes, [1])


class TestSweepLooksAtTheSession(Base):
    def test_a_lost_session_is_replaced_on_the_next_sweep(self):
        self.hook("claude", "UserPromptSubmit", "s1", self.spawn_agent(500))
        self.keeper.ends_at = None
        self.now += engine.POWER_CHECK_SECONDS
        engine.reconcile(self.keeper)
        self.assertGreater(self.keeper.remaining(), 0)


class TestReadingPower(unittest.TestCase):
    def read(self, text):
        with mock.patch.object(procs, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, text, "")):
            return power.battery()

    def test_pmset_output(self):
        line = " -InternalBattery-0 (id=1)\t{}%; {}; 0:00 remaining present: true\n"
        self.assertEqual(self.read("Now drawing from 'AC Power'\n" + line.format(100, "charged")), (100, True))
        self.assertEqual(self.read("Now drawing from 'Battery Power'\n" + line.format(9, "discharging")), (9, False))
        self.assertEqual(self.read("Now drawing from 'AC Power'\n"), (100, True))  # a desktop Mac
        self.assertIsNone(self.read(""))
        self.assertIsNone(self.read("Now drawing from 'Battery Power'\n"))

    def test_the_heat_of_this_mac_can_be_read(self):
        self.assertIn(power.thermal_level(), range(5))


if __name__ == "__main__":
    unittest.main()
