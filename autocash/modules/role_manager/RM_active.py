"""RM: the status `active` of the groups dop and ww (D-RM-25).

Active: the group got cards (requests) in the last `DAYS` days: deposit cards for dop, withdrawal cards for ww
(tables of orders, read only). A status of the group, not a role. The check is daily at 01:00 MSK; a check that
was not done yet for the current check day runs at once (start after 01:00, a long stop). Polygon (role polygon)
is not checked: it has no status. The changes go to `logs` in messages deleted after 3 minutes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import asyncpg

DAYS = 14
ROLES = ("dop", "ww")
ZONE = ZoneInfo("Europe/Moscow")
AT = time(1, 0)  # MSK
MESSAGE_CHARS = 3500
DELETE_AFTER_S = 180.0
PRIORITY = 10


def check_day(now: datetime) -> date:
    """The day a check belongs to: from 01:00 MSK of a date until 01:00 of the next one."""
    local = now.astimezone(ZONE)
    return local.date() if local.time() >= AT else local.date() - timedelta(days=1)


async def _exists(pool: asyncpg.Pool, table: str) -> bool:
    return bool(await pool.fetchval("SELECT to_regclass($1) IS NOT NULL", table))


async def refresh(pool: asyncpg.Pool, days: int = DAYS) -> list[asyncpg.Record]:
    """Sets the status of every dop / ww group (and drops it from a group that left these roles); returns the
    groups whose status changed: group_tg_id, title, role, active."""
    parts = []
    if await _exists(pool, "orders_v_deposit_messages"):
        parts.append("SELECT DISTINCT chat_id, 'dop'::text AS role FROM orders_v_deposit_messages "
                     "WHERE message_date >= now() - make_interval(days => $1)")
    if await _exists(pool, "orders_v_withdrawals"):
        parts.append("SELECT DISTINCT chat_id, 'ww'::text AS role FROM orders_v_withdrawals "
                     "WHERE message_date >= now() - make_interval(days => $1)")
    act = " UNION ".join(parts) or "SELECT NULL::bigint AS chat_id, NULL::text AS role WHERE false"
    sql = f"""
        WITH act AS ({act}),
        want AS (
            SELECT g.group_id, g.role IN ('dop', 'ww') AND EXISTS (
                       SELECT 1 FROM act a WHERE a.role = g.role
                          AND a.chat_id IN (-(1000000000000 + g.group_tg_id), -g.group_tg_id)) AS on_now
              FROM rm_groups g WHERE g.role IN ('dop', 'ww') OR g.active
        )
        UPDATE rm_groups g SET active = w.on_now, active_since = CASE WHEN w.on_now THEN now() END
          FROM want w WHERE g.group_id = w.group_id AND g.active IS DISTINCT FROM w.on_now
        RETURNING g.group_tg_id, g.title, g.role, g.active"""
    rows: list[asyncpg.Record] = await pool.fetch(sql, days)
    return sorted(rows, key=lambda r: (not r["active"], str(r["role"]), str(r["title"] or "")))


async def listed(pool: asyncpg.Pool, role: str | None) -> list[asyncpg.Record]:
    rows: list[asyncpg.Record] = await pool.fetch(
        "SELECT group_tg_id, title, role FROM rm_groups WHERE active AND ($1::text IS NULL OR role = $1) "
        "ORDER BY role, title, group_tg_id", role)
    return rows


def line(r: asyncpg.Record) -> str:
    return f"{r['group_tg_id']} {r['title'] or '—'} ({r['role']})"


def report(day: date, changes: list[asyncpg.Record]) -> list[str]:
    """The texts for `logs`: every changed group, split by the size of a message."""
    on = [r for r in changes if r["active"]]
    off = [r for r in changes if not r["active"]]
    head = f"Статус active, проверка {day:%d.%m.%Y} 01:00 МСК: стали активными {len(on)}, потеряли статус {len(off)}"
    lines: list[str] = []
    for title, rows in (("Стали активными", on), ("Потеряли статус", off)):
        if rows:
            lines.append(f"{title}:")
            lines.extend(line(r) for r in rows)
    texts: list[str] = []
    current = head
    for ln in lines:
        if len(current) + len(ln) + 1 > MESSAGE_CHARS:
            texts.append(current)
            current = ln
        else:
            current += "\n" + ln
    texts.append(current)
    return texts


class ActiveCheck:
    """The daily check; `periodic()` of the module calls `tick()` often, it works once per check day."""

    def __init__(self, pool: Callable[[], asyncpg.Pool], send: Callable[[str], Awaitable[Any]]) -> None:
        self._pool = pool
        self._send = send
        self._lock = asyncio.Lock()

    async def tick(self, now: datetime | None = None) -> int | None:
        """Runs the check of the current check day if it was not done; returns the number of changes."""
        now = now or datetime.now(ZONE)
        day = check_day(now)
        async with self._lock:
            pool = self._pool()
            if await pool.fetchval("SELECT 1 FROM rm_active_runs WHERE day = $1", day):
                return None
            changes = await refresh(pool)
            await pool.execute("INSERT INTO rm_active_runs (day, changed) VALUES ($1, $2) ON CONFLICT DO NOTHING",
                               day, len(changes))
        for text in report(day, changes) if changes else []:
            await self._send(text)
        return len(changes)
