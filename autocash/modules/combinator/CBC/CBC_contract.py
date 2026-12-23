"""The contract of CBC (D-ARCH-4): Content of the bot (D-BOT-10).

The bot makes mailings of CB Content without /cbc: an address (`cbc.content_targets`), a picture from the dialog of
the bot (or none), a text with its formatting, a link, a schedule. Each one is a run of CBC (`how = 'content'`, kind
post) that is made confirmed (state queued): CBC sends it as any post (`CBC_module._tick`), its picture gets a card in
cbcdb from the dialog of the bot (`_cards`), «N отмена» in the bot asks CBC to take it off (`cancel_req`).

    targets(pool) / target(pool, code)       the addresses, in their order
    compose(target, plain, entities, link)   the text as it goes: to the bot - the link on «Участвовать» if the text
                                             has it; to a channel - the button «Участвовать»; the links by emoji
                                             (`links_by_emoji`, CBC_links) are parts of the text anywhere
    pics(pool, n) / pic_card(pool, id)       the pictures of CBC to choose from; the card of one (for a preview)
    design_series(svc) / design_card(pool, series)  «Актуал матч» (D-CBC-19): the series to choose from; the card of
                                             the picture a send would take now
    texts(pool, n) / text(pool, id)          the texts of CBC to choose from; one with its formatting
    links(pool, n) / link(pool, run_id)      the links of the mailings of CBC (the newest, no repeats); one of them
    add_text / add_pic / add_link            «Добавить источник»: a text, a picture, a link of CB Content
                                             (each gets a card in cbcdb)
    add_source(pool, svc, ...)               a new address of Content: registered as typed, looked for (10 s here, then
                                             by CBC); it can be chosen once it is found (`Target.ready`)
    channel_ready(pool, svc, code)           Content 3.0: a bot of the pool publishes there and a user account edits
                                             (None - not a channel)
    db_group(svc) / add_forwarded_text(...)  Content 3.0: cbcdb; a text forwarded there is a text of CBC (its card)
    create(pool, ...)                        the run (and the picture); its number and first moment
    cancel(pool, run_id, author)             «N отмена»: CBC takes the run off at its next tick
    content_runs(pool)                       the mailings of Content not finished: the list of the bot
    is_v4(svc) / rule / mailings             Content 4.0 (D-CBC-18): is it on; the regularity (CBC_rule); the named
                                             mailings and their commands (CBC_mailings)
    edit / change(pool, ...)                 a mailing edited in the bot (CBC_edit, D-CBC-20)
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

import asyncpg

from autocash.modules.combinator.CBC import CBC_design as design
from autocash.modules.combinator.CBC import CBC_edit as edit
from autocash.modules.combinator.CBC import CBC_links as links_by_emoji
from autocash.modules.combinator.CBC import CBC_mailings as mailings
from autocash.modules.combinator.CBC import CBC_publish as P
from autocash.modules.combinator.CBC import CBC_rule as rule  # noqa: F401 - a part of the contract
from autocash.modules.combinator.CBC import CBC_sources as S
from autocash.modules.combinator.CBC.CBC_text import (
    DAILY,
    NULLINK,
    ONCE,
    RULE,
    TEXT_URL,
    URL,
    WEEKLY,
    When,
    describe,
    fill,
    first_line,
    first_moment,
    prepare_text,
    units,
)

HOW = "content"
BUTTON = "Участвовать"  # the word that is the link: a button of a channel, a word of the text to the bot
KINDS = (ONCE, DAILY, WEEKLY, RULE)
_WORD = re.compile(BUTTON, re.IGNORECASE)
Entities = list[dict[str, Any]]


@dataclass(frozen=True, slots=True)
class Target:
    code: str
    title: str
    kind: str  # bot | channel
    chat_ref: str
    link: str | None
    ready: bool = True  # False: an address added in the bot that is not found yet (⚠️), it cannot be chosen


@dataclass(frozen=True, slots=True)
class Composed:
    plain: str  # as kept: the link of the text is `nullink` (CBC fills it at the send)
    entities: Entities
    link: str | None  # the link put into the text (to the bot)
    button_url: str | None  # the link of the button (to a channel)
    src_entities: Entities = field(default_factory=list)  # as typed, before the links
    elinks: links_by_emoji.ELinks = field(default_factory=list)  # the links by emoji, in `entities` already

    def shown(self) -> tuple[str, Entities]:
        """The text exactly as it goes out."""
        if self.link is None:
            return self.plain, list(self.entities)
        text, entities, _ = fill(self.plain, self.entities, self.link)
        return text, entities


@dataclass(frozen=True, slots=True)
class Schedule:
    kind: str  # once | daily | weekly | rule
    clock: tuple[str, ...]  # hh:mm
    on: date | None = None  # once
    day: int | None = None  # weekly: 0 (mon) .. 6
    rule: dict[str, Any] | None = None  # rule: made by CBC_rule.build

    def when(self) -> When:
        return When(self.kind, day=self.day, on=self.on, rule=self.rule)

    def describe(self) -> str:
        return describe(self.when(), self.clock, None)


@dataclass(frozen=True, slots=True)
class Created:
    run_id: int
    run_at: datetime
    pic_id: int | None


def _target(row: Any) -> Target:
    return Target(row["code"], row["title"], row["kind"], row["chat_ref"], row["link"], row["status"] == "ok")


def is_v4(svc: Any) -> bool:
    """The flow 4.0 of Content is on (/cbc 4.0)."""
    return svc is not None and bool(svc.switches.is_on(mailings.SWITCH))


async def channel_ready(pool: Any, svc: Any, code: str) -> tuple[bool, str] | None:
    """Content 3.0 (D-BOT-12): (a bot of the pool may publish in the channel and a user account may edit its posts,
    the title); None - the address is not a channel."""
    tgt = await target(pool, code)
    if tgt is None or tgt.kind != "channel" or not tgt.chat_ref.lstrip("-").isdigit():
        return None
    return (await P.admins(svc, int(tgt.chat_ref))).ready, tgt.title


def db_group(svc: Any) -> int | None:
    """cbcdb: the first group with the role cbcdb the pool is in."""
    rt = svc.runtime()
    for chat in sorted(svc.chats()):
        if chat < 0 and rt.group_role(chat) == "cbcdb":
            return int(chat)
    return None


async def add_forwarded_text(pool: Any, *, author: int, plain: str, entities: Entities, chat: int, msg: int,
                             card: tuple[int, int], title: str | None = None) -> int | None:
    """Content 3.0: a text forwarded to cbcdb as it was written (custom emoji too) is a text of CBC whose card is
    that very message (CBC makes no card of its own); None - no text."""
    if not plain.strip():
        return None
    for attempt in range(5):
        try:
            return int(await pool.fetchval(
                "INSERT INTO cbc.texts (id, plain, entities, links, words, chat_id, src_msg, author, how, card_chat, "
                f"card_msg, title) SELECT {_free('cbc.texts')}, $1, $2::jsonb, 0, 0, $3, $4, $5, $6, $7, $8, $9 "
                "RETURNING id",
                plain, json.dumps(entities, ensure_ascii=False), chat, msg, author, HOW, card[0], card[1], title))
        except asyncpg.UniqueViolationError:
            if attempt == 4:
                raise
    raise AssertionError("unreachable")


def address_of(text: str) -> str | None:
    """«Добавить источник»: «@name» or digits and spaces (a TGID) is an address of Content, else None."""
    return S.address_of(text)


async def targets(pool: Any) -> list[Target]:
    rows = await pool.fetch("SELECT * FROM cbc.content_targets WHERE active ORDER BY sort, code")
    return [_target(r) for r in rows]


async def target(pool: Any, code: str) -> Target | None:
    row = await pool.fetchrow("SELECT * FROM cbc.content_targets WHERE code = $1 AND active", code)
    return _target(row) if row is not None else None


def compose(tgt: Target, plain: str, entities: Entities, link: str | None,
            elinks: links_by_emoji.ELinks | None = None) -> Composed:
    """The text of a mailing (customer 2026-12-15, 2026-12-23): no link («-») - as it is; to a channel or a group - a
    button with the link; to the bot - no button and nothing added: «Участвовать» of the text, if it is there, becomes
    the link (a link already on it goes). The links of a text of CBC (`nullink`) get the link too; with no link they
    are words. The links by emoji (`elinks`) are put on their parts of the text and give no button."""
    src, by_emoji = [dict(e) for e in entities], list(elinks or [])
    ents = [dict(e) for e in entities]

    def made(ents: Entities, button: str | None) -> Composed:
        return Composed(plain, links_by_emoji.apply(plain, ents, by_emoji), link, button, src, by_emoji)

    if link is None:
        return made([e for e in ents if not (e.get("_") == TEXT_URL and e.get("url") == NULLINK)], None)
    if tgt.kind == "channel":
        return made(ents, link)
    for m in _WORD.finditer(plain):
        start, length = units(plain[:m.start()]), units(m.group(0))
        ents = [e for e in ents if not (e.get("_") in (TEXT_URL, URL) and int(e["offset"]) < start + length
                                        and int(e["offset"]) + int(e["length"]) > start)]
        ents.append({"_": TEXT_URL, "offset": start, "length": length, "url": "nullink"})
    return made(ents, None)


def link_has_place(composed: Composed) -> bool:
    """False: the link goes nowhere - no button (a bot) and no word of the text for it."""
    return composed.link is None or composed.button_url is not None or fill(
        composed.plain, composed.entities, composed.link)[2] > 0


# ---- what CBC has: the choice of the steps ------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Item:
    id: int  # the number of the picture / the text; for a link - the run that has it
    label: str  # the name or the first line of a text, the media type of a picture, the link
    title: str | None = None  # the name of a picture (Content 4.0)


async def pics(pool: Any, n: int) -> list[Item]:
    """The pictures with a card in cbcdb (a send takes them from there), the newest first."""
    rows = await pool.fetch("SELECT id, media_type, title FROM cbc.pics WHERE card_msg IS NOT NULL AND how <> $2 "
                            "ORDER BY id DESC LIMIT $1", n, design.HOW)
    return [Item(int(r["id"]), r["media_type"] or "", r["title"]) for r in rows]


async def pic_card(pool: Any, pic_id: int) -> tuple[int, int] | None:
    """(the chat, the message) of the card of a picture in cbcdb."""
    row = await pool.fetchrow("SELECT card_chat, card_msg FROM cbc.pics WHERE id = $1 AND card_msg IS NOT NULL",
                              pic_id)
    return (int(row["card_chat"]), int(row["card_msg"])) if row is not None else None


def design_series(svc: Any) -> list[str]:
    """«Актуал матч»: the series, when the pool is in a group with the role cbc_design; else none."""
    if svc is None:
        return []
    rt = svc.runtime()
    if not any(chat < 0 and rt.group_role(chat) == design.ROLE for chat in svc.chats()):
        return []
    return sorted(design.SERIES)


async def design_card(pool: Any, series: str) -> tuple[int, int] | None:
    """(the chat, the message) of the card of the picture a send would take now; None - the next one is waited for."""
    row = await design.fresh(pool, series)
    return (int(row["card_chat"]), int(row["card_msg"])) if row is not None and row["card_msg"] is not None else None


async def design_last(pool: Any, series: str) -> tuple[tuple[int, int], str] | None:
    """(the card, the file name) of the last picture of the series, a used one too: only to be shown in a preview."""
    row = await design.latest(pool, series)
    return ((int(row["card_chat"]), int(row["card_msg"])), str(row["file_name"])) if row is not None else None


async def texts(pool: Any, n: int) -> list[Item]:
    rows = await pool.fetch("SELECT id, coalesce(title, plain) AS plain FROM cbc.texts ORDER BY id DESC LIMIT $1", n)
    return [Item(int(r["id"]), first_line(r["plain"] or "")) for r in rows]


async def text(pool: Any, text_id: int) -> tuple[str, Entities] | None:
    """A text of CBC with its formatting; its links are `nullink` (the link of the mailing goes there)."""
    row = await pool.fetchrow("SELECT plain, entities FROM cbc.texts WHERE id = $1", text_id)
    if row is None:
        return None
    ents = json.loads(row["entities"]) if isinstance(row["entities"], str) else row["entities"]
    return row["plain"] or "", list(ents or [])


async def links(pool: Any, n: int) -> list[Item]:
    """The links of CB Content (`cbc.links`: those of the mailings before, those added in the bot), the newest first."""
    rows = await pool.fetch("SELECT id, url FROM cbc.links ORDER BY created_at DESC, id DESC LIMIT $1", n)
    return [Item(int(r["id"]), r["url"]) for r in rows]


async def link(pool: Any, link_id: int) -> str | None:
    value = await pool.fetchval("SELECT url FROM cbc.links WHERE id = $1", link_id)
    return str(value) if value else None


# ---- «Добавить источник» -------------------------------------------------------------------------------------------
async def add_text(pool: Any, *, author: int, plain: str, entities: Entities, chat: int, msg: int,
                   title: str | None = None) -> int | None:
    """A text of CB Content as /cbc addtext keeps it (the links are `nullink`, &a part& a link, УЧАСТВОВАТЬ a link
    when there is none); None - there is no text. Its card in cbcdb is made by CBC."""
    prepared = prepare_text(plain, entities)
    if prepared is None:
        return None
    new_plain, new_entities, links_count, words = prepared
    for attempt in range(5):
        try:
            return int(await pool.fetchval(
                "INSERT INTO cbc.texts (id, plain, entities, links, words, chat_id, src_msg, author, how, title) "
                f"SELECT {_free('cbc.texts')}, $1, $2::jsonb, $3, $4, $5, $6, $7, $8, $9 RETURNING id",
                new_plain, json.dumps(new_entities, ensure_ascii=False), links_count, words, chat, msg, author, HOW,
                title))
        except asyncpg.UniqueViolationError:
            if attempt == 4:
                raise
    raise AssertionError("unreachable")


async def add_pic(pool: Any, *, author: int, bot_id: int, chat: int, msg: int, media_type: str) -> int:
    """A picture of CB Content from the dialog of the bot: its card in cbcdb is read there by CBC."""
    for attempt in range(5):
        try:
            return int(await pool.fetchval(
                "INSERT INTO cbc.pics (id, media_type, chat_id, src_msg, author, how, src_account) "
                f"SELECT {_free('cbc.pics')}, $1, $2, $3, $4, $5, $6 RETURNING id",
                media_type or "photo", chat, msg, author, HOW, bot_id))
        except asyncpg.UniqueViolationError:
            if attempt == 4:
                raise
    raise AssertionError("unreachable")


async def add_link(pool: Any, *, author: int, url: str) -> tuple[int, bool]:
    """A link of CB Content: (its number, True if it is new)."""
    row = await pool.fetchrow("INSERT INTO cbc.links (url, author, how) VALUES ($1, $2, $3) "
                              "ON CONFLICT (url) DO NOTHING RETURNING id", url, author, HOW)
    if row is not None:
        return int(row["id"]), True
    return int(await pool.fetchval("SELECT id FROM cbc.links WHERE url = $1", url)), False


@dataclass(frozen=True, slots=True)
class Added:
    state: str  # found | check | exists
    what: str  # бот | канал | группа (found, exists); '' while it is looked for
    title: str
    code: str
    ready: bool


async def add_source(pool: Any, svc: Any, *, author: int, raw: str, wait_s: float = S.FIRST_LOOK_S) -> Added:
    """A new address of Content (`raw`: «@name» or the digits of a TGID, see `CBC_sources.address_of`). Registered as
    typed; looked for `wait_s` seconds (the base, then the accounts of the pool); not found - it stays «⚠️» and CBC
    goes on looking."""
    reg = await S.register(pool, author, raw)
    if reg.exists:
        return Added("exists", reg.what or "", reg.title, reg.code, reg.ready)
    try:
        found = await asyncio.wait_for(S.scan(pool, svc, reg.code, raw), wait_s)
    except TimeoutError:
        found = None
    if found is not None:
        return Added("found", found.what, found.title, reg.code, True)
    return Added("check", "", reg.title, reg.code, False)


def _free(table: str) -> str:
    return (f"coalesce((SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM {table} WHERE id = 1)), "
            f"(SELECT min(t.id) + 1 FROM {table} t WHERE NOT EXISTS (SELECT 1 FROM {table} u WHERE u.id = t.id + 1)))")


# The smallest free number of a picture (as CBC gives it, D-CBC-9); CBC writes under its own lock, so a clash with it
# is retried.
_FREE_PIC = ("coalesce((SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM cbc.pics WHERE id = 1)), "
             "(SELECT min(t.id) + 1 FROM cbc.pics t "
             "WHERE NOT EXISTS (SELECT 1 FROM cbc.pics u WHERE u.id = t.id + 1)))")


async def _own_pic(conn: Any, pic: tuple[int, int, str], author: int, bot_id: int, title: str | None) -> int:
    return int(await conn.fetchval(
        "INSERT INTO cbc.pics (id, media_type, chat_id, src_msg, author, how, src_account, title) "
        f"SELECT {_FREE_PIC}, $1, $2, $3, $4, $5, $6, $7 RETURNING id",
        pic[2] or "photo", pic[0], pic[1], author, HOW, bot_id, title))


async def _keep_link(conn: Any, url: str | None, author: int) -> None:
    """The link of a mailing is a link of CB Content."""
    if url:
        await conn.execute("INSERT INTO cbc.links (url, author, how) VALUES ($1, $2, $3) "
                           "ON CONFLICT (url) DO NOTHING", url, author, HOW)


async def change(pool: Any, run_id: int, *, author: int, bot_id: int, composed: Composed,
                 pic: tuple[int, int, str] | None, pic_id: int | None, pic_src: str | None,
                 pic_title: str | None = None) -> bool:
    """A mailing gets a new picture, text and links (as in `create`) at the next tick of CBC; False - it is over."""
    for attempt in range(5):
        try:
            async with pool.acquire() as conn, conn.transaction():
                values = {"plain": composed.plain, "entities": composed.entities, "link": composed.link,
                          "src_entities": composed.src_entities, "elinks": composed.elinks,
                          "button_url": composed.button_url, "pic_id": pic_id, "pic_src": pic_src}
                if not await edit.ask(conn, run_id, author, values):
                    return False
                if pic is not None:
                    values["pic_id"] = own = await _own_pic(conn, pic, author, bot_id, pic_title)
                    await conn.execute("UPDATE cbc.pics SET run_id = $2 WHERE id = $1", own, run_id)
                    await edit.ask(conn, run_id, author, values)
                await _keep_link(conn, composed.link, author)
                return True
        except asyncpg.UniqueViolationError:
            if attempt == 4:
                raise
    raise AssertionError("unreachable")


async def create(pool: Any, *, author: int, bot_id: int, tgt: Target, composed: Composed, schedule: Schedule,
                 pic: tuple[int, int, str] | None, now: datetime, tz: str = "Europe/Moscow",
                 pic_id: int | None = None, name: str | None = None, pic_title: str | None = None,
                 pic_src: str | None = None) -> Created:
    """The run of a mailing, made confirmed; `pic` - (the dialog, the message, its media type) in the dialog of the
    bot `bot_id`, or `pic_id` - a picture of CBC, or `pic_src` - a series of «Актуал матч» (D-CBC-19). The first
    moment is the nearest of the schedule (the current minute counts)."""
    if schedule.kind not in KINDS:
        raise ValueError(f"unknown schedule {schedule.kind!r}")
    _, moment = first_moment(schedule.when(), schedule.clock, now, tz)
    for attempt in range(5):
        try:
            async with pool.acquire() as conn, conn.transaction():
                own = None
                if pic is not None:
                    own = await _own_pic(conn, pic, author, bot_id, pic_title)
                run_id = await conn.fetchval(
                    "INSERT INTO cbc.runs (trace_id, kind, chat_id, cmd_msg_id, cmd_account_id, author, command, "
                    "state, how, sched, sday, son, clock, run_at, plain, entities, pic_id, ctarget, button_url, "
                    "link, confirmed_by, name, rule, pic_src, src_entities, elinks) "
                    "VALUES ($1::uuid, 'post', $2, 0, $3, $2, '', 'queued', "
                    "$4, $5, $6, $7, $8, $9, $10, $11::jsonb, $12, $13, $14, $15, $2, $16, $17::jsonb, $18, "
                    "$19::jsonb, $20::jsonb) "
                    "RETURNING id",
                    str(uuid.uuid4()), author, bot_id, HOW, schedule.kind, schedule.day, schedule.on,
                    list(schedule.clock), moment.at, composed.plain, json.dumps(composed.entities, ensure_ascii=False),
                    own if own is not None else pic_id, tgt.code, composed.button_url, composed.link,
                    name, json.dumps(schedule.rule) if schedule.rule is not None else None, pic_src,
                    json.dumps(composed.src_entities, ensure_ascii=False),
                    json.dumps(composed.elinks, ensure_ascii=False))
                if own is not None:
                    await conn.execute("UPDATE cbc.pics SET run_id = $2 WHERE id = $1", own, run_id)
                await _keep_link(conn, composed.link, author)
                return Created(int(run_id), moment.at, own if own is not None else pic_id)
        except asyncpg.UniqueViolationError:
            if attempt == 4:
                raise
    raise AssertionError("unreachable")


async def cancel(pool: Any, run_id: int, author: int) -> str:
    """«N отмена»: "ok" - CBC takes it off at its next tick; "missing" - no such mailing of Content; "closed" - it
    is over already."""
    row = await pool.fetchrow("SELECT state, closed FROM cbc.runs WHERE id = $1 AND how = $2", run_id, HOW)
    if row is None:
        return "missing"
    if row["closed"] or row["state"] in ("done", "failed", "cancelled"):
        return "closed"
    await pool.execute("UPDATE cbc.runs SET cancel_req = $2 WHERE id = $1 AND cancel_req IS NULL", run_id, author)
    return "ok"


@dataclass(frozen=True, slots=True)
class ContentRun:
    run_id: int
    target: str  # the title of the address
    schedule: str
    run_at: datetime
    picture: bool
    first_line: str
    author: int
    name: str | None = None  # a mailing of Content 4.0
    paused: bool = False  # /cbc_stop
    regular: bool = True  # False: once
    editable: bool = True  # False: made by /cbc, not in the bot


async def content_runs(pool: Any) -> list[ContentRun]:
    rows = await pool.fetch(
        "SELECT r.id, r.sched, r.sday, r.son, r.clock, r.run_at, r.pic_id, r.pic_src, r.plain, r.author, "
        "r.name, r.rule, r.state, r.mail_req, r.how, "
        "coalesce(t.title, r.ctarget, 'бот кассы (/cbc)') AS title FROM cbc.runs r "
        "LEFT JOIN cbc.content_targets t ON t.code = r.ctarget "
        "WHERE (r.how = $1 OR r.kind = 'post') AND r.state IN ('queued', 'paused') AND r.cancel_req IS NULL "
        "ORDER BY r.id", HOW)
    out = []
    for r in rows:
        when = When(r["sched"] or ONCE, day=r["sday"], on=r["son"], rule=json.loads(r["rule"]) if r["rule"] else None)
        out.append(ContentRun(int(r["id"]), r["title"] or "?", describe(when, tuple(r["clock"] or ()), None),
                              r["run_at"], r["pic_id"] is not None or r["pic_src"] is not None,
                              first_line(r["plain"] or ""), int(r["author"]),
                              r["name"], mailings.is_paused(r), when.kind != ONCE, r["how"] == HOW))
    return out
