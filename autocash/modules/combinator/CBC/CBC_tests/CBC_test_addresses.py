"""The addresses of Content added on the site (D-CBC-28) on the fake Telegram: every step from what was typed to a
mailing delivered, a group written to by a user account, the names from Telegram, the switch."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest

from autocash.bot.BOT_tests.BOT_test_content import BOT, DB, KASSA, PROMO5, PROMO7, TZ, bot_sent, content_app
from autocash.core.app import App
from autocash.core.telegram.api import FloodWait
from autocash.modules.combinator.CBC import CBC_contract as C
from autocash.modules.combinator.CBC import CBC_module
from autocash.modules.combinator.CBC import CBC_publish as publish
from autocash.modules.combinator.CBC import CBC_sources as S
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import ACC2, sent_by, wait_for

NEW = -1006000000001  # a channel nobody of the pool is in
OTHER = -1006000000002
TEAM = -1006000000003  # a group
GAME = 9400  # a bot
LINK, WRONG = "https://t.me/+NewChannelHash", "https://t.me/+OtherChannelHash"
TEAM_LINK = "t.me/joinchat/TeamGroupHash"
AUTHOR = 9320
EMOJI = [{"_": "MessageEntityCustomEmoji", "offset": 0, "length": 2, "document_id": 5368324170671202286}]


@pytest.fixture
async def app(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any], tmp_path: Any,
              monkeypatch: pytest.MonkeyPatch) -> App:
    publish.forget()
    monkeypatch.setattr(S, "WORK", dict.fromkeys(S.WORK, 0.2))
    monkeypatch.setattr(CBC_module, "CHECK_KEEP_S", 1.0)
    fake.add_chat(NEW, "channel", "Новый канал", members=(9999,))
    fake.add_chat(OTHER, "channel", "Чужой канал", members=(9999,))
    fake.add_chat(TEAM, "supergroup", "Команда", members=(9999,))
    fake.links.update({"NewChannelHash": NEW, "OtherChannelHash": OTHER, "TeamGroupHash": TEAM})
    fake.add_chat(GAME, "private", "game bot", members=(ACCOUNT, ACC2))
    fake.usernames["game_bot"] = GAME
    fake.names[GAME] = "Игровой бот"
    made = await content_app(app_factory, fake, config, tmp_path, accounts=(ACCOUNT, ACC2, BOT))
    await made.switches.set(S.SWITCH, True, "test")
    return made


async def add(app: App, text: str) -> str:
    async with app.db.pool.acquire() as con, con.transaction():
        return await C.add_address(con, author=AUTHOR, text=text)


async def invite(app: App, code: str, link: str) -> None:
    async with app.db.pool.acquire() as con, con.transaction():
        await C.address_invite(con, code, link)


async def reached(app: App, code: str, status: str, timeout: float = 20) -> C.Address:
    async def there() -> bool:
        found = await C.address(app.db.pool, code)
        return found is not None and found.status == status

    try:
        await wait_for(there, what=status, timeout=timeout)
    except TimeoutError as exc:
        raise AssertionError(f"{status}: {await C.address(app.db.pool, code)}") from exc
    found = await C.address(app.db.pool, code)
    assert found is not None
    return found


async def mail(app: App, code: str, text: str = "🔥 Бонус", link: str | None = "https://t.me/x") -> int:
    """A mailing to the address, sent now."""
    tgt = await C.target(app.db.pool, code)
    assert tgt is not None and tgt.ready
    now = datetime.now(UTC)
    local = now.astimezone(TZ)
    made = await C.create(app.db.pool, author=AUTHOR, bot_id=BOT, tgt=tgt, composed=C.compose(tgt, text, EMOJI, link),
                          schedule=C.Schedule("once", (f"{local:%H:%M}",), on=local.date()), pic=None, now=now)
    await wait_for(lambda: app.db.pool.fetchval("SELECT sent = 1 FROM cbc.runs WHERE id = $1", made.run_id),
                   what="the mailing", timeout=30)
    return made.run_id


def test_what_may_be_typed() -> None:
    assert S.parse_address(" @Promo_x ") == S.parse_address("https://t.me/Promo_x/") == ("address", "@Promo_x")
    assert S.parse_address("-1005870000001") == ("address", "-1005870000001")
    assert S.parse_address("t.me/+NewChannelHash") == ("link", LINK)
    assert S.parse_address(TEAM_LINK) == ("link", "https://t.me/+TeamGroupHash")
    for bad in ("", "привет", "https://example.com/x", "@a"):
        with pytest.raises(S.AddressError):
            S.parse_address(bad)


async def test_a_channel_from_its_id_to_a_mailing(app: App, fake: FakeTelegram) -> None:
    """An id -> a link -> the entry -> the rights -> ok -> a mailing delivered as to any channel."""
    code = await add(app, str(NEW))
    assert await add(app, str(NEW)[4:]) == code  # the same one, the number without -100
    await reached(app, code, "invite")
    await invite(app, code, LINK)
    found = await reached(app, code, "rights")
    assert (found.title, found.what, found.address) == ("Новый канал", "канал", str(NEW))
    assert len(fake.joins) == 1 and fake.joins[0][1] == NEW
    joiner = fake.joins[0][0]

    async def needs() -> bool:
        return [(n["kind"], n["right"]) for n in (await C.address(app.db.pool, code)).need] == [  # type: ignore[union-attr]
            ("bot", "Публикация сообщений"), ("user", "Редактирование сообщений")]

    await wait_for(needs, what="what is missing")
    # the bot is made an admin: only the account is still missing
    fake.chats[NEW].members.add(BOT)
    fake.chats[NEW].admins.add(BOT)

    async def one() -> bool:
        return [n["kind"] for n in (await C.address(app.db.pool, code)).need] == ["user"]  # type: ignore[union-attr]

    await wait_for(one, what="only the account is missing")
    assert await C.target(app.db.pool, code) is not None
    assert not (await C.target(app.db.pool, code)).ready  # type: ignore[union-attr]
    fake.chats[NEW].admins.add(joiner)
    await reached(app, code, "ok")
    await mail(app, code)
    assert [text for text, _ in bot_sent(fake, NEW)] == ["🔥 Бонус"]  # the bot posts, the account edits, as before
    _, post = bot_sent(fake, NEW)[0]
    assert fake.markups[(BOT, NEW, post)]["inline"][0][0]["url"] == "https://t.me/x"
    assert any(a == joiner and c == NEW and m == post for a, c, m, _ in fake.edits)
    assert len(fake.joins) == 1


async def test_from_a_link_at_once(app: App, fake: FakeTelegram) -> None:
    code = await add(app, LINK)
    assert await add(app, "t.me/joinchat/NewChannelHash") == code
    found = await reached(app, code, "rights")
    assert (found.title, found.address) == ("Новый канал", str(NEW))
    row = await app.db.pool.fetchrow("SELECT * FROM cbc.content_targets WHERE code = $1", code)
    assert "NewChannelHash" not in f"{row['raw']} {row['title']} {row['card_text']} {row['error']}"
    fake.chats[NEW].members.add(BOT)
    fake.chats[NEW].admins |= {BOT, ACCOUNT, ACC2}
    await reached(app, code, "ok")
    assert not any("NewChannelHash" in t for _, _, t, _ in fake.sent)
    assert await app.db.pool.fetchval("SELECT invite FROM cbc.content_targets WHERE code = $1", code) is None


async def test_a_link_to_another_chat(app: App, fake: FakeTelegram) -> None:
    """The name of the channel is known (@username): a link elsewhere is refused before anyone joins."""
    fake.usernames["new_channel"] = NEW
    code = await add(app, "@new_channel")
    found = await reached(app, code, "invite")
    assert (found.title, found.address) == ("Новый канал", "@new_channel")
    await invite(app, code, WRONG)
    await wait_for(lambda: app.db.pool.fetchval("SELECT error LIKE '%Чужой канал%' FROM cbc.content_targets "
                                                "WHERE code = $1", code), what="the refusal")
    await reached(app, code, "invite")
    assert fake.joins == []
    # t.me/name of the very channel will do
    await invite(app, code, "t.me/new_channel")
    await reached(app, code, "rights")
    assert [c for _, c in fake.joins] == [NEW]


async def test_a_link_to_another_chat_where_we_are(app: App, fake: FakeTelegram) -> None:
    """Only the id was typed; the link leads to a chat the account is in already: its id tells, refused."""
    fake.links["SevenHash"] = PROMO7
    code = await add(app, str(NEW))
    await reached(app, code, "invite")
    fake.chats[PROMO7].members.add(ACC2)
    await invite(app, code, "https://t.me/+SevenHash")
    await wait_for(lambda: app.db.pool.fetchval("SELECT error LIKE '%Promo 7%' FROM cbc.content_targets "
                                                "WHERE code = $1", code), what="the refusal")
    assert fake.joins == []


async def test_a_request_and_a_dead_link(app: App, fake: FakeTelegram) -> None:
    fake.by_request.add(NEW)
    code = await add(app, LINK)
    await reached(app, code, "request")
    joiner = await app.db.pool.fetchval("SELECT joiner FROM cbc.content_targets WHERE code = $1", code)
    fake.chats[NEW].members.add(joiner)  # an admin lets it in
    await reached(app, code, "rights")
    assert await app.db.pool.fetchval("SELECT count(*) FROM outbound_tasks WHERE action = 'join'") == 1

    dead = await add(app, "https://t.me/+GoneGoneGone")
    found = await reached(app, dead, "failed")
    assert found.error == "Ссылка недействительна или истекла"
    async with app.db.pool.acquire() as con, con.transaction():
        await C.address_retry(con, dead)
    await reached(app, dead, "invite")


async def test_the_rights_are_not_given_in_a_day(app: App, fake: FakeTelegram) -> None:
    code = await add(app, LINK)
    await reached(app, code, "rights")
    await app.db.pool.execute("UPDATE cbc.content_targets SET step_at = now() - interval '25 hours' WHERE code = $1",
                              code)
    assert "сутки" in ((await reached(app, code, "failed")).error or "")
    async with app.db.pool.acquire() as con, con.transaction():
        await C.address_retry(con, code)
    await reached(app, code, "rights")  # the account is in: nobody joins again
    assert len(fake.joins) == 1


async def test_a_restart_goes_on(app: App, app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                 tmp_path: Any) -> None:
    """The join is on its way, Autocash goes down: after the start the same task ends, one entry."""
    for account in (ACCOUNT, ACC2):
        fake.fail_next(account, FloodWait(3.0), method="join")
    code = await add(app, LINK)
    await wait_for(lambda: fake.calls["join"] == 1, what="the first try")
    await reached(app, code, "join")
    await app.stop()
    again = await content_app(app_factory, fake, config, tmp_path, accounts=(ACCOUNT, ACC2, BOT))
    await reached(again, code, "rights", timeout=30)
    assert len(fake.joins) == 1
    assert await again.db.pool.fetchval("SELECT count(*) FROM outbound_tasks WHERE action = 'join'") == 1


async def test_a_bot_gets_start_once_from_each(app: App, fake: FakeTelegram) -> None:
    code = await add(app, "https://t.me/game_bot")
    found = await reached(app, code, "ok")
    assert (found.title, found.what, found.address, found.kind) == ("Игровой бот", "бот", "@game_bot", "bot")
    await wait_for(lambda: len(sent_by(fake, GAME)) == 2, what="/start of both accounts")
    # added once more after it was deleted: nobody says /start again
    await app.db.pool.execute("DELETE FROM cbc.content_targets WHERE code = $1", code)
    await reached(app, await add(app, "@game_bot"), "ok")
    await asyncio.sleep(1)
    assert sorted(sent_by(fake, GAME)) == [(ACCOUNT, "/start"), (ACC2, "/start")]


async def test_no_such_address(app: App, fake: FakeTelegram) -> None:
    fake.usernames["someone"] = 9500
    fake.people.add(9500)
    assert "человек" in ((await reached(app, await add(app, "@someone"), "failed")).error or "")
    assert "нет" in ((await reached(app, await add(app, "@nobody_here"), "failed")).error or "")


async def test_a_group_is_written_to_by_an_account(app: App, fake: FakeTelegram) -> None:
    """The entry is enough where all may write; the post is whole, with no button and no edit after it."""
    code = await add(app, TEAM_LINK)
    found = await reached(app, code, "ok")
    assert (found.title, found.what, found.address) == ("Команда", "группа", str(TEAM))
    await mail(app, code, "🔥 Участвовать")
    joiner = fake.joins[0][0]
    assert sent_by(fake, TEAM) == [(joiner, "🔥 Участвовать")]
    post = fake.chats[TEAM].messages[-1]
    assert post.entities is not None
    assert [e["_"] for e in post.entities] == ["MessageEntityCustomEmoji", "MessageEntityTextUrl"]
    assert not any(c == TEAM for _, c, _, _ in fake.edits) and not any(c == TEAM for _, c, _ in fake.markups)
    assert await app.db.pool.fetchval("SELECT count(*) FROM cbc.post_edits") == 0
    # nobody may write: the check says so and nothing is sent
    fake.chats[TEAM].readonly |= {ACCOUNT, ACC2}
    with pytest.raises(publish.NotReady, match="не разрешено писать"):
        await publish.check_group(app.modules[1].services, TEAM, "Команда", media_chat=None, near=True)


async def test_a_group_where_writing_is_closed(app: App, fake: FakeTelegram) -> None:
    fake.chats[TEAM].readonly |= {ACCOUNT, ACC2}
    code = await add(app, TEAM_LINK)
    await reached(app, code, "rights")
    await wait_for(lambda: app.db.pool.fetchval("SELECT need::text LIKE '%Отправка сообщений%' "
                                                "FROM cbc.content_targets WHERE code = $1", code), what="the right")
    fake.chats[TEAM].readonly.clear()
    await reached(app, code, "ok")


async def test_the_names_come_from_telegram(app: App, fake: FakeTelegram) -> None:
    pool = app.db.pool
    await wait_for(lambda: pool.fetchval("SELECT count(*) = 2 FROM cbc.content_targets WHERE named_at IS NOT NULL"),
                   what="the seeded addresses are named")
    before = await pool.fetchrow("SELECT * FROM cbc.content_targets WHERE code = 'promo5'")
    fake.chats[PROMO5].title = "Акции кассы"
    fake.usernames["promo_five"] = PROMO5
    await pool.execute("UPDATE cbc.content_targets SET next_at = now()")
    await wait_for(lambda: pool.fetchval("SELECT title = 'Акции кассы' FROM cbc.content_targets WHERE code = 'promo5'"),
                   what="the new name")
    row = await pool.fetchrow("SELECT * FROM cbc.content_targets WHERE code = 'promo5'")
    assert (row["username"], row["what"], row["tg_id"]) == ("promo_five", "канал", PROMO5)
    assert [row[k] for k in ("code", "kind", "chat_ref")] == [before[k] for k in ("code", "kind", "chat_ref")]
    kassa = await C.address(pool, "rucash_bot")
    assert kassa is not None and (kassa.title, kassa.address) == ("RUCASH Bot", "@mbkassa_rucash_bot")
    assert await pool.fetchval("SELECT tg_id FROM cbc.content_targets WHERE code = 'rucash_bot'") == KASSA
    # Promo #4: nobody of the pool is there - the name stays as it was
    assert (await C.address(pool, "promo4")).title == "RUCASH Promo #4"  # type: ignore[union-attr]
    await mail(app, "promo5")  # the mailings go where they went
    assert len(bot_sent(fake, PROMO5)) == 1
    # two of one name are told apart on the buttons of the bot
    await pool.execute("UPDATE cbc.content_targets SET title = 'Акции кассы' WHERE code = 'promo4'")
    titles = {t.code: t.title for t in await C.targets(pool)}
    assert titles["promo5"] == "Акции кассы (@promo_five)" and titles["promo4"].startswith("Акции кассы (-100")


async def test_the_switch_off_holds_everything(app: App, fake: FakeTelegram) -> None:
    await app.switches.set(S.SWITCH, False, "test")
    code = await add(app, LINK)
    await asyncio.sleep(1.5)
    assert (await reached(app, code, "check")).status == "check" and fake.joins == []
    await app.switches.set(S.SWITCH, True, "test")
    await reached(app, code, "rights")


async def test_the_card_of_a_text_of_the_site(app: App, fake: FakeTelegram) -> None:
    text_id = await C.add_text(app.db.pool, author=AUTHOR, plain="Текст с сайта", entities=[], chat=0, msg=0)
    await wait_for(lambda: app.db.pool.fetchval("SELECT card_msg FROM cbc.texts WHERE id = $1", text_id),
                   what="the card", timeout=40)
    await wait_for(lambda: any("Способ: сайт, Content" in m.text for m in fake.chats[DB].messages), what="the note")
