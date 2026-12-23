"""The settings that change when the Mac stays awake, and the record of what kept it awake."""

import contextlib
import io
import json
from unittest import mock

from agent_awake import cli, config, core, engine, history, installer, leases, paths, watchdog
from agent_awake.power import Battery

from .support import Base

NONE = core.NO_SESSION


class SettingsBase(Base):
    def setUp(self):
        super().setUp()
        self.sh = self.spawn_agent(500)

    def cli(self, *args):
        out = io.StringIO()
        with (
            mock.patch.object(installer, "launchd_loaded", lambda: True),
            mock.patch.object(core, "current", lambda: self.keeper),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(out),
        ):
            code = cli.main(list(args))
        return code, out.getvalue()

    def status(self):
        with mock.patch.object(core, "current", lambda: self.keeper):
            return cli.status_report()

    def start(self, session="s1"):
        self.hook("claude", "UserPromptSubmit", session, self.sh)

    def stop(self, session="s1"):
        self.hook("claude", "Stop", session, self.sh)

    def pass_after(self, seconds):
        self.now += seconds
        engine.reconcile(self.keeper)
        return self.keeper.remaining() > 0


class TestConfigCommand(SettingsBase):
    def test_every_setting_can_be_changed_and_reset(self):
        for key, value in (
            ("enabled", "false"),
            ("wait_minutes", "15"),
            ("low_battery_percent", "30"),
            ("only_while_charging", "true"),
        ):
            self.assertEqual(self.cli("config", key, value), (0, f"{key} = {value}\n"))
        saved = config.load()
        self.assertEqual((saved.enabled, saved.wait_minutes, saved.low_battery_percent), (False, 15, 30))
        self.assertIn("only_while_charging = true", self.cli("config")[1])
        self.assertEqual(self.cli("config", "reset")[0], 0)
        self.assertEqual(config.load(), config.Config())

    def test_only_offered_values_are_taken(self):
        for key, value in (("wait_minutes", "7"), ("low_battery_percent", "0"), ("enabled", "1"), ("reset", "x")):
            with self.subTest(key=key):
                self.assertEqual(self.cli("config", key, value)[0], 2)
        self.assertFalse((self.state / "config.json").exists())

    def test_busy_really_changes_nothing(self):
        off = config.Config(enabled=False)
        config.save(off)
        busy = mock.patch.object(engine, "leases_locked", side_effect=engine.LockBusy)
        with busy:
            self.assertEqual(self.cli("timer", "1h")[0], 1)
        self.assertEqual(config.load(), off)
        config.save(config.Config())
        with busy:
            self.assertEqual(self.cli("config", "enabled", "false")[0], 1)
        self.assertEqual(config.load(), config.Config())

    def test_damaged_values_fall_back_one_by_one(self):
        body = {"wait_minutes": True, "low_battery_percent": 20, "enabled": 0}
        (self.state / "config.json").write_text(json.dumps(body))
        self.assertEqual(config.load(), config.Config(low_battery_percent=20))

    def test_a_battery_setting_does_not_restart_the_session(self):
        self.start()
        self.keeper.calls.clear()
        self.cli("config", "low_battery_percent", "20")
        self.assertEqual([c for c in self.keeper.calls if c != "remaining"], [])

    def test_the_log_gives_the_real_reason(self):
        self.start()
        self.cli("config", "keep_display_on", "true")
        self.cli("config", "enabled", "false")
        text = (paths.home() / "log").read_text()
        self.assertNotIn("no agent working", text)  # one works all the time
        self.assertNotIn("timer stopped", text)  # there was none
        self.assertIn("agent-awake is turned off; ended session", text)
        self.cli("config", "enabled", "true")
        self.stop()
        self.assertIn("no agent working; ended session", (paths.home() / "log").read_text())


class TestMasterSwitch(SettingsBase):
    def test_off_ends_the_session_and_hooks_do_not_bring_it_back(self):
        self.start()
        self.cli("config", "enabled", "false")
        self.assertEqual(self.keeper.remaining(), NONE)
        self.keeper.calls.clear()
        self.start()
        self.assertNotIn("start:60", self.keeper.calls)
        self.assertFalse(self.status()["settings"]["enabled"])
        self.assertIn("OFF:", self.cli("status")[1])

    def test_on_again_covers_an_agent_that_kept_working(self):
        self.cli("config", "enabled", "false")
        self.start()
        self.cli("config", "enabled", "true")
        self.assertGreater(self.keeper.remaining(), 0)

    def test_off_ends_the_timer_and_a_new_timer_turns_it_on(self):
        self.cli("timer", "1h")
        self.cli("config", "enabled", "false")
        self.assertEqual((leases.read_leases(), self.keeper.remaining()), ([], NONE))
        self.assertIn("on again", self.cli("timer", "1h")[1])
        self.assertTrue(config.load().enabled)
        self.assertGreater(self.keeper.remaining(), 0)

    def test_stopping_a_timer_does_not_turn_it_on(self):
        self.cli("config", "enabled", "false")
        self.cli("timer", "off")
        self.assertFalse(config.load().enabled)

    def test_the_watchdog_rests_while_it_is_off(self):
        self.start()
        self.cli("config", "enabled", "false")
        self.assertEqual(watchdog.next_sweep(leases.read_leases(), self.now), watchdog.SWEEP_SECONDS)

    def test_a_low_battery_is_no_news_while_it_is_off(self):
        self.battery = Battery(5, False)
        self.start()
        self.assertEqual(self.status()["held_back"], "battery")
        self.cli("config", "enabled", "false")
        self.assertEqual(self.status()["held_back"], "")


class TestWaiting(SettingsBase):
    def setUp(self):
        super().setUp()
        config.save(config.Config(wait_minutes=5))

    def test_the_mac_stays_awake_for_the_time_that_was_set(self):
        self.start()
        self.now += 60
        self.stop()
        self.assertEqual(self.status()["wait_remaining"], 300)
        self.assertLessEqual(self.keeper.remaining(), 360)
        self.assertTrue(self.pass_after(280))
        self.assertEqual(watchdog.next_sweep([], self.now), 20)  # it wakes when the time is over

    def test_it_ends_on_time(self):
        self.start()
        self.stop()
        self.assertTrue(self.pass_after(299))
        self.assertFalse(self.pass_after(2))
        self.assertIsNone(self.status()["wait_remaining"])
        self.assertFalse(self.pass_after(60))  # once is enough

    def test_the_next_task_starts_the_count_again(self):
        self.start()
        self.stop()
        self.now += 200
        self.start()
        self.assertIsNone(self.status()["wait_remaining"])
        self.stop()
        self.assertTrue(self.pass_after(290))

    def test_only_agents_are_waited_for(self):
        self.cli("timer", "10m")
        self.cli("timer", "off")
        self.assertEqual(self.keeper.remaining(), NONE)

    def test_a_shorter_setting_counts_at_once(self):
        self.start()
        self.stop()
        self.cli("config", "wait_minutes", "0")
        self.assertEqual(self.keeper.remaining(), NONE)

    def test_battery_and_the_master_switch_come_first(self):
        self.start()
        self.stop()
        self.battery = Battery(5, False)
        self.assertFalse(self.pass_after(60))
        self.battery = Battery(5, True)
        self.assertTrue(self.pass_after(60))
        self.cli("config", "enabled", "false")
        self.assertEqual(self.keeper.remaining(), NONE)


class TestCharger(SettingsBase):
    def setUp(self):
        super().setUp()
        config.save(config.Config(only_while_charging=True))

    def test_agents_count_on_power_only(self):
        self.start()
        self.assertTrue(self.pass_after(60))
        self.battery = Battery(90, False)
        self.assertFalse(self.pass_after(60))
        self.assertEqual(self.status()["held_back"], "unplugged")
        self.battery = Battery(90, True)
        self.assertTrue(self.pass_after(60))

    def test_a_timer_counts_all_the_same(self):
        self.battery = Battery(90, False)
        self.start()
        self.assertEqual(self.keeper.remaining(), NONE)
        self.cli("timer", "10m")
        self.assertEqual(self.keeper.remaining(), 600)  # as long as the timer, not as the agent
        self.assertEqual(self.status()["held_back"], "")
        self.battery = Battery(9, False)
        self.assertFalse(self.pass_after(60))
        self.assertEqual(self.status()["held_back"], "battery")

    def test_the_setting_counts_at_once(self):
        config.save(config.Config())
        self.battery = Battery(90, False)
        self.start()
        self.assertGreater(self.keeper.remaining(), 0)
        self.cli("config", "only_while_charging", "true")
        self.assertEqual(self.keeper.remaining(), NONE)


class TestHistory(SettingsBase):
    def spans(self):
        return [(agent, round(end - start)) for agent, start, end in history.read()["spans"]]

    def work(self, seconds):
        """The watchdog passes once a minute; the agent uses a tool now and then."""
        for _ in range(int(seconds // 60)):
            self.now += 60
            self.start()
            engine.reconcile(self.keeper)

    def test_one_stretch_per_agent_and_turns_close_together_are_one(self):
        self.start()
        self.work(600)
        self.stop()
        self.now += 30
        self.start()
        self.work(600)
        self.stop()
        self.now += 300
        self.start()
        self.work(120)
        self.stop()
        self.assertEqual(self.spans(), [("claude", 1230), ("claude", 120)])

    def test_the_work_that_goes_on_is_in_the_report(self):
        self.start()
        self.work(300)
        self.assertEqual(self.spans(), [])
        report = json.loads(self.cli("history", "--json")[1])
        (span,) = report["spans"]
        self.assertEqual((span["title"], span["end"] - span["start"], span["going_on"]), ("Claude Code", 300, True))
        self.stop()
        report = json.loads(self.cli("history", "--json")[1])
        self.assertFalse(report["spans"][0]["going_on"])

    def test_nothing_is_recorded_while_it_is_off_or_held_back(self):
        self.battery = Battery(5, False)
        self.start()
        self.work(120)
        self.cli("config", "enabled", "false")
        self.battery = Battery(100, True)
        self.work(120)
        self.stop()
        self.assertEqual(self.spans(), [])

    def test_a_sleep_cuts_the_stretch_and_is_recorded(self):
        self.start()
        self.work(600)
        self.now += 540
        self.asleep += 540
        self.work(60)
        self.assertEqual(self.spans(), [("claude", 600)])
        (sleep,) = history.read()["sleeps"]
        self.assertEqual((round(sleep[1] - sleep[0]), sleep[2]), (540, ""))
        self.now += 300  # it woke for a moment only
        self.asleep += 300
        engine.reconcile(self.keeper)
        self.assertEqual(len(history.read()["sleeps"]), 1)

    def test_a_sleep_without_an_agent_is_nobodys_business(self):
        self.start()
        self.stop()
        self.now += 3600
        self.asleep += 3600
        self.start()
        self.assertEqual(history.read()["sleeps"], [])

    def test_a_restart_ends_the_work_where_it_was_last_seen(self):
        self.start()
        self.work(300)
        self.now += 7200
        self.boot = "boot-2"
        engine.reconcile(self.keeper)
        self.assertEqual(self.spans(), [("claude", 300)])

    def test_old_and_damaged_records(self):
        (self.state / "history.json").write_text('{"spans": 1}')
        self.assertEqual(history.read(), {"spans": [], "sleeps": []})
        self.start()
        self.work(120)
        self.stop()
        self.now += history.KEEP_SECONDS + 1
        self.start()
        self.work(60)
        self.stop()
        self.assertEqual(self.spans(), [("claude", 60)])

    def test_causes(self):
        text = (
            "2030-03-17 18:12:03 +0100 Sleep  \tEntering Sleep state due to 'Software Sleep pid=99':TCPKeepAlive=on\n"
            "2030-03-17 18:12:50 +0100 Sleep  \tEntering Sleep state due to 'Maintenance Sleep':TCPKeepAlive=on\n"
            "2030-03-17 20:00:00 +0100 Sleep  \tEntering Sleep state due to 'Clamshell Sleep':TCPKeepAlive=on\n"
        )
        at = 1899997923.0  # 2030-03-17 18:12:03 +0100
        self.assertEqual(history.cause_in(text, at + 40), "chosen")
        self.assertEqual(history.cause_in(text, at + 2 * 3600), "other")
        self.assertEqual(history.cause_in("", at), "other")
