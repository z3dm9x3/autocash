"""The tab Content of the kassa site (content.py, D-WEB-6) on a real PostgreSQL: the choice of the page becomes runs of
CBC, all of one press or none; a second click makes nothing new; off by default; through read-only connections."""

from __future__ import annotations

import io
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from PIL import Image

from autocash.modules.combinator.CBC import CBC_archive
from autocash.modules.combinator.CBC import CBC_bank as bank
from autocash.modules.combinator.CBC import CBC_contract as C
from autocash.modules.combinator.CBC.CBC_module import CBContentModule
from autocash.web.kassa_site import content
from autocash.web.kassa_site.server import read_only
from tests.conftest import AppFactory
from tests.helpers import started

NOW = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)  # Thursday, 13:00 MSK
TOKEN = "token-0001"


def choice(**kw: Any) -> dict[str, Any]:
    return {"token": TOKEN, "mode": "once", "days": [], "dates": ["2027-01-15"], "times": ["19:00"],
            "text": "Привет", "entities": [], "pic": None, "target": "rucash_bot", "link": "", **kw}


def shape(body: dict[str, Any]) -> list[tuple[Any, ...]]:
    return [(s.kind, s.clock, s.on, (s.rule or {}).get("k")) for s in content.plan(body, NOW)]


def test_plan_of_the_four_kinds() -> None:
    assert shape(choice(dates=["2027-01-15", "2026-12-31"])) == [
        ("once", ("19:00",), date(2026, 12, 31), None), ("once", ("19:00",), date(2027, 1, 15), None)]
    # Thursday 13:00: 19:00 of today is to come; 12:00 is gone - the next Thursday
    assert shape(choice(dates=[], days=[3, 4]))[0][2] == date(2026, 12, 24)
    assert [x[2] for x in shape(choice(dates=[], days=[3, 4], times=["12:00"]))] == [
        date(2026, 12, 25), date(2026, 12, 31)]
    weekly = content.plan(choice(mode="regular", dates=[], days=[4, 0]), NOW)
    assert len(weekly) == 1 and weekly[0].rule is not None and weekly[0].rule["on"] == [0, 4]
    monthly = content.plan(choice(mode="regular", dates=["2027-01-15", "2027-02-15", "2026-12-31"]), NOW)
    assert [s.rule["start"] for s in monthly if s.rule] == ["2027-01-15", "2026-12-31"]


@pytest.mark.parametrize("bad", [
    {"times": []}, {"times": ["24:00"]}, {"dates": []}, {"days": [1]}, {"dates": ["2026-12-23"]}, {"mode": "x"},
    {"dates": ["2026-02-30"]}, {"dates": [], "days": [7]}, {"dates": [], "days": ["1"]},
    {"mode": "regular", "dates": ["2027-01-30", "2027-01-31"]}, {"times": "19:00"},
])
def test_plan_refuses(bad: dict[str, Any]) -> None:
    with pytest.raises(content.ContentError):
        content.plan(choice(**bad), NOW)


def test_entities_and_links() -> None:
    link = {"_": "MessageEntityTextUrl", "offset": 0, "length": 6, "url": "t.me/x"}
    assert content.entities_of([link], "Привет")[0]["url"] == "https://t.me/x"
    big = {"_": "MessageEntityCustomEmoji", "offset": 0, "length": 2, "document_id": 5368324170671202286}
    page = content.for_page([big])
    assert page[0]["document_id"] == "5368324170671202286" and content.entities_of(page, "🎁") == [big]
    wrongs: list[Any] = [[{**link, "length": 7}], [{**link, "url": "javascript:alert(1)"}], ["x"], "x",
                         [{**link, "offset": -1}]]
    for wrong in wrongs:
        with pytest.raises(content.ContentError):
            content.entities_of(wrong, "Привет")


async def test_send_and_cancel(app_factory: AppFactory, config: dict[str, Any], pg_dsn: str,
                               tmp_path: Path) -> None:
    config["modules"] = {"cb_content": {}}
    app = await started(app_factory(cfg=config, modules=[CBContentModule()]))
    db = app.db.pool
    await db.execute("INSERT INTO accounts (account_id, name, kind, state) VALUES (990001, 'bot', 'bot', 'active') "
                     "ON CONFLICT DO NOTHING")
    pool = await asyncpg.create_pool(pg_dsn,
                                     min_size=1, max_size=2, init=read_only)
    try:
        site = content.ContentData(pool, tmp_path)

        async def runs() -> int:
            return int(await db.fetchval("SELECT count(*) FROM cbc.runs"))

        with pytest.raises(content.ContentError, match="выключена"):
            await site.send(choice(), NOW)
        site.set_sending(True)
        view = await site.view()
        assert view["sending"] and {"rucash_bot", "promo5"} <= {t["code"] for t in view["targets"]}

        two = choice(dates=["2027-01-15", "2027-01-20"], link="t.me/x", target="promo5")
        made = await site.send(two, NOW)
        assert [r["at"] for r in made["runs"]] == ["15.01.2027 19:00", "20.01.2027 19:00"]
        assert await site.send(two, NOW) == made and await runs() == 2  # the second click
        row = await db.fetchrow("SELECT * FROM cbc.runs WHERE id = $1", made["runs"][0]["id"])
        assert (row["author"], row["ctarget"], row["how"], row["plain"], row["button_url"]) == (
            content.AUTHOR, "promo5", "content", "Привет", "https://t.me/x")

        weekly = await site.send(choice(token="token-0002", mode="regular", dates=[], days=[4]), NOW)
        assert [r["at"] for r in weekly["runs"]] == ["25.12.2026 19:00"]
        assert await runs() == 3

        # one of the two dates is gone (today, a time of the past): nothing is made
        with pytest.raises(content.ContentError):
            await site.send(choice(token="token-0003", dates=["2026-12-24", "2027-01-01"], times=["09:00"]), NOW)
        bads: list[dict[str, Any]] = [{"target": "none"}, {"text": " "}, {"text": "x" * 4097}, {"pic": 999},
                                      {"link": "t.me/x"}, {"link": "не ссылка", "target": "promo5"}]
        for i, bad in enumerate(bads):
            with pytest.raises(content.ContentError):
                await site.send(choice(token=f"token-bad{i}", **bad), NOW)
        assert await runs() == 3

        # the text by the link to its card in cbcdb, or to the note under it
        await db.execute("INSERT INTO cbc.texts (id, plain, entities, links, words, chat_id, src_msg, author, how, "
                         "card_chat, card_msg, info_msg) VALUES (1, 'Из базы', '[]', 0, 0, 1, 1, 1, 'content', "
                         "-1005968905964, 257, 258)")
        for link in ("https://t.me/c/5968905964/257", " t.me/c/5968905964/258?single "):
            assert (await site.text_by_link(link))["plain"] == "Из базы"
        for wrong in ("https://t.me/c/5968905964/999", "https://t.me/c/1/257", "https://t.me/rucash/257", None):
            with pytest.raises(content.ContentError, match="нет"):
                await site.text_by_link(wrong)

        # the second press: a mailing made once goes now in the place of the planned one, and one time only
        once = await site.send(choice(token="token-once", dates=["2027-02-01"]), NOW)
        now = await site.send_now("token-once", NOW)
        assert now["now"]["at"] == "24.12.2026 13:00" and await site.send_now("token-once", NOW) == now
        assert await db.fetchval("SELECT cancel_req IS NOT NULL OR closed FROM cbc.runs WHERE id = $1",
                                 once["runs"][0]["id"])
        assert await runs() == 5
        # a regular one: one more send, its schedule goes on
        await site.send_now("token-0002", NOW)
        row = await db.fetchrow("SELECT cancel_req, closed FROM cbc.runs WHERE id = $1", weekly["runs"][0]["id"])
        assert row["cancel_req"] is None and not row["closed"] and await runs() == 6
        # taken off, on its way already, not known: nothing goes
        gone = await site.send(choice(token="token-gone", dates=["2027-02-02"]), NOW)
        await site.cancel([gone["runs"][0]["id"]])
        await site.send(choice(token="token-near", dates=["2026-12-24"], times=["13:01"]), NOW)
        for token, why in (("token-gone", "отменена"), ("token-near", "уже уходит"), ("token-none", "заново")):
            with pytest.raises(content.ContentError, match=why):
                await site.send_now(token, NOW + timedelta(seconds=30))
        assert await runs() == 8

        # the name: of the mailing; several dates get it with their dates; taken - refused; sent now - of the mailing
        two = choice(token="token-name", name=" Акция  дня ", dates=["2027-03-01", "2027-03-02"])
        named = await site.send(two, NOW)
        assert [await db.fetchval("SELECT name FROM cbc.runs WHERE id = $1", r["id"]) for r in named["runs"]] == [
            "Акция дня (01.03)", "Акция дня (02.03)"]
        for i, (wrong, why) in enumerate({"акция дня (01.03)": "уже есть", "/x": "начинаться", "12": "числом",
                                          "x" * 51: "длинное"}.items()):
            with pytest.raises(content.ContentError, match=why):
                await site.send(choice(token=f"token-wrong{i}", name=wrong), NOW)
        await site.send(choice(token="token-solo", name="Одна", dates=["2027-03-05"]), NOW)
        solo = await site.send_now("token-solo", NOW)
        assert await db.fetchval("SELECT name FROM cbc.runs WHERE id = $1", solo["now"]["id"]) == "Одна"
        await site.send(choice(token="token-week", name="Неделя", mode="regular", dates=[], days=[4]), NOW)
        week = await site.send_now("token-week", NOW)
        assert await db.fetchval("SELECT name FROM cbc.runs WHERE id = $1", week["now"]["id"]) is None

        # the banks: the texts whole; a picture has an address once Autocash copied it
        await db.execute("INSERT INTO cbc.pics (id, media_type, chat_id, src_msg, author, how, card_chat, card_msg) "
                         "VALUES (1, 'photo', 1, 1, 1, 'content', 1, 1)")
        assert (await site.view())["pics"] == [{"id": 1, "title": "🖼️ Пикча №1", "url": None}]
        name = bank.pic_name(1, await db.fetchval("SELECT created_at FROM cbc.pics"))
        bank.pic_file(name).parent.mkdir(parents=True, exist_ok=True)
        bank.pic_file(name).write_bytes(b"x")
        assert (await site.view())["pics"][0]["url"] == f"/api/content/pic/{name}"
        assert (await site.texts())["texts"] == [{"id": 1, "title": "", "plain": "Из базы", "entities": []}]
        assert await site.emoji() == {"emoji": {}, "sets": []}
        # «Эмодзи добавлены»: said of what was done after the moment the page knows, a set counts once
        assert await site.emoji_state(None) == {"waiting": 0, "done": None, "got": 0, "total": 0}
        await db.execute("INSERT INTO cbc.emoji_asked (document_id, author, done_at, title, got, total) VALUES "
                         "(1, 1, now(), 'Набор', 9, 10), (2, 1, now(), 'Набор', 9, 10), (3, 1, NULL, NULL, NULL, NULL)")
        seen = await site.emoji_state(None)
        assert (seen["waiting"], seen["got"], seen["total"]) == (1, 9, 10) and seen["done"]
        assert (await site.emoji_state(seen["done"]))["done"] is None
        with pytest.raises(content.ContentError):
            await site.emoji_state("вчера")

        ids = [r["id"] for r in made["runs"]]
        assert (await site.cancel([*ids, 999999]))["states"] == {str(ids[0]): "ok", str(ids[1]): "ok",
                                                                 "999999": "missing"}
        assert await db.fetchval("SELECT count(*) FROM cbc.runs WHERE cancel_req IS NOT NULL OR closed") >= 2
    finally:
        await pool.close()


def test_the_form_of_a_schedule() -> None:
    now = NOW
    for body in (choice(dates=["2027-01-15"]), choice(mode="regular", dates=[], days=[0, 4]),
                 choice(mode="regular", dates=["2027-01-15"]), choice(mode="regular", dates=[], days=list(range(7)))):
        form = content.form_of(content.plan(body, now)[0])
        assert form == {k: body[k] for k in ("mode", "days", "dates", "times")}
    C = content.C
    daily = content.form_of(C.Schedule("daily", ("10:00",)))
    assert daily is not None and daily["days"] == list(range(7))
    assert content.words_of(C.Schedule("daily", ("10:00",))) == "каждый день, в 10:00"
    for rule in ({"k": "cycle", "days": 20, "on": [0], "start": "2026-12-24"},
                 {"k": "month", "m": 2, "start": "2026-12-24"},
                 {"k": "hours", "step": 3600, "at": "x"}):
        assert content.form_of(C.Schedule("rule", ("10:00",), rule=rule)) is None


async def test_the_list_and_the_edit(app_factory: AppFactory, config: dict[str, Any], pg_dsn: str,
                                     tmp_path: Path) -> None:
    config["modules"] = {"cb_content": {}}
    app = await started(app_factory(cfg=config, modules=[CBContentModule()]))
    db = app.db.pool
    await db.execute("INSERT INTO accounts (account_id, name, kind, state) VALUES (990001, 'bot', 'bot', 'active') "
                     "ON CONFLICT DO NOTHING")
    await db.execute("INSERT INTO cbc.pics (id, media_type, chat_id, src_msg, author, how, card_chat, card_msg, "
                     "created_at) VALUES (1, 'photo', 1, 1, 1, 'content', 1, 1, now() - interval '1 day')")
    pool = await asyncpg.create_pool(pg_dsn, min_size=1, max_size=2, init=read_only)
    try:
        site = content.ContentData(pool, tmp_path)
        site.set_sending(True)

        async def one(run_id: int) -> dict[str, Any]:
            return next(m for m in (await site.mailings())["mailings"] if m["id"] == run_id)

        async def count() -> int:
            return int(await db.fetchval("SELECT count(*) FROM cbc.runs"))

        made = await site.send(choice(name="Акция", link="t.me/x", target="promo5", pic=1), NOW)
        first = made["runs"][0]["id"]
        m = await one(first)
        assert (m["name"], m["target"], m["link"], m["live"], m["at"]) == (
            "Акция", "promo5", "https://t.me/x", True, "15.01.2027 19:00")
        assert m["pic"]["id"] == 1 and m["form"] == {"mode": "once", "days": [], "dates": ["2027-01-15"],
                                                     "times": ["19:00"]}

        # the text alone: the same mailing, and a repeat of the request is one edit
        base = choice(token="edit-0001", id=first, name="Акция", target="promo5", link="t.me/x", pic=1, text="Новый",
                      keep=["when"])
        assert (await site.edit(base, NOW))["runs"] == [{"id": first, "at": "15.01.2027 19:00"}]
        await site.edit({**base, "text": "Повтор"}, NOW)
        m = await one(first)
        assert m["text"] == "Новый" and m["pic"]["id"] == 1 and await count() == 1

        # the time: a new mailing with the same name in the place of the old one
        moved = await site.edit({**base, "token": "edit-0002", "keep": [], "times": ["20:00"]}, NOW)
        second = moved["runs"][0]["id"]
        m, gone = await one(second), await one(first)
        assert second != first and (m["at"], m["name"]) == ("15.01.2027 20:00", "Акция")
        assert not gone["live"] and gone["state"] == "cancelled" and await count() == 2

        # refused: nothing is changed, the old one goes on
        await site.send(choice(token="token-other", name="Другая"), NOW)
        live = await one(second)
        bads: list[tuple[dict[str, Any], str]] = [
            ({"name": "другая"}, "уже есть"), ({"times": []}, "время"), ({"text": " ", "pic": None}, "Добавьте"),
            ({"dates": ["2026-12-01"]}, "прошла"), ({"pic": 7}, "нет"), ({"id": first}, "завершена"),
            ({"id": 999}, "завершена"), ({"id": "1"}, "Обновите")]
        for i, (bad, why) in enumerate(bads):
            with pytest.raises(content.ContentError, match=why):
                await site.edit({**base, "id": second, "keep": [], "token": f"edit-bad{i}", **bad}, NOW)
        assert await one(second) == live and await count() == 3
        await db.execute("UPDATE cbc.runs SET run_at = $2 WHERE id = $1", second, NOW + timedelta(seconds=30))
        with pytest.raises(content.ContentError, match="уже уходит"):
            await site.edit({**base, "id": second, "token": "edit-near"}, NOW)

        # a regularity of the bot the page cannot show stays when it is not touched, with a new name too
        rule = '{"k": "cycle", "days": 20, "on": [0], "m": 20, "unit": "day", "start": "2026-12-20"}'
        odd = (await site.send(choice(token="token-odd", mode="regular", dates=[], days=[4]), NOW))["runs"][0]["id"]
        await db.execute("UPDATE cbc.runs SET rule = $2::jsonb, pic_src = 'vip' WHERE id = $1", odd, rule)
        m = await one(odd)
        assert m["form"] is None and m["series"] == "vip" and m["words"]
        kept = choice(token="edit-odd1", id=odd, dates=[], times=[], text="Т", name="Редкая", keep=["when", "pic"])
        new = (await site.edit(kept, NOW))["runs"][0]["id"]
        row = await db.fetchrow("SELECT rule::text, pic_src, name FROM cbc.runs WHERE id = $1", new)
        assert new != odd and '"days": 20' in row["rule"] and (row["pic_src"], row["name"]) == ("vip", "Редкая")

        # on a pause: the text, not the time; the pause stays
        await db.execute("UPDATE cbc.runs SET state = 'paused' WHERE id = $1", new)
        assert (await one(new))["paused"]
        await site.edit({**kept, "token": "edit-odd2", "id": new, "text": "На паузе"}, NOW)
        assert (await one(new))["text"] == "На паузе" and (await one(new))["paused"]
        with pytest.raises(content.ContentError, match="паузе"):
            await site.edit({**kept, "token": "edit-odd3", "id": new, "name": "Иная"}, NOW)

        # the number of a deleted picture given again is not the picture of the old mailing
        old = (await site.send(choice(token="token-pic1", dates=["2027-04-01"], pic=1), NOW))["runs"][0]["id"]
        await db.execute("UPDATE cbc.pics SET created_at = now() + interval '1 hour' WHERE id = 1")
        assert (await one(old))["lost"] and (await one(old))["pic"] is None

        # a link of a mailing to the bot comes as a usual link of the text
        bot = await site.send(choice(token="token-bot1", text="Жми Участвовать", dates=["2027-04-02"],
                                     link="t.me/y"), NOW)
        m = await one(bot["runs"][0]["id"])
        assert m["link"] == "" and m["entities"][0]["url"] == "https://t.me/y"
        site.set_sending(False)
        with pytest.raises(content.ContentError, match="выключена"):
            await site.edit({**base, "token": "edit-off1", "id": old}, NOW)
    finally:
        await pool.close()


async def test_the_archive_of_the_mailings(app_factory: AppFactory, config: dict[str, Any], pg_dsn: str,
                                           tmp_path: Path) -> None:
    """D-CBC-24: a mailing outlives its picture in the bank; the version before an edit stays."""
    config["modules"] = {"cb_content": {}}
    app = await started(app_factory(cfg=config, modules=[CBContentModule()]))
    db = app.db.pool
    await db.execute("INSERT INTO accounts (account_id, name, kind, state) VALUES (990001, 'bot', 'bot', 'active') "
                     "ON CONFLICT DO NOTHING")
    made = await db.fetchval("INSERT INTO cbc.pics (id, media_type, chat_id, src_msg, author, how, "
                             "card_chat, card_msg, created_at) VALUES (1, 'photo', 1, 1, 1, 'content', 1, 1, "
                             "now() - interval '1 day') RETURNING created_at")
    source = bank.pic_file(bank.pic_name(1, made))
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"the picture")
    pool = await asyncpg.create_pool(pg_dsn, min_size=1, max_size=2, init=read_only)
    try:
        site = content.ContentData(pool, tmp_path)
        site.set_sending(True)
        number = (await site.send(choice(name="Акция", pic=1), NOW))["runs"][0]["id"]
        await CBC_archive.keep(db, bank.FOLDER)
        home = bank.FOLDER / "mailings" / str(number)
        kept = json.loads((home / "mailing.json").read_text("utf-8"))
        assert (kept["name"], kept["text"], kept["pic"], kept["schedule"]["date"]) == (
            "Акция", "Привет", "pic.jpg", "2027-01-15")

        await db.execute("DELETE FROM cbc.pics")
        source.unlink()
        await db.execute("UPDATE cbc.runs SET plain = 'Новый' WHERE id = $1", number)
        await CBC_archive.keep(db, bank.FOLDER)
        await CBC_archive.keep(db, bank.FOLDER)
        assert (home / "pic.jpg").read_bytes() == b"the picture"
        assert json.loads((home / "mailing.json").read_text("utf-8"))["text"] == "Новый"
        old = list(home.glob("mailing.*.json"))
        assert len(old) == 1 and json.loads(old[0].read_text("utf-8"))["text"] == "Привет"
        shown = (await site.mailings())["mailings"][0]
        assert shown["lost"] and shown["kept"] == f"/api/content/archive/{number}.jpg"
    finally:
        await pool.close()


async def test_the_button_the_matches_and_a_new_picture(app_factory: AppFactory, config: dict[str, Any], pg_dsn: str,
                                                        tmp_path: Path) -> None:
    """D-WEB-12: the name and the colour of the button; «Актуал матч» from the bank; a picture put to the bank."""
    config["modules"] = {"cb_content": {}}
    app = await started(app_factory(cfg=config, modules=[CBContentModule()]))
    db = app.db.pool
    await db.execute("INSERT INTO accounts (account_id, name, kind, state) VALUES (990001, 'bot', 'bot', 'active') "
                     "ON CONFLICT DO NOTHING")
    pool = await asyncpg.create_pool(pg_dsn, min_size=1, max_size=2, init=read_only)
    try:
        site = content.ContentData(pool, tmp_path)
        site.set_sending(True)

        async def row(run_id: int) -> Any:
            return await db.fetchrow("SELECT *, edit_req::text AS asked FROM cbc.runs WHERE id = $1", run_id)

        base = choice(target="promo5", link="t.me/x", label="  Забрать   приз ", color="danger")
        first = (await site.send(base, NOW))["runs"][0]["id"]
        kept = await row(first)
        assert (kept["button_text"], kept["button_color"]) == ("Забрать приз", "danger")
        shown = (await site.mailings())["mailings"][0]
        assert (shown["label"], shown["color"]) == ("Забрать приз", "danger")
        for i, (bad, why) in enumerate([({"label": "x" * 41}, "длиннее"), ({"color": "pink"}, "цвета"),
                                        ({"series": "NONE"}, "серии")]):
            with pytest.raises(content.ContentError, match=why):
                await site.send({**base, **bad, "token": f"token-bad{i}"}, NOW)
        # an edit in the bot says nothing about the button: it stays; one on the site changes it
        tgt = await C.target(db, "promo5")
        assert tgt is not None
        assert await C.change(db, first, author=1, bot_id=1, composed=C.compose(tgt, "Из бота", [], "https://t.me/x"),
                              pic=None, pic_id=None, pic_src=None)
        assert json.loads((await row(first))["asked"])["button_text"] == "Забрать приз"
        await site.edit({**base, "id": first, "token": "edit-label", "keep": ["when"], "name": "", "label": "",
                         "color": "primary"}, NOW)
        shown = (await site.mailings())["mailings"][0]
        assert (shown["label"], shown["color"]) == ("Участвовать", "primary")

        # «Актуал матч»: the days that are ready; the mailing keeps the series
        today = datetime.now(content.MSK).date()
        for i, day in enumerate((today, today + timedelta(days=1)), start=1):
            await db.execute("INSERT INTO cbc.pics (id, media_type, chat_id, src_msg, author, how, card_chat, "
                             "card_msg) VALUES ($1, 'photo', 1, 1, 1, 'design', 1, 7)", i)
            await db.execute("INSERT INTO cbc.design_files (name, file_name, series, posted_at, pic_id, actual) "
                             "VALUES ($1, $1, 'RUCASH', now(), $2, $3)", f"m{i}.png", i, day)
        view = await site.view()
        assert [(m["series"], [d["date"] for d in m["days"]]) for m in view["matches"]] == [
            ("RUCASH", [today.isoformat(), (today + timedelta(days=1)).isoformat()]), ("VIP", [])]
        assert view["pics"] == []  # they are not single pictures of the bank
        made = await site.send(choice(token="token-match", text="", series="RUCASH"), NOW)
        assert (await row(made["runs"][0]["id"]))["pic_src"] == "RUCASH"
        with pytest.raises(content.ContentError, match="ещё нет"):  # «now» on a day with no picture
            await site.send_now("token-match", datetime(2027, 1, 10, 10, 0, tzinfo=UTC))

        # a picture of the page: the file waits for its card, then it is in the bank
        out = io.BytesIO()
        Image.new("RGB", (300, 200), "red").save(out, "PNG")
        new = await site.add_pic(out.getvalue(), " Новая  пикча ")
        name = new["url"].rsplit("/", 1)[1]
        assert new["title"] == "Новая пикча" and bank.find_pic(name) == bank.upload_file(name)
        with Image.open(bank.find_pic(name)) as im:
            assert (im.format, im.size) == ("JPEG", (300, 200))
        assert await site.pic_state(name) == {"state": "wait"} and (await site.view())["pics"] == []
        await db.execute("UPDATE cbc.pics SET card_chat = 1, card_msg = 5 WHERE id = $1", new["id"])
        assert await site.pic_state(name) == {"state": "ready"}
        assert (await site.view())["pics"] == [new]
        await db.execute("DELETE FROM cbc.pics WHERE id = $1", new["id"])
        assert await site.pic_state(name) == {"state": "failed"}
        thin = io.BytesIO()
        Image.new("RGB", (2100, 100)).save(thin, "PNG")
        for wrong in (b"not a picture", thin.getvalue()):
            with pytest.raises(content.ContentError, match="не прочитана"):
                await site.add_pic(wrong, "x")
    finally:
        await pool.close()

async def test_addresses_and_texts(app_factory: AppFactory, config: dict[str, Any], pg_dsn: str,
                                   tmp_path: Path) -> None:
    """D-WEB-14: an address is only written down by the site, while the switch is on; a text goes to the bank once."""
    config["modules"] = {"cb_content": {}}
    app = await started(app_factory(cfg=config, modules=[CBContentModule()]))
    db = app.db.pool
    pool = await asyncpg.create_pool(pg_dsn, min_size=1, max_size=2, init=read_only)
    link = "https://t.me/+SecretHashOfIt"
    try:
        site = content.ContentData(pool, tmp_path)
        view = await site.view()
        assert view["adding"] == {"on": False, "why": content.ADDING_OFF}
        seeded = {t["code"]: t for t in view["targets"]}
        assert (seeded["rucash_bot"]["address"], seeded["rucash_bot"]["button"]) == ("@mbkassa_rucash_bot", False)
        assert seeded["promo5"]["button"] and seeded["promo5"]["ready"]
        count = "SELECT count(*) FROM cbc.content_targets"
        for refused in (site.add_target({"address": "@some_name"}), site.target_invite("promo5", {"link": link}),
                        site.target_retry("promo5")):
            with pytest.raises(content.ContentError, match="выключено"):
                await refused
        assert await db.fetchval(count) == 3

        # the row of the switch alone: CBC of this Autocash does not see it yet and moves nothing
        await db.execute("UPDATE switches SET is_on = true WHERE name = 'cbcaddr'")
        assert (await site.view())["adding"]["on"]
        made = await site.add_target({"address": " t.me/some_name "})
        assert (made["title"], made["ready"], made["site"]) == ("@some_name", False, True)
        assert (await site.add_target({"address": "@Some_Name"}))["code"] == made["code"]
        assert (await site.add_target({"address": "@mbkassa_rucash_bot"}))["status"] == "ok"  # there already
        secret = await site.add_target({"address": link})
        assert "SecretHash" not in json.dumps([secret, await site.view()])
        with pytest.raises(content.ContentError, match="не адрес"):
            await site.add_target({"address": "просто слова"})
        with pytest.raises(content.ContentError, match="уже нет"):
            await site.target_state("src999")
        await db.execute("UPDATE cbc.content_targets SET status = 'invite' WHERE code = $1", made["code"])
        with pytest.raises(content.ContentError, match="пригласительная"):
            await site.target_invite(made["code"], {"link": "12345678"})
        await site.target_invite(made["code"], {"link": link})
        assert await db.fetchval("SELECT invite FROM cbc.content_targets WHERE code = $1", made["code"]) == link
        await db.execute("UPDATE cbc.content_targets SET status = 'failed', error = 'x' WHERE code = $1", made["code"])
        assert (await site.target_retry(made["code"]))["error"] is None
        # nothing may be sent to an address that is not ready
        site.set_sending(True)
        with pytest.raises(content.ContentError, match="куда отправить"):
            await site.send(choice(target=made["code"]), NOW)

        # a group: no button, the link goes on the word of the text
        await db.execute("UPDATE cbc.content_targets SET status = 'ok', what = 'группа', chat_ref = '-1001', "
                         "tg_id = -1001 WHERE code = $1", made["code"])
        await db.execute("INSERT INTO accounts (account_id, name, kind, state) VALUES (990001, 'bot', 'bot', 'active') "
                         "ON CONFLICT DO NOTHING")
        shown = await site.target_state(made["code"])
        assert (shown["button"], shown["group"], shown["address"]) == (False, True, "-1001")
        with pytest.raises(content.ContentError, match="нет места"):
            await site.send(choice(target=made["code"], link="t.me/x"), NOW)
        sent = await site.send(choice(target=made["code"], link="t.me/x", text="Участвовать"), NOW)
        assert await db.fetchval("SELECT button_url IS NULL AND link IS NOT NULL FROM cbc.runs WHERE id = $1",
                                 sent["runs"][0]["id"])

        # a text: the emoji stay, the links are of the mailing, a repeat of the press adds nothing
        emoji = {"_": "MessageEntityCustomEmoji", "offset": 0, "length": 2, "document_id": "5368324170671202286"}
        body = {"token": "text-0001", "title": " Новый  год ", "text": "🎁 жми https://t.me/x, сейчас",
                "entities": [emoji]}
        text = await site.add_text(body)
        assert await site.add_text(body) == text and await db.fetchval("SELECT count(*) FROM cbc.texts") == 1
        assert (text["title"], text["plain"]) == ("Новый год", "🎁 жми nullink, сейчас")
        assert text["entities"][0]["document_id"] == "5368324170671202286"
        assert (await site.texts())["texts"] == [text]
        row = await db.fetchrow("SELECT author, chat_id, title FROM cbc.texts")
        assert tuple(row) == (content.AUTHOR, 0, "Новый год")
        wrong: list[dict[str, Any]] = [{"text": " "}, {"text": "x" * 4097}, {"token": "x"}]
        for bad in wrong:
            with pytest.raises(content.ContentError):
                await site.add_text({"token": "text-0002", "text": "x", "entities": [], **bad})

        # Autocash is not restarted yet: the page works, the button says why
        await db.execute("DELETE FROM switches WHERE name = 'cbcaddr'")
        assert (await site.view())["adding"] == {"on": False, "why": content.OLD}
        await db.execute("CREATE TABLE cbc.old AS TABLE cbc.content_targets")
        for column in ("username", "named_at", "site", "invite", "joiner", "attempt", "step_at", "next_at", "error",
                       "need"):
            await db.execute(f"ALTER TABLE cbc.content_targets DROP COLUMN {column}")
        assert len((await site.view())["targets"]) == 5
    finally:
        await pool.close()


def test_the_links_written_as_they_are() -> None:
    def cut(text: str) -> list[str]:
        raw = text.encode("utf-16-le")
        return [raw[e["offset"] * 2:(e["offset"] + e["length"]) * 2].decode("utf-16-le")
                for e in content.bare_links(text, [])]

    assert cut("🎁 https://a.ru/x?y=1, t.me/abc. и (www.b.ru)") == ["https://a.ru/x?y=1", "t.me/abc", "www.b.ru"]
    assert cut("@name, 12.30, a.b") == []
    named = [{"_": C.TEXT_URL, "offset": 0, "length": 14, "url": "https://b.ru"}]
    assert content.bare_links("https://a.ru/x", named) == named
