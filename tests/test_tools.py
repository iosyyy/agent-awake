"""Logging, child processes, the audit and the status command."""

import contextlib
import io
import json
import subprocess
import sys
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from agent_awake import audit, cli, clock, core, engine, installer, log, paths, procs, watchdog

from .support import Base, TempHome

REPO = Path(__file__).resolve().parent.parent


class TestChildProcesses(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "darwin", "posix_spawn is what macOS uses")
    def test_system_commands_are_spawned_not_forked(self):
        """A fork runs system fork handlers with our stderr attached; see procs.run."""

        def no_fork(*args):
            raise AssertionError("forked")

        owner = subprocess if hasattr(subprocess, "_fork_exec") else subprocess._posixsubprocess
        name = "_fork_exec" if hasattr(subprocess, "_fork_exec") else "fork_exec"
        with mock.patch.object(owner, name, no_fork):
            self.assertEqual(procs.run(["/bin/echo", "hi"], timeout=10).stdout, "hi\n")

    def test_no_module_starts_children_any_other_way(self):
        for path in (REPO / "agent_awake").rglob("*.py"):
            if path.name not in ("procs.py", "plugins.py"):  # plugins.py holds the text of files for other programs
                text = path.read_text(encoding="utf-8")
                self.assertNotIn("subprocess.run(", text, path.name)
                self.assertNotIn("Popen(", text, path.name)

    def test_boot_id_is_stable(self):
        self.assertEqual(clock.boot_id(), clock.boot_id())
        if sys.platform == "darwin":
            self.assertRegex(clock.boot_id(), r"^[0-9A-F-]{36}$")

    def test_clock_never_runs_behind_real_time(self):
        before = clock.mono()
        time.sleep(0.05)
        self.assertGreater(clock.mono(), before)


class TestLogs(TempHome):
    def test_the_log_is_bounded(self):
        with mock.patch.object(log, "LOG_MAX_BYTES", 2000):
            for i in range(200):
                log.log(f"line {i}")
        self.assertLess((paths.home() / "log").stat().st_size, 2200)
        self.assertIn("line 199", (paths.home() / "log").read_text())

    def run_with_stderr(self, code, stderr_path, mode="wb"):
        with open(stderr_path, mode) as err:
            subprocess.run([sys.executable, "-c", code], stderr=err, cwd=REPO, check=True, timeout=30)

    def test_the_watchdog_stderr_file_is_emptied_when_it_grows(self):
        path = self.root / "watch.err"
        code = (
            "import os; from agent_awake.log import bound_stderr\n"
            "os.write(2, b'x' * 5000); bound_stderr(1000); os.write(2, b'after')"
        )
        self.run_with_stderr(code, path)
        self.assertEqual(path.read_bytes(), b"after")  # no hole of zero bytes in front

    def test_a_small_stderr_file_is_left_alone(self):
        path = self.root / "watch.err"
        self.run_with_stderr(
            "import os; from agent_awake.log import bound_stderr; os.write(2, b'x'); bound_stderr()", path
        )
        self.assertEqual(path.read_bytes(), b"x")


class TestWatchdogPace(TempHome):
    def test_a_watchdog_that_is_woken_all_the_time_still_paces_itself(self):
        class Enough(BaseException):
            pass

        slept, passes = [], []

        def one_pass(keeper):
            passes.append(keeper)
            if len(passes) == 4:
                raise Enough

        with (
            mock.patch.object(watchdog.engine, "reconcile", one_pass),
            mock.patch.object(watchdog, "wait_for_change", lambda before: before()),
            mock.patch.object(watchdog, "bound_stderr", lambda: None),
            mock.patch.object(watchdog.time, "sleep", slept.append),
            self.assertRaises(Enough),
        ):
            watchdog.watch()
        self.assertEqual(len(slept), 3)
        self.assertTrue(all(pause > 0.9 for pause in slept))


class TestAudit(unittest.TestCase):
    SINCE = datetime(2026, 1, 1)
    POWER = (
        "2026-01-02 10:00:01 +0000 Sleep   Entering Sleep state due to 'Clamshell Sleep':TCPKeepAlive=active\n"
        "2026-01-02 11:00:00 +0000 Notification  Display is turned off\n"
        "2026-01-02 12:00:00 +0000 Sleep   Entering Sleep state due to 'Maintenance Sleep':x\n"
    )

    def test_only_events_right_after_a_change_are_linked(self):
        ours = audit.events("2026-01-02 10:00:00 [7] no agent working; ended session\n", audit.OURS, self.SINCE)
        system = audit.events(self.POWER, audit.SYSTEM, self.SINCE)
        self.assertEqual(len(system), 2)  # maintenance sleep is normal and ignored
        pairs = audit.linked(system, ours)
        self.assertEqual([s[1] for s, _ in pairs], ["Entering Sleep state due to 'Clamshell Sleep'"])

    def test_bad_date_is_reported(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(audit.main("yesterday"), 2)


class TestStatus(Base):
    def status(self, *args):
        out = io.StringIO()
        with (
            mock.patch.object(core, "current", lambda: self.keeper),
            mock.patch.object(installer, "launchd_loaded", lambda: False),
            contextlib.redirect_stdout(out),
        ):
            self.assertEqual(cli.main(["status", *args]), 0)
        return out.getvalue()

    def test_text_says_what_is_covered(self):
        out = self.status()
        self.assertIn("idle sleep only", out)
        self.assertIn("none; the Mac may sleep", out)
        self.assertIsNone(json.loads(self.status("--json"))["session_remaining"])

    def test_json(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        report = json.loads(self.status("--json"))
        self.assertEqual((report["session_remaining"], report["problem"]), (3600, None))
        self.assertEqual([lease["live"] for lease in report["leases"]], [True])

    def test_why_a_session_could_not_start_is_shown_until_one_does(self):
        works = self.keeper.start
        self.keeper.start, self.keeper.problem = lambda minutes: False, "macOS refused"
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.assertIn("PROBLEM:     macOS refused", self.status())
        self.keeper.start = works
        self.now += engine.FAILURE_BACKOFF_SECONDS + 1
        self.hook("claude", "PreToolUse", "s1", sh)
        self.assertNotIn("PROBLEM", self.status())


class TestConfigCommand(Base):
    def test_a_change_ends_the_session_and_starts_a_new_one(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        with mock.patch.object(core, "current", lambda: self.keeper), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["config", "keep_display_on", "true"]), 0)
        self.assertEqual(self.keeper.calls.count("end"), 1)
        self.assertEqual(self.keeper.calls.count("start:60"), 2)
        self.assertTrue(json.loads((self.state / "config.json").read_text())["keep_display_on"])

    def test_bad_values_change_nothing(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["config", "wait_minutes", "7"]), 2)
        self.assertFalse((self.state / "config.json").exists())


class TestRepository(unittest.TestCase):
    def test_no_personal_paths_and_chinese_only_in_translations(self):
        files = subprocess.run(
            ["git", "ls-files", "-co", "--exclude-standard"], cwd=REPO, capture_output=True, text=True
        )
        if files.returncode != 0:
            self.skipTest("not a git checkout")
        for name in files.stdout.splitlines():
            path = REPO / name
            if not path.is_file():
                continue
            picture = path.suffix == ".png"  # only its metadata is text
            text = path.read_bytes().decode("latin-1") if picture else path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"/Users/(?!you\b)[A-Za-z]", name)
            if name != "README.zh-CN.md" and not name.startswith("app/Languages/"):
                self.assertNotRegex(text, r"[\u4e00-\u9fff]", name)
