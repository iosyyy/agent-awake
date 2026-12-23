"""What keeps the Mac awake: at most one *session*, held by a small program of our own (hold.py).

A session has a fixed length and ends by itself, even if agent-awake is killed, uninstalled or crashes.
Everything else in the project only decides when there should be one."""

from __future__ import annotations

import json
import os
import select
import signal
import sys
import time
from pathlib import Path

from . import clock, config, paths, procs
from .log import log

NO_SESSION = 0  # remaining() returns this or the seconds left
ANSWER_SECONDS = 10  # how long the holder may take to start on a busy Mac
HOLDER = Path(__file__).with_name("hold.py")
_CHILDREN: set[int] = set()  # started by this very process (the watchdog) and not collected yet


class Keeper:
    def __init__(self, keep_display_on: bool = False, closed_lid: bool = False) -> None:
        self.keep_display_on = keep_display_on
        self.closed_lid = closed_lid  # the engine also has to set the kernel's closed-lid switch
        self.problem = ""  # why the last start() failed

    def command(self, seconds: int) -> list[str]:
        display = ["display"] if self.keep_display_on else []
        return [sys.executable or "/usr/bin/python3", "-I", "-S", "-B", str(HOLDER), str(seconds), *display]

    # The running holder is remembered in a file, because hooks are short-lived processes.

    def _file(self):
        return paths.home() / "session.json"

    def _load(self) -> dict | None:
        """The recorded holder, only while it is still that very process."""
        _reap_children()
        try:
            record = json.loads(self._file().read_text(encoding="utf-8"))
            pid = procs.valid_pid(record["pid"])
            float(record["expires_at"])
        except (OSError, ValueError, KeyError, TypeError):
            return None
        if pid is None:
            return None
        boot = clock.boot_id()
        if boot and record.get("boot") and record["boot"] != boot:
            return None
        # When ps cannot answer: "the pid exists" is better than forgetting a session that runs.
        ours = procs.runs(pid, str(HOLDER))
        return record if ours or (ours is None and procs.pid_alive(pid, None, None, None)) else None

    def remaining(self) -> int:
        """Seconds left in the running session, or NO_SESSION."""
        record = self._load()
        if record is None:
            return NO_SESSION
        left = int(record["expires_at"] - clock.mono())
        return left if left > 0 else NO_SESSION

    def start(self, minutes: int) -> bool:
        """Start a session, replacing the running one. True only once macOS has agreed to it."""
        self.problem = ""
        previous = self._load()
        seconds = minutes * 60
        command = self.command(seconds)
        expires_at = clock.mono() + seconds
        listen, answer = os.pipe()
        try:
            files = [
                (os.POSIX_SPAWN_OPEN, 0, os.devnull, os.O_RDONLY, 0),
                (os.POSIX_SPAWN_DUP2, answer, 1),
                (os.POSIX_SPAWN_OPEN, 2, os.devnull, os.O_WRONLY, 0),
            ]
            # Its own process group, so neither a hook timeout nor launchd takes it down with us.
            pid = os.posix_spawn(command[0], command, {}, file_actions=files, setpgroup=0)
        except OSError as exc:
            os.close(listen)
            return self._failed(f"could not start {command[0]}: {exc}")
        finally:
            os.close(answer)
        _CHILDREN.add(pid)
        said = _hear(listen)
        if said != "ok":
            _stop(pid)
            return self._failed(said or "the program that keeps the Mac awake did not answer")
        # At once: if this hook is killed before the record is there, nobody can end that session early.
        record = {"pid": pid, "boot": clock.boot_id(), "expires_at": expires_at}
        tmp = self._file().with_suffix(".tmp")
        try:
            paths.ensure_home()
            tmp.write_text(json.dumps(record), encoding="utf-8")
            os.replace(tmp, self._file())
        except OSError as exc:
            _stop(pid)  # never leave one running that we could not end later
            return self._failed(f"could not record the session: {exc}")
        if previous is not None:
            self._stop_recorded(previous["pid"])  # only now: a renewal must not leave a gap
        return True

    def _failed(self, problem: str) -> bool:
        self.problem = problem
        log(f"could not start a session: {problem}")
        return False

    def end(self) -> bool:
        """False = could not; the caller tries again later."""
        record = self._load()
        if record is not None and not self._stop_recorded(record["pid"]):
            return False
        self._file().unlink(missing_ok=True)
        return True

    def _stop_recorded(self, pid: int) -> bool:
        """Never signal a process we are not sure about; if in doubt it ends by itself in time."""
        ours = procs.runs(pid, str(HOLDER))
        if ours is None:
            log(f"cannot confirm pid {pid} is ours; not stopping it now")
            return False
        return _stop(pid) if ours else True


def current() -> Keeper:
    """With the user's settings."""
    settings = config.load()
    return Keeper(settings.keep_display_on, settings.closed_lid)


def _hear(listen: int) -> str:
    """The first line the holder says; nothing when it dies or takes too long."""
    try:
        ready, _, _ = select.select([listen], [], [], ANSWER_SECONDS)
        return os.read(listen, 200).decode("utf-8", "replace").strip() if ready else ""
    finally:
        os.close(listen)


def _reap(pid: int) -> None:
    """Collect an exited child of ours, or it would look alive as a zombie."""
    try:
        if os.waitpid(pid, os.WNOHANG)[0] == pid:
            _CHILDREN.discard(pid)
    except OSError:
        _CHILDREN.discard(pid)  # not our child, or collected before


def _reap_children() -> None:
    """Also those a hook stopped: only their parent can collect them."""
    for pid in list(_CHILDREN):
        _reap(pid)


def _stop(pid: int) -> bool:
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    for _ in range(20):
        _reap(pid)
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        time.sleep(0.01)
    return True  # the signal was delivered; it is on its way out
