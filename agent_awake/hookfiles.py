"""How our hooks are written into each agent's files, and taken out again. No file is written here: every
function turns the text of a file into its new text.

Other people's entries are never changed, moved or removed, and what cannot be read is refused, not repaired."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
from pathlib import Path

from . import paths, plugins
from .agents import AGENTS, FILES, FLAT, TOML, Agent

HOOK_TIMEOUT = 10
CODEX_SHORT = {"SessionEnd": 3, "Interrupt": 3}  # Codex allows these at most 3 seconds
CODEX_NO_MATCHER = {"UserPromptSubmit", "Stop", "Interrupt"}  # Codex ignores a matcher on these
# Any other copy of this tool: a manual setup, or an install under another AGENT_AWAKE_HOME.
OTHER_COPY = re.compile(r"agent[-_]awake\S*\s.*\bhook\s+--agent\b")
OWN_MARK = "agent-awake"  # every file of our own names us


class InstallError(Exception):
    """Something the user has to know about; nothing is left half done."""


def homes(agent: Agent) -> list[Path]:
    return [
        Path(os.environ[variable]) if variable and os.environ.get(variable) else Path(usual).expanduser()
        for variable, usual in agent.homes
    ]


def found(agent: Agent) -> bool:
    return any(home.is_dir() for home in homes(agent))


def hook_files(agent: Agent) -> list[Path]:
    """The files our hooks go into: in every directory of the agent that exists, else in its usual one."""
    places = [home for home in homes(agent) if home.is_dir()] or homes(agent)[:1]
    return [home / name for home in places for name in (agent.files or (agent.file,))]


def launcher() -> Path:
    return paths.home() / "bin" / "agent-awake"


# ----------------------------------------------------------------------- one handler


def hook_command(agent_id: str, event: str = "") -> str:
    """Claude Code and Codex name the event on stdin; for everyone else it is part of the command."""
    command = f"{shlex.quote(str(launcher()))} hook --agent {agent_id}"
    return command if agent_id in ("claude", "codex") or not event else f"{command} {event}"


def hook_entry(agent_id: str, event: str) -> dict:
    agent = AGENTS[agent_id]
    seconds = CODEX_SHORT.get(event, HOOK_TIMEOUT) if agent_id == "codex" else HOOK_TIMEOUT
    entry = {"type": "command", "command": hook_command(agent_id, event), agent.timeout_key: seconds * agent.unit}
    if agent_id == "cursor":
        del entry["type"]
    if agent_id == "claude" or (agent_id == "codex" and event != "SessionEnd"):
        entry["async"] = True  # the agent never waits for us; Codex always waits for SessionEnd and warns
    return entry


def is_ours(agent_id: str, handler: dict) -> bool:
    command = handler.get("command")
    base = hook_command(agent_id)
    return isinstance(command, str) and (command == base or command.startswith(base + " "))


def codex_event_key(event: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", event).lower()


def codex_hash(event: str, group: dict, handler: dict) -> str:
    """What Codex writes as trusted_hash when the user trusts this hook. A hook whose hash is another one now
    is skipped. From hook_hash() in codex-rs/hooks/src/engine/discovery.rs, the same in 0.179 and 0.180."""
    short = CODEX_SHORT.get(event)
    seconds = handler.get("timeout")
    seconds = max(1, seconds) if isinstance(seconds, int) else 1 if short else 600
    hook = {
        "type": "command",
        "command": handler.get("command"),
        "timeout": min(seconds, short) if short else seconds,
        "async": handler.get("async", False),
    }
    identity = {"event_name": codex_event_key(event), "hooks": [hook]}
    if group.get("matcher") is not None and event not in CODEX_NO_MATCHER:
        identity["matcher"] = group["matcher"]
    text = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


# ------------------------------------------------------------------- shared JSON files


def parse_json(path: Path, text: str | None) -> dict:
    if text is None or not text.strip():
        return {}
    try:
        document = json.loads(text)
    except ValueError as exc:
        raise InstallError(f"{path} is not valid JSON ({exc}); fix it first, nothing changed") from None
    if not isinstance(document, dict):
        raise InstallError(f"{path} does not hold a JSON object; nothing changed")
    return document


def dump_like(original: str | None, document: dict) -> str:
    """Same indent and final newline as the file had."""
    indent: int | str = 2
    match = re.search(r"^([ \t]+)\S", original or "", re.MULTILINE)
    if match:
        indent = "\t" if match.group(1)[0] == "\t" else len(match.group(1))
    end = "\n" if original is None or not original.strip() or original.endswith("\n") else ""
    return json.dumps(document, indent=indent, ensure_ascii=False) + end


def copy_of(document: dict) -> dict:
    return json.loads(json.dumps(document))


def events_in(agent: Agent, document: dict) -> dict | None:
    node: object = document
    for key in agent.container:
        node = node.get(key) if isinstance(node, dict) else None
    return node if isinstance(node, dict) else None


def handler_lists(agent: Agent, items: object):
    """Yield the lists that hold handlers: the event's own list, or the one inside each of its groups."""
    if not isinstance(items, list):
        return
    if agent.style == FLAT:
        yield items
        return
    for group in items:
        if isinstance(group, dict) and isinstance(group.get("hooks"), list):
            yield group["hooks"]


def handlers(agent: Agent, document: dict):
    for event, items in (events_in(agent, document) or {}).items():
        for handler_list in handler_lists(agent, items):
            for handler in handler_list:
                if isinstance(handler, dict):
                    yield event, handler


def _is_our_handler(agent: Agent, handler: object) -> bool:
    return isinstance(handler, dict) and is_ours(agent.id, handler)


def _take_out(agent: Agent, items: object) -> tuple[object, bool]:
    """One event's list without our handlers and without the groups that only held them."""
    ours = any(_is_our_handler(agent, h) for handler_list in handler_lists(agent, items) for h in handler_list)
    if not ours:
        return items, False
    if agent.style == FLAT:
        return [h for h in items if not _is_our_handler(agent, h)], True
    kept = []
    for group in items:
        hooks = group.get("hooks") if isinstance(group, dict) else None
        if isinstance(hooks, list) and any(_is_our_handler(agent, h) for h in hooks):
            left = [h for h in hooks if not _is_our_handler(agent, h)]
            if not left:
                continue
            group = {**group, "hooks": left}
        kept.append(group)
    return kept, True


def without_hooks(agent: Agent, document: dict, keep: tuple[str, ...] = (), keep_container: bool = False) -> dict:
    """The document minus our handlers, and minus what only held them. `keep` names events that were
    there, empty, before us; `keep_container` the same for the object that holds all events."""
    result = copy_of(document)
    events = events_in(agent, result)
    if events is None:
        return result
    removed = False
    for event in list(events):
        events[event], touched = _take_out(agent, events[event])
        removed = removed or touched
        if touched and not events[event] and event not in keep:
            del events[event]
    if removed and not events and not keep_container:
        parent = result
        for key in agent.container[:-1]:
            parent = parent[key]
        del parent[agent.container[-1]]
    return result


def _turn_on(agent: Agent, path: Path, document: dict) -> None:
    """Some agents run no hook at all until one switch is on. Turning it on would also start the hooks
    of others in that file, so that is left to the user."""
    node = document
    for key in agent.switch[:-1]:
        node = node.setdefault(key, {})
    name = agent.switch[-1]
    if node.get(name) is True:
        return
    if name in node or any(True for _ in handlers(agent, document)):
        raise InstallError(
            f'{agent.title} hooks are switched off ("{".".join(agent.switch)}" in {path}); nothing changed.\n'
            "Turning them on also starts the other hooks in that file, so please do that yourself first."
        )
    node[name] = True


def with_hooks(agent: Agent, path: Path, document: dict) -> dict:
    """The document plus our handlers, each at the end of its event. Those already there stay where they
    are: Codex remembers which hooks the user trusts by their position and content."""
    result = copy_of(document)
    node = result
    for depth, key in enumerate(agent.container, start=1):
        node = node.setdefault(key, {})
        if not isinstance(node, dict):
            raise InstallError(f'"{".".join(agent.container[:depth])}" in {path} is not an object; nothing changed')
    if agent.switch and not any(_is_our_handler(agent, h) for _, h in handlers(agent, document)):
        _turn_on(agent, path, result)
    events = node
    for event in [event for event in events if event not in agent.events]:  # from another version of ours
        events[event], touched = _take_out(agent, events[event])
        if touched and not events[event]:
            del events[event]
    for event in agent.events:
        items = events.setdefault(event, [])
        if not isinstance(items, list):
            raise InstallError(f"{'.'.join(agent.container)}.{event} in {path} is not a list; nothing changed")
        entry = hook_entry(agent.id, event)
        ours = [h for handler_list in handler_lists(agent, items) for h in handler_list if _is_our_handler(agent, h)]
        for handler in ours:
            handler.clear()
            handler.update(entry)
        if not ours:
            items.append(entry if agent.style == FLAT else {"hooks": [entry]})
    return {**{key: value for key, value in agent.defaults.items() if key not in result}, **result}


def other_copies(agent: Agent, document: dict) -> list[str]:
    commands = (handler.get("command") for _, handler in handlers(agent, document) if not is_ours(agent.id, handler))
    return sorted({command for command in commands if isinstance(command, str) and OTHER_COPY.search(command)})


def replace_other_copies(agent: Agent, document: dict) -> dict:
    """The document with the hooks of another copy turned into ours, each in the same place."""
    result = copy_of(document)
    others = other_copies(agent, document)
    for event, handler in handlers(agent, result):
        if handler.get("command") in others:
            handler["command"] = hook_command(agent.id, event)
    return result


# ------------------------------------------------------------------- shared TOML files


def _toml_parts(text: str) -> list[str]:
    """The text cut before every line that opens a table; joined again it is the same text."""
    return re.split(r"(?m)^(?=[ \t]*\[)", text)


def _toml_command(agent: Agent, part: str) -> str | None:
    """The command of a [[hooks]] table, as written; None for every other part."""
    if not re.match(rf"[ \t]*\[\[[ \t]*{re.escape(agent.table)}[ \t]*\]\]", part):
        return None
    match = re.search(r"""(?m)^[ \t]*command[ \t]*=[ \t]*("(?:[^"\\\n]|\\.)*"|'[^'\n]*')""", part)
    if match is None:
        return None
    quoted = match.group(1)
    if quoted[0] == "'":
        return quoted[1:-1]
    try:
        return json.loads(quoted)
    except ValueError:
        return None


def _toml_filter(agent: Agent, text: str, drop) -> str:
    kept = []
    for part in _toml_parts(text):
        command = _toml_command(agent, part)
        if command is None or not drop(command):
            kept.append(part)
        else:  # comments behind our table belong to whatever comes next
            after = re.search(r"(?m)^[ \t]*#(?:.|\n)*\Z", part)
            kept.append(after.group(0) if after else "")
    return "".join(kept)


def toml_without(agent: Agent, text: str) -> str:
    left = _toml_filter(agent, text, lambda command: is_ours(agent.id, {"command": command}))
    return left if left == text else (left.rstrip("\n") + "\n" if left.strip() else "")


def toml_other_copies(agent: Agent, text: str) -> list[str]:
    commands = {_toml_command(agent, part) for part in _toml_parts(text)} - {None}
    return sorted(c for c in commands if OTHER_COPY.search(c) and not is_ours(agent.id, {"command": c}))


def toml_with(agent: Agent, path: Path, text: str) -> str:
    root = agent.table.split(".")[0]
    inline = re.search(rf"(?m)^[ \t]*(?:{re.escape(root)}[ \t]*=|hooks[ \t]*=[ \t]*\[)", text)
    single = agent.table == root and re.search(rf"(?m)^[ \t]*\[[ \t]*{root}[ \t.\]]", text)
    if inline or single:
        raise InstallError(f'{path} already defines "{root}" in a way we cannot add to; nothing changed')
    if "." in agent.table:
        section = next((p for p in _toml_parts(text) if re.match(rf"[ \t]*\[[ \t]*{root}[ \t]*\]", p)), "")
        if re.search(r"(?m)^[ \t]*enabled[ \t]*=[ \t]*false", section):
            raise InstallError(f"{agent.title} hooks are switched off in {path}; turn them on first, nothing changed")
    text = _toml_filter(agent, text, lambda command: is_ours(agent.id, {"command": command}))
    tables = [
        f"[[{agent.table}]]\n"
        f'event = "{event}"\n'
        f"command = {json.dumps(hook_command(agent.id, event), ensure_ascii=False)}\n"
        f"{agent.timeout_key} = {HOOK_TIMEOUT}\n"
        for event in agent.events
    ]
    before = text.rstrip("\n") + "\n\n" if text.strip() else ""
    return before + "\n".join(tables)


# --------------------------------------------------------------------- all of them


def _own_file(agent: Agent, path: Path) -> str:
    """Which of the agent's files this is, relative to its home."""
    return next(name for name in agent.files if str(path).endswith("/" + name))


def commands_of_other_copies(agent: Agent, path: Path, text: str | None) -> list[str]:
    if text is None or agent.style == FILES:
        return []
    if agent.style == TOML:
        return toml_other_copies(agent, text)
    return other_copies(agent, parse_json(path, text))


def installed_text(agent: Agent, path: Path, text: str | None) -> str:
    """The file with our hooks in it, also in place of those of another copy."""
    if agent.style == FILES:
        if text is not None and text.strip() and OWN_MARK not in text:
            raise InstallError(f"{path} is not from agent-awake; nothing changed")
        return plugins.render(agent, _own_file(agent, path), str(path.parent))
    if agent.style == TOML:
        others = toml_other_copies(agent, text or "")
        return toml_with(agent, path, _toml_filter(agent, text or "", lambda command: command in others))
    document = parse_json(path, text)
    updated = with_hooks(agent, path, replace_other_copies(agent, document))
    return text if text is not None and updated == document else dump_like(text, updated)


def removed_text(
    agent: Agent, path: Path, text: str, created: bool, empty_events: tuple[str, ...], had_container: bool
) -> str | None:
    """The file without our hooks; None when nothing is left of it and we made it."""
    if agent.style == FILES:
        return None if OWN_MARK in text else text
    if agent.style == TOML:
        left = toml_without(agent, text)
        return None if created and not left.strip() else left
    document = parse_json(path, text)
    updated = without_hooks(agent, document, empty_events, had_container)
    if updated == document:
        return text
    return None if created and updated in ({}, agent.defaults) else dump_like(text, updated)


def has_our_hooks(agent: Agent, path: Path, text: str | None) -> bool:
    if text is None:
        return False
    if agent.style == FILES:
        return OWN_MARK in text
    if agent.style == TOML:
        return toml_without(agent, text) != text
    return any(is_ours(agent.id, handler) for _, handler in handlers(agent, parse_json(path, text)))
