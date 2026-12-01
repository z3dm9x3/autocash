"""AS: the opening of a ticket (D-AS-10) and the flow of a WW ticket (D-AS-9) - Autosup, TS, players and orders on the
fake Telegram and a real PostgreSQL.

The cards of withdrawals are written to orders_withdrawals directly (their intake is tested by orders); the
card message itself exists in the fake WW group, so the forward can be checked.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from autocash.core.app import App
from autocash.modules.autosup import AS_accounts
from autocash.modules.autosup.AS_module import ASConfig, AutosupModule
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players import players_store
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from autocash.modules.ticket_system.TS_module import TicketSystemModule
from tests.conftest import ACCOUNT, LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import sent_by, started, wait_for

ASK_ID = "Здравствуйте!\nПришлите ваш ID"  # the first contact
ASK_ID_WW = ASConfig().open_ask_id_ww_text
ASK_ID_D = ASConfig().open_ask_id_d_text
ASK_TYPE = ASConfig().open_ask_type_text
HELLO = ASConfig().open_hello_text
ASK_CODE = ASConfig().ww_code_text
CONFIRM = ASConfig().ww_confirm_text
BOT = 7185799444
WWG = -1001000000402  # the WW group of the kassa, the account is in it
FOREIGN = -1001000000403  # a WW group the account is not in
NEW = 9501  # writes for the first time, no PlayerID
KNOWN = 9502  # a user with a PlayerID
OTHER_TG = 9599  # another Telegram account of the same MelID
MEL = "1234567890"
KNOWN_MEL = "5550001234"  # the MelID of KNOWN from the cards
CASHER = 9503


def card(tg: int, mel: str, code: str) -> str:
    return (f"[ВЫВОД]\nПользователь: @p{tg} ID: {tg}\n\nПлатформа: 58\nНомер счёта: {mel}\nКод: {code}\n"
            "Сумма вывода: 7 000\nМетод оплаты: СБП Kamelot 💫 1 000 - 3 000 000\nРеквизиты: 79000000000\nБанк: Т банк")


@pytest.fixture
def cfg(config: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    folder = tmp_path / "accounts" / f"acc_{ACCOUNT} test"
    folder.mkdir(parents=True)
    (folder / "account.yaml").write_text('work_hours: "00:00-24:00"\n', encoding="utf-8")
    # The 5 s of the opening are 0.3 s in tests, the 60 s grace of the first contact 1 s, the first minute of
    # C-ticket 3 s.
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {},
                         "autosup": {"config": {"grace_s": 1.0, "open_wait_s": 0.3,
                                                "accounts_dir": str(tmp_path / "accounts")}},
                         "ticket_system": {"config": {"burst_s": 3.0}}}
    return config


async def ww_app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> App:
    for user in (NEW, KNOWN, CASHER, BOT):
        fake.add_chat(user, "private", f"user {user}", members=(ACCOUNT,))
    fake.add_chat(WWG, "supergroup", "Hermes Cash WW", members=(ACCOUNT,))
    fake.add_chat(FOREIGN, "supergroup", "Kamelot WW", members=())
    rm = RoleManagerModule({KNOWN: "user", CASHER: "casher"})  # known: no first-contact protocol
    app = await started(app_factory(cfg=cfg, modules=[rm, PlayersModule(), OrdersModule(), AutosupModule(),
                                                      TicketSystemModule()]))
    await players_store.add_link(app.db.pool, KNOWN, KNOWN_MEL, source="test")
    return app


async def withdrawal(app: App, fake: FakeTelegram, chat: int, *, tg: int | None, mel: str, code: str) -> int:
    """A card of the platform bot in a WW group and its row in orders_withdrawals."""
    msg = fake.post(chat, BOT, card(tg or 1, mel, code))
    msg_id = msg.id_for(0) if 0 in msg.ids else msg.id_for(ACCOUNT)
    await app.db.pool.execute(
        "INSERT INTO orders_withdrawals (chat_id, msg_id, tg_id, mel_id, code, message_date, fields, source) "
        "VALUES ($1, $2, $3, $4, $5, now(), '{}', 'test')", chat, msg_id, tg, mel, code)
    return msg_id


def to(fake: FakeTelegram, user: int) -> list[str]:
    return [text for _, chat, text, _ in fake.sent if chat == user]


def ww_logs(fake: FakeTelegram) -> list[str]:
    return [text for _, text in sent_by(fake, LOGS) if text.startswith("AS: ")]


async def case(app: App, tg: int) -> Any:
    return await app.db.pool.fetchrow("SELECT case_state, case_code, case_msg_id, case_order_chat, case_order_msg, "
                                      "case_deadline FROM ts_tickets WHERE tg_id = $1 AND state = 'open'", tg)


async def state_is(app: App, tg: int, state: str) -> bool:
    row = await case(app, tg)
    return row is not None and row["case_state"] == state


async def journal(app: App, tg: int) -> list[str]:
    return [r["state"] for r in await app.db.pool.fetch(
        "SELECT j.state FROM ts_case_journal j JOIN ts_tickets t ON t.id = j.ticket_id WHERE t.tg_id = $1 "
        "ORDER BY j.id", tg)]


async def test_a_type_without_an_id_asks_the_id_then_the_code_and_forwards_the_order(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    card_id = await withdrawal(app, fake, WWG, tg=OTHER_TG, mel=MEL, code="Ab1c")  # found by the MelID
    fake.post(NEW, NEW, "Здравствуйте, вывод не пришёл")
    await wait_for(lambda: to(fake, NEW) == [ASK_ID_WW], what="the request of the ID with the type")
    assert await state_is(app, NEW, "WQ-id")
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
    assert await journal(app, NEW) == ["WQ-id", "WQ-code", "WW1", "WW2"]
    await wait_for(lambda: ww_logs(fake), what="the registration in logs")
    assert "код Ab1c" in ww_logs(fake)[0] and "(по MelID" in ww_logs(fake)[0]


async def test_a_known_player_is_asked_the_id_too_and_a_code_sent_earlier_is_searched(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    """D-AS-10: the ID is asked even when the PlayerID is known; the code of the first message is taken after it."""
    app = await ww_app(app_factory, fake, cfg)
    card_id = await withdrawal(app, fake, WWG, tg=KNOWN, mel=KNOWN_MEL, code="tfVQ")
    fake.post(KNOWN, KNOWN, "Здравствуйте, tfVQ")  # the code types the ticket WW (D-TS-5)
    await wait_for(lambda: to(fake, KNOWN) == [ASK_ID_WW], what="the request of the ID")
    fake.post(KNOWN, KNOWN, "7770001234")  # another MelID than the known one: written to players
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the forward and the question")
    assert to(fake, KNOWN) == [ASK_ID_WW, CONFIRM]  # the code was there already: not asked
    assert [src for _, chat, _, src, _ in fake.forwards if chat == KNOWN] == [card_id]
    assert sorted(await players_store.mels_of_tg(app.db.pool, KNOWN)) == [KNOWN_MEL, "7770001234"]


async def test_an_id_and_a_type_together_get_a_hello_then_the_flow(app_factory: AppFactory, fake: FakeTelegram,
                                                                   cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    fake.post(KNOWN, KNOWN, f"Вывод не пришёл, мой ID {KNOWN_MEL}")
    await wait_for(lambda: to(fake, KNOWN) == [HELLO, ASK_CODE], what="the hello, then the request of the code")
    assert await journal(app, KNOWN) == ["WQ-code"]


async def test_an_id_without_a_type_asks_the_type_and_the_answer_types_the_ticket(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    fake.post(KNOWN, KNOWN, KNOWN_MEL)
    await wait_for(lambda: to(fake, KNOWN) == [ASK_TYPE], what="the question about the type")
    assert await state_is(app, KNOWN, "CQ-type")
    await asyncio.sleep(3.5)  # past the first minute (3 s here): the ticket still waits for the answer
    fake.post(KNOWN, KNOWN, "по выводу")
    await wait_for(lambda: to(fake, KNOWN) == [ASK_TYPE, ASK_CODE], what="the flow after the answer")
    assert await app.db.pool.fetchval("SELECT ticket FROM ts_tickets WHERE tg_id = $1", KNOWN) == "WW"


async def test_a_deposit_without_an_id_asks_the_id_and_then_waits_for_its_flow(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    fake.post(KNOWN, KNOWN, "Пополнил, деньги не пришли")
    await wait_for(lambda: to(fake, KNOWN) == [ASK_ID_D], what="the request of the ID for a deposit")
    assert await state_is(app, KNOWN, "DQ-id")
    fake.post(KNOWN, KNOWN, KNOWN_MEL)
    await wait_for(lambda: state_is(app, KNOWN, "D1"), what="D1")
    assert to(fake, KNOWN) == [ASK_ID_D]  # the flow of the deposits comes later


async def test_neither_an_id_nor_a_type_is_silent_and_ends_q_id(app_factory: AppFactory, fake: FakeTelegram,
                                                               cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    fake.post(KNOWN, KNOWN, "Добрый день")
    await wait_for(lambda: state_is(app, KNOWN, "Q-id"), what="Q-id after the first minute")
    assert to(fake, KNOWN) == []
    assert await app.db.pool.fetchval("SELECT ticket FROM ts_tickets WHERE tg_id = $1", KNOWN) == "Q"


async def test_an_id_sent_in_the_c_state_asks_the_type(app_factory: AppFactory, fake: FakeTelegram,
                                                       cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    fake.post(KNOWN, KNOWN, "Добрый день")
    await wait_for(lambda: _opening(app, KNOWN, "c"), what="the C state")
    fake.post(KNOWN, KNOWN, KNOWN_MEL)
    await wait_for(lambda: to(fake, KNOWN) == [ASK_TYPE], what="the question about the type")


async def _opening(app: App, tg: int, state: str) -> bool:
    return await app.db.pool.fetchval("SELECT state FROM as_openings WHERE tg_id = $1", tg) == state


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
    assert await app.db.pool.fetchval("SELECT count(*) FROM ts_tickets WHERE tg_id = ANY($1::bigint[])",
                                      [CASHER, BOT]) == 0


async def test_a_code_of_another_player_is_not_found_and_another_code_is_awaited(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    await withdrawal(app, fake, WWG, tg=OTHER_TG, mel="7770009999", code="Xx9z")  # someone else's withdrawal
    card_id = await withdrawal(app, fake, WWG, tg=None, mel=KNOWN_MEL, code="Ab1c")
    fake.post(KNOWN, KNOWN, f"Где мой вывод? {KNOWN_MEL}")
    await wait_for(lambda: to(fake, KNOWN) == [HELLO, ASK_CODE], what="the request of the code")
    wrong = fake.post(KNOWN, KNOWN, "Xx9z")  # a code alone is never looked up
    await wait_for(lambda: len(fake.reactions) == 1, what="the reaction on the first code")
    await wait_for(lambda: ww_logs(fake), what="the record in logs")
    assert ww_logs(fake)[0].endswith("заявка: не найдена")
    assert await state_is(app, KNOWN, "WQ-code") and to(fake, KNOWN) == [HELLO, ASK_CODE]
    right = fake.post(KNOWN, KNOWN, "ой, Ab1c")
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the forward")
    assert [m for _, _, m, _ in fake.reactions] == [wrong.id_for(ACCOUNT), right.id_for(ACCOUNT)]
    assert [src for _, chat, _, src, _ in fake.forwards if chat == KNOWN] == [card_id]


async def test_no_access_to_the_group_of_the_card_is_an_error_in_logs(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    await withdrawal(app, fake, FOREIGN, tg=KNOWN, mel=KNOWN_MEL, code="tfVQ")
    fake.post(KNOWN, KNOWN, f"вывод tfVQ {KNOWN_MEL}")
    await wait_for(lambda: state_is(app, KNOWN, "WE-permission"), what="WE-permission")
    await wait_for(lambda: len(ww_logs(fake)) == 2, what="the registration and the error")
    assert "нет доступа к группе" in ww_logs(fake)[1] and str(FOREIGN) in ww_logs(fake)[1]
    await app.idle()
    assert to(fake, KNOWN) == [HELLO] and fake.forwards == []  # no copy instead of the forward
    assert len(fake.reactions) == 1


async def test_no_answer_in_the_working_hours_is_a_timeout_and_a_late_id_is_still_taken(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    cfg["modules"]["autosup"]["config"]["ww_wait_hours"] = 1.0 / 3600  # one second
    app = await ww_app(app_factory, fake, cfg)
    card_id = await withdrawal(app, fake, WWG, tg=KNOWN, mel=KNOWN_MEL, code="Ab1c")
    fake.post(KNOWN, KNOWN, "вывод не пришёл, код Ab1c")
    await wait_for(lambda: to(fake, KNOWN) == [ASK_ID_WW], what="the request of the ID")
    await wait_for(lambda: state_is(app, KNOWN, "WE-timeout"), what="WE-timeout")
    await wait_for(lambda: any("WE-timeout" in t for t in ww_logs(fake)), what="the timeout in logs")
    fake.post(KNOWN, KNOWN, KNOWN_MEL)
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the late ID: the flow goes on")
    assert [src for _, chat, _, src, _ in fake.forwards if chat == KNOWN] == [card_id]


async def test_out_of_hours_the_request_waits_for_the_working_time(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any], tmp_path: Path) -> None:
    today = datetime.now(AS_accounts.MSK).weekday()
    days = ", ".join(d for i, d in enumerate(AS_accounts.DAYS) if i != today)
    folder = tmp_path / "closed" / f"acc_{ACCOUNT} test"
    folder.mkdir(parents=True)
    (folder / "account.yaml").write_text(f'work_hours: "11:00-17:00"\nwork_days: [{days}]\n', encoding="utf-8")
    cfg["modules"]["autosup"]["config"]["accounts_dir"] = str(tmp_path / "closed")
    app = await ww_app(app_factory, fake, cfg)
    fake.post(KNOWN, KNOWN, "вывод не пришёл")
    await wait_for(lambda: state_is(app, KNOWN, "WQ-id"), what="WQ-id")
    task = await app.db.pool.fetchrow("SELECT not_before > now() AS later, finished_at FROM outbound_tasks "
                                      "WHERE rule = 'open_ask_id'")
    assert task["later"] and task["finished_at"] is None
    row = await case(app, KNOWN)
    assert row["case_deadline"] > datetime.now(UTC)  # counted from the next working period
    await asyncio.sleep(0.5)
    assert ASK_ID_WW not in to(fake, KNOWN)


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
