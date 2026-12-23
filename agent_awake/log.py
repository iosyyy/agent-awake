"""Two bounded files: `log` (what the tool did) and `watch.err` (whatever the watchdog prints to stderr)."""

from __future__ import annotations

import os
import time

from . import paths

LOG_MAX_BYTES = 1_000_000


def log(message: str) -> None:
    path = paths.home() / "log"
    try:
        paths.ensure_home()
        if path.exists() and path.stat().st_size > LOG_MAX_BYTES:
            path.write_bytes(path.read_bytes()[-LOG_MAX_BYTES // 2 :])
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with path.open("a", encoding="utf-8") as f:
            f.write(f"{stamp} [{os.getpid()}] {message}\n")
    except OSError:
        pass


def bound_stderr(limit: int = LOG_MAX_BYTES) -> None:
    """Empty the watchdog's stderr file once it passes `limit`. launchd never rotates it, and system
    libraries may print to it. Only a regular file is touched, never a terminal or a pipe."""
    import fcntl
    import stat

    try:
        info = os.fstat(2)
        if not stat.S_ISREG(info.st_mode) or info.st_size <= limit:
            return
        # Without O_APPEND the next write would land at the old offset and leave a sparse file.
        fcntl.fcntl(2, fcntl.F_SETFL, fcntl.fcntl(2, fcntl.F_GETFL) | os.O_APPEND)
        os.ftruncate(2, 0)
        log(f"watchdog stderr passed {limit} bytes; emptied it")
    except OSError:
        pass
