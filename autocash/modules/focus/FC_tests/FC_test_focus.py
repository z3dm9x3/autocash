"""FC: tags -> notices and the board in the group focus, reactions, replies, deletions, missed requests, /fc close, the
edit resend of the Outbox, on the fake Telegram and a real PostgreSQL (FC_readme.md, D-FC-1...D-FC-10).

The shift and the counted window are the whole day here, so a test does not depend on the clock.
"""

from __future__ import annotations

from datetime import UTC, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from autocash.core.app import App
from autocash.core.config.loader import bare_group_id
from autocash.core.telegram.api import FloodWait
from autocash.modules.focus.FC_module import FocusModule
from autocash.modules.focus.FC_text import MENTION, MENTION_NAME, TEXT_URL
from tests.conftest import ACCOUNT, LOGS, AppFactory
from tests.fake_telegram.server import FakeMessage, FakeTelegram
from tests.helpers import started, wait_for

SECOND = 112  # the second account of the pool
FOCUS = -1001000000500
BLADE = -1001000000501  # a group with the role dop
OTHER = -1001000000502  # a group with the role other
BASIC = -4000000503  # a basic group with the role ww: no chat in deletions, own numbers per account
CASHER = 6101
GUEST = 6102  # no staff role
ADMIN = 6103
BOT = 6104  # a bot by the mark of Role Manager only (Telegram's flag is missing in "min" updates)
BLADE_LINK = "https://t.me/c/1000000501/{}"


@pytest.fixture
def cfg(config: dict[str, Any]) -> dict[str, Any]:
    config["modules"] = {"focus": {"config": {"shift": "00:00-24:00", "counted": "00:00-24:00",
                                              "board_every_h": 24, "edit_every_s": 0}}}
    config["users"] = {CASHER: ["casher"], ADMIN: ["admin"]}
    return config


async def focus_app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any],
                    accounts: tuple[int, ...] = (ACCOUNT,), blade: tuple[int, ...] | None = None) -> App:
    fake.add_chat(FOCUS, "supergroup", "Focus", members=accounts)
    fake.add_chat(BLADE, "supergroup", "Blade DOP", members=accounts if blade is None else blade)
    for acc in accounts:
        fake.chats[LOGS].members.add(acc)
    app = await started(app_factory(cfg=cfg, modules=[FocusModule()], accounts=accounts))
    app.store.directory.set_group(bare_group_id(FOCUS), "focus")
    app.store.directory.set_group(bare_group_id(BLADE), "dop")
    return app


def tag(fake: FakeTelegram, sender: int, account: int = ACCOUNT, text: str | None = None) -> FakeMessage:
    body = text or f"@acc{account} помоги с заявкой"
    return fake.post(BLADE, sender, body, entities=[{"_": MENTION, "offset": 0, "length": len(f"@acc{account}")}])


def in_focus(fake: FakeTelegram) -> list[FakeMessage]:
    return [m for m in fake.chats[FOCUS].messages if not m.deleted]


def notices(fake: FakeTelegram) -> list[FakeMessage]:
    return [m for m in in_focus(fake) if m.text.startswith("Нужна помощь")]


def boards(fake: FakeTelegram) -> list[FakeMessage]:
    return [m for m in in_focus(fake) if m.text.startswith("Список обращений")]


async def test_a_tag_makes_one_notice_and_a_board_and_a_reaction_closes_it(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await focus_app(app_factory, fake, cfg, accounts=(ACCOUNT, SECOND))
    msg = tag(fake, CASHER)  # both accounts see it: one request, one notice
    await wait_for(lambda: len(notices(fake)) == 1, what="the notice")
    note = notices(fake)[0]
    link = BLADE_LINK.format(msg.id_for(ACCOUNT))
    assert note.text == "Нужна помощь кассиру в Blade DOP!"
    assert note.entities == [{"_": TEXT_URL, "offset": 23, "length": 9, "url": link}]
    await wait_for(lambda: len(boards(fake)) == 1 and "⏳" in boards(fake)[0].text, what="the board")
    assert await app.db.pool.fetchval("SELECT count(*) FROM fc_requests") == 1
    assert sorted(await app.db.pool.fetchval("SELECT seen_by FROM fc_requests")) == [ACCOUNT, SECOND]
    board = boards(fake)[0]
    assert board.entities and board.entities[0]["url"] == link  # the whole line is the link
    await wait_for(lambda: [p for p in fake.pins if p[1] == FOCUS], what="the board pinned")
    assert [(chat, msg) for _, chat, msg in fake.pins] == [(FOCUS, board.id_for(ACCOUNT))]  # the board only

    fake.set_reactions(msg, 1)
    await wait_for(lambda: not notices(fake), what="the notice deleted")
    await wait_for(lambda: "⚡" in boards(fake)[0].text, what="the board edited")
    lines = boards(fake)[0].text.splitlines()
    assert lines[1].startswith("1. Blade DOP ") and lines[1].endswith("— <1 мин ⚡")
    assert lines[-2:] == ["Среднее время реакции — меньше минуты (⚡)", "Пропущено: 0"]
    assert len(boards(fake)) == 1  # edited, not sent again
    row = await app.db.pool.fetchrow("SELECT closed_kind, mark FROM fc_requests")
    assert (row["closed_kind"], row["mark"]) == ("reaction", "bolt")


async def test_no_role_no_word_and_the_pool_itself_and_other_tags_are_not_requests(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await focus_app(app_factory, fake, cfg)
    fake.post(BLADE, SECOND, "@acc111 это я, аккаунт пула?")  # not in this pool: a person
    fake.post(BLADE, GUEST, "@someone_else ответь")  # not our account
    fake.post(BLADE, ACCOUNT, "@acc111 сам себе")  # the pool itself
    fake.post(BLADE, GUEST, "Дмитрий, глянь", entities=[{"_": MENTION_NAME, "offset": 0, "length": 7,
                                                        "user_id": ACCOUNT}])
    await wait_for(lambda: len(notices(fake)) == 2, what="two notices")
    assert [n.text for n in notices(fake)] == ["Нужна помощь в Blade DOP!", "Нужна помощь в Blade DOP!"]
    assert await app.db.pool.fetchval("SELECT count(*) FROM fc_requests") == 2


async def test_fc_close_closes_open_ones_and_a_number_even_an_answered_one(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await focus_app(app_factory, fake, cfg)
    first = tag(fake, CASHER)
    await wait_for(lambda: len(notices(fake)) == 1, what="the first notice")
    tag(fake, CASHER)
    tag(fake, GUEST)
    await wait_for(lambda: len(notices(fake)) == 3, what="three notices")
    fake.set_reactions(first, 2)
    await wait_for(lambda: len(notices(fake)) == 2, what="the first answered")
    await wait_for(lambda: boards(fake) and boards(fake)[0].text.count("\n1. ") == 1, what="the board")

    fake.post(FOCUS, GUEST, "/fc close")  # no rights: nothing in the chat
    fake.post(FOCUS, ADMIN, "/fc close 1")  # answered: robot, out of the median
    await wait_for(lambda: any(m.text == "FC: обращение 1 закрыто 🤖" for m in in_focus(fake)), what="close 1")
    fake.post(FOCUS, ADMIN, "/fc close")
    await wait_for(lambda: any(m.text == "FC: закрыто обращений без ответа: 2" for m in in_focus(fake)),
                   what="close all")
    await wait_for(lambda: not notices(fake), what="every notice deleted")
    await wait_for(lambda: boards(fake)[0].text.count("🤖") == 3, what="the board shows robots")
    assert boards(fake)[0].text.splitlines()[-2:] == ["Среднее время реакции — нет ответов", "Пропущено: 0"]
    marks = [r["mark"] for r in await app.db.pool.fetch("SELECT mark FROM fc_requests ORDER BY id")]
    assert marks == ["robot", "robot", "robot"]
    assert not [m for m in in_focus(fake) if "Отказ" in m.text]  # the refusal went to logs only


async def test_a_new_board_replaces_the_one_before_and_the_last_stays(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    cfg["modules"]["focus"]["config"]["board_every_h"] = 0.001  # a new board every 3.6 s
    app = await focus_app(app_factory, fake, cfg)
    tag(fake, CASHER)
    await wait_for(lambda: boards(fake), what="the first board")
    first = boards(fake)[0]
    await wait_for(lambda: first.deleted, timeout=30, what="the first board deleted after the next one")
    assert len(boards(fake)) == 1 and "1. Blade DOP" in boards(fake)[0].text  # the history of the shift
    assert await app.db.pool.fetchval("SELECT count(*) FROM fc_boards WHERE delete_task IS NULL") == 1


async def test_an_edit_whose_sender_is_paused_for_long_is_resent_by_another_account(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await focus_app(app_factory, fake, cfg, accounts=(ACCOUNT, SECOND))
    msg = tag(fake, CASHER)
    await wait_for(lambda: len(boards(fake)) == 1, what="the board")
    author = boards(fake)[0].sender_id
    assert author is not None
    other = SECOND if author == ACCOUNT else ACCOUNT
    fake.fail_next(author, FloodWait(3600.0), method="edit")  # its next edit: an hour of pause
    fake.set_reactions(msg, 1)
    await wait_for(lambda: any(b.sender_id == other and "⚡" in b.text for b in boards(fake)), timeout=30,
                   what="the board resent by the other account")
    await wait_for(lambda: (other, FOCUS) in [(acc, chat) for acc, chat, _ in fake.pins], what="the new one pinned")
    row = await app.db.pool.fetchrow(
        "SELECT b.account_id, t.status FROM fc_boards b JOIN outbound_tasks t ON t.id = b.task_id")
    await wait_for(lambda: _located(app, other), what="the board moved")
    assert row["status"] == "delivered"


async def _located(app: App, account: int) -> bool:
    return bool(await app.db.pool.fetchval("SELECT account_id = $1 FROM fc_boards", account))


async def test_fc_add_del_list_change_what_focus_reacts_to(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await focus_app(app_factory, fake, cfg)

    def said(text: str) -> bool:
        return any(m.text == text for m in in_focus(fake))

    def mention(name: str) -> FakeMessage:
        ent = [{"_": MENTION, "offset": 0, "length": len(name) + 1}]
        return fake.post(BLADE, GUEST, f"@{name} глянь", entities=ent)

    fake.post(FOCUS, ADMIN, "/fc list")
    await wait_for(lambda: said("FC: фокус реагирует на теги:\n@acc111 (аккаунт Autocash)"), what="the list")
    fake.post(FOCUS, GUEST, "/fc add Newbie_One")  # no rights: nothing
    fake.post(FOCUS, ADMIN, "/fc add @Newbie_One")
    await wait_for(lambda: said("FC: добавлено @newbie_one"), what="added")
    fake.post(FOCUS, ADMIN, "/fc add newbie_one")
    await wait_for(lambda: said("FC: @newbie_one уже в списке"), what="added twice")
    fake.post(FOCUS, ADMIN, "/fc add acc111")
    await wait_for(lambda: said("FC: @acc111 уже в списке (аккаунт Autocash)"), what="a pool name")
    fake.post(FOCUS, ADMIN, "/fc list")
    await wait_for(lambda: said("FC: фокус реагирует на теги:\n@acc111 (аккаунт Autocash)\n@newbie_one"), what="list 2")

    mention("newbie_one")  # an added username is a request
    await wait_for(lambda: len(notices(fake)) == 1, what="the notice of an added username")
    assert await app.db.pool.fetchval("SELECT tagged_names FROM fc_requests") == ["newbie_one"]

    fake.post(FOCUS, ADMIN, "/fc del newbie_one")
    await wait_for(lambda: said("FC: убрано @newbie_one"), what="deleted")
    fake.post(FOCUS, ADMIN, "/fc del newbie_one")
    await wait_for(lambda: said("FC: @newbie_one нет в списке"), what="deleted twice")
    mention("newbie_one")
    fake.post(FOCUS, ADMIN, "/fc del acc111")  # even an account of Autocash can be taken off
    await wait_for(lambda: said("FC: убрано @acc111"), what="pool name deleted")
    tag(fake, GUEST)
    fake.post(BLADE, GUEST, "Дмитрий", entities=[{"_": MENTION_NAME, "offset": 0, "length": 7, "user_id": ACCOUNT}])
    fake.post(FOCUS, ADMIN, "/fc list")
    await wait_for(lambda: said("FC: фокус ни на что не реагирует"), what="empty list")
    assert await app.db.pool.fetchval("SELECT count(*) FROM fc_requests") == 1  # nothing new

    fake.post(FOCUS, ADMIN, "/fc add acc111")
    await wait_for(lambda: said("FC: @acc111 снова в списке (аккаунт Autocash)"), what="pool name back")
    tag(fake, GUEST)
    await wait_for(lambda: len(notices(fake)) == 2, what="the pool account is watched again")


async def test_fc_off_and_on_switch_the_tags_of_a_group(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await focus_app(app_factory, fake, cfg)

    def said(chat: int, text: str) -> bool:
        return any(m.text == text for m in fake.chats[chat].messages if not m.deleted)

    fake.post(BLADE, GUEST, "/fc off")  # no rights: nothing
    fake.post(BLADE, ADMIN, "/fc off")
    await wait_for(lambda: said(BLADE, "FC: теги из этой группы не попадают в фокус"), what="off")
    tag(fake, GUEST)
    fake.post(BLADE, ADMIN, "/fc list")  # the other commands are for the group focus only
    await wait_for(lambda: said(BLADE, "FC: команда /fc работает только в группе с ролью focus"), what="role refusal")
    assert not notices(fake) and await app.db.pool.fetchval("SELECT count(*) FROM fc_requests") == 0
    assert await app.db.pool.fetchval("SELECT count(*) FROM fc_mute") == 1

    fake.post(BLADE, ADMIN, "/fc on")
    await wait_for(lambda: said(BLADE, "FC: теги из этой группы снова попадают в фокус"), what="on")
    tag(fake, GUEST)
    await wait_for(lambda: len(notices(fake)) == 1, what="the tag counts again")


async def requests(app: App) -> list[Any]:
    return list(await app.db.pool.fetch("SELECT * FROM fc_requests ORDER BY id"))


async def test_only_groups_dop_ww_polygon_sup_make_requests(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    roles = {OTHER - 1: "ww", OTHER - 2: "polygon", OTHER - 3: "sup"}
    fake.add_chat(OTHER, "supergroup", "Other group", members=(ACCOUNT,))
    for chat, role in roles.items():
        fake.add_chat(chat, "supergroup", f"Group {role}", members=(ACCOUNT,))
    app = await focus_app(app_factory, fake, cfg)
    for chat, role in roles.items():
        app.store.directory.set_group(bare_group_id(chat), role)
    entities = [{"_": MENTION, "offset": 0, "length": 7}]
    fake.post(OTHER, GUEST, "@acc111 глянь", entities=entities)  # no role: no request
    app.store.directory.set_group(bare_group_id(OTHER), "other")
    fake.post(OTHER, GUEST, "@acc111 глянь", entities=entities)  # the role other: no request
    for n in (1, 2, 3):
        fake.post(OTHER - n, GUEST, "@acc111 глянь", entities=entities)
    tag(fake, GUEST)  # dop
    await wait_for(lambda: len(notices(fake)) == 4, what="four notices")
    await fake.drain()
    assert sorted(r["chat_title"] for r in await requests(app)) == ["Blade DOP", "Group polygon", "Group sup",
                                                                    "Group ww"]


async def test_a_bot_and_a_pool_account_out_of_the_chat_make_no_request(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    # SECOND is an account of the pool, not a member of Blade
    app = await focus_app(app_factory, fake, cfg, accounts=(ACCOUNT, SECOND), blade=(ACCOUNT,))
    app.store.directory.bots.add(BOT)
    tag(fake, BOT)  # Telegram's flag is not set: the mark of Role Manager is enough
    fake.post(BLADE, 7777, "@acc111 карточка", sender_bot=True)
    fake.post(BLADE, SECOND, "@acc111 это аккаунт пула не из этого чата")
    fake.post(BLADE, GUEST, "@acc111 переслано", forwarded=True)
    fake.post(BLADE, None, "@acc111 анонимно", anonymous=True)
    await fake.drain()
    tag(fake, GUEST)  # a human: the only request
    await wait_for(lambda: len(notices(fake)) == 1, what="the notice of the human")
    await fake.drain()
    rows = await requests(app)
    assert [r["author_id"] for r in rows] == [GUEST]


async def test_a_reply_of_a_human_answers_the_request_the_author_and_a_bot_do_not(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await focus_app(app_factory, fake, cfg)
    app.store.directory.bots.add(BOT)
    msg = tag(fake, GUEST)
    await wait_for(lambda: len(notices(fake)) == 1, what="the notice")
    mid = msg.id_for(ACCOUNT)
    fake.post(BLADE, GUEST, "ну что там?", reply_to=mid)  # the author himself
    fake.post(BLADE, BOT, "бот отвечает", reply_to=mid)  # a bot
    fake.post(BLADE, ACCOUNT, "аккаунт пула", reply_to=mid)  # the pool
    await fake.drain()
    await wait_for(lambda: boards(fake) and "⏳" in boards(fake)[0].text, what="the board")
    assert (await requests(app))[0]["closed_at"] is None
    fake.post(BLADE, CASHER, "смотрю", reply_to=mid)
    await wait_for(lambda: not notices(fake), what="the notice deleted")
    row = (await requests(app))[0]
    assert (row["closed_kind"], row["mark"], row["answered_by"]) == ("reply", "bolt", ACCOUNT)
    await wait_for(lambda: "⚡" in boards(fake)[0].text, what="the board edited")
    assert boards(fake)[0].text.splitlines()[-2] == "Среднее время реакции — меньше минуты (⚡)"


async def test_a_deleted_tag_closes_its_request_and_an_answered_one_stays(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    fake.add_chat(BASIC, "group", "Basic WW", members=(ACCOUNT,))
    app = await focus_app(app_factory, fake, cfg)
    app.store.directory.set_group(bare_group_id(BASIC), "ww")
    first = tag(fake, GUEST)
    await wait_for(lambda: len(notices(fake)) == 1, what="the first notice")
    second = tag(fake, CASHER)
    await wait_for(lambda: len(notices(fake)) == 2, what="the second notice")
    fake.set_reactions(second, 1)
    await wait_for(lambda: len(notices(fake)) == 1, what="the second answered")
    basic = fake.post(BASIC, GUEST, "@acc111 помоги", entities=[{"_": MENTION, "offset": 0, "length": 7}])
    await wait_for(lambda: len(notices(fake)) == 2, what="the notice of the basic group")

    fake.delete(first)
    fake.delete(second)  # answered: stays answered
    fake.delete(basic)  # a basic group: Telegram gives no chat
    await wait_for(lambda: not notices(fake), what="every notice deleted")
    rows = await requests(app)
    assert [(r["closed_kind"], r["mark"]) for r in rows] == [
        ("deleted", "deleted"), ("reaction", "bolt"), ("deleted", "deleted")]
    assert rows[0]["wait_s"] is None and rows[2]["wait_s"] is None and rows[1]["wait_s"] is not None
    await wait_for(lambda: boards(fake) and boards(fake)[0].text.count("— ✅") == 2, what="the board shows ✅")
    assert boards(fake)[0].text.splitlines()[-2] == "Среднее время реакции — меньше минуты (⚡)"  # ✅ not in it


async def test_a_deleted_tag_found_by_the_poll_is_closed(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    cfg["modules"]["focus"]["config"]["poll_every_s"] = 1
    app = await focus_app(app_factory, fake, cfg)
    msg = tag(fake, GUEST)
    await wait_for(lambda: len(notices(fake)) == 1, what="the notice")
    client = fake.clients[ACCOUNT]
    client.deaf = True  # the update of the deletion is lost
    fake.delete(msg)
    client.deaf = False
    await wait_for(lambda: not notices(fake), timeout=30, what="the notice deleted after the poll")
    row = (await requests(app))[0]
    assert (row["closed_kind"], row["mark"]) == ("deleted", "deleted")
    assert await app.db.pool.fetchval("SELECT note FROM fc_journal WHERE event = 'deleted'") \
        == f"message {msg.id_for(ACCOUNT)} deleted (poll, account {ACCOUNT})"


async def test_a_request_open_after_the_counted_window_of_its_shift_is_missed(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    if datetime.now(UTC).astimezone(ZoneInfo("Europe/Moscow")).time() < time(0, 2):
        pytest.skip("the counted window 00:00-00:01 is not over yet")
    cfg["modules"]["focus"]["config"]["counted"] = "00:00-00:01"  # the window of today is over
    app = await focus_app(app_factory, fake, cfg)
    tag(fake, GUEST)
    await wait_for(lambda: boards(fake) and "— 💀" in boards(fake)[0].text, timeout=30, what="the board shows 💀")
    lines = boards(fake)[0].text.splitlines()
    assert lines[1].startswith("1. Blade DOP ") and lines[1].endswith(" — 💀")
    assert lines[-2:] == ["Среднее время реакции — нет ответов", "Пропущено: 1"]
    row = (await requests(app))[0]
    assert (row["closed_kind"], row["mark"], row["wait_s"], row["answered_at"]) == ("missed", "missed", None, None)
    await wait_for(lambda: not notices(fake), what="no notice left")
    assert await app.db.pool.fetchval("SELECT count(*) FROM fc_journal WHERE event = 'missed'") == 1
