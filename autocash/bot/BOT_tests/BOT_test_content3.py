"""«⭐ Content» 3.0 (D-BOT-12) on the fake Telegram.

- The dialog in the work group cbc: /start of anyone there (no check of the role) is the menu of Content; the typed text
  (with a custom emoji) is forwarded to cbcdb by the user account of the pool; the post as it goes is shown by that
  account, the schedule in words with «Утверждаем» / «Отмена» by the bot; several times at once.
- The send to a channel: the bot posts without the custom emoji, the admin user account edits them in (priority 2).
- The check before the send (D-CBC-27): no admin to edit or a FloodWait - nothing is posted, the group cbc is told; the
  right given meanwhile is seen at once. The edit refused after the post - the post is deleted, a pinned warning.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from autocash.bot import BOT_content as content
from autocash.bot.BOT_tests.BOT_test_content import (
    BOT,
    DB,
    GROUP,
    PROMO5,
    TZ,
    bot_sent,
    buttons,
    content_app,
)
from autocash.bot.BOT_tests.BOT_test_content import T as TEXTS
from autocash.core.telegram.api import TelegramError
from autocash.modules.combinator.CBC import CBC_contract as C
from autocash.modules.combinator.CBC import CBC_module
from autocash.modules.combinator.CBC import CBC_publish as publish
from autocash.modules.combinator.CBC.CBC_module import INTAKE_AFTER_S
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import wait_for

WRITER = 9320  # someone in the group cbc with no role in RM
EMOJI = [{"_": "MessageEntityCustomEmoji", "offset": 0, "length": 2, "document_id": 5368324170671202286},
         {"_": "MessageEntityBold", "offset": 3, "length": 5}]
TEXT = "🔥 Бонус дня"


def group_sent(fake: FakeTelegram) -> list[tuple[str, int]]:
    return bot_sent(fake, GROUP)


async def group_answer(fake: FakeTelegram, wanted: str, before: int) -> int:
    await wait_for(lambda: any(t == wanted for t, _ in group_sent(fake)[before:])
                   or any(c == GROUP and t == wanted for a, c, _, t in fake.edits if a == BOT), what=wanted)
    sent = [m for t, m in group_sent(fake)[before:] if t == wanted]
    return sent[-1] if sent else [m for a, c, m, t in fake.edits if a == BOT and c == GROUP and t == wanted][-1]


def press(fake: FakeTelegram, msg_id: int, data: str) -> None:
    fake.press(BOT, GROUP, msg_id, WRITER, "ct:" + data)


async def group_dialog(fake: FakeTelegram, pool: Any) -> int:
    """/start in the group → ⭐ Content → a mailing to Promo #5 with no picture and the typed text; returns the message
    of the bot the steps edit."""
    fake.post(GROUP, WRITER, "/start")
    menu = await group_answer(fake, TEXTS.menu, 0)
    assert buttons(fake, GROUP, menu) == ["ct:n", "ct:l", "ct:s", "ct:mm"]
    press(fake, menu, "n")
    await group_answer(fake, TEXTS.ask_target, 0)
    press(fake, menu, "t:promo5")
    await group_answer(fake, TEXTS.ask_pic, 0)
    press(fake, menu, "np")
    await group_answer(fake, TEXTS.ask_text, 0)
    n = len(group_sent(fake))
    fake.post(GROUP, WRITER, TEXT, entities=EMOJI)
    return await group_answer(fake, TEXTS.ask_link, n)


async def test_the_dialog_in_the_group_cbc(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                           tmp_path: Any) -> None:
    publish.forget()
    app = await content_app(app_factory, fake, config, tmp_path, contest=True)
    pool = app.db.pool
    await group_dialog(fake, pool)
    # the text went to cbcdb as a forward of the user account (custom emoji kept)
    await wait_for(lambda: [f for f in fake.forwards if f[0] == ACCOUNT and f[1] == DB and f[2] == GROUP],
                   what="the forward to cbcdb")
    copy = next(m for m in fake.chats[DB].messages if m.text == TEXT)
    assert copy.entities == EMOJI and copy.sender_id == ACCOUNT

    n = len(group_sent(fake))
    fake.post(GROUP, WRITER, "-")  # no link
    freq = await group_answer(fake, TEXTS.ask_freq, n)
    press(fake, freq, "f:once")
    await group_answer(fake, TEXTS.ask_date, n)
    press(fake, freq, "dt:1")  # tomorrow
    await group_answer(fake, TEXTS.ask_time, n)
    press(fake, freq, "h:12")
    press(fake, freq, "h:15")
    await wait_for(lambda: pool.fetchval("SELECT clocks @> '{12:00,15:00}' FROM bot_content_drafts WHERE tg_id = $1",
                                         WRITER), what="two times")
    await wait_for(lambda: "✅12" in [b["text"] for row in fake.markups[(BOT, GROUP, freq)]["inline"] for b in row],
                   what="the hour marked")
    press(fake, freq, "hd")
    tomorrow = datetime.now(UTC).astimezone(TZ).date() + timedelta(days=1)
    words = content.when_text("once", [tomorrow], [], ["12:00", "15:00"])
    confirm = await group_answer(fake, f"{words}\nАдрес: TESTCASH Promo #5", n)
    assert buttons(fake, GROUP, confirm) == ["ct:ok", "ct:no"]
    # the post as it goes - by the user account, with the custom emoji
    await wait_for(lambda: [m for m in fake.chats[GROUP].messages if m.sender_id == ACCOUNT and m.text == TEXT],
                   what="the post in the group")
    shown = next(m for m in fake.chats[GROUP].messages if m.sender_id == ACCOUNT and m.text == TEXT)
    assert shown.entities == EMOJI

    press(fake, confirm, "ok")
    await group_answer(fake, f"{TEXTS.approved}\n№1", n)
    text = await pool.fetchrow("SELECT * FROM cbc.texts WHERE how = 'content'")
    assert (text["card_chat"], text["card_msg"], text["author"]) == (DB, copy.id_for(ACCOUNT), WRITER)
    # the forward in cbcdb is the card of the text, not a new text of CBC (2026-12-17: a loop of cards)
    await asyncio.sleep(INTAKE_AFTER_S + 2)
    assert await pool.fetchval("SELECT count(*) FROM cbc.texts") == 1
    run = await pool.fetchrow("SELECT * FROM cbc.runs WHERE how = 'content'")
    assert (run["sched"], list(run["clock"]), run["son"], run["author"]) == ("once", ["12:00", "15:00"], tomorrow,
                                                                            WRITER)

    # the send: the bot posts without the custom emoji, the admin user account edits them in
    await pool.execute("UPDATE cbc.runs SET run_at = now() WHERE id = $1", run["id"])
    await wait_for(lambda: bot_sent(fake, PROMO5), what="the post in the channel")
    _, post = bot_sent(fake, PROMO5)[0]
    sent = await pool.fetchval("SELECT entities FROM outbound_tasks WHERE rule = 'cbc.content'")
    assert "CustomEmoji" not in str(sent)
    await wait_for(lambda: any(a == ACCOUNT and c == PROMO5 and m == post for a, c, m, _ in fake.edits),
                   what="the edit")
    assert fake.chats[PROMO5].messages[-1].entities == EMOJI
    # Promo #5 is the source of contests: the post of Content (and its edit) opens none (the live test, 2026-12-17)
    await wait_for(lambda: pool.fetchval("SELECT state = 'done' FROM cbc.post_edits"), what="the edit done")
    assert not await pool.fetchval("SELECT count(*) FROM cbc.contests")
    # a card of the send in the group cbc: the number, where, when, the post, the start of the text
    await wait_for(lambda: any(x.startswith("[CBC]") and "Рассылка №1 отправлена" in x for x, _ in group_sent(fake)),
                   what="the card of the send")
    card = next(x for x, _ in group_sent(fake) if "Рассылка №1 отправлена" in x)
    assert "TESTCASH Promo #5" in card and f"«{TEXT}»" in card
    assert not await pool.fetchval("SELECT count(*) FROM cbc.contest_skips")


async def test_nothing_is_posted_until_someone_may_edit(app_factory: AppFactory, fake: FakeTelegram,
                                                        config: dict[str, Any], tmp_path: Any,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    publish.forget()
    monkeypatch.setattr(CBC_module, "CHECK_KEEP_S", 1.0)
    app = await content_app(app_factory, fake, config, tmp_path)
    fake.chats[PROMO5].admins = {BOT}  # the bot publishes, nobody edits
    app.pool.membership.set(PROMO5, ACCOUNT, False)  # as the dialog list said at the start (2026-12-25)
    pool = app.db.pool
    await group_dialog(fake, pool)
    assert TEXTS.no_admins.format(channel="TESTCASH Promo #5") in [t for t, _ in group_sent(fake)]
    n = len(group_sent(fake))
    fake.post(GROUP, WRITER, "-")
    freq = await group_answer(fake, TEXTS.ask_freq, n)
    press(fake, freq, "f:mid")
    confirm = await group_answer(fake, "Каждый день, в 15:30\nАдрес: TESTCASH Promo #5", n)
    press(fake, confirm, "ok")
    await group_answer(fake, f"{TEXTS.approved}\n№1", n)
    run = await pool.fetchrow("SELECT * FROM cbc.runs WHERE how = 'content'")
    await pool.execute("UPDATE cbc.runs SET run_at = now() WHERE id = $1", run["id"])
    await wait_for(lambda: any("нет права редактировать" in t for t, _ in group_sent(fake)), what="the reason told")
    await asyncio.sleep(3)
    assert not bot_sent(fake, PROMO5)  # the subscribers see nothing
    assert "нет права редактировать" in await pool.fetchval("SELECT check_error FROM cbc.runs WHERE id = $1", run["id"])

    # the right is given in Telegram: the next check sees it, the Outbox lets the edit go - no restart
    fake.chats[PROMO5].admins = {BOT, ACCOUNT}
    await wait_for(lambda: bot_sent(fake, PROMO5), what="the post in the channel")
    await wait_for(lambda: pool.fetchval("SELECT sent = 1 FROM cbc.runs WHERE id = $1", run["id"]), what="edited")
    assert not fake.deletes
    assert await pool.fetchval("SELECT check_error IS NULL FROM cbc.runs WHERE id = $1", run["id"])
    rows = await pool.fetch("SELECT rule, priority FROM outbound_tasks WHERE rule LIKE 'cbc.content%'")
    assert {(r["rule"], r["priority"]) for r in rows} == {
        ("cbc.content", 2), ("cbc.content.edit", 2), ("cbc.content.told", 10)}


async def _now(pool: Any) -> int:
    """A mailing to Promo #5 made and sent now."""
    tgt = await C.target(pool, "promo5")
    assert tgt is not None
    now = datetime.now(UTC)
    local = now.astimezone(TZ)
    created = await C.create(pool, author=WRITER, bot_id=ACCOUNT, tgt=tgt,
                             composed=C.compose(tgt, "Текст", [], "https://t.me/x"),
                             schedule=C.Schedule("once", (f"{local:%H:%M}",), on=local.date()),
                             pic=None, now=now)
    return created.run_id


async def test_a_flood_wait_holds_the_post(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                           tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The one who edits is in a FloodWait: the post waits, and goes when the pause is over (D-CBC-27)."""
    publish.forget()
    monkeypatch.setattr(CBC_module, "CHECK_KEEP_S", 1.0)
    app = await content_app(app_factory, fake, config, tmp_path)
    app.pool.accounts[ACCOUNT].limiter.pause("edit", 12)
    run_id = await _now(app.db.pool)
    await wait_for(lambda: app.db.pool.fetchval("SELECT check_error FROM cbc.runs WHERE id = $1", run_id), what="held")
    await asyncio.sleep(2)
    assert not bot_sent(fake, PROMO5)
    await wait_for(lambda: app.db.pool.fetchval("SELECT sent = 1 FROM cbc.runs WHERE id = $1", run_id), what="sent",
                   timeout=30)
    assert len(bot_sent(fake, PROMO5)) == 1 and not fake.deletes


async def test_an_edit_refused_deletes_the_post(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                                tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    publish.forget()
    monkeypatch.setattr(publish, "EDIT_WINDOW_S", 3.0)
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    fake.fail_next(ACCOUNT, TelegramError("MESSAGE_ID_INVALID"), times=50, method="edit")
    run = {"id": await _now(pool)}
    await wait_for(lambda: bot_sent(fake, PROMO5), what="the post in the channel")
    _, post = bot_sent(fake, PROMO5)[0]
    await wait_for(lambda: any(c == PROMO5 and m == post for _, c, m in fake.deletes), what="the post deleted",
                   timeout=30)
    await wait_for(lambda: any("ВАЖНО" in t and "удалён" in t for t, _ in group_sent(fake)), what="the warning")
    warning = next(m for t, m in group_sent(fake) if "ВАЖНО" in t)
    await wait_for(lambda: any(c == GROUP and m == warning for _, c, m in fake.pins), what="the warning pinned")
    assert await pool.fetchval("SELECT state FROM cbc.post_edits WHERE run_id = $1", run["id"]) == "failed"


async def test_an_operator_on_an_account_of_the_pool(app_factory: AppFactory, fake: FakeTelegram,
                                                     config: dict[str, Any], tmp_path: Any) -> None:
    """/start typed by hand on an account of the pool in the group cbc is the menu too (the live test 2026-12-17)."""
    publish.forget()
    await content_app(app_factory, fake, config, tmp_path)
    fake.post(GROUP, ACCOUNT, "/start")
    await group_answer(fake, TEXTS.menu, 0)


def test_dates_and_the_schedule_in_words() -> None:
    today = date(2026, 12, 17)
    assert content.dates_of("16.12", today) == [date(2027, 12, 16)]  # gone this year: the next one
    assert content.dates_of("20.12, 8.01 8.01.27", today) == [date(2026, 12, 20), date(2027, 1, 8)]
    assert content.dates_of("17.12.2026", today) == [today]
    assert content.dates_of("1.01.20", today) is None  # gone
    assert content.dates_of("31.02", today) is None
    assert content.clocks_of("12, 9:30 15:00") == ["09:30", "12:00", "15:00"]
    assert content.when_text("once", [date(2026, 12, 16)], [], ["12:00", "17:00"]) == \
        "Однократно, 16 декабря (среда) в 12:00 и 17:00"
    assert content.when_text("week", [], [4], ["15:00"]) == "Каждую пятницу, в 15:00"
    assert content.when_text("week", [], [6, 5], ["12:00", "15:00", "19:00"]) == \
        "Каждую субботу и воскресенье, в 12:00, 15:00 и 19:00"
    assert content.when_text("once", [date(2026, 12, 19), date(2027, 1, 8)], [], ["12:30", "12:34"]) == \
        "19 декабря (суббота) и 8 января (пятница), в 12:30 и 12:34"
    assert content.when_text("mid", [], [], ["15:30"]) == "Каждый день, в 15:30"


async def test_a_once_mailing_waits_for_the_card_of_its_picture(app_factory: AppFactory, fake: FakeTelegram,
                                                                config: dict[str, Any], tmp_path: Any) -> None:
    """A picture is kept in cbcdb a moment after the approval: a once mailing made at once waits for its card and
    is not failed (2026-12-18: «изображение №2 не сохранено в cbc db» right after «Утверждаем»)."""
    publish.forget()
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    photo = fake.post(GROUP, WRITER, "", media_type="photo").id_for(ACCOUNT)
    tgt = await C.target(pool, "promo5")
    assert tgt is not None
    tomorrow = datetime.now(UTC).astimezone(TZ).date() + timedelta(days=1)
    created = await C.create(pool, author=WRITER, bot_id=ACCOUNT, tgt=tgt,
                             composed=C.compose(tgt, "Текст", [], "https://t.me/x"),
                             schedule=C.Schedule("once", ("19:00",), on=tomorrow), pic=(GROUP, photo, "photo"),
                             now=datetime.now(UTC))
    await wait_for(lambda: pool.fetchval("SELECT card_msg FROM cbc.pics WHERE id = $1", created.pic_id),
                   what="the card of the picture", timeout=30)
    await wait_for(lambda: pool.fetchval("SELECT checked_at FROM cbc.runs WHERE id = $1", created.run_id),
                   what="the send checked", timeout=30)
    assert not await pool.fetchval("SELECT 1 FROM outbound_tasks WHERE rule = 'cbc.content'")  # just before its time
    run = await pool.fetchrow("SELECT state, failed FROM cbc.runs WHERE id = $1", created.run_id)
    assert (run["state"], run["failed"]) == ("queued", 0)


async def test_a_refused_send_before_its_time_is_not_failed(app_factory: AppFactory, fake: FakeTelegram,
                                                            config: dict[str, Any], tmp_path: Any) -> None:
    """A send refused before its time is tried again, not failed, and the schedule does not run through its dates
    (2026-12-18: run 140 «failed» 24 days in 12 s); the group cbc is told once."""
    publish.forget()
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    tgt = await C.target(pool, "promo5")
    assert tgt is not None
    await pool.execute("UPDATE cbc.content_targets SET chat_ref = '-1009999999999' WHERE code = 'promo5'")
    created = await C.create(pool, author=WRITER, bot_id=ACCOUNT, tgt=tgt,
                             composed=C.compose(tgt, "Текст", [], "https://t.me/x"),
                             schedule=C.Schedule("daily", ("19:00",)), pic=None, now=datetime.now(UTC))
    await wait_for(lambda: pool.fetchval("SELECT 1 FROM outbound_tasks WHERE rule = 'cbc.content.told'"),
                   what="the warning", timeout=30)
    await asyncio.sleep(2)
    run = await pool.fetchrow("SELECT state, failed FROM cbc.runs WHERE id = $1", created.run_id)
    assert (run["state"], run["failed"]) == ("queued", 0)
    assert await pool.fetchval("SELECT count(*) FROM cbc.sends WHERE run_id = $1", created.run_id) == 0
    assert await pool.fetchval("SELECT count(*) FROM outbound_tasks WHERE rule = 'cbc.content.told'") == 1


async def test_a_post_not_delivered_goes_again_by_another_account(app_factory: AppFactory, fake: FakeTelegram,
                                                                  config: dict[str, Any], tmp_path: Any) -> None:
    """The post of a mailing to the bot of the kassa not delivered by one account of the pool goes again by another
    one in cbcdb, then the command (2026-12-18: a send must not be lost to one account)."""
    from autocash.bot.BOT_tests.BOT_test_content import KASSA

    second = 112
    fake.client(second, "user")
    publish.forget()
    original = fake.add_chat

    def add_chat(chat_id: int, *args: Any, **kwargs: Any) -> Any:
        if chat_id in (KASSA, DB):
            kwargs["members"] = (*kwargs.get("members", ()), second)
        return original(chat_id, *args, **kwargs)

    fake.add_chat = add_chat  # type: ignore[method-assign]
    app = await content_app(app_factory, fake, config, tmp_path, accounts=(ACCOUNT, second, BOT))
    pool = app.db.pool
    tgt = await C.target(pool, "rucash_bot")
    assert tgt is not None
    photo = fake.post(GROUP, WRITER, "", media_type="photo").id_for(ACCOUNT)
    created = await C.create(pool, author=WRITER, bot_id=ACCOUNT, tgt=tgt,
                             composed=C.compose(tgt, "Текст", [], "https://t.me/x"),
                             schedule=C.Schedule("daily", ("19:00",)), pic=(GROUP, photo, "photo"),
                             now=datetime.now(UTC))
    await wait_for(lambda: pool.fetchval("SELECT card_msg FROM cbc.pics WHERE id = $1", created.pic_id),
                   what="the card of the picture", timeout=30)
    first = ACCOUNT  # the first user account of the pool in cbcdb is chosen
    other = second
    fake.fail_next(first, TelegramError("USER_IS_BLOCKED"), method="send")
    await pool.execute("UPDATE cbc.runs SET run_at = now() WHERE id = $1", created.run_id)
    at = await pool.fetchval("SELECT run_at FROM cbc.runs WHERE id = $1", created.run_id)
    await wait_for(lambda: pool.fetchval("SELECT 1 FROM cbc.sends WHERE run_id = $1", created.run_id),
                   what="the send counted", timeout=60)
    assert await pool.fetchval("SELECT ok FROM cbc.sends WHERE run_id = $1 AND at = $2", created.run_id, at)
    rows = await pool.fetch("SELECT dedup_key, status, account_id FROM outbound_tasks WHERE dedup_key LIKE $1 "
                            "ORDER BY id", f"cbc:{created.run_id}:%:step%")
    assert [(r["status"], r["account_id"]) for r in rows] == [
        ("not_delivered", first), ("delivered", other), ("delivered", other)]


async def test_a_source_added_in_the_group_keeps_its_formatting(app_factory: AppFactory, fake: FakeTelegram,
                                                                config: dict[str, Any], tmp_path: Any) -> None:
    """«➕ Добавить источник» in the group cbc: the text is kept with its entities, not as the markdown of the
    pipeline (2026-12-19: «**БОЕВОЙ ПРОПУСК**» went to the bot of the kassa with the stars)."""
    publish.forget()
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    fake.post(GROUP, WRITER, "/start")
    menu = await group_answer(fake, TEXTS.menu, 0)
    press(fake, menu, "s")
    await wait_for(lambda: pool.fetchval("SELECT step = 'source' FROM bot_content_drafts WHERE tg_id = $1", WRITER),
                   what="the source step")
    bold = [{"_": "MessageEntityBold", "offset": 0, "length": 5}]
    fake.post(GROUP, WRITER, "Бонус и Участвовать", entities=bold)
    await wait_for(lambda: pool.fetchval("SELECT 1 FROM cbc.texts WHERE how = 'content'"), what="the text")
    row = await pool.fetchrow("SELECT plain, entities, chat_id FROM cbc.texts WHERE how = 'content'")
    assert row["plain"] == "Бонус и Участвовать" and row["chat_id"] == GROUP
    assert {"_": "MessageEntityBold", "offset": 0, "length": 5} in json.loads(row["entities"])


def test_a_message_of_emoji_only() -> None:
    def custom(at: int, number: int, length: int = 2) -> dict[str, Any]:
        return {"_": "MessageEntityCustomEmoji", "offset": at, "length": length, "document_id": number}
    assert content.emoji_of("🔥 🎁\n🔥", [custom(0, 5), custom(3, 6), custom(6, 5)]) == [5, 6]
    assert content.emoji_of("🔥👍🏽", [custom(0, 5)]) == [5]  # a usual one next to it does not matter
    for usual in ("🔥", "1️⃣❤️", "👨‍👩‍👧 🇷🇺"):
        assert content.emoji_of(usual, []) == []
    for other in ("🔥 Бонус", "", "5", "привет"):
        assert content.emoji_of(other, [custom(0, 5)] if other.startswith("🔥") else []) is None


async def test_the_custom_emoji_of_a_source(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                            tmp_path: Any) -> None:
    publish.forget()
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool

    async def add(text: str, entities: list[dict[str, Any]], expect: str) -> None:
        n = len(group_sent(fake))
        fake.post(GROUP, WRITER, "/start")
        menu = await group_answer(fake, TEXTS.menu, n)
        press(fake, menu, "s")
        await wait_for(lambda: pool.fetchval("SELECT step = 'source' FROM bot_content_drafts WHERE tg_id = $1", WRITER),
                       what="the source step")
        n = len(group_sent(fake))
        fake.post(GROUP, WRITER, text, entities=entities)
        await group_answer(fake, expect, n)

    await add("🔥", EMOJI[:1], TEXTS.added_emoji)
    row = await pool.fetchrow("SELECT document_id, author FROM cbc.emoji_asked")
    assert (row["document_id"], row["author"]) == (EMOJI[0]["document_id"], WRITER)
    await add("🔥", [], TEXTS.usual_emoji)
    assert await pool.fetchval("SELECT count(*) FROM cbc.texts") == 0  # neither is a text of the bank
