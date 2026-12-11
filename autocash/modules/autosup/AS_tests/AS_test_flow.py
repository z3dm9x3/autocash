"""AS: the opening of an appeal and the flow of a problem (D-AS-14, D-TS-11) - Autosup, TS, players and orders on the
fake Telegram and a real PostgreSQL.

The cards of withdrawals and deposits are written to orders directly (their intake is tested by orders); the card
message itself exists in the fake group, so the forward can be checked.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from autocash.core.app import App
from autocash.modules.autosup import AS_accounts, AS_flow, AS_greet, AS_open
from autocash.modules.autosup.AS_module import ASConfig, AutosupModule
from autocash.modules.autosup_1_0.AW.AW_module import AwayModule, AWConfig
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players import players_store
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from autocash.modules.ticket_system.TS_module import TicketSystemModule
from tests.conftest import ACCOUNT, LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import sent_by, started, wait_for

G = "Здравствуйте!\n"  # the greeting of the first message of the day (D-AS-12); one variant in the tests
ASK_ID_WW = G + ASConfig().open_ask_id_ww_text
ASK_ID_D = G + ASConfig().open_ask_id_d_text
ASK_CODE = ASConfig().ww_code_text
ASK_DATE = ASConfig().ww_date_text
ASK_RECEIPT = ASConfig().d_receipt_text
ASK_AMOUNT = ASConfig().d_amount_text
CONFIRM = ASConfig().ww_confirm_text
BOT = 7185799444
WWG = -1001000000402  # the WW group of the kassa, the account is in it
DOPG = -1001000000404  # the DOP group of the kassa, the account is in it
FOREIGN = -1001000000403  # a WW group the account is not in
NEW = 9501  # writes for the first time, no PlayerID
KNOWN = 9502  # a user with a PlayerID
OTHER_TG = 9599  # another Telegram account of the same MelID
MEL = "1234567890"
KNOWN_MEL = "5550001234"  # the MelID of KNOWN from the cards
CASHER = 9503
BOT_USER = 9504  # a bot that writes to the account (Telegram's flag)


def card(tg: int, mel: str, code: str) -> str:
    return (f"[ВЫВОД]\nПользователь: @p{tg} ID: {tg}\n\nПлатформа: 58\nНомер счёта: {mel}\nКод: {code}\n"
            "Сумма вывода: 7 000\nМетод оплаты: СБП Kamelot 💫 1 000 - 3 000 000\nРеквизиты: 79000000000\nБанк: Т банк")


@pytest.fixture
def cfg(config: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    folder = tmp_path / "accounts" / f"acc_{ACCOUNT} test"
    folder.mkdir(parents=True)
    (folder / "account.yaml").write_text('work_hours: "00:00-24:00"\n', encoding="utf-8")
    # The 15 s of the opening are 0.3 s in tests, the 60 s grace of the first contact 1 s, the 15 s of the
    # definition of the case 3 s.
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {},
                         "autosup": {"config": {"default_enabled": True, "ask_amount_date": True, "reply_wait_s": 0.3,
                                                "grace_s": 1.0, "open_wait_s": 0.3, "greetings": ["Здравствуйте!"],
                                                "accounts_dir": str(tmp_path / "accounts")}},
                         "ticket_system": {"config": {"burst_s": 3.0}}}
    return config


async def ww_app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> App:
    for user in (NEW, KNOWN, CASHER, BOT):
        fake.add_chat(user, "private", f"user {user}", members=(ACCOUNT,))
    fake.add_chat(WWG, "supergroup", "Hermes Cash WW", members=(ACCOUNT,))
    fake.add_chat(DOPG, "supergroup", "Hermes Cash DOP", members=(ACCOUNT,))
    fake.add_chat(FOREIGN, "supergroup", "Kamelot WW", members=())
    rm = RoleManagerModule({KNOWN: "user", CASHER: "casher"})  # known: no first-contact protocol
    app = await started(app_factory(cfg=cfg, modules=[rm, PlayersModule(), OrdersModule(), AutosupModule(),
                                                      AwayModule(), TicketSystemModule()]))
    await players_store.add_link(app.db.pool, KNOWN, KNOWN_MEL, source="test")
    return app


async def withdrawal(app: App, fake: FakeTelegram, chat: int, *, tg: int | None, mel: str, code: str,
                     success: bool = False) -> int:
    """A card of the platform bot in a WW group and its row in orders_withdrawals (with «✅ Успех» now)."""
    msg = fake.post(chat, BOT, card(tg or 1, mel, code))
    msg_id = msg.id_for(0) if 0 in msg.ids else msg.id_for(ACCOUNT)
    await app.db.pool.execute(
        "INSERT INTO orders_withdrawals (chat_id, msg_id, tg_id, mel_id, code, result, message_date, edit_date, "
        "fields, source) VALUES ($1, $2, $3, $4, $5, $6, now(), CASE WHEN $6 = 'success' THEN now() END, '{}', "
        "'test')", chat, msg_id, tg, mel, code, "success" if success else "none")
    return msg_id


async def deposit(app: App, fake: FakeTelegram, dep: int, amount: int, *, status: str = "open",
                  triangle: bool = True, receipt: bool = True) -> int:
    """A request card of a deposit of KNOWN in the DOP group, its card with the receipt ([ДЕПОЗИТ]) and their rows in
    orders. Returns the card with the receipt - the one shown to the player (no receipt card: the request card)."""
    head = "[ДЕПОЗИТ ТРЕУГОЛЬНИК]" if triangle else "[ДЕПОЗИТ СБП]"
    msg = fake.post(DOPG, BOT, f"{head}\nDeposit ID: {dep}\nСумма: {amount}")
    pool = app.db.pool
    await pool.execute("INSERT INTO orders_deposits (deposit_id, tg_id, mel_id, amount, chat_id, status, created_at) "
                       "VALUES ($1, $2, $3, $4, $5, $6, now())", dep, KNOWN, KNOWN_MEL, amount, DOPG, status)
    await pool.execute(
        "INSERT INTO orders_deposit_messages (chat_id, msg_id, deposit_id, kind, message_date, fields, source) "
        "VALUES ($1, $2, $3, 'request', now(), jsonb_build_object('header', $4::text), 'test')",
        DOPG, msg.id_for(0), dep, head)
    if not receipt:
        return int(msg.id_for(0))
    card = fake.post(DOPG, BOT, f"[ДЕПОЗИТ]\nDeposit ID: {dep}\nСумма пополнения: {amount}")
    await pool.execute(
        "INSERT INTO orders_deposit_messages (chat_id, msg_id, deposit_id, kind, message_date, fields, source) "
        "VALUES ($1, $2, $3, 'receipt', now(), '{}', 'test')", DOPG, card.id_for(0), dep)
    return int(card.id_for(0))


def to(fake: FakeTelegram, user: int) -> list[str]:
    return [text for _, chat, text, _ in fake.sent if chat == user]


def asked(fake: FakeTelegram, user: int, text: str) -> bool:
    """`text` was sent to the player (with or without the greeting)."""
    return any(t.endswith(text) for t in to(fake, user))


def as_logs(fake: FakeTelegram) -> list[str]:
    return [text for _, text in sent_by(fake, LOGS) if text.startswith("[AS]")]


async def appeal(app: App, tg: int) -> Any:
    return await app.db.pool.fetchrow("SELECT id, stage, status, case_type, is_open, close_reason FROM ts_appeals "
                                      "WHERE tg_id = $1 ORDER BY id DESC LIMIT 1", tg)


async def stage_is(app: App, tg: int, stage: str) -> bool:
    row = await appeal(app, tg)
    return row is not None and row["stage"] == stage


async def fields(app: App, tg: int) -> dict[str, Any]:
    import json
    raw = await app.db.pool.fetchval("SELECT t.fields FROM ts_tickets t JOIN ts_appeals a ON a.id = t.appeal_id "
                                     "WHERE a.tg_id = $1 ORDER BY t.id DESC LIMIT 1", tg)
    return dict(json.loads(raw)) if raw else {}


async def journal(app: App, tg: int) -> list[str]:
    return [r["after"] for r in await app.db.pool.fetch(
        "SELECT j.after FROM ts_journal j JOIN ts_appeals t ON t.id = j.entity_id WHERE j.entity = 'appeal' "
        "AND j.field = 'stage' AND t.tg_id = $1 ORDER BY j.id", tg)]


async def _opening(app: App, tg: int, state: str) -> bool:
    return await app.db.pool.fetchval("SELECT state FROM as_openings WHERE tg_id = $1", tg) == state


# ---- the opening and the sorting -----------------------------------------------------------------------------------
async def test_a_withdrawal_without_an_id_asks_the_id_then_the_code_and_forwards_the_order(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    card_id = await withdrawal(app, fake, WWG, tg=OTHER_TG, mel=MEL, code="Ab1c")  # found by the MelID
    await withdrawal(app, fake, WWG, tg=OTHER_TG, mel=MEL, code="Zz9z")  # two: the code is asked (one is offered)
    await app.db.pool.execute("UPDATE orders_withdrawals SET message_date = now() - interval '2 days'")  # D-AS-27
    fake.post(NEW, NEW, "Здравствуйте, вывод не пришёл")
    await wait_for(lambda: to(fake, NEW) == [ASK_ID_WW], what="the request of the ID with the category")
    row = await appeal(app, NEW)
    assert (row["stage"], row["status"]) == ("ID", "waiting_player")
    assert await app.db.pool.fetchval("SELECT class FROM ts_appeals WHERE tg_id = $1", NEW) == "problem"
    assert (await app.db.pool.fetchval("SELECT code FROM ts_tickets t JOIN ts_appeals a ON a.id = t.appeal_id "
                                       "WHERE a.tg_id = $1", NEW)).endswith("W")  # the ticket is made at once
    await asyncio.sleep(1.5)  # the grace of the first contact ends: it does not ask again
    assert to(fake, NEW) == [ASK_ID_WW]
    fake.post(NEW, NEW, MEL)
    await wait_for(lambda: to(fake, NEW) == [ASK_ID_WW, ASK_CODE], what="the request of the code")
    code = fake.post(NEW, NEW, "вот код Ab1c")
    await wait_for(lambda: CONFIRM in to(fake, NEW), what="the question after the forward")
    assert fake.reactions == [(ACCOUNT, NEW, code.id_for(ACCOUNT), "👀")]
    fwd = [(src, new) for acc, chat, _, src, new in fake.forwards if chat == NEW]
    assert [src for src, _ in fwd] == [card_id]
    assert fake.forward_replies[(ACCOUNT, NEW, fwd[0][1])] == code.id_for(ACCOUNT)  # an answer to the code
    assert await journal(app, NEW) == ["ID", "W-code", "W-order"]
    f = await fields(app, NEW)
    assert (f["code"], f["order_chat"], f["order_msg"]) == ("Ab1c", WWG, card_id)


async def test_a_known_player_is_asked_the_id_too_and_a_code_sent_earlier_is_taken(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    card_id = await withdrawal(app, fake, WWG, tg=KNOWN, mel=KNOWN_MEL, code="tfVQ")
    fake.post(KNOWN, KNOWN, "Здравствуйте, tfVQ")  # the code gives the category (D-TS-5)
    await wait_for(lambda: to(fake, KNOWN) == [ASK_ID_WW], what="the request of the ID")
    fake.post(KNOWN, KNOWN, "7770001234")  # another MelID than the known one: written to players
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the forward and the question")
    assert to(fake, KNOWN) == [ASK_ID_WW, CONFIRM]  # the code was there already: not asked
    assert [src for _, chat, _, src, _ in fake.forwards if chat == KNOWN] == [card_id]
    assert sorted(await players_store.mels_of_tg(app.db.pool, KNOWN)) == [KNOWN_MEL, "7770001234"]


async def test_an_id_and_a_category_together_get_a_hello_then_the_code(app_factory: AppFactory, fake: FakeTelegram,
                                                                       cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    fake.post(KNOWN, KNOWN, f"Вывод не пришёл, мой ID {KNOWN_MEL}")
    # Not the MelID alone: the greeting, the MelID normalized (pinned), then the code (D-AS-17).
    await wait_for(lambda: to(fake, KNOWN) == [G.strip(), KNOWN_MEL, ASK_CODE], what="the greeting, the ID, the code")
    assert await journal(app, KNOWN) == ["W-code"]


@pytest.mark.parametrize("text", ["Добрый день", KNOWN_MEL, "пополнил, теперь хочу вывести"])
async def test_no_category_an_id_alone_or_mixed_triggers_ask_the_question(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any], text: str) -> None:
    app = await ww_app(app_factory, fake, cfg)
    fake.post(KNOWN, KNOWN, text)
    await wait_for(lambda: stage_is(app, KNOWN, "C-ask"), what="C-ask (D-AS-22)")
    assert (await appeal(app, KNOWN))["status"] == "waiting_player"
    await wait_for(lambda: asked(fake, KNOWN, ASConfig().type_ask_text), what="«Какой у вас вопрос?»")
    await wait_for(lambda: any("Какой у вас вопрос" in t for t in as_logs(fake)), what="the record in logs")
    fake.post(KNOWN, KNOWN, "просто спросить")  # the answer gives no category either: the operator
    await wait_for(lambda: stage_is(app, KNOWN, "Q"), what="Q")


async def test_staff_and_the_bot_of_the_kassas_get_no_openings(app_factory: AppFactory, fake: FakeTelegram,
                                                               cfg: dict[str, Any]) -> None:
    cfg["defaults"] = {**cfg.get("defaults", {}), "senders": {BOT: "kassa_bot"}}
    app = await ww_app(app_factory, fake, cfg)
    fake.post(CASHER, CASHER, "вывод не пришёл")
    fake.post(BOT, BOT, "[ДЕПОЗИТ] пополнение")
    fake.post(KNOWN, KNOWN, "вывод")  # a player: so the pipeline has worked
    await wait_for(lambda: to(fake, KNOWN) == [ASK_ID_WW], what="the opening of the player")
    await app.idle()
    assert to(fake, CASHER) == [] and to(fake, BOT) == []
    assert await app.db.pool.fetchval("SELECT count(*) FROM ts_appeals WHERE tg_id = ANY($1::bigint[])",
                                      [CASHER, BOT]) == 0


# ---- a withdrawal ----------------------------------------------------------------------------------------------------
async def test_a_code_not_found_asks_the_date_and_the_order_of_that_day_is_forwarded(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    await withdrawal(app, fake, WWG, tg=OTHER_TG, mel="7770009999", code="Xx9z")  # someone else's withdrawal
    card_id = await withdrawal(app, fake, WWG, tg=None, mel=KNOWN_MEL, code="Ab1c")
    fake.post(KNOWN, KNOWN, f"Где мой вывод? Xx9z {KNOWN_MEL}")  # the code of someone else: not his
    await wait_for(lambda: to(fake, KNOWN) == [G.strip(), KNOWN_MEL, ASK_DATE], what="the request of the date")
    assert (await fields(app, KNOWN))["code"] == "Xx9z"
    fake.post(KNOWN, KNOWN, "сегодня")
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the forward")
    assert [src for _, chat, _, src, _ in fake.forwards if chat == KNOWN] == [card_id]
    assert await journal(app, KNOWN) == ["W-date", "W-order"]


async def test_no_order_on_the_date_either_is_written_and_goes_to_q(app_factory: AppFactory, fake: FakeTelegram,
                                                                    cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    fake.post(KNOWN, KNOWN, f"вывод Qq1w {KNOWN_MEL}")
    await wait_for(lambda: asked(fake, KNOWN, ASK_DATE), what="the request of the date")
    fake.post(KNOWN, KNOWN, "01.11")
    await wait_for(lambda: stage_is(app, KNOWN, "Q"), what="Q")
    assert (await fields(app, KNOWN))["not_found"] is True
    await wait_for(lambda: any("автосап не смог найти заявку" in t for t in as_logs(fake)), what="the record in logs")


async def test_two_orders_in_one_appeal_are_multi(app_factory: AppFactory, fake: FakeTelegram,
                                                  cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    await withdrawal(app, fake, WWG, tg=KNOWN, mel=KNOWN_MEL, code="Ab1c")
    await withdrawal(app, fake, WWG, tg=KNOWN, mel=KNOWN_MEL, code="Cd2e")
    fake.post(KNOWN, KNOWN, f"вывод Ab1c и Cd2e {KNOWN_MEL}")
    await wait_for(lambda: stage_is(app, KNOWN, "Q"), what="Q")
    assert (await appeal(app, KNOWN))["status"] == "multi"
    await wait_for(lambda: any("мультобращение" in t for t in as_logs(fake)), what="the record in logs")
    assert fake.forwards == []


async def test_yes_checks_the_term_from_the_tick_no_goes_to_q(app_factory: AppFactory, fake: FakeTelegram,
                                                              cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    await withdrawal(app, fake, WWG, tg=KNOWN, mel=KNOWN_MEL, code="Ab1c", success=True)
    await withdrawal(app, fake, WWG, tg=NEW, mel=MEL, code="Cd2e", success=True)
    fake.post(KNOWN, KNOWN, f"вывод Ab1c {KNOWN_MEL}")
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the question")
    fake.post(KNOWN, KNOWN, "Да, эта")
    await wait_for(lambda: stage_is(app, KNOWN, "W-wait"), what="W-wait: less than 48 h from ✅ (D-AS-16)")
    assert (await appeal(app, KNOWN))["status"] == "in_progress"
    assert (await fields(app, KNOWN))["term"] == "in_term"
    await wait_for(lambda: any("(W-wait, консультация)" in t for t in as_logs(fake)), what="the record in logs")
    fake.post(NEW, NEW, f"вывод Cd2e {MEL}")
    await wait_for(lambda: CONFIRM in to(fake, NEW), what="the question")
    fake.post(NEW, NEW, "нет, не эта")
    await wait_for(lambda: stage_is(app, NEW, "Q"), what="Q")


async def test_an_order_without_a_tick_is_an_unknown_ticket(app_factory: AppFactory, fake: FakeTelegram,
                                                            cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    await withdrawal(app, fake, WWG, tg=KNOWN, mel=KNOWN_MEL, code="Ab1c")
    fake.post(KNOWN, KNOWN, f"вывод Ab1c {KNOWN_MEL}")
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the question")
    fake.post(KNOWN, KNOWN, "да")
    await wait_for(lambda: stage_is(app, KNOWN, "W-check"), what="W-check")
    assert (await appeal(app, KNOWN))["status"] == "unknown_ticket"


async def test_no_access_to_the_group_of_the_card_is_an_error_in_logs(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    await withdrawal(app, fake, FOREIGN, tg=KNOWN, mel=KNOWN_MEL, code="tfVQ")
    fake.post(KNOWN, KNOWN, f"вывод tfVQ {KNOWN_MEL}")
    await wait_for(lambda: stage_is(app, KNOWN, "WE-permission"), what="WE-permission")
    await wait_for(lambda: any("нет доступа к группе" in t and str(FOREIGN) in t for t in as_logs(fake)),
                   what="the error")
    await app.idle()
    assert fake.forwards == []  # no copy instead of the forward


async def test_2_hours_of_silence_are_closed_by_ignore(app_factory: AppFactory, fake: FakeTelegram,
                                                    cfg: dict[str, Any]) -> None:
    cfg["modules"]["autosup"]["config"]["silence_hours"] = 1.0 / 3600  # one second
    app = await ww_app(app_factory, fake, cfg)
    fake.post(KNOWN, KNOWN, "вывод не пришёл")
    await wait_for(lambda: to(fake, KNOWN) == [ASK_ID_WW], what="the request of the ID")
    await wait_for(lambda: app.db.pool.fetchval("SELECT NOT is_open FROM ts_appeals WHERE tg_id = $1", KNOWN),
                   what="closed")
    row = await appeal(app, KNOWN)
    assert (row["status"], row["close_reason"]) == ("ignored", "silence")  # opens again within 24 h (D-TS-14)


# ---- a deposit -------------------------------------------------------------------------------------------------------
async def test_a_pdf_names_its_deposit_and_yes_gives_the_case_type_and_the_term(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    card_id = await deposit(app, fake, 31415, 5000)
    await deposit(app, fake, 27182, 5000)
    fake.post(KNOWN, KNOWN, f"депозит не пришёл {KNOWN_MEL}")
    await wait_for(lambda: to(fake, KNOWN) == [G.strip(), KNOWN_MEL, ASK_RECEIPT], what="the request of the receipt")
    receipt = fake.post(KNOWN, KNOWN, "", media_type="pdf", file_name="check_31415.pdf")
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the forward of the deposit")
    fwd = [(src, new) for _, chat, _, src, new in fake.forwards if chat == KNOWN]
    assert [src for src, _ in fwd] == [card_id]
    assert fake.forward_replies[(ACCOUNT, KNOWN, fwd[0][1])] == receipt.id_for(ACCOUNT)
    fake.post(KNOWN, KNOWN, "да")
    await wait_for(lambda: stage_is(app, KNOWN, "D-check"), what="D-check")
    row = await appeal(app, KNOWN)
    assert (row["status"], row["case_type"]) == ("in_progress", "Сбойчек")
    assert (await fields(app, KNOWN))["term"] == "in_term"
    assert await app.db.pool.fetchval("SELECT deposit_id FROM ts_ticket_deposits") == 31415
    assert await journal(app, KNOWN) == ["D-receipt", "D-order", "D-check"]


async def test_a_screenshot_asks_the_pdf_again_two_deposits_are_multi_none_asks_the_date(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    await deposit(app, fake, 31415, 5000, status="receipt")
    await deposit(app, fake, 27182, 5000, status="receipt")
    await app.db.pool.execute("UPDATE orders_deposits SET created_at = now() - interval '2 days'")  # D-AS-27: none
    await app.db.pool.execute("UPDATE orders_deposit_messages SET message_date = now() - interval '2 days'")
    fake.post(KNOWN, KNOWN, f"депозит {KNOWN_MEL}")
    await wait_for(lambda: asked(fake, KNOWN, ASK_RECEIPT), what="the request of the PDF")
    fake.post(KNOWN, KNOWN, "", media_type="photo")  # a screenshot is not a receipt: the PDF again
    await wait_for(lambda: sum(t.endswith(ASK_RECEIPT) for t in to(fake, KNOWN)) == 2, what="the PDF again")
    fake.post(KNOWN, KNOWN, "на 5 000 р")  # an amount instead of the receipt
    await wait_for(lambda: stage_is(app, KNOWN, "Q"), what="multi")
    assert (await appeal(app, KNOWN))["status"] == "multi"
    fake.post(NEW, NEW, "пополнил, не пришло")
    await wait_for(lambda: ASK_ID_D in to(fake, NEW), what="the ID")
    fake.post(NEW, NEW, MEL)
    await wait_for(lambda: asked(fake, NEW, ASK_RECEIPT), what="the receipt")
    fake.post(NEW, NEW, "чека нет, пополнял на 700")  # an amount instead of a receipt
    await wait_for(lambda: stage_is(app, NEW, "D-date"), what="the date")


async def test_a_deposit_without_the_receipt_card_is_not_shown(app_factory: AppFactory, fake: FakeTelegram,
                                                                cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    await deposit(app, fake, 31415, 5000, receipt=False)  # a triangle request only: never shown (hotfix 2026-12-03)
    fake.post(KNOWN, KNOWN, f"депозит не пришёл {KNOWN_MEL}")
    await wait_for(lambda: asked(fake, KNOWN, ASK_RECEIPT), what="the PDF asked")
    fake.post(KNOWN, KNOWN, "на 5000")
    await wait_for(lambda: stage_is(app, KNOWN, "Q"), what="Q: nothing to show")
    assert [f for f in fake.forwards if f[1] == KNOWN] == []


async def test_the_case_type_of_a_deposit() -> None:
    from autocash.modules.ticket_system import TS_search
    assert TS_search.case_type("open", True) == "Сбойчек"
    assert TS_search.case_type("open", False) is None
    assert TS_search.case_type("receipt", False) == "Завис"
    assert TS_search.case_type("rejected", True) == "Отказ кассы"
    assert TS_search.case_type("success", True) is None


def test_the_answers_dates_and_amounts_of_the_player() -> None:
    cfg = ASConfig()
    for text in ("да", "Да, эта!", "она", "+", "да по этой"):
        assert AS_flow.said(text, cfg.yes_answers), text
    for text in ("нет", "не эта", "Нет, другая"):
        assert AS_flow.said(text, cfg.no_answers), text
        assert not AS_flow.said(text, cfg.yes_answers), text
    today = date(2026, 12, 2)
    assert AS_flow.parse_date("вчера", today) == date(2026, 12, 1)
    assert AS_flow.parse_date("12.11", today) == date(2026, 11, 12)
    assert AS_flow.parse_date("25.12", today) == date(2025, 12, 25)  # no year: the last such day
    assert AS_flow.parse_date("1/3/26", today) == date(2026, 3, 1)
    assert AS_flow.parse_date("не помню", today) is None
    assert AS_flow.parse_amount("на 5 000 р") == Decimal("5000")
    assert AS_flow.parse_amount("1500,50") == Decimal("1500.50")
    assert AS_flow.parse_amount("нет") is None


CA_ASK = ASConfig().ca_ask_text
AWAY = AWConfig().away_text


async def night_app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any], tmp_path: Path) -> App:
    """The account does not work today: every message is out of its hours (a CA ticket, D-AS-13)."""
    today = datetime.now(AS_accounts.MSK).weekday()
    days = ", ".join(d for i, d in enumerate(AS_accounts.DAYS) if i != today)
    folder = tmp_path / "closed" / f"acc_{ACCOUNT} test"
    folder.mkdir(parents=True)
    (folder / "account.yaml").write_text(f'work_hours: "11:00-17:00"\nwork_days: [{days}]\n', encoding="utf-8")
    cfg["modules"]["autosup"]["config"]["accounts_dir"] = str(tmp_path / "closed")
    return await ww_app(app_factory, fake, cfg)


async def morning(app: App) -> None:
    """The working time begins: the account works all day from now, the CA openings are due."""
    mod = next(m for m in app.modules if isinstance(m, AutosupModule))
    mod.schedules[ACCOUNT] = AS_accounts.parse({"work_hours": "00:00-24:00"})
    await app.db.pool.execute("UPDATE as_openings SET check_at = now() WHERE state = 'ca'")


async def test_a_night_appeal_is_held_and_not_actual_in_the_morning_closes_it(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any], tmp_path: Path) -> None:
    app = await night_app(app_factory, fake, cfg, tmp_path)
    fake.post(KNOWN, KNOWN, "вывод не пришёл")
    await wait_for(lambda: to(fake, KNOWN) == [AWAY], what="the away reply")
    await wait_for(lambda: _opening(app, KNOWN, "ca"), what="the CA opening")
    await asyncio.sleep(3.5)  # past the first minute of C-ticket (3 s here): a held ticket gets no type
    row = await app.db.pool.fetchrow("SELECT category, held, stage FROM ts_appeals WHERE tg_id = $1", KNOWN)
    assert row["held"] and row["category"] is None and row["stage"] == "C" and to(fake, KNOWN) == [AWAY]
    await morning(app)
    await wait_for(lambda: to(fake, KNOWN) == [AWAY, CA_ASK], what="«Вопрос актуален?»")
    assert await stage_is(app, KNOWN, "CQ-actual")
    fake.post(KNOWN, KNOWN, "Нет, спасибо!")
    await wait_for(lambda: app.db.pool.fetchval("SELECT NOT is_open FROM ts_appeals WHERE tg_id = $1", KNOWN),
                   what="the ticket closed")
    assert await app.db.pool.fetchval("SELECT close_reason FROM ts_appeals WHERE tg_id = $1", KNOWN) == "ca_closed"
    assert await journal(app, KNOWN) == ["CQ-actual", "CA-closed"]
    await wait_for(lambda: any("вопрос не актуален" in t for t in as_logs(fake)), what="the record in logs")
    assert to(fake, KNOWN) == [AWAY, CA_ASK]


async def test_another_answer_goes_on_as_a_c_ticket_without_a_greeting(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any], tmp_path: Path) -> None:
    app = await night_app(app_factory, fake, cfg, tmp_path)
    fake.post(KNOWN, KNOWN, "вывод не пришёл")
    await wait_for(lambda: _opening(app, KNOWN, "ca"), what="the CA opening")
    await morning(app)
    await wait_for(lambda: CA_ASK in to(fake, KNOWN), what="«Вопрос актуален?»")
    fake.post(KNOWN, KNOWN, "да, актуален")
    # The night message typed the ticket WW; the ID is asked - no greeting: «Вопрос актуален?» was just said.
    await wait_for(lambda: to(fake, KNOWN)[-1:] == [ASConfig().open_ask_id_ww_text], what="the request of the ID")
    row = await app.db.pool.fetchrow("SELECT category, held, is_open FROM ts_appeals WHERE tg_id = $1", KNOWN)
    assert row["category"] == "withdrawal" and not row["held"] and row["is_open"]


def test_the_answers_that_close_a_ca_ticket() -> None:
    answers = ASConfig().ca_close_answers
    for text in ("нет", "Нет, спасибо!", "спасибо 🙏", "Уже не актуально", "всё пришло"):
        assert AS_open.closing(text, answers), text
    for text in ("не пришло", "нет денег", "да", "актуален", "спасибо, но вывод не пришёл"):
        assert not AS_open.closing(text, answers), text


def test_the_greeting_is_due_once_a_day_and_after_5_idle_hours() -> None:
    msk = AS_greet.MSK
    at = datetime(2026, 12, 2, 12, 0, tzinfo=msk)
    assert AS_greet.needed(None, at, 5)
    assert AS_greet.needed(datetime(2026, 12, 1, 23, 0, tzinfo=msk), at, 5)  # yesterday
    assert not AS_greet.needed(datetime(2026, 12, 2, 8, 0, tzinfo=msk), at, 5)  # 4 h ago, today
    assert AS_greet.needed(datetime(2026, 12, 2, 6, 59, tzinfo=msk), at, 5)  # 5 h idle
    assert AS_greet.pick(datetime(2026, 12, 2, 9, 0, tzinfo=msk), ["{daypart}"]) == "Доброе утро!"
    assert AS_greet.pick(at, ["{daypart}"]) == "Добрый день!"
    assert AS_greet.pick(datetime(2026, 12, 2, 18, 0, tzinfo=msk), ["{daypart}"]) == "Добрый вечер!"
    assert AS_greet.pick(datetime(2026, 12, 2, 1, 0, tzinfo=msk), ["{daypart}"]) == "Здравствуйте!"  # no night one


async def test_a_bot_gets_no_away_and_no_ticket(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any],
                                                tmp_path: Path) -> None:
    fake.add_chat(BOT_USER, "private", "some bot", members=(ACCOUNT,))
    app = await night_app(app_factory, fake, cfg, tmp_path)
    fake.post(BOT_USER, BOT_USER, "Ваш заказ оформлен", sender_bot=True)
    fake.post(KNOWN, KNOWN, "вывод не пришёл")  # a person: so the pipeline has worked
    await wait_for(lambda: to(fake, KNOWN) == [AWAY], what="the away reply to the person")
    await app.idle()
    assert to(fake, BOT_USER) == []
    assert await app.db.pool.fetchval("SELECT count(*) FROM ts_appeals WHERE tg_id = $1", BOT_USER) == 0
    assert await app.db.pool.fetchval("SELECT is_bot FROM rm_users WHERE tg_id = $1", BOT_USER)


def test_working_time_is_added_without_the_non_working_hours() -> None:
    s = AS_accounts.parse({"work_hours": "11:00-23:00", "work_days": ["пн", "вт", "ср", "чт", "пт"]})
    msk = AS_accounts.MSK
    six = 6 * 3600
    # 22:00 Monday: 1 h on Monday, 5 h on Tuesday -> 16:00 Tuesday.
    assert s.add_open(datetime(2026, 11, 23, 22, 0, tzinfo=msk), six) == datetime(2026, 11, 24, 16, 0, tzinfo=msk)
    # 03:00 Tuesday: from 11:00.
    assert s.add_open(datetime(2026, 11, 24, 3, 0, tzinfo=msk), six) == datetime(2026, 11, 24, 17, 0, tzinfo=msk)
    # Friday 20:00: 3 h on Friday, the weekend is not counted, 3 h on Monday -> 14:00 Monday.
    assert s.add_open(datetime(2026, 11, 27, 20, 0, tzinfo=msk), six) == datetime(2026, 11, 30, 14, 0, tzinfo=msk)
    assert s.next_open(datetime(2026, 11, 28, 12, 0, tzinfo=msk)) == datetime(2026, 11, 30, 11, 0, tzinfo=msk)
    now = datetime(2026, 11, 23, 12, 0, tzinfo=msk)
    assert s.next_open(now) == now
    all_day = AS_accounts.parse({"work_hours": "00:00-24:00"})
    assert all_day.add_open(datetime(2026, 11, 23, 22, 0, tzinfo=msk), six) == datetime(2026, 11, 24, 4, 0, tzinfo=msk)
    assert AS_accounts.parse({"work_days": []}).add_open(now, six) is None
