"""RM: the roles set on the site of the kassas (tab Accounts, D-RM-33, customer 2026-12-21) - applied at the start.

The site reads the database only, so a role picked there waits in `<data>/site_roles.json` until Autocash starts
again (the button «Не синхронизировано» of the site restarts it); Role Manager applies the file at its start
(`RoleManagerModule.start`) and empties it:

    {"<TGID>": {"role": "manager", "sub": "danil" | "content" | "basic" | null}}

`sub` - the second level of a role: for manager the mark content, a plain manager (basic) or the code of a named
manager (rm_managers); the levels are exclusive: content - the mark without a code, a code - without the mark.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

FILE = "site_roles.json"
BASIC = "basic"
CONTENT = "content"
MANAGER = "manager"
CODE_MAX = 64


class PendingError(ValueError):
    pass


def parse(data: object) -> dict[int, dict[str, Any]]:
    if not isinstance(data, dict):
        raise PendingError("нужен объект")
    out: dict[int, dict[str, Any]] = {}
    for key, value in data.items():
        try:
            tg_id = int(key)
        except (TypeError, ValueError):
            raise PendingError(f"{key!r}: нужен TGID") from None
        if not isinstance(value, dict) or not isinstance(value.get("role"), str) or not value["role"]:
            raise PendingError(f"{tg_id}: нужна роль")
        sub = value.get("sub")
        if sub is not None and (not isinstance(sub, str) or not sub or len(sub) > CODE_MAX):
            raise PendingError(f"{tg_id}: подуровень — строка")
        if sub is not None and value["role"] != MANAGER:
            raise PendingError(f"{tg_id}: подуровень есть только у manager")
        out[tg_id] = {"role": value["role"].lower()[:CODE_MAX], "sub": sub.lower() if sub else None}
    return out


def load(path: Path) -> dict[int, dict[str, Any]]:
    """The roles waiting; no file - none. A broken file raises PendingError."""
    try:
        text = path.read_text("utf-8")
    except FileNotFoundError:
        return {}
    try:
        return parse(json.loads(text))
    except ValueError as exc:
        raise PendingError(str(exc)) from None


def save(path: Path, roles: dict[int, dict[str, Any]]) -> None:
    """Atomic: a tmp file, then os.replace; no roles - the file is removed."""
    if not roles:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({str(k): v for k, v in roles.items()}, ensure_ascii=False, indent=1), "utf-8")
    os.replace(tmp, path)


def level(role: str | None, manager_code: str | None, content: bool) -> str | None:
    """The second level of a role as the site shows it."""
    if role != MANAGER:
        return None
    if content:
        return CONTENT
    return manager_code or BASIC
