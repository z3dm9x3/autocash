"""«Лист рассылок» with buttons (D-BOT-17, D-CBC-20) and the links by emoji on the fake Telegram."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from autocash.bot import BOT_content as content
from autocash.bot.BOT_tests.BOT_test_content import (
    BOT,
    DB,
    GROUP,
    KASSA,
    MANAGER,
    PROMO5,
    answer,
    bot_sent,
    buttons,
    content_app,
    press,
)
from autocash.bot.BOT_tests.BOT_test_content import T as TEXTS
from autocash.bot.BOT_tests.BOT_test_content3 import WRITER, group_answer, group_sent
from autocash.bot.BOT_tests.BOT_test_content3 import press as press_group
from autocash.modules.combinator.CBC import CBC_contract as C
from autocash.modules.combinator.CBC import CBC_links as L
from autocash.modules.combinator.CBC import CBC_module
from autocash.modules.combinator.CBC import CBC_publish as publish
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import wait_for

URL = "https://link.com"


def links(text: str, *emojis: str) -> list[str]:
    return [text[p.start:p.end] for p in L.parts(text, [{"e": e, "url": URL} for e in emojis])[0]]


def why(text: str, emoji: str) -> list[str]:
    return [w for _, w in L.parts(text, [{"e": emoji, "url": URL}])[1]]


def test_the_examples_of_the_customer() -> None:
    assert links("👍этот текст с ссылкой👍", "👍") == ["этот текст с ссылкой"]
    assert links("🤡этот текст тоже см ссылкой \n\nДаже \n\nЕсли не на разных строках🤡", "🤡") == [
        "этот текст тоже см ссылкой \n\nДаже \n\nЕсли не на разных строках"]
    assert links("👌этот текст не ссылкой, потому что не закрыт🕊️", "👌") == []
    assert why("👌этот текст не ссылкой, потому что не закрыт🕊️", "👌") == [L.UNCLOSED]
    assert links("ℹ️внимание⚠️ этот текст не ссылкойℹ️", "ℹ️", "⚠️") == []
    assert why("ℹ️внимание⚠️ этот текст не ссылкойℹ️", "ℹ️") == [L.INSIDE]


def test_emoji_brackets() -> None:
    assert links("👀 раз 👀 и 👀два👀 👀три", "👀") == ["раз", "два"]
    assert why("👀 раз 👀 и 👀два👀 👀три", "👀") == [L.UNCLOSED]
    assert links("ℹтутℹ️", "ℹ️") == ["тут"]  # the variation selector does not matter
    assert links("1️⃣тут 2 раза1️⃣", "1️⃣") == ["тут 2 раза"]  # a keycap is an emoji, a digit is not
    assert links("👍🏽тут👍", "👍") == []  # another skin tone is another emoji
    assert links("🇷🇺Бренд™ тут🇷🇺", "🇷🇺") == ["Бренд™ тут"]
    assert why("👀👀", "👀") == [L.EMPTY] and why("текст", "👀") == [L.MISSING]
    # offsets are in UTF-16; the formatting stays, an old link on the part goes
    old = [{"_": "MessageEntityBold", "offset": 0, "length": 9},
           {"_": "MessageEntityTextUrl", "offset": 3, "length": 2, "url": "https://old"}]
    assert L.apply("👀тут👀 да", old, [{"e": "👀", "url": URL}]) == [
        old[0], {"_": "MessageEntityTextUrl", "offset": 2, "length": 3, "url": URL}]


def test_mirrored_emoji() -> None:
    for pair in L.MIRRORS:
        assert len(pair) == 2, pair
        for first, second in ((pair[0], pair[1]), (pair[1], pair[0])):
            for sent in pair:  # either of the two may be sent with the link
                assert links(f"{first}тут{second}", sent) == ["тут"], pair
            assert links(f"{first}тут{first}", first) == ["тут"], pair
    assert len(set("".join(L.MIRRORS))) == 2 * len(L.MIRRORS)  # no emoji is in two pairs
    assert links("➡️тут⬅️", "➡️") == ["тут"]
    assert links("👉🏽тут👈🏽", "👉🏽") == ["тут"] and links("👉🏽тут👈", "👉🏽") == []
    assert links("🏃\u200d➡️тут🏃", "🏃") == ["тут"]
    assert links("👉раз👈 и 👉два👈", "👉") == ["раз", "два"]
    assert links("👉👉тут👈👈", "👉") == ["тут"]
    assert why("👉тут🔥там👈", "👉") == [L.INSIDE] and why("👉тут", "👈") == [L.UNCLOSED]
    assert links("👉тут🫲", "👉") == []  # not its mirror
    assert content.links_of("👉 a.com\n👈 b.com") == (False, None, [])  # one pair - one link


def test_links_of() -> None:
    assert content.links_of("👀 Link.com") == (True, None, [{"e": "👀", "url": "https://Link.com"}])
    assert content.links_of("👀link.com\n🤡 https://site.com/a?b=1\n\nt.me/bot") == (
        True, "https://t.me/bot", [{"e": "👀", "url": URL}, {"e": "🤡", "url": "https://site.com/a?b=1"}])
    assert content.links_of("-") == (True, None, [])
    assert content.links_of("link.com") == (True, URL, [])
    for bad in ("слово", "👀", "👀 слово", "👀 a.com\n👀 b.com", "a.com\nb.com", "👀 a.com и текст", "", "👀 -"):
        assert content.links_of(bad) == (False, None, []), bad


def test_compose_with_links_by_emoji() -> None:
    bot = C.Target("b", "Bot", "bot", "@x", None)
    channel = C.Target("c", "Channel", "channel", "-100", None)
    by_emoji = [{"e": "👀", "url": URL}]
    for tgt in (bot, channel):
        composed = C.compose(tgt, "👀тут👀", [], None, by_emoji)
        assert composed.button_url is None and C.link_has_place(composed)  # the button is for a link with no emoji
        assert composed.shown() == ("👀тут👀", [{"_": "MessageEntityTextUrl", "offset": 2, "length": 3, "url": URL}])
    both = C.compose(channel, "👀тут👀", [], "https://b", by_emoji)
    assert both.button_url == "https://b" and both.shown()[1][0]["url"] == URL
    plain = C.compose(bot, "Текст", [], "https://b")
    assert plain.shown() == ("Текст", []) and not C.link_has_place(plain)


async def make(pool: Any, target: str, text: str, link: str | None, name: str | None = None) -> int:
    tgt = await C.target(pool, target)
    assert tgt is not None
    soon = (datetime.now(UTC) + timedelta(hours=2)).astimezone().strftime("%H:%M")
    made = await C.create(pool, author=MANAGER, bot_id=BOT, tgt=tgt, composed=C.compose(tgt, text, [], link),
                          schedule=C.Schedule("daily", (soon,)), pic=None, now=datetime.now(UTC), name=name)
    return made.run_id


async def test_edit_in_private(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                               tmp_path: Any, monkeypatch: Any) -> None:
    publish.forget()
    monkeypatch.setattr(CBC_module, "CHECK_S", 10800.0)  # given to the Outbox long before its time
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    app.store.directory.users[MANAGER] = "manager"
    run_id = await make(pool, "promo5", "Старый 👀текст👀", "https://t.me/old", "Бонус")
    before = await pool.fetchrow("SELECT * FROM cbc.runs WHERE id = $1", run_id)
    await wait_for(lambda: pool.fetchval("SELECT 1 FROM outbound_tasks WHERE rule = 'cbc.content'"), what="queued")

    fake.post(MANAGER, MANAGER, "/start")
    menu = await answer(fake, TEXTS.manager_menu, 0)
    await press(fake, menu, "l")  # a new flow ships off: the list is a text
    await wait_for(lambda: any(t.startswith(TEXTS.board_title) for t, _ in bot_sent(fake, MANAGER)), what="the list")
    fake.post(GROUP, MANAGER, "/cbc edit on")
    await wait_for(lambda: app.switches.is_on("cbcedit"), what="the switch")

    await press(fake, menu, "l")
    await wait_for(lambda: buttons(fake, MANAGER, menu) == [f"ct:ed:{run_id}", "ct:c"], what="the buttons")
    assert fake.markups[(BOT, MANAGER, menu)]["inline"][0][0]["text"] == f"№{run_id} · Бонус"
    head = TEXTS.edit_head.format(n=run_id)
    await press(fake, menu, f"ed:{run_id}")
    await answer(fake, f"{head}\n{TEXTS.ask_pic}", 0)
    assert buttons(fake, MANAGER, menu) == ["ct:kp", "ct:np", "ct:x"]
    assert fake.markups[(BOT, MANAGER, menu)]["inline"][0][0]["text"] == "✅ Без изменений"
    await press(fake, menu, "x")
    await answer(fake, TEXTS.edit_cancelled.format(n=run_id), 0)
    assert dict(await pool.fetchrow("SELECT * FROM cbc.runs WHERE id = $1", run_id))["gen"] == before["gen"]

    # a new picture, the text as it is, the links by emoji
    await press(fake, menu, f"ed:{run_id}")
    await wait_for(lambda: pool.fetchval("SELECT step = 'pic' FROM bot_content_drafts"), what="the edit")
    n = len(bot_sent(fake, MANAGER))
    fake.post(MANAGER, MANAGER, "", media_type="photo")
    text = await answer(fake, TEXTS.ask_text, n)
    assert buttons(fake, MANAGER, text)[0] == "ct:kp"
    await press(fake, text, "kp")
    await answer(fake, TEXTS.ask_link, n)
    assert buttons(fake, MANAGER, text)[0] == "ct:kp"
    fake.post(MANAGER, MANAGER, "👀 link.com\n🤡 site.com")
    await wait_for(lambda: any(t.startswith(head) for t, _ in bot_sent(fake, MANAGER)[n:]), what="the approval")
    said, confirm = next((t, m) for t, m in bot_sent(fake, MANAGER)[n:] if t.startswith(head))
    assert "🔗 👀 «текст» → https://link.com" in said
    assert TEXTS.elink_bad.format(e="🤡", why=TEXTS.elink_why["missing"]) in said
    assert "Кнопка" not in said  # no link with no emoji - no button
    await press(fake, confirm, "ok")
    await answer(fake, f"{TEXTS.edited.format(n=run_id)} «Бонус»", n)
    await wait_for(lambda: pool.fetchval("SELECT gen = 1 AND edit_req IS NULL FROM cbc.runs WHERE id = $1", run_id),
                   what="the edit done")
    run = await pool.fetchrow("SELECT * FROM cbc.runs WHERE id = $1", run_id)
    assert (run["plain"], run["link"], run["button_url"], run["state"]) == ("Старый 👀текст👀", None, None, "queued")
    assert run["pic_id"] is not None
    for same in ("name", "ctarget", "sched", "clock", "run_at"):
        assert run[same] == before[same], same
    assert await pool.fetchval("SELECT count(*) FROM cbc.texts") == 0  # the text was not changed: no copy of it
    # the old send was taken back, the same moment is made anew
    await wait_for(lambda: pool.fetchval("SELECT count(*) = 2 FROM outbound_tasks WHERE rule = 'cbc.content'"),
                   what="queued anew", timeout=40)
    tasks = await pool.fetch("SELECT status, finished_at FROM outbound_tasks WHERE rule = 'cbc.content' ORDER BY id")
    assert tasks[0]["status"] == "cancelled" and tasks[1]["finished_at"] is None

    # only the text: the links by emoji go to the new one; the post is what was approved
    n = len(bot_sent(fake, MANAGER))
    await press(fake, menu, f"ed:{run_id}")
    await wait_for(lambda: pool.fetchval("SELECT step = 'pic' FROM bot_content_drafts"), what="the edit again")
    await press(fake, menu, "kp")
    await wait_for(lambda: pool.fetchval("SELECT step = 'text' FROM bot_content_drafts"), what="the text")
    fake.post(MANAGER, MANAGER, "Новый 👀пост👀")
    # the message of the first edit has the same text: the new one is looked for among the sent
    await wait_for(lambda: any(t == TEXTS.ask_link for t, _ in bot_sent(fake, MANAGER)[n:]), what="the link asked")
    await press(fake, next(m for t, m in bot_sent(fake, MANAGER)[n:] if t == TEXTS.ask_link), "kp")
    await wait_for(lambda: any(t.startswith(head) for t, _ in bot_sent(fake, MANAGER)[n:]), what="the approval")
    await press(fake, next(m for t, m in bot_sent(fake, MANAGER)[n:] if t.startswith(head)), "ok")
    await wait_for(lambda: pool.fetchval("SELECT gen = 2 AND edit_req IS NULL FROM cbc.runs WHERE id = $1", run_id),
                   what="the second edit done")
    assert await pool.fetchval("SELECT title FROM cbc.texts") == "Бонус: текст"
    await pool.execute("UPDATE cbc.runs SET run_at = now() WHERE id = $1", run_id)
    await wait_for(lambda: any(m.text == "Новый 👀пост👀" for m in fake.chats[PROMO5].messages), what="the post",
                   timeout=40)
    post = next(m for m in fake.chats[PROMO5].messages if m.text == "Новый 👀пост👀")
    assert post.media_type == "photo"
    assert {"_": "MessageEntityTextUrl", "offset": 8, "length": 4, "url": URL} in (post.entities or [])
    assert not any("Старый" in m.text for m in fake.chats[PROMO5].messages)


async def test_edit_in_the_group_of_a_stopped_mailing(app_factory: AppFactory, fake: FakeTelegram,
                                                      config: dict[str, Any], tmp_path: Any) -> None:
    publish.forget()
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    await app.switches.set("cbcedit", True, MANAGER)
    run_id = await make(pool, "rucash_bot", "Текст", None)
    # as it was made before D-CBC-20: «Участвовать» added at the end, no entities as typed
    old = [{"_": "MessageEntityTextUrl", "offset": 7, "length": 11, "url": "nullink"}]
    await pool.execute("UPDATE cbc.runs SET state = 'paused', plain = $2, entities = $3::jsonb, link = $4, "
                       "src_entities = NULL, elinks = NULL WHERE id = $1", run_id, "Текст\n\nУчаствовать",
                       json.dumps(old), "https://t.me/old")
    fake.post(GROUP, WRITER, "/start")
    menu = await group_answer(fake, TEXTS.menu, 0)
    press_group(fake, menu, "l")
    await wait_for(lambda: buttons(fake, GROUP, menu) == [f"ct:ed:{run_id}", "ct:c"], what="the buttons")
    press_group(fake, menu, f"ed:{run_id}")
    head = TEXTS.edit_head.format(n=run_id)
    await group_answer(fake, f"{head}\n{TEXTS.ask_pic}", 0)
    press_group(fake, menu, "kp")
    await group_answer(fake, TEXTS.ask_text, 0)
    press_group(fake, menu, "kp")
    await group_answer(fake, TEXTS.ask_link, 0)
    n = len(group_sent(fake))
    press_group(fake, menu, "kp")
    await wait_for(lambda: any(t.startswith(head) for t, _ in group_sent(fake)[n:]), what="the approval")
    said, confirm = next((t, m) for t, m in group_sent(fake)[n:] if t.startswith(head))
    assert "⏸" in said and TEXTS.link_no_place.format(link="https://t.me/old") in said
    await wait_for(lambda: [m for m in fake.chats[GROUP].messages if m.sender_id == ACCOUNT and m.text == "Текст"],
                   what="the post shown by the user account")
    press_group(fake, confirm, "ok")
    await group_answer(fake, TEXTS.edited.format(n=run_id), n)
    await wait_for(lambda: pool.fetchval("SELECT edit_req IS NULL AND gen = 1 FROM cbc.runs"), what="the edit done")
    run = await pool.fetchrow("SELECT * FROM cbc.runs WHERE id = $1", run_id)
    assert (run["state"], run["plain"], json.loads(run["entities"])) == ("paused", "Текст", [])
    assert not [m for m in fake.chats[KASSA].messages if m.sender_id == ACCOUNT]

    # a mailing that is over is not edited
    press_group(fake, menu, f"ed:{run_id}")
    await wait_for(lambda: pool.fetchval("SELECT 1 FROM bot_content_drafts"), what="the edit")
    await pool.execute("UPDATE cbc.runs SET cancel_req = 1 WHERE id = $1", run_id)
    await wait_for(lambda: pool.fetchval("SELECT state = 'cancelled' FROM cbc.runs"), what="cancelled")
    n = len(group_sent(fake))
    press_group(fake, menu, f"ed:{run_id}")
    await group_answer(fake, TEXTS.edit_over.format(n=run_id), n)
    assert DB in fake.chats
