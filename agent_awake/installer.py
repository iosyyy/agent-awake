"""install / uninstall: copy the program, add the hooks, start the watchdog, and undo all of it.

Rules: other people's hook entries are never changed, reordered or removed; every file is backed up
before it is changed; a file that is not valid JSON is refused, not repaired; if a step fails, the
steps before it are undone."""

from __future__ import annotations

import contextlib
import difflib
import hashlib
import json
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Callable

from . import __version__, clock, closed_lid, config, core, engine, hookfiles, leases, lid_guard, paths, procs
from .agents import AGENTS, FILES, FLAT, GROUPS, Agent
from .hookfiles import InstallError, launcher

LABEL = "agent-awake.watchdog"
MIN_PYTHON = (3, 9)
OWN_FILES = (
    "config.json",
    "state.json",
    "session.json",
    "builtin.json",  # its name in the first versions
    "lid.json",
    "lid-request",
    "history.json",
    "codex.json",
    "install.json",
    "lock",
    "leases.lock",
    "log",
    "watch.err",
)
STATE_DIRS = ("leases", "ended")

# ---------------------------------------------------------------------------- files


@dataclass
class Change:
    """One planned edit of an agent's file. before / after None = the file does not exist."""

    path: Path
    before: str | None
    after: str | None
    agent: str = ""
    replaced: bool = False  # took the place of another copy: uninstall must not bring that one back

    @property
    def keep_backup(self) -> bool:
        return AGENTS[self.agent].style != FILES  # a file that is all ours holds nothing to lose

    def diff(self) -> str:
        old, new = (self.before or "").splitlines(True), (self.after or "").splitlines(True)
        return "".join(difflib.unified_diff(old, new, str(self.path), str(self.path)))


def read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8")  # unlike Path.read_text, keeps CRLF line ends


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_file(path: Path) -> str | None:
    """None when there is no such file."""
    try:
        return read_text(path)
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise InstallError(f"cannot read {path}: {exc}; nothing changed") from None


def write_change(change: Change, keep_backup: bool = True) -> Path | None:
    """Back up, then replace atomically (through a symlink, keeping the mode). Returns the backup."""
    target = Path(os.path.realpath(change.path))
    current = read_text(target) if target.exists() else None
    if current != change.before:
        raise InstallError(f"{change.path} changed while we were working; run the command again")
    backup = None
    if current is not None and keep_backup:
        backup = free_name(target.with_name(f"{target.name}.agent-awake-backup-{time.strftime('%Y%m%d-%H%M%S')}"))
        shutil.copy2(target, backup)
    if change.after is None:
        target.unlink(missing_ok=True)
        return backup
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.agent-awake-{os.getpid()}.tmp")
    try:
        tmp.write_bytes(change.after.encode("utf-8"))
        if current is not None:
            shutil.copymode(target, tmp)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return backup


def free_name(path: Path) -> Path:
    candidate, n = path, 1
    while candidate.exists():
        candidate, n = path.with_name(f"{path.name}-{n}"), n + 1
    return candidate


# --------------------------------------------------------------------------- launchd


def plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def plist_bytes() -> bytes:
    return plistlib.dumps(
        {
            "Label": LABEL,
            "ProgramArguments": [str(launcher()), "watch"],
            "RunAtLoad": True,
            "KeepAlive": True,
            "ThrottleInterval": 10,
            "ProcessType": "Background",
            "StandardErrorPath": str(paths.home() / "watch.err"),
        }
    )


def launchctl(*args: str) -> subprocess.CompletedProcess:
    return procs.run(["/bin/launchctl", *args], timeout=20)


def launchd_loaded() -> bool:
    return launchctl("print", f"gui/{os.getuid()}/{LABEL}").returncode == 0


def stop_watchdog() -> None:
    if not launchd_loaded():
        return
    launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
    for _ in range(50):  # bootout returns before the job is really gone
        if not launchd_loaded():
            return
        time.sleep(0.1)
    raise InstallError("launchd did not stop the old watchdog; try again")


def start_watchdog() -> None:
    out = launchctl("bootstrap", f"gui/{os.getuid()}", str(plist_path()))
    if out.returncode != 0:
        raise InstallError(f"launchd refused the watchdog: {out.stderr.strip() or out.returncode}")


# --------------------------------------------------------------------------- program


def stable_python() -> str:
    """A Python path that survives upgrades: /opt/homebrew/bin/python3 rather than .../3.13.2/bin/python3.13."""
    for candidate in ("/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"):
        if not os.access(candidate, os.X_OK):
            continue
        try:
            out = procs.run([candidate, "-I", "-c", "import sys; print(*sys.version_info[:2])"], timeout=10)
            version = tuple(int(part) for part in out.stdout.split())
        except (OSError, ValueError, subprocess.TimeoutExpired):
            continue
        if out.returncode == 0 and version >= MIN_PYTHON:
            return candidate
    return sys.executable


def launcher_text(python: str) -> str:
    return (
        "#!/bin/sh\n"
        "# Written by `agent-awake install`. -I -S: ignore the user's Python settings, start fast.\n"
        f"export AGENT_AWAKE_HOME={shlex.quote(str(paths.home()))}\n"
        f'exec {shlex.quote(python)} -I -S {shlex.quote(str(paths.home() / "app" / "agent_awake"))} "$@"\n'
    )


def program_dir() -> Path:
    return paths.home() / "app" / "agent_awake"


def _spare(name: str) -> Path:
    return program_dir().with_name(f"agent_awake.{name}")


def copy_program() -> None:
    """The previous program stays next to the new one until drop_old_program()."""
    source, target = Path(__file__).resolve().parent, program_dir()
    shutil.rmtree(_spare("old"), ignore_errors=True)
    if source != target.resolve():
        shutil.rmtree(_spare("new"), ignore_errors=True)
        shutil.copytree(source, _spare("new"), ignore=shutil.ignore_patterns("__pycache__"))
        if target.exists():
            os.replace(target, _spare("old"))
        os.replace(_spare("new"), target)
    launcher().parent.mkdir(parents=True, exist_ok=True)
    tmp = launcher().with_suffix(".tmp")
    tmp.write_text(launcher_text(stable_python()), encoding="utf-8")
    tmp.chmod(0o755)
    os.replace(tmp, launcher())


def restore_program() -> None:
    if _spare("old").exists():
        shutil.rmtree(program_dir(), ignore_errors=True)
        os.replace(_spare("old"), program_dir())


def drop_old_program() -> None:
    shutil.rmtree(_spare("old"), ignore_errors=True)


# -------------------------------------------------------------------------- manifest


@dataclass
class Edited:
    """What install did to one hook file, so uninstall can put back exactly what was there."""

    agent: str
    created: bool = False  # the file did not exist
    before_sha: str = ""
    after_sha: str = ""  # "" once the user edited the file: then only our entries are taken out
    backup: str = ""
    empty_events: list = field(default_factory=list)
    had_hooks: bool = False


def load_manifest() -> dict[str, Edited] | None:
    """Hook file -> Edited. None = agent-awake is not installed in this directory."""
    try:
        raw = json.loads((paths.home() / "install.json").read_text(encoding="utf-8"))
        return {path: Edited(**entry) for path, entry in raw["files"].items() if entry["agent"] in AGENTS}
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        name = paths.home() / "install.json"
        raise InstallError(f"{name} is damaged ({exc!r}); nothing changed.\nDelete that file to go on.") from None


def record_edit(previous: Edited | None, change: Change, backup: Path | None) -> Edited:
    after = "" if change.replaced else sha(change.after or "")
    if previous is not None and change.before is not None:
        untouched = sha(change.before) == previous.after_sha
        previous.after_sha = after if untouched else ""
        return previous
    if change.before is None:
        return Edited(change.agent, created=True, after_sha=after)
    agent, events = AGENTS[change.agent], None
    if agent.style in (GROUPS, FLAT):
        events = hookfiles.events_in(agent, hookfiles.parse_json(change.path, change.before))
    return Edited(
        change.agent,
        before_sha=sha(change.before),
        after_sha=after,
        backup=str(backup or ""),
        empty_events=[event for event, items in (events or {}).items() if items == []],
        had_hooks=events is not None,
    )


def check_home() -> bool:
    """True when this will be the first install here. Refuses a directory with anything else in it:
    uninstall deletes what we put there, so it must be ours alone."""
    if load_manifest() is not None:
        return False
    home = paths.home()
    if home.exists() and not home.is_dir():
        raise InstallError(f"{home} is not a directory; nothing changed")
    names = {path.name for path in home.iterdir()} if home.is_dir() else set()
    foreign = sorted(name for name in names if name not in (*OWN_FILES, *STATE_DIRS))
    if foreign:
        raise InstallError(
            f"{home} already holds other files ({', '.join(foreign[:3])}); nothing changed.\n"
            "Set AGENT_AWAKE_HOME to a directory that is only for agent-awake."
        )
    return True


# -------------------------------------------------------------------------- commands


def found_agents() -> list[str]:
    return [agent.id for agent in AGENTS.values() if hookfiles.found(agent)]


def has_hooks(agent: Agent) -> bool:
    try:
        return any(hookfiles.has_our_hooks(agent, path, read_file(path)) for path in hookfiles.hook_files(agent))
    except InstallError:
        return False


def other_copy(agent: Agent) -> bool:
    try:
        return any(
            hookfiles.commands_of_other_copies(agent, path, read_file(path)) for path in hookfiles.hook_files(agent)
        )
    except InstallError:
        return False


def unreadable(agent: Agent) -> bool:
    """Is there an error in the settings file, so that hooks can be neither found nor added?"""
    try:
        for path in hookfiles.hook_files(agent):
            hookfiles.has_our_hooks(agent, path, read_file(path))
    except InstallError:
        return True
    return False


def codex_waiting() -> bool:
    """Has the user still to tell Codex to trust one of our hooks as it is now? Codex skips it until then.

    Codex notes its answer in config.toml under the place of the hook, with a hash of its content. How it
    computes that hash is its own business and may change. So when none of ours fits, but a Codex that was
    started after the hooks last changed does run them, that is what counts."""
    codex = AGENTS["codex"]
    path = hookfiles.hook_files(codex)[0]
    try:
        events = hookfiles.events_in(codex, hookfiles.parse_json(path, read_file(path))) or {}
        config_text = read_file(path.with_name("config.toml")) or ""
    except InstallError:
        return False
    section = re.compile(r'(?m)^\[hooks\.state\."(.+)"\][ \t]*\n((?:(?![ \t]*\[).*\n?)*)')
    answers = dict(section.findall(config_text))
    fits = []
    for event, groups in events.items():
        for i, group in enumerate(groups if isinstance(groups, list) else ()):
            handlers = group.get("hooks") if isinstance(group, dict) else None
            for j, handler in enumerate(handlers if isinstance(handlers, list) else ()):
                if isinstance(handler, dict) and hookfiles.is_ours("codex", handler):
                    answer = answers.get(f"{path}:{hookfiles.codex_event_key(event)}:{i}:{j}")
                    if answer is None:
                        return True
                    fits.append(f'"{hookfiles.codex_hash(event, group, handler)}"' in answer)
    if all(fits):
        return False
    return any(fits) or leases.codex_started() < path.stat().st_mtime


def waiting(agent: Agent) -> bool:
    """Is there a step left that only the user can do before the agent runs our hooks?"""
    if not agent.step or not has_hooks(agent):
        return False
    if agent.id == "codex":
        return codex_waiting()
    pattern, text = agent.step_done
    for home in hookfiles.homes(agent):
        for path in home.glob(pattern):
            with contextlib.suppress(OSError, UnicodeDecodeError):
                if text in read_text(path):
                    return False
    return True


def describe_agents() -> list[dict]:
    """What a setup window needs to know about every agent."""
    return [
        {
            "id": agent.id,
            "title": agent.title,
            "found": hookfiles.found(agent),
            "installed": has_hooks(agent),
            "other_copy": other_copy(agent),
            "waiting": waiting(agent),
            "unreadable": unreadable(agent),
            "file": str(hookfiles.hook_files(agent)[0]),
            "step": agent.step,
            "step_command": agent.step_command,
            "tried": agent.tried,
        }
        for agent in AGENTS.values()
    ]


def plan_hooks(agents: list[str], replace_others: bool = False) -> list[Change]:
    changes = []
    for agent in (AGENTS[name] for name in agents):
        for path in hookfiles.hook_files(agent):
            before = read_file(path)
            copies = hookfiles.commands_of_other_copies(agent, path, before)
            if copies and not replace_others:
                raise InstallError(
                    f"{path} already runs another copy of agent-awake:\n    "
                    + "\n    ".join(copies)
                    + "\nTwo copies would work against each other. Nothing changed.\n"
                    "To let this copy take their place, add --replace-other-copy."
                )
            after = hookfiles.installed_text(agent, path, before)
            if after != before:
                changes.append(Change(path, before, after, agent.id, replaced=bool(copies)))
    return changes


def install(agents: list[str], dry_run: bool, replace_others: bool = False) -> int:
    if sys.platform != "darwin":
        raise InstallError("agent-awake works on macOS only")
    agents = agents or found_agents()
    if not agents:
        raise InstallError("found no agent; name one with --agent, for example --agent claude")
    changes = plan_hooks(agents, replace_others)
    fresh_home = check_home()
    if dry_run:
        print(f"would copy the program to {paths.home()}")
        print(f"would start the launchd job {LABEL} ({plist_path()})")
        for change in changes:
            print(change.diff())
        print("dry run: nothing was changed")
        return 0

    undo: list[Callable[[], object]] = []
    manifest = load_manifest() or {}
    old_files = {
        path: path.read_bytes() if path.exists() else None
        for path in (launcher(), paths.home() / "config.json", paths.home() / "install.json")
    }
    old_plist = plist_path().read_bytes() if plist_path().exists() else None
    try:
        paths.ensure_home()
        if fresh_home:
            undo.append(remove_own_files)
        else:
            undo.append(lambda: _restore_files(old_files))
            undo.append(restore_program)
        copy_program()
        config.save(config.load())
        for change in changes:
            backup = write_change(change, change.keep_backup)
            undo.append(lambda c=change: write_change(Change(c.path, c.after, c.before), keep_backup=False))
            manifest[str(change.path)] = record_edit(manifest.get(str(change.path)), change, backup)
            print(f"added hooks to {change.path}" + (f" (backup: {backup.name})" if backup else ""))
        save_manifest(manifest)
        stop_watchdog()
        undo.append(lambda: _restore_plist(old_plist))
        plist_path().parent.mkdir(parents=True, exist_ok=True)
        plist_path().write_bytes(plist_bytes())
        start_watchdog()
    except (InstallError, OSError, subprocess.TimeoutExpired, engine.LockBusy) as exc:
        failed = []
        for step in reversed(undo):
            try:
                step()
            except (InstallError, OSError, subprocess.TimeoutExpired) as problem:
                failed.append(str(problem) or type(problem).__name__)
        result = "Everything is back to what it was."
        if failed:
            result = "Not everything could be undone:\n    " + "\n    ".join(failed)
        raise InstallError(f"{str(exc) or type(exc).__name__}\n{result}") from None
    drop_old_program()

    if not config.load().closed_lid:
        print("This covers idle sleep. With the lid closed and no external display the Mac still sleeps;")
        print("to change that, run: agent-awake config closed_lid true")
    for agent in (AGENTS[name] for name in agents):
        if waiting(agent):
            print(f"one step left: {agent.step} {agent.step_command}".rstrip())
    print(f"done. The command is {launcher()}")
    return 0


def _restore_files(old: dict[Path, bytes | None]) -> None:
    for path, content in old.items():
        if content is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(content)


def _restore_plist(old: bytes | None) -> None:
    stop_watchdog()
    if old is None:
        plist_path().unlink(missing_ok=True)
        return
    plist_path().write_bytes(old)
    start_watchdog()


def remove_own_files() -> None:
    """Only what we create, and only after an install into this directory (see check_home). A directory
    goes only when nothing else is in it."""
    home = paths.home()
    for path in (program_dir(), _spare("old"), _spare("new")):
        shutil.rmtree(path, ignore_errors=True)
    launcher().unlink(missing_ok=True)
    for name in STATE_DIRS:
        for path in [*(home / name).glob("*.json"), *(home / name).glob("*.tmp")]:
            path.unlink(missing_ok=True)
    for name in OWN_FILES:
        (home / name).unlink(missing_ok=True)
    for path in (*(home / name for name in ("app", "bin", *STATE_DIRS)), home):
        with contextlib.suppress(OSError):
            path.rmdir()


def plan_removal(path: Path, agent: Agent, entry: Edited | None) -> Change | None:
    before = read_file(path)
    if before is None or (entry is None and "agent" not in before):  # nothing of ours: need not be readable
        return None
    if entry is not None and sha(before) == entry.after_sha:  # untouched since install: put the original back
        if entry.created:
            return Change(path, before, None, agent.id)
        with contextlib.suppress(OSError, UnicodeDecodeError):
            original = read_text(Path(entry.backup)) if entry.backup else ""
            if entry.before_sha and sha(original) == entry.before_sha:
                return Change(path, before, original, agent.id)
    entry = entry or Edited(agent.id)
    after = hookfiles.removed_text(agent, path, before, entry.created, tuple(entry.empty_events), entry.had_hooks)
    return None if after == before else Change(path, before, after, agent.id)


def drop_own_directory(change: Change) -> None:
    """The directory made for a plugin goes with its last file."""
    directory = change.path.parent
    if change.after is None and directory.name == hookfiles.OWN_MARK:
        shutil.rmtree(directory / "__pycache__", ignore_errors=True)
        with contextlib.suppress(OSError):
            directory.rmdir()


def save_manifest(manifest: dict[str, Edited]) -> None:
    body = {"version": __version__, "files": {path: asdict(entry) for path, entry in manifest.items()}}
    (paths.home() / "install.json").write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")


def remove_changes(changes: list[Change]) -> None:
    for change in changes:
        backup = write_change(change, change.keep_backup)
        drop_own_directory(change)
        print(f"removed our hooks from {change.path}" + (f" (backup: {backup.name})" if backup else ""))


def uninstall_agents(names: list[str], dry_run: bool) -> int:
    """Take the hooks out of these agents only; everything else stays."""
    manifest = load_manifest() or {}
    files = {str(path): AGENTS[name] for name in names for path in hookfiles.hook_files(AGENTS[name])}
    files.update({path: AGENTS[entry.agent] for path, entry in manifest.items() if entry.agent in names})
    planned = [plan_removal(Path(path), agent, manifest.get(path)) for path, agent in files.items()]
    changes = [change for change in planned if change is not None]
    if dry_run:
        for change in changes:
            print(change.diff())
        print("dry run: nothing was changed")
        return 0
    remove_changes(changes)
    if manifest:
        save_manifest({path: entry for path, entry in manifest.items() if entry.agent not in names})
    return 0


def uninstall(dry_run: bool) -> int:
    manifest = load_manifest()
    agents = {str(path): agent for agent in AGENTS.values() for path in hookfiles.hook_files(agent)}
    entries: dict[str, Edited | None] = dict.fromkeys(agents)
    for name, entry in (manifest or {}).items():  # also files that CLAUDE_CONFIG_DIR pointed to back then
        entries[name], agents[name] = entry, AGENTS[entry.agent]
    planned = [plan_removal(Path(name), agents[name], entry) for name, entry in entries.items()]
    changes = [change for change in planned if change is not None]
    if dry_run:
        for change in changes:
            print(change.diff())
        print(f"would stop the launchd job {LABEL} and remove {paths.home()}")
        if lid_guard.ours():
            print("would remove the lid guard, which needs an administrator's password")
        print("dry run: nothing was changed")
        return 0
    remove_changes(changes)
    stop_watchdog()
    plist_path().unlink(missing_ok=True)
    if manifest is not None:
        config.save(replace(config.load(), closed_lid=False))  # a hook that still runs must not turn it on again
        try:
            if not engine.end_session(core.current(), for_good=True):
                print("the running session could not be ended; it ends by itself within 60 minutes")
        except engine.LockBusy:
            print("the running session could not be ended; it ends by itself within 60 minutes")
        if not closed_lid.turn_off(clock.boot_id(), even_docked=True):  # also when the lock was taken
            print("macOS did not turn the closed-lid switch off; restart the Mac to clear it")
        try:
            if lid_guard.ours():
                lid_guard.remove()
        except lid_guard.GuardError as exc:
            print(f"the lid guard is still there, but does nothing any more ({exc}); to remove it, run:")
            print(f"  sudo launchctl bootout system/{lid_guard.LABEL}")
            print(f"  sudo rm -f {lid_guard.SCRIPT} {lid_guard.PLIST} {lid_guard.MARK}")
            print("  sudo pmset -a disablesleep 0")
        remove_own_files()
    elif paths.home().is_dir():
        print(f"{paths.home()} holds no installation; left alone")
    print("agent-awake is removed")
    return 0
