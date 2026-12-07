"""RM: the status active of the groups dop / ww (D-RM-25): cards of the last 14 days, the daily check at 01:00 MSK,
/rm list active, the report to logs (deleted in 3 minutes, priority 10); Polygon is not checked."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from autocash.core.app import App
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager import RM_active as active
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import sent_by, started, wait_for

ADMIN = 8001
CHAT = -1001000000900
# bare id, role, title, a card N days ago (None: no card)
GROUPS = [(1000000001, "dop", "Alpha DOP", 2), (1000000002, "dop", "Beta DOP", 20),
          (1000000003, "dop", "Gamma DOP", None), (1000000004, "ww", "Alpha WW", 5), (1000000005, "ww", "Beta WW", 30),
          (1000000006, "polygon", "Polygon DOP", 1), (1000000007, "other", "Other", 1)]


@pytest.fixture
def cfg(config: dict[str, Any]) -> dict[str, Any]:
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {}}
    return config


async def seed(app: App) -> None:
    pool = app.db.pool
    for bare, role, title, days in GROUPS:
        await pool.execute("INSERT INTO rm_groups (group_tg_id, title, role) VALUES ($1, $2, $3)", bare, title, role)
        if days is None:
            continue
        chat = -(1000000000000 + bare)
        when = datetime.now(UTC) - timedelta(days=days)
        if role == "ww":
            await pool.execute("INSERT INTO orders_withdrawals (chat_id, msg_id, message_date, fields, source) "
                               "VALUES ($1, 1, $2, '{}', 'test')", chat, when)
        else:
            await pool.execute("INSERT INTO orders_deposit_messages (chat_id, msg_id, kind, message_date, fields, "
                               "source) VALUES ($1, 1, 'request', $2, '{}', 'test')", chat, when)


async def rm_app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> App:
    fake.add_chat(CHAT, "supergroup", "Rm", members=(ACCOUNT,))
    fake.chats[LOGS].members.add(ACCOUNT)
    modules = [RoleManagerModule({ADMIN: "admin"}), PlayersModule(), OrdersModule()]
    return await started(app_factory(cfg=cfg, modules=modules))


async def ask(fake: FakeTelegram, text: str) -> str:
    before = len(sent_by(fake, CHAT))
    fake.post(CHAT, ADMIN, text)
    await wait_for(lambda: len(sent_by(fake, CHAT)) > before, what=text)
    return sent_by(fake, CHAT)[-1][1]


def test_the_check_day_starts_at_one_msk() -> None:
    msk = active.ZONE
    assert active.check_day(datetime(2026, 12, 3, 0, 59, tzinfo=msk)).day == 2
    assert active.check_day(datetime(2026, 12, 3, 1, 0, tzinfo=msk)).day == 3
    assert active.check_day(datetime(2026, 12, 3, 23, 0, tzinfo=msk)).day == 3


async def test_status_by_the_cards_of_14_days_and_the_lists(app_factory: AppFactory, fake: FakeTelegram,
                                                           cfg: dict[str, Any]) -> None:
    app = await rm_app(app_factory, fake, cfg)
    await seed(app)
    mod = next(m for m in app.modules if isinstance(m, RoleManagerModule))
    await mod.periodic()  # the check of the day was not done yet: it runs at once
    state = {r["title"]: r["active"] for r in await app.db.pool.fetch("SELECT title, active FROM rm_groups")}
    assert state == {"Alpha DOP": True, "Beta DOP": False, "Gamma DOP": False, "Alpha WW": True, "Beta WW": False,
                     "Polygon DOP": False, "Other": False}  # Polygon and other roles have no status
    alpha_dop, alpha_ww = "1000000001 Alpha DOP (dop)", "1000000004 Alpha WW (ww)"
    assert (await ask(fake, "/rm list active")).splitlines() == ["Активные группы: 2", alpha_dop, alpha_ww]
    assert (await ask(fake, "/rm list dop active")).splitlines() == ["Активные группы dop: 1", alpha_dop]
    assert (await ask(fake, "/rm list ww active")).splitlines() == ["Активные группы ww: 1", alpha_ww]
    assert (await ask(fake, "/rm list polygon active")).startswith("Использование")
    # The report: logs, once for the check day; a task that deletes itself in 3 minutes with the priority 10.
    await wait_for(lambda: any("стали активными 2" in t for _, t in sent_by(fake, LOGS)), what="the report")
    row = await app.db.pool.fetchrow("SELECT delete_after_s, priority FROM outbound_tasks WHERE rule = 'rm.active'")
    assert (row["delete_after_s"], row["priority"]) == (180.0, 10)
    await mod.periodic()  # the same check day: nothing again
    assert await app.db.pool.fetchval("SELECT count(*) FROM rm_active_runs") == 1


async def test_a_group_loses_the_status_without_cards_and_it_is_reported(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await rm_app(app_factory, fake, cfg)
    await seed(app)
    pool = app.db.pool
    await active.refresh(pool)
    await pool.execute("UPDATE orders_deposit_messages SET message_date = now() - interval '15 days'")
    changes = await active.refresh(pool)
    assert [(r["title"], r["active"]) for r in changes] == [("Alpha DOP", False)]
    texts = active.report(datetime.now(active.ZONE).date(), changes)
    assert len(texts) == 1 and "Потеряли статус:" in texts[0] and "1000000001 Alpha DOP (dop)" in texts[0]
    await pool.execute("UPDATE rm_groups SET role = 'polygon' WHERE title = 'Alpha WW'")  # left the roles: no status
    assert [(r["title"], r["active"]) for r in await active.refresh(pool)] == [("Alpha WW", False)]
    assert await active.refresh(pool) == []  # no change: nothing to report


def test_a_long_report_is_split_by_the_size_of_a_message() -> None:
    rows = [{"group_tg_id": 1000000000 + i, "title": "Group " + "x" * 60, "role": "dop", "active": True}
            for i in range(120)]
    texts = active.report(datetime.now(active.ZONE).date(), rows)
    assert len(texts) > 1 and all(len(t) <= active.MESSAGE_CHARS + 120 for t in texts)
    assert sum(t.count("Group") for t in texts) == 120  # no group is dropped
