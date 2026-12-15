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

    async def deposits(self, start: date, end: date) -> dict[str, Any]:
        """Every kassa of deposits: on / off, its turnover and the lines of its card of /stat for start..end."""
        async with self.lock:
            today = self.today_date()
            end = min(end, today)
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
            kassas, on = await self._active("deposits")
        rows: list[dict[str, Any]] = []
        for kassa in sorted(set(kassas) | set(parts), key=str.lower):
            part = parts.get(kassa, ORS_board.Part())
            text = stat_card(kassa, start, end, ORS_board.stats_of(part, appeals), None)
            rows.append({"kassa": kassa, "on": kassa in on, "turnover": part.turnover,
                         "lines": text.splitlines()[1:]})
        rows.sort(key=lambda r: (not r["on"], -float(r["turnover"]), str(r["kassa"]).lower()))
        return {"rows": rows}

    async def withdrawals(self) -> dict[str, Any]:
        """Every kassa of withdrawals: on / off only - no statistics of withdrawals is ready (customer, 2026-12-15)."""
        async with self.lock:
            kassas, on = await self._active("withdrawals")
        rows: list[dict[str, Any]] = [{"kassa": k, "on": k in on, "turnover": 0.0, "lines": []} for k in kassas]
        rows.sort(key=lambda r: (not r["on"], str(r["kassa"]).lower()))
        return {"rows": rows}
