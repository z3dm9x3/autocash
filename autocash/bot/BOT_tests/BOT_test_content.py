"""«⭐ Content» of the role manager (D-BOT-10) end to end on the fake Telegram: a mailing of the bot is a run of CBC.

A manager with the mark content → «Меню менеджера» → ⭐ Content → «Создать рассылку» → the address → a picture with a
caption → a link → «В середине дня» → the preview → «Утверждаем» → the run; its picture gets a card in
cbcdb, the send goes to the channel from the bot with the button «Участвовать»; the list is pinned in the dialog and
in the cbc group; «N отмена» takes it off. To the bot of the kassa: a user account sends, nothing is added (D-BOT-17).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from autocash.bot import BOT_content as content
from autocash.bot.BOT_config import BotTexts, ContentTexts
from autocash.bot.BOT_module import BotModule
from autocash.core.app import App
from autocash.core.config.loader import bare_group_id
from autocash.modules.combinator.CBC import CBC_contract as C
from autocash.modules.combinator.CBC import CBC_sources as S
from autocash.modules.combinator.CBC.CBC_module import CBContentModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for

BOT = 9300
MANAGER = 9301
KASSA = 9302  # the bot of the kassa (@mbkassa_rucash_bot)
PLAIN = 9303  # a manager without the mark
GROUP = -1001000000931  # cbc
DB = -1001000000932  # cbcdb
PROMO5 = -1005865745040  # TESTCASH Promo #5 (the seed of cbc.content_targets)
PROMO7 = -1005870000001  # a channel of the pool that is not an address of Content yet
T = ContentTexts()
TZ = ZoneInfo("Europe/Moscow")


def bot_sent(fake: FakeTelegram, chat_id: int) -> list[tuple[str, int]]:
    return [(text, msg_id) for account, chat, text, msg_id in fake.sent
            if account == BOT and chat == chat_id and text != BotTexts().keyboard_cleared]


def last(fake: FakeTelegram, chat_id: int) -> tuple[str, int]:
    return bot_sent(fake, chat_id)[-1]


def buttons(fake: FakeTelegram, chat_id: int, msg_id: int) -> list[str]:
    return [b.get("data") or b.get("url") or "" for row in fake.markups[(BOT, chat_id, msg_id)]["inline"] for b in row]


async def content_app(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any], tmp_path: Any,
                      contest: bool = False, accounts: tuple[int, ...] = (ACCOUNT, BOT)) -> App:
    env = tmp_path / "bot.env"
    env.write_text("BOT_TOKEN=1:x\n", encoding="utf-8")
    cbc: dict[str, Any] = {"command": "/mailing", "channel": PROMO5}
    if contest:  # Promo #5 is the source of contests too (as live, D-CBC-17)
        cbc["contest"] = {"source": PROMO5, "target": PROMO7, "delay_s": 1}
    config["modules"] = {"role_manager": {}, "cbc": {"config": cbc},
                         "bot": {"config": {"env_file": str(env)}}}
    fake.client(BOT, "bot")
    for user in (MANAGER, PLAIN):
        fake.add_chat(user, "private", "manager", members=(BOT,))
    fake.add_chat(KASSA, "private", "mbkassa bot", members=(ACCOUNT,))
    fake.usernames["mbkassa_rucash_bot"] = KASSA
    fake.add_chat(GROUP, "supergroup", "CBC work", members=(ACCOUNT, BOT))
    fake.add_chat(DB, "supergroup", "CBC DB", members=(ACCOUNT, BOT))
    fake.names[KASSA] = "RUCASH Bot"  # CBC shows the names as Telegram has them (D-CBC-28)
    fake.add_chat(PROMO5, "channel", "TESTCASH Promo #5", members=(ACCOUNT, BOT))
    fake.chats[PROMO5].admins = {ACCOUNT, BOT}  # a bot publishes, a user account edits (Content 3.0)
    fake.add_chat(PROMO7, "channel", "Promo 7", members=(ACCOUNT, BOT))
    fake.usernames["promo_bot_x"] = 9310
    fake.names[9310] = "Promo X"
    app = await started(app_factory(cfg=config, accounts=accounts, modules=[
        RoleManagerModule(), CBContentModule(), BotModule()]))
    app.store.directory.set_group(bare_group_id(GROUP), "cbc")
    app.store.directory.set_group(bare_group_id(DB), "cbcdb")
    await app.db.pool.execute(
        "INSERT INTO rm_users (tg_id, role, username, content) VALUES ($1, 'manager', 'content', true), "
        "($2, 'manager', 'plain', false) ON CONFLICT (tg_id) DO UPDATE SET role = EXCLUDED.role, "
        "content = EXCLUDED.content", MANAGER, PLAIN)
    return app


async def press(fake: FakeTelegram, msg_id: int, data: str, user: int = MANAGER) -> None:
    fake.press(BOT, user, msg_id, user, "ct:" + data)


async def answer(fake: FakeTelegram, wanted: str, before: int, user: int = MANAGER) -> int:
    """The message of the bot (sent or edited) with this text, after `before` messages."""
    await wait_for(lambda: any(t == wanted for t, _ in bot_sent(fake, user)[before:])
                   or any(c == user and t == wanted for a, c, _, t in fake.edits if a == BOT),
                   what=wanted)
    sent = [m for t, m in bot_sent(fake, user)[before:] if t == wanted]
    if sent:
        return sent[-1]
    return [m for a, c, m, t in fake.edits if a == BOT and c == user and t == wanted][-1]


async def test_channel_mailing_with_picture(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                            tmp_path: Any) -> None:
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    fake.post(MANAGER, MANAGER, "/start")
    menu = await answer(fake, T.manager_menu, 0)
    assert buttons(fake, MANAGER, menu) == ["ct:c", "mt:mine"]
    await press(fake, menu, "c")
    await answer(fake, T.menu, 0)
    assert buttons(fake, MANAGER, menu) == ["ct:n", "ct:l", "ct:s", "ct:mm"]
    await press(fake, menu, "n")
    await answer(fake, T.ask_target, 0)
    assert buttons(fake, MANAGER, menu) == ["ct:t:rucash_bot", "ct:t:promo4", "ct:t:promo5", "ct:c"]
    await press(fake, menu, "t:promo5")
    await answer(fake, T.ask_pic, 0)

    n = len(bot_sent(fake, MANAGER))
    bold = [{"_": "MessageEntityBold", "offset": 0, "length": 6}]
    fake.post(MANAGER, MANAGER, "Акция! Забирай бонус", media_type="photo", entities=bold)
    link_msg = await answer(fake, T.ask_link, n)  # a caption is the text: straight to the link
    assert buttons(fake, MANAGER, link_msg) == ["ct:nl", "ct:x"]
    fake.post(MANAGER, MANAGER, "https://t.me/mbkassa_rucash_bot")
    link_msg = await answer(fake, T.ask_freq, n)
    await press(fake, link_msg, "f:mid")
    # two messages: the post as it goes, then the schedule in words with the buttons (Content 3.0)
    confirm = await answer(fake, "Каждый день, в 15:30\nАдрес: TESTCASH Promo #5\n"
                                 "Кнопка «Участвовать» → https://t.me/mbkassa_rucash_bot", n)
    assert buttons(fake, MANAGER, confirm) == ["ct:ok", "ct:no"]
    preview = await answer(fake, "Акция! Забирай бонус", n)
    assert buttons(fake, MANAGER, preview) == ["https://t.me/mbkassa_rucash_bot"]
    shown = next(m for m in fake.chats[MANAGER].messages if m.sender_id == BOT and m.id_for(BOT) == preview)
    assert shown.media_type == "photo" and shown.entities == bold
    assert not any(t.startswith("Ни у одного аккаунта") for t, _ in bot_sent(fake, MANAGER))  # the rights are there

    await press(fake, confirm, "ok")
    await answer(fake, T.approved + "\n№1", n)
    run = await pool.fetchrow("SELECT * FROM cbc.runs WHERE how = 'content'")
    assert (run["state"], run["sched"], list(run["clock"]), run["ctarget"], run["button_url"]) == (
        "queued", "daily", ["15:30"], "promo5", "https://t.me/mbkassa_rucash_bot")
    assert run["run_at"].astimezone(TZ).strftime("%H:%M") == "15:30"
    assert not await pool.fetchval("SELECT count(*) FROM bot_content_drafts")

    # The picture is kept in cbcdb: its card, read in the dialog of the bot by the bot.
    await wait_for(lambda: pool.fetchval("SELECT card_msg FROM cbc.pics WHERE id = $1", run["pic_id"]),
                   what="the card of the picture")
    # The list is pinned in the dialog and in the work group.
    await wait_for(lambda: any(c == MANAGER for _, c, _ in fake.pins) and any(c == GROUP for _, c, _ in fake.pins),
                   what="the pinned lists", timeout=40)
    board = [t for t, _ in bot_sent(fake, GROUP) if t.startswith(T.board_title)][-1]
    assert "№1 · TESTCASH Promo #5 · каждый день 15:30" in board and "🖼" in board

    # The send: now - the bot posts in the channel with the button; the next one is tomorrow.
    await pool.execute("UPDATE cbc.runs SET run_at = now() WHERE id = $1", run["id"])
    await wait_for(lambda: bot_sent(fake, PROMO5), what="the post in the channel")
    text, post = bot_sent(fake, PROMO5)[0]
    assert text == "Акция! Забирай бонус"
    assert fake.markups[(BOT, PROMO5, post)]["inline"] == [[{
        "text": "Участвовать", "url": "https://t.me/mbkassa_rucash_bot", "style": "success"}]]  # green
    assert fake.chats[PROMO5].messages[-1].media_type == "photo"
    # right after, the user account - an admin of the channel - edits the text in; the button of the bot stays
    await wait_for(lambda: any(a == ACCOUNT and c == PROMO5 and m == post for a, c, m, _ in fake.edits),
                   what="the edit of the post")
    assert fake.markups[(BOT, PROMO5, post)]["inline"][0][0]["text"] == "Участвовать"
    assert fake.chats[PROMO5].messages[-1].entities == bold
    edit = await pool.fetchrow("SELECT priority, account_id FROM outbound_tasks WHERE rule = 'cbc.content.edit'")
    assert (edit["priority"], edit["account_id"]) == (2, ACCOUNT)
    await wait_for(lambda: pool.fetchval("SELECT sent FROM cbc.runs WHERE id = $1", run["id"]), what="counted")
    assert await pool.fetchval("SELECT state FROM cbc.post_edits WHERE run_id = $1", run["id"]) == "done"
    assert await pool.fetchval("SELECT state FROM cbc.runs WHERE id = $1", run["id"]) == "queued"

    n = len(bot_sent(fake, MANAGER))
    fake.post(MANAGER, MANAGER, "1 отмена")
    await answer(fake, T.cancel_ok.format(n=1), n)
    await wait_for(lambda: pool.fetchval("SELECT state = 'cancelled' FROM cbc.runs WHERE id = $1", run["id"]),
                   what="cancelled")
    fake.post(MANAGER, MANAGER, "1 отмена")
    await answer(fake, T.cancel_closed.format(n=1), n)


async def test_bot_mailing_once_and_rights(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                           tmp_path: Any) -> None:
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    fake.post(PLAIN, PLAIN, "/start")  # a manager without the mark: no Content
    await wait_for(lambda: bot_sent(fake, PLAIN), what="the menu")
    assert bot_sent(fake, PLAIN)[0][0] == T.manager_menu  # only «Мои заявки», no Content (D-BOT-11)
    assert buttons(fake, PLAIN, bot_sent(fake, PLAIN)[0][1]) == ["mt:mine"]

    fake.post(MANAGER, MANAGER, "привет")
    menu = await answer(fake, T.manager_menu, 0)
    await press(fake, menu, "n")
    await answer(fake, T.ask_target, 0)
    await press(fake, menu, "t:rucash_bot")
    await answer(fake, T.ask_pic, 0)
    await press(fake, menu, "np")
    await answer(fake, T.ask_text, 0)
    n = len(bot_sent(fake, MANAGER))
    fake.post(MANAGER, MANAGER, "Раздача бонусов")
    await answer(fake, T.ask_link, n)
    fake.post(MANAGER, MANAGER, "что-то не то")
    await answer(fake, T.bad_link, n)
    fake.post(MANAGER, MANAGER, "t.me/promo_link")
    freq = await answer(fake, T.ask_freq, n)
    await press(fake, freq, "f:once")
    await answer(fake, T.ask_date, n)
    local = datetime.now(UTC).astimezone(TZ)
    gone = local - timedelta(minutes=2)
    moved = gone.date() == local.date()
    fake.post(MANAGER, MANAGER, "1.01.2020")  # gone
    await answer(fake, T.bad_date, n)
    fake.post(MANAGER, MANAGER, f"{gone:%d.%m}")
    await answer(fake, T.ask_time, n)
    fake.post(MANAGER, MANAGER, f"{gone:%H:%M}")
    await answer(fake, "Раздача бонусов", n)  # to a bot: no «Участвовать» (customer 2026-12-23)
    await wait_for(lambda: any(t.startswith("Однократно, ") for t, _ in bot_sent(fake, MANAGER)), what="the schedule")
    said, confirm = next((t, m) for t, m in bot_sent(fake, MANAGER) if t.startswith("Однократно, "))
    assert T.link_no_place.format(link="https://t.me/promo_link") in said
    assert buttons(fake, MANAGER, confirm) == ["ct:ok", "ct:no"]
    await press(fake, confirm, "ok")
    await answer(fake, T.approved + "\n№1", n)
    run = await pool.fetchrow("SELECT * FROM cbc.runs WHERE how = 'content'")
    assert (run["sched"], run["ctarget"], run["button_url"], run["link"], run["pic_id"]) == (
        "once", "rucash_bot", None, "https://t.me/promo_link", None)
    if moved:  # the time of today is gone: tomorrow, and the group is told
        assert run["son"] == local.date() + timedelta(days=1)
        await wait_for(lambda: any("уже прошло" in t for t, _ in bot_sent(fake, GROUP)), what="told in the group")

    # The send: a user account writes to the bot of the kassa, then the command.
    await pool.execute("UPDATE cbc.runs SET run_at = now() WHERE id = $1", run["id"])
    await wait_for(lambda: len([m for m in fake.chats[KASSA].messages if m.sender_id == ACCOUNT]) == 2,
                   what="the post and the command")
    post, command = [m for m in fake.chats[KASSA].messages if m.sender_id == ACCOUNT]
    assert post.text == "Раздача бонусов" and not post.entities
    assert command.text == "/mailing" and command.reply_to == post.id_for(ACCOUNT)
    await wait_for(lambda: pool.fetchval("SELECT sent = 1 FROM cbc.runs WHERE id = $1", run["id"]), what="counted")


async def test_picture_text_link_of_cbc(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                        tmp_path: Any) -> None:
    """The steps offer what CBC has (customer 2026-12-15): «🖼 №N», «📝 №N …», «🔗 …»; the preview has the picture of
    its card in cbcdb and the buttons (a regression: buttons under a picture)."""
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    card = fake.post(DB, ACCOUNT, "", media_type="photo").id_for(ACCOUNT)
    await pool.execute("INSERT INTO cbc.pics (id, media_type, chat_id, src_msg, author, how, card_chat, card_msg) "
                       "VALUES (7, 'photo', $1, 1, $2, 'command', $1, $3)", DB, MANAGER, card)
    await pool.execute("INSERT INTO cbc.texts (id, plain, entities, links, chat_id, src_msg, author, how) VALUES "
                       "(3, 'Бонус тут', $1::jsonb, 1, $2, 1, $3, 'command')",
                       '[{"_": "MessageEntityTextUrl", "offset": 6, "length": 3, "url": "nullink"}]', GROUP, MANAGER)
    link_id = await pool.fetchval("INSERT INTO cbc.links (url, author) VALUES ('https://t.me/mbkassarucash/510', $1) "
                                  "RETURNING id", MANAGER)

    fake.post(MANAGER, MANAGER, "/start")
    menu = await answer(fake, T.manager_menu, 0)
    await press(fake, menu, "n")
    await answer(fake, T.ask_target, 0)
    await press(fake, menu, "t:promo5")
    await answer(fake, T.ask_pic, 0)
    assert buttons(fake, MANAGER, menu) == ["ct:p:7", "ct:np", "ct:x"]
    n = len(bot_sent(fake, MANAGER))
    await press(fake, menu, "p:7")
    text_msg = await answer(fake, T.ask_text, n)
    assert buttons(fake, MANAGER, text_msg) == ["ct:tx:3", "ct:x"]
    await press(fake, text_msg, "tx:3")
    link_msg = await answer(fake, T.ask_link, n)
    assert buttons(fake, MANAGER, link_msg) == ["ct:nl", f"ct:ln:{link_id}", "ct:x"]
    await press(fake, link_msg, f"ln:{link_id}")
    freq = await answer(fake, T.ask_freq, n)
    await press(fake, freq, "f:mid")
    confirm = await answer(fake, "Каждый день, в 15:30\nАдрес: TESTCASH Promo #5\n"
                                 "Кнопка «Участвовать» → https://t.me/mbkassarucash/510", n)
    preview = await answer(fake, "Бонус тут", n)
    assert buttons(fake, MANAGER, preview) == ["https://t.me/mbkassarucash/510"]
    shown = next(m for m in fake.chats[MANAGER].messages if m.sender_id == BOT and m.id_for(BOT) == preview)
    assert shown.media_type == "photo"
    assert shown.entities == [{"_": "MessageEntityTextUrl", "offset": 6, "length": 3,
                               "url": "https://t.me/mbkassarucash/510"}]
    await press(fake, confirm, "ok")
    await answer(fake, f"{T.approved}\n№1", n)
    run = await pool.fetchrow("SELECT * FROM cbc.runs WHERE how = 'content'")
    assert (run["pic_id"], run["link"], run["button_url"]) == (
        7, "https://t.me/mbkassarucash/510", "https://t.me/mbkassarucash/510")
    assert await pool.fetchval("SELECT run_id FROM cbc.pics WHERE id = 7") is None  # the picture of CBC stays its


async def test_add_source(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                          tmp_path: Any) -> None:
    """«➕ Добавить источник» (customer 2026-12-16): a text, a picture, a link go to CB Content with a card in cbcdb;
    an address is registered as typed (⚠️, cannot be chosen), found - it is named and its card is edited."""
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    fake.post(MANAGER, MANAGER, "/start")
    menu = await answer(fake, T.manager_menu, 0)
    await press(fake, menu, "c")
    await answer(fake, T.menu, 0)
    assert buttons(fake, MANAGER, menu) == ["ct:n", "ct:l", "ct:s", "ct:mm"]

    async def add(menu_id: int, expect: str, text: str = "", **kw: Any) -> int:
        await press(fake, menu_id, "s")
        await wait_for(lambda: pool.fetchval("SELECT step = 'source' FROM bot_content_drafts WHERE tg_id = $1",
                                             MANAGER), what="the source step")
        n = len(bot_sent(fake, MANAGER))
        fake.post(MANAGER, MANAGER, text, **kw)
        await answer(fake, expect, n)
        return await answer(fake, T.menu, n)

    menu = await add(menu, T.added_text, "Играй и Участвовать!")
    text_row = await pool.fetchrow("SELECT * FROM cbc.texts WHERE how = 'content'")
    assert (text_row["author"], text_row["links"], text_row["words"]) == (MANAGER, 0, 1)  # as /cbc addtext keeps it
    menu = await add(menu, T.added_link, "https://t.me/test_link/5")
    menu = await add(menu, T.link_exists, "t.me/test_link/5")
    assert await pool.fetchval("SELECT count(*) FROM cbc.links WHERE url = 'https://t.me/test_link/5'") == 1
    menu = await add(menu, T.added_pic, media_type="photo")
    pic = await pool.fetchrow("SELECT * FROM cbc.pics WHERE how = 'content'")
    assert (pic["author"], pic["src_account"], pic["run_id"]) == (MANAGER, BOT, None)
    # each has its card in cbcdb
    for table, row in (("texts", text_row), ("pics", pic)):
        await wait_for(lambda t=table, r=row: pool.fetchval(f"SELECT card_msg FROM cbc.{t} WHERE id = $1", r["id"]),
                       what=f"the card of {table}", timeout=40)
    await wait_for(lambda: pool.fetchval("SELECT card_msg FROM cbc.links WHERE url = 'https://t.me/test_link/5'"),
                   what="the card of the link", timeout=40)

    # addresses: one that is there already, a bot, a channel of the pool, one the pool does not know
    menu = await add(menu, T.source_exists.format(title="RUCASH Bot"), "@mbkassa_rucash_bot")
    menu = await add(menu, T.source_exists.format(title="RUCASH Promo #4"), "2435298802")  # the number without -100
    menu = await add(menu, T.added_bot, "@promo_bot_x")
    await wait_for(lambda: pool.fetchval("SELECT named_at IS NOT NULL FROM cbc.content_targets "
                                         "WHERE raw = '@promo_bot_x'"), what="its name from Telegram")
    bot_row = await pool.fetchrow("SELECT * FROM cbc.content_targets WHERE raw = '@promo_bot_x'")
    assert (bot_row["status"], bot_row["kind"], bot_row["tg_id"], bot_row["title"]) == (
        "ok", "bot", 9310, "Promo X")
    menu = await add(menu, T.added_channel, "587 0000 001")
    channel_row = await pool.fetchrow("SELECT * FROM cbc.content_targets WHERE raw = '5870000001'")
    assert (channel_row["status"], channel_row["what"], channel_row["chat_ref"], channel_row["title"]) == (
        "ok", "канал", str(PROMO7), "Promo 7")
    menu = await add(menu, T.source_check, "5870000999")
    wait_row = await pool.fetchrow("SELECT * FROM cbc.content_targets WHERE raw = '5870000999'")
    assert (wait_row["status"], wait_row["title"]) == ("check", "⚠️ 5870000999")
    menu = await add(menu, T.source_check, "@no_such_place")

    # the card of the address: «⚠️ … на проверке» in cbcdb, edited when the address is found
    def card_texts() -> list[str]:
        return [m.text for m in fake.chats[DB].messages if m.text.startswith(("⚠️ Источник", "✅ Источник"))]

    await wait_for(lambda: card_texts() and "⚠️ Источник на проверке\n5870000999" in card_texts(),
                   what="the card of the address", timeout=40)

    # it is in the list of addresses, with ⚠️, and cannot be chosen while it is looked for
    await press(fake, menu, "n")
    await answer(fake, T.ask_target, 0)
    assert f"ct:t:{wait_row['code']}" in buttons(fake, MANAGER, menu)
    markup = fake.markups[(BOT, MANAGER, menu)]["inline"]
    assert "⚠️ 5870000999" in [b["text"] for row in markup for b in row]
    n = len(bot_sent(fake, MANAGER))
    await press(fake, menu, f"t:{wait_row['code']}")
    await answer(fake, T.pending_pick, n)

    # the pool sees it (a supergroup): the next look finds it, names it, edits the card
    await pool.execute("INSERT INTO sources (chat_id, kind, title, roles, policy, known) VALUES "
                       "(-1005870000999, 'supergroup', 'Late group', ARRAY['other'], 'presence', true)")
    await pool.execute("UPDATE cbc.content_targets SET created_at = now() - interval '1 minute' WHERE code = $1",
                       wait_row["code"])
    await wait_for(lambda: pool.fetchval("SELECT status = 'ok' FROM cbc.content_targets WHERE code = $1",
                                         wait_row["code"]), what="the address found", timeout=60)
    row = await pool.fetchrow("SELECT * FROM cbc.content_targets WHERE code = $1", wait_row["code"])
    assert (row["what"], row["tg_id"], row["title"]) == ("группа", -1005870000999, "Late group")
    await wait_for(lambda: any(a == ACCOUNT and t == "✅ Источник: Late group\nАдрес: -1005870000999\nТип: группа"
                               for a, c, _, t in fake.edits if c == DB), what="the card edited", timeout=60)


def test_source_of_and_addresses() -> None:
    assert content.source_of("", "photo") == ("pic", None)
    assert content.source_of("587 000 1", None) == ("address", "5870001")
    assert content.source_of("-1005881300389", None) == ("address", "-1005881300389")
    assert content.source_of("@some_bot", None) == ("address", "@some_bot")
    assert content.source_of("https://t.me/x/1", None) == ("link", "https://t.me/x/1")
    assert content.source_of("t.me/x", None) == ("link", "https://t.me/x")
    assert content.source_of("-", None) == ("text", None)  # not a link, not an address: it is a text
    assert content.source_of("Привет 123", None) == ("text", None)
    assert S.candidates(5881300389) == [5881300389, -1005881300389, -5881300389]
    assert S.candidates(-1005881300389) == [-1005881300389]


def test_compose_and_answers() -> None:
    bot = C.Target("rucash_bot", "RUCASH Bot", "bot", "@x", None)
    channel = C.Target("promo4", "Promo 4", "channel", "-100", None)
    link = [{"_": "MessageEntityTextUrl", "offset": 4, "length": 11, "url": "https://old"}]
    composed = C.compose(bot, "Жми участвовать!", link, "https://new")
    assert composed.shown() == ("Жми участвовать!", [{"_": "MessageEntityTextUrl", "offset": 4, "length": 11,
                                                      "url": "https://new"}])
    assert C.compose(bot, "Текст", [], None).shown() == ("Текст", [])
    assert C.compose(channel, "Текст", [], "https://l").button_url == "https://l"
    assert C.compose(channel, "Текст", [], "https://l").shown() == ("Текст", [])
    nullink = [{"_": "MessageEntityTextUrl", "offset": 0, "length": 5, "url": "nullink"}]
    assert C.compose(channel, "Текст", nullink, "https://l").shown() == ("Текст", [{**nullink[0], "url": "https://l"}])
    assert C.compose(bot, "Текст", nullink, None).shown() == ("Текст", [])
    assert content.link_of("-") == (True, None)
    assert content.link_of("@name_x") == (True, "https://t.me/name_x")
    assert content.link_of("t.me/x") == (True, "https://t.me/x")
    assert content.link_of("слово") == (False, None)
    assert [content.clock_of(x) for x in ("9", "09:30", "24", "7:5", "abc")] == ["09:00", "09:30", None, None, None]
    assert content.CANCEL.match("15 отмена").group(1) == "15"  # type: ignore[union-attr]
    now = datetime(2026, 12, 15, 12, 0, tzinfo=TZ)
    assert content.once_date("11:00", now, "Europe/Moscow") == (datetime(2026, 12, 16, 11, 0, tzinfo=TZ), True)
    assert content.once_date("13:00", now, "Europe/Moscow") == (datetime(2026, 12, 15, 13, 0, tzinfo=TZ), False)
