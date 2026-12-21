"""The switches of an account of the pool, set on the site of the kassas (tab Accounts, D-POOL-SW-1, 2026-12-21).

`<data>/account_switches.json`: {"<TGID>": {"autosup": bool, "outbox": bool,
                                             "hours": {"work_hours": "11:00-17:00", "work_days": ["пн", …]}}}

  * outbox - the account may write (Outbox sends nothing through it when false; reading, deleting go on);
    not in the file - true;
  * autosup - Autosup 1.0 leads the dialogs of players of the account; not in the file - the config
    (`modules.autosup_1_0.config.accounts`);
  * hours - the working hours set on the site; they win over account.yaml (hours.load); not in the file - the file
    account.yaml of the account.

The site writes the file atomically; the readers look at it again at most once a second and read it only when it
changed. A broken file is the same as no file (and logged once).
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

FILE = "account_switches.json"
KEYS = ("autosup", "outbox")
HOURS = "hours"
CHECK_EVERY_S = 1.0


class SwitchError(ValueError):
    pass


Row = dict[str, Any]  # autosup / outbox: bool; hours: {work_hours, work_days}


def parse(data: object) -> dict[int, Row]:
    from autocash.core.pool import hours as pool_hours  # hours.load reads this file too

    if not isinstance(data, dict):
        raise SwitchError("нужен объект")
    out: dict[int, Row] = {}
    for key, value in data.items():
        try:
            account_id = int(key)
        except (TypeError, ValueError):
            raise SwitchError(f"аккаунт {key!r}: нужен TGID") from None
        if not isinstance(value, dict):
            raise SwitchError(f"аккаунт {account_id}: нужен объект")
        row: Row = {}
        for name, flag in value.items():
            if name == HOURS:
                try:
                    if not isinstance(flag, dict) or "work_hours" not in flag or "work_days" not in flag:
                        raise pool_hours.ScheduleError("нужны work_hours и work_days")
                    pool_hours.parse(flag)
                except pool_hours.ScheduleError as exc:
                    raise SwitchError(f"аккаунт {account_id}: {exc}") from None
                row[name] = {"work_hours": str(flag["work_hours"]), "work_days": list(flag["work_days"])}
                continue
            if name not in KEYS or not isinstance(flag, bool):
                raise SwitchError(f"аккаунт {account_id}: {name} — {', '.join(KEYS)}, true / false")
            row[name] = flag
        out[account_id] = row
    return out


def load(path: Path) -> dict[int, Row]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    try:
        return parse(json.loads(text))
    except json.JSONDecodeError as exc:
        raise SwitchError(f"{path.name}: не JSON ({exc})") from None


def save(path: Path, switches: dict[int, Row]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    data: dict[str, Any] = {str(k): v for k, v in sorted(switches.items())}
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


class Switches:
    """The file, read again only when it changed (looked at no more than once a second)."""

    def __init__(self, path: Path, clock: Any = time.monotonic) -> None:
        self.path = path
        self.clock = clock
        self._checked = float("-inf")
        self._stamp: tuple[int, int] | None = None
        self._value: dict[int, Row] = {}
        self._broken = ""

    def all(self) -> dict[int, Row]:
        now = self.clock()
        if now - self._checked < CHECK_EVERY_S:
            return self._value
        self._checked = now
        try:
            st = self.path.stat()
        except OSError:
            self._stamp, self._value = None, {}
            return self._value
        stamp = (st.st_mtime_ns, st.st_size)
        if stamp != self._stamp:
            self._stamp = stamp
            try:
                self._value = load(self.path)
                self._broken = ""
            except (SwitchError, OSError) as exc:
                if str(exc) != self._broken:
                    self._broken = str(exc)
                    log.warning("switches of the accounts are not read: %s", exc)
                self._value = {}
        return self._value

    def get(self, account_id: int, key: str, default: bool) -> bool:
        return bool(self.all().get(account_id, {}).get(key, default))

    def may_write(self, account_id: int) -> bool:
        return self.get(account_id, "outbox", True)


def hours_of(path: Path, account_id: int) -> dict[str, Any] | None:
    """The working hours set on the site for the account (raw, for hours.parse); None - none, or a broken file."""
    try:
        row = load(path).get(account_id, {})
    except (SwitchError, OSError):
        return None
    value = row.get(HOURS)
    return value if isinstance(value, dict) else None
