"""What holds the Mac awake. The holder is replaced by a shell or by a macOS that only pretends to agree:
the real thing is tested in scripts/e2e.py."""

import contextlib
import io
import json
import os
import sys
import time
import unittest
from unittest import mock

from agent_awake import clock, config, core, engine, hold, leases, paths, procs

from .support import Base, TempHome


class StubKeeper(core.Keeper):
    """Runs a shell where the real one runs hold.py, so macOS is not asked for anything."""

    says = "ok"

    def command(self, seconds):
        script = f"echo '{self.says}'; while :; do sleep 0.2; done"
        return ["/bin/sh", "-c", script, str(core.HOLDER)]


class TestHolder(unittest.TestCase):
    """hold.py with a fake macOS and a fake clock."""

    def hold(self, *arguments, refuse=False, slept_through=0):
        self.asked, self.now, out = [], 1000.0, io.StringIO()

        def ask(kind, seconds):
            if refuse:
                raise OSError("macOS refused")
            self.asked.append((kind, seconds))

        def sleep(seconds):
            self.now += seconds + slept_through

        with (
            mock.patch.object(hold, "ask", ask),
            mock.patch.object(hold, "mono", lambda: self.now),
            mock.patch.object(hold.time, "sleep", sleep),
            mock.patch.object(hold.os, "dup2"),
            contextlib.redirect_stdout(out),
        ):
            code = hold.main(list(arguments))
        return code, out.getvalue().strip()

    def test_asks_for_idle_sleep_only_and_ends_on_time(self):
        self.assertEqual(self.hold("3600"), (0, "ok"))
        self.assertEqual(self.asked, [("PreventUserIdleSystemSleep", 3600)])
        self.assertEqual(self.now, 4600)

    def test_the_display_only_when_wanted(self):
        self.hold("60", "display")
        self.assertEqual([kind for kind, _ in self.asked], [hold.IDLE_SLEEP, hold.DISPLAY_SLEEP])

    def test_time_asleep_counts(self):
        self.hold("3600", slept_through=1800)
        self.assertLessEqual(self.now, 1000 + 3600 + 1860)

    def test_a_refusal_is_passed_on(self):
        self.assertEqual(self.hold("60", refuse=True), (1, "macOS refused"))

    def test_never_without_an_end(self):
        for seconds in ("0", "-1", "90000"):
            with self.subTest(seconds), self.assertRaises(ValueError):
                self.hold(seconds)


class TestCommand(unittest.TestCase):
    def test_our_own_program_with_a_time_limit(self):
        command = core.Keeper().command(3600)
        self.assertEqual(command[-2:], [str(core.HOLDER), "3600"])
        self.assertTrue(core.HOLDER.is_file())
        self.assertEqual(core.Keeper(keep_display_on=True).command(60)[-1], "display")


class TestSession(TempHome):
    def setUp(self):
        super().setUp()
        self.keeper = StubKeeper()
        self.addCleanup(self.keeper.end)

    def pid(self):
        return json.loads((paths.home() / "session.json").read_text())["pid"]

    def alive(self, pid):
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False

    def test_start_remaining_end(self):
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)
        self.assertTrue(self.keeper.start(60))
        self.assertAlmostEqual(self.keeper.remaining(), 3600, delta=5)
        pid = self.pid()
        self.assertTrue(self.keeper.end())
        self.assertFalse(self.alive(pid))
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_renewal_replaces_the_process(self):
        self.keeper.start(60)
        first = self.pid()
        self.keeper.start(60)
        self.assertNotEqual(self.pid(), first)
        self.assertFalse(self.alive(first))
        self.assertTrue(self.alive(self.pid()))

    def test_a_refusal_is_no_session_and_says_why(self):
        self.keeper.says = "macOS refused"
        self.assertFalse(self.keeper.start(60))
        self.assertEqual(self.keeper.problem, "macOS refused")
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_a_refused_renewal_keeps_the_running_session(self):
        self.keeper.start(60)
        first = self.pid()
        self.keeper.says = "macOS refused"
        self.assertFalse(self.keeper.start(60))
        self.assertEqual(self.pid(), first)
        self.assertGreater(self.keeper.remaining(), 0)

    def test_a_silent_holder_is_not_believed(self):
        self.keeper.command = lambda seconds: ["/bin/sleep", "30"]
        with mock.patch.object(core, "ANSWER_SECONDS", 0.2):
            self.assertFalse(self.keeper.start(60))
        self.assertIn("did not answer", self.keeper.problem)
        self.assertEqual(core._CHILDREN, set())

    def test_a_killed_process_means_no_session(self):
        self.keeper.start(60)
        os.kill(self.pid(), 9)
        os.waitpid(self.pid(), 0)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_a_reused_pid_is_never_signalled(self):
        self.keeper.start(60)
        pid = self.pid()
        self.addCleanup(lambda: core._stop(pid))
        with mock.patch.object(core, "HOLDER", "/somewhere/else/hold.py"):  # the pid runs something else by now
            self.assertEqual(self.keeper.remaining(), core.NO_SESSION)
            self.assertTrue(self.keeper.end())
            self.assertTrue(self.keeper._stop_recorded(pid))
        self.assertTrue(self.alive(pid))

    def test_no_signal_while_ps_cannot_confirm_the_process(self):
        self.keeper.start(60)
        pid = self.pid()
        with mock.patch.object(procs, "_ps", lambda args: None):
            self.assertGreater(self.keeper.remaining(), 0)  # and the session is not forgotten
            self.assertFalse(self.keeper.end())
            self.assertTrue(self.alive(pid))
        self.assertTrue(self.keeper.end())
        self.assertFalse(self.alive(pid))

    def test_recorded_before_anything_slow(self):
        """A hook killed while it waits for ps must not leave a session behind that nobody knows."""
        with mock.patch.object(procs, "_ps", side_effect=KeyboardInterrupt):
            self.assertTrue(self.keeper.start(60))
        self.assertGreater(self.keeper.remaining(), 0)

    def test_children_stopped_by_someone_else_leave_no_zombies(self):
        self.keeper.start(60)
        pid = self.pid()
        os.kill(pid, 15)
        (paths.home() / "session.json").unlink()  # a hook ended the session: only the pid's parent can reap it
        for _ in range(100):
            self.keeper.remaining()
            if not self.alive(pid):
                break
            time.sleep(0.02)
        self.assertFalse(self.alive(pid))
        self.assertNotIn(pid, core._CHILDREN)

    def test_a_session_from_before_a_reboot_does_not_count(self):
        self.keeper.start(60)
        pid = self.pid()
        self.addCleanup(lambda: core._stop(pid))
        with mock.patch.object(clock, "boot_id", lambda: "another-boot"):
            self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_the_session_does_not_inherit_the_lock(self):
        """A leaked lock descriptor would block every hook for as long as the session runs."""
        with engine.locked(1):
            self.assertTrue(self.keeper.start(60))
        with engine.locked(0):
            pass

    def test_a_missing_program_fails_softly(self):
        self.keeper.command = lambda seconds: ["/nonexistent/python"]
        before = len(os.listdir("/dev/fd"))
        self.assertFalse(self.keeper.start(60))
        self.assertEqual(len(os.listdir("/dev/fd")), before)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_damaged_record_is_ignored(self):
        paths.ensure_home()
        for text in ("", "[]", '{"pid": 1e400}', '{"pid": "x", "expires_at": 5}', '{"pid": 5}'):
            (paths.home() / "session.json").write_text(text)
            self.assertEqual(self.keeper.remaining(), core.NO_SESSION)


class TestLostRecords(Base):
    def test_a_lost_state_file_does_not_orphan_the_session(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        (self.state / "state.json").unlink()
        self.hook("claude", "Stop", "s1", sh)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)
        self.assertEqual(leases.read_leases(), [])


class TestConfig(TempHome):
    def test_defaults_need_no_file(self):
        self.assertEqual(config.load(), config.Config())
        self.assertFalse(core.current().keep_display_on or core.current().closed_lid)

    def test_the_settings_reach_the_session(self):
        config.save(config.Config(keep_display_on=True, closed_lid=True))
        self.assertTrue(core.current().keep_display_on and core.current().closed_lid)

    def test_damaged_or_unknown_values_fall_back(self):
        paths.ensure_home()
        for text in ("{", "[]", '{"backend": "something", "keep_display_on": "yes"}'):
            (paths.home() / "config.json").write_text(text)
            self.assertEqual(config.load(), config.Config())

    def test_parse_rejects_unknown_settings(self):
        for key, value in (("keep_display_on", "1"), ("other", "true")):
            with self.assertRaises(ValueError):
                config.parse(key, value)


if __name__ == "__main__":
    sys.exit(unittest.main())
