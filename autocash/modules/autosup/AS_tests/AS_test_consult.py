"""AS: the consultations (D-AS-16, D-TS-13, customer 2026-12-02) on the fake Telegram - a deposit in success, a deposit
within 30 min of its receipt, a withdrawal within 48 h of its ✅, «как вывести»; the farewell, the new question after
the extra question, the category found by a later message, the operator's phrases and the 15 s of silence.
"""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from autocash.modules.autosup.AS_flow import parse_date
from autocash.modules.autosup.AS_module import ASConfig
from autocash.modules.autosup.AS_tests.AS_test_flow import (
    ASK_RECEIPT,
    CONFIRM,
    DOPG,
    KNOWN,
    KNOWN_MEL,
    WWG,
    appeal,
    asked,
    deposit,
    stage_is,
    to,
    withdrawal,
    ww_app,
)
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import wait_for

C = ASConfig()


@pytest.fixture
def cfg(config: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    folder = tmp_path / "accounts" / f"acc_{ACCOUNT} test"
    folder.mkdir(parents=True)
    (folder / "account.yaml").write_text('work_hours: "00:00-24:00"\n', encoding="utf-8")
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {},
                         "autosup": {"config": {"default_enabled": True, "ask_amount_date": True,
                                                "reply_wait_s": 0.3, "grace_s": 1.0, "open_wait_s": 0.3,
                                                "greetings": ["Здравствуйте!"], "more_after_minutes": 1.0 / 60,
                                                "accounts_dir": str(tmp_path / "accounts")}},
                         "ticket_system": {"config": {"burst_s": 1.0}}}
    return config


async def row(app: Any) -> Any:
    return await app.db.pool.fetchrow("SELECT id, stage, status, class, case_type, is_open, close_reason "
                                      "FROM ts_appeals WHERE tg_id = $1 ORDER BY id DESC LIMIT 1", KNOWN)


async def closed(app: Any) -> bool:
    r = await row(app)
    return r is not None and not r["is_open"]


async def test_a_deposit_in_success_gets_the_factage_then_thanks_close_it(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    card_id = await deposit(app, fake, 31415, 5000, status="success")
    fake.post(KNOWN, KNOWN, f"где мой депозит? {KNOWN_MEL}")
    # The only deposit of the last 2 hours is offered at once - no receipt is asked.
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the deposit offered")
    assert [src for _, chat, _, src, _ in fake.forwards if chat == KNOWN] == [card_id]
    fake.post(KNOWN, KNOWN, "да")
    await wait_for(lambda: stage_is(app, KNOWN, "D-solved"), what="D-solved")
    await wait_for(lambda: asked(fake, KNOWN, C.d_solved_text), what="the factage")
    r = await row(app)
    assert (r["class"], r["case_type"]) == ("consultation", "Депозит успех")
    fake.post(KNOWN, KNOWN, "спасибо")
    await wait_for(lambda: closed(app), what="closed")
    r = await row(app)
    assert (r["stage"], r["status"], r["close_reason"]) == ("F-bye", "done", "bye")
    await wait_for(lambda: any(any(t.endswith(b) for b in C.bye_texts) for t in to(fake, KNOWN)), what="the farewell")


async def test_a_deposit_within_30_minutes_of_its_receipt_gets_the_term(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    await deposit(app, fake, 31415, 5000, status="receipt", triangle=False)
    await app.db.pool.execute("UPDATE orders_deposits SET receipt_at = now() - interval '10 minutes'")
    fake.post(KNOWN, KNOWN, f"пополнил, не пришло {KNOWN_MEL}")
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the deposit offered")
    fake.post(KNOWN, KNOWN, "да")
    await wait_for(lambda: asked(fake, KNOWN, C.d_wait_text), what="the term of a deposit")
    r = await row(app)
    assert (r["stage"], r["class"], r["case_type"]) == ("D-wait", "consultation", "Депозит до 30 мин")
    # The deposit is watched: ✅ -> «Успешно зачислено», then the extra question (D-AS-17).
    await asyncio.sleep(1.0)
    assert (await row(app))["stage"] == "D-wait"
    await app.db.pool.execute("UPDATE orders_deposits SET status = 'success', final_at = now()")
    await wait_for(lambda: asked(fake, KNOWN, C.d_credited_text), what="«Успешно зачислено»")
    await wait_for(lambda: stage_is(app, KNOWN, "F-more"), what="F-more")


async def test_a_deposit_over_25_minutes_is_stuck(app_factory: AppFactory, fake: FakeTelegram,
                                                      cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    await deposit(app, fake, 31415, 5000, status="receipt", triangle=False)
    await app.db.pool.execute("UPDATE orders_deposits SET receipt_at = now() - interval '40 minutes'")
    fake.post(KNOWN, KNOWN, f"пополнил, не пришло {KNOWN_MEL}")
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the deposit offered")
    fake.post(KNOWN, KNOWN, "да")
    await wait_for(lambda: stage_is(app, KNOWN, "D-stuck"), what="D-stuck")
    r = await row(app)
    assert (r["class"], r["case_type"]) == ("problem", "Депозит 30+")


async def test_a_withdrawal_within_48_hours_of_its_tick_gets_the_term(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    await withdrawal(app, fake, WWG, tg=KNOWN, mel=KNOWN_MEL, code="Ab1c", success=True)
    fake.post(KNOWN, KNOWN, f"вывод не пришёл {KNOWN_MEL}")
    # The only withdrawal of the last days is offered without the code.
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the withdrawal offered")
    assert not asked(fake, KNOWN, C.ww_code_text)
    fake.post(KNOWN, KNOWN, "да")
    await wait_for(lambda: stage_is(app, KNOWN, "W-wait"), what="W-wait")
    r = await row(app)
    assert (r["class"], r["case_type"]) == ("consultation", "Вывод до 48 ч")
    await wait_for(lambda: asked(fake, KNOWN, C.ww_wait_text), what="the term of a withdrawal")


async def test_how_to_withdraw_is_answered_without_the_id_then_no_closes(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    fake.post(KNOWN, KNOWN, "Здравствуйте, подскажите как вывести деньги?")
    await wait_for(lambda: asked(fake, KNOWN, C.ww_how_text), what="the factage «как вывести»")
    assert not asked(fake, KNOWN, C.open_ask_id_ww_text)
    r = await row(app)
    assert (r["stage"], r["class"], r["case_type"]) == ("W-how", "consultation", "Как вывести")
    await wait_for(lambda: asked(fake, KNOWN, C.more_texts[0]), what="the extra question")
    fake.post(KNOWN, KNOWN, "нет, спасибо")
    await wait_for(lambda: closed(app), what="closed")
    assert (await row(app))["status"] == "done"


async def test_how_to_withdraw_with_a_problem_is_not_a_consultation(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    fake.post(KNOWN, KNOWN, "как вывести? деньги до сих пор не пришли")
    await wait_for(lambda: asked(fake, KNOWN, C.open_ask_id_ww_text), what="the ID")
    assert not asked(fake, KNOWN, C.ww_how_text)
    assert (await row(app))["stage"] == "ID"


async def test_a_new_question_after_the_extra_question_is_a_new_appeal(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    fake.post(KNOWN, KNOWN, "как вывести?")
    await wait_for(lambda: stage_is(app, KNOWN, "F-more"), what="F-more")
    first = (await row(app))["id"]
    fake.post(KNOWN, KNOWN, "а депозит у меня не пришёл")
    await wait_for(lambda: app.db.pool.fetchval("SELECT count(*) = 2 FROM ts_appeals WHERE tg_id = $1", KNOWN),
                   what="the new appeal")
    old = await app.db.pool.fetchrow("SELECT status, close_reason FROM ts_appeals WHERE id = $1", first)
    assert (old["status"], old["close_reason"]) == ("done", "new_question")
    await wait_for(lambda: asked(fake, KNOWN, C.open_ask_id_d_text), what="the new appeal goes on")


async def test_a_later_message_gives_the_category_of_an_unknown_appeal(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    fake.post(KNOWN, KNOWN, "Здравствуйте")
    await wait_for(lambda: stage_is(app, KNOWN, "C-ask"), what="unknown -> «Какой у вас вопрос?»")
    fake.post(KNOWN, KNOWN, "как там дела по депозиту?")
    await wait_for(lambda: asked(fake, KNOWN, C.open_ask_id_d_text), what="the flow of a deposit")
    r = await app.db.pool.fetchrow("SELECT category, stage FROM ts_appeals WHERE tg_id = $1", KNOWN)
    assert (r["category"], r["stage"]) == ("deposit", "ID")


async def test_the_operator_has_written_so_a_later_category_does_not_start_the_flow(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    fake.post(KNOWN, KNOWN, "Здравствуйте")
    await wait_for(lambda: stage_is(app, KNOWN, "C-ask"), what="unknown -> «Какой у вас вопрос?»")
    fake.post(KNOWN, ACCOUNT, "Здравствуйте! Чем могу помочь?")  # the operator
    await wait_for(lambda: app.db.pool.fetchval("SELECT operator_at IS NOT NULL FROM as_openings"), what="mark")
    fake.post(KNOWN, KNOWN, "по депозиту")
    await wait_for(lambda: app.db.pool.fetchval("SELECT category = 'deposit' FROM ts_appeals"), what="category")
    await wait_for(lambda: stage_is(app, KNOWN, "Q"), what="the operator keeps it: Q")
    assert not asked(fake, KNOWN, C.open_ask_id_d_text)


async def test_the_operator_phrases_move_the_appeal(app_factory: AppFactory, fake: FakeTelegram,
                                                    cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    fake.post(KNOWN, KNOWN, "Здравствуйте")
    await wait_for(lambda: stage_is(app, KNOWN, "C-ask"), what="unknown -> «Какой у вас вопрос?»")
    fake.post(KNOWN, ACCOUNT, "Взяли в работу, ожидайте")
    await wait_for(lambda: stage_is(app, KNOWN, "O-work"), what="O-work")
    fake.post(KNOWN, ACCOUNT, "Запросили информацию у кассы, ожидаем")
    await wait_for(lambda: stage_is(app, KNOWN, "O-hold"), what="O-hold")
    assert (await row(app))["status"] == "waiting_casher"
    fake.post(KNOWN, ACCOUNT, "Успешно зачислено, проверьте")
    await wait_for(lambda: stage_is(app, KNOWN, "O-solved"), what="O-solved")
    await wait_for(lambda: asked(fake, KNOWN, C.more_texts[0]), what="the extra question after the silence")


async def test_the_answer_waits_for_the_silence_of_the_player(app_factory: AppFactory, fake: FakeTelegram,
                                                              cfg: dict[str, Any]) -> None:
    cfg["modules"]["autosup"]["config"]["reply_wait_s"] = 2.0
    app = await ww_app(app_factory, fake, cfg)
    await withdrawal(app, fake, WWG, tg=KNOWN, mel=KNOWN_MEL, code="Ab1c", success=True)
    await withdrawal(app, fake, WWG, tg=KNOWN, mel=KNOWN_MEL, code="Zx9y", success=True)
    fake.post(KNOWN, KNOWN, f"вывод не пришёл {KNOWN_MEL}")
    await asyncio.sleep(1.0)
    assert to(fake, KNOWN) == []  # nothing in the first seconds: he goes on writing
    fake.post(KNOWN, KNOWN, "код Zx9y")
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the withdrawal by the code")
    assert not asked(fake, KNOWN, C.ww_code_text)  # the code came before the answer was due


def test_the_dates_with_month_names() -> None:
    today = date(2026, 12, 2)
    assert parse_date("мой счет был пополнен 29 ноября", today) == date(2026, 11, 29)
    assert parse_date("1 мая", today) == date(2026, 5, 1)
    assert parse_date("31 декабря", today) == date(2025, 12, 31)
    assert parse_date("вчера", today, relative=False) is None
    assert parse_date("вчера", today) == date(2026, 12, 1)
    assert (asyncio.iscoroutinefunction(appeal))


async def test_the_pdf_of_the_bot_finds_its_deposit_by_the_file_name(app_factory: AppFactory, fake: FakeTelegram,
                                                                     cfg: dict[str, Any]) -> None:
    """D-AS-23: the player sends the same PDF he attached in the bot - its name is in orders."""
    app = await ww_app(app_factory, fake, cfg)
    await deposit(app, fake, 31415, 1000, triangle=False)
    card = await deposit(app, fake, 27182, 1000, triangle=False)
    await app.db.pool.execute("UPDATE orders_deposits SET receipt_file = 'Документ-2026-12-03-182053.pdf' "
                              "WHERE deposit_id = 27182")
    fake.post(KNOWN, KNOWN, f"депозит не пришёл {KNOWN_MEL}")
    fake.post(KNOWN, KNOWN, "", media_type="pdf", file_name="Документ-2026-12-03-182053.pdf")
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the deposit by the file name")
    assert [src for _, chat, _, src, _ in fake.forwards if chat == KNOWN] == [card]
    assert not asked(fake, KNOWN, C.d_amount_text)


async def test_the_requisite_the_bot_gave_finds_the_deposit(app_factory: AppFactory, fake: FakeTelegram,
                                                            cfg: dict[str, Any]) -> None:
    """D-AS-23: the forwarded «Переведите точную сумму … Реквизиты: …» of the bot - the requisite and the amount."""
    app = await ww_app(app_factory, fake, cfg)
    await deposit(app, fake, 31415, 1000, triangle=False)
    card = await deposit(app, fake, 27182, 1000, triangle=False)
    await app.db.pool.execute("UPDATE orders_deposits SET requisite = CASE deposit_id WHEN 27182 THEN "
                              "'5368 2902 5566 9493' ELSE '•••• 1111' END")
    fake.post(KNOWN, KNOWN, f"пополнил, не пришло {KNOWN_MEL}")
    fake.post(KNOWN, KNOWN, "Метод пополнения: СБП-VIP || Queen Cash/ PDF 310 - 2 001\nEPOS ID: 1435682")
    fake.post(KNOWN, KNOWN, "Переведите точную сумму\n1000 рублей\n\n💳 Реквизиты: 5368 2902 5566 9493\n🏦 Банк: ..")
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the deposit by the requisite")
    assert [src for _, chat, _, src, _ in fake.forwards if chat == KNOWN] == [card]
    assert not asked(fake, KNOWN, C.d_amount_text) and not asked(fake, KNOWN, C.d_receipt_text)


def test_the_amount_is_the_one_the_bot_named() -> None:
    from autocash.modules.autosup.AS_flow import amount_of
    assert str(amount_of("Метод пополнения: Queen Cash/ PDF 310 - 2 001\nEPOS ID: 1435682")) == "None"
    assert amount_of("Выбрана сумма 1 000 ₽") == 1000
    assert amount_of("Переведите точную сумму\n1000 рублей") == 1000
    assert amount_of("на 5 000 р") == 5000


async def test_a_common_file_name_takes_the_nearest_receipt_and_needs_no_id(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    """D-AS-24: «Чек.pdf» of two deposits of the player - the receipt nearest before his PDF; the ID is not asked."""
    app = await ww_app(app_factory, fake, cfg)
    await deposit(app, fake, 31415, 1000, triangle=False)
    card = await deposit(app, fake, 27182, 700, triangle=False)
    await app.db.pool.execute("UPDATE orders_deposits SET receipt_file = 'Чек.pdf', receipt_at = CASE deposit_id "
                              "WHEN 27182 THEN now() - interval '5 minutes' ELSE now() - interval '2 hours' END")
    fake.post(KNOWN, KNOWN, "депозит не пришёл")
    fake.post(KNOWN, KNOWN, "", media_type="pdf", file_name="Чек.pdf")
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the deposit of the nearest receipt")
    assert [src for _, chat, _, src, _ in fake.forwards if chat == KNOWN] == [card]
    assert not asked(fake, KNOWN, C.open_ask_id_d_text)


async def test_another_file_of_the_payment_finds_the_only_recent_receipt(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    """D-AS-24: the player sends another PDF than the one in the bot - his only receipt of the last hours."""
    app = await ww_app(app_factory, fake, cfg)
    await deposit(app, fake, 31415, 1000, triangle=False)
    card = await deposit(app, fake, 27182, 700, triangle=False)
    await app.db.pool.execute("UPDATE orders_deposits SET receipt_file = '01-12-26_13-22.pdf', "
                              "receipt_at = now() - interval '20 minutes' WHERE deposit_id = 27182")
    fake.post(KNOWN, KNOWN, f"депозит не пришёл {KNOWN_MEL}")
    fake.post(KNOWN, KNOWN, "", media_type="pdf", file_name="MKB_20261203_162855.pdf")
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the deposit of the only recent receipt")
    assert [src for _, chat, _, src, _ in fake.forwards if chat == KNOWN] == [card]


async def test_an_order_not_found_asks_no_amount_and_no_date_while_it_is_off(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    """D-AS-25: the receipt names no order - no «на какую сумму?», no «какого числа?»: the operator."""
    cfg["modules"]["autosup"]["config"]["ask_amount_date"] = False
    app = await ww_app(app_factory, fake, cfg)
    await deposit(app, fake, 31415, 1000, triangle=False)
    await deposit(app, fake, 27182, 700, triangle=False)
    fake.post(KNOWN, KNOWN, f"депозит не пришёл {KNOWN_MEL}")
    fake.post(KNOWN, KNOWN, "", media_type="pdf", file_name="unknown.pdf")
    # D-AS-26: two candidates and nothing in the receipt names one - the number of the order is asked.
    await wait_for(lambda: stage_is(app, KNOWN, "D-number"), what="the number of the order asked")
    await wait_for(lambda: asked(fake, KNOWN, C.d_number_text), what="the request of the number")
    assert not asked(fake, KNOWN, C.d_amount_text) and not asked(fake, KNOWN, C.d_date_text)


async def test_a_requisite_no_deposit_has_is_not_guessed_by_the_amount(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    """03.12 #1996: the bot gave a requisite no deposit of the player has - the operator, not «five of 2000»."""
    app = await ww_app(app_factory, fake, cfg)
    await deposit(app, fake, 31415, 2000, triangle=False)
    await deposit(app, fake, 27182, 2000, triangle=False)
    fake.post(KNOWN, KNOWN, f"депозит не пришёл {KNOWN_MEL}")
    fake.post(KNOWN, KNOWN, "Переведите точную сумму\n2 000 рублей\n\n💳 Реквизиты: 79009540733\n🏦 Банк: Сбербанк")
    fake.post(KNOWN, KNOWN, "", media_type="pdf", file_name="receipt_03.12.2026.pdf")
    await wait_for(lambda: stage_is(app, KNOWN, "Q"), what="the operator")
    assert (await appeal(app, KNOWN))["status"] != "multi"
    assert [f for f in fake.forwards if f[1] == KNOWN] == []


async def test_a_deposit_without_a_receipt_card_is_confirmed_by_text_with_the_kassa(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    """D-AS-27: no card with the receipt - the order is named in a text; the kassa from orders_kassas only."""
    app = await ww_app(app_factory, fake, cfg)
    await deposit(app, fake, 31415, 500, triangle=False, receipt=False)
    await app.db.pool.execute("INSERT INTO orders_kassas (chat_id, title, kassa, role) VALUES ($1, 'Hermes Cash DOP', "
                              "'Hermes Cash', 'dop') ON CONFLICT (chat_id) DO UPDATE SET kassa = 'Hermes Cash'",
                              DOPG)
    fake.post(KNOWN, KNOWN, f"депозит не пришёл {KNOWN_MEL}")
    await wait_for(lambda: asked(fake, KNOWN, ASK_RECEIPT), what="the receipt asked")
    fake.post(KNOWN, KNOWN, "на 500")
    await wait_for(lambda: any("№31415 на 500 ₽" in t and "в кассе Hermes Cash —" in t for t in to(fake, KNOWN)),
                   what="the order named in a text")
    assert not any("DOP" in t for t in to(fake, KNOWN))  # never the title of the chat
    fake.post(KNOWN, KNOWN, "да")
    await wait_for(lambda: app.db.pool.fetchval("SELECT stage <> 'D-order' FROM ts_appeals WHERE tg_id = $1", KNOWN),
                   what="the decision after «да»")


def test_several_deposits_take_the_open_newest() -> None:
    from datetime import UTC, datetime, timedelta
    from decimal import Decimal

    from autocash.modules.autosup.AS_flow import pick_deposit
    from autocash.modules.ticket_system.TS_search import Deposit
    now = datetime.now(UTC)
    old = Deposit(1, Decimal(500), None, "success", False, 1, 1, now - timedelta(hours=3), None)
    open1 = Deposit(2, Decimal(500), None, "receipt", False, 1, 2, now - timedelta(hours=2), None)
    open2 = Deposit(3, Decimal(500), None, "open", False, 1, 3, now - timedelta(minutes=30), None)
    stale = Deposit(4, Decimal(500), None, "open", False, 1, 4, now - timedelta(days=2), None)
    picked = pick_deposit([old, open1, open2], now)
    assert picked is not None and picked.deposit_id == 3
    assert pick_deposit([stale], now) is None
