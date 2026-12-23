"""Stay awake for a while because the user said so, whether or not an agent works.

The timer is a lease like any other, without a process and with a fixed end."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from . import clock, engine, leases, paths
from .log import log

AGENT, SESSION = "timer", "user"
LIMITS = "a timer runs for at least one minute and at most 24 hours"


def parse(text: str, now: datetime | None = None) -> int:
    """ "45m", "4h" or a time of day such as "17:30" (today, or tomorrow when that has passed), in seconds."""
    length = re.fullmatch(r"(\d{1,4})\s*(m|min|h)", text.strip().lower())
    if length:
        seconds = int(length[1]) * (3600 if length[2] == "h" else 60)
        if seconds < 60:
            raise ValueError(LIMITS)
    else:
        try:
            hour, minute = (int(part) for part in re.fullmatch(r"(\d{1,2}):(\d{2})", text.strip()).groups())
            now = now or datetime.now()
            end = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        except (AttributeError, ValueError):
            raise ValueError("give a length such as 45m or 4h, a time such as 17:30, or off") from None
        if end <= now:
            end += timedelta(days=1)
        seconds = round(end.timestamp() - now.timestamp())  # through timestamps, so a clock change counts
    if seconds > leases.TIMER_MAX_SECONDS:
        raise ValueError(LIMITS)
    return max(1, seconds)


def start(seconds: int) -> None:
    now = clock.mono()
    paths.leases_dir().mkdir(parents=True, exist_ok=True)
    path = leases.lease_path(AGENT, SESSION)
    boot = engine.State.load().boot
    lease = leases.Lease(path, AGENT, SESSION, None, None, None, boot, now, -1e18, until=now + seconds, length=seconds)
    with engine.leases_locked(5):
        leases.write_lease(lease, in_place=False)
    log(f"timer started ({seconds // 60} min)")


def stop() -> None:
    path = leases.lease_path(AGENT, SESSION)
    with engine.leases_locked(5):
        running = path.exists()
        path.unlink(missing_ok=True)
    if running:
        log("timer stopped by the user")
