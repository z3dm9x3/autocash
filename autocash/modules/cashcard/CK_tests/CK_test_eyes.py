"""CK: 👀 of a pool account on a request card -> the group sup; taken back -> deleted (D-CK-6)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from autocash.modules.cashcard.CK_tests.CK_test_cashcard import SUP, card_of, ck_app, deleted
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import wait_for

DOP = -1001000000601
WW = -1001000000602
BOT = 7185799444
EYES: dict[int, tuple[str, ...]] = {ACCOUNT: ("👀",)}
NONE: dict[int, tuple[str, ...]] = {ACCOUNT: ()}


async def test_eyes_on_a_deposit_make_one_card_and_off_from_all_cards_delete_it(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app = await ck_app(app_factory, fake, config)
    fake.add_chat(DOP, "supergroup", "Kassa DOP", members=(ACCOUNT,))
    triangle = fake.post(DOP, BOT, "[ДЕПОЗИТ ТРЕУГОЛЬНИК] 1537000")
    receipt = fake.post(DOP, BOT, "[ДЕПОЗИТ] 1537000 чек")
    pool = app.db.pool
    await pool.execute("INSERT INTO orders_deposits (deposit_id, chat_id, status, amount, mel_id, tg_id, method) "
                       "VALUES (1537000, $1, 'receipt', 2500, '1881400183', 8955323130, 'Pulpy')", DOP)
    for msg, kind in ((triangle, "request"), (receipt, "receipt")):
        await pool.execute(
            "INSERT INTO orders_deposit_messages (chat_id, msg_id, deposit_id, kind, message_date, fields, source) "
            "VALUES ($1, $2, 1537000, $3, $4, '{}', 'test')", DOP, msg.id_for(ACCOUNT), kind, datetime.now(UTC))

    fake.set_reactions(triangle, 1, EYES)
    await wait_for(lambda: card_of(fake, SUP, 1537000) is not None, timeout=30, what="the card in sup")
    card_msg, text = card_of(fake, SUP, 1537000) or (0, "")
    assert "MelID: 1881400183" in text and "Касса: Pulpy" in text and "Сумма: 2500" in text
    fake.set_reactions(receipt, 1, EYES)  # the same deposit: no second card
    fake.set_reactions(triangle, 1, NONE)  # the receipt still has 👀: the card stays
    await app.idle()
    assert sum(1 for _, c, t, _ in fake.sent if c == SUP and "Заявка: 1537000" in t) == 1
    assert not deleted(fake, SUP, card_msg)
    assert await pool.fetchval("SELECT count(*) FROM ck_eyes_marks") == 1

    fake.set_reactions(receipt, 0, NONE)
    await wait_for(lambda: deleted(fake, SUP, card_msg), timeout=30, what="the card deleted")
    row = await pool.fetchrow("SELECT removed_at, closed_at FROM ck_cards WHERE deposit_id = 1537000")
    assert row["removed_at"] is not None and row["closed_at"] is not None

    fake.set_reactions(receipt, 1, EYES)  # 👀 again: the card comes back as a new message
    await wait_for(lambda: sum(1 for _, c, t, _ in fake.sent if c == SUP and "Заявка: 1537000" in t) == 2,
                   timeout=30, what="the card again")


async def test_eyes_of_anyone_on_a_withdrawal_make_a_card_and_off_delete_it(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app = await ck_app(app_factory, fake, config)
    fake.add_chat(WW, "supergroup", "Kassa WW", members=(ACCOUNT,))
    card = fake.post(WW, BOT, "[ВЫВОД] Aa11")
    await app.db.pool.execute(
        "INSERT INTO orders_withdrawals (chat_id, msg_id, code, mel_id, tg_id, amount, method, message_date, fields, "
        "source) VALUES ($1, $2, 'Aa11', '777', 555, 900, 'Kassa WW', now(), '{}', 'test')", WW, card.id_for(ACCOUNT))
    fake.set_reactions(card, 1, NONE, emoji={"👀": 1})  # a person's 👀, not of the pool (D-CK-7)
    await wait_for(lambda: card_of_text(fake, "Заявка: Aa11") is not None, timeout=30, what="the card in sup")
    msg_id, text = card_of_text(fake, "Заявка: Aa11") or (0, "")
    assert text == "MelID: 777\nTGID: 555\nВывод\nКасса: Kassa WW\nЗаявка: Aa11\nСумма: 900.00"
    assert not fake.forwards
    fake.set_reactions(card, 0, NONE, emoji={})
    await wait_for(lambda: deleted(fake, SUP, msg_id), timeout=30, what="the card deleted")


def card_of_text(fake: FakeTelegram, part: str) -> tuple[int, str] | None:
    return next(((m, t) for _, c, t, m in fake.sent if c == SUP and part in t), None)


async def test_other_reactions_and_unknown_messages_do_nothing(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app = await ck_app(app_factory, fake, config)
    fake.add_chat(DOP, "supergroup", "Kassa DOP", members=(ACCOUNT,))
    msg = fake.post(DOP, BOT, "просто сообщение")
    fake.set_reactions(msg, 1, EYES)  # not a request card
    fake.set_reactions(msg, 1, {ACCOUNT: ("👍",)})
    await app.idle()
    assert await app.db.pool.fetchval("SELECT count(*) FROM ck_eyes") == 0
    assert not [t for _, c, t, _ in fake.sent if c == SUP and "Заявка" in t]


async def test_eyes_on_the_twins_of_a_basic_group_make_one_card(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    """A basic group numbers its messages per account: the same withdrawal is stored twice (D-ORDERS-19). 👀 seen
    on both copies is one request - one card; off from both - deleted."""
    app = await ck_app(app_factory, fake, config)
    fake.add_chat(WW, "supergroup", "Kassa WW", members=(ACCOUNT,))
    one, two = fake.post(WW, BOT, "[ВЫВОД] mQ75"), fake.post(WW, BOT, "[ВЫВОД] mQ75 (копия второго аккаунта)")
    for msg in (one, two):
        await app.db.pool.execute(
            "INSERT INTO orders_withdrawals (chat_id, msg_id, code, mel_id, tg_id, amount, method, message_date, "
            "fields, source) VALUES ($1, $2, 'mQ75', '1901475551', 555, 5000, 'Kassa WW', '2026-12-04 22:44:41+00', "
            "'{}', 'live')", WW, msg.id_for(ACCOUNT))
    fake.set_reactions(one, 1, NONE, emoji={"👀": 1})
    fake.set_reactions(two, 1, NONE, emoji={"👀": 1})
    await wait_for(lambda: card_of_text(fake, "Заявка: mQ75") is not None, timeout=30, what="the card in sup")
    await app.idle()
    assert sum(1 for _, c, t, _ in fake.sent if c == SUP and "Заявка: mQ75" in t) == 1
    assert await app.db.pool.fetchval("SELECT count(*) FROM ck_cards WHERE code = 'mQ75'") == 1
    msg_id = (card_of_text(fake, "Заявка: mQ75") or (0, ""))[0]
    fake.set_reactions(one, 0, NONE, emoji={})
    await app.idle()
    assert not deleted(fake, SUP, msg_id)  # the other copy still has 👀
    fake.set_reactions(two, 0, NONE, emoji={})
    await wait_for(lambda: deleted(fake, SUP, msg_id), timeout=30, what="the card deleted")


async def test_a_twin_recorded_after_the_card_does_not_keep_the_card(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    """The copy with the smaller number comes into orders after the card was made: the main of the twins moves, the
    card still goes with its 👀 (D-CK-20, vqAH)."""
    app = await ck_app(app_factory, fake, config)
    fake.add_chat(WW, "supergroup", "Kassa WW", members=(ACCOUNT,))
    early, late = fake.post(WW, BOT, "[ВЫВОД] vqAH (копия)"), fake.post(WW, BOT, "[ВЫВОД] vqAH")

    async def record(msg_id: int) -> None:
        await app.db.pool.execute(
            "INSERT INTO orders_withdrawals (chat_id, msg_id, code, mel_id, tg_id, amount, method, message_date, "
            "fields, source) VALUES ($1, $2, 'vqAH', '1843314989', 555, 5000, 'Kassa WW', "
            "'2026-12-18 13:00:00+00', '{}', 'live')", WW, msg_id)

    await record(late.id_for(ACCOUNT))
    fake.set_reactions(late, 1, NONE, emoji={"👀": 1})
    await wait_for(lambda: card_of_text(fake, "Заявка: vqAH") is not None, timeout=30, what="the card in sup")
    await app.idle()
    msg_id = (card_of_text(fake, "Заявка: vqAH") or (0, ""))[0]
    await record(early.id_for(ACCOUNT))
    fake.set_reactions(late, 0, NONE, emoji={})
    await wait_for(lambda: deleted(fake, SUP, msg_id), timeout=30, what="the card deleted")


async def test_ok_of_a_pool_account_takes_back_the_reactions_then_itself(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    """👌 of an account of the pool on a request: the reactions of the pool on every message of the request are taken
    back with the lowest priority, the 👌 itself last (D-CK-18)."""
    app = await ck_app(app_factory, fake, config)
    fake.add_chat(DOP, "supergroup", "Kassa DOP", members=(ACCOUNT,))
    triangle = fake.post(DOP, BOT, "[ДЕПОЗИТ ТРЕУГОЛЬНИК] 1537001")
    receipt = fake.post(DOP, BOT, "[ДЕПОЗИТ] 1537001 чек")
    pool = app.db.pool
    await pool.execute("INSERT INTO orders_deposits (deposit_id, chat_id, status, amount, mel_id, tg_id, method) "
                       "VALUES (1537001, $1, 'receipt', 2500, '1881400183', 8955323130, 'Pulpy')", DOP)
    for msg, kind in ((triangle, "request"), (receipt, "receipt")):
        await pool.execute(
            "INSERT INTO orders_deposit_messages (chat_id, msg_id, deposit_id, kind, message_date, fields, source) "
            "VALUES ($1, $2, 1537001, $3, $4, '{}', 'test')", DOP, msg.id_for(ACCOUNT), kind, datetime.now(UTC))
    fake.set_reactions(triangle, 1, EYES)
    await wait_for(lambda: card_of(fake, SUP, 1537001) is not None, timeout=30, what="the card in sup")

    fake.set_reactions(receipt, 1, {ACCOUNT: ("👌",)})
    t, r = triangle.id_for(ACCOUNT), receipt.id_for(ACCOUNT)
    await wait_for(lambda: (ACCOUNT, DOP, r, "-") in fake.reactions, timeout=30, what="the 👌 taken back")
    assert fake.reactions == [(ACCOUNT, DOP, t, "-"), (ACCOUNT, DOP, r, "-")]
    assert await pool.fetchval("SELECT max(priority) FROM outbound_tasks WHERE rule = 'ck.ok'") == 20
    # Telegram says nothing of the reactions taken back by the account itself: the card goes anyway (G4bH).
    card_msg = (card_of(fake, SUP, 1537001) or (0, ""))[0]
    await wait_for(lambda: deleted(fake, SUP, card_msg), timeout=30, what="the card deleted")
