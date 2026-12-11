"""TZ-11 A-7: the platform layer - restart, the lock of a file, the paths under --data (D-PLT-1)."""

from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path

import pytest

from autocash import platform
from autocash.platform import PLT_linux, PLT_windows


def test_only_the_platform_package_looks_at_the_platform() -> None:
    root = Path(platform.__file__).resolve().parents[1]
    bad = []
    for path in root.rglob("*.py"):
        if "platform" in path.parts or "_tests" in str(path):
            continue
        text = path.read_text(encoding="utf-8")
        for word in ("sys.platform", "os.name ==", "import msvcrt", "import fcntl", "powershell"):
            if word in text:
                bad.append(f"{path.relative_to(root)}: {word}")
    assert bad == []


async def test_restart_writes_the_mark_and_stops(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[Path] = []
    monkeypatch.setattr(platform.IMPL, "restart", lambda root: started.append(root))
    platform.set_data_dir(tmp_path)
    try:
        stop = asyncio.Event()
        platform.restart(stop, "dev 1")
        assert stop.is_set() and (tmp_path / platform.RAC_MARK).read_text(encoding="utf-8") == "dev 1"
        assert started == [platform.ROOT]
    finally:
        platform.set_data_dir(platform.ROOT / "data")


def test_windows_restart_runs_the_watchdog_after_the_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    cmd = PLT_windows.restart_command(Path("C:/autocash"))
    assert cmd[0] == "powershell.exe" and "Wait-Process" in cmd[-1] and "autocash-watch.ps1" in cmd[-1]
    assert str(os.getpid()) in cmd[-1]
    calls: list[list[str]] = []
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kw: calls.append(args))
    PLT_windows.restart(Path("C:/autocash"))
    assert calls == [cmd]


def test_linux_restart_only_exits() -> None:
    PLT_linux.restart(Path("/opt/autocash"))  # nothing is started: systemd (Restart=always) does it


def test_a_second_lock_of_the_same_file_fails(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    with open(path, "a+b") as first, open(path, "a+b") as second:
        assert platform.lock_file(first) is True
        assert platform.lock_file(second) is False


def test_paths_are_under_data(tmp_path: Path) -> None:
    from autocash.modules.silent_seeker import SS_memory

    platform.set_data_dir(tmp_path)
    try:
        assert platform.data_dir() == tmp_path.resolve()
        assert SS_memory.folder("") == tmp_path.resolve() / "ss_cache"
        assert SS_memory.folder("D:/x") == Path("D:/x")
    finally:
        platform.set_data_dir(platform.ROOT / "data")


def test_the_notifier_of_the_platform() -> None:
    n = platform.notifier()
    n.ready("ok")
    assert n.sent[0].startswith("READY=1")
