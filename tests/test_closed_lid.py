"""The closed_lid setting. The kernel's switch is a fake here; whole days are played in scripts/simulate.py."""

import contextlib
import importlib.util
import io
import json
import unittest
from pathlib import Path
from unittest import mock

from agent_awake import cli, closed_lid, config, core, engine, installer, lid, power, watchdog

from .support import Base

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "simulate.py"
spec = importlib.util.spec_from_file_location("simulate_script", SCRIPT)
simulate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(simulate)


class TestSimulation(unittest.TestCase):
    def test_every_scenario(self):
        for scenario in (*simulate.ORDINARY, *simulate.LID):
            with self.subTest(scenario.__name__):
                self.assertEqual(simulate.play(scenario)[0], "")


class TestSwitch(Base):
    def setUp(self):
        super().setUp()
        config.save(config.Config(closed_lid=True))
        self.calls, self.refuse, self.display = [], set(), False
        for target, name, fake in (
            (lid, "stay_awake_when_closed", self.switch),
            (lid, "external_display_online", lambda: self.display),
        ):
            patch = mock.patch.object(target, name, fake)
            patch.start()
            self.addCleanup(patch.stop)
        self.shell = self.spawn_agent(100)

    def switch(self, on):
        if on in self.refuse:
            raise lid.LidError("refused")
        self.calls.append((on, closed_lid.is_on()))

    def work(self):
        self.hook("claude", "PreToolUse", "s", self.shell)

    def stop(self):
        self.hook("claude", "Stop", "s", self.shell)

    def test_the_marker_is_there_whenever_the_switch_may_be_on(self):
        self.work()
        self.stop()
        self.assertEqual(self.calls, [(True, True), (False, True)])
        self.assertFalse(closed_lid.is_on())

    def test_not_set_on_every_tool_call_but_every_minute(self):
        self.work()
        self.now += 10
        self.work()
        self.assertEqual(len(self.calls), 1)
        self.now += 50
        self.work()
        self.assertEqual([on for on, _ in self.calls], [True, True])

    def test_the_watchdog_sets_it_again_within_seconds(self):
        """macOS writes the same switch: it clears it after the lid was opened or a display was unplugged."""
        self.work()
        waits = []

        def control(changes, count, timeout):
            waits.append(timeout)
            return ["a lease changed"] if len(waits) == 4 else []

        kq = mock.Mock(control=control)
        watchdog.wait_and_keep_lid(kq, 60)
        self.assertEqual(waits, [watchdog.LID_SECONDS] * 4)
        self.assertEqual([on for on, _ in self.calls], [True] * 4)

    def test_the_watchdog_waits_in_one_go_when_the_switch_is_not_wanted(self):
        self.work()
        self.stop()
        self.calls.clear()
        kq = mock.Mock(control=mock.Mock(return_value=[]))
        watchdog.wait_and_keep_lid(kq, 60)
        kq.control.assert_called_once()
        self.assertGreater(kq.control.call_args.args[2], 59)
        self.assertEqual(self.calls, [])

    def test_setting_it_again_never_outlives_the_reason(self):
        self.work()
        with engine.locked():
            engine.keep_lid_switch()  # somebody else is deciding right now: leave it to them
        self.assertEqual(len(self.calls), 1)
        self.stop()
        engine.keep_lid_switch()
        self.assertEqual(self.calls[-1][0], False)
        self.assertFalse(closed_lid.is_on())

    def test_setting_it_again_stops_with_the_session(self):
        self.work()
        self.now += engine.SESSION_SECONDS + 10
        engine.keep_lid_switch()
        self.assertEqual(len(self.calls), 1)

    def test_docked_it_is_left_alone_and_set_once_undocked(self):
        self.display = True
        self.work()
        engine.keep_lid_switch()
        self.assertEqual(self.calls, [])
        self.display = False
        engine.keep_lid_switch()
        self.assertEqual(self.calls, [(True, True)])

    def test_without_a_marker_it_is_not_turned_on(self):
        with mock.patch.object(closed_lid.os, "replace", side_effect=OSError("disk full")):
            self.assertIn("disk full", closed_lid.turn_on("boot-1"))
        self.assertEqual(self.calls, [])

    def test_a_failed_off_is_tried_again(self):
        self.work()
        self.refuse = {False}
        self.stop()
        self.assertTrue(closed_lid.is_on())
        self.assertEqual(watchdog.next_sweep([], self.now), watchdog.WORKING_SWEEP_SECONDS)
        self.refuse = set()
        engine.reconcile(self.keeper)
        self.assertFalse(closed_lid.is_on())
        self.assertEqual(watchdog.next_sweep([], self.now), watchdog.SWEEP_SECONDS)

    def test_a_lost_or_damaged_state_file_does_not_leave_it_on(self):
        self.work()
        (self.state / "state.json").write_text("{")
        self.stop()
        self.assertFalse(closed_lid.is_on())

    def test_a_lost_state_file_does_not_turn_it_off_while_an_agent_works(self):
        self.work()
        (self.state / "state.json").unlink()
        self.now += 5
        self.work()
        self.assertTrue(all(on for on, _ in self.calls))
        self.assertTrue(engine.State.load().owned)

    def test_a_damaged_marker_counts_as_ours(self):
        self.work()
        (self.state / "lid.json").write_text("{")
        self.stop()
        self.assertEqual(self.calls[-1][0], False)

    def test_after_a_restart_only_the_marker_is_removed(self):
        self.work()
        self.boot, self.now = "boot-2", 500.0
        self.table.clear()
        engine.reconcile(self.keeper)
        self.assertFalse(closed_lid.is_on())
        self.assertEqual([on for on, _ in self.calls], [True])

    def test_letting_go_for_good_ignores_the_external_display(self):
        self.work()
        self.display = True
        engine.end_session(self.keeper)
        self.assertTrue(closed_lid.is_on())
        engine.end_session(self.keeper, for_good=True)
        self.assertFalse(closed_lid.is_on())

    def test_a_low_battery_turns_it_off_even_if_the_session_cannot_be_ended(self):
        self.work()
        self.keeper.fail_end = True
        self.battery = power.Battery(9, False)
        self.now += 60
        engine.reconcile(self.keeper)
        self.assertFalse(closed_lid.is_on())

    def test_a_session_that_does_not_start_does_not_turn_it_on(self):
        self.keeper.start = lambda minutes: False
        self.work()
        self.assertEqual(self.calls, [])


class TestSetting(Base):
    def run_cli(self, *words):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(words))
        return code, out.getvalue() + err.getvalue()

    @contextlib.contextmanager
    def allow(self, closed=False, watchdog_loaded=True, connects=True):
        with (
            mock.patch.object(lid, "lid_closed", lambda: closed),
            mock.patch.object(lid, "can_connect", lambda: connects),
            mock.patch.object(installer, "launchd_loaded", lambda: watchdog_loaded),
        ):
            yield

    def test_off_by_default(self):
        self.assertFalse(config.Config().closed_lid)

    def test_only_a_real_true_in_the_file_counts(self):
        (self.state / "config.json").write_text(json.dumps({"closed_lid": "false"}))
        self.assertFalse(config.load().closed_lid)

    def test_turned_on_and_shown(self):
        with self.allow():
            self.assertEqual(self.run_cli("config", "closed_lid", "true")[0], 0)
            report = json.loads(self.run_cli("status", "--json")[1])
        self.assertTrue(report["settings"]["closed_lid"])

    def test_refused_with_a_reason(self):
        for allowed, reason in (
            (self.allow(closed=None), "no lid"),
            (self.allow(watchdog_loaded=False), "watchdog"),
            (self.allow(connects=False), "does not let"),
        ):
            with self.subTest(reason), allowed:
                code, said = self.run_cli("config", "closed_lid", "true")
                self.assertEqual(code, 1)
                self.assertIn(reason, said)
                self.assertFalse(config.load().closed_lid)

    def test_a_hook_that_started_before_the_setting_changed_does_not_bring_it_back(self):
        config.save(config.Config(closed_lid=True))
        early = core.current()
        config.save(config.Config())
        engine.reconcile(early)
        self.assertFalse(early.closed_lid)

    def test_can_always_be_turned_off(self):
        config.save(config.Config(closed_lid=True))
        with self.allow(watchdog_loaded=False, connects=False):
            self.assertEqual(self.run_cli("config", "closed_lid", "false")[0], 0)
        self.assertFalse(config.load().closed_lid)


if __name__ == "__main__":
    unittest.main()
