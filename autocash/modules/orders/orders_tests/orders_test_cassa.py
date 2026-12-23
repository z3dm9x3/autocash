"""orders: the kassas (D-ORDERS-20) - a group finds its kassa by any name of it, an unknown name makes a new kassa
announced in logs once, a kassa joins the deposits and the withdrawals of all its groups, its card."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from autocash.modules.orders import orders_cassa, orders_match
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.orders.orders_tests.orders_test_banks import orders_app
from autocash.modules.orders.ORS import ORS_stat
from tests.conftest import LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import sent_by, wait_for

DOP = -1001000000301
WW = -1001000000302
OTHER = -1001000000303
POLY = -1001000000304
SUPPORT = -1001000000305


async def group(pool: Any, chat: int, title: str, role: str, **extra: Any) -> None:
    cols = "".join(f", {k}" for k in extra)
    vals = "".join(f", ${i}" for i in range(5, 5 + len(extra)))
    await pool.execute(f"INSERT INTO orders_kassas (chat_id, title, kassa, role{cols}) "
                       f"VALUES ($1, $2, orders_kassa_name($3), $4{vals})", chat, title, title, role, *extra.values())


async def cassa(pool: Any, *names: str) -> int:
    cid = int(await pool.fetchval("INSERT INTO orders_cassa (announced_at) VALUES (now()) RETURNING cassa_id"))
    for pos, n in enumerate(names, 1):
        await pool.execute("INSERT INTO orders_cassa_names (cassa_id, pos, name) VALUES ($1, $2, $3)", cid, pos, n)
    return cid


async def test_the_dop_and_the_ww_of_one_kassa_named_differently_are_one_kassa(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app = await orders_app(app_factory, fake, config)
    pool = app.db.pool
    misuta = await cassa(pool, "Misuta", "Misutaaa")
    await group(pool, DOP, "Misuta DOP", "dop")
    await group(pool, WW, "Misutaaa WW", "ww")
    rows = {r["chat_id"]: (r["cassa_id"], r["kassa"]) for r in await pool.fetch(
        "SELECT chat_id, cassa_id, kassa FROM orders_kassas WHERE chat_id = ANY($1::bigint[])", [DOP, WW])}
    assert rows == {DOP: (misuta, "Misuta"), WW: (misuta, "Misuta")}
    # A withdrawal of the WW is paid by the deposits of the DOP of the same kassa.
    now = datetime.now(UTC)
    await pool.execute("UPDATE orders_match_settings SET since = $1", now - timedelta(hours=1))
    await pool.execute(
        "INSERT INTO orders_withdrawals (chat_id, msg_id, tg_id, mel_id, code, amount, requisites, result, "
        "message_date, fields, source) VALUES ($1, 1, 9001, '1', 'Ab1c', 1000, '89000000001', 'success', $2, "
        "'{}', 'test')", WW, now)
    await pool.execute(
        "INSERT INTO orders_deposits (deposit_id, chat_id, status, receipt_amount, requisite, requisite_at, "
        "requisite_kind, created_at) VALUES (1, $1, 'success', 1000, '+79000000001', $2, 'cashier', $2)",
        DOP, now + timedelta(minutes=1))
    paid = await orders_match.group_of(pool, WW, 1)
    assert paid is not None and paid.reason is None and paid.issued == [1] and paid.full
    # /stat finds the kassa by any of its names.
    assert (await ORS_stat.find_kassa(pool, "misutaaa"))[0] == "Misuta"
    card = await pool.fetchrow("SELECT * FROM orders_cassa_card WHERE cassa_id = $1", misuta)
    assert card["names"] == "Misuta, Misutaaa" and card["dop"] == str(DOP) and card["ww"] == str(WW)
    assert card["active"] and card["geo"] == "Россия" and card["currency"] == "RUB" and card["types"] == ["RC"]


async def test_an_unknown_name_makes_a_kassa_announced_in_logs_once(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app = await orders_app(app_factory, fake, config)
    pool = app.db.pool
    await group(pool, DOP, "Nova Kassa DOP", "dop")
    await group(pool, WW, "NOVA KASSA WW", "ww")  # another case and spaces: the same name
    ids = {r["cassa_id"] for r in await pool.fetch(
        "SELECT cassa_id FROM orders_kassas WHERE chat_id = ANY($1::bigint[])", [DOP, WW])}
    assert len(ids) == 1 and None not in ids
    mod = next(m for m in app.modules if isinstance(m, OrdersModule))
    await orders_cassa.announce(mod.svc, "orders")  # the periodic pass may have run already: 0 or 1
    assert await orders_cassa.announce(mod.svc, "orders") == 0  # once
    await wait_for(lambda: any("Новая касса" in t and "Nova Kassa" in t for _, t in sent_by(fake, LOGS)),
                   what="the card of the new kassa")
    assert sum("Новая касса" in t and "Nova Kassa" in t for _, t in sent_by(fake, LOGS)) == 1
    assert await pool.fetchval("SELECT announced_at IS NOT NULL FROM orders_cassa WHERE cassa_id = $1", ids.pop())


async def test_polygon_and_not_kassa_groups_have_no_kassa_and_a_new_main_name_reaches_the_groups(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app = await orders_app(app_factory, fake, config)
    pool = app.db.pool
    await group(pool, POLY, "Полигон main DOP", "polygon")
    await group(pool, SUPPORT, "Support WW", "ww", no_cassa=True)
    assert await pool.fetchval("SELECT count(*) FROM orders_kassas WHERE chat_id = ANY($1::bigint[]) "
                               "AND cassa_id IS NOT NULL", [POLY, SUPPORT]) == 0
    blade = await cassa(pool, "Blade")
    await group(pool, OTHER, "Blade Dop", "dop")
    await pool.execute("UPDATE orders_cassa_names SET name = 'Blade Pay' WHERE cassa_id = $1 AND pos = 1", blade)
    assert await pool.fetchval("SELECT kassa FROM orders_kassas WHERE chat_id = $1", OTHER) == "Blade Pay"
    assert await pool.fetchval("SELECT active FROM orders_cassa_card WHERE cassa_id = $1", blade) is False


async def test_a_prefix_name_takes_the_dop_groups_with_an_addition(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app = await orders_app(app_factory, fake, config)
    pool = app.db.pool
    favorit = await cassa(pool, "Favorit", "Favorit Cash")
    await pool.execute("UPDATE orders_cassa_names SET prefix = true WHERE key = 'favorit'")
    vip = await cassa(pool, "Favorit VIP")  # an exact name of another kassa wins
    for chat, title, role in ((DOP, "Favorit-4 DOP", "dop"), (POLY, "FAVORIT night dop", "dop"),
                              (OTHER, "Favorit VIP DOP", "dop"), (WW, "Favorit Cash WW", "ww"),
                              (SUPPORT, "Favorit-4 WW", "ww")):
        await group(pool, chat, title, role)
    rows = {r["chat_id"]: (r["cassa_id"], r["kassa"]) for r in await pool.fetch(
        "SELECT chat_id, cassa_id, kassa FROM orders_kassas")}
    assert rows[DOP] == rows[POLY] == rows[WW] == (favorit, "Favorit")
    assert rows[OTHER] == (vip, "Favorit VIP")
    assert rows[SUPPORT][0] not in (favorit, vip)  # a WW group: by an exact name only
