"""«ℹ️ Informator ℹ️» (IF, D-IF-1) end to end on the fake Telegram: the dialog of an admin → a mailing → the groups /
the group info → the report.

Groups: the text with a picture goes to the chosen groups (a picture through its card in cbcdb), only the active ones
when «Активные» is on. Players: the text once into the group info, then `/send_to_user <TGID>` as an answer to it for
every player, one after another; the platform answers «не найден» - the player is in «Не отправлено»; «Всем» - one
`/mailing`. Nobody but admin / dev sees the button.
"""

from __future__ import annotations

from typing import Any

from autocash.bot.BOT_config import BotTexts
from autocash.bot.BOT_module import BotModule
from autocash.core.app import App
from autocash.core.config.loader import bare_group_id
from autocash.modules.combinator.CBC.CBC_module import CBContentModule
from autocash.modules.informator import IF_text as T
from autocash.modules.informator.IF_module import InformatorModule
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for

BOT = 9500
ADMIN = 9501
MANAGER = 9502
DOP1, DOP2, DOP3, WW1 = -1001000000951, -1001000000952, -1001000000953, -1001000000954
INFO = -1001000000955
INFO_GROUP = -5000000955  # the group info as an ordinary group: every account numbers its messages
ACCOUNT2 = 112  # a second user account of the pool
DB = -1001000000956  # cbcdb
CBC = -1001000000957
PLATFORM = 9510  # the platform bot of the kassas: it answers /send_to_user in the group info
PLAYER_TG, OTHER_TG = 7771, 7772


def bot_sent(fake: FakeTelegram, chat_id: int) -> list[tuple[str, int]]:
    return [(text, msg_id) for account, chat, text, msg_id in fake.sent
            if account == BOT and chat == chat_id and text != BotTexts().keyboard_cleared]


def buttons(fake: FakeTelegram, chat_id: int, msg_id: int) -> list[str]:
    return [b.get("data") or b.get("url") or "" for row in fake.markups[(BOT, chat_id, msg_id)]["inline"] for b in row]


def labels(fake: FakeTelegram, chat_id: int, msg_id: int) -> list[str]:
    return [b["text"] for row in fake.markups[(BOT, chat_id, msg_id)]["inline"] for b in row]


async def answer(fake: FakeTelegram, wanted: str, before: int, user: int = ADMIN) -> int:
    """The message of the bot (sent or edited) whose text starts with `wanted`, after `before` messages."""
    def found() -> bool:
        return (any(t.startswith(wanted) for t, _ in bot_sent(fake, user)[before:])
                or any(c == user and t.startswith(wanted) for a, c, _, t in fake.edits if a == BOT))

    await wait_for(found, what=wanted)
    sent = [m for t, m in bot_sent(fake, user)[before:] if t.startswith(wanted)]
    return sent[-1] if sent else [m for a, c, m, t in fake.edits if a == BOT and c == user and t.startswith(wanted)][-1]


async def press(fake: FakeTelegram, msg_id: int, data: str, user: int = ADMIN) -> None:
    fake.press(BOT, user, msg_id, user, "if:" + data)


async def informator_app(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any], tmp_path: Any,
                         info_kind: str = "supergroup", more: tuple[int, ...] = ()) -> App:
    env = tmp_path / "bot.env"
    env.write_text("BOT_TOKEN=1:x\n", encoding="utf-8")
    config["modules"] = {
        "role_manager": {}, "players": {}, "informator": {"config": {"reply_wait_s": 3}},
        "cbc": {"config": {"command": "/mailing", "channel": -1005865745040}},
        "bot": {"config": {"env_file": str(env)}}}
    fake.client(BOT, "bot")
    for user in (ADMIN, MANAGER):
        fake.add_chat(user, "private", "user", members=(BOT,))
    for chat in (DOP1, DOP2, DOP3, WW1, DB, CBC):
        fake.add_chat(chat, "supergroup", f"g{chat}", members=(ACCOUNT, BOT))
    for account in more:
        fake.client(account)
    info = INFO if info_kind == "supergroup" else INFO_GROUP
    fake.add_chat(info, info_kind, "Info", members=(ACCOUNT, BOT, *more))
    fake.add_chat(-1005865745040, "channel", "Promo 5", members=(ACCOUNT, BOT))
    app = await started(app_factory(cfg=config, accounts=(ACCOUNT, BOT, *more), modules=[
        RoleManagerModule(), PlayersModule(), CBContentModule(), BotModule(), InformatorModule()]))
    pool = app.db.pool
    for chat, role, title, active in ((DOP1, "dop", "Касса А", True), (DOP2, "dop", "Касса Б", False),
                                      (DOP3, "dop", "Касса В", True), (WW1, "ww", "Вывод А", True),
                                      (info, "info", "Info", False), (DB, "cbcdb", "DB", False),
                                      (CBC, "cbc", "CBC", False)):
        app.store.directory.set_group(bare_group_id(chat), role)
        await pool.execute(
            "INSERT INTO rm_groups (group_tg_id, title, role, active) VALUES ($1, $2, $3, $4) "
            "ON CONFLICT (group_tg_id) DO UPDATE SET title = EXCLUDED.title, role = EXCLUDED.role, "
            "active = EXCLUDED.active", bare_group_id(chat), title, role, active)
    await pool.execute(
        "INSERT INTO rm_users (tg_id, role, username) VALUES ($1, 'admin', 'adm'), ($2, 'manager', 'mgr'), "
        "($3, 'user', 'other') ON CONFLICT (tg_id) DO UPDATE SET role = EXCLUDED.role", ADMIN, MANAGER, OTHER_TG)
    # a player: MelID 12345 → TGID 7771
    await pool.execute("INSERT INTO players (player_id) VALUES (501)")
    await pool.execute("INSERT INTO players_nodes (kind, value, player_id) VALUES ('mel', '12345', 501), "
                       "('tg', $1, 501)", str(PLAYER_TG))
    await pool.execute("INSERT INTO players_links (tg_id, mel_id, source) VALUES ($1, '12345', 'test')", PLAYER_TG)
    return app


async def open_dialog(fake: FakeTelegram, text: str, **kw: Any) -> int:
    """/start → the menu → ℹ️ Informator ℹ️ → the text; returns the message of the category (the next steps edit it)."""
    fake.post(ADMIN, ADMIN, "/start")
    menu = await answer(fake, "Меню менеджера", 0)
    found = buttons(fake, ADMIN, menu)
    assert "if:m" in found and labels(fake, ADMIN, menu)[found.index("if:m")] == T.BUTTON
    await press(fake, menu, "m")
    await answer(fake, T.ASK_TEXT, 0)
    n = len(bot_sent(fake, ADMIN))
    fake.post(ADMIN, ADMIN, text, **kw)
    return await answer(fake, T.ASK_CATEGORY, n)


async def test_groups_active_and_picture(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                         tmp_path: Any) -> None:
    app = await informator_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    menu = await open_dialog(fake, "Акция! Забирай бонус", media_type="photo")
    assert buttons(fake, ADMIN, menu) == ["if:c:dop", "if:c:ww", "if:c:sup", "if:c:player", "if:x"]
    await press(fake, menu, "c:dop")
    await answer(fake, "DOP: выберите группы (только активные). Выбрано: 0 из 2", 0)
    # «Активные» - the groups with the flag only: Касса А and Касса В
    assert labels(fake, ADMIN, menu)[:5] == [T.ACTIVE_ON, T.EVERYONE, "Касса А", "Касса В", f"{T.SEND} (0)"]
    await press(fake, menu, "a")  # → all groups
    await answer(fake, "DOP: выберите группы (все). Выбрано: 0 из 3", 0)
    assert labels(fake, ADMIN, menu)[0] == T.ACTIVE_OFF
    await press(fake, menu, "a")
    await answer(fake, "DOP: выберите группы (только активные)", 0)
    await press(fake, menu, "s")  # nothing chosen
    await wait_for(lambda: any(t == T.NOTHING_CHOSEN for t, _ in bot_sent(fake, ADMIN)),
                   what="nothing chosen")
    await press(fake, menu, f"g:{bare_group_id(DOP1)}")
    await answer(fake, "DOP: выберите группы (только активные). Выбрано: 1 из 2", 0)
    assert labels(fake, ADMIN, menu)[2] == "✅ Касса А"
    await press(fake, menu, "all")
    await answer(fake, "DOP: выберите группы (только активные). Выбрано: 2 из 2", 0)
    assert labels(fake, ADMIN, menu)[1] == "✅ " + T.EVERYONE

    await wait_for(lambda: pool.fetchval("SELECT card_msg FROM cbc.pics WHERE id = 1"), what="the card of the picture")
    await press(fake, menu, "s")  # the summary first
    await answer(fake, "Получатели: DOP (только активные), групп: 2\nКасса А, Касса В", 0)
    assert buttons(fake, ADMIN, menu) == ["if:s", "if:b", "if:x"]
    await press(fake, menu, "s")
    await answer(fake, T.QUEUED.format(n=1), 0)
    # the text with the picture in both active groups, DOP2 (not active) got nothing
    for chat in (DOP1, DOP3):
        await wait_for(lambda chat=chat: [m for m in fake.chats[chat].messages if m.text == "Акция! Забирай бонус"],
                       what=f"the post in {chat}")
        assert fake.chats[chat].messages[-1].media_type == "photo"
    assert not fake.chats[DOP2].messages
    row = await pool.fetchrow("SELECT priority, rule FROM outbound_tasks WHERE rule = 'if.group' LIMIT 1")
    assert row["priority"] == 7
    text = await author_report(fake)
    assert "Отправлено: 2" in text and "Не отправлено" not in text and text.endswith("Текст: Акция! Забирай бонус")
    assert await pool.fetchval("SELECT state FROM if_mailings WHERE id = 1") == "done"
    assert not await pool.fetchval("SELECT count(*) FROM if_drafts")


async def test_players_list_with_not_found(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                           tmp_path: Any) -> None:
    app = await informator_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    menu = await open_dialog(fake, "Всем привет!")
    await press(fake, menu, "c:player")
    await answer(fake, T.ASK_PLAYERS, 0)
    assert buttons(fake, ADMIN, menu) == ["if:w:all", "if:w:vip", "if:b", "if:x"]
    n = len(bot_sent(fake, ADMIN))
    fake.post(ADMIN, ADMIN, "12345, 7772\n999")  # a MelID, a TGID, a number nobody knows
    confirm = await answer(fake, "Игроки: по списку\nПолучателей: 2\nНе найден TGID: 999", n)
    assert buttons(fake, ADMIN, confirm) == ["if:s", "if:pl", "if:x"]
    await press(fake, confirm, "s")
    await answer(fake, T.QUEUED.format(n=1), 0)

    # the text once, then a command for every player as an answer to it
    text_msg = await wait_for_msg(fake, "Всем привет!")
    await wait_for(lambda: len(commands(fake)) == 1, what="the first command")
    first = commands(fake)[0]
    assert first.text == f"/send_to_user {PLAYER_TG}" and first.reply_to == text_msg.id_for(ACCOUNT)
    assert len(commands(fake)) == 1  # the next one waits for the answer of the platform
    fake.post(INFO, PLATFORM, f"Сообщение отправлено пользователю {PLAYER_TG}.", reply_to=first.id_for(ACCOUNT))
    await wait_for(lambda: len(commands(fake)) == 2, what="the second command")
    second = commands(fake)[1]
    assert second.text == f"/send_to_user {OTHER_TG}" and second.reply_to == text_msg.id_for(ACCOUNT)
    fake.post(INFO, PLATFORM, f"Пользователь с id {OTHER_TG} не найден.", reply_to=second.id_for(ACCOUNT))

    await wait_for(lambda: any(t.startswith("Рассылка №1") for _, c, t, _ in fake.sent if c == INFO),
                   what="the report in the group info")
    report = next(t for _, c, t, _ in fake.sent if c == INFO and t.startswith("Рассылка №1"))
    assert "Отправлено: 1" in report and "Не отправлено: 7772, 999" in report and "Текст: Всем привет!" in report
    assert "Не отправлено: 7772, 999" in await author_report(fake)  # and to the author in the bot
    priorities = {r["priority"] for r in await pool.fetch(
        "SELECT priority FROM outbound_tasks WHERE rule IN ('if.text', 'if.command')")}
    assert priorities == {7}


async def test_players_everyone_and_vip(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                        tmp_path: Any) -> None:
    app = await informator_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    menu = await open_dialog(fake, "Для всех", media_type="photo")  # /mailing takes the picture
    await press(fake, menu, "c:player")
    await answer(fake, T.ASK_PLAYERS, 0)
    await press(fake, menu, "w:vip")  # nobody is user_vip yet
    await wait_for(lambda: any(t == T.NO_PLAYERS for t, _ in bot_sent(fake, ADMIN)), what="no vip")
    await press(fake, menu, "w:all")
    confirm = await answer(fake, "Игроки: все (команда /mailing)\nПолучателей: все", 0)
    await press(fake, confirm, "s")
    text_msg = await wait_for_msg(fake, "Для всех")
    await wait_for(lambda: commands(fake, "/mailing"), what="the command /mailing")
    assert commands(fake, "/mailing")[0].reply_to == text_msg.id_for(ACCOUNT)
    assert text_msg.media_type == "photo"
    await wait_for(lambda: pool.fetchval("SELECT state = 'done' FROM if_mailings WHERE id = 1"), what="done")
    assert await pool.fetchval("SELECT state FROM if_items WHERE kind = 'all'") == "sent"


async def test_vip_and_cancel_and_rights(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                         tmp_path: Any) -> None:
    app = await informator_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    await pool.execute("UPDATE rm_users SET role = 'user_vip' WHERE tg_id = $1", OTHER_TG)
    menu = await open_dialog(fake, "Для вип")
    await press(fake, menu, "c:player")
    await answer(fake, T.ASK_PLAYERS, 0)
    await press(fake, menu, "w:vip")
    await answer(fake, "Игроки: VIP\nПолучателей: 1", 0)
    await press(fake, menu, "x")  # «Отмена» at any step
    await answer(fake, T.CANCELLED, 0)
    assert not await pool.fetchval("SELECT count(*) FROM if_drafts")
    assert not await pool.fetchval("SELECT count(*) FROM if_mailings")
    await press(fake, menu, "s")
    await answer(fake, T.EXPIRED, 0)  # edits the message of the press

    # a manager has no button and no dialog
    fake.post(MANAGER, MANAGER, "/start")
    await wait_for(lambda: bot_sent(fake, MANAGER), what="the stub of a manager")
    assert "if:m" not in [b for t, m in bot_sent(fake, MANAGER) if t == "Меню менеджера"
                          for b in buttons(fake, MANAGER, m)]
    fake.press(BOT, MANAGER, bot_sent(fake, MANAGER)[0][1], MANAGER, "if:m")
    await fake.drain()
    assert not await pool.fetchval("SELECT count(*) FROM if_drafts")


async def author_report(fake: FakeTelegram) -> str:
    """The report to the author: a message of the bot, not the edit «Рассылка №1 поставлена в очередь»."""
    head = "Рассылка №1\n"
    await wait_for(lambda: any(t.startswith(head) for t, _ in bot_sent(fake, ADMIN)), what="the report")
    return next(t for t, _ in bot_sent(fake, ADMIN) if t.startswith(head))


async def wait_for_msg(fake: FakeTelegram, text: str) -> Any:
    await wait_for(lambda: [m for m in fake.chats[INFO].messages if m.text == text and m.sender_id == ACCOUNT],
                   what=f"«{text}» in the group info")
    return next(m for m in fake.chats[INFO].messages if m.text == text and m.sender_id == ACCOUNT)


def commands(fake: FakeTelegram, text: str = "/send_to_user") -> list[Any]:
    return [m for m in fake.chats[INFO].messages if m.sender_id == ACCOUNT and m.text.startswith(text)]


async def test_players_shared_by_the_pool(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                          tmp_path: Any) -> None:
    """The commands go from every user account in the group info (an ordinary group): each answers its own copy of
    the text; a command stuck on an account that lost the group goes to the other one (customer 2026-12-16)."""
    app = await informator_app(app_factory, fake, config, tmp_path, info_kind="group", more=(ACCOUNT2,))
    pool = app.db.pool
    tgs = [7801, 7802, 7803, 7804]
    for tg in tgs:
        await pool.execute("INSERT INTO rm_users (tg_id, role) VALUES ($1, 'user') ON CONFLICT DO NOTHING", tg)
    menu = await open_dialog(fake, "Пул отправляет")
    await press(fake, menu, "c:player")
    await answer(fake, T.ASK_PLAYERS, 0)
    n = len(bot_sent(fake, ADMIN))
    fake.post(ADMIN, ADMIN, " ".join(map(str, tgs)))
    confirm = await answer(fake, "Игроки: по списку\nПолучателей: 4", n)
    await press(fake, confirm, "s")

    def sent_by(account: int) -> list[Any]:
        return [m for m in fake.chats[INFO_GROUP].messages
                if m.sender_id == account and m.text.startswith("/send_to_user")]

    await wait_for(lambda: pool.fetchval("SELECT state = 'done' FROM if_mailings WHERE id = 1"), what="done",
                   timeout=60)
    text = next(m for m in fake.chats[INFO_GROUP].messages if m.text == "Пул отправляет")
    assert sent_by(ACCOUNT) and sent_by(ACCOUNT2)  # both accounts wrote commands
    assert sorted(int(m.text.split()[1]) for m in sent_by(ACCOUNT) + sent_by(ACCOUNT2)) == tgs
    for account in (ACCOUNT, ACCOUNT2):
        assert {m.reply_to for m in sent_by(account)} == {text.id_for(account)}  # its own copy of the text
    assert await pool.fetchval("SELECT count(*) FROM if_items WHERE mailing_id = 1 AND state = 'sent'") == 4
