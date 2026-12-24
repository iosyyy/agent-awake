"""Shared fakes. No test asks the real macOS to stay awake or touches launchd, the real home
directory or another copy of agent-awake: HOME and AGENT_AWAKE_HOME always point to a temp directory."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_awake import clock, core, history, hooks, installer, leases, lid, lid_guard, power, procs
from agent_awake.procs import Proc


class FakeKeeper(core.Keeper):
    """Sessions on the monotonic test clock."""

    def __init__(self, now):
        super().__init__()
        self.now = now
        self.ends_at = None  # None = no session
        self.calls = []
        self.fail_end = False

    def remaining(self):
        self.calls.append("remaining")
        if self.ends_at is None or self.now() >= self.ends_at:
            self.ends_at = None
            return core.NO_SESSION
        return int(self.ends_at - self.now())

    def start(self, minutes):
        self.calls.append(f"start:{minutes}")
        self.ends_at = self.now() + minutes * 60
        return True

    def end(self):
        self.calls.append("end")
        if self.fail_end:
            return False
        self.ends_at = None
        return True


def no_launchctl(*args):
    if args[0] != "print":
        raise AssertionError("a test wanted to change a launchd job")
    return subprocess.CompletedProcess(args, 113, "", "")


class TempHome(unittest.TestCase):
    """HOME and AGENT_AWAKE_HOME in a temp directory."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        self.home = self.root / "home"
        self.home.mkdir()
        self.state = self.root / "state"
        env = {"HOME": str(self.home), "AGENT_AWAKE_HOME": str(self.state)}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME"):
            os.environ.pop(name, None)
        real_switch = AssertionError("a test reached for the real closed-lid switch")
        guard = mock.patch.object(lid, "stay_awake_when_closed", side_effect=real_switch)
        guard.start()
        self.addCleanup(guard.stop)
        # The label of the job is the same everywhere, so a temp home does not protect the watchdog of the user.
        launchctl = mock.patch.object(installer, "launchctl", no_launchctl)
        launchctl.start()
        self.addCleanup(launchctl.stop)
        no_password = AssertionError("a test asked for the administrator's password")
        for name, fake in (
            ("SCRIPT", self.root / "root" / "lid-guard"),
            ("PLIST", self.root / "root" / "lid-guard.plist"),
            ("MARK", self.root / "root" / "lid-guard.on"),
            ("_as_admin", mock.Mock(side_effect=no_password)),
            ("_loaded", lambda: True),
        ):
            patch = mock.patch.object(lid_guard, name, fake)
            patch.start()
            self.addCleanup(patch.stop)


class Base(TempHome):
    """Fake clock, boot id and process table on top of the temp home."""

    def setUp(self):
        super().setUp()
        self.state.mkdir()
        self.now = 1_000_000.0  # monotonic test clock
        self.boot = "boot-1"
        self.asleep = 0.0  # how long this pretend Mac has slept
        self.keeper = FakeKeeper(lambda: self.now)
        # Real agent processes do not exist in tests: a pid is alive iff it is in this table.
        self.table = {}
        self.battery, self.heat = power.Battery(100, True), 0
        self.cmds = {}  # pid -> command line, for background-task detection

        def fake_alive(pid, path, start, table):
            proc = self.table.get(pid)
            return proc is not None and (not path or proc.path == path) and (not start or proc.start == start)

        for target, name, fake in (
            (procs, "process_table", lambda: dict(self.table)),
            (procs, "pid_alive", fake_alive),
            (procs, "proc_info", lambda pid: self.table.get(pid)),
            (procs, "command_line", lambda pid: self.cmds.get(pid, "")),
            (power, "battery", lambda: self.battery),
            (power, "thermal_level", lambda: self.heat),
            (clock, "mono", lambda: self.now),
            (clock, "boot_id", lambda: self.boot),
            (clock, "asleep", lambda: self.asleep),
            (history, "wall", lambda: 1_900_000_000.0 + self.now),
        ):
            patch = mock.patch.object(target, name, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def spawn_agent(self, pid, name="claude", start="t0"):
        """Pretend agent process `pid` is the parent of the hook's shell (pid+1)."""
        self.table[pid] = Proc(1, f"/opt/{name}/bin/{name}", start)
        self.table[pid + 1] = Proc(pid, "/bin/zsh", "t0")
        return pid + 1

    def hook(self, agent, event, session, shell_pid, keeper=None, started=None, **payload):
        body = {"hook_event_name": event, "session_id": session, **payload}
        with mock.patch.object(os, "getppid", lambda: shell_pid):
            hooks.handle_hook(agent, body, keeper or self.keeper, started=started)

    def lease(self, agent, session):
        return json.loads(leases.lease_path(agent, session).read_text())

    def age_lease(self, agent, session, seconds):
        path = leases.lease_path(agent, session)
        body = json.loads(path.read_text())
        body["touched"] -= seconds
        path.write_text(json.dumps(body))
