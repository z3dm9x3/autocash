"""The platform layer on Linux (TZ-11, D-PLT-1): a systemd service (`deploy/systemd/autocash.service`).

systemd integration: READY=1 and a watchdog heartbeat from the main event loop (NFT-16). The heartbeat is sent by a
task of the main loop, so a hung loop stops it and systemd restarts the process (`WatchdogSec`). Without NOTIFY_SOCKET
(tests, a manual run) every call is a no-op. /rac: the process ends with code 0, `Restart=always` starts it again.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import socket
import subprocess
import sys
from pathlib import Path
from typing import IO, Any

log = logging.getLogger(__name__)
NAME = "linux"



class SystemdNotifier:
    def __init__(self) -> None:
        self._addr = os.environ.get("NOTIFY_SOCKET", "")
        self._sock: socket.socket | None = None
        usec = os.environ.get("WATCHDOG_USEC", "")
        pid = os.environ.get("WATCHDOG_PID", "")
        self.interval_s: float | None = None
        if usec.isdigit() and (not pid or pid == str(os.getpid())):
            self.interval_s = int(usec) / 1_000_000 / 2  # ping twice per WatchdogSec
        self.sent: list[str] = []  # for tests

    @property
    def enabled(self) -> bool:
        return bool(self._addr) and hasattr(socket, "AF_UNIX")

    def notify(self, message: str) -> None:
        self.sent.append(message)
        if not self.enabled:
            return
        try:
            if self._sock is None:
                self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)  # type: ignore[attr-defined,unused-ignore]
            addr = self._addr
            if addr.startswith("@"):
                addr = "\0" + addr[1:]  # abstract namespace
            self._sock.sendto(message.encode(), addr)
        except OSError:
            log.exception("sd_notify failed")

    def ready(self, status: str = "") -> None:
        self.notify("READY=1" + (f"\nSTATUS={status}" if status else ""))

    def stopping(self) -> None:
        self.notify("STOPPING=1")

    async def heartbeat(self, interval_s: float | None = None) -> None:
        """Runs in the main loop for the whole life of the process."""
        period = interval_s or self.interval_s
        if period is None:
            return
        while True:
            self.notify("WATCHDOG=1")
            await asyncio.sleep(period)

    def close(self) -> None:
        if self._sock is not None:
            with contextlib.suppress(OSError):
                self._sock.close()
            self._sock = None


def restart(root: Path) -> None:
    log.warning("/rac: the process ends, systemd (Restart=always) starts it again")


def spawn_detached(command: list[str], cwd: Path, log_path: Path) -> None:
    with log_path.open("ab") as out:
        subprocess.Popen(command, cwd=cwd, start_new_session=True, stdin=subprocess.DEVNULL, stdout=out, stderr=out)


def notifier() -> Any:
    return SystemdNotifier()


def lock_file(handle: IO[bytes]) -> bool:
    if sys.platform == "win32":  # never: this module is chosen on Linux only (also tells mypy on Windows)
        return False
    import fcntl

    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True
