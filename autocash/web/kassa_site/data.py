"""kassa_site: the numbers of the board - every kassa with the card of /stat, through the contract of orders.

A period is read in two parts (customer, 2026-12-15): its past days once (kept in memory while the day lasts), today
again on every refresh (at most once a second, shared by every open page). The parts add up (ORS_board.merge).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from datetime import time as day_time
from typing import Any
from zoneinfo import ZoneInfo

from autocash.modules.orders.orders_contract import ORS_board, stat_card

MSK = ZoneInfo("Europe/Moscow")
TODAY_TTL_S = 1.0  # today is read again at most this often
PAST_KEEP = 16  # periods of past days kept in memory
SMALL_UNIT = 1000.0  # the index «мелкочек»: a deposit of this sum counts 1
# The withdrawals that are done: the check of the code is a tick, with or without the text (the same two results the
# Autosup 1.0 takes for a paid withdrawal). Read through the views of the owner (D-ARCH-1); the day is the MSK one.
WITHDRAWN_SQL = (
    "SELECT coalesce(sum(w.amount), 0)::float8, count(*) FROM orders_v_withdrawals w "
    "JOIN orders_v_kassas k ON k.chat_id = w.chat_id WHERE k.kassa IS NOT NULL "
    "AND w.result IN ('success', 'bare_ok') AND w.message_date >= $1 AND w.message_date < $2")


def small_checks(part: ORS_board.Part) -> float:
    """The index «мелкочек» (customer, 2026-12-21): who takes the most of the small deposits is higher - every
    successful deposit adds 1000 / its sum (a deposit of 500 ₽ - 2, of 5000 ₽ - 0.2): the smaller the check the better,
    the more of them the better still."""
    return round(sum(SMALL_UNIT / a for a in part.amts if a > 0), 2)


def moment(day: date) -> datetime:
    """The start of an MSK day as a moment."""
    return datetime.combine(day, day_time(0), MSK).astimezone(UTC)


class BoardData:
    def __init__(self, pool: Any, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.pool = pool
        self.clock = clock
        self.lock = asyncio.Lock()
        self.past: dict[tuple[date, date, date], tuple[dict[str, ORS_board.Part], bool]] = {}
        self.today: tuple[date, float, dict[str, ORS_board.Part], bool] | None = None
        self.active: dict[str, tuple[float, list[str], set[str]]] = {}
        self.out_past: dict[tuple[date, date, date], tuple[float, int]] = {}
        self.out_today: tuple[date, float, tuple[float, int]] | None = None

    def today_date(self) -> date:
        return self.clock().astimezone(MSK).date()

    async def _past(self, start: date, end: date, today: date) -> tuple[dict[str, ORS_board.Part], bool]:
        """The days start..end (all before today): read once while today lasts."""
        key = (start, end, today)
        if key not in self.past:
            if len(self.past) >= PAST_KEEP:
                self.past.pop(next(iter(self.past)))
            self.past[key] = await ORS_board.read(self.pool, moment(start), moment(end + timedelta(days=1)))
        return self.past[key]

    async def _today(self, today: date) -> tuple[dict[str, ORS_board.Part], bool]:
        now = time.monotonic()
        if self.today is None or self.today[0] != today or now - self.today[1] >= TODAY_TTL_S:
            parts, appeals = await ORS_board.read(self.pool, moment(today), moment(today + timedelta(days=1)))
            self.today = (today, now, parts, appeals)
        return self.today[2], self.today[3]

    async def _active(self, kind: str) -> tuple[list[str], set[str]]:
        now = time.monotonic()
        hit = self.active.get(kind)
        if hit is None or now - hit[0] >= TODAY_TTL_S:
            kassas, on = await ORS_board.active(self.pool, kind, self.clock())
            self.active[kind] = hit = (now, kassas, on)
        return hit[1], hit[2]

    async def _withdrawn(self, start: date, end: date, today: date) -> tuple[float, int]:
        """The sum and the number of the withdrawals done in start..end: past days once, today again (as deposits)."""
        total, count = 0.0, 0
        if start < today:
            key = (start, min(end, today - timedelta(days=1)), today)
            if key not in self.out_past:
                if len(self.out_past) >= PAST_KEEP:
                    self.out_past.pop(next(iter(self.out_past)))
                self.out_past[key] = await self._read_withdrawn(moment(key[0]), moment(key[1] + timedelta(days=1)))
            total, count = self.out_past[key]
        if end == today:
            now = time.monotonic()
            if self.out_today is None or self.out_today[0] != today or now - self.out_today[1] >= TODAY_TTL_S:
                read = await self._read_withdrawn(moment(today), moment(today + timedelta(days=1)))
                self.out_today = (today, now, read)
            total, count = total + self.out_today[2][0], count + self.out_today[2][1]
        return total, count

    async def _read_withdrawn(self, start: datetime, end: datetime) -> tuple[float, int]:
        async with self.pool.acquire() as con, con.transaction(readonly=True):
            await con.execute("SET LOCAL statement_timeout = 30000")
            row = await con.fetchrow(WITHDRAWN_SQL, start, end)
        return float(row[0]), int(row[1])

    async def _deposit_parts(self, start: date, end: date, today: date) -> tuple[dict[str, ORS_board.Part], bool]:
        """The parts of the kassas for start..end (end is not after today): past days once, today again."""
        parts: dict[str, ORS_board.Part] = {}
        appeals = True
        if start <= end:
            if start < today:
                past, appeals = await self._past(start, min(end, today - timedelta(days=1)), today)
                parts = dict(past)
            if end == today:
                now_parts, now_appeals = await self._today(today)
                appeals = appeals and now_appeals
                for kassa, part in now_parts.items():
                    parts[kassa] = ORS_board.merge(parts[kassa], part) if kassa in parts else part
        return parts, appeals

    async def _balance(self, parts: dict[str, ORS_board.Part], start: date, end: date, today: date) -> dict[str, Any]:
        """The big number of the site: the deposits done minus the withdrawals done, in roubles, of all the kassas."""
        deposits = sum(p.turnover for p in parts.values())
        withdrawals, count = await self._withdrawn(start, end, today) if start <= end else (0.0, 0)
        return {"deposits": deposits, "withdrawals": withdrawals, "withdrawals_count": count,
                "net": deposits - withdrawals}

    async def deposits(self, start: date, end: date) -> dict[str, Any]:
        """Every kassa of deposits: on / off, its turnover and the lines of its card of /stat for start..end."""
        async with self.lock:
            today = self.today_date()
            end = min(end, today)
            parts, appeals = await self._deposit_parts(start, end, today)
            balance = await self._balance(parts, start, end, today)
            kassas, on = await self._active("deposits")
        rows: list[dict[str, Any]] = []
        for kassa in sorted(set(kassas) | set(parts), key=str.lower):
            part = parts.get(kassa, ORS_board.Part())
            text = stat_card(kassa, start, end, ORS_board.stats_of(part, appeals), None)
            rows.append({"kassa": kassa, "on": kassa in on, "turnover": part.turnover, "ok": part.ok,
                         "small": small_checks(part), "lines": text.splitlines()[1:]})
        rows.sort(key=lambda r: (not r["on"], -float(r["turnover"]), str(r["kassa"]).lower()))
        return {"rows": rows, "balance": balance}

    async def withdrawals(self, start: date, end: date) -> dict[str, Any]:
        """Every kassa of withdrawals: on / off only - no statistics of withdrawals is ready (customer, 2026-12-15);
        the big number of the site is the same on both tabs."""
        async with self.lock:
            today = self.today_date()
            end = min(end, today)
            parts, _ = await self._deposit_parts(start, end, today)
            balance = await self._balance(parts, start, end, today)
            kassas, on = await self._active("withdrawals")
        rows: list[dict[str, Any]] = [{"kassa": k, "on": k in on, "turnover": 0.0, "ok": 0, "small": 0.0, "lines": []}
                                      for k in kassas]
        rows.sort(key=lambda r: (not r["on"], str(r["kassa"]).lower()))
        return {"rows": rows, "balance": balance}
