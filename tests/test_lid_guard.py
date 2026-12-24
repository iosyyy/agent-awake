"""The lid guard. The script that would run as root runs here as the user, with a fake pmset."""

import os
import plistlib
import signal
import subprocess
import time
import unittest
from unittest import mock

from agent_awake import cli, config, engine, installer, lid, lid_guard, procs, watchdog

from .support import Base, TempHome

REAL_AS_ADMIN = lid_guard._as_admin
PMSET = """#!/bin/sh
case "$1 $2" in
"-g batt") cat "$FAKE/batt" ;;
"-g ") printf ' SleepDisabled\\t\\t%s\\n' "$(cat "$FAKE/disabled")" ;;
"-a disablesleep") [ ! -e "$FAKE/refuse$3" ] || exit 1; echo "$3" >"$FAKE/disabled"; echo "$3" >>"$FAKE/calls" ;;
*) exit 9 ;;
esac
"""


class TestScript(TempHome):
    def setUp(self):
        super().setUp()
        self.state.mkdir()
        self.fake = self.root / "root"
        self.fake.mkdir()
        self.program("pmset", PMSET)
        self.program("logger", "#!/bin/sh\n")
        self.program("sleep", "#!/bin/sh\nexec /bin/sleep 0.05\n")
        self.set("disabled", "0")
        self.readings()
        text = lid_guard.script_text().replace("PATH=/usr/bin", f"PATH={self.fake}:/usr/bin")
        self.script = self.root / "script"
        self.script.write_text(text)

    def readings(self):
        """All is well."""
        self.program("notifyutil", '#!/bin/sh\necho "com.apple.system.thermalpressurelevel $(cat "$FAKE/heat")"\n')
        self.set("heat", "0")
        self.set("batt", "Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t100%; charged")

    def program(self, name, text):
        (self.fake / name).write_text(text)
        (self.fake / name).chmod(0o755)

    def set(self, name, text):
        (self.fake / name).write_text(text + "\n")

    def disabled(self):
        return (self.fake / "disabled").read_text().strip() == "1"

    def request(self, age=0):
        lid_guard.request().write_text("awake\n")
        then = time.time() - age
        os.utime(lid_guard.request(), (then, then))

    def start(self):
        process = subprocess.Popen(["/bin/sh", str(self.script)], env={"FAKE": str(self.fake)})
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def holding(self):
        process = self.start()
        self.until(lambda: self.disabled() and lid_guard.holds())
        return process

    def until(self, what):
        end = time.time() + 10
        while not what():
            self.assertLess(time.time(), end, "it took too long")
            time.sleep(0.02)

    def ends_released(self, process, code=0):
        self.assertEqual(process.wait(10), code)
        self.assertFalse(self.disabled())
        self.assertFalse(lid_guard.holds())

    def test_it_holds_until_the_request_is_gone(self):
        self.request()
        process = self.holding()
        time.sleep(0.5)
        self.assertIsNone(process.poll())
        lid_guard.request().unlink()
        self.ends_released(process)

    def test_it_lets_go_when_the_request_gets_old(self):
        self.request()
        process = self.holding()
        self.request(age=31)
        self.ends_released(process)

    def test_both_sides_agree_on_how_long_a_request_is_good(self):
        self.assertIn(f"\nFRESH={lid_guard.FRESH_SECONDS} ", lid_guard.script_text())

    def test_no_request_an_old_one_or_one_from_the_future(self):
        for prepare in (lambda: None, lambda: self.request(age=31), lambda: self.request(age=-60)):
            prepare()
            self.ends_released(self.start())
        self.assertFalse((self.fake / "calls").exists())

    def test_what_a_crash_left_is_cleared_at_the_next_start(self):
        self.set("disabled", "1")
        lid_guard.MARK.touch()
        self.ends_released(self.start())

    def test_killed_and_started_again_it_goes_on(self):
        self.request()
        process = self.holding()
        process.send_signal(signal.SIGKILL)
        process.wait()
        self.assertTrue(self.disabled())
        process = self.holding()
        lid_guard.request().unlink()
        self.ends_released(process)

    def test_stopped_by_launchd_it_lets_go(self):
        self.request()
        process = self.holding()
        process.terminate()
        self.ends_released(process)

    def test_a_setting_of_somebody_else_is_left_alone(self):
        self.set("disabled", "1")
        self.request()
        self.assertEqual(self.start().wait(10), 0)
        self.assertTrue(self.disabled())
        self.assertFalse(lid_guard.holds())

    def test_battery_and_heat(self):
        self.request()
        low = "Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1234567)\t{}%; discharging; 0:10 remaining"
        for name, bad, good in (("batt", low.format(5), low.format(6)), ("heat", "3", "2")):
            with self.subTest(name):
                self.set(name, bad)
                self.ends_released(self.start())
                self.set(name, good)
                process = self.holding()
                self.set(name, bad)
                self.ends_released(process)
                self.set(name, good)

    def test_a_reading_it_cannot_understand_counts_as_bad(self):
        """The script has turned off the kernel's own protection, so it must not go on without knowing."""
        self.request()
        failing = "#!/bin/sh\nexit 1\n"
        battery = "Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1234567)\t{}; discharging"
        unknown = {
            "heat: the command fails": lambda: self.program("notifyutil", failing),
            "heat: nothing": lambda: self.set("heat", ""),
            "heat: no number": lambda: self.set("heat", "nominal"),
            "power: the command fails": lambda: (self.fake / "batt").unlink(),
            "power: nothing": lambda: self.set("batt", ""),
            "power: another source": lambda: self.set("batt", "Now drawing from 'Something New'\n 80%"),
            "power: no percentage": lambda: self.set("batt", battery.format("(no estimate)")),
        }
        for name, spoil in unknown.items():
            with self.subTest(name, when="at the start"):
                self.readings()
                spoil()
                (self.fake / "calls").unlink(missing_ok=True)
                self.ends_released(self.start())
                self.assertFalse((self.fake / "calls").exists())
            with self.subTest(name, when="while it holds"):
                self.readings()
                process = self.holding()
                spoil()
                self.ends_released(process)

    def test_a_ups_counts_as_a_battery(self):
        self.request()
        self.set("batt", "Now drawing from 'UPS Power'\n -InternalBattery-0 (id=1)\t80%; discharging")
        process = self.holding()
        self.set("batt", "Now drawing from 'UPS Power'\n -InternalBattery-0 (id=1)\t4%; discharging")
        self.ends_released(process)

    def test_when_it_cannot_let_go_launchd_has_to_start_it_again(self):
        self.request()
        process = self.holding()
        (self.fake / "refuse0").touch()
        lid_guard.request().unlink()
        self.assertNotEqual(process.wait(10), 0)
        self.assertTrue(lid_guard.holds())
        self.assertEqual(plistlib.loads(lid_guard.plist_text().encode())["KeepAlive"], {"SuccessfulExit": False})
        (self.fake / "refuse0").unlink()
        self.ends_released(self.start())


class TestInstalling(TempHome):
    def setUp(self):
        super().setUp()
        lid_guard.SCRIPT.parent.mkdir()

    def as_user(self, command, prompt):
        """What root would do, without what only root may do."""
        self.prompt = prompt
        fakes = "chown() { :; }; launchctl() { :; }; pmset() { echo \"$*\" >>'%s'; }\n" % (self.root / "pmset")
        done = subprocess.run(["/bin/sh", "-c", fakes + command], capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stderr), (0, ""))

    def test_allow_and_remove(self):
        with mock.patch.object(lid_guard, "_as_admin", self.as_user):
            self.assertEqual(lid_guard.installed(), "no")
            lid_guard.allow("why")
            self.assertEqual((lid_guard.installed(), self.prompt), ("yes", "why"))
            self.assertEqual(lid_guard.SCRIPT.stat().st_mode & 0o777, 0o755)
            self.assertEqual(lid_guard.PLIST.stat().st_mode & 0o777, 0o644)
            self.assertEqual(subprocess.run(["/bin/sh", "-n", str(lid_guard.SCRIPT)]).returncode, 0)
            lid_guard.MARK.touch()
            lid_guard.remove()
        self.assertEqual((self.root / "pmset").read_text(), "-a disablesleep 0\n")
        self.assertEqual((lid_guard.installed(), lid_guard.holds()), ("no", False))
        lid_guard.remove()  # nothing there: nobody is asked for a password

    def test_a_home_with_odd_characters(self):
        with mock.patch.dict(os.environ, {"AGENT_AWAKE_HOME": str(self.root / "it's $HOME `x`")}):
            with mock.patch.object(lid_guard, "_as_admin", self.as_user):
                lid_guard.allow()
            line = next(x for x in lid_guard.SCRIPT.read_text().splitlines() if x.startswith("REQUEST="))
            said = subprocess.run(["/bin/sh", "-c", line + '; printf %s "$REQUEST"'], capture_output=True, text=True)
            self.assertEqual(said.stdout, str(lid_guard.request()))

    def test_another_version_or_another_user(self):
        lid_guard.SCRIPT.write_text("old")
        self.assertEqual(lid_guard.installed(), "broken")

    def test_switched_off_in_system_settings(self):
        with mock.patch.object(lid_guard, "_as_admin", self.as_user):
            lid_guard.allow()
        with mock.patch.object(lid_guard, "_loaded", lambda: False):
            self.assertEqual(lid_guard.installed(), "broken")

    def test_when_launchd_refuses_nothing_stays(self):
        fakes = "chown() { :; }; sleep() { :; }; launchctl() { return 5; }\n"
        done = subprocess.run(["/bin/sh", "-c", fakes + lid_guard.install_command()], capture_output=True, text=True)
        self.assertEqual((done.returncode, lid_guard.installed()), (1, "no"))

    def test_files_deleted_by_hand_while_it_held(self):
        lid_guard.MARK.touch()
        with mock.patch.object(lid_guard, "_as_admin", self.as_user):
            lid_guard.remove()
        self.assertEqual((self.root / "pmset").read_text(), "-a disablesleep 0\n")
        self.assertFalse(lid_guard.holds())

    def test_the_guard_of_another_copy_is_not_ours(self):
        self.assertFalse(lid_guard.ours())
        with mock.patch.object(lid_guard, "_as_admin", self.as_user):
            lid_guard.allow()
            self.assertTrue(lid_guard.ours())
            with mock.patch.dict(os.environ, {"AGENT_AWAKE_HOME": str(self.root / "another")}):
                self.assertFalse(lid_guard.ours())

    def test_cancelled(self):
        answer = subprocess.CompletedProcess([], 1, "", "execution error: User canceled. (-128)")
        with mock.patch.object(procs, "run", return_value=answer) as run:
            with self.assertRaisesRegex(lid_guard.GuardError, "cancelled"):
                REAL_AS_ADMIN("true", "why")
        self.assertEqual(run.call_args.args[0][-2:], ["true", "why"])


class TestAsking(Base):
    def setUp(self):
        super().setUp()
        config.save(config.Config(closed_lid=True))
        self.shut = self.display = True
        for name, fake in (
            ("stay_awake_when_closed", lambda on: None),
            ("external_display_online", lambda: self.display),
            ("lid_closed", lambda: self.shut),
        ):
            patch = mock.patch.object(lid, name, fake)
            patch.start()
            self.addCleanup(patch.stop)
        lid_guard.SCRIPT.parent.mkdir()
        lid_guard.SCRIPT.touch()
        self.shell = self.spawn_agent(100)

    def asked(self):
        return lid_guard.request().exists()

    def written(self, ago):
        then = time.time() - ago
        os.utime(lid_guard.request(), (then, then))

    def test_it_is_ready_before_the_lid_is_shut(self):
        self.shut, self.display = False, True
        self.hook("claude", "PreToolUse", "s", self.shell)
        self.assertTrue(self.asked())
        self.written(10)
        engine.keep_lid_switch()
        self.assertLess(time.time() - lid_guard.request().stat().st_mtime, 5)

    def test_after_undocking_it_holds_for_the_rest_of_its_time(self):
        self.shut, self.display = False, True
        self.hook("claude", "PreToolUse", "s", self.shell)
        self.display = False
        self.written(20)
        engine.keep_lid_switch()
        self.assertGreater(time.time() - lid_guard.request().stat().st_mtime, 15)  # not made longer
        self.written(31)
        engine.keep_lid_switch()
        self.assertFalse(self.asked())

    def test_only_while_an_agent_works(self):
        self.assertFalse(self.asked())
        self.hook("claude", "PreToolUse", "s", self.shell)
        self.assertTrue(self.asked())
        self.hook("claude", "Stop", "s", self.shell)
        self.assertFalse(self.asked())

    def test_not_with_the_lid_open_and_no_display(self):
        self.shut = self.display = False
        self.hook("claude", "PreToolUse", "s", self.shell)
        engine.keep_lid_switch()
        self.assertFalse(self.asked())
        self.shut = True
        engine.keep_lid_switch()
        self.assertTrue(self.asked())

    def test_not_on_a_mac_without_a_lid(self):
        self.shut, self.display = None, True
        self.hook("claude", "PreToolUse", "s", self.shell)
        engine.keep_lid_switch()
        self.assertFalse(self.asked())

    def test_a_turn_ends_without_a_wait_while_the_lid_is_open(self):
        self.shut = False
        self.hook("claude", "PreToolUse", "s", self.shell)
        with mock.patch.object(lid_guard, "wait_until_released") as wait:
            self.hook("claude", "Stop", "s", self.shell)
            wait.assert_not_called()
            self.shut = True
            self.hook("claude", "PreToolUse", "s", self.shell)
            self.hook("claude", "Stop", "s", self.shell)
            wait.assert_called()

    def test_a_lid_shut_before_it_let_go(self):
        """The kernel must be made to look at the lid again, by the watchdog, once the guard has let go."""
        calls, holds = [], True
        self.shut = False
        self.hook("claude", "PreToolUse", "s", self.shell)
        with (
            mock.patch.object(lid_guard, "holds", lambda: holds),
            mock.patch.object(lid, "stay_awake_when_closed", calls.append),
        ):
            self.hook("claude", "Stop", "s", self.shell)
            self.shut, self.display = True, False
            waits = []

            def control(changes, count, timeout):
                nonlocal holds
                waits.append(timeout)
                holds = len(waits) < 3
                return []

            watchdog.wait_and_keep_lid(mock.Mock(control=control), 7)
        self.assertEqual(calls, [True, False])
        self.assertEqual(waits[:3], [watchdog.LID_SECONDS] * 3)
        self.assertGreater(waits[3], watchdog.LID_SECONDS)  # settled: no more looking every other second
        self.assertFalse(engine.State.load().lid_unsettled)

    def test_nothing_to_settle_with_a_display_or_an_open_lid(self):
        for shut, display in ((True, True), (False, False)):
            with self.subTest(shut=shut, display=display):
                self.shut, self.display = False, True
                self.hook("claude", "PreToolUse", "s", self.shell)
                with mock.patch.object(lid_guard, "holds", lambda: True):
                    self.hook("claude", "Stop", "s", self.shell)
                self.shut, self.display = shut, display
                calls = []
                with mock.patch.object(lid, "stay_awake_when_closed", calls.append):
                    engine.keep_lid_switch()
                self.assertEqual(calls, [])
                self.assertFalse(engine.State.load().lid_unsettled)

    def test_never_without_permission(self):
        lid_guard.SCRIPT.unlink()
        self.hook("claude", "PreToolUse", "s", self.shell)
        self.assertFalse(self.asked())

    def test_not_after_the_session_ended(self):
        self.hook("claude", "PreToolUse", "s", self.shell)
        lid_guard.request().unlink()
        self.now += engine.SESSION_SECONDS + 10
        engine.keep_lid_switch()
        self.assertFalse(self.asked())

    def test_commands(self):
        out = mock.patch("sys.stdout")
        with out, mock.patch.object(installer, "launchd_loaded", lambda: True):
            with mock.patch.object(lid, "can_connect", lambda: True), mock.patch.object(lid_guard, "allow") as allow:
                self.assertEqual(cli.main(["lid-guard", "allow", "--prompt", "why"]), 0)
                config.save(config.Config())
                with mock.patch("sys.stderr"):
                    self.assertEqual(cli.main(["lid-guard", "allow"]), 1)  # without closed_lid it would do nothing
            allow.assert_called_once_with("why")
            self.assertEqual(cli.main(["lid-guard"]), 0)
            with mock.patch.object(lid_guard, "remove", side_effect=lid_guard.GuardError("cancelled")):
                with mock.patch("sys.stderr"):
                    self.assertEqual(cli.main(["lid-guard", "remove"]), 1)


if __name__ == "__main__":
    unittest.main()
