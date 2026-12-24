"""Where agent-awake keeps its files. Everything lives in one directory."""

from __future__ import annotations

import contextlib
import os
from pathlib import Path


def home() -> Path:
    """AGENT_AWAKE_HOME, or ~/.local/share/agent-awake."""
    override = os.environ.get("AGENT_AWAKE_HOME")
    return Path(override) if override else Path.home() / ".local" / "share" / "agent-awake"


def ensure_home() -> Path:
    path = home()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def leases_dir() -> Path:
    return home() / "leases"


def ended_dir() -> Path:
    return home() / "ended"


def wake_watchdog() -> None:
    """It waits for files that come and go in this folder."""
    with contextlib.suppress(OSError):
        mark = leases_dir() / ".changed"
        mark.touch()
        mark.unlink()
