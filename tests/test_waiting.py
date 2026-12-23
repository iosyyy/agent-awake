"""What an agent is doing, and whether it waits for the user."""

import contextlib
import io
import json

from agent_awake import cli, core, leases
from agent_awake.procs import Proc

from .support import Base


class TestWaiting(Base):
    def setUp(self):
        super().setUp()
        self.shell = self.spawn_agent(500)

    def claude(self, event, **payload):
        self.now += 1
        self.hook("claude", event, "s1", self.shell, **payload)

    def bash(self, event, command="make", **payload):
        self.claude(event, tool_name="Bash", tool_input={"command": command}, **payload)

    def waiting(self):
        return self.lease("claude", "s1")["waiting"]

    def test_a_permission_request_waits_until_the_tool_has_run(self):
        self.bash("PreToolUse")
        self.assertEqual(self.waiting(), "")
        self.bash("PermissionRequest")
        self.assertEqual(self.waiting(), "approval")
        self.bash("PostToolUse")
        self.assertEqual(self.waiting(), "")

    def test_a_waiting_agent_still_keeps_the_mac_awake(self):
        self.bash("PermissionRequest")
        self.assertGreater(self.keeper.remaining(), 0)

    def test_after_a_refusal_the_next_step_ends_the_wait(self):
        self.bash("PermissionRequest")
        self.now += 5
        self.claude("PreToolUse", tool_name="Read", tool_input={"file_path": "a"})
        self.assertEqual(self.waiting(), "")

    def test_calls_of_the_same_step_do_not_end_the_wait(self):
        self.bash("PermissionRequest", "rm x")
        self.claude("PreToolUse", tool_name="Read", tool_input={"file_path": "b"})  # a second later
        self.assertEqual(self.waiting(), "approval")

    def test_a_failed_command_ends_the_wait(self):
        self.bash("PermissionRequest")
        self.bash("PostToolUseFailure")
        self.assertEqual(self.waiting(), "")

    def test_an_approved_command_that_still_runs_is_not_waiting(self):
        def shell(pid):
            self.table[pid] = Proc(500, "/bin/zsh", f"t{pid}")
            self.cmds[pid] = "/bin/zsh -c source /x/.claude/shell-snapshots/snapshot-zsh-1-a.sh && eval 'make'"

        shell(610)  # another one in the background, from before
        self.bash("PreToolUse")
        self.bash("PermissionRequest")
        self.assertEqual(cli.status_report()["leases"][0]["waiting"], "approval")
        shell(620)
        told = cli.status_report()["leases"][0]
        self.assertEqual((told["waiting"], told["doing"]), ("", "command"))

    def test_an_agent_found_again_still_waits(self):
        self.hook("claude", "PermissionRequest", "s2", 9001, tool_name="Bash", tool_input={"command": "a"})
        self.now += 100  # time to look for its process again
        self.hook("claude", "PostToolUse", "s2", 9001, tool_name="Read", tool_input={}, agent_id="helper")
        self.assertEqual(self.lease("claude", "s2")["waiting"], "approval")

    def test_a_new_prompt_ends_the_wait(self):
        self.bash("PermissionRequest")
        self.claude("UserPromptSubmit")
        self.assertEqual(self.waiting(), "")

    def test_a_question_waits_for_an_answer(self):
        for tool in ("AskUserQuestion", "ExitPlanMode"):
            with self.subTest(tool):
                self.claude("PreToolUse", tool_name=tool, tool_input={"q": 1})
                self.assertEqual(self.waiting(), "answer")
                self.claude("PermissionRequest", tool_name=tool, tool_input={"q": 1})
                self.assertEqual(self.waiting(), "answer")
                self.claude("PostToolUse", tool_name=tool, tool_input={"q": 1, "answers": 2})
                self.assertEqual(self.waiting(), "")

    def test_other_work_in_the_same_session_does_not_end_the_wait(self):
        self.bash("PermissionRequest", "rm x")
        self.bash("PostToolUse", "ls")  # ran next to it
        self.claude("PreToolUse", tool_name="Read", tool_input={}, agent_id="helper")
        self.assertEqual(self.waiting(), "approval")

    def test_a_hook_that_was_overtaken_does_not_end_the_wait(self):
        self.bash("PreToolUse")
        asked = self.now + 5
        self.now += 6
        self.hook("claude", "PermissionRequest", "s1", self.shell, started=asked, tool_name="Bash", tool_input={})
        self.hook("claude", "PreToolUse", "s1", self.shell, started=asked - 1, tool_name="Bash", tool_input={})
        self.assertEqual(self.waiting(), "approval")

    def test_a_wait_begins_when_it_was_first_asked(self):
        self.bash("PermissionRequest")
        first = self.lease("claude", "s1")["waiting_since"]
        self.bash("PermissionRequest")
        self.assertEqual(self.lease("claude", "s1")["waiting_since"], first)

    def test_a_change_replaces_the_file_so_that_the_app_notices(self):
        self.bash("PreToolUse")
        path = leases.lease_path("claude", "s1")
        before = path.stat().st_ino
        self.bash("PostToolUse")
        self.assertEqual(path.stat().st_ino, before)
        self.bash("PermissionRequest")
        self.assertNotEqual(path.stat().st_ino, before)

    def test_the_command_itself_is_never_written(self):
        self.bash("PreToolUse", "deploy --secret hunter2")
        self.bash("PermissionRequest", "deploy --secret hunter2")
        self.assertNotIn("hunter2", leases.lease_path("claude", "s1").read_text())

    def test_stop_ends_it(self):
        self.bash("PermissionRequest")
        self.claude("Stop")
        self.assertEqual(self.keeper.remaining(), core.NO_SESSION)


class TestDoing(Base):
    def status(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.print_status(as_json=True)
        return json.loads(out.getvalue())["leases"][0]

    def test_the_kind_of_work(self):
        shell = self.spawn_agent(500)
        for tool, doing in (
            ("Bash", "command"),
            ("Edit", "edit"),
            ("Read", "read"),
            ("Grep", "search"),
            ("WebFetch", "search"),
            ("mcp__db__query", ""),
        ):
            with self.subTest(tool):
                self.hook("claude", "PreToolUse", "s1", shell, tool_name=tool, tool_input={})
                self.assertEqual(self.status()["doing"], doing)
        self.hook("claude", "PostToolUse", "s1", shell, tool_name="Bash", tool_input={})
        self.assertEqual(self.status()["doing"], "think")

    def test_codex_has_its_own_names(self):
        shell = self.spawn_agent(600, "codex")
        self.hook("codex", "PreToolUse", "t1", shell, tool_name="apply_patch", tool_input={})
        self.assertEqual(self.status()["doing"], "edit")

    def test_nothing_is_claimed_about_agents_that_only_report_afterwards(self):
        shell = self.spawn_agent(700, "gemini")
        self.hook("gemini", "AfterTool", "g1", shell, tool_name="run_shell_command", tool_input={})
        self.assertEqual(self.status()["doing"], "")

    def test_the_status_tells_how_long(self):
        shell = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", shell)
        self.now += 120
        self.hook("claude", "PermissionRequest", "s1", shell, tool_name="Bash", tool_input={})
        self.now += 30
        told = self.status()
        self.assertEqual((told["working_seconds"], told["waiting"], told["waiting_seconds"]), (150, "approval", 30))

    def test_a_new_turn_counts_from_zero(self):
        shell = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", shell)
        self.now += 500
        self.hook("claude", "Stop", "s1", shell)
        self.now += 10
        self.hook("claude", "UserPromptSubmit", "s1", shell)
        self.assertEqual(self.status()["working_seconds"], 0)

    def test_a_lease_from_before_the_update_is_still_read(self):
        shell = self.spawn_agent(500)
        self.hook("claude", "UserPromptSubmit", "s1", shell)
        path = leases.lease_path("claude", "s1")
        body = json.loads(path.read_text())
        for key in ("waiting", "waiting_since", "waiting_for", "doing", "began"):
            del body[key]
        path.write_text(json.dumps(body))
        self.now += 60
        told = self.status()
        self.assertEqual((told["doing"], told["waiting"], told["working_seconds"]), ("", "", 60))
