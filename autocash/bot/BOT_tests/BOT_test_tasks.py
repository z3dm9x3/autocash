"""Bot (D-BOT-8) end to end on the fake Telegram: the tasks of the cashiers to the task groups of the managers.

A cashier → the menu of tasks → «Записаться на полигон» → a date → an hour → the card (no field titles) with the buttons
in the task group of the manager of his kassa → «Взять в работу» → «Выполнено»; «Другая задача» asks for the text;
no group of the manager → the common task group; the board of the group is posted, pinned and edited.
"""

from __future__ import annotations

from typing import Any

from autocash.bot import BOT_tasks
from autocash.bot.BOT_config import BotConfig, BotTexts, TaskTexts
from autocash.bot.BOT_module import BotModule
from autocash.core.app import App
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_ids import bare
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for

BOT = 8900
CASHER = 8901
LENA = 8902  # the manager who presses
STRANGER = 8903  # a user in the group: his presses do nothing
LENA_GROUP = -1001000000891  # the task group of Lena
COMMON = -1001000000892  # the common task group
DOP = -1001000000893  # the DOP group of the kassa Палпи
T = TaskTexts()


def bot_sent(fake: FakeTelegram, chat_id: int) -> list[tuple[str, int]]:
    """What the bot wrote in the chat, without the message that takes away the keyboard of the old bot (D-BOT-9)."""
    return [(text, msg_id) for account, chat, text, msg_id in fake.sent
            if account == BOT and chat == chat_id and text != BotTexts().keyboard_cleared]


def edits(fake: FakeTelegram, chat_id: int) -> list[tuple[int, str]]:
    return [(msg_id, text) for account, chat, msg_id, text in fake.edits if account == BOT and chat == chat_id]


async def tasks_app(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any], tmp_path: Any) -> App:
    env = tmp_path / "bot.env"
    env.write_text("BOT_TOKEN=1:x\n", encoding="utf-8")
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {},
                         "bot": {"config": {"env_file": str(env), "tasks": {"work_from": "00:00",
                                                                            "work_to": "24:00"}}}}
    fake.client(BOT, "bot")
    fake.add_chat(CASHER, "private", "cashier", members=(BOT,))
    for chat in (LENA_GROUP, COMMON):
        fake.add_chat(chat, "supergroup", "tasks", members=(BOT,))
    fake.chats[LOGS].members.add(BOT)
    app = await started(app_factory(cfg=config, accounts=(ACCOUNT, BOT), modules=[
        RoleManagerModule(), PlayersModule(), OrdersModule(), BotModule()]))
    pool = app.db.pool
    await pool.execute("INSERT INTO rm_users (tg_id, role, username) VALUES ($1, 'casher', 'kassir'), "
                       "($2, 'manager', 'lena') ON CONFLICT (tg_id) DO UPDATE SET role = EXCLUDED.role, "
                       "username = EXCLUDED.username", CASHER, LENA)
    for chat, name in ((LENA_GROUP, "Lena"), (COMMON, None)):
        await pool.execute("INSERT INTO rm_groups (group_tg_id, role, manager_name) VALUES ($1, 'mgr', $2) "
                           "ON CONFLICT (group_tg_id) DO UPDATE SET role = 'mgr', manager_name = $2", bare(chat), name)
        app.store.directory.set_group(bare(chat), "mgr")
    return app


def said(phrases: list[str], kind: str, who: str = "@lena") -> set[str]:
    """Every text of a list of phrases of the cashier («взята в работу», «выполнена») for a task."""
    return {p.format(kind=kind, who=who) for p in phrases}


async def give_kassa(app: App, manager: str | None) -> None:
    """The cashier issued a requisite in the DOP group of the kassa Палпи; its manager is `manager`."""
    pool = app.db.pool
    await pool.execute("INSERT INTO orders_kassas (chat_id, title, role) VALUES ($1, 'DOP Палпи', 'dop')", DOP)
    await pool.execute("UPDATE orders_cassa SET manager = $2 WHERE cassa_id = "
                       "(SELECT cassa_id FROM orders_kassas WHERE chat_id = $1)", DOP, manager)
    await pool.execute("INSERT INTO orders_requisites (chat_id, msg_id, cashier_tg, cashier_msg, issued_at, source) "
                       "VALUES ($1, 1, $2, 1, now(), 'live')", DOP, CASHER)


async def test_polygon_take_done_and_board(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                           tmp_path: Any) -> None:
    app = await tasks_app(app_factory, fake, config, tmp_path)
    await give_kassa(app, "lena")  # the case of the name does not matter
    fake.post(CASHER, CASHER, "/start")
    await wait_for(lambda: bot_sent(fake, CASHER), what="the menu of tasks")
    (text, menu_id), = bot_sent(fake, CASHER)
    assert text == T.menu
    assert [row[0]["text"] for row in fake.markups[(BOT, CASHER, menu_id)]["inline"]] == [
        "Записаться на полигон", "Создать конкурс", "Другая задача"]

    fake.press(BOT, CASHER, menu_id, CASHER, "c:k:polygon")
    await wait_for(lambda: edits(fake, CASHER), what="the dates")
    dates = fake.markups[(BOT, CASHER, menu_id)]["inline"]
    assert len(dates) == 6 and dates[-1][0]["text"] == T.back  # 5 days and «Назад»
    day = dates[1][0]["data"].split(":")[3]  # the day after tomorrow
    fake.press(BOT, CASHER, menu_id, CASHER, dates[1][0]["data"])
    await wait_for(lambda: len(edits(fake, CASHER)) == 2, what="the hours")
    hours = [b["text"] for row in fake.markups[(BOT, CASHER, menu_id)]["inline"][:-1] for b in row]
    assert hours == [f"{h:02d}:00" for h in range(11, 19)]
    fake.press(BOT, CASHER, menu_id, CASHER, f"c:h:polygon:{day}:14")

    await wait_for(lambda: bot_sent(fake, LENA_GROUP), what="the card in the group of Lena")
    card, card_id = bot_sent(fake, LENA_GROUP)[0]
    lines = [line for line in card.split("\n") if line]  # without the empty lines between the blocks
    assert lines[:3] == ["📌 #1 Запись на полигон", "🏪 Касса: Палпи", "👤 Кассир: @kassir"]
    assert lines[3].startswith("🗓 Когда: ") and lines[3].endswith("14:00") and lines[4].startswith("🕐 Создана: ")
    assert lines[3].startswith(f"🗓 Когда: {day[8:10]}.{day[5:7]}") and len(lines) == 5
    buttons = fake.markups[(BOT, LENA_GROUP, card_id)]["inline"][0]
    assert [b["text"] for b in buttons] == [T.take, T.refuse]
    assert [b.get("style") for b in buttons] == ["success", "danger"]  # green and red (D-BOT-11)
    assert not bot_sent(fake, COMMON)
    sent = T.sent.format(kind="Запись на полигон")
    assert "#" not in sent
    await wait_for(lambda: any(t == sent for t, _ in bot_sent(fake, CASHER)), what="«отправлена»")

    task_id = await app.db.pool.fetchval("SELECT id FROM bot_tasks")
    fake.press(BOT, LENA_GROUP, card_id, STRANGER, f"t:take:{task_id}")  # not a manager: nothing
    await app.idle()
    assert await app.db.pool.fetchval("SELECT status FROM bot_tasks") == "new"
    fake.press(BOT, LENA_GROUP, card_id, LENA, f"t:take:{task_id}")
    await wait_for(lambda: any(m == card_id for m, _ in edits(fake, LENA_GROUP)), what="taken")
    assert edits(fake, LENA_GROUP)[-1][1].endswith("🔄 В работе — @lena")
    buttons = fake.markups[(BOT, LENA_GROUP, card_id)]["inline"][0]
    assert [b["text"] for b in buttons] == [T.done, T.decline]
    assert [b.get("style") for b in buttons] == ["success", "danger"]
    fake.press(BOT, LENA_GROUP, card_id, LENA, f"t:take:{task_id}")  # twice: nothing
    fake.press(BOT, LENA_GROUP, card_id, LENA, f"t:done:{task_id}")
    await wait_for(lambda: any(t.endswith("✅ Выполнено — @lena") for m, t in edits(fake, LENA_GROUP)), what="done")
    assert (BOT, LENA_GROUP, card_id) not in fake.markups  # no buttons after the end
    taken, done = said(T.notify_taken, "Запись на полигон"), said(T.notify_done, "Запись на полигон")
    await wait_for(lambda: any(t in done for t, _ in bot_sent(fake, CASHER)), what="the cashier is told")
    sent_text = T.sent.format(kind="Запись на полигон")
    told = [t for t, _ in bot_sent(fake, CASHER) if "«Запись на полигон»" in t and t != sent_text]
    assert len(told) == 2 and told[0] in taken and told[1] in done  # a phrase by chance, no number of the task
    assert all("#" not in t for t in told)
    assert await app.db.pool.fetchval("SELECT status FROM bot_tasks") == "done"

    # The board of the group: posted and pinned; the done task left it.
    await wait_for(lambda: any(t.startswith("Задачи (") for t, _ in bot_sent(fake, LENA_GROUP)), what="the board")
    board_id = next(m for t, m in bot_sent(fake, LENA_GROUP) if t.startswith("Задачи ("))
    await wait_for(lambda: (BOT, LENA_GROUP, board_id) in fake.pins, what="the board pinned")
    await wait_for(lambda: any(m == board_id and t.startswith("Задачи (0)") for m, t in edits(fake, LENA_GROUP))
                   or any(m == board_id and t.startswith("Задачи (0)") for t, m in bot_sent(fake, LENA_GROUP)),
                   what="the board without the done task", timeout=40)


async def test_other_task_asks_text_and_goes_to_the_common_group(app_factory: AppFactory, fake: FakeTelegram,
                                                                 config: dict[str, Any], tmp_path: Any) -> None:
    app = await tasks_app(app_factory, fake, config, tmp_path)
    await give_kassa(app, "Olga")  # Olga has no task group: the common one
    fake.post(CASHER, CASHER, "привет")
    await wait_for(lambda: bot_sent(fake, CASHER), what="the menu")
    menu_id = bot_sent(fake, CASHER)[0][1]
    fake.press(BOT, CASHER, menu_id, CASHER, "c:k:other")
    await wait_for(lambda: edits(fake, CASHER), what="«Напишите текст»")
    assert edits(fake, CASHER)[0][1] == T.ask_text.format(kind="Другая задача")
    fake.post(CASHER, CASHER, "Нужна новая сим-карта")
    await wait_for(lambda: bot_sent(fake, COMMON), what="the card in the common group")
    card, card_id = bot_sent(fake, COMMON)[0]
    assert [x for x in card.split("\n") if x][:4] == ["📌 #1 Другая задача", "🏪 Касса: Палпи", "👤 Кассир: @kassir",
                                       "💬 Нужна новая сим-карта"]
    task_id = await app.db.pool.fetchval("SELECT id FROM bot_tasks")
    fake.press(BOT, COMMON, card_id, LENA, f"t:refuse:{task_id}")
    await wait_for(lambda: any(t.endswith("❌ Отказано — @lena") for _, t in edits(fake, COMMON)), what="refused")
    await wait_for(lambda: any(t == T.notify_refused.format(kind="Другая задача")
                               for t, _ in bot_sent(fake, CASHER)), what="the cashier is told")
    assert await app.db.pool.fetchval("SELECT status FROM bot_tasks") == "refused"
    assert not await app.db.pool.fetchval("SELECT count(*) FROM bot_task_drafts")


async def test_no_task_group_tells_the_cashier(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                               tmp_path: Any) -> None:
    app = await tasks_app(app_factory, fake, config, tmp_path)
    for chat in (LENA_GROUP, COMMON):
        app.store.directory.set_group(bare(chat), "other")
    fake.post(CASHER, CASHER, "привет")
    await wait_for(lambda: bot_sent(fake, CASHER), what="the menu")
    fake.press(BOT, CASHER, bot_sent(fake, CASHER)[0][1], CASHER, "c:k:contest")
    await wait_for(lambda: edits(fake, CASHER), what="«Напишите текст»")
    fake.post(CASHER, CASHER, "Конкурс на выходные")
    await wait_for(lambda: any(t == T.no_group for t, _ in bot_sent(fake, CASHER)), what="«некому принять»")
    assert not await app.db.pool.fetchval("SELECT count(*) FROM bot_tasks")
    assert BOT_tasks.card_key(1) == "bot:task:1:card"


async def test_kassa_and_manager_of_a_cashier_from_the_sheet(app_factory: AppFactory, fake: FakeTelegram,
                                                             config: dict[str, Any], tmp_path: Any) -> None:
    """The Google sheet (D-ORDERS-21): the cashier of Polygon has no requisite in orders - his kassas and manager are
    the rows with his ID TG; «ЛЕНА» of the sheet finds the group «Лена» (no case)."""
    app = await tasks_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    await pool.execute("UPDATE rm_groups SET manager_name = 'Лена' WHERE group_tg_id = $1", bare(LENA_GROUP))
    await pool.execute("INSERT INTO orders_cassa_sheet (row_no, tab, name, manager, cashier_tg) VALUES "
                       "(2, 'Лист2', 'Echo Pay', 'ЛЕНА', $1), (3, 'Лист2', 'More Pay', NULL, $1), "
                       "(4, 'Лист2', 'Echo Pay', 'Лена', $1)", CASHER)
    cassa = await BOT_tasks.cassa_of(pool, CASHER)
    assert (cassa.name, cassa.manager) == ("Echo Pay, More Pay", "ЛЕНА")
    fake.post(CASHER, CASHER, "привет")
    await wait_for(lambda: bot_sent(fake, CASHER), what="the menu")
    fake.press(BOT, CASHER, bot_sent(fake, CASHER)[0][1], CASHER, "c:k:other")
    await wait_for(lambda: edits(fake, CASHER), what="«Напишите текст»")
    fake.post(CASHER, CASHER, "Текст")
    await wait_for(lambda: bot_sent(fake, LENA_GROUP), what="the card in the group of Лена")
    assert bot_sent(fake, LENA_GROUP)[0][0].splitlines()[2] == "🏪 Касса: Echo Pay, More Pay"


async def test_the_sheet_spelling_finds_the_group_of_the_code(app_factory: AppFactory, fake: FakeTelegram,
                                                             config: dict[str, Any], tmp_path: Any) -> None:
    """D-RM-32: «Данил» of the sheet → the code danil → the group `/grole … manager danil`; a named manager signs his
    presses with his name; an unknown manager → the common group."""
    app = await tasks_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    await pool.execute("INSERT INTO rm_managers (code, name) VALUES ('danil', 'Данил'), ('nastya', 'Настя')")
    await pool.execute("UPDATE rm_groups SET manager_name = 'danil' WHERE group_tg_id = $1", bare(LENA_GROUP))
    await pool.execute("UPDATE rm_users SET manager_code = 'danil' WHERE tg_id = $1", LENA)
    await give_kassa(app, "ДАНИЛ")
    fake.post(CASHER, CASHER, "привет")
    await wait_for(lambda: bot_sent(fake, CASHER), what="the menu")
    fake.press(BOT, CASHER, bot_sent(fake, CASHER)[0][1], CASHER, "c:k:other")
    await wait_for(lambda: edits(fake, CASHER), what="«Напишите текст»")
    fake.post(CASHER, CASHER, "Нужна касса")
    await wait_for(lambda: bot_sent(fake, LENA_GROUP), what="the card in the group of danil")
    card_id = bot_sent(fake, LENA_GROUP)[0][1]
    assert not bot_sent(fake, COMMON)
    task_id = await pool.fetchval("SELECT id FROM bot_tasks")
    fake.press(BOT, LENA_GROUP, card_id, LENA, f"t:take:{task_id}")
    await wait_for(lambda: any(t.endswith("🔄 В работе — Данил") for _, t in edits(fake, LENA_GROUP)), what="taken")


async def test_the_keyboard_of_the_old_bot_goes_once(app_factory: AppFactory, fake: FakeTelegram,
                                                    config: dict[str, Any], tmp_path: Any) -> None:
    """D-BOT-9: the first message of a user takes away the reply keyboard of the old bot, before the answer; once."""
    app = await tasks_app(app_factory, fake, config, tmp_path)
    fake.post(CASHER, CASHER, "Тикеты")  # a button of the old keyboard
    await wait_for(lambda: bot_sent(fake, CASHER), what="the menu")
    fake.post(CASHER, CASHER, "Проверка кассы")
    await wait_for(lambda: len(bot_sent(fake, CASHER)) == 2, what="the menu again")
    texts = [t for a, c, t, _ in fake.sent if a == BOT and c == CASHER]
    assert texts == [BotTexts().keyboard_cleared, T.menu, T.menu]
    assert await app.db.pool.fetchval("SELECT markup::text FROM outbound_tasks WHERE rule = 'bot.keyboard.remove'") \
        == '{"remove": true}'


def test_the_age_and_the_lines_of_the_board() -> None:
    """D-BOT-11: `#56 TestCash Конкурс - 2 дня 15 часов`; every other type is «Вопрос»; a link to every card."""
    from datetime import UTC, datetime, timedelta

    from autocash.bot import BOT_board
    from autocash.bot.BOT_config import BotConfig

    assert [BOT_board.age(s) for s in (2 * 86400 + 15 * 3600, 86400, 5 * 86400 + 11 * 3600, 21 * 3600 + 5 * 60,
                                       3 * 3600 + 12 * 60, 12 * 60, 61, 20)] == [
        "2 дня 15 часов", "1 день", "5 дней 11 часов", "21 час 5 минут", "3 часа 12 минут", "12 минут",
        "1 минута", "меньше минуты"]
    now = datetime.now(UTC)
    rows = [{"id": 56, "kind": "contest", "cassa_name": "TestCash", "created_at": now - timedelta(days=2, hours=15),
             "chat_id": LENA_GROUP, "card_msg": 7, "status": "new"},
            {"id": 57, "kind": "other", "cassa_name": "MONGI", "created_at": now - timedelta(minutes=12),
             "chat_id": LENA_GROUP, "card_msg": 8, "status": "taken"},
            {"id": 58, "kind": "polygon", "cassa_name": "Палпи", "created_at": now - timedelta(hours=1),
             "chat_id": LENA_GROUP, "card_msg": None, "status": "new"}]
    text, entities = BOT_board.text_of(BotConfig(), rows, now)
    lines = text.splitlines()
    assert lines[:4] == ["Задачи (3)", "#56 TestCash Конкурс - 2 дня 15 часов", "#57 MONGI Вопрос - 12 минут",
                         "#58 Палпи Полигон - 1 час"]
    assert lines[4] == "Итого: 3 · Конкурс 1 · Вопрос 1 · Полигон 1"
    assert [e["url"].rsplit("/", 1)[1] for e in entities] == ["7", "8"]  # no link to a card not delivered yet


async def test_the_contact_of_the_kassa_is_in_the_card(app_factory: AppFactory, fake: FakeTelegram,
                                                       config: dict[str, Any], tmp_path: Any) -> None:
    """D-BOT-11: the contact of the sheet («cash_work_tg_account») - `📞 Контакт кассы: @username`, if there is one."""
    app = await tasks_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    await pool.execute("UPDATE rm_groups SET manager_name = 'Лена' WHERE group_tg_id = $1", bare(LENA_GROUP))
    await pool.execute("INSERT INTO orders_cassa_sheet (row_no, tab, name, manager, cashier_tg, contact) VALUES "
                       "(2, 'Все кассы', 'Echo Pay', 'Лена', $1, 'Akpref')", CASHER)
    assert BOT_tasks.contact_of("Akpref") == "@Akpref" and BOT_tasks.contact_of("@x_user") == "@x_user"
    assert BOT_tasks.contact_of("  ") is None and BOT_tasks.contact_of(None) is None
    fake.post(CASHER, CASHER, "привет")
    await wait_for(lambda: bot_sent(fake, CASHER), what="the menu")
    fake.press(BOT, CASHER, bot_sent(fake, CASHER)[0][1], CASHER, "c:k:other")
    await wait_for(lambda: edits(fake, CASHER), what="«Напишите текст»")
    fake.post(CASHER, CASHER, "Текст")
    await wait_for(lambda: bot_sent(fake, LENA_GROUP), what="the card")
    lines = [x for x in bot_sent(fake, LENA_GROUP)[0][0].splitlines() if x]
    assert lines[:4] == ["📌 #1 Другая задача", "🏪 Касса: Echo Pay", "👤 Кассир: @kassir", "📞 Контакт кассы: @Akpref"]


async def test_my_tasks_of_a_manager(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                     tmp_path: Any) -> None:
    """D-BOT-11: the button «Мои заявки» of a manager - the open tasks of his named group and those he took, a link to
    every card; the tasks of the other groups are not there."""
    app = await tasks_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    await pool.execute("INSERT INTO rm_managers (code, name) VALUES ('lena', 'Лена') ON CONFLICT DO NOTHING")
    await pool.execute("UPDATE rm_groups SET manager_name = 'lena' WHERE group_tg_id = $1", bare(LENA_GROUP))
    await pool.execute("UPDATE rm_users SET manager_code = 'lena' WHERE tg_id = $1", LENA)
    for kind, chat, status, taken_by in (("contest", LENA_GROUP, "new", None), ("other", LENA_GROUP, "taken", LENA),
                                         ("other", COMMON, "new", None), ("other", LENA_GROUP, "done", LENA)):
        await pool.execute("INSERT INTO bot_tasks (kind, cashier_tg, cassa_name, chat_id, bot_id, status, taken_by) "
                           "VALUES ($1, $2, 'Палпи', $3, $4, $5, $6)", kind, CASHER, chat, BOT, status, taken_by)
    fake.add_chat(LENA, "private", "lena", members=(BOT,))
    fake.post(LENA, LENA, "/start")
    await wait_for(lambda: bot_sent(fake, LENA), what="the menu of the manager")
    (text, menu_id), = bot_sent(fake, LENA)
    assert text == "Меню менеджера"
    assert [b["data"] for row in fake.markups[(BOT, LENA, menu_id)]["inline"] for b in row] == ["mt:mine"]
    fake.press(BOT, LENA, menu_id, LENA, "mt:mine")
    await wait_for(lambda: len(bot_sent(fake, LENA)) == 2, what="the list")
    lines = bot_sent(fake, LENA)[1][0].splitlines()
    assert lines[0] == "📋 Мои заявки (2)" and lines[1].startswith("#1 Палпи Конкурс - ")
    assert lines[2].startswith("#2 Палпи Вопрос - ") and lines[2].endswith(T.mine_yours)
    assert lines[3].startswith("Итого: 2")


async def test_the_polygon_is_for_the_kassas_of_russia_only(app_factory: AppFactory, fake: FakeTelegram,
                                                            config: dict[str, Any], tmp_path: Any) -> None:
    app = await tasks_app(app_factory, fake, config, tmp_path)
    await app.db.pool.execute("INSERT INTO orders_cassa_sheet (row_no, tab, name, manager, cashier_tg, geo) VALUES "
                              "(2, 't', 'Ош Pay', 'lena', $1, 'Кыргызстан')", CASHER)
    fake.post(CASHER, CASHER, "/start")
    await wait_for(lambda: bot_sent(fake, CASHER), what="the menu of tasks")
    (_, menu_id), = bot_sent(fake, CASHER)
    buttons = [row[0]["text"] for row in fake.markups[(BOT, CASHER, menu_id)]["inline"]]
    assert buttons == ["Создать конкурс", "Другая задача"]
    fake.press(BOT, CASHER, menu_id, CASHER, "c:k:polygon")  # an old button

    async def menus() -> bool:  # the same menu again: Telegram has nothing to change, the Outbox has the task
        return bool(await app.db.pool.fetchval(
            "SELECT count(*) = 2 FROM outbound_tasks WHERE rule = 'bot.casher.menu'"))

    await wait_for(menus, what="the menu again")
    assert not await app.db.pool.fetchval("SELECT count(*) FROM outbound_tasks WHERE rule = 'bot.casher.date'")


async def test_the_card_is_blocks_with_marks(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                             tmp_path: Any) -> None:
    app = await tasks_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    task_id = await pool.fetchval(
        "INSERT INTO bot_tasks (kind, cashier_tg, chat_id, cassa_name, text, bot_id) VALUES ('contest', 7, $1, "
        "'Pay 🚀', 'Трям', 8900) RETURNING id", LENA_GROUP)
    text, entities, _ = await BOT_tasks.render(pool, BotConfig(), task_id)
    assert text.split("\n\n")[:3] == [f"📌 #{task_id} Создать конкурс", "🏪 Касса: Pay 🚀\n👤 Кассир: 7", "💬 Трям"]
    raw = text.encode("utf-16-le")
    marked = [(e["_"][len("MessageEntity"):], raw[2 * e["offset"]:2 * (e["offset"] + e["length"])].decode("utf-16-le"))
              for e in entities]
    assert marked[:4] == [("Bold", f"📌 #{task_id} Создать конкурс"), ("Bold", "Pay 🚀"), ("Code", "7"),
                          ("Blockquote", "💬 Трям")]
    assert marked[4][0] == "Italic" and len(marked) == 5
