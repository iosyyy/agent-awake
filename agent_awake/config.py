"""User settings, in config.json. The menu bar app keeps its own (icon text, notifications, shortcuts) itself."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields

from . import paths

CHOICES = {
    "wait_minutes": (0, 5, 15, 30),
    "low_battery_percent": (5, 10, 20, 30, 50),
}


@dataclass
class Config:
    keep_display_on: bool = False  # also stop the display from idling off
    closed_lid: bool = False  # also stay awake with the lid shut, see docs/closed-lid.md
    enabled: bool = True  # off: agents and timers do not keep the Mac awake
    wait_minutes: int = 0  # stay awake this long after the last agent is done
    low_battery_percent: int = 10  # let the Mac sleep at this charge, unless it is on power
    only_while_charging: bool = False  # on battery, let the Mac sleep as if no agent worked


KEYS = tuple(field.name for field in fields(Config))


def _allowed(key: str, value) -> bool:
    if key in CHOICES:
        return type(value) is type(CHOICES[key][0]) and value in CHOICES[key]
    return isinstance(value, bool)


def load() -> Config:
    """Unreadable or unknown values fall back to the defaults: a hook must always be able to run."""
    try:
        raw = json.loads((paths.home() / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Config()
    if not isinstance(raw, dict):
        return Config()
    return Config(**{key: raw[key] for key in KEYS if key in raw and _allowed(key, raw[key])})


def save(config: Config) -> None:
    path = paths.ensure_home() / "config.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(config), indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def shown(value) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)


def parse(key: str, text: str) -> int | bool:
    """Turn command-line text into a setting value; ValueError explains what is allowed."""
    if key not in KEYS:
        raise ValueError(f"settings: {', '.join(KEYS)}")
    allowed = CHOICES.get(key, (True, False))
    for value in allowed:
        if shown(value) == text.lower():
            return value
    raise ValueError(f"{key} must be one of: {', '.join(shown(value) for value in allowed)}")
