"""«Актуал матч» (D-CBC-19) on the fake Telegram: the files of the group cbc_design are the picture of a mailing - the
newest one at the time of the send, as a photo, each file name once."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from autocash.bot.BOT_tests.BOT_test_content import BOT, DB, GROUP, MANAGER, PROMO5, TZ, answer, buttons, content_app
from autocash.bot.BOT_tests.BOT_test_content import T as TEXTS
from autocash.bot.BOT_tests.BOT_test_content import press as press_private
from autocash.core.config.loader import bare_group_id
from autocash.modules.combinator.CBC import CBC_contract as C
from autocash.modules.combinator.CBC import CBC_design as design
from autocash.modules.combinator.CBC import CBC_publish as publish
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeMessage, FakeTelegram
from tests.helpers import wait_for

DESIGN = -5076808339  # a basic group: every account has its own numbers of messages
DESIGNER = 9320


@pytest.mark.parametrize(("name", "media", "series"), [
    ("38291_RU_RUCASH.png", "document", "RUCASH"), ("38292_ru_vip.JPG", "document", "VIP"),
    ("38293_RUCASH_VIP.png", "document", "VIP"), ("38294_RU_TESTCASH.png", "document", None),
    ("38295_RUCASH.psd", "document", None), (None, "photo", None)])
def test_series_of(name: str | None, media: str, series: str | None) -> None:
    assert design.series_of(name, media) == series


def file(fake: FakeTelegram, name: str) -> FakeMessage:
    return fake.post(DESIGN, DESIGNER, "", media_type="document", file_name=name)


def posts(fake: FakeTelegram) -> list[FakeMessage]:
    return [m for m in fake.chats[PROMO5].messages if m.media_from is not None and not m.deleted]


async def card_of(pool: Any, name: str) -> tuple[int, int]:
    async def ready() -> Any:
        return await pool.fetchval("SELECT p.card_msg FROM cbc.design_files d JOIN cbc.pics p ON p.id = d.pic_id "
                                   "WHERE d.file_name = $1", name)
    await wait_for(ready, what=f"the card of {name}", timeout=30)
    return DB, int(await ready())


async def mailing(pool: Any, series: str, at: datetime | None = None) -> int:
    """A mailing whose first send is now (the next one - tomorrow), or at `at`."""
    tgt = await C.target(pool, "promo5")
    assert tgt is not None
    tomorrow = datetime.now(UTC).astimezone(TZ).date() + timedelta(days=1)
    made = await C.create(pool, author=MANAGER, bot_id=BOT, tgt=tgt, composed=C.compose(tgt, "Матчи дня", [], None),
                          schedule=C.Schedule("once", ("19:00",), on=tomorrow), pic=None, now=datetime.now(UTC),
                          pic_src=series)
    await pool.execute("UPDATE cbc.runs SET run_at = $2 WHERE id = $1", made.run_id,
                       at or datetime.now(UTC).replace(microsecond=0))
    return made.run_id


async def test_every_file_is_used_once(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                       tmp_path: Any) -> None:
    publish.forget()
    fake.add_chat(DESIGN, "group", "Content MK l Design", members=(ACCOUNT, BOT))
    before = file(fake, "1_RU_RUCASH.png")  # posted while Autocash was down: read after the start
    before.date -= timedelta(hours=2)
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    app.store.directory.set_group(bare_group_id(DESIGN), design.ROLE)
    first = await card_of(pool, "1_RU_RUCASH.png")
    file(fake, "2_RU_RUCASH.png")
    second = await card_of(pool, "2_RU_RUCASH.png")
    file(fake, "3_RU_OTHER.png")
    assert await pool.fetchval("SELECT count(*) FROM cbc.pics") == 2  # one per file, not per account
    card = next(m for m in fake.chats[DB].messages if m.id_for(ACCOUNT) == second[1])
    assert card.media_type == "photo"  # a file in the group, a photo in the base
    assert await C.pics(pool, 10) == []  # not among the numbered pictures of the step

    run = await mailing(pool, "RUCASH")
    await wait_for(lambda: pool.fetchval("SELECT sent = 1 FROM cbc.runs WHERE id = $1", run), what="sent",
                   timeout=30)
    assert [(m.text, m.media_type, m.media_from) for m in posts(fake)] == [("Матчи дня", "photo", second)]
    assert await pool.fetchval("SELECT used_run FROM cbc.design_files WHERE file_name = '2_RU_RUCASH.png'") == run

    # the newest is used: the older one is not taken, the same name is banned, the next publication is
    run = await mailing(pool, "RUCASH")
    await wait_for(lambda: any("нет новой пикчи «Актуал матч RUCASH»" in m.text for m in fake.chats[GROUP].messages),
                   what="the group cbc is told", timeout=30)
    file(fake, "2_RU_RUCASH.png")
    file(fake, "4_RU_VIP.png")
    await card_of(pool, "4_RU_VIP.png")
    assert len(posts(fake)) == 1
    assert await pool.fetchval("SELECT count(*) FROM cbc.pics") == 3
    file(fake, "5_RU_RUCASH.png")
    fifth = await card_of(pool, "5_RU_RUCASH.png")
    await wait_for(lambda: pool.fetchval("SELECT sent = 1 FROM cbc.runs WHERE id = $1", run), what="sent",
                   timeout=30)
    assert posts(fake)[-1].media_from == fifth and first not in [m.media_from for m in posts(fake)]


async def test_a_send_that_did_not_go_frees_its_file(app_factory: AppFactory, fake: FakeTelegram,
                                                     config: dict[str, Any], tmp_path: Any) -> None:
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    fake.add_chat(DESIGN, "group", "Content MK l Design", members=(ACCOUNT, BOT))
    await pool.execute("INSERT INTO cbc.pics (id, media_type, chat_id, src_msg, author, how, card_chat, card_msg) "
                       "VALUES (1, 'photo', $1, 1, 1, 'design', $1, 5)", DB)
    await pool.execute("INSERT INTO cbc.design_files (name, file_name, series, posted_at, pic_id) "
                       "VALUES ('a_vip.png', 'a_VIP.png', 'VIP', now(), 1)")
    at = datetime.now(UTC)
    assert (await design.claim(pool, "VIP", 7, at) or {})["file_name"] == "a_VIP.png"
    assert (await design.claim(pool, "VIP", 7, at) or {})["file_name"] == "a_VIP.png"  # the same send again
    assert await design.claim(pool, "VIP", 8, at) is None
    await design.release(pool, 7, at, ["cbc:none"])
    assert await design.fresh(pool, "VIP") is not None


async def test_the_step_of_the_bot(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                   tmp_path: Any) -> None:
    """«Рассылка»: the name → … → the picture «Актуал матч RUCASH» → the link → the approval with the picture."""
    publish.forget()
    fake.add_chat(DESIGN, "group", "Content MK l Design", members=(ACCOUNT, BOT))
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    await app.switches.set("cbc4", True, MANAGER)
    app.store.directory.set_group(bare_group_id(DESIGN), design.ROLE)
    file(fake, "38291_RU_RUCASH.png")
    card = await card_of(pool, "38291_RU_RUCASH.png")
    await pool.execute("INSERT INTO cbc.texts (id, plain, entities, links, chat_id, src_msg, author, how) VALUES "
                       "(3, 'Матчи', '[]'::jsonb, 0, $1, 1, $2, 'command')", GROUP, MANAGER)
    fake.post(MANAGER, MANAGER, "/start")
    menu = await answer(fake, TEXTS.manager_menu, 0)
    await press_private(fake, menu, "ka")
    await answer(fake, TEXTS.ask_name, 0)
    fake.post(MANAGER, MANAGER, "Матчи дня")
    target = await answer(fake, TEXTS.ask_target, 0)
    await press_private(fake, target, "tm:promo5")
    await answer(fake, TEXTS.ask_text, 0)
    await press_private(fake, target, "tx:3")
    pic = await answer(fake, TEXTS.ask_pic, 0)
    assert buttons(fake, MANAGER, pic) == ["ct:am:RUCASH", "ct:am:VIP", "ct:np", "ct:x"]
    await press_private(fake, pic, "am:RUCASH")
    await answer(fake, "⚽ Актуал матч RUCASH", 0)
    link = await answer(fake, TEXTS.ask_link, 0)
    await press_private(fake, link, "nl")
    await answer(fake, TEXTS.ask_every, 0)
    await press_private(fake, link, "e:day")
    await answer(fake, TEXTS.ask_times, 0)
    await press_private(fake, link, "cl:1")
    await wait_for(lambda: any(m.sender_id == BOT and TEXTS.design_line.format(title="Актуал матч RUCASH") in m.text
                               for m in fake.chats[MANAGER].messages), what="the approval")
    confirm = next(m for m in fake.chats[MANAGER].messages if "последняя новая" in m.text)
    assert TEXTS.design_none not in confirm.text
    await wait_for(lambda: any(m.media_from == card for m in fake.chats[MANAGER].messages), what="the preview")
    await press_private(fake, confirm.id_for(BOT), "ok")
    await wait_for(lambda: pool.fetchval("SELECT 1 FROM cbc.runs WHERE how = 'content'"), what="the run")
    run = await pool.fetchrow("SELECT * FROM cbc.runs WHERE how = 'content'")
    assert (run["name"], run["pic_src"], run["pic_id"]) == ("Матчи дня", "RUCASH", None)
    assert await design.fresh(pool, "RUCASH") is not None  # a preview uses nothing


async def test_cbc_send_goes_now_and_once(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                          tmp_path: Any) -> None:
    """/cbc send N (D-CBC-21): a mailing goes now, once; its schedule and pause stay."""
    publish.forget()
    fake.add_chat(DESIGN, "group", "Content MK l Design", members=(ACCOUNT, BOT))
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    app.store.directory.users[MANAGER] = "manager"
    app.store.directory.set_group(bare_group_id(DESIGN), design.ROLE)
    file(fake, "1_RU_RUCASH.png")
    card = await card_of(pool, "1_RU_RUCASH.png")
    later = datetime.now(UTC).replace(microsecond=0) + timedelta(days=1)
    run = await mailing(pool, "RUCASH", later)
    await pool.execute("UPDATE cbc.runs SET state = 'paused' WHERE id = $1", run)

    def told(part: str) -> Any:
        return lambda: any(part in m.text for m in fake.chats[GROUP].messages)

    fake.post(GROUP, MANAGER, f"/cbc send {run}")
    await wait_for(told("отправляется сейчас"), what="the answer", timeout=30)
    copy = await pool.fetchval("SELECT id FROM cbc.runs WHERE command = $1", f"/cbc send {run}")
    await wait_for(lambda: pool.fetchval("SELECT state = 'done' FROM cbc.runs WHERE id = $1", copy), what="sent",
                   timeout=30)
    assert [(m.text, m.media_from) for m in posts(fake)] == [("Матчи дня", card)]
    row = await pool.fetchrow("SELECT state, run_at, sent, gen FROM cbc.runs WHERE id = $1", run)
    assert tuple(row) == ("paused", later, 0, 0)

    assert await C.design_card(pool, "RUCASH") is None  # used: no send may take it
    assert await C.design_last(pool, "RUCASH") == (card, "1_RU_RUCASH.png")  # the preview shows it
    fake.post(GROUP, MANAGER, f"/cbc send {run}")
    await wait_for(told("не отправлена: нет новой пикчи"), what="no new picture", timeout=30)
    fake.post(GROUP, MANAGER, "/cbc send 999")
    await wait_for(told("рассылки №999 нет среди действующих"), what="no such mailing", timeout=30)
    assert len(posts(fake)) == 1
    assert await pool.fetchval("SELECT count(*) FROM cbc.runs WHERE command LIKE '/cbc send%'") == 1


async def test_the_preview_shows_the_last_used_picture(app_factory: AppFactory, fake: FakeTelegram,
                                                       config: dict[str, Any], tmp_path: Any) -> None:
    publish.forget()
    fake.add_chat(DESIGN, "group", "Content MK l Design", members=(ACCOUNT, BOT))
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    app.store.directory.set_group(bare_group_id(DESIGN), design.ROLE)
    await app.switches.set("cbcedit", True, MANAGER)
    file(fake, "1_RU_RUCASH.png")
    card = await card_of(pool, "1_RU_RUCASH.png")
    run = await mailing(pool, "RUCASH", datetime.now(UTC) + timedelta(days=1))
    await pool.execute("UPDATE cbc.design_files SET used_run = 1, used_for = now(), used_at = now()")
    fake.post(MANAGER, MANAGER, "/start")
    menu = await answer(fake, TEXTS.manager_menu, 0)
    await press_private(fake, menu, f"ed:{run}")
    for step in ("pic", "text", "link"):
        async def ready(want: str = step) -> Any:
            return await pool.fetchval("SELECT step = $1 FROM bot_content_drafts", want)
        await wait_for(ready, what=step)
        await press_private(fake, menu, "kp")
    await wait_for(lambda: any(m.media_from == card for m in fake.chats[MANAGER].messages), what="the preview")
    await wait_for(lambda: any(TEXTS.design_old.format(file="1_RU_RUCASH.png") in m.text and TEXTS.design_none in m.text
                               for m in fake.chats[MANAGER].messages), what="the note")
