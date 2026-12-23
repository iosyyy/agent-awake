"""Every agent in the list: its files are changed and restored correctly, and what it sends is understood."""

import json
import os
import shutil
import subprocess
import sys
import time
from unittest import mock

from agent_awake import agents, hookfiles, hooks, installer, leases, procs
from agent_awake.agents import AGENTS, FILES, FLAT, GROUPS, TOML
from agent_awake.procs import Proc

from .support import Base
from .test_installer import InstallerCase

SHARED = [agent for agent in AGENTS.values() if agent.style != FILES]
OWN = [agent for agent in AGENTS.values() if agent.style == FILES]
TOML_BEFORE = """# my settings
model = "large"

[[hooks]]
event = "Stop"
command = "say done"

# the servers
[servers.one]
args = [
  ["a", "b"],
]
"""


def toml(text):
    try:
        import tomllib
    except ImportError:  # before Python 3.11
        return None
    return tomllib.loads(text)


class AgentCase(InstallerCase):
    def home_of(self, agent):
        home = hookfiles.homes(agent)[0]
        home.mkdir(parents=True, exist_ok=True)
        return home

    def path_of(self, agent):
        self.home_of(agent)
        return hookfiles.hook_files(agent)[0]

    def someone_elses(self, agent):
        """The agent's file with another tool's hook in it, as text."""
        if agent.style == TOML:
            return TOML_BEFORE if agent.table == "hooks" else TOML_BEFORE.replace("[[hooks]]", "[[hooks.hooks]]")
        handler = {"type": "command", "command": "other-tool", "timeout": 5}
        event = next(iter(agent.events))
        document = {"theme": "dark"}
        node = document
        for key in agent.container if agent.id != "antigravity" else ("other-tool",):
            node = node.setdefault(key, {})
        node[event] = [handler if agent.style == FLAT else {"matcher": "*", "hooks": [handler]}]
        if agent.switch:
            node = document
            for key in agent.switch[:-1]:
                node = node.setdefault(key, {})
            node[agent.switch[-1]] = True
        return json.dumps(document, indent=2) + "\n"

    def our_events(self, agent):
        text = self.path_of(agent).read_text()
        if agent.style == TOML:
            parts = [part for part in hookfiles._toml_parts(text) if "hook --agent" in part]
            return [part.split('event = "')[1].split('"')[0] for part in parts]
        found = hookfiles.handlers(agent, json.loads(text))
        return [event for event, handler in found if hookfiles.is_ours(agent.id, handler)]


class TestSharedFiles(AgentCase):
    def test_install_twice_and_uninstall_gives_back_every_byte(self):
        for agent in SHARED:
            with self.subTest(agent=agent.id):
                path = self.path_of(agent)
                path.parent.mkdir(parents=True, exist_ok=True)
                original = self.someone_elses(agent)
                path.write_text(original)
                self.install([agent.id])
                self.assertEqual(sorted(self.our_events(agent)), sorted(agent.events))
                self.assertIn("other-tool" if agent.style != TOML else "say done", path.read_text())
                once = path.read_text()
                self.install([agent.id])
                self.assertEqual(path.read_text(), once)
                self.assertTrue(installer.has_hooks(agent))
                self.uninstall()
                self.assertEqual(path.read_text(), original)
                self.assertFalse(installer.has_hooks(agent))

    def test_a_file_that_was_edited_meanwhile_loses_only_our_hooks(self):
        for agent in SHARED:
            with self.subTest(agent=agent.id):
                path = self.path_of(agent)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(self.someone_elses(agent))
                self.install([agent.id])
                if agent.style == TOML:
                    path.write_text(path.read_text() + '\n# added later\n[later]\nkey = "value"\n')
                    self.uninstall()
                    text = path.read_text()
                    self.assertIn('# added later\n[later]\nkey = "value"', text)
                    self.assertIn("say done", text)
                    self.assertNotIn("agent-awake", text)
                else:
                    expected = json.loads(self.someone_elses(agent))
                    document = json.loads(path.read_text())
                    document["later"] = expected["later"] = 1
                    path.write_text(json.dumps(document))
                    self.uninstall()
                    self.assertEqual(json.loads(path.read_text()), {**agent.defaults, **expected})

    def test_a_file_that_did_not_exist_is_gone_afterwards(self):
        for agent in SHARED:
            with self.subTest(agent=agent.id):
                path = self.path_of(agent)
                path.unlink(missing_ok=True)
                self.install([agent.id])
                self.assertEqual(sorted(self.our_events(agent)), sorted(agent.events))
                self.uninstall()
                self.assertFalse(path.exists())

    def test_another_copy_is_refused_and_replaced_only_when_asked(self):
        for agent in SHARED:
            with self.subTest(agent=agent.id):
                path = self.path_of(agent)
                path.parent.mkdir(parents=True, exist_ok=True)
                old = f"/other/bin/agent-awake hook --agent {agent.id}"
                path.write_text(self.someone_elses(agent).replace("other-tool", old).replace("say done", old))
                if agent.id == "antigravity":  # each tool has a key of its own there, so ours is always our own
                    continue
                self.assertTrue(installer.other_copy(agent))
                with self.assertRaises(installer.InstallError):
                    self.install([agent.id])
                self.quiet(installer.install, [agent.id], False, True)
                self.assertNotIn("/other/bin", path.read_text())
                self.assertEqual(sorted(self.our_events(agent)), sorted(agent.events))
                self.uninstall()

    def test_toml_stays_valid(self):
        for agent in SHARED:
            if agent.style != TOML:
                continue
            with self.subTest(agent=agent.id):
                path = self.path_of(agent)
                path.write_text(self.someone_elses(agent))
                self.install([agent.id])
                document = toml(path.read_text())
                if document is None:
                    self.skipTest("no tomllib before Python 3.11")
                tables = document["hooks"] if agent.table == "hooks" else document["hooks"]["hooks"]
                self.assertEqual(len(tables), 1 + len(agent.events))
                self.assertEqual(document["servers"], {"one": {"args": [["a", "b"]]}})
                allowed = {"event", "command", agent.timeout_key}  # Kimi Code refuses a file with any other key
                self.assertTrue(all(set(table) <= allowed for table in tables))

    def test_toml_we_cannot_add_to_is_left_alone(self):
        for agent, text in (
            ("kimi", "hooks = []\n"),
            ("kimi", "[hooks]\na = 1\n"),
            ("codewhale", "[hooks]\nhooks = []\n"),
            ("codewhale", "[hooks]\nenabled = false\n"),
        ):
            with self.subTest(agent=agent, text=text):
                path = self.path_of(AGENTS[agent])
                path.write_text(text)
                with self.assertRaises(installer.InstallError):
                    self.install([agent])
                self.assertEqual(path.read_text(), text)

    def test_an_existing_codewhale_section_is_added_to(self):
        path = self.path_of(AGENTS["codewhale"])
        path.write_text("[hooks]\nenabled = true\n")
        self.install(["codewhale"])
        self.assertEqual(sorted(self.our_events(AGENTS["codewhale"])), sorted(AGENTS["codewhale"].events))

    def test_a_switch_is_turned_on_only_when_that_starts_nobody_elses_hooks(self):
        for agent in (agent for agent in SHARED if agent.switch):
            with self.subTest(agent=agent.id):
                path = self.path_of(agent)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("{}")
                self.install([agent.id])
                node = json.loads(path.read_text())
                for key in agent.switch:
                    node = node[key]
                self.assertIs(node, True)
                self.uninstall()
                self.assertEqual(path.read_text(), "{}")
                for text in (
                    self.someone_elses(agent).replace("true", "false"),
                    self.someone_elses(agent).replace('"enabled": true', '"other": 1'),
                ):
                    path.write_text(text)
                    with self.assertRaises(installer.InstallError) as caught:
                        self.install([agent.id])
                    self.assertIn("switched off", str(caught.exception))
                    self.assertEqual(path.read_text(), text)

    def test_every_directory_of_an_agent_that_exists_is_used(self):
        for name in (".kimi", ".kimi-code"):
            (self.home / name).mkdir()
        self.install(["kimi"])
        for name in (".kimi", ".kimi-code"):
            self.assertIn("hook --agent kimi", (self.home / name / "config.toml").read_text())

    def test_no_hook_can_block_a_tool_call(self):
        """Some agents stop a tool call when a hook before it fails or says nothing."""
        for agent in AGENTS.values():
            if agent.id not in ("claude", "codex"):  # there a hook only blocks with exit code 2
                self.assertFalse([event for event in agent.events if "pretool" in event.lower()], agent.id)


class TestOwnFiles(AgentCase):
    def test_our_files_come_and_go_and_leave_the_rest_alone(self):
        for agent in OWN:
            with self.subTest(agent=agent.id):
                home = self.home_of(agent)
                (home / "mine.txt").write_text("mine")
                self.install([agent.id])
                self.assertTrue(installer.has_hooks(agent))
                self.install([agent.id])
                for name in agent.files:
                    self.assertIn("agent-awake", (home / name).read_text())
                self.uninstall()
                self.assertEqual([p.name for p in home.rglob("*") if p.is_file()], ["mine.txt"])
                self.assertFalse(any(p.name == "agent-awake" for p in home.rglob("*")))

    def test_a_file_of_someone_else_is_not_overwritten(self):
        for agent in OWN:
            with self.subTest(agent=agent.id):
                path = self.path_of(agent)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("someone else's")
                with self.assertRaises(installer.InstallError):
                    self.install([agent.id])
                self.assertEqual(path.read_text(), "someone else's")

    def test_json_files_are_valid(self):
        for agent in OWN:
            home = self.home_of(agent)
            self.install([agent.id])
            for name in agent.files:
                if name.endswith(".json"):
                    with self.subTest(file=name):
                        self.assertIsInstance(json.loads((home / name).read_text()), dict)


class TestSteps(AgentCase):
    def test_a_step_is_open_until_the_agent_knows_the_plugin(self):
        for agent in AGENTS.values():
            if not agent.step or agent.id == "codex":
                continue
            with self.subTest(agent=agent.id):
                home = self.home_of(agent)
                self.assertFalse(installer.waiting(agent))
                self.assertIn(agent.step, self.install([agent.id]))
                self.assertTrue(installer.waiting(agent))
                done = home / agent.step_done[0].replace("*", "web")
                done.parent.mkdir(parents=True, exist_ok=True)
                done.write_text("agent-awake")
                self.assertFalse(installer.waiting(agent))

    def test_one_agent_can_be_taken_out_alone(self):
        self.home_of(AGENTS["codex"])
        self.home_of(AGENTS["pi"])
        original = self.claude.read_bytes()
        self.install()
        self.quiet(installer.uninstall_agents, ["claude", "pi"], False)
        self.assertEqual(self.claude.read_bytes(), original)
        self.assertEqual([a["id"] for a in installer.describe_agents() if a["installed"]], ["codex"])
        self.assertTrue(self.launchctl.loaded)
        self.uninstall()
        self.assertFalse(self.codex.exists())

    def test_a_broken_file_without_our_hooks_does_not_stop_the_uninstall(self):
        self.install()
        path = self.path_of(AGENTS["cursor"])
        path.write_text("{broken")
        self.uninstall()
        self.assertEqual(path.read_text(), "{broken")

    def test_the_list_for_the_setup_window(self):
        listed = {agent["id"]: agent for agent in installer.describe_agents()}
        self.assertEqual(list(listed), list(AGENTS))
        self.assertTrue(listed["claude"]["found"])
        self.assertFalse(listed["codex"]["found"])
        self.install(["claude"])
        self.assertEqual([a["id"] for a in installer.describe_agents() if a["installed"]], ["claude"])


class TestWhatAgentsSend(Base):
    def send(self, agent, payload, event=None, env=None):
        with mock.patch.object(os, "getppid", lambda: self.shell), mock.patch.dict(os.environ, env or {}):
            hooks.handle_hook(agent, payload, self.keeper, event)

    def test_a_turn_starts_and_ends_in_every_agent(self):
        """The payload shapes are from the documentation of each agent."""
        cases = {
            "gemini": (
                "BeforeAgent",
                "AfterAgent",
                lambda e: {"hook_event_name": e, "session_id": "s", "cwd": "/w/app"},
            ),
            "antigravity": (
                "PreInvocation",
                "Stop",
                lambda e: {"hookEventName": e, "conversationId": "s", "workspacePaths": ["/w/app"]},
            ),
            "cursor": (
                "postToolUse",
                "stop",
                lambda e: {"hook_event_name": e, "conversation_id": "s", "workspace_roots": ["/w/app"]},
            ),
            "grok": ("PostToolUse", "Stop", lambda e: {"hookEventName": e, "sessionId": "s", "cwd": "/w/app"}),
            "reasonix": ("PostToolUse", "Stop", lambda e: {"event": e, "sessionId": "s", "cwd": "/w/app"}),
        }
        for agent in AGENTS.values():
            start, end, shape = cases.get(
                agent.id,
                ("UserPromptSubmit", "Stop", lambda e: {"hook_event_name": e, "session_id": "s", "cwd": "/w/app"}),
            )
            if agent.id == "codewhale":
                continue
            with self.subTest(agent=agent.id):
                self.shell = 501 if agent.plugin else self.spawn_agent(500, (agent.names or ("x",))[0])
                self.table[501] = Proc(
                    1 if agent.plugin else 500, "/opt/some/program" if agent.plugin else "/bin/sh", "t0"
                )
                self.send(agent.id, shape(start), start)
                lease = self.lease(agent.id, "s")
                self.assertEqual(lease["folder"], "app")
                self.assertEqual(lease["pid"], 501 if agent.plugin else 500)
                self.now += 1
                self.send(agent.id, shape(end), end)
                self.assertFalse(leases.lease_path(agent.id, "s").exists())
                self.now += 1

    def test_codewhale_tells_the_session_by_environment(self):
        self.shell = self.spawn_agent(500, "codewhale")
        env = {"DEEPSEEK_SESSION_ID": "sess_1", "DEEPSEEK_WORKSPACE": "/w/app"}
        self.send("codewhale", {}, "session_busy", env)
        self.assertEqual(self.lease("codewhale", "sess_1")["folder"], "app")
        self.now += 1
        self.send("codewhale", {}, "session_idle", env)
        self.assertFalse(leases.lease_path("codewhale", "sess_1").exists())

    def test_claudes_hooks_run_by_another_agent_are_not_counted_twice(self):
        self.shell = self.spawn_agent(500, "grok")
        self.send("claude", {"hookEventName": "PostToolUse", "sessionId": "s"})
        self.assertFalse(leases.lease_path("claude", "s").exists())


class TestProcesses(Base):
    def found(self, agent, path, command=""):
        self.table = {10: Proc(1, path, "t0"), 11: Proc(10, "/bin/sh", "t0")}
        self.cmds = {10: command}
        return procs.find_agent_process(agent, 11, self.table) is not None

    def test_agents_are_recognised(self):
        for agent, path, command in (
            (
                "cursor",
                "/Applications/Cursor.app/Contents/Frameworks/Cursor Helper.app/Contents/MacOS/Cursor Helper",
                "",
            ),
            ("gemini", "/opt/homebrew/bin/node", "node /opt/homebrew/bin/gemini --yolo"),
            ("qwen", "/usr/local/bin/node", "node /usr/local/lib/node_modules/@qwen-code/qwen-code/bin/qwen.js"),
            ("kimi", "/opt/homebrew/bin/python3.13", "python3.13 /home/me/.local/bin/kimi"),
            ("claude", "/home/me/.local/share/claude/versions/2.1.0", ""),
        ):
            with self.subTest(agent=agent):
                self.assertTrue(self.found(agent, path, command))

    def test_others_are_not(self):
        for agent, path, command in (
            ("gemini", "/opt/homebrew/bin/node", "node /work/gemini-notes/server.js"),
            ("cursor", "/Applications/Terminal.app/Contents/MacOS/Terminal", ""),
            ("qoder", "/Applications/QoderWork.app/Contents/MacOS/QoderWork", ""),
        ):
            with self.subTest(agent=agent):
                self.assertFalse(self.found(agent, path, command))


class TestPlugins(AgentCase):
    """The plugins really run, against a pretend agent and a pretend agent-awake."""

    def setUp(self):
        super().setUp()
        self.node = shutil.which("node")
        self.seen = self.root / "seen"

    def pretend_launcher(self):
        launcher = hookfiles.launcher()
        launcher.write_text(f'#!/bin/sh\necho "$3 $(cat)" >> "{self.seen}"\n')
        launcher.chmod(0o755)

    def words(self, count):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            lines = self.seen.read_text().splitlines() if self.seen.exists() else []
            if len(lines) >= count:
                return {(line.split(" ", 1)[0], *self.fields(line)) for line in lines}
            time.sleep(0.05)
        self.fail(f"only {lines}")

    @staticmethod
    def fields(line):
        payload = json.loads(line.split(" ", 1)[1])
        return payload["hook_event_name"], payload["session_id"]

    def run_js(self, agent, script, count):
        if self.node is None:
            self.skipTest("node is not installed")
        home = self.home_of(AGENTS[agent])
        self.install([agent])
        self.pretend_launcher()
        file = next(home / name for name in AGENTS[agent].files if name.endswith(".js"))
        module = file.with_suffix(".mjs")
        shutil.copy(file, module)
        runner = self.root / "run.mjs"
        runner.write_text(f"import plugin from {json.dumps(str(module))}\n{script}")
        out = subprocess.run([self.node, str(runner)], capture_output=True, text=True, timeout=60)
        self.assertEqual((out.returncode, out.stderr), (0, ""))
        return self.words(count)

    def test_opencode_1_and_mimo(self):
        script = """
        const hooks = await plugin.server({ directory: "/w/app" })
        const status = (type) => {
          const properties = { sessionID: "s", status: { type } }
          return { event: { type: "session.status", properties } }
        }
        await hooks.event(status("busy"))
        await hooks.event(status("idle"))
        await hooks["tool.execute.after"]({ sessionID: "s" })
        await hooks.event({ event: { type: "session.idle", properties: { sessionID: "s" } } })
        await hooks.event({ event: { type: "file.edited", properties: {} } })
        """
        expected = {("UserPromptSubmit", "s"), ("PostToolUse", "s"), ("Stop", "s")}
        for agent in ("opencode", "mimo"):
            with self.subTest(agent=agent):
                self.seen.unlink(missing_ok=True)
                self.assertEqual(self.run_js(agent, script, 3), {(agent, *pair) for pair in expected})

    def test_opencode_2(self):
        script = """
        const on = {}
        const hook = (kind) => ({ hook: async (name, run) => { on[`${kind}.${name}`] = run } })
        async function* events() { yield { type: "session.idle", data: { sessionID: "s" } } }
        const ctx = { location: { directory: "/w/app" }, session: hook("session"), tool: hook("tool"),
                      event: { subscribe: () => events() } }
        const stop = await plugin.setup(ctx)
        on["session.prompt"]({ sessionID: "s" })
        on["tool.execute.after"]({ sessionID: "s" })
        stop()
        """
        words = {("opencode", "UserPromptSubmit", "s"), ("opencode", "PostToolUse", "s"), ("opencode", "Stop", "s")}
        self.assertEqual(self.run_js("opencode", script, 3), words)

    def test_pi_and_omp(self):
        script = """
        const on = {}
        plugin({ on: (name, run) => { on[name] = run } })
        const ctx = { cwd: "/w/app", sessionManager: { getSessionId: () => "s" } }
        for (const name of Object.keys(on)) on[name]({}, ctx)
        """
        words = {("UserPromptSubmit", "s"), ("PostToolUse", "s"), ("Stop", "s"), ("SessionEnd", "s")}
        for agent in ("pi", "omp"):
            with self.subTest(agent=agent):
                self.seen.unlink(missing_ok=True)
                self.assertEqual(self.run_js(agent, script, 4), {(agent, *pair) for pair in words})

    def test_openclaw(self):
        script = """
        const on = {}
        plugin.register({ on: (name, run) => { on[name] = run } })
        for (const name of Object.keys(on)) on[name]({}, { sessionKey: "s" })
        """
        words = {("UserPromptSubmit", "s"), ("PostToolUse", "s"), ("Stop", "s"), ("SessionEnd", "s")}
        self.assertEqual(self.run_js("openclaw", script, 4), {("openclaw", *pair) for pair in words})

    def test_a_missing_program_does_not_disturb_the_agent(self):
        script = """
        const hooks = await plugin.server({ directory: "/w/app" })
        await hooks["tool.execute.after"]({ sessionID: "s" })
        await new Promise((done) => setTimeout(done, 200))
        """
        with mock.patch.object(TestPlugins, "pretend_launcher", lambda self: hookfiles.launcher().unlink()):
            self.assertEqual(self.run_js("opencode", script, 0), set())

    def test_hermes(self):
        home = self.home_of(AGENTS["hermes"])
        self.install(["hermes"])
        self.pretend_launcher()
        script = (
            "import importlib.util, sys\n"
            "spec = importlib.util.spec_from_file_location('plugin', sys.argv[1])\n"
            "plugin = importlib.util.module_from_spec(spec); spec.loader.exec_module(plugin)\n"
            "class Ctx:\n"
            "    def register_hook(self, name, run): run(session_id='s', task_id='t'); run(other=1)\n"
            "plugin.register(Ctx())\n"
        )
        file = home / "plugins/agent-awake/__init__.py"
        out = subprocess.run([sys.executable, "-c", script, str(file)], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        words = {("UserPromptSubmit", "s"), ("PostToolUse", "s"), ("Stop", "s"), ("SessionEnd", "s")}
        self.assertEqual(self.words(4), {("hermes", *pair) for pair in words})


class TestList(Base):
    def test_the_words_we_translate_to_are_known(self):
        known = hooks.ACTIVITY_EVENTS | hooks.TURN_END_EVENTS | hooks.SESSION_END_EVENTS
        for agent in AGENTS.values():
            self.assertLessEqual(set(agent.events.values()), known, agent.id)
            self.assertIn(agent.style, (GROUPS, FLAT, TOML, FILES))
            self.assertTrue(agent.plugin or agent.names, agent.id)
        self.assertEqual(agents.title("claude"), "Claude Code")
        self.assertEqual(agents.title("unknown"), "unknown")
