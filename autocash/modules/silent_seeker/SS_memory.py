"""SS: the memory of the scan survives a restart - "hibernation" (SS_readme.md, D-SS-8).

The scanner remembers the last messages of each DOP chat (who wrote, what it answered): the bot answers a
cashier a moment later, often on the next page. That memory lived only in the process, so after a restart the
answers on the first page got no cashier. Now it is written to a file of the chat after every page, so any end
of the process (a restart by Stop-Process, a crash) keeps it, and it is read back when the run goes on.

The file holds facts about messages (sender, the message answered); they never change, so a memory of the same
chat is always valid. Only for a basic group (its ids belong to the account) the account must be the same.
One file per chat: `<dir>/SS_memory_<chat>.json`, written to a temporary file and renamed (never half written).
A chat read to the end and `/ss scan full` remove the files.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from autocash import platform

log = logging.getLogger(__name__)

OLD_DIR = Path(__file__).parent / "SS_cache"  # before TZ-11: in the folder of the module
PREFIX = "SS_memory_"
_moved = False


def folder(configured: str | None) -> Path:
    """`silent_seeker.memory_dir`, else `<data>/ss_cache` (TZ-11: the process writes only under `--data`). The memory
    of a scan left in the old folder of the module is moved there once (a scan going on continues)."""
    if configured:
        return Path(configured)
    base = platform.data_dir() / "ss_cache"
    _move_old(base)
    return base


def _move_old(base: Path) -> None:
    global _moved
    if _moved:
        return
    _moved = True
    try:
        old = sorted(OLD_DIR.glob(f"{PREFIX}*.json")) if OLD_DIR.is_dir() else []
        if not old or (base.is_dir() and any(base.glob(f"{PREFIX}*.json"))):
            return
        base.mkdir(parents=True, exist_ok=True)
        for f in old:
            os.replace(f, base / f.name)
        log.warning("SS: the memory of the scan moved to %s: %d files", base, len(old))
    except OSError:
        log.exception("SS: the memory of the scan was not moved from %s", OLD_DIR)


def _path(base: Path, chat_id: int) -> Path:
    return base / f"{PREFIX}{chat_id}.json"


def save(base: Path, chat_id: int, account_id: int | None, last_msg_id: int,
         recent: dict[int, tuple[int, int | None]]) -> None:
    """Write the memory of a chat (blocking: call it in a thread)."""
    base.mkdir(parents=True, exist_ok=True)
    data = {"chat_id": chat_id, "account_id": account_id, "last_msg_id": last_msg_id,
            "recent": [[m, s, r] for m, (s, r) in sorted(recent.items())]}
    path = _path(base, chat_id)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


def load(base: Path, chat_id: int, account_id: int | None, basic: bool) -> dict[int, tuple[int, int | None]]:
    """The memory of a chat, or empty (no file, a broken file, another account of a basic group)."""
    path = _path(base, chat_id)
    if not path.is_file():
        return {}
    try:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
        if int(data["chat_id"]) != chat_id or (basic and data.get("account_id") != account_id):
            return {}
        return {int(m): (int(s), None if r is None else int(r)) for m, s, r in data["recent"]}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log.warning("SS: the memory of chat %s is not read (%s): it starts empty", chat_id, exc)
        return {}


def drop(base: Path, chat_id: int | None = None) -> None:
    """Remove the file of a chat, or every file (chat_id None)."""
    if not base.is_dir():
        return
    paths = [_path(base, chat_id)] if chat_id is not None else list(base.glob(f"{PREFIX}*.json"))
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("SS: %s is not removed: %s", path.name, exc)
