"""When the Mac is kept awake and when it is not: hooks, leases, sessions and the watchdog."""

import errno
import fcntl
import json
import os
import select
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from agent_awake import clock, core, engine, hooks, leases, paths, procs, watchdog
from agent_awake.procs import Proc

from .support import Base, TempHome

REPO = Path(__file__).resolve().parent.parent


class TestStartAndStop(Base):
    def test_activity_starts_a_one_hour_session(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.assertIn("start:60", self.keeper.calls)
        self.assertEqual(self.keeper.remaining(), 3600)
        self.assertEqual(self.lease("claude", "s1")["pid"], 500)

    def test_stop_ends_the_session(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.hook("claude", "Stop", "s1", sh)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)
        self.assertFalse(leases.lease_path("claude", "s1").exists())

    def test_session_start_alone_does_not_keep_awake(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "SessionStart", "s1", sh)
        self.assertEqual(self.keeper.calls, [])

    def test_codex_interrupt_counts_as_stop(self):
        sh = self.spawn_agent(700, "codex")
        self.hook("codex", "UserPromptSubmit", "t1", sh)
        self.hook("codex", "Interrupt", "t1", sh)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_missing_session_id_is_ignored(self):
        hooks.handle_hook("claude", {"hook_event_name": "PreToolUse"}, self.keeper)
        self.assertEqual(self.keeper.calls, [])


class TestMultipleAgents(Base):
    def test_one_session_for_many_agents_and_close_only_after_last(self):
        a, b = self.spawn_agent(500), self.spawn_agent(600, "codex")
        self.hook("claude", "UserPromptSubmit", "s1", a)
        self.hook("codex", "UserPromptSubmit", "t1", b)
        self.hook("claude", "PreToolUse", "s1", a)
        self.assertEqual(self.keeper.calls.count("start:60"), 1)
        self.hook("claude", "Stop", "s1", a)
        self.assertGreater(self.keeper.remaining(), 0, "codex still working, must stay awake")
        self.hook("codex", "Stop", "t1", b)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_repeated_activity_reuses_one_lease_file(self):
        sh = self.spawn_agent(500)
        for _ in range(5):
            self.hook("claude", "PreToolUse", "s1", sh)
        self.assertEqual(len(list(paths.leases_dir().glob("*.json"))), 1)

    def test_concurrent_hooks_never_start_twice(self):
        """Many real processes racing through the file lock start one session."""
        marker = self.state / "starts"
        runner = (
            "import sys, os\n"
            "from agent_awake import hooks, procs\n"
            "from agent_awake.core import Keeper\n"
            "class B(Keeper):\n"
            f"    def remaining(self): return 3000 if os.path.exists({str(marker)!r}) else 0\n"
            f"    def start(self, m): open({str(marker)!r}, 'a').write('x'); return True\n"
            "    def end(self): return True\n"
            "procs.process_table = lambda: {}\n"
            "hooks.handle_hook('claude', {'hook_event_name': 'UserPromptSubmit', 'session_id': sys.argv[1]}, B())\n"
        )
        env = dict(os.environ, AGENT_AWAKE_HOME=str(self.state))
        racers = [subprocess.Popen([sys.executable, "-c", runner, f"s{i}"], env=env, cwd=REPO) for i in range(12)]
        for racer in racers:
            racer.wait(timeout=60)
        self.assertEqual(marker.read_text(), "x")


class TestCrashAndExpiry(Base):
    def test_dead_agent_process_is_cleaned_up_by_sweep(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        del self.table[500]  # app quit or crashed: no Stop hook ever ran
        engine.reconcile(self.keeper)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)
        self.assertFalse(leases.lease_path("claude", "s1").exists())

    def test_reused_pid_with_other_name_counts_as_dead(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.table[500] = Proc(1, "/Applications/Safari.app/Contents/MacOS/Safari", "t0")
        engine.reconcile(self.keeper)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_reused_pid_with_same_name_but_new_start_time_counts_as_dead(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.spawn_agent(500, start="t9")  # another claude got the same pid later
        engine.reconcile(self.keeper)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_resumed_session_in_a_new_process_refreshes_the_pid(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        del self.table[500]
        sh2 = self.spawn_agent(600)  # `claude --resume s1` without a Stop in between
        self.hook("claude", "PreToolUse", "s1", sh2)
        self.assertEqual(self.lease("claude", "s1")["pid"], 600)
        engine.reconcile(self.keeper)
        self.assertGreater(self.keeper.remaining(), 0)

    def test_lease_without_activity_for_an_hour_is_stale(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.age_lease("claude", "s1", leases.LEASE_TTL_SECONDS + 1)
        engine.reconcile(self.keeper)
        self.assertFalse(leases.lease_path("claude", "s1").exists())

    def test_session_expires_by_itself_without_any_watchdog(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.now += 3600 + 1  # nothing ran for an hour
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_activity_renews_before_expiry(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.now += 20 * 60  # 40 min left -> below the 45 min renew line
        self.hook("claude", "PreToolUse", "s1", sh)
        self.assertEqual(self.keeper.calls.count("start:60"), 2)
        self.assertEqual(self.keeper.remaining(), 3600)

    def test_fast_path_skips_the_core_on_frequent_tool_calls(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        before = len(self.keeper.calls)
        self.now += 10
        self.hook("claude", "PreToolUse", "s1", sh)
        self.assertEqual(len(self.keeper.calls), before)

    def test_user_ending_session_is_noticed_and_restarted(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.keeper.end()
        self.now += engine.VERIFY_EVERY_SECONDS + 1
        self.hook("claude", "PreToolUse", "s1", sh)
        self.assertGreater(self.keeper.remaining(), 0)

    def test_failed_end_is_retried_by_the_next_sweep(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.keeper.fail_end = True
        self.hook("claude", "Stop", "s1", sh)
        self.assertGreater(self.keeper.remaining(), 0)
        self.keeper.fail_end = False
        self.now += 5
        engine.reconcile(self.keeper)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)


class TestClockAndBoot(Base):
    def test_wall_clock_changes_do_not_age_or_revive_leases(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        old = time.time() - 10 * 3600  # file mtime far in the past, as after a forward jump
        os.utime(leases.lease_path("claude", "s1"), (old, old))
        engine.reconcile(self.keeper)
        self.assertTrue(leases.lease_path("claude", "s1").exists())
        self.assertGreater(self.keeper.remaining(), 0)

    def test_reboot_resets_state_and_old_leases(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.boot = "boot-2"
        self.assertFalse(engine.State.load().owned)
        engine.reconcile(self.keeper)
        self.assertFalse(leases.lease_path("claude", "s1").exists())

    def test_unreadable_boot_id_does_not_forget_ownership(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.boot = ""
        self.assertTrue(engine.State.load().owned)

    def test_slow_calls_do_not_disown_our_session(self):
        sh = self.spawn_agent(500)
        real_remaining = self.keeper.remaining
        slow = {"left": 1}

        def slow_remaining():
            if slow["left"]:
                slow["left"] -= 1
                self.now += 6  # e.g. a launch plus retry took 6 s
            return real_remaining()

        self.keeper.remaining = slow_remaining
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.now += engine.VERIFY_EVERY_SECONDS + 1
        self.hook("claude", "PreToolUse", "s1", sh)
        self.hook("claude", "Stop", "s1", sh)
        self.assertEqual(real_remaining(), core.NO_SESSION, "our own session must still be ended")


class TestHookCost(Base):
    def test_failed_start_is_backed_off(self):
        sh = self.spawn_agent(500)
        self.keeper.start = lambda m: (self.keeper.calls.append("start-fail"), False)[1]
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.now += 10
        self.hook("claude", "PreToolUse", "s1", sh)
        self.assertEqual(self.keeper.calls.count("start-fail"), 1)

    def test_unknown_agent_process_is_not_searched_on_every_hook(self):
        calls = {"n": 0}

        def counting_table():
            calls["n"] += 1
            return {}

        with mock.patch.object(procs, "process_table", counting_table):
            self.hook("claude", "UserPromptSubmit", "s1", 999)
            self.now += 5
            self.hook("claude", "PreToolUse", "s1", 999)
            first = calls["n"]
            self.now += leases.REDISCOVER_EVERY_SECONDS + 1
            self.hook("claude", "PreToolUse", "s1", 999)
        self.assertEqual(first, 1)
        self.assertEqual(calls["n"], 2)


class TestLeaseRobustness(Base):
    def test_bad_pid_value_does_not_crash(self):
        paths.leases_dir().mkdir(parents=True)
        (paths.leases_dir() / "codex-x.json").write_text(json.dumps({"agent": "codex", "session": "x", "pid": "1.5"}))
        found = leases.read_leases()
        self.assertEqual(len(found), 1)
        self.assertIsNone(found[0].pid)

    def test_corrupt_lease_is_dropped_only_under_the_lock(self):
        paths.leases_dir().mkdir(parents=True)
        bad = paths.leases_dir() / "codex-y.json"
        bad.write_text("{not json")
        old = time.time() - leases.UNREADABLE_GRACE_SECONDS - 5
        os.utime(bad, (old, old))
        self.assertEqual(leases.read_leases(), [])
        self.assertTrue(bad.exists(), "an unlocked reader may be seeing a write in progress")
        engine.reconcile(self.keeper)
        self.assertFalse(bad.exists())

    def test_freshly_torn_lease_keeps_the_session_on(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        leases.lease_path("claude", "s1").write_bytes(b'{"agent": "cla')  # hook killed mid-write
        engine.reconcile(self.keeper)
        self.assertGreater(self.keeper.remaining(), 0)
        self.assertTrue(leases.lease_path("claude", "s1").exists())

    def test_in_place_refresh_never_truncates(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        path = leases.lease_path("claude", "s1")
        inode, size = path.stat().st_ino, path.stat().st_size
        self.now += 5
        self.hook("claude", "PreToolUse", "s1", sh)
        self.assertEqual((path.stat().st_ino, path.stat().st_size), (inode, leases.LEASE_BYTES))
        self.assertEqual(size, leases.LEASE_BYTES)

    def test_huge_integers_do_not_break_state_or_leases(self):
        (self.state / "state.json").write_text('{"boot": "boot-1", "expires_at": ' + "9" * 400 + "}")
        self.assertEqual(engine.State.load().expires_at, 0.0)
        paths.leases_dir().mkdir(parents=True, exist_ok=True)
        (paths.leases_dir() / "codex-h.json").write_text('{"pid": 5, "touched": ' + "9" * 400 + "}")
        engine.reconcile(self.keeper)

    def test_monotonic_clock_going_back_means_reboot_even_without_boot_id(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.boot = ""
        self.now -= 10_000  # rebooted: monotonic restarted
        self.assertFalse(engine.State.load().owned)

    def test_boot_id_recovering_after_a_failed_lookup_keeps_ownership(self):
        self.boot = ""
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.boot = "boot-1"
        state = engine.State.load()
        self.assertTrue(state.owned)
        self.assertEqual(state.boot, "boot-1")

    def test_failing_ps_does_not_erase_a_known_pid(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.now += engine.VERIFY_EVERY_SECONDS + 1

        def broken(pid):
            raise procs.PsFailed

        with mock.patch.object(procs, "proc_info", broken), mock.patch.object(procs, "process_table", lambda: {}):
            self.hook("claude", "PreToolUse", "s1", sh)
        self.assertEqual(self.lease("claude", "s1")["pid"], 500)

    def test_out_of_range_pids_are_treated_as_unknown(self):
        paths.leases_dir().mkdir(parents=True, exist_ok=True)
        for i, pid in enumerate([1e400, 10**30, -5, True]):
            (paths.leases_dir() / f"codex-{i}.json").write_text(
                json.dumps({"pid": pid}) if pid != 1e400 else '{"pid": 1e400}'
            )
        self.assertTrue(all(lease.pid is None for lease in leases.read_leases()))
        self.assertFalse(procs.pid_alive(10**30, None, None, None))

    def test_resumed_session_refreshes_when_the_old_pid_was_reused(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.table[500] = Proc(1, "/Applications/Safari.app/Contents/MacOS/Safari", "t5")  # pid reused
        self.now += leases.VERIFY_EVERY_SECONDS + 1  # identity is fully re-checked once a minute
        sh2 = self.spawn_agent(600)
        self.hook("claude", "PreToolUse", "s1", sh2)
        self.assertEqual(self.lease("claude", "s1")["pid"], 600)
        engine.reconcile(self.keeper)
        self.assertGreater(self.keeper.remaining(), 0)

    def test_corrupt_state_file_falls_back_to_defaults(self):
        (self.state / "state.json").write_text(json.dumps({"boot": "boot-1", "owned": True, "expires_at": "soon"}))
        state = engine.State.load()
        self.assertEqual(state.expires_at, 0.0)


class TestTornWritesAndSlowCalls(Base):
    def test_short_pwrite_falls_back_to_a_full_replace(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.now += 5
        with mock.patch.object(os, "pwrite", lambda fd, data, off: 100):
            self.hook("claude", "PreToolUse", "s1", sh)
        body = self.lease("claude", "s1")
        self.assertEqual((body["touched"], body["process_start"]), (self.now, "t0"))

    def test_fresh_torn_lease_survives_a_wall_clock_step_back(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        path = leases.lease_path("claude", "s1")
        path.write_bytes(b'{"agent": "cla')
        future = time.time() + 600
        os.utime(path, (future, future))
        engine.reconcile(self.keeper)
        self.assertTrue(path.exists())
        self.assertGreater(self.keeper.remaining(), 0)

    def test_a_torn_lease_dated_in_the_future_still_runs_out(self):
        paths.leases_dir().mkdir(parents=True)
        path = paths.leases_dir() / "claude-s1.json"
        path.write_bytes(b"{")
        future = time.time() + 365 * 86400
        os.utime(path, (future, future))
        engine.reconcile(self.keeper)
        self.assertLessEqual(path.stat().st_mtime, time.time() + 1)  # its grace period has started

    def test_process_start_times_do_not_depend_on_the_time_zone(self):
        self.assertEqual(procs.C_LOCALE["TZ"], "UTC")

    def test_very_long_session_id_still_works(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "x" * 3000 + "\u00e9" * 400, sh)
        self.assertGreater(self.keeper.remaining(), 0)

    def test_reboot_hidden_inside_the_slack_is_detected_from_expires_at(self):
        sh = self.spawn_agent(500)
        self.now = 30.0
        self.boot = ""
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.now = 10.0  # rebooted; boot id unreadable; clock only 20 s behind
        self.assertFalse(engine.State.load().owned)


class TestBackgroundEdgeCases(Base):
    def bash_bg(self, event, sh, session="s1"):
        with mock.patch.object(os, "getppid", lambda: sh):
            hooks.handle_hook(
                "claude",
                {
                    "hook_event_name": event,
                    "session_id": session,
                    "tool_name": "Bash",
                    "tool_input": {"command": "./server", "run_in_background": True},
                },
                self.keeper,
            )

    def test_task_that_execs_is_still_tracked(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.bash_bg("PreToolUse", sh)
        self.table[900] = Proc(500, "/bin/zsh", "x1", 900)
        self.cmds[900] = TestBackgroundTasks.SNAP
        self.bash_bg("PostToolUse", sh)
        self.table[900] = Proc(500, "/srv/app/server", "x1", 900)  # later exec'd: same pid and start
        self.cmds[900] = "./server"
        self.hook("claude", "Stop", "s1", sh)
        self.assertGreater(self.keeper.remaining(), 0)
        del self.table[900]
        engine.reconcile(self.keeper)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_concurrent_hook_processes_are_not_mistaken_for_the_task(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.bash_bg("PreToolUse", sh)
        self.table[905] = Proc(500, "/bin/sh", "h1", 77)  # another hook, in the agent's group
        self.table[906] = Proc(500, "/bin/zsh", "t1", 906)  # the task shell, its own group leader
        self.cmds[906] = TestBackgroundTasks.SNAP
        self.table[907] = Proc(500, "/bin/sh", "h2", 907)  # a detached hook: own group, no snapshot
        self.cmds[907] = "/bin/sh -c ~/.claude/hooks/other-hook.sh"
        self.bash_bg("PostToolUse", sh)
        self.assertEqual(self.lease("claude", "s1")["tasks"], [[906, "t1"]])

    def test_existing_children_are_not_mistaken_for_the_new_task(self):
        sh = self.spawn_agent(500)
        self.table[901] = Proc(500, "/opt/homebrew/bin/node", "m0")  # an MCP server, there all along
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.bash_bg("PreToolUse", sh)
        self.bash_bg("PostToolUse", sh)
        self.assertEqual(self.lease("claude", "s1")["tasks"], [])

    def test_agent_crash_in_a_new_turn_does_not_forget_running_tasks(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.table[800] = Proc(500, "/bin/zsh", "b0")
        self.cmds[800] = TestBackgroundTasks.SNAP
        self.hook("claude", "Stop", "s1", sh)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        del self.table[500]  # agent killed mid-turn, task still running
        engine.reconcile(self.keeper)
        self.assertGreater(self.keeper.remaining(), 0)

    def test_stale_stop_after_a_newer_prompt_does_nothing(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        with mock.patch.object(clock, "mono", side_effect=[self.now - 5] + [self.now] * 50):
            self.hook("claude", "Stop", "s1", sh)  # its clock was read before the newer activity
        self.assertTrue(leases.lease_path("claude", "s1").exists())

    def test_ps_failure_at_turn_end_keeps_the_lease(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.now += 1
        with mock.patch.object(procs, "process_table", lambda: {}):
            self.hook("claude", "Stop", "s1", sh)
        self.assertTrue(leases.lease_path("claude", "s1").exists())

    def test_snapshot_creation_shell_is_not_a_task(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.table[802] = Proc(500, "/bin/zsh", "c0")
        self.cmds[802] = "zsh -c -l SNAPSHOT_FILE='/home/u/.claude/shell-snapshots/snapshot-zsh-9.sh'\nsource ~/.zshrc"
        self.hook("claude", "Stop", "s1", sh)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_custom_config_dir_task_shell_is_recognised(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.table[803] = Proc(500, "/bin/bash", "c1")
        self.cmds[803] = "/bin/bash -c source /home/u/.config/claude/shell-snapshots/snapshot-bash-2.sh && eval 'make'"
        self.hook("claude", "Stop", "s1", sh)
        self.assertGreater(self.keeper.remaining(), 0)

    def test_stop_with_a_reused_agent_pid_claims_nothing(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.table[500] = Proc(1, "/Applications/Other.app/Contents/MacOS/other", "z9")
        self.table[804] = Proc(500, "/bin/zsh", "c2")
        self.cmds[804] = TestBackgroundTasks.SNAP
        self.now += 1
        self.hook("claude", "Stop", "s1", sh)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_hook_whose_parent_is_already_launchd_writes_no_lease(self):
        with mock.patch.object(os, "getppid", lambda: 1):
            hooks.handle_hook("claude", {"hook_event_name": "UserPromptSubmit", "session_id": "s9"}, self.keeper)
        self.assertFalse(leases.lease_path("claude", "s9").exists())


class TestOrphanedHook(Base):
    def test_hook_orphaned_while_waiting_writes_no_lease(self):
        sh = self.spawn_agent(500)
        parents = iter([sh, 1, 1, 1])  # parent seen before the lock, then reparented to launchd
        with mock.patch.object(os, "getppid", lambda: next(parents)):
            hooks.handle_hook("claude", {"hook_event_name": "UserPromptSubmit", "session_id": "s1"}, self.keeper)
        self.assertFalse(leases.lease_path("claude", "s1").exists())
        self.assertNotIn("start:60", self.keeper.calls)


class TestBackgroundTasks(Base):
    SNAP = "/bin/zsh -c source /home/u/.claude/shell-snapshots/snapshot-zsh-1.sh && eval 'gradle build'"

    def bg_task(self, pid, parent=500, start="b0"):
        self.table[pid] = Proc(parent, "/bin/zsh", start)
        self.cmds[pid] = self.SNAP

    def test_turn_end_with_a_background_task_keeps_the_session(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.bg_task(800)
        self.hook("claude", "Stop", "s1", sh)
        self.assertGreater(self.keeper.remaining(), 0)
        self.assertEqual(self.lease("claude", "s1")["tasks"], [[800, "b0"]])
        self.assertTrue(self.lease("claude", "s1")["stopped"])

    def test_session_ends_when_the_last_background_task_exits(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.bg_task(800)
        self.bg_task(801)
        self.hook("claude", "Stop", "s1", sh)
        del self.table[800]
        engine.reconcile(self.keeper)
        self.assertGreater(self.keeper.remaining(), 0, "one task still runs")
        del self.table[801]
        engine.reconcile(self.keeper)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_long_lived_helpers_are_not_background_tasks(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.table[810] = Proc(500, "/opt/homebrew/bin/node", "m0")
        self.cmds[810] = "node /usr/local/lib/node_modules/some-mcp-server/index.js"
        self.hook("claude", "Stop", "s1", sh)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_grandchildren_are_not_counted_directly(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.bg_task(820, parent=999)  # some other process's shell
        self.hook("claude", "Stop", "s1", sh)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_session_end_drops_even_with_background_tasks(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.bg_task(800)
        self.hook("claude", "SessionEnd", "s1", sh)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_background_hand_over_is_capped(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.bg_task(800)  # e.g. a dev server that never exits
        self.hook("claude", "Stop", "s1", sh)
        self.now += leases.BACKGROUND_MAX_SECONDS + 1
        engine.reconcile(self.keeper)
        self.assertFalse(leases.lease_path("claude", "s1").exists())

    def test_watchdog_renews_while_a_background_task_runs(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.bg_task(800)
        self.hook("claude", "Stop", "s1", sh)
        self.now += 20 * 60
        engine.reconcile(self.keeper)  # the watchdog's sweep
        self.assertEqual(self.keeper.calls.count("start:60"), 2)

    def test_reused_background_pid_counts_as_finished(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.bg_task(800)
        self.hook("claude", "Stop", "s1", sh)
        self.table[800] = Proc(1, "/bin/zsh", "other")
        engine.reconcile(self.keeper)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_new_prompt_turns_it_back_into_an_activity_lease(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.bg_task(800)
        self.hook("claude", "Stop", "s1", sh)
        self.now += 5
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.assertFalse(self.lease("claude", "s1")["stopped"])
        del self.table[800]
        engine.reconcile(self.keeper)
        self.assertGreater(self.keeper.remaining(), 0, "the agent itself is working again")

    def test_codex_turn_end_does_not_hand_over(self):
        sh = self.spawn_agent(700, "codex")
        self.hook("codex", "UserPromptSubmit", "t1", sh)
        self.bg_task(800, parent=700)
        self.hook("codex", "Stop", "t1", sh)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)


class TestHooksNeverQueueOnTheLock(Base):
    """hooks waited on the lock without limit while the holder sat in slow 4 s
    timeouts and the agent killed them."""

    def hold_lock(self, name="lock"):
        paths.home().mkdir(parents=True, exist_ok=True)
        fh = open(paths.home() / name, "w")
        fcntl.flock(fh, fcntl.LOCK_EX)
        self.addCleanup(fh.close)
        return fh

    def test_work_is_recorded_while_the_core_is_slow(self):
        """A long turn may fire no other hook, so losing this one could let the Mac sleep."""
        self.hold_lock()
        began = time.monotonic()
        self.hook("claude", "UserPromptSubmit", "s1", self.spawn_agent(500))
        self.assertLess(time.monotonic() - began, 0.5)
        self.assertTrue(leases.lease_path("claude", "s1").exists())

    def test_activity_hook_gives_up_when_the_lock_stays_busy(self):
        sh = self.spawn_agent(500)
        self.hold_lock("leases.lock")
        with mock.patch.object(hooks, "HOOK_LOCK_WAIT_SECONDS", 0.2):
            began = time.monotonic()
            self.hook("claude", "UserPromptSubmit", "s1", sh)
            self.assertLess(time.monotonic() - began, 1.0)
        self.assertFalse(leases.lease_path("claude", "s1").exists())
        self.assertEqual(self.keeper.calls, [])

    def test_hook_reconcile_is_skipped_while_someone_else_reconciles(self):
        self.hold_lock()
        began = time.monotonic()
        self.assertEqual(engine.reconcile(self.keeper, wait=False), -1)
        self.assertLess(time.monotonic() - began, 0.5)
        self.assertEqual(self.keeper.calls, [])


class TestAsyncHookOrder(Base):
    """Async hooks can run out of order: an activity hook of a finished turn may get the lock
    after that turn's Stop. It must not bring the lease back."""

    def hook_at(self, event, session, shell_pid, started, payload=None):
        body = {"hook_event_name": event, "session_id": session, **(payload or {})}
        with mock.patch.object(os, "getppid", lambda: shell_pid):
            hooks.handle_hook("claude", body, self.keeper, started=started)

    def test_late_activity_after_stop_writes_no_lease(self):
        sh = self.spawn_agent(500)
        t0 = self.now
        self.hook_at("UserPromptSubmit", "s1", sh, t0)
        self.now = t0 + 5
        self.hook_at("Stop", "s1", sh, t0 + 5)
        self.assertFalse(leases.lease_path("claude", "s1").exists())
        self.now = t0 + 6
        self.hook_at("PostToolUse", "s1", sh, t0 + 3)  # started before the Stop, ran after it
        self.assertFalse(leases.lease_path("claude", "s1").exists())

    def test_next_turn_after_stop_still_gets_a_lease(self):
        sh = self.spawn_agent(500)
        t0 = self.now
        self.hook_at("UserPromptSubmit", "s1", sh, t0)
        self.now = t0 + 5
        self.hook_at("Stop", "s1", sh, t0 + 5)
        self.now = t0 + 30
        self.hook_at("UserPromptSubmit", "s1", sh, t0 + 30)
        self.assertTrue(leases.lease_path("claude", "s1").exists())

    def test_late_activity_does_not_unstop_a_lease_kept_for_tasks(self):
        sh = self.spawn_agent(500)
        t0 = self.now
        self.hook_at("UserPromptSubmit", "s1", sh, t0)
        lease = leases.read_lease(leases.lease_path("claude", "s1"))
        self.table[900] = Proc(1, "/bin/zsh", "t9")
        lease.tasks, lease.tasks_until = ((900, "t9"),), t0 + 3600
        leases.write_lease(lease, in_place=False)
        self.now = t0 + 5
        self.hook_at("Stop", "s1", sh, t0 + 5)
        self.assertTrue(self.lease("claude", "s1")["stopped"])
        self.now = t0 + 6
        self.hook_at("PreToolUse", "s1", sh, t0 + 3)
        self.assertTrue(self.lease("claude", "s1")["stopped"])


class TestWatchdogDoesNotSpin(Base):
    """finished background tasks stayed in leases; registering a kevent for a gone pid
    fails with ESRCH and wait_for_change returned at once, so the watchdog reconciled in a loop,
    holding the lock most of the time (1-4 s per pass) while every hook waited behind it."""

    def test_finished_task_is_pruned_from_a_live_lease(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        lease = leases.read_lease(leases.lease_path("claude", "s1"))
        self.table[900] = Proc(1, "/bin/zsh", "t9")
        lease.tasks, lease.tasks_until = ((900, "t9"), (901, "t9")), self.now + 3600
        leases.write_lease(lease, in_place=False)
        leases.prune_leases(self.now, self.boot, self.table)
        self.assertEqual(self.lease("claude", "s1")["tasks"], [[900, "t9"]])

    def test_a_gone_pid_wakes_the_watchdog_only_once(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        waits = []

        class FakeKq:
            def control(self, changes, max_events, timeout=None):
                if changes and changes[0].filter == select.KQ_FILTER_PROC:
                    raise OSError(errno.ESRCH, "gone")
                if changes is None:
                    waits.append(timeout)
                return []

            def close(self):
                pass

        with mock.patch.object(select, "kqueue", FakeKq), mock.patch.object(time, "sleep", lambda s: None):
            watchdog.wait_for_change()
            self.assertEqual(waits, [])  # first sight of the gone pid: reconcile right away
            watchdog.wait_for_change()
            self.assertEqual(len(waits), 1)  # same pid again: wait for a real change instead


class TestWatchdog(Base):
    def test_kqueue_is_closed_when_the_directory_cannot_be_opened(self):
        fake_kq = mock.MagicMock()
        with (
            mock.patch.object(select, "kqueue", return_value=fake_kq),
            mock.patch.object(os, "open", side_effect=OSError("gone")),
        ):
            with self.assertRaises(OSError):
                watchdog.wait_for_change()
        fake_kq.close.assert_called_once()


class TestStopAfterAWaitingActivityHook(Base):
    def test_activity_that_waited_for_the_lock_does_not_outlive_the_stop(self):
        """An activity hook fired at 3 s but got the lock at 6 s; the Stop fired at 5 s. The lease must
        carry the time the hook fired, or the Stop looks older than the activity and is ignored."""
        sh, t0 = self.spawn_agent(500), self.now
        self.hook("claude", "UserPromptSubmit", "s1", sh, started=t0)
        self.now = t0 + 6
        self.hook("claude", "PostToolUse", "s1", sh, started=t0 + 3)
        self.now = t0 + 7
        self.hook("claude", "Stop", "s1", sh, started=t0 + 5)
        self.assertFalse(leases.lease_path("claude", "s1").exists())
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_activity_time_never_goes_back(self):
        sh, t0 = self.spawn_agent(500), self.now
        self.now = t0 + 5
        self.hook("claude", "PreToolUse", "s1", sh, started=t0 + 5)
        self.hook("claude", "PreToolUse", "s1", sh, started=t0 + 2)
        self.assertEqual(self.lease("claude", "s1")["touched"], t0 + 5)


class TestSlowCore(Base):
    """While one hook waits for the core, other agents can still record that they work."""

    def test_an_agent_that_starts_while_a_session_ends_gets_a_new_one(self):
        first, second = self.spawn_agent(500), self.spawn_agent(600)
        self.hook("claude", "UserPromptSubmit", "s1", first)
        end = self.keeper.end

        def slow_end():
            self.keeper.end = end
            self.hook("claude", "UserPromptSubmit", "s2", second)  # its own reconcile finds the lock taken
            return end()

        self.keeper.end = slow_end
        self.hook("claude", "Stop", "s1", first)
        self.assertGreater(self.keeper.remaining(), 0)

    def test_an_agent_that_stops_while_a_session_starts_releases_it(self):
        sh = self.spawn_agent(500)
        start = self.keeper.start

        def slow_start(minutes):
            self.keeper.start = start
            self.now += 1
            self.hook("claude", "Stop", "s1", sh)
            return start(minutes)

        self.keeper.start = slow_start
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)


class TestHookOrder(Base):
    def test_a_late_session_end_does_not_drop_a_resumed_session(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh, started=self.now)
        self.hook("claude", "SessionEnd", "s1", sh, started=self.now - 1)
        self.assertEqual(len(leases.read_leases()), 1)

    def test_the_time_of_a_hook_is_when_its_process_was_spawned(self):
        code = (
            "import sys, time; time.sleep(0.5); sys.path.insert(0, sys.argv[1]); from agent_awake import clock;"
            "print(clock.mono() - clock.process_started())"
        )
        out = subprocess.run([sys.executable, "-c", code, str(REPO)], capture_output=True, text=True, timeout=30)
        self.assertGreaterEqual(float(out.stdout), 0.5)
        self.assertLess(float(out.stdout), 20)


class TestWatchdogDeadline(Base):
    def deadline(self):
        asked = []

        class Queue:
            def control(self, changes, count, timeout):
                if count:
                    asked.append(timeout)

            def close(self):
                pass

        with mock.patch.object(watchdog.select, "kqueue", Queue), mock.patch.object(watchdog.time, "sleep"):
            watchdog.wait_for_change()
        return asked[0]

    def test_it_looks_more_often_while_an_agent_works(self):
        self.assertEqual(self.deadline(), watchdog.SWEEP_SECONDS)
        self.hook("claude", "UserPromptSubmit", "s1", self.spawn_agent(500))
        self.assertEqual(self.deadline(), engine.POWER_CHECK_SECONDS)


class TestInterrupt(Base):
    def test_interrupt_ends_the_turn(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.hook("claude", "Interrupt", "s1", sh)
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)

    def test_interrupt_keeps_running_background_tasks(self):
        sh = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", sh)
        self.table[800] = Proc(500, "/bin/zsh", "b0")
        self.cmds[800] = TestBackgroundTasks.SNAP
        self.hook("claude", "Interrupt", "s1", sh)
        self.assertGreater(self.keeper.remaining(), 0)

    def test_short_events_do_not_wait_longer_than_the_agent_allows(self):
        waits = []

        def busy(timeout):
            waits.append(timeout)
            raise engine.LockBusy

        with mock.patch.object(engine, "leases_locked", busy):
            for event in ("Stop", "Interrupt", "SessionEnd"):
                self.hook("codex", event, "t1", 999)
        self.assertEqual(waits, [hooks.STOP_LOCK_WAIT_SECONDS, 1, 1])


class TestAgentProcessDiscovery(unittest.TestCase):
    def test_walks_up_to_the_named_agent(self):
        table = {
            10: Proc(9, "/bin/zsh", ""),
            9: Proc(8, "/bin/sh", ""),
            8: Proc(7, "/x/claude", ""),
            7: Proc(1, "/x/disclaimer", ""),
        }
        self.assertEqual(procs.find_agent_process("claude", 10, table)[0], 8)

    def test_native_installer_version_path_is_recognised(self):
        table = {10: Proc(9, "/bin/zsh", ""), 9: Proc(1, "/home/u/.local/share/claude/versions/2.1.272", "")}
        self.assertEqual(procs.find_agent_process("claude", 10, table)[0], 9)

    def test_app_bundle_path_with_spaces_is_recognised(self):
        path = "/home/u/Library/Application Support/Claude/claude-code/2.1.317/x/claude.app/Contents/MacOS/claude"
        self.assertEqual(procs.find_agent_process("claude", 9, {9: Proc(1, path, "")})[0], 9)

    def test_node_wrapped_agent_is_recognised(self):
        table = {10: Proc(9, "/bin/zsh", ""), 9: Proc(1, "/opt/homebrew/bin/node", "")}
        cmd = "node /opt/homebrew/lib/node_modules/@anthropic-ai/claude-code/cli.js"
        with mock.patch.object(procs, "command_line", lambda pid: cmd):
            self.assertEqual(procs.find_agent_process("claude", 10, table)[0], 9)

    def test_node_path_that_merely_mentions_claude_is_not_the_agent(self):
        table = {10: Proc(9, "/bin/zsh", ""), 9: Proc(1, "/opt/homebrew/bin/node", "")}
        with mock.patch.object(procs, "command_line", lambda pid: "node /srv/claude-proxy/server.js"):
            self.assertIsNone(procs.find_agent_process("claude", 10, table))

    def test_codex_node_wrapper_is_recognised(self):
        table = {10: Proc(9, "/bin/zsh", ""), 9: Proc(1, "/opt/homebrew/bin/node", "")}
        with mock.patch.object(
            procs, "command_line", lambda pid: "node /opt/homebrew/lib/node_modules/@openai/codex/bin/codex.js"
        ):
            self.assertEqual(procs.find_agent_process("codex", 10, table)[0], 9)

    def test_unrelated_node_is_not_the_agent(self):
        table = {10: Proc(9, "/bin/zsh", ""), 9: Proc(1, "/opt/homebrew/bin/node", "")}
        with mock.patch.object(procs, "command_line", lambda pid: "node /srv/app/server.js"):
            self.assertIsNone(procs.find_agent_process("claude", 10, table))

    def test_returns_none_without_agent_ancestor(self):
        table = {10: Proc(9, "/bin/zsh", ""), 9: Proc(1, "/sbin/launchd", "")}
        self.assertIsNone(procs.find_agent_process("codex", 10, table))

    def test_survives_cycles(self):
        self.assertIsNone(procs.find_agent_process("claude", 5, {5: Proc(6, "/a", ""), 6: Proc(5, "/b", "")}))

    def test_real_process_table_parses(self):
        table = procs.process_table()
        me = table.get(os.getpid())
        self.assertIsNotNone(me)
        self.assertTrue(me.start)
        self.assertTrue(me.path)


class TestHookCli(TempHome):
    def run_hook(self, stdin_text, close_stdin=True):
        proc = subprocess.Popen(
            [sys.executable, "-I", "-S", str(REPO / "agent_awake"), "hook", "--agent", "claude"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env=dict(os.environ),
        )
        proc.stdin.write(stdin_text)
        proc.stdin.flush()
        if close_stdin:
            proc.stdin.close()
        started = time.monotonic()
        out = proc.stdout.read()
        proc.wait(timeout=10)
        took = time.monotonic() - started
        if not close_stdin:
            proc.stdin.close()
        proc.stdout.close()
        return proc.returncode, out, took

    def test_hook_never_fails_or_prints(self):
        code, out, _ = self.run_hook("not json")
        self.assertEqual((code, out), (0, ""))

    def test_hook_returns_promptly_when_stdin_stays_open(self):
        code, out, took = self.run_hook('{"hook_event_name":"SessionStart","session_id":"x"}', close_stdin=False)
        self.assertEqual((code, out), (0, ""))
        self.assertLess(took, 1.5, "a complete payload must not wait for EOF")

    def test_hook_gives_up_on_a_silent_open_stdin(self):
        code, out, took = self.run_hook("", close_stdin=False)
        self.assertEqual((code, out), (0, ""))
        self.assertLess(took, hooks.STDIN_TIMEOUT_SECONDS + 2)
