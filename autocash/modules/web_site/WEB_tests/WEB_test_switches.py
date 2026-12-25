"""The switch registry of the core (D-CORE-1) and the data of the kassa site that use it (D-WEB-4), on a real
PostgreSQL: the default, `set` with its card, a change from outside (the site) read again with the same card, a
switch the site may not change, the list of the tab «Переключатели», the counter of the orders of the day."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from autocash.core import switches as registry
from autocash.core.app import App
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from autocash.web.kassa_site import data
from tests.conftest import LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import sent_by, started, wait_for

DEV = 8002


async def reg_app(app_factory: AppFactory, config: dict[str, Any]) -> App:
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {}}
    return await started(app_factory(cfg=config, modules=[RoleManagerModule({DEV: "dev"}), PlayersModule(),
                                                          OrdersModule()]))


def in_logs(fake: FakeTelegram, text: str) -> bool:
    return any(text in t for _, t in sent_by(fake, LOGS))


async def test_default_set_and_a_change_from_outside(app_factory: AppFactory, fake: FakeTelegram,
                                                     config: dict[str, Any]) -> None:
    app = await reg_app(app_factory, config)
    sw = app.switches
    assert not sw.is_on("rq")  # orders registered /rq: off by default (D-ORDERS-29)
    first = await sw.register("demo", title="Демо", default=True, module="Ядро")
    assert first.on and sw.is_on("demo") and first.changed_by is None
    again = await sw.register("demo", title="Демо 2", default=False, initial=False)  # a row is kept as it is
    assert again.on and again.title == "Демо 2"
    seen: list[bool] = []
    sw.listen("demo", lambda s: seen.append(s.on))

    assert await sw.set("demo", False, DEV) is True
    assert await sw.set("demo", False, DEV) is False  # nothing changed: no card
    row = await app.db.pool.fetchrow("SELECT * FROM switches WHERE name = 'demo'")
    assert (row["is_on"], row["changed_by"], row["command"]) == (False, str(DEV), "/demo")
    await wait_for(lambda: in_logs(fake, "[Ядро] ⚠️ Демо 2 — выключено"), timeout=30, what="the card of set")

    # the site writes the row through a read-only connection; Autocash reads it again and tells logs
    async with app.db.pool.acquire() as con:
        await con.execute("SET default_transaction_read_only = on")
        try:
            assert await registry.write(con, "demo", True, "site:dmitry") is True
            assert await registry.write(con, "demo", True, "site:dmitry") is False  # already on
        finally:
            await con.execute("SET default_transaction_read_only = off")
    assert not sw.is_on("demo")  # memory until the re-read
    changed = await sw.refresh()
    assert [s.name for s in changed] == ["demo"] and sw.is_on("demo") and seen == [False, True]
    assert sw.get("demo") is not None and sw.get("demo").changed_by == "site:dmitry"  # type: ignore[union-attr]
    await wait_for(lambda: in_logs(fake, "[Ядро] ✅ Демо 2 — включено"), timeout=30, what="the card of the site")
    assert in_logs(fake, "site:dmitry")
    assert await sw.refresh() == []  # read again: nothing new

    # a new function: the site only, the card names no command (D-CORE-4)
    quiet = await sw.register("quiet", title="Новая", command="")
    assert (quiet.command, quiet.on, quiet.site) == ("", False, True) and "команда" not in str(registry.card(quiet))
    assert "команда" in str(registry.card(again))

    # a switch the site may not change
    await sw.register("locked", title="Замок", default=True, site=False)
    async with app.db.pool.acquire() as con:
        assert await registry.write(con, "locked", False, "site:dmitry") is False
    assert await app.db.pool.fetchval("SELECT is_on FROM switches WHERE name = 'locked'") is True


async def test_the_registry_without_a_database() -> None:
    sw = registry.Switches()
    await sw.register("x", title="X", default=False)
    assert not sw.is_on("x") and not sw.is_on("unknown")
    assert await sw.set("x", True, "test") and sw.is_on("x") and sw.since("x") is not None
    assert await sw.refresh() == []


async def test_the_site_lists_and_toggles_the_switches_and_counts_the_orders_of_the_day(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app = await reg_app(app_factory, config)
    await app.switches.register("web", title="Сайт касс", default=False, site=False, module="WEB")
    board = data.BoardData(app.db.pool)
    rows = await board.switches()
    assert [r["title"] for r in rows] == ["Реквесты игрокам", "Сайт касс"]  # by title
    rq = rows[0]
    assert (rq["name"], rq["command"], rq["on"], rq["site"], rq["by"]) == ("rq", "/rq", False, True, None)
    assert await board.set_switch("rq", True, "dmitry")
    assert not await board.set_switch("web", True, "dmitry")  # /web is not changed from the site
    await app.switches.refresh()
    assert app.switches.is_on("rq") and not app.switches.is_on("web")
    assert (await board.switches())[0]["by"] == "site:dmitry"

    now = datetime.now(UTC)
    yesterday = now - timedelta(days=2)
    for dep, status, at in ((1, "success", now), (2, "rejected", now), (3, "cancelled", now), (4, "open", now),
                            (5, "receipt", now), (6, "success", yesterday)):
        await app.db.pool.execute("INSERT INTO orders_deposits (deposit_id, status, created_at) VALUES ($1, $2, $3)",
                                  dep, status, at)
    for msg, chat, at in ((1, -4001, now), (2, -4001, now), (3, -1001000000301, now), (4, -4001, yesterday)):
        await app.db.pool.execute(
            "INSERT INTO orders_withdrawals (chat_id, msg_id, code, message_date, fields, source) "
            "VALUES ($1, $2, $3, $4, $5::jsonb, 'live')", chat, msg, "A1" if msg < 3 else f"C{msg}", at,
            json.dumps({}))
    counter = await board.counter()
    # 1 and 2 are the twins of one card of a basic group: one withdrawal
    assert counter == {"deposits": 5, "success": 1, "rejected": 2, "in_work": 2, "withdrawals": 2}
