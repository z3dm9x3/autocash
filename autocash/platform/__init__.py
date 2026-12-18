"""The platform layer (TZ-11, D-PLT-1): ONE interface, an implementation per OS chosen once by `sys.platform`.

The rest of the code never looks at the platform itself (no `sys.platform`, `os.name`, `msvcrt`, `fcntl`, `powershell`
outside this package): it calls

- `restart(stop, who)` - restart the process (/rac): Windows - a detached PowerShell runs the watchdog after the exit;
  Linux - the process ends with code 0 and systemd (`Restart=always`) starts it again;
- `data_dir()` / `set_data_dir(path)` - the folder of the data (`--data`): every file the process writes is under it;
- `notifier()` - signals to the service manager (READY / WATCHDOG / STOPPING): systemd on Linux, nothing on Windows;
- `lock_file(handle)` - the lock «one process» on an open file (sessions).
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import ModuleType
from typing import IO, Any

RAC_MARK = "rac.mark"  # written before a /rac restart: the next start says «Autocash перезапущен»
ROOT = Path(__file__).resolve().parents[2]

if sys.platform == "win32":
    from autocash.platform import PLT_windows as _impl
else:
    from autocash.platform import PLT_linux as _impl

IMPL: ModuleType = _impl
NAME: str = _impl.NAME
_data = ROOT / "data"


def set_data_dir(path: Path) -> None:
    """The folder `--data` of this run (cli/run.py, at start)."""
    global _data
    _data = Path(path).resolve()


def data_dir() -> Path:
    return _data


def restart(stop: asyncio.Event, who: str) -> None:
    """/rac: the mark for the next start, then the platform's way to start again; `stop` ends this process."""
    (data_dir() / RAC_MARK).write_text(who, encoding="utf-8")
    _impl.restart(ROOT)
    stop.set()


def spawn_detached(command: list[str], cwd: Path, log_path: Path) -> None:
    """Starts a process that lives on its own (it survives the restarts of this one); its output goes to `log_path`."""
    _impl.spawn_detached(command, cwd, log_path)


def notifier() -> Any:
    return _impl.notifier()


def lock_file(handle: IO[bytes]) -> bool:
    """An exclusive lock without waiting; False: another process holds it. Released when the file is closed."""
    return bool(_impl.lock_file(handle))
