"""Install and uninstall against a temp home. launchctl is always a fake."""

import contextlib
import io
import json
import os
import plistlib
import subprocess
import time
from unittest import mock

from agent_awake import clock, closed_lid, config, engine, hookfiles, installer, leases, lid, lid_guard, paths
from agent_awake.agents import CLAUDE_EVENTS, CODEX_EVENTS
from agent_awake.procs import Proc

from .support import TempHome

OTHER_HOOK = {"matcher": "Bash", "hooks": [{"type": "command", "command": "/opt/other/check.sh", "timeout": 5}]}
SETTINGS = {
    "model": "opus",
    "env": {"NAME": "värde"},
    "hooks": {"PreToolUse": [OTHER_HOOK], "Notification": [OTHER_HOOK]},
}

X = "/opt/x/"
CODEX_HASHES = (
    (
        "UserPromptSubmit",
        {"hooks": [{"type": "command", "command": f"{X}agent-awake hook --agent codex", "timeout": 10, "async": True}]},
        "sha256:ff82164ba91b055cb84bd80a826e5014911e88819f18354cc2a9fe457e4ba456",
    ),
    (  # no matcher counts here, and the command is not plain ASCII
        "UserPromptSubmit",
        {"matcher": "Bash", "hooks": [{"type": "command", "command": f'{X}é "a" b'}]},
        "sha256:2472942f28e4b1e6df7bb2fa59ae710da0cdb5aebab944a6ad50bdb288cd74f0",
    ),
    (
        "PreToolUse",
        {"matcher": "Bash", "hooks": [{"type": "command", "command": f"{X}check", "timeout": 0}]},
        "sha256:c678980c2afe6f53df3b91aaed73ccd158fbcfdc27d688b18d814691f63c14bb",
    ),
    (  # more than the 3 seconds Codex allows
        "Interrupt",
        {"hooks": [{"type": "command", "command": f"{X}i", "timeout": 5, "async": True}]},
        "sha256:f6c8b7444be467d784b8d5e660b65a5bbc7a3cdefb03042e88d9e30ded6da3a3",
    ),
    (
        "SessionEnd",
        {"hooks": [{"type": "command", "command": f"{X}e"}]},
        "sha256:43dd3fe33c9b8823c4bf5296a231a9812a967303bc28cde4953ae2e325744269",
    ),
)


class FakeLaunchctl:
    def __init__(self):
        self.loaded = False
        self.calls = []
        self.refuse = False

    def __call__(self, *args):
        self.calls.append(args[0])
        code, err = 0, ""
        if args[0] == "print":
            code = 0 if self.loaded else 113
        elif args[0] == "bootout":
            self.loaded = False
        elif args[0] == "bootstrap":
            if self.refuse:
                code, err = 5, "Input/output error"
            else:
                self.loaded = True
        return subprocess.CompletedProcess(args, code, "", err)


class InstallerCase(TempHome):
    def setUp(self):
        super().setUp()
        self.launchctl = FakeLaunchctl()
        for name, fake in (("launchctl", self.launchctl), ("stable_python", lambda: "/usr/bin/python3")):
            patch = mock.patch.object(installer, name, fake)
            patch.start()
            self.addCleanup(patch.stop)
        platform = mock.patch.object(installer.sys, "platform", "darwin")
        platform.start()
        self.addCleanup(platform.stop)
        self.claude = self.home / ".claude" / "settings.json"
        self.codex = self.home / ".codex" / "hooks.json"
        self.claude.parent.mkdir()
        self.claude.write_text(json.dumps(SETTINGS, indent=4, ensure_ascii=False) + "\n", encoding="utf-8")

    def quiet(self, function, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = function(*args)
        self.assertEqual(code, 0)
        return out.getvalue()

    def install(self, agents=(), dry_run=False):
        return self.quiet(installer.install, list(agents), dry_run)

    def uninstall(self, dry_run=False):
        return self.quiet(installer.uninstall, dry_run)

    def read(self, path):
        return json.loads(path.read_text(encoding="utf-8"))

    def tree(self):
        files = [p for p in self.root.rglob("*") if p.is_file()]
        return {str(p.relative_to(self.root)): p.read_bytes() for p in files}


class TestInstall(InstallerCase):
    def test_hooks_are_added_after_the_existing_ones(self):
        self.install()
        hooks = self.read(self.claude)["hooks"]
        self.assertEqual(hooks["PreToolUse"][0], OTHER_HOOK)
        self.assertEqual(hooks["PreToolUse"][1]["hooks"], [hookfiles.hook_entry("claude", "PreToolUse")])
        self.assertEqual(hooks["Notification"], [OTHER_HOOK])
        self.assertTrue(all(event in hooks for event in CLAUDE_EVENTS))

    def test_the_rest_of_the_file_keeps_its_content_order_and_format(self):
        self.install()
        text = self.claude.read_text(encoding="utf-8")
        self.assertEqual(list(json.loads(text)), list(SETTINGS))
        self.assertIn('\n    "model": "opus"', text)  # the 4-space indent the file had
        self.assertIn("värde", text)
        self.assertTrue(text.endswith("}\n"))

    def test_installing_twice_changes_nothing_the_second_time(self):
        self.install()
        before = self.claude.read_bytes()
        backups = len(list(self.claude.parent.iterdir()))
        self.install()
        self.assertEqual(self.claude.read_bytes(), before)
        self.assertEqual(len(list(self.claude.parent.iterdir())), backups)
        self.assertTrue(self.launchctl.loaded)

    def test_a_backup_is_made(self):
        original = self.claude.read_bytes()
        self.install()
        backups = list(self.claude.parent.glob("settings.json.agent-awake-backup-*"))
        self.assertEqual([b.read_bytes() for b in backups], [original])

    def test_only_agents_that_exist_are_touched(self):
        self.install()
        self.assertFalse(self.codex.exists())

    def test_codex_gets_its_own_events_and_short_timeouts(self):
        self.install(["codex"])
        hooks = self.read(self.codex)["hooks"]
        self.assertEqual(set(hooks), set(CODEX_EVENTS))
        self.assertEqual(hooks["Interrupt"][0]["hooks"][0]["timeout"], 3)
        self.assertEqual(self.read(self.claude), SETTINGS)

    def test_agent_config_directories_can_be_moved(self):
        moved = self.root / "elsewhere"
        moved.mkdir()
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(moved)}):
            self.install(["claude"])
        self.assertTrue((moved / "settings.json").exists())
        self.assertEqual(self.read(self.claude), SETTINGS)

    def test_symlinked_settings_stay_a_symlink(self):
        real = self.root / "dotfiles.json"
        self.claude.rename(real)
        self.claude.symlink_to(real)
        self.install()
        self.assertTrue(self.claude.is_symlink())
        self.assertIn("Stop", self.read(real)["hooks"])

    def test_file_mode_is_kept(self):
        self.claude.chmod(0o600)
        self.install()
        self.assertEqual(self.claude.stat().st_mode & 0o777, 0o600)

    def test_the_watchdog_runs_the_installed_copy(self):
        self.install()
        job = plistlib.loads(installer.plist_path().read_bytes())
        self.assertEqual(job["Label"], "agent-awake.watchdog")
        self.assertEqual(job["ProgramArguments"], [str(paths.home() / "bin" / "agent-awake"), "watch"])

    def test_the_installed_copy_runs(self):
        with mock.patch.object(installer, "stable_python", lambda: installer.sys.executable):
            self.install()
        out = subprocess.run([str(installer.launcher()), "--version"], capture_output=True, text=True, timeout=30)
        self.assertEqual((out.returncode, out.stdout.split()[0]), (0, "agent-awake"))

    def test_the_settings_survive_an_upgrade(self):
        self.install()
        config.save(config.Config(wait_minutes=15))
        self.install()
        self.assertEqual(config.load().wait_minutes, 15)

    def test_dry_run_writes_nothing(self):
        before = self.tree()
        out = self.install(dry_run=True)
        self.assertIn("+", out)
        self.assertEqual(self.tree(), before)
        self.assertEqual([c for c in self.launchctl.calls if c != "print"], [])

    def test_installing_again_keeps_the_order_of_everybodys_hooks(self):
        """Codex remembers which hooks the user trusts by their position."""
        self.codex.parent.mkdir()
        self.install()
        for path in (self.claude, self.codex):
            document = self.read(path)
            for groups in document["hooks"].values():
                groups.append({"hooks": [{"type": "command", "command": "later-tool"}]})
            path.write_text(json.dumps(document))
        before = self.read(self.codex), self.read(self.claude)
        self.install()
        self.assertEqual((self.read(self.codex), self.read(self.claude)), before)

    def test_installing_again_repairs_ours_and_drops_events_we_no_longer_use(self):
        self.install()
        document = self.read(self.claude)
        ours = document["hooks"]["Stop"][-1]
        document["hooks"]["OldEvent"] = [json.loads(json.dumps(ours))]
        ours["hooks"][0]["timeout"] = 99
        self.claude.write_text(json.dumps(document))
        self.install()
        after = self.read(self.claude)["hooks"]
        self.assertNotIn("OldEvent", after)
        self.assertNotEqual(after["Stop"][-1]["hooks"][0]["timeout"], 99)

    def trust_codex_hooks(self, only=None):
        """What Codex writes when the user trusts the hooks as they are now."""
        events, text = self.read(self.codex)["hooks"], ""
        for event, groups in events.items():
            if only is None or event in only:
                for i, group in enumerate(groups):
                    place = f"{self.codex}:{hookfiles.codex_event_key(event)}:{i}:0"
                    answer = hookfiles.codex_hash(event, group, group["hooks"][0])
                    text += f'[hooks.state."{place}"]\ntrusted_hash = "{answer}"\n\n'
        self.codex.with_name("config.toml").write_text(f'model = "x"\n\n{text}[other]\nkey = 1\n')

    def test_the_hash_of_a_codex_hook_is_the_one_codex_computes(self):
        # Expected values: "currentHash" of hooks/list in codex app-server 0.179.0 and 0.180.0-alpha.5.1.
        for event, group, expected in CODEX_HASHES:
            with self.subTest(event=event, group=group):
                self.assertEqual(hookfiles.codex_hash(event, group, group["hooks"][0]), expected)

    def test_codex_hooks_wait_until_codex_knows_every_one_of_them(self):
        self.codex.parent.mkdir()
        self.assertFalse(installer.codex_waiting())  # nothing installed, nothing to wait for
        self.assertIn("one step left: Codex skips", self.install())
        self.assertTrue(installer.codex_waiting())
        self.trust_codex_hooks(only=[event for event in CODEX_EVENTS if event != "SessionEnd"])
        self.assertTrue(installer.codex_waiting())
        self.trust_codex_hooks()
        self.assertFalse(installer.codex_waiting())
        self.assertNotIn("one step left: Codex skips", self.install())

    def test_replacing_trusted_codex_hooks_asks_for_trust_again(self):
        """Codex keeps its answer to the old command under the same place, and skips the new one."""
        self.codex.parent.mkdir()
        old = "/usr/bin/python3 /opt/old/agent_awake.py hook --agent codex"
        entry = {"type": "command", "command": old, "timeout": 10}
        self.codex.write_text(json.dumps({"hooks": {name: [{"hooks": [entry]}] for name in CODEX_EVENTS}}))
        self.trust_codex_hooks()
        out = self.quiet(installer.install, [], False, True)
        self.assertIn("one step left: Codex skips new or changed hooks", out)
        codex = next(agent for agent in installer.describe_agents() if agent["id"] == "codex")
        self.assertTrue(codex["installed"])
        self.assertTrue(codex["waiting"])
        self.trust_codex_hooks()
        self.assertFalse(installer.codex_waiting())

    def codex_ran(self, start: float) -> None:
        """A hook of ours arrives from a Codex that was started then."""
        stamp = time.strftime("%a %b %d %H:%M:%S %Y", time.gmtime(start))
        with (
            mock.patch.object(leases.procs, "find_agent_process", lambda *_: (4242, Proc(1, "/opt/codex", stamp))),
            mock.patch.object(leases.procs, "process_table", lambda: {4242: Proc(1, "/opt/codex", stamp)}),
        ):
            leases.lease_path("codex", "s").unlink(missing_ok=True)
            self.assertTrue(leases.touch_lease("codex", "s", "boot"))

    def test_a_codex_that_runs_the_hooks_is_believed_over_an_outdated_formula(self):
        self.codex.parent.mkdir()
        self.install()
        changed = self.codex.stat().st_mtime
        self.trust_codex_hooks()
        trusted = self.codex.with_name("config.toml")
        trusted.write_text(trusted.read_text().replace("sha256:", "sha512:"))  # another way to compute it
        self.assertTrue(installer.codex_waiting())
        self.codex_ran(changed - 3600)  # still runs what was there before the change
        self.assertTrue(installer.codex_waiting())
        self.codex_ran(changed + 60)
        self.assertFalse(installer.codex_waiting())
        self.assertFalse(installer.codex_waiting())

    def test_one_changed_codex_hook_waits_even_when_the_others_run(self):
        self.codex.parent.mkdir()
        self.install()
        self.trust_codex_hooks()
        document = self.read(self.codex)
        document["hooks"]["Stop"][0]["hooks"][0]["timeout"] = 9
        self.codex.write_text(json.dumps(document))
        self.codex_ran(self.codex.stat().st_mtime + 60)
        self.assertTrue(installer.codex_waiting())

    def test_replacing_an_older_copy_leaves_every_other_hook_in_its_place(self):
        self.codex.parent.mkdir()
        old = "/usr/bin/python3 /opt/old/agent_awake.py hook --agent codex"

        def group(command, timeout=5):
            return {"hooks": [{"type": "command", "command": command, "timeout": timeout}]}

        events = {name: [group("first"), group(old, 10), group("last")] for name in CODEX_EVENTS}
        events["SessionStart"] = [group("first"), group(old)]
        self.codex.write_text(json.dumps({"hooks": events}))
        with self.assertRaises(installer.InstallError):
            self.install()
        self.quiet(installer.install, [], False, True)
        after = self.read(self.codex)["hooks"]
        for name in CODEX_EVENTS:
            commands = [g["hooks"][0]["command"] for g in after[name]]
            self.assertEqual(commands, ["first", hookfiles.hook_command("codex"), "last"])
        self.assertEqual(after["SessionStart"], [group("first")])
        self.assertEqual(after["SessionEnd"][1]["hooks"][0]["timeout"], 3)
        self.assertNotIn("async", after["SessionEnd"][1]["hooks"][0])  # Codex would show a warning
        self.assertTrue(after["Interrupt"][1]["hooks"][0]["async"])
        self.uninstall()  # takes ours out and does not bring the older copy back
        self.assertNotIn("agent", json.dumps(self.read(self.codex)))


class TestRefusals(InstallerCase):
    def refused(self, *args):
        before = self.tree()
        with self.assertRaises(installer.InstallError) as caught:
            with contextlib.redirect_stdout(io.StringIO()):
                installer.install(list(args), None, False)
        self.assertEqual(self.tree(), before)
        return str(caught.exception)

    def test_invalid_json_is_left_alone(self):
        self.claude.write_text('{"hooks": {,}')
        self.assertIn("not valid JSON", self.refused())

    def test_unexpected_shapes_are_left_alone(self):
        for text in ("[]", '{"hooks": []}', '{"hooks": {"Stop": {}}}'):
            self.claude.write_text(text)
            self.assertIn("nothing changed", self.refused())

    def test_a_second_copy_is_refused(self):
        for command in (
            "/usr/bin/python3 /somewhere/agent_awake.py hook --agent claude",
            "/other/home/bin/agent-awake hook --agent claude",
        ):
            self.claude.write_text(
                json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": command}]}]}})
            )
            self.assertIn("another copy", self.refused())

    def test_a_refused_watchdog_undoes_the_install(self):
        self.launchctl.refuse = True
        with self.assertRaises(installer.InstallError) as caught:
            self.install()
        self.assertIn("launchd refused", str(caught.exception))
        self.assertEqual(self.read(self.claude), SETTINGS)
        self.assertFalse(installer.plist_path().exists())
        self.assertFalse(self.state.exists())

    def test_a_failed_upgrade_keeps_the_previous_installation(self):
        self.install()
        (installer.program_dir() / "__init__.py").write_text("# the previous version\n")
        before = self.tree()
        self.launchctl.refuse = True
        with self.assertRaises(installer.InstallError):
            self.install()
        after = self.tree()
        for name in ("state/leases.lock", "state/lock", "state/state.json", "state/log"):
            before.pop(name, None)
            after.pop(name, None)
        self.assertEqual(after, before)

    def test_an_incomplete_roll_back_is_reported(self):
        self.install()
        self.launchctl.refuse = True
        with mock.patch.object(installer, "restore_program", side_effect=OSError("disk full")):
            with self.assertRaises(installer.InstallError) as caught:
                self.install()
        self.assertIn("Not everything could be undone", str(caught.exception))
        self.assertIn("disk full", str(caught.exception))

    def test_a_directory_with_other_files_is_refused(self):
        for name in ("bin", "app", "notes.txt"):
            with self.subTest(name=name):
                shared = self.root / f"shared-{name}"
                (shared / name).mkdir(parents=True)
                with mock.patch.dict(os.environ, {"AGENT_AWAKE_HOME": str(shared)}):
                    self.assertIn("already holds other files", self.refused())

    def test_a_directory_that_status_already_used_is_fine(self):
        self.state.mkdir()
        for name in ("log", "lock"):
            (self.state / name).write_text("")
        self.install()

    def test_a_file_that_changed_meanwhile_is_not_overwritten(self):
        change = installer.plan_hooks(["claude"])[0]
        self.claude.write_text('{"model": "changed"}')
        with self.assertRaises(installer.InstallError):
            installer.write_change(change)
        self.assertEqual(self.read(self.claude), {"model": "changed"})


class TestUninstall(InstallerCase):
    def switch_is_on(self):
        self.install()
        config.save(config.Config(closed_lid=True))
        with mock.patch.object(lid, "stay_awake_when_closed", lambda on: None):
            self.assertEqual(closed_lid.turn_on(clock.boot_id()), "")

    def test_the_closed_lid_switch_goes_off_even_when_another_process_holds_the_lock(self):
        self.switch_is_on()
        calls = []
        with (
            mock.patch.object(lid, "stay_awake_when_closed", calls.append),
            mock.patch.object(engine, "end_session", side_effect=engine.LockBusy),
        ):
            self.uninstall()
        self.assertEqual(calls, [False])
        self.assertFalse(self.state.exists())

    def test_a_hook_that_runs_meanwhile_does_not_turn_it_on_again(self):
        self.switch_is_on()
        seen = []
        with (
            mock.patch.object(lid, "stay_awake_when_closed", lambda on: None),
            mock.patch.object(engine, "end_session", lambda *_, **__: seen.append(config.load().closed_lid) or True),
        ):
            self.uninstall()
        self.assertEqual(seen, [False])

    def test_a_switch_that_stays_on_is_reported(self):
        self.switch_is_on()
        with mock.patch.object(lid, "stay_awake_when_closed", side_effect=lid.LidError("refused")):
            self.assertIn("restart the Mac", self.uninstall())

    def test_round_trip_restores_the_file_byte_for_byte(self):
        original = self.claude.read_bytes()
        self.install()
        self.uninstall()
        self.assertEqual(self.claude.read_bytes(), original)
        self.assertFalse(self.launchctl.loaded)
        self.assertFalse(installer.plist_path().exists())
        self.assertFalse(self.state.exists())

    def test_a_file_we_created_is_removed_again(self):
        self.install(["codex"])
        self.uninstall()
        self.assertFalse(self.codex.exists())

    def test_hooks_added_by_others_since_then_are_kept(self):
        self.install()
        document = self.read(self.claude)
        document["hooks"]["Stop"].append(OTHER_HOOK)
        document["hooks"]["Stop"][0]["hooks"].append(OTHER_HOOK["hooks"][0])  # even inside our group
        self.claude.write_text(json.dumps(document))
        self.uninstall()
        self.assertEqual(self.read(self.claude)["hooks"]["Stop"], [{"hooks": OTHER_HOOK["hooks"]}, OTHER_HOOK])

    def test_foreign_files_in_the_home_directory_are_kept(self):
        self.install()
        (self.state / "notes.txt").write_text("mine")
        self.uninstall()
        self.assertEqual([p.name for p in self.state.iterdir()], ["notes.txt"])

    def test_files_others_put_into_our_folders_are_kept(self):
        self.install()
        (self.state / "bin" / "other-tool").write_text("mine")
        self.uninstall()
        self.assertEqual([p.name for p in (self.state / "bin").iterdir()], ["other-tool"])
        self.assertFalse((self.state / "app").exists())

    def test_uninstall_without_an_installation_never_deletes_the_directory(self):
        (self.state / "bin").mkdir(parents=True)
        for name in ("bin/agent-awake", "log", "config.json"):
            (self.state / name).write_text("not from us")
        before = self.tree()
        self.uninstall()
        self.assertEqual(self.tree(), before)

    def test_unusual_files_come_back_byte_for_byte(self):
        for text in ('{"hooks":{}}', '{"hooks":{"Stop":[]},"a":[1,2]}', '{\r\n  "a": 1\r\n}\r\n', "", "{}"):
            with self.subTest(text=text):
                self.claude.write_bytes(text.encode())
                self.install()
                self.install()
                self.uninstall()
                self.assertEqual(self.claude.read_bytes(), text.encode())

    def test_empty_containers_survive_when_the_file_was_edited(self):
        self.claude.write_text('{"hooks": {"Stop": []}}')
        self.install()
        document = self.read(self.claude)
        document["model"] = "new"
        self.claude.write_text(json.dumps(document))
        self.uninstall()
        self.assertEqual(self.read(self.claude), {"hooks": {"Stop": []}, "model": "new"})

    def test_a_created_file_the_user_added_to_is_kept(self):
        self.install(["codex"])
        document = self.read(self.codex)
        document["hooks"]["Stop"].append(OTHER_HOOK)
        del document["hooks"]["PreCompact"]
        self.codex.write_text(json.dumps(document))
        self.install(["codex"])  # an update after the edit
        self.uninstall()
        self.assertEqual(self.read(self.codex), {"hooks": {"Stop": [OTHER_HOOK]}})

    def test_a_moved_config_directory_is_remembered(self):
        moved = self.root / "elsewhere"
        moved.mkdir()
        (moved / "settings.json").write_text('{"a": 1}')
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(moved)}):
            self.install(["claude"])
        self.uninstall()  # without the variable
        self.assertEqual((moved / "settings.json").read_text(), '{"a": 1}')

    def test_only_our_own_lid_guard_is_removed(self):
        for ours in (False, True):
            with self.subTest(ours=ours):
                self.install()
                with mock.patch.object(lid_guard, "ours", lambda ours=ours: ours):
                    with mock.patch.object(lid_guard, "remove") as remove:
                        self.assertEqual("lid guard" in self.uninstall(dry_run=True), ours)
                        self.uninstall()
                self.assertEqual(remove.called, ours)

    def test_uninstall_without_install_changes_nothing(self):
        before = self.tree()
        self.uninstall()
        self.assertEqual(self.tree(), before)

    def test_dry_run_writes_nothing(self):
        self.install()
        before = self.tree()
        self.uninstall(dry_run=True)
        self.assertEqual(self.tree(), before)
        self.assertTrue(self.launchctl.loaded)
