"""AS 1.0: the test drive in the group cbc (D-AS-53) with CBC and the bot on the fake Telegram, which behaves as the
real one: no update about an own message, a basic group with its own numbers of messages for every account."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest

from autocash.bot import BOT_content
from autocash.bot.BOT_config import ContentTexts
from autocash.bot.BOT_module import BotModule
from autocash.core.app import App
from autocash.core.config.loader import bare_group_id
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.modules.autosup_1_0 import AS_cli, AS_drive
from autocash.modules.autosup_1_0.AS_module import Autosup10Module
from autocash.modules.combinator.CBC import CBC_publish as publish
from autocash.modules.combinator.CBC.CBC_module import CBContentModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import ACC2, started, wait_for

ALEX, DMITRY = ACCOUNT, ACC2  # Alex has the lowest id: the bot reads cbc through that account (`_reader`)
BOT = 9300
ADMIN, WRITER = 9301, 9320
CBC, DEBUG = -5546, -5547  # basic groups
DB = -1001000000932
SRC1 = -1005870000009
T = ContentTexts()
PIC = 7


@dataclass
class Drive:
    app: App
    fake: FakeTelegram
    conn: asyncpg.Connection
    module: Autosup10Module

    @property
    def pool(self) -> Any:
        return self.app.db.pool

    async def on(self, value: bool = True) -> None:
        await self.app.switches.set("drive", value, ADMIN)

    async def say(self, who: int, text: str, chat: int = CBC, **kw: Any) -> str:
        return await AS_cli.say(self.conn, who, chat, text, **kw)

    async def click(self, who: int, button: str, task: int | None = None) -> str:
        return await AS_cli.click(self.conn, who, CBC, button, task)

    async def latest(self) -> int:
        return int(await self.pool.fetchval("SELECT coalesce(max(id), 0) FROM outbound_tasks"))

    async def answer(self, text: str, after: int) -> int:
        """The task of the bot (after the task `after`) whose text begins so, delivered."""
        found: list[int] = []

        async def there() -> bool:
            found[:] = [r["id"] for r in await self.pool.fetch(
                "SELECT id FROM outbound_tasks WHERE id > $1 AND chat_id = $2 AND account_id = $3 "
                "AND starts_with(text, $4) AND status = 'delivered' ORDER BY id DESC", after, CBC, BOT, text)]
            return bool(found)

        await wait_for(there, timeout=30, what=text)
        return found[0]

    async def step(self, act: Awaitable[str], wanted: str) -> int:
        """Something done by the drive and the answer of the bot to it."""
        after = await self.latest()
        done = await act
        assert "доставлено" in done or "нажато" in done, done
        return await self.answer(wanted, after)

    async def refused(self, act: Awaitable[str], why: str) -> None:
        """Refused with this reason; nothing reached the Outbox."""
        before = await self.pool.fetchval("SELECT count(*) FROM outbound_tasks WHERE rule LIKE 'as1.drive%'")
        done = await act
        assert "отказ" in done and why in done, done
        assert await self.pool.fetchval("SELECT count(*) FROM outbound_tasks WHERE rule LIKE 'as1.drive%'") == before

    async def press_raw(self, who: int, data: str, task: int) -> str:
        """A press put into as1_drive past the checks of the command line."""
        return await AS_cli.result(self.conn, await AS_cli.put(self.conn, who, CBC, data, action="click",
                                                               bot_task=task))

    async def run(self, author: int, name: str | None = None, age: timedelta = timedelta(), **kw: Any) -> int:
        """A mailing made past the bot."""
        return int(await self.pool.fetchval(
            "INSERT INTO cbc.runs (trace_id, kind, chat_id, cmd_msg_id, cmd_account_id, author, command, state, how, "
            "sched, run_at, clock, plain, ctarget, name, created_at) VALUES (gen_random_uuid(), 'post', $1, 0, $2, $3, "
            "'', $4, 'content', 'daily', now() + interval '1 day', '{12:00}', 'текст', 'src1', $5, $6) RETURNING id",
            CBC, BOT, author, kw.get("state", "queued"), name, datetime.now(UTC) - age))


Make = Callable[[], Awaitable[Drive]]


@pytest.fixture
async def make(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any], tmp_path: Any,
               pg_dsn: str) -> AsyncIterator[Make]:
    conns: list[asyncpg.Connection] = []

    async def build() -> Drive:
        publish.forget()
        env = tmp_path / "bot.env"
        env.write_text("BOT_TOKEN=1:x\n", encoding="utf-8")
        config["modules"] = {"role_manager": {}, "cbc": {"config": {"command": "/mailing"}},
                             "bot": {"config": {"env_file": str(env)}},
                             "autosup_1_0": {"config": {"accounts": [], "drive_accounts": [ALEX, DMITRY, BOT]}}}
        fake.echo = False
        fake._acct_seq.update({DMITRY: 500, BOT: 9000})
        fake.client(BOT, "bot")
        everyone = (ALEX, DMITRY, BOT)
        fake.add_chat(CBC, "group", "CBC Content", members=everyone)
        fake.add_chat(DEBUG, "group", "asdebug", members=everyone)
        fake.add_chat(DB, "supergroup", "CBC DB", members=everyone)
        fake.add_chat(SRC1, "channel", "Источник", members=everyone)
        fake.chats[SRC1].admins = {ALEX, BOT}
        fake.add_chat(DMITRY, "private", "Dmitry", members=(ALEX,))
        module = Autosup10Module()
        app = await started(app_factory(cfg=config, accounts=everyone, modules=[
            RoleManagerModule(), CBContentModule(), BotModule(), module]))
        directory = app.store.directory
        for chat, role in ((CBC, "cbc"), (DB, "cbcdb"), (DEBUG, "asdebug")):
            directory.set_group(bare_group_id(chat), role)
        directory.users.update({ALEX: "manager", DMITRY: "manager", ADMIN: "admin"})
        await app.db.pool.execute(
            "INSERT INTO cbc.content_targets (code, title, kind, chat_ref, sort, card_tries) "
            "VALUES ('src1', 'Тестовый адрес', 'channel', $1, 9, 99)", str(SRC1))
        card = fake.post(DB, ADMIN, "", media_type="photo")
        await app.db.pool.execute(
            "INSERT INTO cbc.pics (id, media_type, chat_id, src_msg, author, how, card_chat, card_msg) "
            "VALUES ($1, 'photo', $2, 1, 1, 'command', $2, $3)", PIC, DB, card.id_for(ALEX))
        await app.switches.set("cbc4", True, ADMIN)
        await app.switches.set("cbcedit", True, ADMIN)
        conn = await asyncpg.connect(pg_dsn)
        await conn.execute("SET default_transaction_read_only = on")
        conns.append(conn)
        return Drive(app, fake, conn, module)

    yield build
    for conn in conns:
        await conn.close()


async def to_name(d: Drive, who: int) -> int:
    """/start → «Создать рассылку» → «Рассылка» → «Добавить рассылку»; the task that asks the name."""
    menu = await d.step(d.say(who, "/start"), T.menu)
    kind = await d.step(d.click(who, T.create, menu), T.create)
    board = await d.step(d.click(who, T.kind_mail, kind), T.board4_title)
    return await d.step(d.click(who, T.add_mail, board), T.ask_name)


async def approve(d: Drive, who: int, confirm: int, name: str) -> Any:
    """«Утверждаем» once the text is in cbcdb; the run."""
    await wait_for(lambda: d.pool.fetchval(
        "SELECT NOT EXISTS (SELECT 1 FROM outbound_tasks WHERE rule = 'bot.content.forward' AND finished_at IS NULL)"),
        what="the forward")
    await d.step(d.click(who, T.approve, confirm), T.approved)
    return await d.pool.fetchrow("SELECT * FROM cbc.runs WHERE name = $1", name)


async def finish(d: Drive, who: int, link: int, name: str) -> int:
    """From the link to the approval."""
    every = await d.step(d.click(who, T.no_link, link), T.ask_every)
    times = await d.step(d.click(who, T.every["day"], every), T.ask_times)
    assert times
    return await d.step(d.say(who, "15:35"), f"Рассылка «{name}»")


async def test_two_accounts_make_their_mailings_at_the_same_time(make: Make) -> None:
    d = await make()
    await d.on()
    # each step once, though Alex sees its own message only through the echo and Dmitry's is seen by both
    for n, who in enumerate((ALEX, DMITRY), start=1):
        await d.say(who, "/start")
        await asyncio.sleep(1)
        assert await d.pool.fetchval("SELECT count(*) FROM outbound_tasks WHERE rule = 'bot.content.menu'") == n

    asked = await to_name(d, ALEX)
    assert asked
    target_a = await d.step(d.say(ALEX, "Первая"), T.ask_target)
    await to_name(d, DMITRY)
    target_d = await d.step(d.say(DMITRY, "Вторая"), T.ask_target)
    drafts = {r["tg_id"]: r["name"] for r in await d.pool.fetch("SELECT tg_id, name FROM bot_content_drafts")}
    assert drafts == {ALEX: "Первая", DMITRY: "Вторая"}

    # Alex: the text with its formatting as the text №N of CBC has it, then no picture
    bold = [{"_": "MessageEntityBold", "offset": 0, "length": 5}]
    link = {"_": "MessageEntityTextUrl", "offset": 6, "length": 5, "url": "nullink"}
    await d.pool.execute("INSERT INTO cbc.texts (id, plain, entities, chat_id, src_msg, author) "
                         "VALUES (3, 'Бонус **дня**', $1::jsonb, 1, 1, 1)", json.dumps([*bold, link]))
    await d.step(d.click(ALEX, "Тестовый адрес", target_a), T.ask_text)
    pic = await d.step(d.say(ALEX, "", like_text=3), T.ask_pic)
    sent = next(m for m in d.fake.chats[CBC].messages if m.text == "Бонус **дня**")
    assert (sent.sender_id, sent.entities) == (ALEX, bold)  # literally: no markdown is read, no empty link
    link_a = await d.step(d.click(ALEX, T.no_pic, pic), T.ask_link)

    # Dmitry: a picture of CBC with a caption is the text and the picture at once
    await d.step(d.click(DMITRY, "Тестовый адрес", target_d), T.ask_text)
    link_d = await d.step(d.say(DMITRY, "Подпись", pic=PIC), T.ask_link)

    confirm_a = await finish(d, ALEX, link_a, "Первая")
    confirm_d = await finish(d, DMITRY, link_d, "Вторая")
    run_d = await approve(d, DMITRY, confirm_d, "Вторая")
    run_a = await approve(d, ALEX, confirm_a, "Первая")
    assert (run_a["author"], run_a["ctarget"], run_a["plain"], run_a["pic_id"]) == (ALEX, "src1", "Бонус **дня**", None)
    assert (run_d["author"], run_d["ctarget"], run_d["plain"]) == (DMITRY, "src1", "Подпись")
    assert run_d["pic_id"] is not None
    assert await d.pool.fetchval("SELECT count(*) FROM cbc.runs WHERE how = 'content'") == 2

    # a command of CBC is answered once; the own mailings may be stopped and deleted
    for who in (ALEX, DMITRY):
        before = await d.latest()
        await d.say(who, "/cbc list")
        count = "SELECT count(*) FROM outbound_tasks WHERE id > $1 AND rule = 'command.cbc'"
        await wait_for(lambda: d.pool.fetchval(count, before), what="the list")  # noqa: B023
        await asyncio.sleep(1)
        assert await d.pool.fetchval(count, before) == 1
    assert "доставлено" in await d.say(ALEX, "/cbc_stop Вторая")
    await wait_for(lambda: d.pool.fetchval("SELECT state = 'paused' FROM cbc.runs WHERE name = 'Вторая'"),
                   what="stopped")
    assert "доставлено" in await d.say(DMITRY, f"{run_a['id']} отмена")
    await wait_for(lambda: d.pool.fetchval("SELECT state = 'cancelled' FROM cbc.runs WHERE name = 'Первая'"),
                   what="cancelled")
    shown = await AS_cli.bot(d.conn, CBC, 3)
    assert shown.count("— задача") == 3 and "delivered" in shown


async def test_a_press_finds_the_message_of_its_account(make: Make) -> None:
    d = await make()
    await d.on()
    menu = await d.step(d.say(DMITRY, "/start"), T.menu)
    number = {a: next(m.id_for(a) for m in d.fake.chats[CBC].messages if m.text == T.menu) for a in (ALEX, DMITRY, BOT)}
    assert len(set(number.values())) == 3
    kind = await d.step(d.click(DMITRY, T.create), T.create)  # the last message with the button
    assert d.fake.clicks[-1] == (DMITRY, CBC, number[DMITRY], "ct:n")
    # the message was edited: the press by the task of the edit is of the same message; the old button is gone
    await d.refused(d.press_raw(ALEX, "ct:n", menu), "нет кнопки ct:n")
    await d.step(d.click(ALEX, T.kind_mail, kind), T.board4_title)
    assert d.fake.clicks[-1] == (ALEX, CBC, number[ALEX], "ct:km")
    with pytest.raises(SystemExit, match="кнопки «Нет такой» нет"):
        await d.click(ALEX, "Нет такой")

    # two messages with the same text at once: which one is meant is not clear
    assert d.module.services is not None and d.module.services.outbox is not None
    ids = [await d.module.services.outbox(OutboundDraft(
        chat_id=CBC, text="Одинаково", rule="t", sender="bot", dedup_key=f"t:{n}",
        markup={"inline": [[{"text": "Да", "data": "ct:x"}, {"text": "Да", "data": "ct:no"}]]}), "test")
        for n in range(2)]
    await wait_for(lambda: sum(m.text == "Одинаково" for m in d.fake.chats[CBC].messages) == 2, what="two messages")
    await wait_for(lambda: d.pool.fetchval("SELECT count(*) = 2 FROM outbound_tasks WHERE rule = 't' "
                                           "AND status = 'delivered'"), what="both final")
    clicks = len(d.fake.clicks)
    await d.refused(d.press_raw(ALEX, "ct:x", ids[0] or 0), "два одинаковых сообщения")
    with pytest.raises(SystemExit, match="несколько таких кнопок"):
        await d.click(ALEX, "Да")
    # after a restart the memory is empty
    d.module.seen = AS_drive.Seen()
    await d.refused(d.press_raw(ALEX, "ct:ka", kind), "начните с /start")
    assert len(d.fake.clicks) == clicks


async def test_what_the_drive_may_not_do_in_cbc(make: Make) -> None:
    d = await make()
    old = await d.run(DMITRY, "Старая", timedelta(minutes=5))
    await d.on()
    theirs = await d.run(WRITER, "Чужая")
    twin = await d.run(WRITER, "Общая")
    mine = await d.run(DMITRY, "общая")
    assert twin != mine

    # the commands: only those of the list, however they are written
    for text in ("/cbc 3.0", "/CBC  4.0", "/cbc@some_bot addtext", " /cbc edit on", "/rac", "/RAC@bot", "/drive on",
                 "/r`a`c", "/cbc 15.07 12:00 1", "/cbc чтоугодно", "/cbc_new", "/rac,", "scam 1", "/obx reset all"):
        await d.refused(d.say(ALEX, text), "команда")
    await d.refused(d.say(ALEX, "/cbc addpic", pic=PIC), "команда")  # a caption too
    for text in ("да", "Нет."):
        await d.refused(d.say(ALEX, text), "подтвердить чужую")

    # the mailings of others and those of before /drive on
    for run, name in ((old, "Старая"), (theirs, "Чужая")):
        for text in (f"/cbc send {run}", f"/CBC@bot  del #{run}", f"/cbc_stop {run}", f"/cbc_start №{run}",
                     f"/cbc_del {name.upper()}", f"/cbc_del «{name}»", f"{run} отмена", f"№ {run} ОТМЕНА",
                     f"{'0' * 20}{run} отмена"):
            await d.refused(d.say(DMITRY, text), "трогать нельзя")
    await d.refused(d.say(DMITRY, "/cbc_del общая"), "трогать нельзя")  # the name of two: one is not own
    assert await d.pool.fetchval("SELECT count(*) FROM cbc.runs WHERE state = 'queued' AND cancel_req IS NULL") == 4

    # the buttons: the addresses, the source, the edit of a mailing of others
    menu = await d.step(d.say(ALEX, "/start"), T.menu)
    await d.refused(d.click(ALEX, T.add_source, menu), "меняет адреса")
    await d.refused(d.press_raw(ALEX, "ck:1", menu), "только кнопки Content")
    kind = await d.step(d.click(ALEX, T.create, menu), T.create)
    target = await d.step(d.click(ALEX, T.kind_once, kind), T.ask_target)
    for title, code in (("RUCASH Bot", "rucash_bot"), ("RUCASH Promo #4", "promo4")):
        await d.refused(d.click(ALEX, title, target), f"адрес {code} не разрешён")
        for press in ("t", "tm"):
            await d.refused(d.press_raw(ALEX, f"ct:{press}:{code}", target), f"адрес {code} не разрешён")
    await d.refused(d.press_raw(ALEX, f"ct:ed:{theirs}", target), "трогать нельзя")
    await d.refused(d.press_raw(ALEX, f"ct:ed:{old}", target), "трогать нельзя")

    # «Утверждаем»: the draft of the account itself, its address, the mailing it edits
    await d.refused(d.press_raw(ALEX, "ct:ok", target), "нет черновика")
    put = ("INSERT INTO bot_content_drafts (tg_id, step, target, chat_id, edit_run) VALUES ($1, $2, $3, $4, $5) "
           "ON CONFLICT (tg_id) DO UPDATE SET step = EXCLUDED.step, target = EXCLUDED.target, "
           "chat_id = EXCLUDED.chat_id, edit_run = EXCLUDED.edit_run")
    await d.pool.execute(put, DMITRY, "confirm", "src1", CBC, None)  # of the other account: does not help Alex
    await d.refused(d.press_raw(ALEX, "ct:ok", target), "нет черновика")
    await d.pool.execute(put, ALEX, "confirm", "src1", DB, None)  # of another chat
    await d.refused(d.press_raw(ALEX, "ct:ok", target), "нет черновика")
    for code in ("rucash_bot", "promo4"):
        await d.pool.execute(put, ALEX, "confirm", code, CBC, None)
        await d.refused(d.press_raw(ALEX, "ct:ok", target), f"адрес черновика {code}")
    await d.pool.execute(put, ALEX, "confirm", "src1", CBC, theirs)
    await d.refused(d.press_raw(ALEX, "ct:ok", target), "трогать нельзя")
    await d.pool.execute(put, ALEX, "source", "", CBC, None)
    await d.refused(d.say(ALEX, "@some_channel"), "Добавить источник")
    await d.pool.execute("DELETE FROM bot_content_drafts")

    # a picture that is not there, an empty message, a bot as the writer
    await d.refused(d.say(ALEX, "", pic=99), "нет карточки")
    d.fake.kick(DMITRY, DB)
    await wait_for(lambda: DMITRY not in d.app._chats().get(DB, ([], None))[0], what="Dmitry is out of cbcdb")
    await d.refused(d.say(DMITRY, "", pic=PIC), "нет в группе cbcdb")
    await d.refused(d.say(ALEX, "  "), "пустое")
    await d.refused(d.say(BOT, "/start"), "бот")

    # what is allowed: no such mailing, the own one by its number, a name in Cyrillic with «/»
    for text in ("/cbc_del 999", "/cbc_stop Нет такой", f"/cbc_del {mine}", "/тест", "/cbc_time_help"):
        assert "доставлено" in await d.say(DMITRY, text)
    await wait_for(lambda: d.pool.fetchval("SELECT state = 'cancelled' FROM cbc.runs WHERE id = $1", mine),
                   what="deleted")


async def test_the_switch(make: Make) -> None:
    d = await make()
    assert not d.app.switches.is_on("drive")  # off by default
    await d.refused(d.say(ALEX, "/start"), "выключен: /drive on")
    await d.refused(d.press_raw(ALEX, "ct:n", 1), "выключен: /drive on")
    # the private dialog of the two accounts and asdebug do not depend on it, and go as before: origin system
    assert "доставлено" in await d.say(ALEX, "как пополнить?", DMITRY)
    assert "доставлено" in await d.say(DMITRY, "карточка", DEBUG)
    assert not await d.pool.fetchval("SELECT count(*) FROM outbound_tasks WHERE as_human")
    await d.refused(d.say(ALEX, "x", DEBUG, pic=PIC), "только в группе cbc")

    d.fake.post(CBC, WRITER, "/drive on")  # no role: the chat gets nothing
    d.fake.post(CBC, ADMIN, "/drive")
    await wait_for(lambda: [t for _, c, t, _ in d.fake.sent if c == CBC], what="the state")
    d.fake.post(CBC, ADMIN, "/drive on")
    await wait_for(lambda: d.app.switches.is_on("drive"), what="on")
    await wait_for(lambda: len([t for _, c, t, _ in d.fake.sent if c == CBC]) == 2, what="the answer")
    texts = [t for _, c, t, _ in d.fake.sent if c == CBC]
    assert texts[0].startswith("AS1: тестовый привод в cbc выключен\n")
    assert texts[1] == "AS1: тестовый привод в cbc включён"
    assert "доставлено" in await d.say(ALEX, "/start")
    await d.on(False)
    await d.refused(d.say(ALEX, "/start"), "выключен: /drive on")


async def test_a_bad_row_does_not_stop_the_others(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    d = await make()
    real = AS_drive._row_draft

    async def broken(mod: Any, row: Any) -> Any:
        if row["text"] == "сбой":
            raise RuntimeError("broken row")
        return await real(mod, row)

    monkeypatch.setattr(AS_drive, "_row_draft", broken)
    bad, good = await asyncio.gather(d.say(ALEX, "сбой", DEBUG), other(d))
    assert "broken row" in bad and "доставлено" in good


async def other(d: Drive) -> str:
    drive_id = await d.pool.fetchval("INSERT INTO as1_drive (account_id, chat_id, text) VALUES ($1, $2, 'после') "
                                     "RETURNING id", ALEX, DEBUG)
    while not (row := await d.pool.fetchrow("SELECT * FROM as1_v_drive WHERE id = $1", drive_id))["done_at"]:
        await asyncio.sleep(0.1)
    return "доставлено" if row["error"] is None else str(row["error"])


def test_the_same_reading_of_cancel_as_the_bot() -> None:
    assert (AS_drive.CANCEL.pattern, AS_drive.CANCEL.flags) == (BOT_content.CANCEL.pattern, BOT_content.CANCEL.flags)


def test_seen_takes_the_nearest_and_refuses_a_doubt() -> None:
    seen = AS_drive.Seen()
    for msg_id, at in ((1, 100.0), (2, 106.0), (3, 130.0), (4, 130.5)):
        seen.add(ALEX, CBC, msg_id, at, "**меню**")
    seen.add(DMITRY, CBC, 77, 100.0, "меню")
    assert seen.find(ALEX, CBC, "меню", 100.4) == 1 and seen.find(ALEX, CBC, "меню", 106.1) == 2
    assert seen.find(DMITRY, CBC, "меню", 100.4) == 77
    for at in (103.0, 130.1, 118.0):  # between two, two at once, too far
        with pytest.raises(AS_drive.Refused):
            seen.find(ALEX, CBC, "меню", at)
    for n in range(AS_drive.KEEP):
        seen.add(ALEX, CBC, 1000 + n, 500.0, "другое")
    with pytest.raises(AS_drive.Refused):
        seen.find(ALEX, CBC, "меню", 100.4)  # only the last ones are kept
