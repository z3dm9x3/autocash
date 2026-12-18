"""The platform layer on Windows (TZ-11, D-PLT-1): the machine of development and work, the watchdog task."""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from typing import IO, Any

log = logging.getLogger(__name__)
NAME = "windows"


def restart_command(root: Path) -> list[str]:
    """A detached PowerShell waits for this process (and its venv launcher) to end and runs the watchdog script."""
    watch = root / "deploy" / "windows" / "autocash-watch.ps1"
    script = f"Wait-Process -Id {os.getpid()},{os.getppid()} -Timeout 120 -ErrorAction SilentlyContinue; & '{watch}'"
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
            "-Command", script]


def restart(root: Path) -> None:
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(restart_command(root), cwd=root, creationflags=flags, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    log.warning("/rac: the watchdog starts Autocash after the exit")


def spawn_detached(command: list[str], cwd: Path, log_path: Path) -> None:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    with log_path.open("ab") as out:
        subprocess.Popen(command, cwd=cwd, creationflags=flags, stdin=subprocess.DEVNULL, stdout=out, stderr=out)


class _NoNotifier:
    """No service manager on Windows: every signal is a no-op (the watchdog task checks the process)."""

    interval_s: float | None = None
    enabled = False

    def __init__(self) -> None:
        self.sent: list[str] = []

    def notify(self, message: str) -> None:
        self.sent.append(message)

    def ready(self, status: str = "") -> None:
        self.notify("READY=1")

    def stopping(self) -> None:
        self.notify("STOPPING=1")

    async def heartbeat(self, interval_s: float | None = None) -> None:
        return None

    def close(self) -> None:
        return None


def notifier() -> Any:
    return _NoNotifier()


def lock_file(handle: IO[bytes]) -> bool:
    import msvcrt

    try:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        return False
    return True
