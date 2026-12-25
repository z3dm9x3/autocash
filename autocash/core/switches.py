"""The switch registry (customer 2026-12-21, D-CORE-1): every global on / off of Autocash in one table.

  * a module registers its switch at start (`register`): a new row takes the module's current state when it has one
    (the state of before the registry is migrated, never reset), else the default;
  * `is_on` is a read of memory - free on any hot path; `since` - when the switch took its current state;
  * `set` writes the row and sends the card of `logs` «[<Модуль>] ✅ <title> — включено / ⚠️ … — выключено»;
  * the table is read again every `refresh_s` (≤ 10 s): a change made outside Autocash (the kassa site writes the row
    with `write`, `changed_by` = `site:<login>`) applies without a restart and gets the same card;
  * a new function is turned on and off on the kassa site only: `command=""`, no command in Telegram (D-CORE-4);
  * a module may listen to the changes of its switch (`listen`): called after the change, whoever made it.

Per-group and per-account switches (`/ck`, `/fc off|on`, `/asd …`) are not here.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from autocash.core import logcard

log = logging.getLogger(__name__)

REFRESH_S = 5.0  # the table is read again this often: a change from outside applies within 10 s
SITE = "site:"  # changed_by of a change made on the kassa site: site:<login>

Listener = Callable[["Switch"], Awaitable[None] | None]


@dataclass(frozen=True, slots=True)
class Switch:
    name: str
    title: str
    on: bool
    changed_at: datetime
    changed_by: str | None
    command: str  # "": the site only
    site: bool = True  # False: the site shows it but may not change it
    module: str = "Ядро"  # the module of its cards in `logs`


def who_of(who: int | str | None) -> str | None:
    return None if who is None else str(who)


def card(sw: Switch) -> logcard.Card:
    """The card of a change: the same for a command and for a change from outside."""
    c = logcard.card(sw.module, f"{sw.title} — {'включено' if sw.on else 'выключено'}",
                     logcard.SUCCESS if sw.on else logcard.NOTICE)
    if sw.command:
        c.row("команда", logcard.Code(f"{sw.command} {'on' if sw.on else 'off'}"))
    by = sw.changed_by
    if by is not None:
        c.row("кто", logcard.User(int(by)) if by.lstrip("-").isdigit() else logcard.Code(by))
    return c


class Switches:
    """The registry; without a database (tests of a module alone) it lives in memory only."""

    def __init__(self, db: Any = None, notify: Callable[..., None] | None = None,
                 refresh_s: float = REFRESH_S) -> None:
        self.db = db  # the Database of the core (its `pool`); None - memory only
        self.notify = notify or (lambda *args, **kwargs: None)
        self.refresh_s = refresh_s
        self._items: dict[str, Switch] = {}
        self._meta: dict[str, tuple[str, str, bool, str]] = {}  # name -> title, command, site, module
        self._listeners: dict[str, list[Listener]] = {}
        self._lock = asyncio.Lock()

    @property
    def pool(self) -> Any:
        return self.db.pool if self.db is not None else None

    # ---- reads ------------------------------------------------------------------------------------------------
    def is_on(self, name: str) -> bool:
        sw = self._items.get(name)
        return sw is not None and sw.on

    def get(self, name: str) -> Switch | None:
        return self._items.get(name)

    def since(self, name: str) -> datetime | None:
        sw = self._items.get(name)
        return sw.changed_at if sw is not None else None

    def all(self) -> list[Switch]:
        return sorted(self._items.values(), key=lambda s: s.title.lower())

    # ---- writes -----------------------------------------------------------------------------------------------
    async def register(self, name: str, *, title: str, command: str | None = None, default: bool = False,
                       initial: bool | None = None, site: bool = True, module: str = "Ядро") -> Switch:
        """The switch of a module: the row as it is, or a new row with `initial` (the state of before the registry)
        or else `default`. Title, command and `site` follow the code. `command=""`: no command, the site only."""
        command = f"/{name}" if command is None else command
        self._meta[name] = (title, command, site, module)
        start = default if initial is None else initial
        if self.pool is None:
            sw = self._items.get(name) or Switch(name, title, start, datetime.now(UTC), None, command, site, module)
            self._items[name] = replace(sw, title=title, command=command, site=site, module=module)
            return self._items[name]
        row = await self.pool.fetchrow(
            "INSERT INTO switches (name, is_on, title, command, site) VALUES ($1, $2, $3, $4, $5) "
            "ON CONFLICT (name) DO UPDATE SET title = EXCLUDED.title, command = EXCLUDED.command, site = EXCLUDED.site "
            "RETURNING *", name, start, title, command, site)
        self._items[name] = self._of(row)
        return self._items[name]

    async def set(self, name: str, on: bool, who: int | str | None) -> bool:
        """Turn a switch on or off; True when its state changed (then the card goes to `logs`)."""
        async with self._lock:
            sw = self._items.get(name)
            if sw is None:
                raise KeyError(f"switch {name!r} is not registered")
            if sw.on == on:
                return False
            now = datetime.now(UTC)
            if self.pool is not None:
                row = await self.pool.fetchrow(
                    "UPDATE switches SET is_on = $2, changed_at = now(), changed_by = $3 WHERE name = $1 RETURNING *",
                    name, on, who_of(who))
                new = self._of(row) if row is not None else replace(sw, on=on, changed_at=now, changed_by=who_of(who))
            else:
                new = replace(sw, on=on, changed_at=now, changed_by=who_of(who))
            self._items[name] = new
        log.info("switch %s: %s by %s", name, "on" if on else "off", who)
        self.notify(card(new))
        await self._tell(new)
        return True

    def listen(self, name: str, listener: Listener) -> None:
        self._listeners.setdefault(name, []).append(listener)

    async def _tell(self, sw: Switch) -> None:
        for listener in self._listeners.get(sw.name, []):
            try:
                result = listener(sw)
                if asyncio.iscoroutine(result):
                    await result
            except Exception:
                log.exception("a listener of the switch %s failed", sw.name)

    # ---- the table ---------------------------------------------------------------------------------------------
    def _of(self, row: Any) -> Switch:
        title, command, site, module = self._meta.get(row["name"], (row["title"], row["command"], row["site"], "Ядро"))
        return Switch(str(row["name"]), title, bool(row["is_on"]), row["changed_at"], row["changed_by"], command, site,
                      module)

    async def refresh(self) -> list[Switch]:
        """Read the table again; the switches changed outside Autocash get their card and their listeners."""
        if self.pool is None:
            return []
        changed: list[Switch] = []
        async with self._lock:
            for row in await self.pool.fetch("SELECT * FROM switches"):
                new = self._of(row)
                old = self._items.get(new.name)
                self._items[new.name] = new
                if old is not None and (old.on != new.on or old.changed_at != new.changed_at):
                    changed.append(new)
        for sw in changed:
            log.info("switch %s: %s from outside by %s", sw.name, "on" if sw.on else "off", sw.changed_by)
            self.notify(card(sw))
            await self._tell(sw)
        return changed

    async def run(self) -> None:
        """The re-read loop of the App."""
        while True:
            await asyncio.sleep(self.refresh_s)
            try:
                await self.refresh()
            except Exception as exc:
                log.warning("the switches are not read again: %r", exc)


async def write(con: Any, name: str, on: bool, who: str) -> bool:
    """A change from outside Autocash (the kassa site): the row only, in its own read-write transaction (the site's
    connections are read only by default). False: no such switch, it may not be changed there, or nothing changed.
    Autocash sees it within `REFRESH_S` and sends the card."""
    async with con.transaction():
        await con.execute("SET TRANSACTION READ WRITE")
        done = await con.fetchval(
            "UPDATE switches SET is_on = $2, changed_at = now(), changed_by = $3 "
            "WHERE name = $1 AND site AND is_on IS DISTINCT FROM $2 RETURNING name", name, on, who)
    return done is not None
