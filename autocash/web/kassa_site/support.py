"""kassa_site: the tab Support, «Итоги дня» - the numbers of /endwork for a period, by the day and the half-hour, for
the card and the charts (D-WEB-13; before - only the report of today, customer 2026-12-21).

The counts are those of the command (EW_stats: the sums of a day equal EW_module.count_day), read through the read-only
pool of the site. A month takes about 20 s for the first time, so a past day is read once and kept in memory while the
Moscow day lasts; today, and the day of the previous period cut at the same time, - at most once in TTL_S.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from datetime import time as day_time
from typing import Any

from autocash.core.pool import hours
from autocash.modules.autosup_1_0.EW import EW_module, EW_stats
from autocash.modules.autosup_1_0.EW.EW_module import MSK

TTL_S = 30.0
KEEP_DAYS = 800  # past days in memory: 2 * MAX_DAYS of server.py (the period and the one before it)
DAY = timedelta(days=1)
Days = dict[date, EW_stats.DayCells]


def moment(day: date) -> datetime:
    return datetime.combine(day, day_time(0), MSK)


def runs(days: list[date]) -> list[tuple[date, date]]:
    """Days in order -> unbroken runs (first, last), each within a month: `messages` is partitioned by month, and one
    query of a very long period would not end before the timeout."""
    out: list[tuple[date, date]] = []
    for day in days:
        if out and day - out[-1][1] == DAY and day.month == out[-1][1].month:
            out[-1] = (out[-1][0], day)
        else:
            out.append((day, day))
    return out


def packed(days: Days) -> dict[str, list[list[Any]]]:
    """cells: [day, half-hour, account, answered, night, unresolved]; topics: [day, half-hour, category, «how to»,
    appeals, of them with the order found]."""
    return {"cells": [[d.isoformat(), half, str(account), *n] for d, day in days.items()
                      for (half, account), n in sorted(day.cells.items())],
            "topics": [[d.isoformat(), half, category, how, *n] for d, day in days.items()
                       for (half, category, how), n in sorted(day.topics.items())]}


class SupportData:
    def __init__(self, pool: Any, accounts: Any, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.pool = pool
        self.accounts = accounts  # AccountsData: the folder of account.yaml, the hours set on the site
        self.clock = clock
        self.lock = asyncio.Lock()
        self.day: date | None = None  # the Moscow day `past` was read in
        self.past: Days = {}
        self.read_at = 0.0  # when `now` was read, time.monotonic()
        self.now: tuple[datetime, EW_stats.DayCells] | None = None  # today up to that moment
        self.cut: Days = {}  # past days up to the time of `now`

    def today_date(self) -> date:
        return self.clock().astimezone(MSK).date()

    def _schedule(self, account_id: int) -> hours.Schedule:
        try:
            return hours.load(self.accounts._accounts_dir(), account_id, self.accounts.switches_path)[0]
        except hours.ScheduleError:
            return hours.DEFAULT

    async def _count(self, start: datetime, end: datetime) -> Days:
        return await EW_stats.count_cells(self.pool, start, end, self._schedule)

    async def _past(self, start: date, end: date) -> Days:
        """The whole days start..end, all before today: only those not in memory are read."""
        days = [start + i * DAY for i in range((end - start).days + 1)]
        for first, last in runs([d for d in days if d not in self.past]):
            read = await self._count(moment(first), moment(last + DAY))
            for i in range((last - first).days + 1):
                self.past[first + i * DAY] = read.get(first + i * DAY, EW_stats.DayCells())
        out = {d: self.past.pop(d) for d in days}
        self.past.update(out)  # the days just used are the last to be dropped
        while len(self.past) > KEEP_DAYS:
            self.past.pop(next(iter(self.past)))
        return out

    async def _today(self, today: date) -> tuple[datetime, EW_stats.DayCells]:
        now = time.monotonic()
        if self.now is None or self.now[0].astimezone(MSK).date() != today or now - self.read_at >= TTL_S:
            at = self.clock()
            read = await self._count(moment(today), at)
            self.now, self.read_at, self.cut = (at, read.get(today, EW_stats.DayCells())), now, {}
        return self.now

    async def _cut(self, day: date, at: datetime) -> EW_stats.DayCells:
        """A past day up to the time of `at`: counted by itself (a chat answered later that day is not answered yet)."""
        if day not in self.cut:
            read = await self._count(moment(day), datetime.combine(day, at.astimezone(MSK).time(), MSK))
            self.cut[day] = read.get(day, EW_stats.DayCells())
        return self.cut[day]

    async def view(self, start: date, end: date) -> dict[str, Any]:
        """The period start..end (not after today) and the one of the same length right before it."""
        async with self.lock:
            today = self.today_date()
            if self.day != today:
                self.day, self.past, self.now, self.cut = today, {}, None, {}
            live = end >= today
            at = self.clock()
            days: Days = {}
            if start < today:
                days = await self._past(start, min(end, today - DAY))
            if live:
                at, days[today] = await self._today(today)
            previous = await self._previous(start, end, at if live else None)
            names = await EW_module.account_names(self.pool)
        return {"at": at.astimezone(MSK).strftime("%d.%m.%Y %H:%M"),
                "accounts": {str(account): name for account, name in names.items()},
                **packed(days), "previous": packed(previous) if previous is not None else None}

    async def _previous(self, start: date, end: date, at: datetime | None) -> Days | None:
        """`at` - the period ends today: the last day of the previous one is cut at the same time. None - its first day
        (the whole of it, or a period of one day would lose its comparison every night) has no answered appeal: the
        history had not begun."""
        first, last = start - ((end - start).days + 1) * DAY, start - DAY
        if not (await self._past(first, first))[first].answered:
            return None
        if at is None:
            return await self._past(first, last)
        days = await self._past(first, last - DAY) if first < last else {}
        days[last] = await self._cut(last, at)
        return days
