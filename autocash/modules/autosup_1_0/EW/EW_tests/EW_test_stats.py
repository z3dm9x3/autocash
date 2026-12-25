"""EW_stats: the cells of the charts of the site add up to the numbers of /endwork (D-WEB-13), on a real PostgreSQL."""

from __future__ import annotations

import random
import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest

from autocash.core.pool.hours import Schedule
from autocash.core.storage.pg import Database
from autocash.modules.autosup_1_0.EW.EW_module import MSK, count_day
from autocash.modules.autosup_1_0.EW.EW_stats import DayCells, count_cells

ROOT = Path(__file__).resolve().parents[5]
MIGRATIONS = {"role_manager": ROOT / "autocash/modules/role_manager/RM_migrations",
              "players": ROOT / "autocash/modules/players/players_migrations",
              "ticket_system": ROOT / "autocash/modules/ticket_system/TS_migrations"}
A1, A2 = 7001, 7002  # accounts of the pool
MANAGER = 9900  # writes to the accounts, not a player
DAY = date(2026, 12, 8)  # a Tuesday
SCHEDULES = {A1: Schedule(time(11, 0), time(23, 0), frozenset(range(7))),
             A2: Schedule(time(10, 15), time(18, 45), frozenset({0, 1, 2}))}


def at(day: int, hh: int, mm: int = 0, ss: int = 0) -> datetime:
    return datetime.combine(DAY + timedelta(days=day), time(hh, mm, ss), MSK)


class Store:
    def __init__(self, database: Database) -> None:
        self.database, self.pool, self.n = database, database.pool, 0

    async def message(self, account: int, chat: int, when: datetime, *, by_player: bool, origin: str = "human",
                      event: str = "new") -> None:
        self.n += 1
        await self.pool.execute(
            "INSERT INTO messages (scope_id, chat_id, msg_id, version, msg_date, trace_id, account_id, event, policy, "
            "origin, sender_id, received_at) VALUES ($1, $2, $3, 0, $4, $5, $1, $6, 'all', $7, $8, $4)",
            account, chat, self.n, when, uuid.uuid4(), event, origin, chat if by_player else account)

    async def task(self, account: int, chat: int, when: datetime, *, module: str = "autosup_1_0", action: str = "send",
                   status: str = "delivered", dialog: bool = False) -> None:
        self.n += 1
        await self.pool.execute(
            "INSERT INTO outbound_tasks (trace_id, dedup_key, module, kind, priority, chat_id, text, random_id, "
            "action, status, finished_at, account_id, dialog_account_id) "
            "VALUES ($1, $2, $3, 'reply', 5, $4, 'x', $5, $6, $7, $8, $9, $10)",
            uuid.uuid4(), str(self.n), module, chat, self.n, action, status, when, None if dialog else account,
            account if dialog else None)

    async def appeal(self, when: datetime, category: str, case_type: str = "N/A", *, found: bool = False,
                     status: str = "closed", debug: bool = False) -> None:
        self.n += 1
        await self.pool.execute(
            "INSERT INTO ts_appeals (category, case_type, status, debug, opened_at, subject_kind, subject_id) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7)", category, case_type, status, debug, when,
            "deposit" if found else None, str(self.n) if found else None)


@pytest.fixture
async def store(pg_dsn: str) -> AsyncIterator[Store]:
    database = Database(pg_dsn)
    await database.connect()
    await database.migrate(MIGRATIONS)
    async with database.pool.acquire() as con:
        await database.ensure_partitions(con, [at(0, 12).timestamp()])
    await database.pool.execute("INSERT INTO accounts (account_id, name, kind) VALUES ($1, 'a', 'user'), "
                                "($2, 'b', 'user')", A1, A2)
    await database.pool.execute("INSERT INTO rm_users (tg_id, role) VALUES ($1, 'manager')", MANAGER)
    yield Store(database)
    await database.close()


def numbers(day: DayCells) -> tuple[Any, ...]:
    """The numbers of count_day out of the cells."""
    by_account: dict[int, int] = {}
    for (_, account), (answered, _night, _unresolved) in day.cells.items():
        if answered:
            by_account[account] = by_account.get(account, 0) + answered
    orders = [n for (_, category, how), n in day.topics.items() if category in ("DOP", "WW") and not how]
    return (day.answered, by_account, sum(c[1] for c in day.cells.values()), sum(c[2] for c in day.cells.values()),
            sum(n[0] for n in orders), sum(n[1] for n in orders))


async def same(store: Store, start: datetime, end: datetime, day: DayCells) -> tuple[Any, ...]:
    d = await count_day(store.pool, start, end, SCHEDULES.__getitem__)
    assert numbers(day) == (d.total, d.by_account, d.night, d.unresolved, d.orders, d.found)
    return numbers(day)


async def test_the_sums_of_every_day_are_the_numbers_of_endwork(store: Store) -> None:
    rnd = random.Random(13)
    days = 5
    for _ in range(700):
        when = at(0, 0) + timedelta(seconds=rnd.randrange(days * 86400))
        account, chat = rnd.choice((A1, A2)), rnd.choice([*range(501, 540), MANAGER, A1, A2])
        kind = rnd.randrange(10)
        if chat == account:
            continue
        if kind < 5:
            await store.message(account, chat, when, by_player=True, event=rnd.choice(("new", "new", "new", "edit")))
        elif kind < 7:
            await store.message(account, chat, when, by_player=False, origin=rnd.choice(("human", "human", "self")))
        else:
            await store.task(account, chat, when, module=rnd.choice(("autosup_1_0", "quickkast", "cbc")),
                             action=rnd.choice(("send", "forward", "delete")), dialog=rnd.random() < 0.3,
                             status=rnd.choice(("delivered", "delivered", "failed")))
    for _ in range(200):
        await store.appeal(at(0, 0) + timedelta(seconds=rnd.randrange(days * 86400)),
                           rnd.choice(("DOP", "WW", "PROMO", "N/A")), rnd.choice(("N/A", "DOP<30", "HOW2DOP")),
                           found=rnd.random() < 0.5, status=rnd.choice(("open", "closed", "merged")),
                           debug=rnd.random() < 0.1)
    cells = await count_cells(store.pool, at(0, 0), at(days, 0), SCHEDULES.__getitem__)
    assert sorted(cells) == [DAY + timedelta(days=i) for i in range(days)]
    for i in range(days):
        total, by_account, night, unresolved, orders, found = await same(store, at(i, 0), at(i + 1, 0),
                                                                         cells[DAY + timedelta(days=i)])
        assert total and len(by_account) == 2 and night and unresolved and orders > found > 0  # not an empty equality
    cut = await count_cells(store.pool, at(2, 0), at(2, 13, 20), SCHEDULES.__getitem__)  # a day up to a time
    assert list(cut) == [DAY + timedelta(days=2)]
    await same(store, at(2, 0), at(2, 13, 20), cut[DAY + timedelta(days=2)])


async def test_midnight_is_the_one_of_moscow(store: Store) -> None:
    await store.message(A1, 501, at(0, 23, 59, 59), by_player=True)  # 20:59 UTC
    await store.message(A1, 501, at(1, 0, 0), by_player=True)
    await store.message(A1, 501, at(1, 0, 10), by_player=False)
    cells = await count_cells(store.pool, at(0, 0), at(3, 0), SCHEDULES.__getitem__)
    assert {d: day.cells for d, day in cells.items()} == {
        DAY: {(47, A1): [0, 0, 1]},  # wrote, no answer that day
        DAY + timedelta(days=1): {(0, A1): [1, 1, 0]}}  # the same chat counts in both days


async def test_the_half_hour_of_a_pair(store: Store) -> None:
    await store.message(A1, 501, at(0, 14, 30), by_player=True)
    await store.message(A1, 501, at(0, 9, 0), by_player=False)  # the account was first: the time of the player counts
    await store.message(A1, 501, at(0, 18, 0), by_player=True)
    await store.task(A2, 502, at(0, 3, 29), dialog=True)  # the player was silent: the time of the first answer,
    await store.task(A2, 502, at(0, 5, 0))  # and not a night appeal, though the account was closed
    cells = await count_cells(store.pool, at(0, 0), at(1, 0), SCHEDULES.__getitem__)
    assert cells[DAY].cells == {(29, A1): [1, 0, 0], (6, A2): [1, 0, 0]}
    await same(store, at(0, 0), at(1, 0), cells[DAY])


async def test_the_topics(store: Store) -> None:
    await store.appeal(at(0, 12, 29), "DOP", "DOP<30", found=True)
    await store.appeal(at(0, 12, 0), "DOP")
    await store.appeal(at(0, 12, 30), "DOP", "HOW2DOP")
    await store.appeal(at(0, 23, 45), "PROMO")
    await store.appeal(at(0, 23, 45), "PROMO", debug=True)
    await store.appeal(at(0, 23, 45), "PROMO", status="merged")
    cells = await count_cells(store.pool, at(0, 0), at(1, 0), SCHEDULES.__getitem__)
    assert cells[DAY].topics == {(24, "DOP", False): [2, 1], (25, "DOP", True): [1, 0], (47, "PROMO", False): [1, 0]}
    await store.pool.execute("DROP VIEW ts_v_appeals CASCADE")
    assert await count_cells(store.pool, at(0, 0), at(1, 0), SCHEDULES.__getitem__) == {}  # no store of appeals
