"""CBC Bank (D-CBC-23) on the fake Telegram and a real PostgreSQL: the pictures, the texts and the custom emoji go to
the folder; a number given again gets its own file; the sets of the accounts - only with the switch."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from autocash.core.config.loader import bare_group_id
from autocash.core.telegram.api import CustomEmoji, EmojiSet
from autocash.modules.combinator.CBC import CBC_bank as bank
from autocash.modules.combinator.CBC import CBC_contract as C
from autocash.modules.combinator.CBC.CBC_module import CBContentModule
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for

DB = -1001000000088
BIG = 5368324170671202286


def image(color: str, kind: str = "JPEG", side: int = 200) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (side, side), color).save(out, kind)
    return out.getvalue()


@pytest.fixture
def folder(tmp_path: Path, app_factory: AppFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(bank, "PAUSE_S", 0.0)
    monkeypatch.setattr(bank, "EVERY_S", 3600.0)  # the steps are run by the tests
    return tmp_path / "CBC Bank"


async def test_the_bank_is_a_copy_of_the_base(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                              folder: Path) -> None:
    config["modules"] = {"cbc": {"config": {}}}
    fake.add_chat(DB, "supergroup", "CBC DB", members=(ACCOUNT,))
    module = CBContentModule()
    app = await started(app_factory(cfg=config, modules=[module]))
    db = app.db.pool
    one = bank.Bank(module.svc)

    # a picture; another format becomes a JPG
    fake.files["a.png"] = image("red", "PNG")
    card = fake.post(DB, ACCOUNT, "", media_type="photo", file_name="a.png").id_for(ACCOUNT)
    add = ("INSERT INTO cbc.pics (id, media_type, chat_id, src_msg, author, how, card_chat, card_msg, created_at) "
           "VALUES (1, 'photo', 1, 1, 1, 'content', $1, $2, $3::text::timestamptz)")
    await db.execute(add, DB, card, "2026-12-01 10:00+00")
    await one.pics()
    first = [p.name for p in (folder / "pics").iterdir()]
    assert len(first) == 1 and first[0].startswith("1-") and first[0].endswith(".jpg")
    with Image.open(folder / "pics" / first[0]) as im:
        assert im.format == "JPEG"
    # deleted, its number is given to another picture: another file, the old one is gone
    await db.execute("DELETE FROM cbc.pics")
    await db.execute(add, DB, card, "2026-12-02 10:00+00")
    await one.pics()
    second = [p.name for p in (folder / "pics").iterdir()]
    assert len(second) == 1 and second != first
    # a card with no file: a line in the log, asked for again later, no rubbish in the folder
    await db.execute("UPDATE cbc.pics SET card_msg = 999, created_at = now()")
    await one.pics()
    assert list((folder / "pics").iterdir()) == []

    # a text and its custom emoji: the number is a string, the picture a WEBP; Telegram is asked one time
    fake.emoji[BIG] = CustomEmoji(BIG, "🔥", False, image("blue", "PNG", 512))
    ents = [{"_": "MessageEntityCustomEmoji", "offset": 0, "length": 2, "document_id": BIG},
            {"_": "MessageEntityCustomEmoji", "offset": 2, "length": 2, "document_id": 77}]
    await db.execute("INSERT INTO cbc.texts (id, plain, entities, links, words, chat_id, src_msg, author, how) "
                     "VALUES (5, '🔥🎁', $1::jsonb, 0, 0, 1, 1, 1, 'content')", json.dumps(ents))
    await one.texts()
    await one.texts()
    kept = json.loads((folder / "texts" / "5.json").read_text("utf-8"))
    assert kept["plain"] == "🔥🎁" and kept["entities"][0]["document_id"] == str(BIG)
    assert bank.emoji_index()["emoji"] == {str(BIG): {"n": 1, "alt": "🔥", "mono": False}}
    with Image.open(bank.emoji_file(str(BIG))) as im:
        assert im.format == "WEBP" and im.size == (128, 128)
    assert fake.emoji_reads == [[BIG, 77]]  # 77 is not in Telegram: not asked for at every look
    await db.execute("DELETE FROM cbc.texts")
    await one.texts()
    assert list((folder / "texts").iterdir()) == [] and bank.emoji_file(str(BIG)).exists()

    # the sets: nothing until the switch is on
    many = list(range(100, 125))
    for i in many:
        fake.emoji[i] = CustomEmoji(i, "🎁", i == 100, image("green", "WEBP", 100))
    fake.emoji_sets[9] = (EmojiSet(9, 1, 11, "Подарки"), many)
    await one.sets()
    assert bank.emoji_index()["sets"] == []
    await app.switches.set(bank.SWITCH, True, 1)
    await one.sets()
    index = bank.emoji_index()
    assert [(s["title"], len(s["emoji"])) for s in index["sets"]] == [("Подарки", 25)]
    assert len(index["emoji"]) == 26 and index["emoji"]["100"]["mono"]
    assert sorted(e["n"] for e in index["emoji"].values()) == list(range(1, 27))
    assert max(len(x) for x in fake.emoji_reads) <= bank.BATCH


async def test_an_emoji_sent_brings_its_whole_set(app_factory: AppFactory, fake: FakeTelegram,
                                                  config: dict[str, Any], folder: Path) -> None:
    config["modules"] = {"cbc": {"config": {}}}
    module = CBContentModule()
    app = await started(app_factory(cfg=config, modules=[module]))
    pool, one = app.db.pool, bank.Bank(module.svc)
    many = list(range(200, 212))
    for i in many[:-1]:  # the last one has no picture in Telegram
        fake.emoji[i] = CustomEmoji(i, "🎁", False, image("green", "WEBP", 100))
    fake.emoji_other_sets[7] = (EmojiSet(7, 1, 1, "Подарки"), many)  # no account has it, /cbc emoji is off
    assert await C.add_emoji(pool, [200, 201, 999], 5) == 3
    assert await C.add_emoji(pool, [200], 5) == 0 and (await C.emoji_asked(pool)).waiting == 3
    await one.asked()
    index = bank.emoji_index()
    assert [(s["title"], len(s["emoji"])) for s in index["asked"]] == [("Подарки", 12)] and len(index["emoji"]) == 11
    done = await C.emoji_asked(pool)
    assert (done.waiting, done.got, done.total) == (0, 11, 13) and done.done_at is not None  # 999 has no set
    assert await C.add_emoji(pool, [999], 5) == 1  # one that failed may be asked for again
    # the sets of the accounts are read: those that were asked for stay
    await app.switches.set(bank.SWITCH, True, 1)
    await one.sets()
    assert len(bank.emoji_index()["asked"]) == 1


async def test_a_picture_of_the_site_gets_its_card(app_factory: AppFactory, fake: FakeTelegram,
                                                   config: dict[str, Any], folder: Path) -> None:
    """D-CBC-25: the file goes to cbcdb as a photo with its note; then it is a file of the bank."""
    config["modules"] = {"cbc": {"config": {}}}
    fake.add_chat(DB, "supergroup", "CBC DB", members=(ACCOUNT,))
    module = CBContentModule()
    app = await started(app_factory(cfg=config, modules=[module]))
    pool = app.db.pool
    assert app.store is not None
    app.store.directory.set_group(bare_group_id(DB), "cbcdb")
    async with pool.acquire() as con, con.transaction():
        number, made = await C.add_upload(con, author=5, title="С сайта")
    name = bank.pic_name(number, made)
    bank.save_upload(name, image("red"))
    lost, _ = await C.add_upload(pool, author=5, title="Без файла")

    async def cards() -> bool:
        await module._cards()
        return bool(await pool.fetchval("SELECT card_msg IS NOT NULL FROM cbc.pics WHERE id = $1", number))

    await wait_for(cards, what="the card")
    # a card that failed for good: the picture is not in the base, the site says so
    key = f"cbc:card:pic:{lost}:%"
    await wait_for(lambda: pool.fetchval("SELECT 1 FROM outbound_tasks WHERE dedup_key LIKE $1", key), what="the task")
    await pool.execute("UPDATE outbound_tasks SET status = 'failed', finished_at = now() WHERE dedup_key LIKE $1", key)
    await module._cards()
    assert await pool.fetchval("SELECT count(*) FROM cbc.pics WHERE id = $1", lost) == 0
    texts = [m.text for m in fake.chats[DB].messages]
    assert any("«С сайта»" in x and "сайт, Content" in x for x in texts)
    one = bank.Bank(module.svc)
    await one.pics()
    assert bank.pic_file(name).exists() and not bank.upload_file(name).exists()
