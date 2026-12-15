"""orders: normalized requisites, the banks of players with aliases, /orders banklist, the matching of a withdrawal
with the deposits given its requisites (D-ORDERS-13, D-ORDERS-14)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from autocash.core.app import App
from autocash.core.config.loader import bare_group_id
from autocash.modules.orders import orders_match, orders_paid
from autocash.modules.orders.orders_match import Card, Paid
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.orders.orders_tests.orders_test_live import BOT, live_cfg
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import sent_by, started, wait_for

WW = -1001000000202
DOP = -1001000000201
DOP_B = -1001000000203  # another kassa
ADMIN = 8001
LOGGROUP = -1001000000299  # the group wwlogs


def card(bank: str, code: str = "Ab1c") -> str:
    return (f"[ВЫВОД]\nПользователь: @p9001 TG: 9001\n\nПлатформа: 58\nID: 1234567890\nКод: {code}\n"
            f"Сумма вывода: 3 000\nМетод оплаты: СБП 1 000 - 3 000 000\nРеквизиты: +7 (900) 000-00-01\nБанк: {bank}")


async def orders_app(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> App:
    fake.add_chat(WW, "supergroup", "Hermes Cash WW", members=(ACCOUNT,))
    rm = RoleManagerModule({ADMIN: "admin"})
    app = await started(app_factory(cfg=live_cfg(config), modules=[rm, PlayersModule(), OrdersModule()]))
    await app.db.pool.execute("INSERT INTO rm_groups (group_tg_id, title, role) VALUES ($1, 'Hermes Cash WW', 'ww')",
                              bare_group_id(WW))
    app.store.directory.set_group(bare_group_id(WW), "ww")
    return app


async def test_requisites_have_one_normal_form(app_factory: AppFactory, fake: FakeTelegram,
                                               config: dict[str, Any]) -> None:
    app = await orders_app(app_factory, fake, config)
    norm = {t: await app.db.pool.fetchval("SELECT orders_req_norm($1)", t) for t in (
        "+7 (900) 123-45-67", "89001234567", "79001234567", "9001234567", "900 123 45 67",
        "2200 1234 5678 9012", "2200123456789012", "79001234567 Иванов И.", "Sberbank •••• 6434", "нет")}
    assert norm["+7 (900) 123-45-67"] == norm["89001234567"] == norm["79001234567"] == "79001234567"
    assert norm["9001234567"] == norm["900 123 45 67"] == norm["79001234567 Иванов И."] == "79001234567"
    assert norm["2200 1234 5678 9012"] == norm["2200123456789012"] == "2200123456789012"
    assert norm["Sberbank •••• 6434"] is None and norm["нет"] is None  # Top Pay is never matched


async def test_aliases_lead_to_one_bank(app_factory: AppFactory, fake: FakeTelegram,
                                        config: dict[str, Any]) -> None:
    app = await orders_app(app_factory, fake, config)
    bank = [await app.db.pool.fetchval("SELECT b.name FROM orders_banks b WHERE b.bank_id = orders_bank_of($1)", t)
            for t in ("Т-Банк", "т банк", "Тинькофф", "TINKOFF", "тбанк")]
    assert bank == ["Т-Банк"] * 5
    assert await app.db.pool.fetchval("SELECT orders_bank_of('тьанк')") is None


async def test_a_new_bank_is_asked_in_logs_and_an_answer_makes_it_an_alias(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app = await orders_app(app_factory, fake, config)
    fake.post(WW, BOT, card("Сбер"))  # a known bank: nothing to logs
    fake.post(WW, BOT, card("тьанк", "Xy2z"))
    await wait_for(lambda: any("Новый банк — «тьанк»" in t for _, t in sent_by(fake, LOGS)),
                   what="the notice of the new bank")
    pool = app.db.pool
    assert [r["name"] for r in await pool.fetch("SELECT name FROM orders_banks WHERE state = 'new'")] == ["тьанк"]
    assert not any("«Сбер»" in t for _, t in sent_by(fake, LOGS))
    notice = next(m for _, chat, t, m in fake.sent if chat == LOGS and "тьанк" in t)
    fake.post(LOGS, ADMIN, "тбанк", reply_to=notice)
    await wait_for(lambda: any("записан алиасом банка Т-Банк" in t for _, t in sent_by(fake, LOGS)),
                   what="the alias written")
    assert await pool.fetchval("SELECT b.name FROM orders_banks b WHERE b.bank_id = orders_bank_of('тьанк')") \
        == "Т-Банк"
    assert await pool.fetchval("SELECT state FROM orders_banks WHERE name = 'тьанк'") == "merged"
    fake.post(LOGS, ADMIN, "/orders banklist")
    await wait_for(lambda: any(t.startswith("Банки в выводах") for _, t in sent_by(fake, LOGS)), what="banklist")
    text = next(t for _, t in sent_by(fake, LOGS) if t.startswith("Банки в выводах"))
    assert "• Т-Банк — 1" in text and "• Сбербанк — 1" in text
    assert "тьанк" not in text and "Сбер\n" not in text  # no aliases


async def test_an_unknown_answer_keeps_the_new_bank(app_factory: AppFactory, fake: FakeTelegram,
                                                    config: dict[str, Any]) -> None:
    app = await orders_app(app_factory, fake, config)
    fake.post(WW, BOT, card("Кузнецкий"))
    await wait_for(lambda: any("Кузнецкий" in t for _, t in sent_by(fake, LOGS)), what="the notice")
    notice = next(m for _, chat, t, m in fake.sent if chat == LOGS and "Кузнецкий" in t)
    fake.post(LOGS, ADMIN, "какой-то банк", reply_to=notice)
    await wait_for(lambda: any("не алиас известного банка" in t for _, t in sent_by(fake, LOGS)), what="the refusal")
    assert await app.db.pool.fetchval("SELECT state FROM orders_banks WHERE name = 'Кузнецкий'") == "new"


# ---- the matching (pure walk) ------------------------------------------------------------------------------------
T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def c(n: int, amount: int, minutes: int) -> Card:
    return Card(-1, n, f"c{n}", Decimal(amount), T0 + timedelta(minutes=minutes), 1, "m")


def p(dep: int, amount: int, minutes: int, status: str = "success") -> Paid:
    return Paid(dep, T0 + timedelta(minutes=minutes), status, Decimal(amount))


def test_a_withdrawal_holds_its_requisite_until_paid_and_a_second_one_joins_it() -> None:
    cards = [c(1, 1000, 0), c(2, 500, 5), c(3, 2000, 60)]
    deposits = [p(10, 700, -5),  # before the withdrawal: nothing
                p(11, 600, 1), p(12, 300, 10, "open"), p(13, 900, 20),  # pay 1 + 2 together: 1 500
                p(14, 900, 30),  # the requisite is free: means nothing
                p(15, 2000, 61)]
    first = orders_match._walk("K", "7900", cards, deposits, (-1, 2))
    assert first is not None and [x.msg_id for x in first.cards] == [1, 2]
    assert first.amount == 1500 and first.paid == 1500 and first.full
    assert first.issued == [11, 12, 13] and first.paying == [11, 13]
    second = orders_match._walk("K", "7900", cards, deposits, (-1, 3))
    assert second is not None and second.issued == [15] and second.full


async def test_only_deposits_of_the_same_kassa_after_the_update_pay_a_withdrawal(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app = await orders_app(app_factory, fake, config)
    pool = app.db.pool
    for chat, title, role in ((WW, "Hermes Cash WW", "ww"), (DOP, "Hermes Cash DOP", "dop"),
                              (DOP_B, "Kamelot DOP", "dop")):
        await pool.execute("INSERT INTO orders_kassas (chat_id, title, kassa, role) VALUES ($1, $2, "
                           "orders_kassa_name($2), $3) ON CONFLICT (chat_id) DO NOTHING", chat, title, role)
    now = datetime.now(UTC)
    await pool.execute("UPDATE orders_match_settings SET since = $1", now - timedelta(hours=1))
    await pool.execute(
        "INSERT INTO orders_withdrawals (chat_id, msg_id, tg_id, mel_id, code, amount, requisites, result, "
        "message_date, fields, source) VALUES ($1, 1, 9001, '1', 'Ab1c', 3000, '8 900 000 00 01', 'success', $2, "
        "'{}', 'test'), ($1, 2, 9001, '1', 'Old1', 3000, '8 900 000 00 01', 'success', $3, '{}', 'test')",
        WW, now, now - timedelta(days=1))
    rows = [(1, DOP, "+79000000001", 2000), (2, DOP_B, "79000000001", 3000), (3, DOP, "79000000001", 1000),
            (4, DOP, "Sberbank •••• 0001", 500)]
    for dep, chat, req, amount in rows:
        await pool.execute(
            "INSERT INTO orders_deposits (deposit_id, chat_id, status, receipt_amount, requisite, requisite_at, "
            "requisite_kind) VALUES ($1, $2, 'success', $3, $4, $5, $6)", dep, chat, amount, req,
            now + timedelta(minutes=dep), "integration" if "•" in req else "cashier")
    group = await orders_match.group_of(pool, WW, 1)
    assert group is not None and group.reason is None
    assert group.issued == [1, 3] and group.paid == 3000 and group.full  # not kassa B, not Top Pay
    old = await orders_match.group_of(pool, WW, 2)
    assert old is not None and old.skip and old.reason == "заявка создана до обновления"


async def test_a_paid_group_gets_100_on_every_card_once_and_an_unpaid_one_nothing(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    """D-ORDERS-16: the sweep finds the paid withdrawals by itself; 💯 with the priority 8, once."""
    fake.add_chat(LOGGROUP, "supergroup", "WW logs", members=(ACCOUNT,))
    app = await orders_app(app_factory, fake, config)
    pool = app.db.pool
    for chat, title, role in ((WW, "Hermes Cash WW", "ww"), (DOP, "Hermes Cash DOP", "dop")):
        await pool.execute("INSERT INTO orders_kassas (chat_id, title, kassa, role) VALUES ($1, $2, "
                           "orders_kassa_name($2), $3) ON CONFLICT (chat_id) DO NOTHING", chat, title, role)
    now = datetime.now(UTC)
    await pool.execute("UPDATE orders_match_settings SET since = $1", now - timedelta(hours=1))
    # 3 000 + 5 000 on one requisite (one group), 4 000 on another requisite (paid 1 000 only)
    await pool.execute(
        "INSERT INTO orders_withdrawals (chat_id, msg_id, tg_id, mel_id, code, amount, requisites, result, "
        "message_date, fields, source) VALUES "
        "($1, 1, 9001, '1', 'Aa11', 3000, '+79000000001', 'success', $2, '{}', 'test'), "
        "($1, 2, 9002, '2', 'Bb22', 5000, '+79000000001', 'success', $2, '{}', 'test'), "
        "($1, 3, 9003, '3', 'Cc33', 4000, '+79000000003', 'success', $2, '{}', 'test')", WW, now)
    for dep, req, amount in ((1, "79000000001", 5000), (2, "79000000003", 1000)):
        await pool.execute(
            "INSERT INTO orders_deposits (deposit_id, chat_id, status, receipt_amount, requisite, requisite_at, "
            "requisite_kind) VALUES ($1, $2, 'success', $3, $4, $5, 'cashier')", dep, DOP, amount, req,
            now + timedelta(minutes=1))
    app.store.directory.set_group(bare_group_id(LOGGROUP), "wwlogs")
    for dep in (1, 4):
        await pool.execute(
            "INSERT INTO orders_deposit_messages (chat_id, msg_id, deposit_id, kind, message_date, fields, source) "
            "VALUES ($1, $2, $3, 'request', $4, '{}', 'test')", DOP, 500 + dep, dep, now)
    await pool.execute(  # the card with the receipt is the link (customer 2026-12-04); without one - the triangle
        "INSERT INTO orders_deposit_messages (chat_id, msg_id, deposit_id, kind, message_date, fields, source) "
        "VALUES ($1, 601, 1, 'receipt', $2, '{}', 'test')", DOP, now - timedelta(minutes=1))
    mod = next(m for m in app.modules if isinstance(m, OrdersModule))
    await pool.execute("UPDATE orders_paid_sweep SET last_at = NULL")  # the periodic pass may have run already
    assert await orders_paid.sweep(mod.svc, "orders", mod.cfg()) == 0  # 5 000 of 8 000: not yet
    await pool.execute(
        "INSERT INTO orders_deposits (deposit_id, chat_id, status, receipt_amount, requisite, requisite_at, "
        "requisite_kind) VALUES (4, $1, 'success', 3000, '79000000001', $2, 'cashier')", DOP,
        now + timedelta(minutes=2))
    assert await orders_paid.sweep(mod.svc, "orders", mod.cfg()) == 2
    assert await orders_paid.sweep(mod.svc, "orders", mod.cfg()) == 0  # once
    rows = await pool.fetch("SELECT chat_id, target_msg_id, text, priority FROM outbound_tasks "
                            "WHERE rule = 'orders_paid' ORDER BY target_msg_id")
    assert [(r["chat_id"], r["target_msg_id"], r["text"], r["priority"]) for r in rows] == [
        (WW, 1, "💯", 8), (WW, 2, "💯", 8)]
    paid = await pool.fetchrow("SELECT amount, paid, deposit_ids FROM orders_paid WHERE msg_id = 2")
    assert (paid["amount"], paid["paid"], list(paid["deposit_ids"])) == (8000, 8000, [1, 4])
    # the log of the closed withdrawals (D-ORDERS-17): one per card, the paying deposits are links to the DOP cards
    logs = await pool.fetch("SELECT chat_id, text, entities, priority FROM outbound_tasks "
                            "WHERE rule = 'orders_paid_log' ORDER BY dedup_key")
    # the card as in sup / failcheck (D-ORDERS-24): the code - a link to the withdrawal, the receipts, the closing
    assert [(r["chat_id"], r["priority"]) for r in logs] == [(LOGGROUP, 10), (LOGGROUP, 10)]
    first = logs[0]["text"].split("\n")
    assert first[0].startswith("Заявка Aa11 · Hermes Cash · "), first
    assert first[1].startswith("1 [") and first[2].startswith("4 [3000] - "), first
    assert first[3].startswith("Закрыто за "), first
    assert logs[1]["text"].startswith("Заявка Bb22 · ")
    ents = logs[0]["entities"] if isinstance(logs[0]["entities"], list) else json.loads(logs[0]["entities"])
    assert [e["url"] for e in ents] == [f"https://t.me/c/{bare_group_id(WW)}/1",
                                        f"https://t.me/c/{bare_group_id(DOP)}/601",
                                        f"https://t.me/c/{bare_group_id(DOP)}/504"]


def test_the_closing_time_and_the_amounts_of_the_log() -> None:
    assert orders_paid.closed_in(48 * 60) == "48 минут"
    assert orders_paid.closed_in(2 * 86400 + 3 * 3600 + 5 * 60) == "2 дня 3 часа 5 минут"
    assert orders_paid.closed_in(86400 + 21 * 60) == "1 день 21 минуту"
    assert orders_paid.closed_in(11 * 3600) == "11 часов"
    assert orders_paid.closed_in(20) == "меньше минуты"
    assert (orders_paid.money(Decimal("1500.00")), orders_paid.money(Decimal("1500.5"))) == ("1500", "1500.50")
