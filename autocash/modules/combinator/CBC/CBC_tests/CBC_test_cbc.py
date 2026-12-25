"""CBC: /cbc end to end on the fake Telegram and a real PostgreSQL (CBC_readme.md, D-CBC-1..12)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from autocash.core.app import App
from autocash.core.config.loader import bare_group_id
from autocash.modules.combinator.CBC import CBC_module
from autocash.modules.combinator.CBC.CBC_module import CBContentModule
from autocash.modules.combinator.CBC.CBC_text import units
from tests.conftest import ACCOUNT, KASSA2, LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import sent_by, started, wait_for

ADMIN = 8001
PLAYER = 9401
BOT = 5101
GROUP = -1001000000077  # the group with the role cbc
DB = -1001000000088  # the group with the role cbcdb (D-CBC-12)
CHANNEL = -1002435298902
LINK = "https://t.me/c/2435298902/{}"
TEMPLATE = "🔥 Новая раздача! Жми ссылка и забирай"


@pytest.fixture
def cfg(config: dict[str, Any]) -> dict[str, Any]:
    config["modules"] = {"cbc": {"config": {"next_wait_s": 3, "intake": True}}}
    config["users"] = {ADMIN: ["admin"]}
    config["sources"] = [*config["sources"], {"chat_id": CHANNEL, "name": "content", "policy": "ignore"}]
    return config


async def cbc_app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any], *, db: bool = False,
                  accounts: tuple[int, ...] = (ACCOUNT,)) -> App:
    fake.add_chat(BOT, "private", "mbkassa bot", members=(ACCOUNT,))
    fake.add_chat(GROUP, "supergroup", "CBC work", members=(ACCOUNT,))
    fake.add_chat(CHANNEL, "channel", "content", members=(ACCOUNT,))
    if db:
        fake.add_chat(DB, "supergroup", "CBC DB", members=(ACCOUNT,))
        fake.chats[DB].admins.add(ACCOUNT)
    fake.usernames["mbkassa_rucash_bot"] = BOT
    fake.usernames["mbkassarucash"] = CHANNEL  # the channel is configured by its @username (D-CBC-7)
    app = await started(app_factory(cfg=cfg, modules=[CBContentModule()], accounts=accounts))
    app.store.directory.set_group(bare_group_id(GROUP), "cbc")
    if db:
        app.store.directory.set_group(bare_group_id(DB), "cbcdb")
    return app


def yes(fake: FakeTelegram, who: int = ADMIN, word: str = "да") -> None:
    """The answer to «публикуем без изображения?» (D-CBC-12)."""
    fake.post(GROUP, who, word)


def questions(fake: FakeTelegram) -> list[Any]:
    """The questions «Отправляем?» (of a watcher: «Следим…») that wait for their answers; a decided one is edited
    and no longer matches."""
    return [m for m in fake.chats[GROUP].messages if m.sender_id == ACCOUNT and not m.deleted
            and ("❓ Отправляем?" in m.text or "❓ Следим" in m.text)]


def question(fake: FakeTelegram) -> Any:
    found = questions(fake)
    return found[-1] if found else None


async def approve(fake: FakeTelegram, who: int = ADMIN, word: str = "да") -> None:
    """The answer to «Отправляем?» (D-CBC-16): a reply to the question."""
    await wait_for(lambda: question(fake) is not None, what="the question")
    fake.post(GROUP, who, word, reply_to=question(fake).id_for(ACCOUNT))


def at(text: str, part: str) -> tuple[int, int]:
    return units(text[:text.index(part)]), units(part)


def template_entities() -> list[dict[str, Any]]:
    (o1, l1), (o2, l2) = at(TEMPLATE, "🔥"), at(TEMPLATE, "ссылка")
    return [{"_": "MessageEntityCustomEmoji", "offset": o1, "length": l1, "document_id": 5368324170671202286},
            {"_": "MessageEntityTextUrl", "offset": o2, "length": l2, "url": "https://t.me/post404"}]


def reports(fake: FakeTelegram) -> list[str]:
    """Every text of the reports: as sent, then as edited."""
    return [t for _, t in sent_by(fake, GROUP) if t.startswith("CBC")] + [
        e[3] for e in fake.edits if e[1] == GROUP]


def when(delta: timedelta = timedelta(0)) -> str:
    return (datetime.now(ZoneInfo("Europe/Moscow")) + delta).strftime("%d.%m %H:%M")


async def add_template(fake: FakeTelegram) -> None:
    fake.post(GROUP, ADMIN, "/cbc addtext")
    fake.post(GROUP, ADMIN, TEMPLATE, entities=template_entities())  # at once: before the command is handled
    await wait_for(lambda: any("✅ шаблон №1 сохранён, ссылок → nullink: 1" in t for t in reports(fake)),
                   what="the template saved")


async def test_a_template_then_a_post_goes_to_the_bot_with_its_link_and_the_command(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await cbc_app(app_factory, fake, cfg, db=True)
    await add_template(fake)
    [tpl] = await app.db.pool.fetch("SELECT * FROM cbc.texts")
    assert tpl["plain"] == TEMPLATE and '"url": "nullink"' in tpl["entities"] and tpl["links"] == 1
    fake.post(GROUP, ADMIN, "/cbc addpic")
    photo = fake.post(GROUP, ADMIN, "", media_type="photo")
    await wait_for(lambda: any("✅ изображение №1 сохранено" in t for t in reports(fake)), what="the picture")
    [pic] = await app.db.pool.fetch("SELECT * FROM cbc.pics")
    card = next(m for m in fake.chats[DB].messages if m.media_from == (GROUP, photo.id_for(ACCOUNT)))
    assert pic["card_chat"] == DB and pic["card_msg"] == card.id_for(ACCOUNT)
    post = fake.post(CHANNEL, None, "Пост канала", media_type="photo")
    await wait_for(lambda: True, timeout=0.1)
    command = fake.post(GROUP, ADMIN, f"/cbc {when()} 1 1")
    copy = fake.post(GROUP, ADMIN, "Пост канала", forwarded=True, media_type="photo", fwd_chat_id=CHANNEL,
                     fwd_msg_id=post.id_for(ACCOUNT))
    await approve(fake)  # the preview and «Отправляем?» come first (D-CBC-16)
    await wait_for(lambda: len(fake.chats[BOT].messages) == 2, what="the post and the command in the bot dialog")
    sent, mailing = fake.chats[BOT].messages
    link = LINK.format(post.id_for(ACCOUNT))
    preview = next(m for m in fake.chats[GROUP].messages if m.sender_id == ACCOUNT and m.text == TEMPLATE)
    assert preview.media_from == sent.media_from and preview.entities == sent.entities  # as the bot gets it
    await wait_for(lambda: preview.deleted, what="the preview deleted after «да»")
    # The picture is picture №1: its card in cbcdb (D-CBC-12), not the picture of the post.
    assert sent.text == TEMPLATE and sent.media_type == "photo" and sent.media_from == (DB, card.id_for(ACCOUNT))
    assert copy.media_type == "photo"
    assert sent.entities is not None
    emoji, url = sent.entities
    assert emoji["document_id"] == 5368324170671202286 and url["url"] == link  # custom emoji kept, the link set
    assert mailing.text == "/mailing" and mailing.reply_to == sent.id_for(ACCOUNT)
    await wait_for(lambda: any("✅ отправлено в @mbkassa_rucash_bot" in t for t in reports(fake)), what="the report")
    report = next(m for m in fake.chats[GROUP].messages if m.sender_id == ACCOUNT and "#" in m.text)  # the first
    assert report.reply_to == command.id_for(ACCOUNT) and link in report.text and not report.deleted
    [run] = await app.db.pool.fetch("SELECT * FROM cbc.runs WHERE kind = 'post'")
    assert (run["state"], run["post_msg"], run["link"], run["target"], run["closed"]) == (
        "done", post.id_for(ACCOUNT), link, BOT, True)
    # The channel and the cbc group stay out of the data of the core: only the two commands are there.
    rows = await app.db.pool.fetch("SELECT chat_id, text FROM messages WHERE chat_id = ANY($1)", [CHANNEL, GROUP])
    assert sorted(r["text"].split()[1] for r in rows) == sorted(["addtext", "addpic", when().split()[0]])


async def test_a_hidden_forward_is_found_by_its_text_and_waits_for_its_time(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await cbc_app(app_factory, fake, cfg)
    await add_template(fake)
    fake.post(CHANNEL, None, "другой пост")
    post = fake.post(CHANNEL, None, "Пост со скрытым источником")
    await wait_for(lambda: True, timeout=0.1)
    fake.post(GROUP, ADMIN, f"/cbc {when(timedelta(days=1))} 1")
    await wait_for(lambda: any("❓ публикуем без изображения? да / нет" in t for t in reports(fake)), what="asked")
    yes(fake, word="Да!")
    fake.post(GROUP, ADMIN, "Пост со скрытым источником", forwarded=True)  # no header: the sender hid it
    await approve(fake)
    await wait_for(lambda: any("⏳ запланировано на" in t for t in reports(fake)), what="the run scheduled")
    task = await app.db.pool.fetchrow("SELECT not_before, text, media_chat_id FROM outbound_tasks "
                                      "WHERE rule = 'cbc.post'")
    assert task["not_before"] > datetime.now(UTC) + timedelta(hours=23) and task["media_chat_id"] is None
    assert task["text"] == TEMPLATE
    [run] = await app.db.pool.fetch("SELECT * FROM cbc.runs WHERE kind = 'post'")
    assert run["post_msg"] == post.id_for(ACCOUNT) and run["state"] == "queued"
    assert fake.chats[BOT].messages == []


async def test_mistakes_rights_and_the_wrong_group(app_factory: AppFactory, fake: FakeTelegram,
                                                  cfg: dict[str, Any]) -> None:
    app = await cbc_app(app_factory, fake, cfg)
    fake.post(GROUP, ADMIN, "/cbc 25.11")
    fake.post(GROUP, ADMIN, f"/cbc {when()} 9")
    await wait_for(lambda: len(reports(fake)) == 2, what="two answers")
    assert reports(fake)[0].startswith("CBC: формат") and reports(fake)[1] == "CBC: шаблона №9 нет"
    fake.post(KASSA2, ADMIN, "/cbc addtext")  # a group without the role cbc
    await wait_for(lambda: any("только в группе с ролью cbc" in t for _, t in sent_by(fake, KASSA2)),
                   what="the wrong group")
    fake.post(GROUP, PLAYER, "/cbc addtext")  # not staff: nothing in the chat, the refusal goes to logs
    await wait_for(lambda: any("команда: /cbc" in t for _, t in sent_by(fake, LOGS)), what="the refusal in logs")
    await add_template(fake)
    other = -1002000000999
    fake.post(GROUP, ADMIN, f"/cbc {when()} 1")
    yes(fake)
    fake.post(GROUP, ADMIN, "чужой пост", forwarded=True, fwd_chat_id=other, fwd_msg_id=5)
    await wait_for(lambda: any("❌ пост переслан не из канала @mbkassarucash" in t for t in reports(fake)),
                   what="a post of another channel")
    fake.post(GROUP, ADMIN, f"/cbc {when()} 1 7")
    await wait_for(lambda: any("CBC: изображения №7 нет" in t for t in reports(fake)), what="no such picture")
    fake.post(GROUP, ADMIN, f"/cbc {when()} 1")
    yes(fake, word="нет")
    await wait_for(lambda: any("отменено: без изображения не публикуем" in t for t in reports(fake)), what="no")
    fake.post(GROUP, ADMIN, f"/cbc {when()} 1")
    yes(fake)  # nothing forwarded: the wait ends
    await wait_for(lambda: any("не пришло: пересланный пост" in t for t in reports(fake)), timeout=20,
                   what="the wait ended")
    await app.idle()
    assert fake.chats[BOT].messages == []


async def test_a_person_at_a_pool_account_works_by_hand(app_factory: AppFactory, fake: FakeTelegram,
                                                         cfg: dict[str, Any]) -> None:
    """D-CBC-8: what a person types at the pool account itself is taken (origin human), as RM does; the
    messages of CBC itself (its reports, origin system) are never a template or a post."""
    cfg["users"] = {ADMIN: ["admin"], ACCOUNT: ["dev"]}
    app = await cbc_app(app_factory, fake, cfg)
    fake.post(GROUP, ACCOUNT, "/cbc addtext")
    await wait_for(lambda: any("⏳ жду сообщение" in t for t in reports(fake)), what="the wait report")
    await wait_for(lambda: True, timeout=0.3)  # the report is in the group before the template
    fake.post(GROUP, ACCOUNT, TEMPLATE, entities=template_entities())
    await wait_for(lambda: any("✅ шаблон №1 сохранён" in t for t in reports(fake)), what="the template saved")
    [tpl] = await app.db.pool.fetch("SELECT plain, author FROM cbc.texts")
    assert (tpl["plain"], tpl["author"]) == (TEMPLATE, ACCOUNT)
    post = fake.post(CHANNEL, None, "Пост канала", media_type="photo")
    await wait_for(lambda: True, timeout=0.1)
    fake.post(GROUP, ACCOUNT, f"/cbc {when()} 1")
    yes(fake, ACCOUNT)
    fake.post(GROUP, ACCOUNT, "Пост канала", forwarded=True, media_type="photo", fwd_chat_id=CHANNEL,
              fwd_msg_id=post.id_for(ACCOUNT))
    await approve(fake, ACCOUNT)
    await wait_for(lambda: len(fake.chats[BOT].messages) == 2, what="the post and the command in the bot dialog")
    assert fake.chats[BOT].messages[0].text == TEMPLATE and fake.chats[BOT].messages[1].text == "/mailing"
    assert await app.db.pool.fetchval("SELECT count(*) FROM cbc.inbox WHERE plain LIKE 'CBC%'") == 0


def answer(fake: FakeTelegram, start: str) -> Any:
    """The last message of the pool in the group that starts with `start`."""
    found = [m for m in fake.chats[GROUP].messages if m.sender_id == ACCOUNT and m.text.startswith(start)]
    return found[-1] if found else None


async def add_numbered(fake: FakeTelegram, text: str, number: int) -> None:
    fake.post(GROUP, ADMIN, "/cbc addtext")
    fake.post(GROUP, ADMIN, text, entities=template_entities() if text == TEMPLATE else None)
    await wait_for(lambda: any(f"✅ шаблон №{number} сохранён" in t for t in reports(fake)),
                   what=f"template {number} saved")


async def test_templates_are_listed_shown_deleted_and_their_number_is_used_again(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await cbc_app(app_factory, fake, cfg)
    fake.post(GROUP, ADMIN, "/cbc help")
    await wait_for(lambda: answer(fake, "CBC команды:") is not None, what="the help")
    await add_numbered(fake, TEMPLATE, 1)
    await add_numbered(fake, "Второй шаблон nullink\nи ещё строка", 2)
    fake.post(GROUP, ADMIN, "/cbc text list")
    await wait_for(lambda: answer(fake, "CBC шаблоны:") is not None, what="the list")
    listed = answer(fake, "CBC шаблоны:")
    assert listed.text == f'CBC шаблоны:\n1. "{TEMPLATE}" /cbc text 1\n' \
                          f'2. "Второй шаблон nullink..." /cbc text 2'
    assert [e["_"] for e in listed.entities] == ["MessageEntityCode", "MessageEntityCode"]
    fake.post(GROUP, ADMIN, "/cbc text 1")
    await wait_for(lambda: answer(fake, "CBC шаблон №1:") is not None, what="the whole template")
    whole = answer(fake, "CBC шаблон №1:")
    assert whole.text == f"CBC шаблон №1:\n{TEMPLATE}"
    emoji, url = whole.entities
    assert emoji["document_id"] == 5368324170671202286 and url["url"] == "http://nullink"  # shown, D-CBC-12
    fake.post(GROUP, ADMIN, "/cbc deltext 1")
    await wait_for(lambda: answer(fake, "CBC ✅ шаблон №1 удалён") is not None, what="deleted")
    assert await app.db.pool.fetchval("SELECT text_id FROM cbc.texts_deleted") == 1
    assert any("Шаблон №1 удалён" in t for _, t in sent_by(fake, LOGS))
    await add_numbered(fake, "Новый первый nullink", 1)  # the free number 1 is used again
    await add_numbered(fake, "Третий nullink", 3)
    assert [r["id"] for r in await app.db.pool.fetch("SELECT id FROM cbc.texts ORDER BY id")] == [1, 2, 3]


async def test_the_queue_is_listed_and_a_run_is_taken_out(app_factory: AppFactory, fake: FakeTelegram,
                                                           cfg: dict[str, Any]) -> None:
    cfg["modules"]["cbc"]["config"]["next_wait_s"] = 30
    app = await cbc_app(app_factory, fake, cfg)
    await add_template(fake)
    fake.post(GROUP, ADMIN, "/cbc list")
    await wait_for(lambda: answer(fake, "CBC: очередь пуста") is not None, what="an empty queue")
    post = fake.post(CHANNEL, None, "Пост канала")
    await wait_for(lambda: True, timeout=0.1)
    fake.post(GROUP, ADMIN, f"/cbc {when(timedelta(days=1))} 1")
    yes(fake)
    fake.post(GROUP, ADMIN, "Пост канала", forwarded=True, fwd_chat_id=CHANNEL, fwd_msg_id=post.id_for(ACCOUNT))
    await approve(fake)
    await wait_for(lambda: any("⏳ запланировано" in t for t in reports(fake)), what="queued")
    fake.post(GROUP, ADMIN, f"/cbc {when(timedelta(days=2))} 1")  # waits for its post
    await wait_for(lambda: app.db.pool.fetchval("SELECT count(*) = 1 FROM cbc.runs WHERE state = 'ask'"),
                   what="asked again")
    yes(fake)
    await wait_for(lambda: any("жду пересланный пост" in t for t in reports(fake)), what="waiting")
    queued, waiting = (r["id"] for r in await app.db.pool.fetch(
        "SELECT id FROM cbc.runs WHERE kind = 'post' ORDER BY id"))
    fake.post(GROUP, ADMIN, "/cbc list")
    await wait_for(lambda: answer(fake, "CBC очередь:") is not None, what="the queue")
    queue = answer(fake, "CBC очередь:")
    lines = queue.text.split("\n")[1:]
    assert lines[0].startswith(f"#{queued} ") and lines[0].endswith(f"⏳ запланировано /cbc del {queued}")
    assert lines[1].endswith(f"⏳ жду пост /cbc del {waiting}") and len(queue.entities) == 2
    fake.post(GROUP, ADMIN, f"/cbc del {queued}")
    fake.post(GROUP, ADMIN, f"/cbc del {waiting}")
    await wait_for(lambda: answer(fake, f"CBC ✅ #{waiting} снят") is not None, what="both taken out")
    assert answer(fake, f"CBC ✅ #{queued} снят") is not None
    task = await app.db.pool.fetchrow("SELECT status, reason_code FROM outbound_tasks WHERE rule = 'cbc.post'")
    assert (task["status"], task["reason_code"]) == ("cancelled", "CANCELLED_BY_USER")
    await wait_for(lambda: sum("🚫 снято из очереди" in t for t in reports(fake)) == 2, what="reports edited")
    states = [r["state"] for r in await app.db.pool.fetch("SELECT state FROM cbc.runs WHERE kind = 'post'")]
    assert states == ["cancelled", "cancelled"]
    fake.post(GROUP, ADMIN, f"/cbc del {queued}")
    await wait_for(lambda: answer(fake, f"CBC: #{queued} уже не в очереди") is not None, what="not in the queue")
    assert fake.chats[BOT].messages == []



def posts_to_bot(fake: FakeTelegram) -> list[str]:
    return [m.text for m in fake.chats[BOT].messages]


async def test_a_regular_post_sends_on_each_of_its_days(app_factory: AppFactory, fake: FakeTelegram,
                                                        cfg: dict[str, Any]) -> None:
    """D-CBC-11: everyday with a standard time of two times today: two sends, then tomorrow; the template is
    kept as it was, the messages taken are deleted, every task of CBC has the priority 10."""
    app = await cbc_app(app_factory, fake, cfg)
    fake.chats[GROUP].admins.add(ACCOUNT)  # it may delete the messages of others
    await add_template(fake)
    zone = ZoneInfo("Europe/Moscow")
    now = datetime.now(zone)
    soon = [(now + timedelta(minutes=i)).strftime("%H:%M") for i in (0, 1)]
    fake.post(GROUP, ADMIN, f"/cbc addtime 1 {soon[0]}, {soon[1]}")
    await wait_for(lambda: answer(fake, "CBC ✅ st1:") is not None, what="st1 set")
    fake.post(GROUP, ADMIN, "/cbc time list")
    await wait_for(lambda: answer(fake, "CBC стандартное время:") is not None, what="the times")
    assert answer(fake, "CBC стандартное время:").text == f"CBC стандартное время:\nst1: {soon[0]}, {soon[1]}"
    post = fake.post(CHANNEL, None, "Пост канала", media_type="photo")
    await wait_for(lambda: True, timeout=0.1)
    command = fake.post(GROUP, ADMIN, "/cbc EVERYDAY st1 1")
    yes(fake)
    copy = fake.post(GROUP, ADMIN, "Пост канала", forwarded=True, media_type="photo", fwd_chat_id=CHANNEL,
                     fwd_msg_id=post.id_for(ACCOUNT))
    await approve(fake)  # once, for the whole mailing (D-CBC-16)
    await wait_for(lambda: len(posts_to_bot(fake)) >= 2, what="the first send")
    fake.post(GROUP, ADMIN, "/cbc deltext 1")  # the run keeps its copy of the template
    await wait_for(lambda: answer(fake, "CBC ✅ шаблон №1 удалён") is not None, what="deleted")
    await wait_for(lambda: len(posts_to_bot(fake)) == 4, timeout=90, what="the second send of today")
    assert posts_to_bot(fake) == [TEMPLATE, "/mailing"] * 2
    await wait_for(lambda: any("✅ отправлено: 2" in t for t in reports(fake)), what="the report counts")
    [run] = await app.db.pool.fetch("SELECT * FROM cbc.runs WHERE kind = 'post'")
    tomorrow = (now + timedelta(days=1)).date()
    assert run["state"] == "queued" and run["sent"] == 2 and run["run_at"].astimezone(zone).date() == tomorrow
    report = next(t for t in reports(fake)[::-1] if "🔁" in t)
    assert f"🔁 каждый день st1 ({soon[0]}, {soon[1]})" in report and "⏭ следующая" in report
    assert copy.deleted and not command.deleted  # the post taken is deleted, the command stays
    fake.post(GROUP, ADMIN, "/cbc list")
    await wait_for(lambda: answer(fake, "CBC очередь:") is not None, what="the queue")
    assert "🔁 каждый день" in answer(fake, "CBC очередь:").text
    priorities = {r["priority"] for r in await app.db.pool.fetch(
        "SELECT priority FROM outbound_tasks WHERE module = 'cbc' OR rule LIKE 'command.cbc%'")}
    assert priorities == {2, 10}  # the posts and their commands - 2 (customer 2026-12-25), the rest - 10
    fake.post(GROUP, ADMIN, f"/cbc del {run['id']}")
    await wait_for(lambda: answer(fake, f"CBC ✅ #{run['id']} снят") is not None, what="stopped")


async def test_the_word_and_a_message_that_can_not_be_deleted(app_factory: AppFactory, fake: FakeTelegram,
                                                             cfg: dict[str, Any]) -> None:
    app = await cbc_app(app_factory, fake, cfg)
    # The account is not an admin of the group: the message of another can not be deleted.
    fake.post(GROUP, ADMIN, "/cbc addtext")
    text = fake.post(GROUP, ADMIN, "Жми УЧАСТВОВАТЬ")
    await wait_for(lambda: any("УЧАСТВОВАТЬ → ссылка: 1" in t for t in reports(fake)), what="the word")
    await wait_for(lambda: any("нет прав на удаление" in t for t in reports(fake)), what="no right to delete")
    assert not text.deleted
    [tpl] = await app.db.pool.fetch("SELECT entities, words FROM cbc.texts")
    assert tpl["words"] == 1 and '"url": "nullink"' in tpl["entities"]


def in_db(fake: FakeTelegram) -> list[Any]:
    """The messages of the pool in cbcdb that are there."""
    return [m for m in fake.chats[DB].messages if m.sender_id == ACCOUNT and not m.deleted]


async def test_the_base_group_keeps_cards_of_texts_and_pictures(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """D-CBC-12: a card and an info message for every text and picture; a message sent there becomes one and is
    deleted; commands there are deleted after a while with their answers; /cbc text list links to the card."""
    monkeypatch.setattr(CBC_module, "DB_TTL_S", 1.0)
    monkeypatch.setattr(CBC_module, "INTAKE_AFTER_S", 0.2)
    app = await cbc_app(app_factory, fake, cfg, db=True)
    await add_template(fake)  # in the work group: its card comes to cbcdb
    await wait_for(lambda: len(in_db(fake)) == 2, what="the card of text 1")
    card, info = in_db(fake)
    assert info.reply_to == card.id_for(ACCOUNT)  # the info answers its card (D-CBC-13)
    assert card.text == TEMPLATE and card.entities[1]["url"] == "http://nullink"
    assert info.text.startswith("ID: текст №1\nТип: текст\nДобавлен: ")
    assert "Способ: /cbc addtext в «CBC work»" in info.text
    # A text and a picture sent / forwarded to cbcdb.
    sent = fake.post(DB, ADMIN, "Текст из базы УЧАСТВОВАТЬ")
    photo = fake.post(DB, ADMIN, "Подпись &сюда&", media_type="photo", forwarded=True)  # a picture and a text
    await wait_for(lambda: len(in_db(fake)) == 8, what="three cards more")
    await wait_for(lambda: sent.deleted and photo.deleted, what="replaced by their cards")
    await wait_for(lambda: app.db.pool.fetchval("SELECT count(*) = 0 FROM cbc.texts WHERE card_msg IS NULL"),
                   what="the cards are known")
    texts = await app.db.pool.fetch("SELECT id, how, words, card_msg FROM cbc.texts ORDER BY id")
    assert [(r["id"], r["how"], r["words"]) for r in texts] == [(1, "command", 0), (2, "sent", 1), (3, "forward", 0)]
    caption = await app.db.pool.fetchrow("SELECT plain, links, entities FROM cbc.texts WHERE id = 3")
    assert (caption["plain"], caption["links"]) == ("Подпись сюда", 1) and '"url": "nullink"' in caption["entities"]
    [pic] = await app.db.pool.fetch("SELECT * FROM cbc.pics")
    assert (pic["id"], pic["how"]) == (1, "forward") and pic["card_chat"] == DB
    assert any(m.text.startswith("ID: изображение №1") and "Способ: переслано в CBC DB" in m.text
               for m in in_db(fake))
    # The list links the start of a line to the card.
    fake.post(GROUP, ADMIN, "/cbc text list")
    await wait_for(lambda: answer(fake, "CBC шаблоны:") is not None, what="the list")
    links = [e["url"] for e in answer(fake, "CBC шаблоны:").entities if e["_"] == "MessageEntityTextUrl"]
    assert links == [f"https://t.me/c/1000000088/{r['card_msg']}" for r in texts]
    # Commands in cbcdb: texts and pictures only; the command and the answer go after DB_TTL_S.
    command = fake.post(DB, ADMIN, "/cbc pic list")
    refused = fake.post(DB, ADMIN, "/cbc list")
    await wait_for(lambda: command.deleted and refused.deleted, what="the commands deleted")
    answers = [m for m in fake.chats[DB].messages if m.sender_id == ACCOUNT and m.text.startswith("CBC")]
    assert {a.text.split("\n")[0] for a in answers} == {
        "CBC изображения:", "CBC: в группе cbc db работают только тексты и изображения, список: /cbc help"}
    await wait_for(lambda: all(a.deleted for a in answers), what="the answers deleted")
    # delpic / deltext take the card and its info away.
    fake.post(DB, ADMIN, "/cbc delpic 1")
    fake.post(DB, ADMIN, "/cbc deltext 2")
    fake.post(DB, ADMIN, "/cbc deltext 3")
    await wait_for(lambda: len(in_db(fake)) == 2, what="three cards gone")
    assert [m.text for m in in_db(fake)] == [card.text, info.text]


WATCHED = -1003000000555  # a channel a watcher watches (D-CBC-14)


async def test_a_watcher_sends_a_post_of_its_channel_with_the_word(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    fake.add_chat(WATCHED, "channel", "watched", members=(ACCOUNT,))  # the pool is in it from the start
    fake.usernames["watchedch"] = WATCHED
    app = await cbc_app(app_factory, fake, cfg)
    await add_template(fake)
    fake.post(GROUP, ADMIN, '/cbc w @watchedch 1 now trg="Макароны"')
    await approve(fake)  # once, at the watcher: the preview has the channel as the example link
    await wait_for(lambda: any("👁 @watchedch" in t and "сработал: 0" in t and "❌" not in t for t in reports(fake)),
                   what="the watcher watches")
    fake.post(WATCHED, None, "Сегодня паста")  # no word: nothing
    post = fake.post(WATCHED, None, "Акция: МАКАРОНЫ дня", media_type="photo")
    await wait_for(lambda: len(posts_to_bot(fake)) == 2, what="the post with the word sent")
    sent = fake.chats[BOT].messages[0]
    assert sent.text == TEMPLATE and sent.entities is not None
    assert sent.entities[1]["url"] == f"https://t.me/watchedch/{post.id_for(ACCOUNT)}"
    assert sent.media_from is None  # no picture given
    await wait_for(lambda: any("сработал: 1" in t for t in reports(fake)), what="the hit counted")
    await wait_for(lambda: any("по 👁" in t and "✅ отправлено" in t for t in reports(fake)), what="its report")
    fake.post(GROUP, ADMIN, "/cbc list")
    await wait_for(lambda: answer(fake, "CBC очередь:") is not None, what="the queue")
    assert "👁 @watchedch «Макароны»" in answer(fake, "CBC очередь:").text
    [watcher] = await app.db.pool.fetch("SELECT id FROM cbc.runs WHERE kind = 'watch'")
    fake.post(GROUP, ADMIN, f"/cbc del {watcher['id']}")
    await wait_for(lambda: answer(fake, f"CBC ✅ #{watcher['id']} снят") is not None, what="stopped")
    await wait_for(lambda: True, timeout=1.0)
    fake.post(WATCHED, None, "Снова макароны")
    await wait_for(lambda: True, timeout=1.5)
    assert len(posts_to_bot(fake)) == 2  # the watcher is off


NEW_DB = -1001000000011  # a supergroup made of the old cbcdb: a new id (D-CBC-14)


async def test_cards_move_to_a_new_base_group(app_factory: AppFactory, fake: FakeTelegram,
                                             cfg: dict[str, Any]) -> None:
    fake.add_chat(NEW_DB, "supergroup", "CBC Database", members=(ACCOUNT,))  # no role yet
    app = await cbc_app(app_factory, fake, cfg, db=True)
    await add_template(fake)
    fake.post(GROUP, ADMIN, "/cbc addpic")
    fake.post(GROUP, ADMIN, "", media_type="photo")
    await wait_for(lambda: any("✅ изображение №1 сохранено" in t for t in reports(fake)), what="the picture")
    await wait_for(lambda: len(in_db(fake)) == 4, what="two cards in the old group")
    app.store.directory.set_group(bare_group_id(NEW_DB), "cbcdb")
    app.store.directory.set_group(bare_group_id(DB), "other")
    await wait_for(lambda: app.db.pool.fetchval(
        "SELECT count(*) = 2 FROM (SELECT card_chat FROM cbc.texts UNION ALL SELECT card_chat FROM cbc.pics) c "
        "WHERE card_chat = $1", NEW_DB), what="both cards moved")
    moved = [m for m in fake.chats[NEW_DB].messages if m.sender_id == ACCOUNT]
    assert len(moved) == 4 and any(m.media_type == "photo" and (m.media_from or (0, 0))[0] == DB for m in moved)


async def test_info_sends_the_menu_and_the_instructions(app_factory: AppFactory, fake: FakeTelegram,
                                                        cfg: dict[str, Any]) -> None:
    await cbc_app(app_factory, fake, cfg)
    fake.post(GROUP, ADMIN, "/cbc info")
    await wait_for(lambda: answer(fake, "CBC — инструкции") is not None, what="the menu")
    menu = answer(fake, "CBC — инструкции")
    assert "/cbc info w — Как отправлять рассылку, когда в канале выходит пост" in menu.text
    assert menu.entities is not None and {e["_"] for e in menu.entities} == {"MessageEntityCode"}
    fake.post(GROUP, ADMIN, "/cbc info w")
    await wait_for(lambda: answer(fake, "Как отправлять рассылку, когда") is not None, what="the instruction")
    assert "trg=" in answer(fake, "Как отправлять рассылку, когда").text
    fake.post(GROUP, ADMIN, "/cbc info zzz")
    await wait_for(lambda: answer(fake, "CBC: нет такой инструкции «zzz»") is not None, what="unknown topic")


async def reach_confirm(app: App, fake: FakeTelegram, when_: str, n: int) -> None:
    """A command (no picture), «да» to the question about it, the forwarded post: the n-th run waits in confirm."""
    post = fake.post(CHANNEL, None, "Пост канала")
    await wait_for(lambda: True, timeout=0.1)
    fake.post(GROUP, ADMIN, f"/cbc {when_} 1")
    await wait_for(lambda: app.db.pool.fetchval("SELECT count(*) = 1 FROM cbc.runs WHERE state = 'ask'"), what="asked")
    yes(fake)
    await wait_for(lambda: app.db.pool.fetchval("SELECT count(*) = 1 FROM cbc.runs WHERE state = 'wait'"),
                   what="waits for the post")
    fake.post(GROUP, ADMIN, "Пост канала", forwarded=True, fwd_chat_id=CHANNEL, fwd_msg_id=post.id_for(ACCOUNT))
    await wait_for(lambda: app.db.pool.fetchval("SELECT count(*) = $1 FROM cbc.runs WHERE state = 'confirm'", n),
                   what=f"{n} question(s)")


async def test_the_preview_is_a_copy_of_the_post_and_no_cancels_the_send(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await cbc_app(app_factory, fake, cfg, db=True)
    await add_template(fake)
    fake.post(GROUP, ADMIN, "/cbc addpic")
    fake.post(GROUP, ADMIN, "", media_type="photo")
    await wait_for(lambda: any("✅ изображение №1 сохранено" in t for t in reports(fake)), what="the picture")
    post = fake.post(CHANNEL, None, "Пост канала", media_type="photo")
    await wait_for(lambda: True, timeout=0.1)
    fake.post(GROUP, ADMIN, f"/cbc {when(timedelta(days=1))} 1 1")
    fake.post(GROUP, ADMIN, "Пост канала", forwarded=True, media_type="photo", fwd_chat_id=CHANNEL,
              fwd_msg_id=post.id_for(ACCOUNT))
    await wait_for(lambda: question(fake) is not None, what="the question")
    ask = question(fake)
    preview = next(m for m in fake.chats[GROUP].messages if m.sender_id == ACCOUNT and m.text == TEMPLATE)
    assert ask.reply_to == preview.id_for(ACCOUNT) and preview.media_type == "photo"  # the question answers the post
    assert preview.entities is not None and preview.entities[1]["url"] == LINK.format(post.id_for(ACCOUNT))
    assert "Отправляем?" in ask.text and "/mailing" not in ask.text  # it stands where /mailing stands for the bot
    [run] = await app.db.pool.fetch("SELECT id, state FROM cbc.runs WHERE kind = 'post'")
    assert run["state"] == "confirm"
    fake.post(GROUP, ADMIN, "нет", reply_to=ask.id_for(ACCOUNT))
    await wait_for(lambda: preview.deleted, what="the preview deleted")
    await wait_for(lambda: any("🚫 отменено (TGID" in e[3] for e in fake.edits), what="the question edited")
    await wait_for(lambda: app.db.pool.fetchval("SELECT state = 'cancelled' FROM cbc.runs WHERE id = $1", run["id"]),
                   what="the run cancelled")
    await wait_for(lambda: any("🚫 отменено: ответили «нет»" in t for t in reports(fake)), what="its report")
    assert fake.chats[BOT].messages == []


async def test_no_answer_in_time_means_no_send(app_factory: AppFactory, fake: FakeTelegram,
                                               cfg: dict[str, Any]) -> None:
    app = await cbc_app(app_factory, fake, cfg)  # next_wait_s is 3
    await add_template(fake)
    await reach_confirm(app, fake, when(), 1)
    await wait_for(lambda: any("🚫 не подтверждено вовремя" in e[3] for e in fake.edits), timeout=20,
                   what="the question edited")
    [run] = await app.db.pool.fetch("SELECT state, error FROM cbc.runs WHERE kind = 'post'")
    assert run["state"] == "failed" and "не подтверждено" in run["error"]
    assert fake.chats[BOT].messages == []


async def test_an_answer_belongs_to_the_question_it_replies_to(app_factory: AppFactory, fake: FakeTelegram,
                                                              cfg: dict[str, Any]) -> None:
    cfg["modules"]["cbc"]["config"]["next_wait_s"] = 60
    app = await cbc_app(app_factory, fake, cfg)
    await add_template(fake)
    await reach_confirm(app, fake, when(timedelta(days=1)), 1)
    await wait_for(lambda: len(questions(fake)) == 1, what="the first question")
    first = question(fake)
    await reach_confirm(app, fake, when(timedelta(days=2)), 2)
    await wait_for(lambda: len(questions(fake)) == 2, what="the second question")
    second = question(fake)
    assert first.id_for(ACCOUNT) != second.id_for(ACCOUNT)
    fake.post(GROUP, ADMIN, "да")  # two questions wait and it answers none: dropped, not kept
    await wait_for(lambda: app.db.pool.fetchval("SELECT count(*) = 1 FROM cbc.inbox WHERE used_by = -1"),
                   what="the loose «да» dropped")
    fake.post(GROUP, ADMIN, "нет", reply_to=first.id_for(ACCOUNT))
    await wait_for(lambda: app.db.pool.fetchval("SELECT count(*) = 1 FROM cbc.runs WHERE state = 'cancelled'"),
                   what="the first one answered")
    await wait_for(lambda: True, timeout=1.5)
    assert await app.db.pool.fetchval("SELECT count(*) = 1 FROM cbc.runs WHERE state = 'confirm'")  # the loose «да»
    fake.post(GROUP, PLAYER, "да", reply_to=second.id_for(ACCOUNT))  # not staff: not an answer
    await wait_for(lambda: True, timeout=1.0)
    assert await app.db.pool.fetchval("SELECT count(*) = 1 FROM cbc.runs WHERE state = 'confirm'")
    fake.post(GROUP, ADMIN, "Да.", reply_to=second.id_for(ACCOUNT))
    await wait_for(lambda: app.db.pool.fetchval("SELECT state = 'queued' FROM cbc.runs ORDER BY id DESC LIMIT 1"),
                   what="the second one answered")
    assert fake.chats[BOT].messages == []  # both are for days ahead


async def test_a_run_waiting_for_the_answer_is_listed_and_can_be_taken_out(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    cfg["modules"]["cbc"]["config"]["next_wait_s"] = 60
    app = await cbc_app(app_factory, fake, cfg)
    await add_template(fake)
    await reach_confirm(app, fake, when(timedelta(days=1)), 1)
    await wait_for(lambda: len(questions(fake)) == 1, what="the question")
    preview = next(m for m in fake.chats[GROUP].messages if m.sender_id == ACCOUNT and m.text == TEMPLATE)
    fake.post(GROUP, ADMIN, "/cbc list")
    await wait_for(lambda: answer(fake, "CBC очередь:") is not None, what="the queue")
    assert "❓ ждёт подтверждения" in answer(fake, "CBC очередь:").text
    [run] = await app.db.pool.fetch("SELECT id FROM cbc.runs WHERE kind = 'post'")
    fake.post(GROUP, ADMIN, f"/cbc del {run['id']}")
    await wait_for(lambda: preview.deleted, what="the preview deleted")
    await wait_for(lambda: any("🚫 снято: /cbc del" in e[3] for e in fake.edits), what="the question edited")
    assert fake.chats[BOT].messages == []


async def test_a_picture_that_a_watcher_needs_is_not_deleted(app_factory: AppFactory, fake: FakeTelegram,
                                                             cfg: dict[str, Any]) -> None:
    """D-CBC-14: a watcher reads the card of its picture at every post it takes; /cbc delpic keeps it until the
    watcher is taken off."""
    fake.add_chat(WATCHED, "channel", "watched", members=(ACCOUNT,))
    fake.usernames["watchedch"] = WATCHED
    app = await cbc_app(app_factory, fake, cfg, db=True)
    await add_template(fake)
    fake.post(GROUP, ADMIN, "/cbc addpic")
    fake.post(GROUP, ADMIN, "", media_type="photo")
    await wait_for(lambda: any("✅ изображение №1 сохранено" in t for t in reports(fake)), what="the picture")
    fake.post(GROUP, ADMIN, '/cbc w @watchedch 1 1 now trg="x"')
    await approve(fake)
    await wait_for(lambda: app.db.pool.fetchval(
        "SELECT count(*) = 1 FROM cbc.runs WHERE kind = 'watch' AND state = 'queued'"), what="watching")
    [watcher] = await app.db.pool.fetch("SELECT id FROM cbc.runs WHERE kind = 'watch'")
    fake.post(GROUP, ADMIN, "/cbc delpic 1")
    await wait_for(lambda: answer(fake, f"CBC: изображение №1 нужно слежению #{watcher['id']}") is not None,
                   what="the picture kept")
    assert await app.db.pool.fetchval("SELECT count(*) = 1 FROM cbc.pics")
    fake.post(GROUP, ADMIN, f"/cbc del {watcher['id']}")
    await wait_for(lambda: answer(fake, f"CBC ✅ #{watcher['id']} снят") is not None, what="the watcher off")
    fake.post(GROUP, ADMIN, "/cbc delpic 1")
    await wait_for(lambda: answer(fake, "CBC ✅ изображение №1 удалено") is not None, what="the picture deleted")
    assert await app.db.pool.fetchval("SELECT count(*) = 0 FROM cbc.pics")

SOURCE = -1005865745040  # rucash 5: the start and the final come here (D-CBC-17)
TARGET = -1005881300389  # rucash 4: they are published here


def in_target(fake: FakeTelegram) -> list[Any]:
    return [m for m in fake.chats[TARGET].messages if m.sender_id == ACCOUNT]


async def test_a_contest_goes_from_one_channel_to_the_other_and_to_the_bot(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    fake.add_chat(SOURCE, "channel", "Mbkassa Rucash #5", members=(ACCOUNT,))
    fake.add_chat(TARGET, "channel", "MBKASSA RUCASH #4 | TEST", members=(ACCOUNT,))
    cfg["modules"]["cbc"]["config"]["contest"] = {"source": SOURCE, "target": TARGET, "delay_s": 0.3}
    app = await cbc_app(app_factory, fake, cfg)
    pool = app.db.pool
    fake.post(SOURCE, None, "без смайлика")  # neither a start nor a final
    await wait_for(lambda: any("нет ни смайлика" in t for t in reports(fake)), what="not a contest post")
    fake.post(SOURCE, None, "1111\n2222")  # a final without a start
    await wait_for(lambda: any("нет открытого конкурса" in t for t in reports(fake)), what="no open contest")
    # The start: a picture and an emoji.
    start = fake.post(SOURCE, None, "🎉🎁", media_type="photo")
    await wait_for(lambda: len(in_target(fake)) == 1, what="the start in the target channel")
    [post] = in_target(fake)
    assert post.text == "🎉Это начало конкурса!🎉" and post.media_from == (SOURCE, start.id_for(ACCOUNT))
    await wait_for(lambda: posts_to_bot(fake) == ["🎉Это начало конкурса!🎉", "/mailing"], what="to the bot")
    assert fake.chats[BOT].messages[1].reply_to == fake.chats[BOT].messages[0].id_for(ACCOUNT)
    await wait_for(lambda: any("Конкурс №1: начало" in t and "✅ отправлено в" in t for t in reports(fake)),
                   what="the report of the start")
    fake.post(SOURCE, None, "🔥", media_type="photo")  # a second start while the contest is open
    await wait_for(lambda: any("конкурс №1 ещё открыт" in t for t in reports(fake)), what="a second start")
    # The final: a picture and the winners, cut to 45 at random.
    winners = [str(100000 + i) for i in range(50)]
    final = fake.post(SOURCE, None, "\n".join(winners), media_type="photo")
    await wait_for(lambda: len(in_target(fake)) == 2, what="the final in the target channel")
    published = in_target(fake)[1]
    head = "🎉Это конец конкурса!🎉\nПобедители:\n"
    assert published.text.startswith(head) and published.media_from == (SOURCE, final.id_for(ACCOUNT))
    listed = published.text[len(head):].split("\n")
    assert len(listed) == 45 and listed == [w for w in winners if w in listed]  # the order of the list
    row = await pool.fetchrow("SELECT * FROM cbc.contests WHERE id = 1")
    assert (row["state"], row["winners_total"], row["winners_count"]) == ("closed", 50, 45)
    assert row["winners"] == listed and row["winners_all"] == winners and row["emoji"] == "🎉"
    await wait_for(lambda: len(posts_to_bot(fake)) == 4, what="the final to the bot")
    fake.post(SOURCE, None, "\n".join(winners[:3]))  # a second final
    await wait_for(lambda: len([t for t in reports(fake) if "нет открытого конкурса" in t]) == 2,
                   what="a second final")
    assert len(in_target(fake)) == 2

POOL_BOT = 9100  # a bot of the pool, admin of both channels


async def test_a_bot_of_the_pool_publishes_the_contest_and_a_user_account_sends_it_to_the_bot(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    """D-CBC-17 (2026-12-09): any account of the pool in both channels publishes, bots first; a bot can not write
    to a bot, so a user account sends the post to the bot of the kassa."""
    fake.add_chat(SOURCE, "channel", "Mbkassa Rucash #5", members=(ACCOUNT, POOL_BOT))
    fake.add_chat(TARGET, "channel", "MBKASSA RUCASH #4 | TEST", members=(ACCOUNT, POOL_BOT))
    fake.client(POOL_BOT, "bot")
    cfg["modules"]["cbc"]["config"]["contest"] = {"source": SOURCE, "target": TARGET, "delay_s": 0.2}
    await cbc_app(app_factory, fake, cfg, accounts=(ACCOUNT, POOL_BOT))
    fake.post(SOURCE, None, "🎉", media_type="photo")
    await wait_for(lambda: [m.sender_id for m in fake.chats[TARGET].messages] == [POOL_BOT], what="the bot posts")
    await wait_for(lambda: len(fake.chats[BOT].messages) == 2, what="to the bot of the kassa")
    assert {m.sender_id for m in fake.chats[BOT].messages} == {ACCOUNT}


async def test_del_as_an_answer_to_a_card(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    """/cbc del as an answer to a card in cbcdb (customer 2026-12-17): the text, the link of that card go with the card,
    its info and the command; a message that is not a card - refused."""
    app = await cbc_app(app_factory, fake, cfg, db=True)
    pool = app.db.pool
    await pool.execute("INSERT INTO cbc.texts (id, plain, entities, links, chat_id, src_msg, author, how) "
                       "VALUES (1, 'Текст', '[]', 0, $1, 1, $2, 'content')", DB, ADMIN)
    await pool.execute("INSERT INTO cbc.links (url, author) VALUES ('https://t.me/x/1', $1)", ADMIN)
    await wait_for(lambda: pool.fetchval("SELECT card_msg IS NOT NULL AND info_msg IS NOT NULL FROM cbc.texts"),
                   what="the card of the text", timeout=30)
    await wait_for(lambda: pool.fetchval("SELECT card_msg IS NOT NULL FROM cbc.links"), what="the card of the link",
                   timeout=30)
    text = await pool.fetchrow("SELECT card_msg, info_msg FROM cbc.texts")
    link = await pool.fetchval("SELECT card_msg FROM cbc.links")

    command = fake.post(DB, ADMIN, "/cbc del", reply_to=text["info_msg"])  # the info message counts too
    await wait_for(lambda: pool.fetchval("SELECT count(*) = 0 FROM cbc.texts"), what="the text deleted")
    await wait_for(lambda: {text["card_msg"], text["info_msg"], command.id_for(ACCOUNT)}
                   <= {m for _, c, m in fake.deletes if c == DB}, what="the card, its info and the command gone")
    assert await pool.fetchval("SELECT count(*) FROM cbc.texts_deleted") == 1
    fake.post(DB, ADMIN, "/cbc del", reply_to=link)
    await wait_for(lambda: pool.fetchval("SELECT count(*) = 0 FROM cbc.links"), what="the link deleted")
    other = fake.post(DB, ADMIN, "просто сообщение")
    fake.post(DB, ADMIN, "/cbc del", reply_to=other.id_for(ACCOUNT))
    await wait_for(lambda: any("не карточка базы" in m.text for m in fake.chats[DB].messages), what="refused")
