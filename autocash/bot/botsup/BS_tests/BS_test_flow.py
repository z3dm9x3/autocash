"""Botsup (BS, D-BOT-5) end to end: the bot in the pool on the fake Telegram, the engine of AS 1.0 leads its appeals
by the same rules; the answers yes / no and the choices are buttons, every step has «« Назад» / «Позвать оператора»;
the handover - «Передал ваш вопрос оператору», the card in botincome."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from autocash.bot.BOT_config import BotConfig, BotsupConfig, BotTexts
from autocash.bot.BOT_module import BotModule
from autocash.bot.botsup import BS_flow
from autocash.core.app import App
from autocash.core.storage.pg import Database
from autocash.modules.autosup_1_0.AS_module import Autosup10Module
from autocash.modules.autosup_1_0.AW.AW_module import AwayModule
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players import players_store
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_ids import bare
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for

BOT = 8810
PLAYER = 8811
INCOME = -1001000000881
T = BotTexts()
HANDOVER = T.handover if isinstance(T.handover, str) else T.handover[0]
AUTOSUP = Path(__file__).resolve().parents[3] / "modules" / "autosup" / "AS_migrations"
RECEIPT = "Пришлите чек об оплате в формате PDF"
NUMBER = "Перешлите, пожалуйста, сообщение с номером заявки"
FACT = "Стандартное время обработки от 1 до 30 минут"
MORE = "Могу ещё чем-нибудь помочь?"
HOW2DOP = "Вот как можно пополнить счет через бота"
MEL = "5550001234"
ASK_ID = "Пришлите ваш ID"
WW_CARD = ("[ВЫВОД]\nПользователь: @p TG: {tg}\n\nПлатформа: 58\nID: {mel}\nКод: {code}\nСумма вывода: 7 000\n"
           "Метод оплаты: СБП\nРеквизиты: 79000000000\nБанк: Яндекс банк")
FAREWELLS = ("Всегда рад помочь", "Если будут вопросы — обращайтесь, всегда рад помочь",
             "Обращайтесь при необходимости, на связи")


async def bot_app(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any], tmp_path: Any,
                  pg_dsn: str) -> App:
    db = Database(pg_dsn)  # Away needs the table as_away of Autosup 0.5: its migrations only
    await db.connect()
    await db.migrate({"autosup": AUTOSUP})
    await db.close()
    env = tmp_path / "bot.env"
    env.write_text("BOT_TOKEN=1:x\n", encoding="utf-8")
    config["modules"] = {
        "role_manager": {}, "players": {}, "orders": {},
        "autosup_1_0": {"config": {"accounts": [], "open_wait_s": 0.3, "reply_wait_s": 0.3}},
        "away": {"config": {"accounts_dir": str(tmp_path)}},
        "bot": {"config": {"env_file": str(env), "botsup": {"operator_hours": "00:00-24:00"}}}}
    fake.client(BOT, "bot")
    fake.add_chat(PLAYER, "private", f"user {PLAYER}", members=(BOT,))
    fake.add_chat(INCOME, "supergroup", "bot income", members=(BOT,))
    fake.chats[LOGS].members.add(BOT)
    app = await started(app_factory(cfg=config, accounts=(ACCOUNT, BOT), modules=[
        RoleManagerModule(), PlayersModule(), OrdersModule(), Autosup10Module(), AwayModule(), BotModule()]))
    app.store.directory.set_group(bare(INCOME), "botincome")
    return app


async def deposit(app: App, dep: int, *, minutes: float, file: str) -> None:
    await app.db.pool.execute(
        "INSERT INTO orders_deposits (deposit_id, tg_id, mel_id, amount, status, created_at, receipt_at, receipt_file) "
        "VALUES ($1, $2, '5550001234', 1000, 'receipt', now() - make_interval(mins => $3::int + 5), "
        "now() - make_interval(mins => $3::int), $4)", dep, PLAYER, int(minutes), file)


async def link(app: App) -> None:
    await players_store.add_link(app.db.pool, PLAYER, MEL, source="test")


async def click(fake: FakeTelegram, text: str, button: str) -> None:
    """Press `button` under the newest message of the bot with `text`."""
    msg_id, markup = last_with(fake, text)
    fake.press(BOT, PLAYER, msg_id, PLAYER, buttons(markup)[button])


async def answer(fake: FakeTelegram, text: str, button: str, what: str) -> None:
    await wait_for(lambda: has(fake, text), timeout=30, what=what)
    await click(fake, text, button)


def sent(fake: FakeTelegram, chat: int = PLAYER) -> list[tuple[str, int]]:
    return [(text, msg_id) for account, c, text, msg_id in fake.sent if account == BOT and c == chat]


def has(fake: FakeTelegram, text: str) -> bool:
    return any(text in t for t, _ in sent(fake))


def last_with(fake: FakeTelegram, text: str) -> tuple[int, dict[str, Any] | None]:
    msg_id = next(m for t, m in reversed(sent(fake)) if text in t)
    return msg_id, fake.markups.get((BOT, PLAYER, msg_id))


def buttons(markup: dict[str, Any] | None) -> dict[str, str]:
    return {b["text"]: b["data"] for row in (markup or {}).get("inline", []) for b in row}


async def appeal(app: App) -> Any:
    return await app.db.pool.fetchrow("SELECT * FROM as1_appeals WHERE tg_id = $1 ORDER BY id DESC LIMIT 1", PLAYER)


async def is_(app: App, **want: Any) -> bool:
    row = await appeal(app)
    return row is not None and all(row[k] == v for k, v in want.items())


async def menu_press(fake: FakeTelegram, *codes: str) -> None:
    """«здравствуйте» → the menu; then the buttons `codes` one by one, each in the newest menu."""
    fake.post(PLAYER, PLAYER, "здравствуйте")
    await wait_for(lambda: has(fake, T.menu), what="the menu")
    for code in codes:
        n = len(sent(fake))
        menu_id = sent(fake)[-1][1]
        fake.press(BOT, PLAYER, menu_id, PLAYER, f"m:{code}")
        await wait_for(lambda n=n: len(sent(fake)) > n, timeout=30, what=f"the answer to {code}")


async def test_deposit_not_arrived_lt30_with_buttons(app_factory: AppFactory, fake: FakeTelegram,
                                                     config: dict[str, Any], tmp_path: Any, pg_dsn: str) -> None:
    app = await bot_app(app_factory, fake, config, tmp_path, pg_dsn)
    await deposit(app, 1600100, minutes=5, file="check_1.pdf")
    await link(app)
    await menu_press(fake, "deposit", "dop")
    await wait_for(lambda: has(fake, f"Ваш ID — {MEL}?"), timeout=30, what="«Ваш ID — …?»")
    row = await appeal(app)
    assert (row["origin"], row["status"], row["stage"], row["category"]) == ("bot", "open", "BS-MEL-CONFIRM", "DOP")
    _, markup = last_with(fake, "Ваш ID")
    assert buttons(markup) == {"Да": f"bs:{row['id']}:BS-MEL-CONFIRM:yes",
                               "Нет": f"bs:{row['id']}:BS-MEL-CONFIRM:reply",
                               T.back_button: f"bs:{row['id']}:BS-MEL-CONFIRM:_back",
                               "Позвать оператора": f"bs:{row['id']}:BS-MEL-CONFIRM:_op"}
    assert not sent(fake)[-1][0].startswith("Здравствуйте")  # the bot greets with its menu, not AS 1.0
    await click(fake, "Ваш ID", "Да")
    await answer(fake, "Обращаетесь по заявке #1600100 на 1 000 ₽", "Да", "«по этой заявке?»")
    await wait_for(lambda: has(fake, FACT), timeout=30, what="the factage of DOP<30")
    assert await is_(app, case_type="DOP<30", stage="DOP<30-FACT")
    fact_id, markup = last_with(fake, FACT)
    assert "Понятно, спасибо" in buttons(markup)
    fake.press(BOT, PLAYER, fact_id, PLAYER, buttons(markup)["Понятно, спасибо"])
    await wait_for(lambda: is_(app, status="closed", close_reason="done"), timeout=30, what="closed by the button")
    await wait_for(lambda: sent(fake)[-1][0] in FAREWELLS, timeout=30, what="the farewell")
    assert (BOT, PLAYER, sent(fake)[-1][1]) not in fake.markups  # bare
    # an old button does nothing
    n = len(sent(fake))
    fake.press(BOT, PLAYER, fact_id, PLAYER, buttons(markup)["Понятно, спасибо"])
    fake.post(PLAYER, PLAYER, "ещё")
    await wait_for(lambda: has(fake, T.menu) and sent(fake)[-1][0] == T.menu, timeout=30, what="the menu again")
    assert len(sent(fake)) == n + 1


async def test_back_steps_to_the_previous_question_then_to_the_menu(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any], tmp_path: Any, pg_dsn: str) -> None:
    app = await bot_app(app_factory, fake, config, tmp_path, pg_dsn)
    await menu_press(fake, "deposit", "dop")
    await wait_for(lambda: has(fake, ASK_ID), timeout=30, what="the ID asked (no MelID known)")
    fake.post(PLAYER, PLAYER, "мой айди 5550009999")
    await wait_for(lambda: has(fake, RECEIPT), timeout=30, what="the receipt asked (no deposit to offer)")
    assert await app.db.pool.fetchval("SELECT count(*) FROM players_links WHERE tg_id = $1 AND mel_id = $2",
                                      PLAYER, "5550009999") == 1  # the MelID kept in players
    fake.post(PLAYER, PLAYER, "", media_type="pdf", file_name="unknown.pdf")  # no such deposit
    await wait_for(lambda: has(fake, NUMBER), timeout=30, what="the number asked")
    number_id, markup = last_with(fake, NUMBER)
    fake.press(BOT, PLAYER, number_id, PLAYER, buttons(markup)[T.back_button])
    await wait_for(lambda: [t for t, _ in sent(fake)].count(RECEIPT) == 2, timeout=30, what="the receipt again")
    assert await is_(app, stage="DOP-ASK-RECEIPT", status="open")
    receipt_id, markup = last_with(fake, RECEIPT)
    fake.press(BOT, PLAYER, number_id, PLAYER, buttons(last_with(fake, NUMBER)[1])[T.back_button])  # old: nothing
    fake.press(BOT, PLAYER, receipt_id, PLAYER, buttons(markup)[T.back_button])
    await wait_for(lambda: sum(ASK_ID in t for t, _ in sent(fake)) == 2, timeout=30, what="the ID asked again")
    await click(fake, ASK_ID, T.back_button)
    await wait_for(lambda: is_(app, status="closed", close_reason="back"), timeout=30, what="closed by «Назад»")
    await wait_for(lambda: sent(fake)[-1][0] == "Вопрос по депозиту", timeout=30, what="the submenu again")
    assert [t for t, _ in sent(fake)].count(RECEIPT) == 2


async def test_operator_button_hands_over_with_the_card(app_factory: AppFactory, fake: FakeTelegram,
                                                        config: dict[str, Any], tmp_path: Any, pg_dsn: str) -> None:
    app = await bot_app(app_factory, fake, config, tmp_path, pg_dsn)
    await link(app)
    await menu_press(fake, "withdrawal", "ww")
    await answer(fake, "Ваш ID", "Да", "«Ваш ID — …?»")
    await wait_for(lambda: has(fake, "четырехзначный код вывода"), timeout=30, what="the code asked")
    fake.post(PLAYER, PLAYER, "не пришёл вывод")
    await wait_for(lambda: app.db.pool.fetchval("SELECT count(*) FROM as1_messages"), timeout=30, what="kept")
    code_id, markup = last_with(fake, "четырехзначный код вывода")
    fake.press(BOT, PLAYER, code_id, PLAYER, buttons(markup)["Позвать оператора"])
    await wait_for(lambda: has(fake, HANDOVER), timeout=30, what="«Передал ваш вопрос оператору»")
    _, markup = last_with(fake, HANDOVER)
    assert sent(fake)[-1][0] == HANDOVER and markup == {"keyboard": [[T.close_button]]}
    row = await appeal(app)
    assert (row["status"], row["stage"], row["category"]) == ("operator", "HANDOVER", "WW")
    await wait_for(lambda: sent(fake, INCOME), timeout=30, what="the card")
    card = sent(fake, INCOME)[0][0]
    assert f"Обращение #{row['id']} — открыто" in card and "кнопка: Вывод не поступил" in card
    assert card.endswith("текст: не пришёл вывод")
    # now an appeal of the operator: messages kept, the card edited, «Закрыть обращение» closes
    fake.post(PLAYER, PLAYER, T.close_button)
    await wait_for(lambda: is_(app, status="closed", close_reason="player"), timeout=30, what="closed")


async def test_how2dop_then_yes_goes_to_the_operator(app_factory: AppFactory, fake: FakeTelegram,
                                                     config: dict[str, Any], tmp_path: Any, pg_dsn: str) -> None:
    app = await bot_app(app_factory, fake, config, tmp_path, pg_dsn)
    await menu_press(fake, "deposit", "how2dop")
    await wait_for(lambda: has(fake, MORE), timeout=30, what="the extra question")
    assert has(fake, HOW2DOP) and await is_(app, case_type="HOW2DOP", stage="MORE")
    more_id, markup = last_with(fake, MORE)
    assert {"Да", "Нет, спасибо", T.back_button, "Позвать оператора"} == set(buttons(markup))
    fake.press(BOT, PLAYER, more_id, PLAYER, buttons(markup)["Да"])
    await wait_for(lambda: has(fake, HANDOVER), timeout=30, what="the handover")
    assert has(fake, "Сейчас помогу разобраться") and await is_(app, status="operator")


async def test_typed_answer_is_read_as_in_autosup(app_factory: AppFactory, fake: FakeTelegram,
                                                  config: dict[str, Any], tmp_path: Any, pg_dsn: str) -> None:
    """A typed «нет, спасибо» instead of the button: the same result."""
    app = await bot_app(app_factory, fake, config, tmp_path, pg_dsn)
    await menu_press(fake, "withdrawal", "how2ww")
    await wait_for(lambda: has(fake, MORE), timeout=30, what="the extra question")
    fake.post(PLAYER, PLAYER, "нет, спасибо")
    await wait_for(lambda: is_(app, status="closed", close_reason="done"), timeout=30, what="closed")
    await wait_for(lambda: sent(fake)[-1][0] in FAREWELLS, timeout=30, what="the farewell")


async def test_back_from_the_first_step_shows_the_submenu(app_factory: AppFactory, fake: FakeTelegram,
                                                          config: dict[str, Any], tmp_path: Any, pg_dsn: str) -> None:
    app = await bot_app(app_factory, fake, config, tmp_path, pg_dsn)
    await menu_press(fake, "deposit", "how2dop")
    await wait_for(lambda: has(fake, MORE), timeout=30, what="the extra question")
    more_id, markup = last_with(fake, MORE)
    fake.press(BOT, PLAYER, more_id, PLAYER, buttons(markup)[T.back_button])
    # MORE is the only question asked: «Назад» leaves the appeal for the menu it came from
    await wait_for(lambda: sent(fake)[-1][0] == "Вопрос по депозиту", timeout=30, what="the submenu")
    assert await is_(app, status="closed", close_reason="back")


def test_operator_hours() -> None:
    cfg = BotConfig(botsup=BotsupConfig(operator_hours="11:00-23:00"))
    assert BS_flow.off_hours(cfg, datetime(2026, 12, 8, 5, 0, tzinfo=UTC))  # 08:00 MSK
    assert not BS_flow.off_hours(cfg, datetime(2026, 12, 8, 12, 0, tzinfo=UTC))  # 15:00 MSK
    assert BS_flow.parse("bs:12:DOP>30-HOLD:_back") == (12, "DOP>30-HOLD", "_back")
    assert BS_flow.parse("m:deposit") is None


async def ww_card(app: App, fake: FakeTelegram, code: str, extra: str = "") -> None:
    """A withdrawal of PLAYER in orders, from its card in a WW group (the live intake)."""
    await app.db.pool.execute(
        "INSERT INTO orders_withdrawals (chat_id, msg_id, tg_id, mel_id, code, amount, result, message_date, "
        "edit_date, fields, source) VALUES (-1009, $1, $2, $3, $4, 7000, $5, now() - interval '1 hour', "
        "now() - interval '1 hour', '{}', 'live')",
        abs(hash(code)) % 100000, PLAYER, MEL, code, "success" if "✅" in extra else "none")


async def test_withdrawal_open_is_answered_and_closed_by_the_bot(app_factory: AppFactory, fake: FakeTelegram,
                                                                config: dict[str, Any], tmp_path: Any,
                                                                pg_dsn: str) -> None:
    """No ✅ yet: the factage of the 48 h, «Понятно, спасибо» - the bot closes the appeal itself."""
    app = await bot_app(app_factory, fake, config, tmp_path, pg_dsn)
    await link(app)
    await ww_card(app, fake, "Qw3e")
    await menu_press(fake, "withdrawal", "ww")
    await answer(fake, "Ваш ID", "Да", "«Ваш ID — …?»")
    await answer(fake, "Обращаетесь по выводу Qw3e на 7 000 ₽", "Да", "«по этому выводу?»")
    await answer(fake, "Время ожидания зачисления - до 48 часов", "Понятно, спасибо", "the factage of WW")
    await wait_for(lambda: is_(app, status="closed", close_reason="done", case_type="WW<48"), timeout=30,
                   what="closed by the bot")


async def test_candidate_no_asks_the_receipt_and_a_credited_deposit_is_answered(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any], tmp_path: Any, pg_dsn: str) -> None:
    app = await bot_app(app_factory, fake, config, tmp_path, pg_dsn)
    await link(app)
    await deposit(app, 1600300, minutes=5, file="a.pdf")
    await deposit(app, 1600301, minutes=40, file="b.pdf")
    await app.db.pool.execute("UPDATE orders_deposits SET status = 'success', final_at = now(), "
                              "created_at = now() - interval '2 hours' WHERE deposit_id = 1600301")
    await menu_press(fake, "deposit", "dop")
    await answer(fake, "Ваш ID", "Да", "«Ваш ID — …?»")
    await answer(fake, "Обращаетесь по заявке #1600300", "Нет", "the newest deposit offered")
    await wait_for(lambda: has(fake, RECEIPT), timeout=30, what="the receipt asked after «Нет»")
    fake.post(PLAYER, PLAYER, "", media_type="pdf", file_name="b.pdf")
    await wait_for(lambda: has(fake, "Депозит по заявке 1600301 зачислен"), timeout=30, what="credited")
    await answer(fake, MORE, "Нет, спасибо", "the extra question")
    await wait_for(lambda: is_(app, status="closed", close_reason="done"), timeout=30, what="closed by the bot")
