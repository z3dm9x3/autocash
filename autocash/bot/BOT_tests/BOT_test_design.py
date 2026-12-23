"""«Актуал матч» (D-CBC-19, D-CBC-22) on the fake Telegram: the files of the group cbc_design named ддмм-ru-rucash /
ддмм-ru-vip are the picture of a mailing - the one of the day of the send, as a photo."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from autocash.bot.BOT_tests.BOT_test_content import BOT, DB, GROUP, MANAGER, PROMO5, TZ, answer, buttons, content_app
from autocash.bot.BOT_tests.BOT_test_content import T as TEXTS
from autocash.bot.BOT_tests.BOT_test_content import press as press_private
from autocash.core.config.loader import bare_group_id
from autocash.modules.combinator.CBC import CBC_contract as C
from autocash.modules.combinator.CBC import CBC_design as design
from autocash.modules.combinator.CBC import CBC_publish as publish
from autocash.modules.combinator.CBC.CBC_module import CBContentModule
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeMessage, FakeTelegram
from tests.helpers import wait_for

DESIGN = -5076808339  # a basic group: every account has its own numbers of messages
DESIGNER = 9320


def today() -> date:
    return datetime.now(UTC).astimezone(TZ).date()


def named(day: date, series: str = "rucash") -> str:
    return f"{design.file_for(series, day)}.png"


@pytest.mark.parametrize(("name", "media", "found"), [
    ("2512-ru-rucash.png", "document", ("RUCASH", date(2026, 12, 25))),
    ("2512_RU_VIP.JPG", "document", ("VIP", date(2026, 12, 25))),  # any case, «_» too
    ("0101-ru-vip.png", "document", ("VIP", date(2027, 1, 1))),  # posted in December: the next year
    ("2512_UZ_VIP.png", "document", None),  # another country
    ("3102-ru-vip.png", "document", None),  # no such day
    ("2512-ru-rucash2.png", "document", None), ("38291_RU_RUCASH.png", "document", None),
    ("2512-ru-rucash.psd", "document", None), ("2512-ru-rucash.png", "photo", None), (None, "photo", None)])
def test_the_name_of_a_file(name: str | None, media: str, found: tuple[str, date] | None) -> None:
    assert design.parse(name, media, date(2026, 12, 23)) == found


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


async def test_a_send_takes_the_picture_of_its_day(app_factory: AppFactory, fake: FakeTelegram,
                                                   config: dict[str, Any], tmp_path: Any) -> None:
    """Pictures for yesterday, today and tomorrow are posted: every send of today goes with the one of today."""
    publish.forget()
    fake.add_chat(DESIGN, "group", "Content MK l Design", members=(ACCOUNT, BOT))
    before = file(fake, named(today()))  # posted a day ahead, while Autocash was down: read after the start
    before.date -= timedelta(days=1)
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    # stored by the version that did not read the day: it gets its day when the group is read
    await pool.execute("INSERT INTO cbc.pics (id, media_type, chat_id, src_msg, author, how, src_account) "
                       "VALUES (1, 'photo', $1, $2, 1, 'design', $3)", DESIGN, before.id_for(ACCOUNT), ACCOUNT)
    await pool.execute("INSERT INTO cbc.design_files (name, file_name, series, posted_at, pic_id) "
                       "VALUES ($1, $1, 'RUCASH', $2, 1)", named(today()), before.date)
    app.store.directory.set_group(bare_group_id(DESIGN), design.ROLE)
    first = await card_of(pool, named(today()))
    file(fake, named(today() - timedelta(days=1)))
    file(fake, named(today() + timedelta(days=1)))
    await card_of(pool, named(today() + timedelta(days=1)))
    assert await pool.fetchval("SELECT count(*) FROM cbc.pics") == 2  # not yesterday's; one a file, not an account
    card = next(m for m in fake.chats[DB].messages if m.id_for(ACCOUNT) == first[1])
    assert card.media_type == "photo"  # a file in the group, a photo in the base
    assert await C.pics(pool, 10) == []  # not among the numbered pictures of the step

    for _ in range(2):  # the same picture as many times as it is sent that day
        run = await mailing(pool, "RUCASH")
        await wait_for(lambda n=run: pool.fetchval("SELECT sent = 1 FROM cbc.runs WHERE id = $1", n), what="sent",
                       timeout=30)
    assert [(m.text, m.media_type, m.media_from) for m in posts(fake)] == [("Матчи дня", "photo", first)] * 2


async def test_no_picture_of_the_day(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                     tmp_path: Any) -> None:
    """Only the picture for tomorrow is there: cbc and logs are told, the send waits and goes once today's is posted."""
    publish.forget()
    fake.add_chat(DESIGN, "group", "Content MK l Design", members=(ACCOUNT, BOT))
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    app.store.directory.set_group(bare_group_id(DESIGN), design.ROLE)
    file(fake, named(today() + timedelta(days=1)))
    await card_of(pool, named(today() + timedelta(days=1)))
    told: list[Any] = []
    module = next(m for m in app.modules if isinstance(m, CBContentModule))

    def logs(card: Any, **kw: Any) -> None:
        told.append(kw.get("dedup_key"))

    module.svc.notify = logs
    run = await mailing(pool, "RUCASH")
    part = f"нет пикчи «Актуал матч RUCASH» на {today():%d.%m} (файл {design.file_for('RUCASH', today())})"
    await wait_for(lambda: any(part in m.text for m in fake.chats[GROUP].messages), what="cbc is told", timeout=30)
    assert any(str(k).startswith(f"cbc:{run}:design:") for k in told) and posts(fake) == []
    file(fake, named(today()))
    card = await card_of(pool, named(today()))
    await wait_for(lambda: pool.fetchval("SELECT sent = 1 FROM cbc.runs WHERE id = $1", run), what="sent", timeout=30)
    assert [m.media_from for m in posts(fake)] == [card]
    assert sum(part in m.text for m in fake.chats[GROUP].messages) == 1  # told once


async def test_a_card_that_failed_is_made_again(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                                tmp_path: Any) -> None:
    """The file did not get into cbcdb: a picture still needed is tried again, one of a past day is not."""
    app = await content_app(app_factory, fake, config, tmp_path)
    pool, now = app.db.pool, datetime.now(UTC)
    for n, day in ((1, today()), (2, today() - timedelta(days=1))):
        await pool.execute("INSERT INTO cbc.pics (id, media_type, chat_id, src_msg, author, how, created_at) "
                           "VALUES ($1, 'photo', $2, 1, 1, 'design', $3)", n, DB, now - timedelta(hours=1))
        await pool.execute("INSERT INTO cbc.design_files (name, file_name, series, posted_at, pic_id, actual) "
                           "VALUES ($1, $1, 'VIP', now(), $2, $3)", named(day, "vip"), n, day)
    again = now - timedelta(minutes=15)
    assert await design.retry(pool, 1, today(), again)
    assert not await design.retry(pool, 1, today(), again)  # just tried
    assert not await design.retry(pool, 2, today(), again)


async def test_the_step_of_the_bot(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                   tmp_path: Any) -> None:
    """«Рассылка»: the name → … → the picture «Актуал матч RUCASH» → the link → the approval with the picture."""
    publish.forget()
    fake.add_chat(DESIGN, "group", "Content MK l Design", members=(ACCOUNT, BOT))
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    await app.switches.set("cbc4", True, MANAGER)
    app.store.directory.set_group(bare_group_id(DESIGN), design.ROLE)
    tomorrow = today() + timedelta(days=1)
    for day in (today(), tomorrow):  # the first send is today or tomorrow: it depends on the hour of the test
        file(fake, named(day))
    cards = [await card_of(pool, named(day)) for day in (today(), tomorrow)]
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
    confirm = next(m for m in fake.chats[MANAGER].messages if "на день отправки" in m.text)
    assert "ещё нет" not in confirm.text
    await wait_for(lambda: any(m.media_from in cards for m in fake.chats[MANAGER].messages), what="the preview")
    await press_private(fake, confirm.id_for(BOT), "ok")
    await wait_for(lambda: pool.fetchval("SELECT 1 FROM cbc.runs WHERE how = 'content'"), what="the run")
    run = await pool.fetchrow("SELECT * FROM cbc.runs WHERE how = 'content'")
    assert (run["name"], run["pic_src"], run["pic_id"]) == ("Матчи дня", "RUCASH", None)


async def test_cbc_send_goes_now_and_once(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                          tmp_path: Any) -> None:
    """/cbc send N (D-CBC-21): a mailing goes now, once; its schedule and pause stay."""
    publish.forget()
    fake.add_chat(DESIGN, "group", "Content MK l Design", members=(ACCOUNT, BOT))
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    app.store.directory.users[MANAGER] = "manager"
    app.store.directory.set_group(bare_group_id(DESIGN), design.ROLE)
    file(fake, named(today()))
    card = await card_of(pool, named(today()))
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

    await pool.execute("DELETE FROM cbc.design_files")
    fake.post(GROUP, MANAGER, f"/cbc send {run}")
    await wait_for(told("не отправлена: нет пикчи"), what="no new picture", timeout=30)
    fake.post(GROUP, MANAGER, "/cbc send 999")
    await wait_for(told("рассылки №999 нет среди действующих"), what="no such mailing", timeout=30)
    assert len(posts(fake)) == 1
    assert await pool.fetchval("SELECT count(*) FROM cbc.runs WHERE command LIKE '/cbc send%'") == 1


async def test_the_preview_without_a_picture_of_the_day(app_factory: AppFactory, fake: FakeTelegram,
                                                        config: dict[str, Any], tmp_path: Any) -> None:
    """The send is tomorrow, only the picture for the day after is there: it is shown, with a warning."""
    publish.forget()
    fake.add_chat(DESIGN, "group", "Content MK l Design", members=(ACCOUNT, BOT))
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    app.store.directory.set_group(bare_group_id(DESIGN), design.ROLE)
    await app.switches.set("cbcedit", True, MANAGER)
    send, other = today() + timedelta(days=1), today() + timedelta(days=2)
    file(fake, named(other))
    card = await card_of(pool, named(other))
    run = await mailing(pool, "RUCASH", datetime.now(UTC) + timedelta(days=1))
    fake.post(MANAGER, MANAGER, "/start")
    menu = await answer(fake, TEXTS.manager_menu, 0)
    await press_private(fake, menu, f"ed:{run}")
    for step in ("pic", "text", "link"):
        async def ready(want: str = step) -> Any:
            return await pool.fetchval("SELECT step = $1 FROM bot_content_drafts", want)
        await wait_for(ready, what=step)
        await press_private(fake, menu, "kp")
    await wait_for(lambda: any(m.media_from == card for m in fake.chats[MANAGER].messages), what="the preview")
    shown = TEXTS.design_shown.format(file=named(other), date=f"{other:%d.%m}")
    missing = TEXTS.design_none.format(date=f"{send:%d.%m}", file=design.file_for("RUCASH", send))
    await wait_for(lambda: any(shown in m.text and missing in m.text for m in fake.chats[MANAGER].messages),
                   what="the warning")
