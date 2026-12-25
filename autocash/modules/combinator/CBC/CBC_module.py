"""CBC: CB Content - a channel post goes to the bot inside a ready text (CBC_readme.md, D-CBC-1..12).

    /cbc addtext | addpic        the next message of the author becomes text №N (links -> nullink; without links
                                 every УЧАСТВОВАТЬ becomes one) | picture №N (D-CBC-12)
    /cbc <date> <time> N [P]     then forward a post of the channel: at that time the bot gets text N, nullink
                                 replaced by the link of the post, with picture P, and /mailing as an answer to
                                 it; without P CBC first asks «публикуем без изображения?» (D-CBC-11, D-CBC-12)
    /cbc addtime N hh:mm, ...    the standard time stN | /cbc time list
    /cbc help                    the commands;  /cbc info [topic]: instructions step by step (D-CBC-15)
    /cbc text list | text N      the templates | one whole (D-CBC-9);  /cbc pic list
    /cbc deltext N | delpic N    a text | a picture is deleted, with its card; its number goes to the next one
    /cbc list | del N            the queue of sending | a run out of it

Works in a group with the role `cbc`, for staff. The group with the role `cbcdb` is the base: a card for every
text and picture (the card of a picture IS where it is kept), a message sent or forwarded there becomes a text
or a picture, its commands (texts and pictures only) and their answers are deleted after 3 minutes (D-CBC-12).
The submodule of the Combinator: one account, a chain of Outbox steps, a report that answers the command; its
data live apart in the schema `cbc` (D-CBC-2). Its Outbox tasks have the lowest priority, 10 (D-CBC-11).

  1. `express` (the Gateway hook): posts of the channel and messages of cbc / cbcdb groups go to cbc.posts /
     cbc.inbox, raw (plain text + entities); the core reads none of them (policy ignore / presence);
  2. `handle` (command.cbc): rights, the group, the command; a row in cbc.runs with a copy of the template;
     a mistake is answered at once;
  3. `periodic`: ask -> wait -> (addtext) done | (addpic) queued: its card -> done | (post) queued: one send at a
     time, `run_at` the moment of the current one -> done / failed (once) | cancelled (/cbc del); messages sent
     to cbcdb become runs; cards of texts are made; the message taken from a group is deleted; the report
     answers the command and is edited to the current state (in cbcdb: a new message, deleted after 3 min).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from autocash.core import logcard
from autocash.core.alerts import as_card
from autocash.core.commands.rights import deny
from autocash.core.directory import COMMAND_ROLE, STAFF
from autocash.core.outbox.OBX_tasks import OutboundDraft, chain_step
from autocash.core.telegram.api import FloodWait, RawEvent, TelegramError
from autocash.core.trace.codes import Reason, Status
from autocash.modules.api import Context, Event, Module, Services
from autocash.modules.combinator.CBC import CBC_bank as bank
from autocash.modules.combinator.CBC import CBC_design as design
from autocash.modules.combinator.CBC import CBC_edit as edit
from autocash.modules.combinator.CBC import CBC_mailings as mailings
from autocash.modules.combinator.CBC import CBC_publish as publish
from autocash.modules.combinator.CBC import CBC_send as sending
from autocash.modules.combinator.CBC import CBC_sources as sources
from autocash.modules.combinator.CBC.CBC_contest import build as contest_build
from autocash.modules.combinator.CBC.CBC_contest import first_emoji, pick, winners_of
from autocash.modules.combinator.CBC.CBC_info import answer as info_answer
from autocash.modules.combinator.CBC.CBC_text import (
    ADDPIC,
    ADDTEXT,
    ADDTIME,
    DB_KINDS,
    DEL,
    DELPIC,
    DELTEXT,
    EDIT,
    EMOJI,
    FLOW,
    HELP,
    HELP_TEXT,
    INFO,
    LIST,
    ONCE,
    PIC_LIST,
    POST,
    RULE,
    SEND,
    TEXT,
    TEXT_LIST,
    TIME_LIST,
    WATCH,
    YES,
    CommandError,
    Order,
    When,
    answer_of,
    channel_ref,
    describe,
    fill,
    first_line,
    first_moment,
    listing,
    matches_trigger,
    message_link,
    next_moment,
    parse,
    post_link,
    prepare_text,
    shown,
    text_list,
    watch_moment,
    watch_timing,
    with_header,
)

log = logging.getLogger(__name__)

PREFIX = "CBC"
NAME = "cbc"
COMMAND = "cbc"
ROLE = "cbc"  # the work group (D-CBC-1)
DB_ROLE = "cbcdb"  # the base group: cards of texts and pictures (D-CBC-12)
ADDS = (ADDTEXT, ADDPIC)
OPEN = ("ask", "wait", "confirm", "queued", "paused")
FINAL = ("done", "failed", "cancelled")
PRIORITY = 10  # the lowest priority of the Outbox: the tasks of CBC (customer, 2026-11-26) but its posts
POST_PRIORITY = 2  # the posts and their commands: second in importance (customer, 2026-12-25)
POST_RULES = frozenset({"cbc.post", "cbc.command", "cbc.content", "cbc.content.edit", "cbc.content.delete",
                        "cbc.contest.post", "cbc.contest.bot", "cbc.contest.command"})
CHECK_S = 10.0  # a send of Content is checked and given to the Outbox this long before its time (D-CBC-27)
CHECK_KEEP_S = 15.0  # a check passed is good for this long, one that failed is repeated after it
EARLY_AGAIN_S = 3600.0  # the check far before the time: a warning only, once and then so often on the last day
DB_TTL_S = 180.0  # commands in cbcdb and the answers to them are deleted after this long (customer)
CARD_WAIT_S = 120.0  # a send waits this long after its time for the card of its picture
MAX_ATTEMPTS = 3  # a post of Content not delivered goes again by another account of the pool, this many in all
INTAKE_AFTER_S = 5.0  # a message sent to cbcdb waits this long for a /cbc addtext|addpic that takes it
PERIODIC_S = 0.5
DESIGN_BACK = timedelta(days=30)  # the files of the group cbc_design posted while Autocash was down (D-CBC-19)
DESIGN_AGAIN = timedelta(minutes=15)  # a card of such a picture that failed is made again after this long
DESIGN_LIMIT = 3000  # messages of that group read at a start
DESIGN_RETRY_S = 60.0
CLEAN_EVERY_S = 3600.0
NO_RIGHTS = "не удалось удалить сообщение из группы: нет прав на удаление"
PICTURES = ("photo",)  # what /cbc addpic takes
CONTENT = "content"  # a run made in the bot (Content, D-BOT-10, CBC_contract)
BUTTON = "Участвовать"  # the button of a mailing of Content to a channel


class ContestConfig(BaseModel):
    """Contests (D-CBC-17): the start and the final posted in `source` go to `target` in `delay_s`, then to the bot
    with `command` as an answer. The texts are templates: {e} - the first emoji of the start, {winners} - the
    winners, one per line."""

    source: int  # the channel of the start and the final (rucash 5), a marked id
    target: int  # the channel they are published in (rucash 4), a marked id
    delay_s: float = 120.0
    max_winners: int = 45  # a longer list is cut at random to this many
    start_text: str = "{e}Это начало конкурса!{e}"
    final_text: str = "{e}Это конец конкурса!{e}\nПобедители:\n{winners}"


class CBCConfig(BaseModel):
    # The channel of the posts: a marked id or a public @username, resolved once by an account of the pool
    # (D-CBC-7). Not read by the core.
    channel: int | str = "@mbkassarucash"
    bot: str = "@mbkassa_rucash_bot"  # the receiver: @username or a marked id
    # A message sent or forwarded to cbcdb by hand becomes a text / a picture (D-CBC-13). Off since 2026-12-17
    # (customer): texts and pictures come only through the bot (Content, «Добавить источник») and /cbc addtext|addpic.
    intake: bool = False
    command: str = "/mailing"  # sent as an answer to the post in the bot dialog; one for every template
    # {channel}: the id without -100 (t.me/c: members only); {username}: the public name; {post}: the number
    link: str = "https://t.me/c/{channel}/{post}"
    timezone: str = "Europe/Moscow"  # of the dates and times of /cbc
    next_wait_s: float = 300.0  # how long /cbc waits for the message it needs (text, picture, post, «да»)
    # A send not delivered this long after its moment failed; a moment missed by more (Autocash was down) is
    # skipped, not sent late.
    run_timeout_s: float = 900.0
    inbox_keep_days: float = 7.0  # messages of cbc groups are kept this long
    contest: ContestConfig | None = None  # contests (D-CBC-17); None - off
    digest_at: str = "09:00"  # the mailings of today in the work group (Content 4.0, D-CBC-18), `timezone`


class Refused(Exception):
    """A run can not go on: the text is the reason shown in the report."""


class CBContentModule(Module):
    name: ClassVar[str] = NAME
    subscriptions: ClassVar[list[str]] = [f"command.{c}" for c in (COMMAND, *mailings.COMMANDS)]
    commands: ClassVar[list[str]] = [COMMAND, *mailings.COMMANDS]
    commands_any_chat: ClassVar[list[str]] = [COMMAND, *mailings.COMMANDS]  # cbc groups are not read
    config_model: ClassVar[type[BaseModel] | None] = CBCConfig
    migrations: ClassVar[Path | None] = Path(__file__).parent / "CBC_migrations"
    periodic_s: ClassVar[float | None] = PERIODIC_S
    express_path: ClassVar[bool] = True  # sees the channel and the cbc groups before the buffer (D-CBC-2)

    def __init__(self) -> None:
        self._cfg: tuple[str, CBCConfig] | None = None
        self._bg: set[asyncio.Task[Any]] = set()
        self._cleaned = 0.0
        self._channel: tuple[str, int] | None = None  # @username -> its marked id, once resolved
        self._resolving: asyncio.Task[None] | None = None  # the read of the channel: in the background
        self._addressing: asyncio.Task[None] | None = None  # the steps and the names of the addresses (D-CBC-28)
        # The worker, /cbc del, deltext and delpic change runs, texts and pictures one at a time (D-CBC-9).
        self._lock = asyncio.Lock()
        # Watchers that watch (D-CBC-14): the marked id of a channel -> their runs; renewed every tick.
        self._watches: dict[int, list[dict[str, Any]]] = {}
        self._digested: date | None = None  # the day whose morning message is made
        self._design_read: set[int] = set()  # the groups cbc_design whose last days are read since the start
        self._design_next = 0.0  # a read that failed is tried again after this moment
        self._design_task: asyncio.Task[None] | None = None
        self._bank: bank.Bank | None = None  # CBC Bank (D-CBC-23)
        # The checks before the posts (D-CBC-27): (run, moment, accounts to avoid) -> the read, its start
        self._checks: dict[tuple[int, datetime, frozenset[int]], tuple[asyncio.Task[Any], float]] = {}

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    async def start(self) -> None:
        # The flow 4.0 of Content: a new large feature ships off (D-CBC-18, D-CORE-1).
        await self.svc.switches.register(mailings.SWITCH, title="Рассылки Content 4.0", command="/cbc 4.0",
                                         default=False, module=PREFIX)
        await self.svc.switches.register(edit.SWITCH, title="Правка рассылок в листе", command="/cbc edit",
                                         default=False, module=PREFIX)
        # An address added on the site makes an account of the pool join a chat (D-CBC-28): off until it is turned on.
        await self.svc.switches.register(sources.SWITCH, title="Добавление адресов с сайта", command="",
                                         default=False, module=PREFIX)
        await self.svc.switches.register(bank.SWITCH, title="Выгрузка наборов эмодзи", command="/cbc emoji",
                                         default=False, module=PREFIX)
        self._bank = bank.Bank(self.svc)

    async def stop(self) -> None:
        if self._addressing is not None:
            self._addressing.cancel()
            await asyncio.gather(self._addressing, return_exceptions=True)
        if self._bank is not None:
            await self._bank.stop()

    def cfg(self) -> CBCConfig:
        rt = self.svc.runtime()
        if self._cfg is None or self._cfg[0] != rt.version:
            mod = rt.config.modules.get(NAME)
            self._cfg = (rt.version, CBCConfig.model_validate(mod.config if mod is not None else {}))
        return self._cfg[1]

    async def _outbox(self, draft: OutboundDraft) -> None:
        draft.priority = POST_PRIORITY if draft.rule in POST_RULES else PRIORITY
        for step in draft.chain or []:
            step["priority"] = draft.priority
        assert self.svc.outbox is not None
        await self.svc.outbox(draft, NAME)  # the dedup key: a repeated tick writes nothing more

    def _role(self, chat_id: int) -> str | None:
        role: str | None = self.svc.runtime().group_role(chat_id)
        return role

    def _db_group(self) -> tuple[int, list[int]] | None:
        """The base group (the first with the role cbcdb the pool is in) and the accounts of the pool in it."""
        for chat, (members, _) in sorted(self.svc.chats().items()):
            if chat < 0 and self._role(chat) == DB_ROLE:
                return chat, [a for a in members if a in self.svc.accounts()]
        return None

    # ---- the express hook: raw copies of the channel and of cbc groups ----------------------------------------
    def express(self, event: RawEvent, origin: str, received: float) -> None:
        if event.chat_id is None or event.date is None:
            return
        cfg = self.cfg()
        if cfg.contest is not None and event.chat_id == cfg.contest.source:
            self._spawn(self._contest_post(event, cfg.contest))
        if event.chat_id < 0 and self._role(event.chat_id) == design.ROLE:
            self._spawn(self._store_design(event))
        if event.chat_id in self._watches:
            self._spawn(self._hit(event))
        if event.chat_id == self._channel_id(cfg):
            self._spawn(self._store_post(event))
        elif (event.chat_id < 0 and origin != "system" and not (event.plain or event.text).lstrip().startswith("/")
              and self._role(event.chat_id) in (ROLE, DB_ROLE)):
            self._spawn(self._store_inbox(event))

    def _spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    async def _store_post(self, ev: RawEvent) -> None:
        try:
            await self.svc.db.pool.execute(
                "INSERT INTO cbc.posts (channel_id, msg_id, msg_date, plain, entities, media_type) "
                "VALUES ($1, $2, $3, $4, $5::jsonb, $6) ON CONFLICT DO NOTHING",
                ev.chat_id, ev.msg_id, ev.date, _plain(ev), _json(ev.entities), ev.media_type)
        except Exception:
            log.exception("CBC: post %s of the channel is not stored", ev.msg_id)

    async def _store_inbox(self, ev: RawEvent) -> None:
        try:
            await self.svc.db.pool.execute(
                "INSERT INTO cbc.inbox (account_id, chat_id, msg_id, sender_id, msg_date, plain, entities, forwarded, "
                "fwd_chat_id, fwd_msg_id, media_type, reply_to) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8, $9, $10, $11, $12) ON CONFLICT DO NOTHING",
                ev.account_id, ev.chat_id, ev.msg_id, ev.sender_id, ev.date, _plain(ev), _json(ev.entities),
                ev.forwarded, ev.fwd_chat_id, ev.fwd_msg_id, ev.media_type, ev.reply_to)
        except Exception:
            log.exception("CBC: message %s of chat %s is not stored", ev.msg_id, ev.chat_id)

    # ---- «Актуал матч»: the files of the group cbc_design (D-CBC-19) ----------------------------------------
    async def _store_design(self, ev: RawEvent) -> None:
        """A picture posted there as a file becomes a picture of CBC; `_cards` puts it into cbcdb as a photo."""
        assert ev.date is not None
        zone = ZoneInfo(self.cfg().timezone)
        found = design.parse(ev.file_name, ev.media_type, ev.date.astimezone(zone).date())
        if found is None or found[1] < _now().astimezone(zone).date():
            return
        db = self._db_group()
        if db is None or ev.account_id not in db[1]:
            return  # the account that reads the file makes the card: another account of the pool sees it too
        try:
            async with self._lock:
                pic_id = await design.store(self.svc.db.pool, ev, *found)
            if pic_id is not None:
                log.info("CBC: %s of the design group is picture %s (%s, %s)", ev.file_name, pic_id, *found)
        except Exception:
            log.exception("CBC: the file %s of the design group is not stored", ev.file_name)

    async def _design(self) -> None:
        """Once after a start (or after the group got its role): the files for today and later."""
        if (self._design_task is not None and not self._design_task.done()) or time.time() < self._design_next:
            return
        db, accounts = self._db_group(), self.svc.accounts()
        if db is None or self.svc.read_dialog is None:
            return
        for chat, (members, _) in sorted(self.svc.chats().items()):
            if chat >= 0 or chat in self._design_read or self._role(chat) != design.ROLE:
                continue
            reader = next((a for a in members if a in db[1] and accounts.get(a) == "user"), None)
            if reader is not None:
                self._design_task = asyncio.create_task(self._read_design(reader, chat), name="cbc-design")
                return

    async def _read_design(self, account: int, chat: int) -> None:
        assert self.svc.read_dialog is not None
        try:
            events = await self.svc.read_dialog(account, chat, _now() - DESIGN_BACK, DESIGN_LIMIT)
        except (FloodWait, TelegramError, OSError, TimeoutError) as exc:
            log.warning("CBC: the design group %s is not read: %r", chat, exc)
            self._design_next = time.time() + DESIGN_RETRY_S
            return
        # what was there: files under another name and photos (no name at all) are not pictures of «Актуал матч»;
        # `_store_design` takes those for today and later
        log.info("CBC: the design group %s, account %s: %s messages in %s days, media %s", chat, account,
                 len(events), DESIGN_BACK.days,
                 [ev.file_name or ev.media_type for ev in events if ev.media_type is not None][-20:])
        for ev in events:  # oldest first
            await self._store_design(ev)
        self._design_read.add(chat)

    async def _design_pic(self, run: dict[str, Any], cfg: CBCConfig) -> dict[str, Any] | None:
        """The picture of the day of this send; None - it is waited for (`run_timeout_s`), the group cbc and logs are
        told once."""
        series, local = run["pic_src"], run["run_at"].astimezone(ZoneInfo(cfg.timezone))
        found = await design.of_day(self.svc.db.pool, series, local.date())
        if found is not None and found["card_msg"] is not None:
            return found
        name = f" «{run['name']}»" if run["name"] else ""
        why = (f"пикча {found['file_name']} ещё сохраняется в cbc db" if found is not None else
               f"нет пикчи «{design.title(series)}» на {local:%d.%m} (файл {design.file_for(series, local.date())})")
        text = (f"{PREFIX} ⚠️ Рассылка №{run['id']}{name} · {local:%d.%m %H:%M}: {why} — жду "
                f"{cfg.run_timeout_s / 60:.0f} мин, потом отправка не состоится")
        key = f"design:{int(run['run_at'].timestamp())}{':card' if found is not None else ''}"
        await self._content_told(run, text, key)
        self.svc.notify(as_card(text, logcard.NOTICE), dedup_key=f"{NAME}:{run['id']}:{key}")
        return None

    # ---- /cbc ----------------------------------------------------------------------------------------------
    async def handle(self, event: Event, ctx: Context) -> None:
        rec = event.record
        if event.msg_type.removeprefix("command.") in mailings.COMMANDS:
            await self._mailing_command(event, ctx)
            return
        if event.msg_type != f"command.{COMMAND}" or rec.origin == "system":
            return  # a person, by hand from a pool account too (as RM, D-CBC-8); never our own messages
        rt = self.svc.runtime()
        if rt.directory.user_role(rec.sender_id) not in STAFF:
            deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, COMMAND)  # the chat gets nothing (D-RM-8)
            ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
            return
        role = self._role(rec.chat_id)
        if role not in (ROLE, DB_ROLE, COMMAND_ROLE):
            _reply(ctx, f"{PREFIX}: команда /{COMMAND} работает только в группе с ролью {ROLE}")
            return
        in_db = role == DB_ROLE
        if in_db and rec.reply_to is not None and _DEL_REPLY.match(rec.text or ""):
            # /cbc del as an answer to a card (customer 2026-12-17): the record of the card goes - a text, a picture,
            # a link, an address of Content - with its card and the command itself; the answer only if refused.
            ctx.drafts.append(OutboundDraft(
                chat_id=rec.chat_id, text="", rule="cbc.remove", action="delete", target_msg_id=rec.msg_id,
                prefer_account=rec.account_id, priority=PRIORITY, dedup_key=f"{NAME}:db:{rec.trace_id}:remove"))
            async with self._lock:
                refused = await self._del_by_card(rec.chat_id, int(rec.reply_to), rec.sender_id or 0)
            if refused:
                _reply(ctx, refused, ttl=True)
            return
        if in_db:  # the command goes after 3 minutes, as its answer (D-CBC-12)
            ctx.drafts.append(OutboundDraft(
                chat_id=rec.chat_id, text="", rule="cbc.remove", action="delete", target_msg_id=rec.msg_id,
                prefer_account=rec.account_id, not_before_s=DB_TTL_S, priority=PRIORITY,
                dedup_key=f"{NAME}:db:{rec.trace_id}:remove"))
        cfg = self.cfg()
        now = datetime.now(UTC)
        try:
            order = parse(rec.text, now, cfg.timezone)
            if in_db and order.kind not in DB_KINDS:
                raise CommandError("в группе cbc db работают только тексты и изображения, список: /cbc help")
            if order.kind in (POST, TEXT) and await ctx.fetchrow(
                    "SELECT 1 FROM cbc.texts WHERE id = $1", order.text_id) is None:
                raise CommandError(f"шаблона №{order.text_id} нет")
            if order.kind == WATCH and await ctx.fetchrow(
                    "SELECT 1 FROM cbc.texts WHERE id = $1", order.text_id) is None:
                raise CommandError(f"шаблона №{order.text_id} нет")
            if order.kind in (POST, WATCH) and order.pic_id is not None and await ctx.fetchrow(
                    "SELECT 1 FROM cbc.pics WHERE id = $1 AND card_msg IS NOT NULL", order.pic_id) is None:
                raise CommandError(f"изображения №{order.pic_id} нет")
            if order.kind == POST:
                await self._new_post(ctx, rec, order, now, cfg)
                return
            if order.kind == WATCH:
                await self._new_watch(ctx, rec, order)
                return
        except CommandError as exc:
            _reply(ctx, f"{PREFIX}: {exc}", ttl=in_db)
            return
        if order.kind in ADDS:
            ctx.execute(
                "INSERT INTO cbc.runs (trace_id, kind, chat_id, cmd_msg_id, cmd_account_id, author, command, state) "
                "VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, 'wait') ON CONFLICT (trace_id) DO NOTHING",
                rec.trace_id, order.kind, rec.chat_id, rec.msg_id, rec.account_id, rec.sender_id, rec.text)
            return
        if order.kind == SEND:
            _reply(ctx, f"{PREFIX}: " + await sending.now(self.svc.db.pool, order.run_id or 0, rec.sender_id or 0,
                                                          rec.trace_id, cfg.timezone))
            return
        text, entities = await self._answer(order, rec.sender_id or 0, cfg)  # staff: always a sender
        _reply(ctx, text, entities, ttl=in_db)

    async def _mailing_command(self, event: Event, ctx: Context) -> None:
        """/cbc_start | /cbc_stop | /cbc_del <name | number> and /cbc_time_help (D-CBC-18). In the dialog with the bot
        the flow of the bot answers them; /cbc_time_help is for anyone in the group cbc, as the dialog there is."""
        rec = event.record
        name = event.msg_type.removeprefix("command.")
        if rec.origin == "system" or (rec.chat_id > 0 and self.svc.accounts().get(rec.account_id) == "bot"):
            return
        rt, role = self.svc.runtime(), self._role(rec.chat_id)
        if not (name == mailings.TIME_HELP and role == ROLE) and rt.directory.user_role(rec.sender_id) not in STAFF:
            deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, name)
            ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
            return
        if role not in (ROLE, COMMAND_ROLE):
            _reply(ctx, f"{PREFIX}: команда /{name} работает только в группе с ролью {ROLE}", ttl=role == DB_ROLE)
            return
        _reply(ctx, await mailings.command(self.svc.db.pool, rec.text or "", rec.sender_id or 0))

    async def _new_post(self, ctx: Context, rec: Any, order: Order, now: datetime, cfg: CBCConfig) -> None:
        """A run of a post: its schedule and a copy of the template as it is now (D-CBC-11); without a picture it
        asks first (D-CBC-12)."""
        assert order.when is not None
        clocks = order.clock or await self._std(order.std)
        if not clocks:
            raise CommandError(f"стандартного времени st{order.std} нет: /cbc addtime {order.std} hh:mm")
        when, moment = first_moment(order.when, clocks, now, cfg.timezone)
        # Once: the times are fixed now; a regular post with stN takes the times of stN at each of its days.
        fixed = list(clocks) if when.kind == ONCE or order.std is None else None
        ctx.execute(
            "INSERT INTO cbc.runs (trace_id, kind, chat_id, cmd_msg_id, cmd_account_id, author, command, state, "
            "text_id, run_at, missing, sched, sday, son, year_given, clock, std, pic_id, plain, entities) "
            "SELECT $1::uuid, $2, $3, $4, $5, $6, $7, $18, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17, "
            "t.plain, t.entities FROM cbc.texts t WHERE t.id = $8 ON CONFLICT (trace_id) DO NOTHING",
            rec.trace_id, POST, rec.chat_id, rec.msg_id, rec.account_id, rec.sender_id, rec.text, order.text_id,
            moment.at, moment.missing, when.kind, when.day, when.on, when.year_given, fixed, order.std,
            order.pic_id, "wait" if order.pic_id is not None else "ask")

    async def _new_watch(self, ctx: Context, rec: Any, order: Order) -> None:
        """A watcher (D-CBC-14): its channel is found by the worker; the template is copied as it is now."""
        if order.std is not None and not await self._std(order.std):
            raise CommandError(f"стандартного времени st{order.std} нет: /cbc addtime {order.std} hh:mm")
        when = order.when
        ctx.execute(
            "INSERT INTO cbc.runs (trace_id, kind, chat_id, cmd_msg_id, cmd_account_id, author, command, state, "
            "text_id, run_at, sched, sday, clock, std, pic_id, watch_ref, trg, delay_s, plain, entities) "
            "SELECT $1::uuid, $2, $3, $4, $5, $6, $7, 'wait', $8, now(), $9, $10, $11, $12, $13, $14, $15, $16, "
            "t.plain, t.entities FROM cbc.texts t WHERE t.id = $8 ON CONFLICT (trace_id) DO NOTHING",
            rec.trace_id, WATCH, rec.chat_id, rec.msg_id, rec.account_id, rec.sender_id, rec.text, order.text_id,
            when.kind if when else None, when.day if when else None, list(order.clock) if order.clock else None,
            order.std, order.pic_id, order.channel, order.trigger, order.delay_s)

    async def _std(self, n: int | None) -> tuple[str, ...]:
        if n is None:
            return ()
        row = await self.svc.db.pool.fetchval("SELECT clock FROM cbc.times WHERE n = $1", n)
        return tuple(row or ())

    async def _clocks(self, run: dict[str, Any]) -> tuple[str, ...]:
        return tuple(run["clock"]) if run["clock"] is not None else await self._std(run["std"])

    # ---- answers at once: help, texts, pictures, times, the queue (D-CBC-9) -----------------------------------
    async def _answer(self, order: Order, author: int, cfg: CBCConfig) -> tuple[str, list[dict[str, Any]]]:
        pool = self.svc.db.pool
        if order.kind == FLOW:
            on = order.topic == "4.0"
            changed = await self.svc.switches.set(mailings.SWITCH, on, author)
            return f"{PREFIX} ✅ {'включён' if changed else 'уже включён'} флоу рассылок {order.topic}", []
        if order.kind == EDIT:
            changed = await self.svc.switches.set(edit.SWITCH, order.topic == "on", author)
            state = "включена" if order.topic == "on" else "выключена"
            return f"{PREFIX} ✅ правка рассылок в листе {'' if changed else 'уже '}{state}", []
        if order.kind == EMOJI:
            changed = await self.svc.switches.set(bank.SWITCH, order.topic == "on", author)
            state = "включена" if order.topic == "on" else "выключена"
            return f"{PREFIX} ✅ выгрузка наборов эмодзи {'' if changed else 'уже '}{state}", []
        if order.kind == HELP:
            return HELP_TEXT, []
        if order.kind == INFO:
            return info_answer(order.topic)
        if order.kind == TEXT_LIST:
            rows = await pool.fetch("SELECT id, coalesce(title, plain) AS plain, card_chat, card_msg FROM cbc.texts "
                                    "ORDER BY id")
            if not rows:
                return f"{PREFIX}: шаблонов нет, добавить: /cbc addtext", []
            return text_list([(r["id"], r["plain"]) for r in rows], [_card_link(r) for r in rows])
        if order.kind == TEXT:
            row = await pool.fetchrow("SELECT plain, entities FROM cbc.texts WHERE id = $1", order.text_id)
            if row is None:
                return f"{PREFIX}: шаблона №{order.text_id} нет", []
            return with_header(f"{PREFIX} шаблон №{order.text_id}:", row["plain"],
                               shown(_entities(row["entities"])))
        if order.kind == PIC_LIST:
            rows = await pool.fetch("SELECT id, title, created_at, card_chat, card_msg FROM cbc.pics ORDER BY id")
            if not rows:
                return f"{PREFIX}: изображений нет, добавить: /cbc addpic", []
            zone = ZoneInfo(cfg.timezone)
            return listing("CBC изображения:", [
                (f"{r['id']}. {r['title'] or 'изображение'} от {r['created_at'].astimezone(zone):%d.%m.%Y}", "")
                for r in rows],
                [_card_link(r) for r in rows])
        if order.kind == ADDTIME:
            assert order.clock is not None
            await pool.execute(
                "INSERT INTO cbc.times (n, clock, author) VALUES ($1, $2, $3) ON CONFLICT (n) DO UPDATE "
                "SET clock = EXCLUDED.clock, author = EXCLUDED.author, updated_at = now()",
                order.std, list(order.clock), author)
            times = ", ".join(order.clock)
            log.info("CBC: st%s is %s (%s)", order.std, times, author)
            self.svc.notify(as_card(f"{PREFIX}: стандартное время st{order.std} = {times} ({author})", logcard.SUCCESS))
            return f"{PREFIX} ✅ st{order.std}: {times}", []
        if order.kind == TIME_LIST:
            rows = await pool.fetch("SELECT n, clock FROM cbc.times ORDER BY n")
            if not rows:
                return f"{PREFIX}: стандартного времени нет, задать: /cbc addtime 1 hh:mm", []
            return "CBC стандартное время:\n" + "\n".join(f"st{r['n']}: {', '.join(r['clock'])}" for r in rows), []
        if order.kind == LIST:
            return await self._queue_list(cfg)
        async with self._lock:
            if order.kind == DELTEXT:
                assert order.text_id is not None
                return await self._del_text(order.text_id, author), []
            if order.kind == DELPIC:
                assert order.pic_id is not None
                return await self._del_pic(order.pic_id, author), []
            assert order.kind == DEL and order.run_id is not None
            return await self._del_run(order.run_id, author), []

    async def _queue_list(self, cfg: CBCConfig) -> tuple[str, list[dict[str, Any]]]:
        """/cbc list: every run of a post not finished, the nearest first."""
        rows = await self.svc.db.pool.fetch(
            "SELECT * FROM cbc.runs WHERE kind = ANY($1::text[]) AND state = ANY($2::text[]) ORDER BY run_at, id",
            [POST, WATCH], list(OPEN))
        if not rows:
            return f"{PREFIX}: очередь пуста", []
        zone = ZoneInfo(cfg.timezone)
        items = []
        for r in rows:
            run = dict(r)
            nearest = f"{r['run_at'].astimezone(zone):%d.%m %H:%M}"
            state = {"ask": "❓ ждёт ответа да / нет", "wait": "⏳ жду пост",
                     "confirm": "❓ ждёт подтверждения", "paused": "⏸ остановлена"}.get(r["state"])
            pic = f"изображение №{r['pic_id']}" if r["pic_id"] is not None else "без изображения"
            if run["kind"] == WATCH:
                timing = watch_timing(_watch_when(run), await self._clocks(run), run["std"], run["delay_s"])
                what = f"👁 {run['watch_ref']} «{run['trg']}» · шаблон №{r['text_id']} · {pic} · {timing}"
                if r["state"] == "confirm":
                    what += f" · {state}"
            elif run["sched"] == ONCE:
                what = f"{nearest} · {_source(run)} · {pic} · {state or '⏳ запланировано'}"
            else:
                sched = describe(_when(run), await self._clocks(run), run["std"])
                what = f"🔁 {sched} · {_source(run)} · {pic} · {state or f'следующая {nearest}'}"
            items.append((f"#{r['id']} · {what}", f"/cbc del {r['id']}"))
        return listing("CBC очередь:", items)

    async def _del_text(self, text_id: int, author: int) -> str:
        """The template goes to cbc.texts_deleted, its card out of cbcdb; its number is free for the next
        /cbc addtext. Runs keep their copy of it (D-CBC-11)."""
        async with self.svc.db.pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow("DELETE FROM cbc.texts WHERE id = $1 RETURNING *", text_id)
            if row is None:
                return f"{PREFIX}: шаблона №{text_id} нет"
            await conn.execute(
                "INSERT INTO cbc.texts_deleted (text_id, plain, entities, links, chat_id, src_msg, author, "
                "created_at, deleted_by) VALUES ($1, $2, $3::jsonb, $4, $5, $6, $7, $8, $9)",
                row["id"], row["plain"], row["entities"], row["links"], row["chat_id"], row["src_msg"],
                row["author"], row["created_at"], author)
        await self._drop_card(dict(row), f"text:{text_id}:{int(row['created_at'].timestamp())}")
        log.info("CBC: template %s deleted by %s", text_id, author)
        self.svc.notify(as_card(f"{PREFIX}: шаблон №{text_id} удалён ({author})", logcard.SUCCESS))
        return f"{PREFIX} ✅ шаблон №{text_id} удалён"

    async def _del_pic(self, pic_id: int, author: int) -> str:
        """The picture and its card go (its card is where it is kept): not while a send in the queue or a watcher
        that watches needs it (D-CBC-14): a watcher reads the card at each post it takes."""
        pool = self.svc.db.pool
        busy = await pool.fetchrow(
            "SELECT id, kind FROM cbc.runs WHERE kind = ANY($1::text[]) AND state = ANY($2::text[]) AND pic_id = $3 "
            "ORDER BY id LIMIT 1", [POST, WATCH], list(OPEN), pic_id)
        if busy is not None:
            who = "слежению" if busy["kind"] == WATCH else "отправке"
            return f"{PREFIX}: изображение №{pic_id} нужно {who} #{busy['id']}: сначала /cbc del {busy['id']}"
        async with pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow("DELETE FROM cbc.pics WHERE id = $1 RETURNING *", pic_id)
            if row is None:
                return f"{PREFIX}: изображения №{pic_id} нет"
            await conn.execute(
                "INSERT INTO cbc.pics_deleted (pic_id, media_type, author, how, created_at, deleted_by) "
                "VALUES ($1, $2, $3, $4, $5, $6)",
                row["id"], row["media_type"], row["author"], row["how"], row["created_at"], author)
        await self._drop_card(dict(row), f"pic:{pic_id}:{int(row['created_at'].timestamp())}")
        log.info("CBC: picture %s deleted by %s", pic_id, author)
        self.svc.notify(as_card(f"{PREFIX}: изображение №{pic_id} удалено ({author})", logcard.SUCCESS))
        return f"{PREFIX} ✅ изображение №{pic_id} удалено"

    async def _del_by_card(self, chat: int, msg: int, author: int) -> str | None:
        """/cbc del as an answer to a card in cbcdb (or to its info message): the text, the picture, the link or the
        address of Content of that card goes with it. None - done; else why not."""
        pool = self.svc.db.pool
        text_id = await pool.fetchval("SELECT id FROM cbc.texts WHERE card_chat = $1 AND $2 IN (card_msg, info_msg)",
                                      chat, msg)
        if text_id is not None:
            answer = await self._del_text(int(text_id), author)
            return None if "✅" in answer else answer
        pic_id = await pool.fetchval("SELECT id FROM cbc.pics WHERE card_chat = $1 AND $2 IN (card_msg, info_msg)",
                                     chat, msg)
        if pic_id is not None:
            answer = await self._del_pic(int(pic_id), author)
            return None if "✅" in answer else answer
        link = await pool.fetchrow("DELETE FROM cbc.links WHERE card_chat = $1 AND $2 IN (card_msg, info_msg) "
                                   "RETURNING *", chat, msg)
        if link is not None:
            await self._drop_card(dict(link), f"link:{link['id']}:{int(link['created_at'].timestamp())}")
            self.svc.notify(as_card(f"{PREFIX}: ссылка №{link['id']} удалена ({author})", logcard.SUCCESS))
            return None
        target = await pool.fetchrow("SELECT * FROM cbc.content_targets WHERE card_chat = $1 AND card_msg = $2",
                                     chat, msg)
        if target is not None:
            busy = await pool.fetchval("SELECT id FROM cbc.runs WHERE ctarget = $1 AND state = ANY($2::text[]) "
                                       "ORDER BY id LIMIT 1", target["code"], list(OPEN))
            if busy is not None:
                return f"{PREFIX}: адрес «{target['title']}» нужен рассылке #{busy}: сначала /cbc del {busy}"
            await pool.execute("DELETE FROM cbc.content_targets WHERE code = $1", target["code"])
            await self._drop_card({"card_chat": chat, "card_msg": msg, "info_msg": None}, f"source:{target['code']}")
            self.svc.notify(as_card(f"{PREFIX}: адрес «{target['title']}» удалён ({author})", logcard.SUCCESS))
            return None
        return f"{PREFIX}: это не карточка базы (текст, изображение, ссылка или адрес)"

    async def _drop_card(self, row: dict[str, Any], name: str) -> None:
        """The card and its info message out of cbcdb (D-CBC-12)."""
        for msg in (row["card_msg"], row["info_msg"]):
            if row["card_chat"] is not None and msg is not None:
                await self._outbox(OutboundDraft(
                    chat_id=row["card_chat"], text="", rule="cbc.remove", action="delete", target_msg_id=msg,
                    dedup_key=f"{NAME}:db:card:{name}:remove:{msg}"))

    async def _del_run(self, run_id: int, author: int) -> str:
        """A run out of the queue, a regular one included: the first Outbox step of its current send is cancelled
        unless it is being sent (the second step is made only after the first one is delivered); the report of
        the run shows it was taken out."""
        pool = self.svc.db.pool
        run = await pool.fetchrow("SELECT * FROM cbc.runs WHERE id = $1 AND kind = ANY($2::text[])",
                                  run_id, [POST, WATCH])
        if run is None:
            return f"{PREFIX}: отправки #{run_id} нет"
        if run["state"] not in OPEN:
            return f"{PREFIX}: #{run_id} уже не в очереди"
        if run["state"] == "queued":
            key = await _current_key(pool, _rid(run), run["run_at"])
            task = await pool.fetchrow("SELECT stage, finished_at FROM outbound_tasks WHERE dedup_key = $1", key)
            if task is not None and task["finished_at"] is None and (
                    task["stage"] == "sending" or not await _cancel(pool, key, author)):
                return f"{PREFIX}: #{run_id} сейчас отправляется, повторите через минуту"
        if run["state"] == "confirm":
            await self._close_confirm(dict(run), f"{_head(run)} 🚫 снято: /cbc del")
        await pool.execute(
            "UPDATE cbc.runs SET state = 'cancelled', error = $2, finished_at = now() WHERE id = $1",
            run_id, "снято из очереди: /cbc del")
        log.info("CBC: run %s taken out of the queue by %s", run_id, author)
        self.svc.notify(as_card(f"{PREFIX}: #{run_id} снят из очереди ({author})", logcard.SUCCESS))
        return f"{PREFIX} ✅ #{run_id} снят из очереди"

    # ---- the worker --------------------------------------------------------------------------------------
    def _channel_id(self, cfg: CBCConfig) -> int | None:
        """The marked id of the channel; None while a @username is not resolved yet."""
        ref = cfg.channel
        if isinstance(ref, int) or str(ref).lstrip("-").isdigit():
            return int(ref)
        return self._channel[1] if self._channel is not None and self._channel[0] == ref else None

    async def _resolve_channel(self, cfg: CBCConfig) -> None:
        """A @username channel: one read by an active user account (D-CBC-7), until it succeeds."""
        if self._channel_id(cfg) is not None or self.svc.resolve is None:
            return
        users = [a for a, kind in self.svc.accounts().items() if kind == "user"]
        if not users:
            return
        try:
            channel = await self.svc.resolve(users[0], str(cfg.channel))
        except FloodWait:
            return
        except TelegramError as exc:
            log.warning("CBC: the channel %s is not resolved: %s", cfg.channel, exc.code)
            return
        self._channel = (str(cfg.channel), channel)
        log.info("CBC: the channel %s is %s", cfg.channel, channel)

    def _channel_or_refuse(self, cfg: CBCConfig) -> int:
        channel = self._channel_id(cfg)
        if channel is None:
            raise Refused(f"канал {cfg.channel} ещё не найден в Telegram")
        return channel

    async def periodic(self) -> None:
        if self._bank is not None:
            self._bank.tick()
        pool = self.svc.db.pool
        cfg = self.cfg()
        if self._channel_id(cfg) is None and (self._resolving is None or self._resolving.done()):
            # In the background (2026-12-17): at a start the reads of the pool are busy for minutes, and the sends of
            # the runs - Content needs no channel - must not wait for it.
            self._resolving = asyncio.create_task(self._resolve_channel(cfg), name="cbc-channel")
        if self._addressing is None or self._addressing.done():
            # In the background too: a read of rights takes seconds, the sends must not wait for it.
            self._addressing = asyncio.create_task(self._addresses(), name="cbc-addresses")
        if time.time() - self._cleaned > CLEAN_EVERY_S:
            self._cleaned = time.time()
            await pool.execute("DELETE FROM cbc.inbox WHERE received_at < now() - make_interval(secs => $1)",
                               cfg.inbox_keep_days * 86400)
        async with self._lock:
            # The answers go first: a «да» belongs to the question, not to a run that waits for its post.
            open_runs = await pool.fetch(
                "SELECT * FROM cbc.runs WHERE NOT closed ORDER BY (state = 'confirm') DESC, id")
            for row in open_runs:
                try:
                    await self._advance(dict(row), cfg)
                except FloodWait:
                    continue  # a read waits for the account: the next tick tries again
                except Exception:
                    log.exception("CBC: run %s failed to advance", row["id"])
            watches: dict[int, list[dict[str, Any]]] = {}
            for row in await pool.fetch("SELECT * FROM cbc.runs WHERE kind = $1 AND state = 'queued' "
                                        "AND watch_chat IS NOT NULL ORDER BY id", WATCH):
                watches.setdefault(row["watch_chat"], []).append(dict(row))
            self._watches = watches
            for step in (self._intake, self._design, self._cards, self._sources, self._source_cards, self._told,
                         self._contests, self._digest):
                try:
                    await step()
                except Exception:
                    log.exception("CBC: %s failed", step.__name__)

    async def _advance(self, run: dict[str, Any], cfg: CBCConfig) -> None:
        if run["how"] == CONTENT and run["cancel_req"] is not None and run["state"] in OPEN:
            await self._content_cancel(run)
        if run["mail_req"] is not None:
            await self._mail_request(run, cfg)
        if run["edit_req"] is not None and run["state"] in ("queued", "paused"):
            await self._edit_request(run)
        try:
            if run["state"] in ("ask", "wait"):
                since = run["asked_at"] or run["created_at"]
                if time.time() - since.timestamp() > cfg.next_wait_s:
                    if run["kind"] == WATCH:
                        raise Refused(f"канал {run['watch_ref']} не найден за {cfg.next_wait_s:.0f} с")
                    what = {"ask": "ответ да / нет", ADDTEXT: "сообщение с текстом", ADDPIC: "изображение"}.get(
                        run["state"] if run["state"] == "ask" else run["kind"], "пересланный пост")
                    raise Refused(f"за {cfg.next_wait_s:.0f} с не пришло: {what}")
            if run["state"] == "ask":
                await self._ask(run)
            if run["state"] == "wait":
                await (self._arm(run) if run["kind"] == WATCH else self._take(run, cfg))
            if run["state"] == "confirm":
                await self._confirm(run, cfg)
            if run["state"] == "queued" and run["kind"] == POST:
                await self._tick(run, cfg)
            elif run["state"] == "queued" and run["kind"] == ADDPIC:
                await self._pic_card(run)
        except Refused as exc:
            await self._fail(run, str(exc))
        if run["edit_req"] is not None and run["state"] in FINAL:  # the last send was on its way
            await self._set(run, edit_req=None)
            if run["state"] != "cancelled":
                await self._content_told(run, f"{PREFIX} ⚠️ Content #{run['id']}: правка не применена, рассылка уже "
                                              f"завершена", "edit")
        await self._report(run, cfg)

    async def _set(self, run: dict[str, Any], **values: Any) -> None:
        run.update(values)
        sets = ", ".join(f"{c} = ${i + 2}" for i, c in enumerate(values))
        await self.svc.db.pool.execute(f"UPDATE cbc.runs SET {sets} WHERE id = $1", run["id"], *values.values())

    async def _fail(self, run: dict[str, Any], error: str) -> None:
        log.info("CBC: run %s failed: %s", run["id"], error)
        await self._set(run, state="failed", error=error, finished_at=_now())
        if run["how"] == CONTENT:
            await self._content_told(run, f"{PREFIX} ❌ Content #{run['id']}: {error}", "failed")

    async def _ask(self, run: dict[str, Any]) -> None:
        """«публикуем без изображения?»: the next «да» / «нет» of the author (D-CBC-12); other messages are left."""
        for msg in await self.svc.db.pool.fetch(
                "SELECT * FROM cbc.inbox WHERE account_id = $1 AND chat_id = $2 AND sender_id = $3 AND msg_id > $4 "
                "AND used_by IS NULL AND NOT forwarded AND (reply_to IS NULL OR reply_to NOT IN ("
                "SELECT delivered_msg_id FROM outbound_tasks "
                "WHERE dedup_key LIKE 'cbc:%:preview%' AND delivered_msg_id IS NOT NULL)) "
                "ORDER BY msg_id", run["cmd_account_id"], run["chat_id"],
                run["author"], run["cmd_msg_id"]):
            answer = answer_of(msg["plain"])
            if answer is None:
                continue
            await self.svc.db.pool.execute(
                "UPDATE cbc.inbox SET used_by = $4 WHERE (account_id, chat_id, msg_id) = ($1, $2, $3)",
                msg["account_id"], msg["chat_id"], msg["msg_id"], run["id"])
            await self._remove(run, msg["msg_id"])
            if answer == YES:
                await self._set(run, state="wait", asked_at=_now())
            else:
                await self._set(run, state="cancelled", error="отменено: без изображения не публикуем",
                                finished_at=_now())
            return

    async def _take(self, run: dict[str, Any], cfg: CBCConfig) -> None:
        """The message the run waits for: the next one of the author in the group after the command, as the
        account that received the command has it (D-CBC-2); a run made by a message sent to cbcdb has it."""
        pool = self.svc.db.pool
        if run["how"] == "watch":
            await self._prepare_watch(run, cfg)
            return
        if run["how"] != "command":
            msg = await pool.fetchrow("SELECT * FROM cbc.inbox WHERE account_id = $1 AND chat_id = $2 "
                                      "AND msg_id = $3", run["cmd_account_id"], run["chat_id"], run["src_msg"])
            if msg is None:
                raise Refused("сообщение не найдено")
        else:
            # addtext: any message (a forwarded text keeps its custom emoji too); addpic: one with a picture;
            # post: a forwarded one.
            forwarded = True if run["kind"] == POST else None
            msg = await pool.fetchrow(
                "UPDATE cbc.inbox SET used_by = $5 WHERE (account_id, chat_id, msg_id) = ("
                " SELECT account_id, chat_id, msg_id FROM cbc.inbox WHERE account_id = $1 AND chat_id = $2 "
                " AND sender_id = $3 AND msg_id > $4 AND (used_by IS NULL OR used_by = $5) "
                " AND ($6::bool IS NULL OR forwarded = $6) AND (NOT $7 OR media_type = ANY($8::text[])) "
                " ORDER BY msg_id LIMIT 1) RETURNING *",
                run["cmd_account_id"], run["chat_id"], run["author"], run["cmd_msg_id"], run["id"], forwarded,
                run["kind"] == ADDPIC, list(PICTURES))
            if msg is None:
                return
        await self._set(run, src_msg=msg["msg_id"])
        if run["kind"] == ADDTEXT:
            await self._add_text(run, msg)
            # A picture with its text sent to cbcdb is two runs: the picture run deletes it, after its card.
            if run["how"] == "command" or msg["media_type"] not in PICTURES:
                await self._remove(run, msg["msg_id"])
        elif run["kind"] == ADDPIC:
            await self._add_pic(run, msg)  # the message goes once its card is there: the card reads it
        else:
            await self._prepare(run, dict(msg), cfg)
            await self._remove(run, msg["msg_id"])

    async def _add_text(self, run: dict[str, Any], msg: Any) -> None:
        prepared = prepare_text(msg["plain"], _entities(msg["entities"]))
        if prepared is None:
            raise Refused("в сообщении нет текста")
        plain, entities, links, words = prepared
        text_id = await self.svc.db.pool.fetchval(
            "INSERT INTO cbc.texts (id, plain, entities, links, words, chat_id, src_msg, author, how) "
            f"SELECT {_FREE.format(table='cbc.texts')}, $1, $2::jsonb, $3, $4, $5, $6, $7, $8 RETURNING id",
            plain, json.dumps(entities, ensure_ascii=False), links, words, run["chat_id"], msg["msg_id"],
            run["author"], run["how"])
        await self._set(run, state="done", text_id=text_id, finished_at=_now())

    async def _add_pic(self, run: dict[str, Any], msg: Any) -> None:
        if msg["media_type"] not in PICTURES:
            raise Refused("в сообщении нет изображения")
        db = self._db_group()
        if db is None:
            raise Refused("нет группы с ролью cbcdb: изображения хранятся в ней")
        chat, members = db
        if run["cmd_account_id"] not in members:
            raise Refused(f"аккаунт {run['cmd_account_id']} не состоит в группе cbc db")
        pic_id = await self.svc.db.pool.fetchval(
            "INSERT INTO cbc.pics (id, media_type, chat_id, src_msg, author, how, run_id, card_chat) "
            f"SELECT {_FREE.format(table='cbc.pics')}, $1, $2, $3, $4, $5, $6, $7 RETURNING id",
            msg["media_type"], run["chat_id"], msg["msg_id"], run["author"], run["how"], run["id"], chat)
        await self._set(run, state="queued", pic_id=pic_id)
        row = await self.svc.db.pool.fetchrow("SELECT * FROM cbc.pics WHERE id = $1", pic_id)
        await self._send_card("pic", dict(row), run["cmd_account_id"], chat, (run["chat_id"], msg["msg_id"]))

    async def _pic_card(self, run: dict[str, Any]) -> None:
        """addpic: done once its card is in cbcdb; then the message it was taken from goes."""
        row = await self.svc.db.pool.fetchrow("SELECT * FROM cbc.pics WHERE id = $1 AND run_id = $2",
                                              run["pic_id"], run["id"])
        if row is None:
            raise Refused(f"изображение №{run['pic_id']} удалено")
        card = await self._card_state("pic", dict(row), row["card_chat"])
        if card is None:
            return
        if card is False:
            await self.svc.db.pool.execute("DELETE FROM cbc.pics WHERE id = $1", row["id"])
            raise Refused("карточка изображения не создана в cbc db: изображение не сохранено")
        await self._remove(run, run["src_msg"])
        await self._set(run, state="done", finished_at=_now())

    async def _remove(self, run: dict[str, Any], msg_id: int) -> None:
        """The message taken from the group is deleted once it is in the base (D-CBC-11); the report says so if
        Telegram does not let the account."""
        await self._outbox(OutboundDraft(
            chat_id=run["chat_id"], text="", rule="cbc.remove", action="delete", target_msg_id=msg_id,
            prefer_account=run["cmd_account_id"], dedup_key=f"{NAME}:{run['id']}:remove:{msg_id}"))

    # ---- cards in cbcdb (D-CBC-12) ------------------------------------------------------------------------
    async def _send_card(self, kind: str, row: dict[str, Any], account: int, chat: int,
                         media: tuple[int, int] | None = None) -> None:
        """The card (the whole text / the picture, read from `media`) and, answering it, a second message: its
        number, when, who, how."""
        key = _card_key(kind, row, chat)
        info = OutboundDraft(chat_id=chat, text=await self._info(kind, row), rule="cbc.card.info",
                             via_account=account, dedup_key=f"{key}:info", priority=PRIORITY)
        if kind == "text":
            card = OutboundDraft(chat_id=chat, text=row["plain"], entities=shown(_entities(row["entities"])),
                                 rule="cbc.card", via_account=account, dedup_key=key)
        elif kind == "link":
            card = OutboundDraft(chat_id=chat, text=row["url"], rule="cbc.card", via_account=account, dedup_key=key)
        else:
            if media is None:  # uploaded on the site (D-CBC-25)
                file = bank.upload_file(bank.pic_name(int(row["id"]), row["created_at"]))
                card = OutboundDraft(chat_id=chat, text="", rule="cbc.card", via_account=account, dedup_key=key,
                                     file_path=str(file), media_as_photo=True)
                card.chain = [chain_step(info, reply_prev=True)]
                await self._outbox(card)
                return
            card = OutboundDraft(chat_id=chat, text="", rule="cbc.card", via_account=account, dedup_key=key,
                                 media_chat_id=media[0], media_msg_id=media[1],
                                 media_as_photo=row["how"] == design.HOW)
        card.chain = [chain_step(info, reply_prev=True)]  # the info answers its card (D-CBC-13)
        await self._outbox(card)

    async def _card_state(self, kind: str, row: dict[str, Any], chat: int) -> bool | None:
        """True: the card is in `chat` (its numbers are kept); False: it failed; None: on its way or not made."""
        key = _card_key(kind, row, chat)
        tasks = {r["dedup_key"]: r for r in await self.svc.db.pool.fetch(
            "SELECT dedup_key, status, delivered_msg_id, chat_id, finished_at FROM outbound_tasks "
            "WHERE dedup_key = ANY($1)", [key, f"{key}:info"])}
        card, info = tasks.get(key), tasks.get(f"{key}:info")
        if card is None or card["finished_at"] is None:
            return None
        if card["status"] != "delivered":
            return False
        if info is not None and info["finished_at"] is None:
            return None
        table = {"text": "cbc.texts", "link": "cbc.links"}.get(kind, "cbc.pics")
        await self.svc.db.pool.execute(
            f"UPDATE {table} SET card_chat = $2, card_msg = $3, info_msg = $4 WHERE id = $1 AND created_at = $5",
            row["id"], card["chat_id"], card["delivered_msg_id"],
            info["delivered_msg_id"] if info is not None and info["status"] == "delivered" else None,
            row["created_at"])
        return True

    async def _cards(self) -> None:
        """A card in the current cbcdb for every text and picture: a new text, one added before cards, and every
        card left in an older cbcdb (a group turned into a supergroup has a new id, D-CBC-14). A picture is
        moved by its old card; if Telegram does not give it any more, the group is told to add it again."""
        db = self._db_group()
        if db is None or not db[1]:
            return
        chat, members = db
        pool = self.svc.db.pool
        for kind, table in (("text", "cbc.texts"), ("link", "cbc.links"), ("pic", "cbc.pics")):
            rows = await pool.fetch(
                f"SELECT * FROM {table} WHERE card_chat IS DISTINCT FROM $1 AND (card_msg IS NOT NULL OR $2"
                + (" OR src_account IS NOT NULL OR upload" if kind == "pic" else "") + ") ORDER BY id",
                chat, kind != "pic")
            for row in map(dict, rows):
                state = await self._card_state(kind, row, chat)
                if state is not None:
                    if state is False and kind == "pic":
                        await self._lost_pic(row, chat)
                        if row["upload"] and row["card_msg"] is None:  # not in the bank: the site says so
                            await pool.execute("DELETE FROM cbc.pics WHERE id = $1 AND created_at = $2",
                                               row["id"], row["created_at"])
                            continue
                        if row["how"] == design.HOW:  # still needed: tried again (D-CBC-22)
                            await design.retry(pool, row["id"], _now().astimezone(ZoneInfo(self.cfg().timezone)).date(),
                                               _now() - DESIGN_AGAIN)
                    continue  # moved; or a text card failed: the log of Outbox says why
                if await pool.fetchval("SELECT 1 FROM outbound_tasks WHERE dedup_key = $1",
                                       _card_key(kind, row, chat)):
                    continue  # on its way
                if kind in ("text", "link"):
                    await self._send_card(kind, row, members[0], chat)
                elif row["card_msg"] is None and row["upload"]:
                    await self._send_card("pic", row, members[0], chat)
                elif row["card_msg"] is None:  # a picture of Content: read in the dialog of the bot (D-BOT-10)
                    if row["src_account"] in members:
                        await self._send_card("pic", row, row["src_account"], chat, (row["chat_id"], row["src_msg"]))
                else:  # the account that has the old card reads it
                    account = row["run_id"] and await pool.fetchval(
                        "SELECT cmd_account_id FROM cbc.runs WHERE id = $1", row["run_id"])
                    await self._send_card("pic", row, account if account in members else members[0], chat,
                                          (row["card_chat"], row["card_msg"]))

    async def _sources(self) -> None:
        """The addresses of Content added in the bot and not found yet: looked for (CBC_sources)."""
        await sources.scan_pending(self.svc.db.pool, self.svc)

    async def _addresses(self) -> None:
        """The addresses of the site go on by their steps (while the switch is on: off, no account joins anything);
        the names of all the addresses are read anew once an hour (D-CBC-28)."""
        try:
            if self.svc.switches.is_on(sources.SWITCH):
                await sources.work(self.svc.db.pool, self.svc)
            await sources.refresh_names(self.svc.db.pool, self.svc)
        except Exception:
            log.exception("CBC: the addresses failed")

    async def _source_cards(self) -> None:
        """The card of every address added in the bot, in cbcdb: «⚠️ Источник на проверке» while it is looked for,
        edited when it is found (customer 2026-12-16: the message of the group is the answer)."""
        db = self._db_group()
        if db is None or not db[1]:
            return
        chat, members = db
        pool = self.svc.db.pool
        for row in map(dict, await pool.fetch(
                "SELECT * FROM cbc.content_targets WHERE active AND raw IS NOT NULL ORDER BY created_at")):
            code, text = row["code"], sources.card_text(row)
            if row["card_task"] is not None:
                task = await pool.fetchrow("SELECT status, finished_at, delivered_msg_id, account_id, chat_id "
                                           "FROM outbound_tasks WHERE id = $1", row["card_task"])
                if task is not None and task["finished_at"] is None:
                    continue  # on its way
                if task is not None and task["status"] == "delivered":
                    if row["card_msg"] is None or row["card_chat"] != chat:  # the card itself
                        await pool.execute(
                            "UPDATE cbc.content_targets SET card_task = NULL, card_chat = $2, card_msg = $3, "
                            "card_account = $4, card_text = card_next, card_edits = 0 WHERE code = $1",
                            code, task["chat_id"], task["delivered_msg_id"], task["account_id"])
                    else:  # an edit
                        await pool.execute("UPDATE cbc.content_targets SET card_task = NULL, card_text = card_next "
                                           "WHERE code = $1", code)
                else:  # failed: a new try (not more than 3)
                    await pool.execute("UPDATE cbc.content_targets SET card_task = NULL, card_tries = card_tries + 1 "
                                       "WHERE code = $1", code)
                continue
            if row["card_tries"] > 3:
                continue
            if row["card_msg"] is None or row["card_chat"] != chat:
                key = f"{NAME}:card:source:{code}:{int(row['created_at'].timestamp())}:{chat}:{row['card_tries']}"
                draft = OutboundDraft(chat_id=chat, text=text, rule="cbc.card.source", via_account=members[0],
                                      dedup_key=key)
            elif row["card_text"] != text:
                key = f"{NAME}:card:source:{code}:{row['card_msg']}:edit:{row['card_edits'] + 1}"
                draft = OutboundDraft(chat_id=chat, text=text, rule="cbc.card.source.edit", action="edit",
                                      target_msg_id=int(row["card_msg"]),
                                      via_account=int(row["card_account"] or members[0]), dedup_key=key)
            else:
                continue
            await self._outbox(draft)
            task_id = await pool.fetchval("SELECT id FROM outbound_tasks WHERE dedup_key = $1", key)
            await pool.execute("UPDATE cbc.content_targets SET card_task = $2, card_next = $3, "
                               "card_edits = card_edits + $4 WHERE code = $1", code, task_id, text,
                               1 if draft.action == "edit" else 0)

    async def _lost_pic(self, row: dict[str, Any], chat: int) -> None:
        """A picture whose old card Telegram does not give: told in cbcdb once."""
        task = await self.svc.db.pool.fetchval("SELECT id FROM outbound_tasks WHERE dedup_key = $1",
                                               _card_key("pic", row, chat))
        if task is None or await self.svc.db.pool.fetchval("SELECT 1 FROM cbc.told WHERE task_id = $1", task):
            return
        await self._outbox(OutboundDraft(
            chat_id=chat, text=f"{PREFIX} ⚠️ изображение №{row['id']} из бота (Content) не сохранено в cbc db"
            if row["card_msg"] is None else f"{PREFIX} ⚠️ изображение №{row['id']} не перенеслось из прежней группы: "
                                            f"удалите его (/cbc delpic {row['id']}) и добавьте заново (/cbc addpic)",
            rule="cbc.told", kind="command_reply", dedup_key=f"{NAME}:told:{task}"))
        await self.svc.db.pool.execute("INSERT INTO cbc.told (task_id) VALUES ($1) ON CONFLICT DO NOTHING", task)

    async def _info(self, kind: str, row: dict[str, Any]) -> str:
        zone = ZoneInfo(self.cfg().timezone)
        # The @username from Role Manager when it runs (rm_users); without it the TGID alone.
        pool = self.svc.db.pool
        name = None  # (an author RM does not know made the xpath of an empty document fail, 2026-12-18)
        if await pool.fetchval("SELECT to_regclass('rm_v_users') IS NOT NULL"):
            name = await pool.fetchval("SELECT username FROM rm_v_users WHERE tg_id = $1", row["author"])
        who = f"@{name} (TGID {row['author']})" if name else f"TGID {row['author']}"
        title = self.svc.chats().get(row.get("chat_id") or 0, ([], None))[1] or str(row.get("chat_id"))
        how = {"command": f"/cbc add{'text' if kind == 'text' else 'pic'} в «{title}»", CONTENT: "бот, Content",
               design.HOW: f"файл из «{title}», Актуал матч",
               "forward": "переслано в CBC DB", "sent": "отправлено в CBC DB",
               "earlier": "добавлен до карточек"}.get(row["how"], row["how"])
        if row.get("upload") or (row["how"] == CONTENT and row.get("chat_id") == 0):
            how = "сайт, Content"
        names = {"text": "текст", "link": "ссылка"}
        what = f"{names.get(kind, 'изображение')} №{row['id']}"
        if row.get("title"):
            what += f" «{row['title']}»"
        return (f"ID: {what}\nТип: {names.get(kind, 'изображение')}\n"
                f"Добавлен: {row['created_at'].astimezone(zone):%d.%m.%Y %H:%M}\nКто: {who}\nСпособ: {how}")

    async def _intake(self) -> None:
        """A message sent or forwarded to cbcdb, that no /cbc addtext|addpic there took, becomes a text or a
        picture: a run of its own, without a report (the card is the answer)."""
        if not self.cfg().intake:
            return
        pool = self.svc.db.pool
        db_chats = [c for c in self.svc.chats() if c < 0 and self._role(c) == DB_ROLE]
        if not db_chats:
            return
        for msg in await pool.fetch(
                "SELECT * FROM cbc.inbox i WHERE chat_id = ANY($1) AND used_by IS NULL "
                "AND received_at < now() - make_interval(secs => $2) AND NOT EXISTS ("
                " SELECT 1 FROM cbc.runs r WHERE r.chat_id = i.chat_id AND r.author = i.sender_id "
                " AND r.how = 'command' AND r.kind = ANY($3::text[]) AND r.state = 'wait' "
                " AND r.cmd_msg_id < i.msg_id) "
                # A message the pool itself put there (a card, its info, a forward of Content) is no new text: it
                # is told apart by the Outbox, not by the text - a custom emoji makes the text differ (2026-12-17: a
                # card taken as a new text made a card again, a loop).
                "AND NOT EXISTS (SELECT 1 FROM outbound_tasks o WHERE o.chat_id = i.chat_id "
                " AND o.delivered_msg_id = i.msg_id AND o.account_id = i.account_id) "
                "ORDER BY msg_id", db_chats, INTAKE_AFTER_S, list(ADDS)):
            # A picture with a text is both: a picture and a text, each with its card (D-CBC-13).
            picture = msg["media_type"] in PICTURES
            kinds = ([ADDPIC] if picture else []) + ([ADDTEXT] if not picture or msg["plain"].strip() else [])
            how = "forward" if msg["forwarded"] else "sent"
            for kind in kinds:
                run_id = await pool.fetchval(
                    "INSERT INTO cbc.runs (trace_id, kind, chat_id, cmd_msg_id, cmd_account_id, author, command, "
                    "state, how, src_msg) VALUES ($1::uuid, $2, $3, $4, $5, $6, '', 'wait', $7, $4) RETURNING id",
                    str(uuid.uuid4()), kind, msg["chat_id"], msg["msg_id"], msg["account_id"],
                    msg["sender_id"] or 0, how)
                await pool.execute(
                    "UPDATE cbc.inbox SET used_by = $4 WHERE (account_id, chat_id, msg_id) = ($1, $2, $3)",
                    msg["account_id"], msg["chat_id"], msg["msg_id"], run_id)

    # ---- the preview and the question before a send (D-CBC-16) -----------------------------------------------
    async def _confirm(self, run: dict[str, Any], cfg: CBCConfig) -> None:
        """«Отправляем? да / нет»: the post as it will go to the bot and, answering it, the question. The run waits
        for the answer of a staff member: «да» lets it on, «нет» or no answer in time takes it off."""
        pool = self.svc.db.pool
        if run["confirm_at"] is None:
            await self._set(run, confirm_at=_now())
        key = f"{NAME}:{run['id']}:preview"
        tasks = {r["dedup_key"]: r for r in await pool.fetch(
            "SELECT dedup_key, status, reason_code, finished_at, delivered_msg_id FROM outbound_tasks "
            "WHERE dedup_key = ANY($1)", [key, f"{key}:q"])}
        if key not in tasks:
            await self._send_preview(run, cfg, key)
            return
        for name, what in ((key, "предпросмотр"), (f"{key}:q", "вопрос")):
            row = tasks.get(name)
            if row is not None and row["finished_at"] is not None and row["status"] != "delivered":
                await self._close_confirm(run, f"{_head(run)} ❌ {what} не отправлен")
                raise Refused(f"{what} не отправлен в группу: {row['reason_code'] or row['status']}")
        question = tasks.get(f"{key}:q")
        if question is None or question["delivered_msg_id"] is None:
            return  # on its way
        found = await self._answered(run, question["delivered_msg_id"], tasks[key]["delivered_msg_id"])
        if found is not None:
            word, msg = found
            who = f"TGID {msg['sender_id']}"
            await pool.execute(
                "UPDATE cbc.inbox SET used_by = $4 WHERE (account_id, chat_id, msg_id) = ($1, $2, $3)",
                msg["account_id"], msg["chat_id"], msg["msg_id"], run["id"])
            await self._remove(run, msg["msg_id"])
            if word == YES:
                await self._close_confirm(run, f"{_head(run)} ✅ подтверждено ({who})")
                await self._set(run, state="queued", confirmed_by=msg["sender_id"])
            else:
                await self._close_confirm(run, f"{_head(run)} 🚫 отменено ({who})")
                await self._set(run, state="cancelled", error=f"отменено: ответили «нет» ({who})",
                                finished_at=_now())
            return
        # A post may be answered until its time (and at least next_wait_s from the question); a watcher, next_wait_s.
        base = run["confirm_at"].timestamp() + cfg.next_wait_s
        deadline = max(run["run_at"].timestamp(), base) if run["kind"] == POST else base
        if time.time() > deadline:
            await self._close_confirm(run, f"{_head(run)} 🚫 не подтверждено вовремя")
            raise Refused("не подтверждено вовремя: ответа «да» или «нет» не было")

    async def _send_preview(self, run: dict[str, Any], cfg: CBCConfig, key: str) -> None:
        """The post exactly as the bot will get it (text with the link, the picture), and under it, answering it,
        the question that stands where /mailing stands in the dialog with the bot."""
        watch = run["kind"] == WATCH
        text, entities, _ = fill(run["plain"], _entities(run["entities"]), _channel_link(run) if watch else run["link"])
        account, chat = run["cmd_account_id"], run["chat_id"]
        if watch:
            ask = (f"{_head(run)} ❓ Следим за {run['watch_ref']} и отправляем посты со словом «{run['trg']}»? "
                   "Ссылка выше — пример: у настоящей будет ссылка на найденный пост.\nОтветьте да или нет")
        else:
            sched = describe(_when(run), await self._clocks(run), run["std"])
            ask = f"{_head(run)} ❓ Отправляем? {sched} → {cfg.bot}\nОтветьте да или нет"
        preview = OutboundDraft(
            chat_id=chat, text=text, entities=entities, rule="cbc.preview", via_account=account, dedup_key=key,
            media_chat_id=run["media_chat"], media_msg_id=run["media_msg"], priority=PRIORITY)
        preview.chain = [chain_step(OutboundDraft(
            chat_id=chat, text=ask, rule="cbc.question", via_account=account, dedup_key=f"{key}:q",
            priority=PRIORITY), reply_prev=True)]
        await self._outbox(preview)

    async def _answered(self, run: dict[str, Any], question_msg: int,
                        preview_msg: int | None) -> tuple[str, Any] | None:
        """The first «да» / «нет» of a staff member that answers this question: a reply to the question or to the
        preview, or - when it is the only question waiting in the group - a message after it."""
        pool = self.svc.db.pool
        rows = await pool.fetch(
            "SELECT * FROM cbc.inbox WHERE account_id = $1 AND chat_id = $2 AND msg_id > $3 AND used_by IS NULL "
            "AND NOT forwarded ORDER BY msg_id", run["cmd_account_id"], run["chat_id"], question_msg)
        if not rows:
            return None
        others = await pool.fetch(
            "SELECT state FROM cbc.runs WHERE chat_id = $1 AND id <> $2 AND state IN ('ask', 'confirm')",
            run["chat_id"], run["id"])
        asks, confirms = sum(r["state"] == "ask" for r in others), sum(r["state"] == "confirm" for r in others)
        directory = self.svc.runtime().directory
        for msg in rows:
            word = answer_of(msg["plain"])
            if word is None or directory.user_role(msg["sender_id"]) not in STAFF:
                continue
            if msg["reply_to"] is not None:
                if msg["reply_to"] in (question_msg, preview_msg):
                    return word, msg
                continue  # it answers another message
            if asks:
                continue  # it is the answer to the question about the picture
            if not confirms:
                return word, msg
            # Several questions wait and it answers none: it is dropped, not kept for the one that stays last.
            await pool.execute(
                "UPDATE cbc.inbox SET used_by = -1 WHERE (account_id, chat_id, msg_id) = ($1, $2, $3)",
                msg["account_id"], msg["chat_id"], msg["msg_id"])
        return None

    async def _close_confirm(self, run: dict[str, Any], text: str) -> None:
        """The preview goes; the question stays and says how it ended (the feedback of the answer)."""
        pool = self.svc.db.pool
        key = f"{NAME}:{run['id']}:preview"
        for name in (key, f"{key}:q"):
            await _cancel(pool, name, NAME)  # one that is not sent yet is not sent
        rows = {r["dedup_key"]: r for r in await pool.fetch(
            "SELECT dedup_key, status, delivered_msg_id, account_id FROM outbound_tasks WHERE dedup_key = ANY($1)",
            [key, f"{key}:q"])}
        preview, question = rows.get(key), rows.get(f"{key}:q")
        if preview is not None and preview["status"] == "delivered" and preview["delivered_msg_id"]:
            await self._remove(run, preview["delivered_msg_id"])
        if question is not None and question["status"] == "delivered" and question["delivered_msg_id"]:
            await self._outbox(OutboundDraft(
                chat_id=run["chat_id"], text=text, rule="cbc.question.edit", action="edit",
                target_msg_id=question["delivered_msg_id"], via_account=question["account_id"],
                dedup_key=f"{key}:q:edit"))
    # ---- contests (D-CBC-17) --------------------------------------------------------------------------------
    def _work_group(self) -> int | None:
        """The work group (the first with the role cbc the pool is in): reports of contests go there."""
        for chat in sorted(self.svc.chats()):
            if chat < 0 and self._role(chat) == ROLE:
                return chat
        return None

    def _contest_account(self, contest: ContestConfig) -> int | None:
        """The account that publishes: any active account of the pool in both channels (it reads the picture of
        the source post and posts in the target), bots first (customer, 2026-12-09)."""
        chats = self.svc.chats()
        source, target = chats.get(contest.source, ([], None))[0], chats.get(contest.target, ([], None))[0]
        ready = [(kind != "bot", account) for account, kind in self.svc.accounts().items()
                 if account in source and account in target]
        return min(ready)[1] if ready else None

    def _contest_mailer(self, row: dict[str, Any]) -> int:
        """The account that sends the post to the bot: a bot can not write to a bot, so a user account; the one
        that published, or another active user account in the source channel (it reads the picture)."""
        accounts = self.svc.accounts()
        if accounts.get(row["account_id"]) == "user":
            return int(row["account_id"])
        source = self.svc.chats().get(row["media_chat"], ([], None))[0] if row["media_chat"] else list(accounts)
        users = sorted(a for a, kind in accounts.items() if kind == "user" and a in source)
        if not users:
            raise Refused("нет активного пользовательского аккаунта для отправки боту")
        return users[0]

    async def _contest_post(self, ev: RawEvent, contest: ContestConfig) -> None:
        try:
            async with self._lock:  # one post at a time: the open contest is one
                await self._contest_take(ev, contest)
        except Exception:
            log.exception("CBC: post %s of the contest channel is not taken", ev.msg_id)

    async def _contest_take(self, ev: RawEvent, contest: ContestConfig) -> None:
        """A new post of the source channel: the final (a list of winners) closes the open contest, the start (an
        emoji) opens one; anything else, a second start, a final without a start - told, not published."""
        assert ev.chat_id is not None and ev.date is not None
        pool = self.svc.db.pool
        if await pool.fetchval(  # every account in the channel gets the post: it is taken once
                "SELECT 1 FROM cbc.contests WHERE source_chat = $1 AND $2 IN (start_msg, final_msg) "
                "UNION ALL SELECT 1 FROM cbc.contest_skips WHERE source_chat = $1 AND source_msg = $2",
                ev.chat_id, ev.msg_id):
            return
        text = _plain(ev)
        if await pool.fetchval(  # a post of Content itself (D-BOT-12) - and its edit - is no contest
                "SELECT 1 FROM outbound_tasks WHERE chat_id = $1 AND module = $2 AND rule = 'cbc.content' "
                "AND created_at > now() - interval '1 day' AND (delivered_msg_id = $3 OR text = $4) LIMIT 1",
                ev.chat_id, NAME, ev.msg_id, text):
            return
        account = self._contest_account(contest)
        if account is None:
            await self._contest_skip(ev, "нет активного аккаунта, который состоит в обоих каналах")
            return
        opened = await pool.fetchrow("SELECT * FROM cbc.contests WHERE state = 'open'")
        link = message_link(ev.chat_id, ev.msg_id)
        winners = winners_of(text)
        if winners:
            if opened is None:
                await self._contest_skip(ev, "нет открытого конкурса: финал не публикуется")
                return
            chosen = pick(winners, contest.max_winners)
            plain, entities = contest_build(contest.final_text, opened["emoji"],
                                            _entity_of(opened["emoji_entity"]), chosen)
            async with pool.acquire() as conn, conn.transaction():
                await conn.execute(
                    "UPDATE cbc.contests SET state = 'closed', final_msg = $2, final_at = $3, final_link = $4, "
                    "winners_total = $5, winners_count = $6, winners = $7, winners_all = $8 WHERE id = $1",
                    opened["id"], ev.msg_id, ev.date, link, len(winners), len(chosen), chosen, winners)
                await self._contest_queue(conn, opened["id"], "final", ev, plain, entities, account, contest)
            log.info("CBC: contest %s closed by post %s: %s of %s winners", opened["id"], ev.msg_id, len(chosen),
                     len(winners))
            return
        found = first_emoji(text, list(ev.entities or []))
        if found is None:
            await self._contest_skip(ev, "нет ни смайлика (начало), ни списка победителей (финал)")
            return
        if opened is not None:
            await self._contest_skip(ev, f"конкурс №{opened['id']} ещё открыт: второе начало не публикуется")
            return
        emoji, entity = found
        plain, entities = contest_build(contest.start_text, emoji, entity)
        async with pool.acquire() as conn, conn.transaction():
            contest_id = await conn.fetchval(
                "INSERT INTO cbc.contests (state, source_chat, start_msg, start_at, start_link, emoji, emoji_entity) "
                "VALUES ('open', $1, $2, $3, $4, $5, $6::jsonb) RETURNING id",
                ev.chat_id, ev.msg_id, ev.date, link, emoji, json.dumps(entity) if entity else None)
            await self._contest_queue(conn, contest_id, "start", ev, plain, entities, account, contest)
        log.info("CBC: contest %s opened by post %s", contest_id, ev.msg_id)

    async def _contest_queue(self, conn: Any, contest_id: int, phase: str, ev: RawEvent, plain: str,
                             entities: list[dict[str, Any]], account: int, contest: ContestConfig) -> None:
        assert ev.date is not None
        media = (ev.chat_id, ev.msg_id) if ev.media_type else (None, None)
        await conn.execute(
            "INSERT INTO cbc.contest_posts (contest_id, phase, source_msg, plain, entities, media_chat, media_msg, "
            "target_chat, account_id, publish_at, state, report_chat) "
            "VALUES ($1, $2, $3, $4, $5::jsonb, $6, $7, $8, $9, $10, 'queued', $11) ON CONFLICT DO NOTHING",
            contest_id, phase, ev.msg_id, plain, json.dumps(entities, ensure_ascii=False), media[0], media[1],
            contest.target, account, ev.date + timedelta(seconds=contest.delay_s), self._work_group())

    async def _contest_skip(self, ev: RawEvent, reason: str) -> None:
        """A post not taken: kept with the reason, told once in the work group."""
        assert ev.chat_id is not None
        new = await self.svc.db.pool.fetchval(
            "INSERT INTO cbc.contest_skips (source_chat, source_msg, reason) VALUES ($1, $2, $3) "
            "ON CONFLICT DO NOTHING RETURNING 1", ev.chat_id, ev.msg_id, reason)
        log.info("CBC: contest post %s of %s not taken: %s", ev.msg_id, ev.chat_id, reason)
        group = self._work_group()
        if new and group is not None:
            link = message_link(ev.chat_id, ev.msg_id) or f"№{ev.msg_id}"
            await self._outbox(OutboundDraft(
                chat_id=group, text=f"{PREFIX} 🏆 ❌ пост {link}: {reason}", rule="cbc.contest.report",
                dedup_key=f"{NAME}:contest:skip:{ev.chat_id}:{ev.msg_id}"))

    async def _contests(self) -> None:
        """The posts of contests on their way: to the target channel at their time, then to the bot."""
        cfg = self.cfg()
        for row in map(dict, await self.svc.db.pool.fetch(
                "SELECT * FROM cbc.contest_posts WHERE NOT closed ORDER BY id")):
            try:
                await self._contest_step(row, cfg)
            except Refused as exc:
                log.info("CBC: contest %s, %s failed: %s", row["contest_id"], row["phase"], exc)
                await self._contest_set(row, state="failed", error=str(exc))
            await self._contest_report(row, cfg)

    async def _contest_set(self, row: dict[str, Any], **values: Any) -> None:
        row.update(values)
        sets = ", ".join(f"{c} = ${i + 2}" for i, c in enumerate(values))
        await self.svc.db.pool.execute(f"UPDATE cbc.contest_posts SET {sets} WHERE id = $1", row["id"],
                                       *values.values())

    async def _contest_step(self, row: dict[str, Any], cfg: CBCConfig) -> None:
        key = f"{NAME}:contest:{row['contest_id']}:{row['phase']}"
        tasks = {r["dedup_key"]: r for r in await self.svc.db.pool.fetch(
            "SELECT dedup_key, status, reason_code, finished_at, delivered_msg_id FROM outbound_tasks "
            "WHERE dedup_key = ANY($1)", [f"{key}:post", f"{key}:bot:0", f"{key}:bot:1"])}
        entities = _entities(row["entities"])  # always raw: the text is not markdown
        if row["state"] == "queued":
            post = tasks.get(f"{key}:post")
            if post is None:
                # The account is chosen again when the post is made: the one taken may be gone by now.
                fresh = self._contest_account(cfg.contest) if cfg.contest is not None else None
                if fresh is not None and fresh != row["account_id"]:
                    await self._contest_set(row, account_id=fresh)
                await self._outbox(OutboundDraft(
                    chat_id=row["target_chat"], text=row["plain"], entities=entities, rule="cbc.contest.post",
                    via_account=row["account_id"], dedup_key=f"{key}:post", media_chat_id=row["media_chat"],
                    media_msg_id=row["media_msg"],
                    not_before_s=max(0.0, row["publish_at"].timestamp() - time.time()) or None))
                return
            if post["finished_at"] is None:
                return
            if post["status"] != "delivered":
                raise Refused(f"публикация в канал: {post['reason_code'] or post['status']}")
            msg = post["delivered_msg_id"]
            await self._contest_set(row, state="published", target_msg=msg,
                                    target_link=message_link(row["target_chat"], msg) if msg else None)
        if row["state"] == "published":
            if tasks.get(f"{key}:bot:0") is None:
                mailer = self._contest_mailer(row)
                bot = await self._resolve(mailer, cfg.bot)
                first = OutboundDraft(
                    chat_id=bot, text=row["plain"], entities=entities, rule="cbc.contest.bot", sender="user",
                    via_account=mailer, dedup_key=f"{key}:bot:0", media_chat_id=row["media_chat"],
                    media_msg_id=row["media_msg"])
                first.chain = [chain_step(OutboundDraft(
                    chat_id=bot, text=cfg.command, rule="cbc.contest.command", via_account=mailer, sender="user",
                    dedup_key=f"{key}:bot:1", priority=PRIORITY), reply_prev=True)]
                await self._outbox(first)
                return
            for i in range(2):
                step = tasks.get(f"{key}:bot:{i}")
                if step is None or step["finished_at"] is None:
                    return
                if step["status"] != "delivered":
                    what = "пост" if i == 0 else cfg.command
                    raise Refused(f"отправка в {cfg.bot} ({what}): {step['reason_code'] or step['status']}")
            await self._contest_set(row, state="done")

    async def _contest_report(self, row: dict[str, Any], cfg: CBCConfig) -> None:
        """One message in the work group per post of a contest, edited as it goes; it stays."""
        pool = self.svc.db.pool
        contest = await pool.fetchrow("SELECT winners_count, winners_total FROM cbc.contests WHERE id = $1",
                                      row["contest_id"])
        what = "начало" if row["phase"] == "start" else "финал"
        if row["phase"] == "final" and contest is not None and contest["winners_count"] is not None:
            what += f" · победителей: {contest['winners_count']} из {contest['winners_total']}"
        head = f"{PREFIX} 🏆 Конкурс №{row['contest_id']}: {what}"
        target = self.svc.chats().get(row["target_chat"], ([], None))[1] or "канал"
        when = row["publish_at"].astimezone(ZoneInfo(cfg.timezone)).strftime("%d.%m %H:%M")
        link = row["target_link"] or ""
        text = {
            "queued": f"{head} → «{target}» в {when}",
            "published": f"{head}\n✅ опубликовано: {link}\n⏳ отправляю в {cfg.bot}",
            "done": f"{head}\n✅ опубликовано: {link}\n✅ отправлено в {cfg.bot} + {cfg.command}",
            "failed": f"{head}\n❌ {row['error']}",
        }[row["state"]]
        final = row["state"] in ("done", "failed")
        if text == row["shown"]:
            if final and not row["closed"]:
                await self._contest_set(row, closed=True)
            return
        chat = row["report_chat"] or self._work_group()
        if chat is None:
            if final:
                await self._contest_set(row, closed=True)
            return
        rkey = f"{NAME}:contest:{row['contest_id']}:{row['phase']}:report"
        sent = await pool.fetchrow(
            "SELECT status, delivered_msg_id, account_id, finished_at FROM outbound_tasks WHERE dedup_key = $1", rkey)
        if sent is None:
            await self._outbox(OutboundDraft(chat_id=chat, text=text, rule="cbc.contest.report", dedup_key=rkey))
            await self._contest_set(row, shown=text, report_chat=chat, closed=final)
            return
        if sent["finished_at"] is None:
            return
        if sent["status"] != "delivered" or sent["delivered_msg_id"] is None:
            if final:
                await self._contest_set(row, closed=True)
            return
        edits = row["edits"] + 1
        await self._outbox(OutboundDraft(
            chat_id=chat, text=text, rule="cbc.contest.report.edit", action="edit",
            target_msg_id=sent["delivered_msg_id"], via_account=sent["account_id"], dedup_key=f"{rkey}:edit:{edits}"))
        await self._contest_set(row, shown=text, edits=edits, closed=final)
    # ---- the watcher (D-CBC-14) ------------------------------------------------------------------------------
    async def _arm(self, run: dict[str, Any]) -> None:
        """The channel of a watcher: its id (a @name is read once by the account of the command), and that
        account must be in it - it is the one that sees the new posts."""
        chat, user = channel_ref(run["watch_ref"])
        account = run["cmd_account_id"]
        if chat is None:
            assert user is not None
            if self.svc.resolve is None:
                return
            try:
                chat = await self.svc.resolve(account, f"@{user}")
            except FloodWait:
                return  # the next tick tries again
            except TelegramError as exc:
                raise Refused(f"канал {run['watch_ref']}: {exc.code}") from exc
        if account not in self.svc.chats().get(chat, ([], None))[0]:
            raise Refused(f"аккаунт {account} не состоит в канале {run['watch_ref']}: он и смотрит новые посты")
        if run["plain"] is None or fill(run["plain"], _entities(run["entities"]), "https://t.me/x")[2] == 0:
            raise Refused(f"в шаблоне №{run['text_id']} нет ссылки nullink")
        media = await self._picture(run, account)
        await self._set(run, state="confirm", watch_chat=chat, watch_user=user, account_id=account,
                        media_chat=media[0], media_msg=media[1])
        log.info("CBC: watcher %s asks to watch %s (%s) for «%s»", run["id"], run["watch_ref"], chat, run["trg"])

    async def _hit(self, ev: RawEvent) -> None:
        """A new post of a watched channel: each watcher whose word is in it makes a run of a post at its time."""
        try:
            text = _plain(ev)
            for w in self._watches.get(ev.chat_id or 0, []):
                if not matches_trigger(w["trg"], text):
                    continue
                cfg = self.cfg()
                clocks = await self._clocks(w)
                assert ev.date is not None
                at = watch_moment(_watch_when(w), clocks, w["delay_s"], ev.date, cfg.timezone)
                if at is None:
                    log.warning("CBC: watcher %s took post %s but has no time for it", w["id"], ev.msg_id)
                    continue
                local = at.astimezone(ZoneInfo(cfg.timezone))
                run_id = await self.svc.db.pool.fetchval(
                    "INSERT INTO cbc.runs (trace_id, kind, chat_id, cmd_msg_id, cmd_account_id, author, command, "
                    "state, text_id, pic_id, plain, entities, sched, son, year_given, clock, run_at, how, parent, "
                    "src_msg, post_chat) VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, 'wait', $8, $9, $10, $11, "
                    "'once', $12, true, $13, $14, 'watch', $15, $16, $17) "
                    "ON CONFLICT (parent, src_msg) WHERE parent IS NOT NULL DO NOTHING RETURNING id",
                    str(uuid.uuid4()), POST, w["chat_id"], w["cmd_msg_id"], w["cmd_account_id"], w["author"],
                    w["command"], w["text_id"], w["pic_id"], w["plain"], w["entities"], local.date(),
                    [f"{local:%H:%M}"], at, w["id"], ev.msg_id, ev.chat_id)
                if run_id is not None:
                    log.info("CBC: watcher %s took post %s of %s: run %s at %s", w["id"], ev.msg_id, ev.chat_id,
                             run_id, at)
        except Exception:
            log.exception("CBC: post %s of %s not checked by the watchers", ev.msg_id, ev.chat_id)

    async def _told(self) -> None:
        """A delete in cbcdb not tied to a report (a command, a card) that Telegram refused: told there once."""
        pool = self.svc.db.pool
        for row in await pool.fetch(
                "SELECT o.id, o.chat_id FROM outbound_tasks o WHERE o.dedup_key LIKE $1 AND o.finished_at IS NOT NULL "
                "AND o.status <> 'delivered' AND NOT EXISTS (SELECT 1 FROM cbc.told t WHERE t.task_id = o.id) "
                "ORDER BY o.id", f"{NAME}:db:%:remove%"):
            await self._outbox(OutboundDraft(
                chat_id=row["chat_id"], text=f"{PREFIX} ⚠️ {NO_RIGHTS}", rule="cbc.told", kind="command_reply",
                delete_after_s=DB_TTL_S, dedup_key=f"{NAME}:told:{row['id']}"))
            await pool.execute("INSERT INTO cbc.told (task_id) VALUES ($1) ON CONFLICT DO NOTHING", row["id"])

    # ---- the post: find it, keep what each send needs ------------------------------------------------------
    async def _prepare(self, run: dict[str, Any], msg: dict[str, Any], cfg: CBCConfig) -> None:
        """The post of the run: its link, the bot, the account, the picture (its card in cbcdb, D-CBC-12)."""
        post = await self._find_post(msg, cfg)
        name = cfg.channel if isinstance(cfg.channel, str) and not cfg.channel.lstrip("-").isdigit() else ""
        await self._ready(run, post, post_link(cfg.link, self._channel_or_refuse(cfg), post, name), cfg)

    async def _prepare_watch(self, run: dict[str, Any], cfg: CBCConfig) -> None:
        """A post a watcher took (D-CBC-14): the link to it, public when the channel has a name."""
        user = await self.svc.db.pool.fetchval("SELECT watch_user FROM cbc.runs WHERE id = $1", run["parent"])
        template = "https://t.me/{username}/{post}" if user else "https://t.me/c/{channel}/{post}"
        await self._ready(run, run["src_msg"], post_link(template, run["post_chat"], run["src_msg"], user or ""), cfg)

    async def _ready(self, run: dict[str, Any], post: int, link: str, cfg: CBCConfig) -> None:
        await self._set(run, post_msg=post, link=link)
        if run["plain"] is None:
            raise Refused(f"шаблона №{run['text_id']} нет")
        if fill(run["plain"], _entities(run["entities"]), link)[2] == 0:
            raise Refused(f"в шаблоне №{run['text_id']} нет ссылки nullink")
        account = run["cmd_account_id"]  # it sees the forwarded post
        if self.svc.accounts().get(account) != "user":
            raise Refused(f"аккаунт {account} не активен (или это бот)")
        bot = await self._resolve(account, cfg.bot)
        media = await self._picture(run, account)
        # A post of a person is shown and asked about first; one a watcher took was agreed at the watcher (D-CBC-16).
        await self._set(run, state="confirm" if run["how"] == "command" else "queued", target=bot,
                        account_id=account, media_chat=media[0], media_msg=media[1])

    async def _picture(self, run: dict[str, Any], account: int) -> tuple[int | None, int | None]:
        """Where the picture of the run is read: its card in cbcdb; (None, None) for a send without one."""
        if run["pic_id"] is None:
            return None, None
        pic = await self.svc.db.pool.fetchrow("SELECT card_chat, card_msg FROM cbc.pics WHERE id = $1", run["pic_id"])
        if pic is None or pic["card_msg"] is None:
            raise Refused(f"изображения №{run['pic_id']} нет")
        if account not in self.svc.chats().get(pic["card_chat"], ([], None))[0]:
            raise Refused(f"аккаунт {account} не состоит в группе cbc db: изображение не прочитать")
        return pic["card_chat"], pic["card_msg"]

    async def _find_post(self, msg: dict[str, Any], cfg: CBCConfig) -> int:
        """The number of the post in the channel (D-CBC-4): from the forward header, checked in cbc.posts or
        read from the channel; a forward that hides its source is found in cbc.posts by its text."""
        pool = self.svc.db.pool
        channel = self._channel_or_refuse(cfg)
        if msg["fwd_chat_id"] is not None:
            if msg["fwd_chat_id"] != channel:
                raise Refused(f"пост переслан не из канала {cfg.channel}")
            post = int(msg["fwd_msg_id"])
            if await pool.fetchval("SELECT 1 FROM cbc.posts WHERE channel_id = $1 AND msg_id = $2",
                                   channel, post):
                return post
            return await self._read_post(post, cfg)
        found = await pool.fetchval(
            "SELECT msg_id FROM cbc.posts WHERE channel_id = $1 AND md5(plain) = md5($2) AND plain = $2 "
            "ORDER BY msg_id DESC LIMIT 1", channel, msg["plain"])
        if found is None:
            raise Refused("источник пересылки скрыт, а поста с таким текстом в канале нет")
        return int(found)

    async def _read_post(self, post: int, cfg: CBCConfig) -> int:
        """A post older than the copies in cbc.posts: one read of the channel by an account in it."""
        channel = self._channel_or_refuse(cfg)
        members, _ = self.svc.chats().get(channel, ([], None))
        readers = [a for a in members if a in self.svc.accounts()]
        if not readers or self.svc.read_history is None:
            raise Refused(f"поста {post} нет в базе, а ни один активный аккаунт не состоит в канале")
        try:
            events = await self.svc.read_history(readers[0], channel, post - 1, 1)
        except FloodWait:
            raise
        except TelegramError as exc:
            raise Refused(f"канал {cfg.channel}: {exc.code}") from exc
        ev = next((e for e in events if e.msg_id == post), None)
        if ev is None:
            raise Refused(f"поста {post} в канале нет")
        await self._store_post(ev)
        return post

    async def _resolve(self, account: int, ref: str) -> int:
        ref = ref.strip()
        if ref.lstrip("-").isdigit():
            return int(ref)
        assert self.svc.resolve is not None
        try:
            return await self.svc.resolve(account, ref)
        except FloodWait:
            raise
        except TelegramError as exc:
            raise Refused(f"получатель {ref}: {exc.code}") from exc

    # ---- the sends: one at a time, `run_at` is the current one (D-CBC-11) ------------------------------------
    async def _tick(self, run: dict[str, Any], cfg: CBCConfig) -> None:
        if run["how"] == CONTENT:
            try:
                await self._tick_one(run, cfg)
            except Refused as exc:  # one send of a mailing of Content fails, the schedule goes on
                if time.time() < run["run_at"].timestamp() + CARD_WAIT_S:
                    # Its time has not come: tried again at the next tick, the group cbc told once - not a failure
                    # (2026-12-18: run 140 «failed» 24 days in 12 s, each date at once after the other).
                    error = str(exc)
                    local = run["run_at"].astimezone(ZoneInfo(cfg.timezone))
                    await self._content_told(
                        run, f"{PREFIX} ⚠️ Content #{run['id']} · {local:%d.%m %H:%M}: {error} — повторю до времени "
                             f"отправки", "early:" + hashlib.md5(error.encode()).hexdigest()[:12])
                    return
                await self._done_send(run, False, str(exc), cfg)
            return
        await self._tick_one(run, cfg)

    async def _tick_one(self, run: dict[str, Any], cfg: CBCConfig) -> None:
        at: datetime = run["run_at"]
        late = time.time() - at.timestamp()
        if run["how"] == CONTENT and late < -CHECK_S and not run["missing"]:
            await self._check(run, late)  # far from its time: only a warning if something is wrong (D-CBC-27)
            return
        if run["sched"] == RULE and late < -mailings.AHEAD_S:
            return  # a rule may be years ahead
        if run["missing"]:
            if late >= 0:
                local = at.astimezone(ZoneInfo(cfg.timezone))
                await self._done_send(run, False, f"в {local:%m.%Y} нет {run['sday']} числа", cfg)
            return
        attempt = 0
        if run["how"] == CONTENT:
            tries = await _attempts(self.svc.db.pool, _rid(run), at)
            attempt = max(len(tries) - 1, 0)
            last = tries[-1] if tries else None
            if (last is not None and last["finished_at"] is not None and last["status"] != "delivered"
                    and len(tries) < MAX_ATTEMPTS and late <= cfg.run_timeout_s):
                # The post was not delivered: the same send again by another account of the pool (2026-12-18).
                failed = {int(r["account_id"]) for r in tries if r["account_id"] is not None}
                try:
                    ready = await self._check(run, late, avoid=frozenset(failed))
                    if ready is not None:
                        await self._queue_content(run, _send_key(_rid(run), at, len(tries)), cfg, ready)
                    return
                except Refused as exc:  # no other account: the send fails with the reason of the last attempt
                    log.info("CBC: run %s, no other account for the send of %s: %s", run["id"], at, exc)
        key = _send_key(_rid(run), at, attempt)
        rows = {r["dedup_key"]: r for r in await self.svc.db.pool.fetch(
            "SELECT dedup_key, status, reason_code, finished_at, delivered_msg_id, account_id FROM outbound_tasks "
            "WHERE dedup_key = ANY($1)", [f"{key}:0", f"{key}:1"])}
        first = rows.get(f"{key}:0")
        if first is None:
            if late > cfg.run_timeout_s:
                why = ("пропущено: в это время Autocash не работал" if run["pic_src"] is None else
                       f"не отправлено: нет пикчи «{design.title(run['pic_src'])}» на "
                       f"{at.astimezone(ZoneInfo(cfg.timezone)):%d.%m}")
                await self._done_send(run, False, why, cfg)
            elif run["how"] == CONTENT:
                ready = await self._check(run, late)
                # «Актуал матч»: the picture of the day at the very time of the send (D-CBC-22)
                if ready is not None and (run["pic_src"] is None or late >= 0):
                    await self._queue_content(run, key, cfg, ready)
            else:
                await self._queue_send(run, key, cfg)
            return
        steps = 1 if run["how"] == CONTENT and (run["target"] or 0) < 0 else 2  # a channel: no command
        for i in range(steps):
            row = rows.get(f"{key}:{i}")
            if row is None or row["finished_at"] is None:
                if late > cfg.run_timeout_s:
                    await _cancel(self.svc.db.pool, f"{key}:{i}", NAME)
                    await self._done_send(run, False, f"не доставлено за {cfg.run_timeout_s:.0f} с после "
                                                      f"назначенного времени", cfg)
                return  # on its way, or not made yet: the step before is not delivered
            if row["status"] != "delivered":
                what = "пост" if i == 0 else "команда"
                await self._done_send(run, False, f"шаг {i + 1} ({what}): {row['reason_code'] or row['status']}",
                                      cfg)
                return
        if steps == 1 and not await self._to_group(run):  # to a group a user account wrote it whole (D-CBC-28)
            await self._post_edit(run, key, first, cfg)  # Content 3.0: the text of the post by an admin (D-BOT-12)
            return
        await self._done_send(run, True, None, cfg)

    async def _to_group(self, run: dict[str, Any]) -> bool:
        what = await self.svc.db.pool.fetchval("SELECT what FROM cbc.content_targets WHERE code = $1", run["ctarget"])
        return bool(what == sources.GROUP)

    async def _post_edit(self, run: dict[str, Any], key: str, first: Any, cfg: CBCConfig) -> None:
        """The post of a bot in a channel gets its text from an admin with Premium (custom emoji), priority 2, within
        30 s and 10 tries; else it is deleted and the group cbc gets a pinned warning (CBC_publish)."""
        pool, at = self.svc.db.pool, run["run_at"]
        await pool.execute(
            "INSERT INTO cbc.post_edits (run_id, at, chat_id, msg_id, poster, posted_at) VALUES ($1, $2, $3, $4, $5, "
            "$6) ON CONFLICT DO NOTHING", run["id"], at, run["target"], first["delivered_msg_id"],
            first["account_id"], first["finished_at"])
        row = await pool.fetchrow("SELECT * FROM cbc.post_edits WHERE run_id = $1 AND at = $2", run["id"], at)
        if row["state"] == "done":
            await self._done_send(run, True, None, cfg)
            return
        if row["msg_id"] is None:
            await self._edit_failed(run, row, "номер поста неизвестен", cfg)
            return
        age = time.time() - row["posted_at"].timestamp()
        tries = int(row["tries"])
        task = await pool.fetchrow("SELECT status, reason_code, finished_at, created_at, last_wait_reason "
                                   "FROM outbound_tasks WHERE dedup_key = $1", f"{key}:e{tries}") if tries else None
        stuck = False
        if (task is not None and task["finished_at"] is None and age <= publish.EDIT_WINDOW_S
                and tries < publish.EDIT_TRIES and time.time() - task["created_at"].timestamp() > publish.EDIT_STUCK_S):
            # it waits for its account or is refused: the next one tries
            stuck = await _cancel(pool, f"{key}:e{tries}", NAME, retrying=True)
        if task is not None and task["finished_at"] is None and not stuck:
            if age > publish.EDIT_WINDOW_S and await _cancel(pool, f"{key}:e{tries}", NAME, retrying=True):
                await self._edit_failed(run, row, f"не отредактирован за {publish.EDIT_WINDOW_S:.0f} с", cfg)
            return
        if task is not None and task["status"] == "delivered":
            await pool.execute("UPDATE cbc.post_edits SET state = 'done' WHERE run_id = $1 AND at = $2", run["id"], at)
            await self._done_send(run, True, None, cfg)
            return
        last = (f"{task['last_wait_reason'] if stuck else task['reason_code'] or task['status']}"
                if task is not None else None)
        if tries >= publish.EDIT_TRIES or age > publish.EDIT_WINDOW_S:
            why = (f"попыток: {tries}" if tries >= publish.EDIT_TRIES
                   else f"не отредактирован за {publish.EDIT_WINDOW_S:.0f} с")
            await self._edit_failed(run, row, why + (f", последняя ошибка: {last}" if last else ""), cfg)
            return
        editors = (await publish.admins(self.svc, int(row["chat_id"]))).editors
        if not editors:
            if age > publish.EDIT_WINDOW_S / 2:
                await self._edit_failed(run, row, "ни у одного пользовательского аккаунта пула нет прав "
                                                  "администратора в канале", cfg)
            return
        editors = publish.soonest(self.svc, editors, int(row["chat_id"])) or editors
        text, entities = run["plain"], _entities(run["entities"])
        if run["link"]:
            text, entities, _ = fill(text, entities, run["link"])
        editor = editors[tries % len(editors)]
        assert self.svc.outbox is not None
        await self.svc.outbox(OutboundDraft(
            chat_id=int(row["chat_id"]), text=text, entities=entities, rule="cbc.content.edit", action="edit",
            target_msg_id=int(row["msg_id"]), via_account=editor, sender="user", priority=publish.EDIT_PRIORITY,
            dedup_key=f"{key}:e{tries + 1}"), NAME)
        await pool.execute("UPDATE cbc.post_edits SET tries = tries + 1 WHERE run_id = $1 AND at = $2", run["id"], at)

    async def _edit_failed(self, run: dict[str, Any], row: Any, why: str, cfg: CBCConfig) -> None:
        """The post goes from the channel (the bot that posted it), the group cbc is told and the message pinned."""
        pool, at = self.svc.db.pool, run["run_at"]
        await pool.execute("UPDATE cbc.post_edits SET state = 'failed', error = $3 WHERE run_id = $1 AND at = $2",
                           run["id"], at, why)
        if row["msg_id"] is not None:
            assert self.svc.outbox is not None
            await self.svc.outbox(OutboundDraft(
                chat_id=int(row["chat_id"]), text="", rule="cbc.content.delete", action="delete",
                target_msg_id=int(row["msg_id"]), prefer_account=row["poster"], priority=publish.EDIT_PRIORITY,
                dedup_key=f"{_send_key(_rid(run), at)}:del"), NAME)
        await self._done_send(run, False, f"текст поста не отредактирован ({why}), пост удалён из канала", cfg,
                              important=True)

    async def _queue_send(self, run: dict[str, Any], key: str, cfg: CBCConfig) -> None:
        text, entities, _ = fill(run["plain"], _entities(run["entities"]), run["link"])
        account, bot = run["account_id"], run["target"]
        if run["pic_id"] is not None:  # the card as it is now: it may have moved to a new cbcdb (D-CBC-14)
            pic = await self.svc.db.pool.fetchrow("SELECT card_chat, card_msg FROM cbc.pics WHERE id = $1",
                                                  run["pic_id"])
            if pic is not None and pic["card_msg"] is not None:
                run["media_chat"], run["media_msg"] = pic["card_chat"], pic["card_msg"]
        first = OutboundDraft(
            chat_id=bot, text=text, entities=entities, rule="cbc.post", via_account=account, sender="user",
            dedup_key=f"{key}:0",
            media_chat_id=run["media_chat"], media_msg_id=run["media_msg"], priority=PRIORITY,
            not_before_s=max(0.0, run["run_at"].timestamp() - time.time()) or None)
        first.chain = [chain_step(OutboundDraft(chat_id=bot, text=cfg.command, rule="cbc.command", sender="user",
                                                via_account=account, dedup_key=f"{key}:1", priority=PRIORITY),
                                  reply_prev=True)]
        await self._outbox(first)

    async def _check(self, run: dict[str, Any], late: float,
                     avoid: frozenset[int] = frozenset()) -> publish.Admins | None:
        """May this send go (D-CBC-27)? Who posts and who edits; None - Telegram is still being asked (the other
        runs do not wait); Refused - no, and why. Far from the time - once (on the last day once an hour),
        from CHECK_S before it - again, whatever was found earlier."""
        near, key, now = late >= -CHECK_S, (run["id"], run["run_at"], avoid), time.monotonic()
        kept = self._checks.get(key)
        if kept is not None:
            task, began = kept
            if not task.done():
                return None
            keep = CHECK_KEEP_S if near else EARLY_AGAIN_S if late > -mailings.AHEAD_S else float("inf")
            if now - began < keep:
                error = task.exception()
                if error is not None:
                    raise Refused(str(error) if isinstance(error, publish.NotReady | Refused) else
                                  f"проверка перед отправкой не удалась: {type(error).__name__}")
                found, was_near = task.result()
                if was_near or not near:
                    return found
        if len(self._checks) > 500:
            self._checks = {k: v for k, v in self._checks.items() if not v[0].done()}
        look = asyncio.create_task(self._look(dict(run), near, avoid), name=f"cbc-check-{run['id']}")
        self._checks[key] = (look, now)
        return None

    async def _look(self, run: dict[str, Any], near: bool, avoid: frozenset[int]) -> tuple[publish.Admins, bool]:
        """The check itself; its result is kept in the run for the site."""
        pool = self.svc.db.pool
        error: str | None = None
        try:
            tgt = await pool.fetchrow("SELECT * FROM cbc.content_targets WHERE code = $1", run["ctarget"])
            if tgt is None:
                raise Refused(f"адреса {run['ctarget']} нет")
            media: int | None = None
            if run["pic_id"] is not None:
                media = await pool.fetchval("SELECT card_chat FROM cbc.pics WHERE id = $1", run["pic_id"])
            if tgt["what"] == sources.GROUP:
                return await publish.check_group(self.svc, int(tgt["chat_ref"]), tgt["title"], media_chat=media,
                                                 near=near, avoid=avoid), near
            if tgt["kind"] == "channel":
                return await publish.check(self.svc, int(tgt["chat_ref"]), tgt["title"], media_chat=media,
                                           button=bool(run["button_url"]), near=near, avoid=avoid), near
            chats = self.svc.chats()
            users = sorted(a for a, kind in self.svc.accounts().items() if kind == "user" and a not in avoid
                           and (media is None or a in chats.get(media, ([], None))[0]))
            if not users:
                raise Refused("нет пользовательского аккаунта" + (" в cbc db" if media else "") + " для отправки боту")
            if near:
                ready = [a for a in users if (w := self.svc.write_wait(a, 0)) is not None and w <= publish.MAX_WAIT_S]
                if not ready:
                    raise Refused("отправить боту некому: аккаунты на паузе (FloodWait, лимит или выключен Outbox)")
                users = ready
            return publish.Admins(users, []), near
        except (publish.NotReady, Refused) as exc:
            error = str(exc)
            raise
        finally:
            await pool.execute("UPDATE cbc.runs SET checked_at = now(), check_error = $2 WHERE id = $1",
                               run["id"], error)

    async def _queue_content(self, run: dict[str, Any], key: str, cfg: CBCConfig, who: publish.Admins) -> None:
        """A send of a mailing of Content (D-BOT-10): to a channel - a bot of the pool in it posts, the link is the
        button «Участвовать»; to a group - a user account, no button (D-CBC-28); to the bot of the kassa - a user
        account, then the command as an answer. The account is the one the check just before found (`who`); with a
        picture it must be in cbcdb (the card is read there)."""
        pool = self.svc.db.pool
        tgt = await pool.fetchrow("SELECT * FROM cbc.content_targets WHERE code = $1", run["ctarget"])
        if tgt is None:
            raise Refused(f"адреса {run['ctarget']} нет")
        media: tuple[int | None, int | None] = (None, None)
        if run["pic_src"] is not None:
            found = await self._design_pic(run, cfg)
            if found is None:
                return
            media = (found["card_chat"], found["card_msg"])
        elif run["pic_id"] is not None:
            pic = await pool.fetchrow("SELECT card_chat, card_msg FROM cbc.pics WHERE id = $1", run["pic_id"])
            if pic is None:
                raise Refused(f"изображения №{run['pic_id']} нет")
            if pic["card_msg"] is None:
                # The card of a new picture is made by `_cards` a moment later (2026-12-18: a mailing approved right
                # after its picture failed for good): it is waited for until the time of the send has come.
                if time.time() < run["run_at"].timestamp() + CARD_WAIT_S:
                    return
                raise Refused(f"изображение №{run['pic_id']} не сохранено в cbc db (бот должен состоять в группе)")
            media = (pic["card_chat"], pic["card_msg"])
        accounts, chats = self.svc.accounts(), self.svc.chats()

        def member(account: int, chat: int | None) -> bool:
            return chat is None or account in chats.get(chat, ([], None))[0]

        text, entities = run["plain"], _entities(run["entities"])
        if run["link"]:
            text, entities, _ = fill(text, entities, run["link"])
        wait = max(0.0, run["run_at"].timestamp() - time.time()) or None
        if tgt["kind"] == "channel":
            chat = int(tgt["chat_ref"])
            ready = [a for a in who.posters if member(a, media[0])]
            if not ready:
                need = "бот пула" if run["button_url"] and tgt["what"] != sources.GROUP else "аккаунт пула"
                raise Refused(f"{need} не состоит в «{tgt['title']}»" + (" и в cbc db" if media[0] else ""))
            account = ready[0]
            await self._set(run, account_id=account, target=chat)
            button = {"text": run["button_text"] or BUTTON, "url": run["button_url"],
                      "style": run["button_color"] or "success"}  # green, unless chosen on the site (D-CBC-25)
            markup = {"inline": [[button]]} if run["button_url"] and tgt["what"] != sources.GROUP else None
            if accounts.get(account) == "bot":
                entities = publish.for_bot(entities)  # an admin edits the custom emoji in right after (D-BOT-12)
            await self._outbox(OutboundDraft(
                chat_id=chat, text=text, entities=entities or None, rule="cbc.content", via_account=account,
                sender="bot" if accounts.get(account) == "bot" else "user", markup=markup, dedup_key=f"{key}:0",
                media_chat_id=media[0], media_msg_id=media[1], priority=PRIORITY, not_before_s=wait))
            return
        users = [a for a in who.posters if member(a, media[0])]
        if not users:
            raise Refused("нет пользовательского аккаунта" + (" в cbc db" if media[0] else "") + " для отправки боту")
        account = run["account_id"] if run["account_id"] in users else users[0]
        bot = await self._resolve(account, tgt["chat_ref"])
        await self._set(run, account_id=account, target=bot)
        first = OutboundDraft(
            chat_id=bot, text=text, entities=entities or None, rule="cbc.content", via_account=account, sender="user",
            dedup_key=f"{key}:0", media_chat_id=media[0], media_msg_id=media[1], priority=PRIORITY,
            not_before_s=wait)
        first.chain = [chain_step(OutboundDraft(chat_id=bot, text=cfg.command, rule="cbc.command", sender="user",
                                                via_account=account, dedup_key=f"{key}:1", priority=PRIORITY),
                                  reply_prev=True)]
        await self._outbox(first)

    async def _content_cancel(self, run: dict[str, Any]) -> None:
        """«N отмена» in the bot (D-BOT-10): as /cbc del; a send on its way now - the next tick tries again."""
        if run["state"] == "queued" and run["run_at"] is not None:
            key = await _current_key(self.svc.db.pool, _rid(run), run["run_at"])
            task = await self.svc.db.pool.fetchrow("SELECT stage, finished_at FROM outbound_tasks WHERE dedup_key = $1",
                                                   key)
            if task is not None and task["finished_at"] is None and (
                    task["stage"] == "sending" or not await _cancel(self.svc.db.pool, key, run["cancel_req"])):
                return
        await self._set(run, state="cancelled", error="отменено в боте", finished_at=_now())
        log.info("CBC: content run %s cancelled by %s", run["id"], run["cancel_req"])
        self.svc.notify(as_card(f"{PREFIX}: Content #{run['id']} отменён в боте ({run['cancel_req']})",
                                logcard.SUCCESS))

    async def _mail_request(self, run: dict[str, Any], cfg: CBCConfig) -> None:
        """/cbc_stop and /cbc_start (D-CBC-18). A send on its way ends first, then the mailing stops; a start goes on
        from the next moment of the schedule - what was missed is not sent. Sends after a start have their
        own keys."""
        if run["mail_req"] == "stop" and run["state"] == "queued":
            key = await _current_key(self.svc.db.pool, _rid(run), run["run_at"])
            task = await self.svc.db.pool.fetchrow(
                "SELECT stage, status, finished_at FROM outbound_tasks WHERE dedup_key = $1", key)
            if task is not None:
                if task["finished_at"] is None:
                    if task["stage"] == "sending" or not await _cancel(self.svc.db.pool, key, NAME):
                        return
                elif task["status"] == "delivered":
                    return  # the command or the edit of this post is still to come: the next tick
            await self._set(run, state="paused", mail_req=None)
            log.info("CBC: mailing %s stopped", run["id"])
        elif run["mail_req"] == "start" and run["state"] == "paused":
            nxt = next_moment(_when(run), await self._clocks(run), _now(), cfg.timezone)
            if nxt is None:
                await self._set(run, mail_req=None)
                await self._fail(run, "у расписания нет следующей даты")
                return
            await self._set(run, state="queued", mail_req=None, gen=run["gen"] + 1, run_at=nxt.at, missing=nxt.missing)
            log.info("CBC: mailing %s started, the next send %s", run["id"], nxt.at)
        else:
            await self._set(run, mail_req=None)

    async def _edit_request(self, run: dict[str, Any]) -> None:
        """A mailing edited in the bot (D-CBC-20). A send on its way ends first (the next tick tries again); one that
        waits in the Outbox is taken back, and `gen` + 1 makes the same moment anew with the new content."""
        if run["state"] == "queued":
            key = await _current_key(self.svc.db.pool, _rid(run), run["run_at"])
            task = await self.svc.db.pool.fetchrow(
                "SELECT stage, status, finished_at FROM outbound_tasks WHERE dedup_key = $1", key)
            if task is not None:
                if task["finished_at"] is None:
                    if task["stage"] == "sending" or not await _cancel(self.svc.db.pool, key, NAME):
                        return
                elif task["status"] == "delivered":
                    return  # the command or the edit of this post is still to come
        asked = edit.loads(run["edit_req"])
        values = {c: json.dumps(asked[c], ensure_ascii=False) if c in edit.JSON_COLUMNS else asked[c]
                  for c in edit.COLUMNS if c in asked}  # one asked for before an update has not all of them
        await self._set(run, **values, gen=run["gen"] + 1)
        # an edit asked for meanwhile is not lost: only the one that was read is cleared
        await self.svc.db.pool.execute("UPDATE cbc.runs SET edit_req = NULL WHERE id = $1 AND edit_req = $2::jsonb",
                                       run["id"], run["edit_req"])
        run["edit_req"] = None
        log.info("CBC: mailing %s edited by %s", run["id"], asked["author"])

    async def _digest(self) -> None:
        """«Доброе утро!» with the mailings of today in the work group, once a day (D-CBC-18); no mailings - nothing.
        The key of the day in the Outbox keeps it one after a restart."""
        cfg = self.cfg()
        now = datetime.now(ZoneInfo(cfg.timezone))
        if self._digested == now.date() or not self.svc.switches.is_on(mailings.SWITCH):
            return
        if not mailings.digest_due(now, cfg.digest_at):
            return
        group = self._work_group()
        if group is None:
            return
        text = await mailings.digest_text(self.svc.db.pool, now, cfg.timezone)
        if text is not None:
            await self._outbox(OutboundDraft(chat_id=group, text=text, rule="cbc.digest", kind="notify",
                                             dedup_key=f"{NAME}:digest:{group}:{now.date()}"))
        self._digested = now.date()

    async def _sent_card(self, run: dict[str, Any], at: datetime, cfg: CBCConfig) -> None:
        """Every send of CBC that went (Content and /cbc) - a card in the work group cbc (customer 2026-12-17)."""
        group = self._work_group()
        if group is None:
            return
        pool = self.svc.db.pool
        where: str | None = None
        if run["how"] == CONTENT:
            where = await pool.fetchval("SELECT title FROM cbc.content_targets WHERE code = $1", run["ctarget"])
        post = await pool.fetchval("SELECT msg_id FROM cbc.post_edits WHERE run_id = $1 AND at = $2", run["id"], at)
        start = first_line(run["plain"] or "")
        local = at.astimezone(ZoneInfo(cfg.timezone))
        name = f" «{run['name']}»" if run["name"] else ""
        used = await design.of_day(pool, run["pic_src"], local.date()) if run["pic_src"] is not None else None
        card = (logcard.card(PREFIX, f"📤 Рассылка №{run['id']}{name} отправлена", logcard.SUCCESS)
                .row("куда", where or self.cfg().bot or "бот")
                .row("когда", f"{local:%d.%m %H:%M}")
                .row("пост", logcard.Msg("открыть", int(run["target"]), int(post)) if post and run["target"] else "")
                .row("текст", f"«{start}»" if start else "без текста")
                .row("пикча", used["file_name"] if used is not None else ""))
        text, entities = card.render()
        await self._outbox(OutboundDraft(chat_id=group, text=text, entities=entities, rule="cbc.sent", kind="notify",
                                         dedup_key=f"{NAME}:{run['id']}:sent:{int(at.timestamp())}"))

    async def _content_told(self, run: dict[str, Any], text: str, key: str, *, pin: bool = False) -> None:
        """A failure of a mailing of Content: to the work group cbc (the bot dialog of its author is not ours); an
        important one is pinned (D-BOT-12)."""
        group = self._work_group()
        if group is None:
            log.warning("CBC: content run %s: %s (no cbc group)", run["id"], text)
            return
        await self._outbox(OutboundDraft(chat_id=group, text=text, rule="cbc.content.told", kind="notify",
                                         pin_after_send=pin, dedup_key=f"{NAME}:{run['id']}:told:{key}"))

    async def _done_send(self, run: dict[str, Any], ok: bool, error: str | None, cfg: CBCConfig, *,
                         important: bool = False) -> None:
        """A send is over: it is counted, and the run goes to the next moment of its schedule, if any."""
        at: datetime = run["run_at"]
        if run["how"] == CONTENT and not ok:
            local = at.astimezone(ZoneInfo(cfg.timezone))
            head = f"{PREFIX} ⚠️ ВАЖНО" if important else f"{PREFIX} ❌"
            await self._content_told(run, f"{head} Content #{run['id']} · {local:%d.%m %H:%M}: {error}",
                                     str(int(at.timestamp())), pin=important)
        await self.svc.db.pool.execute(
            "INSERT INTO cbc.sends (run_id, at, ok, error) VALUES ($1, $2, $3, $4) ON CONFLICT DO NOTHING",
            run["id"], at, ok, error)
        if ok:
            await self._set(run, sent=run["sent"] + 1, last_at=at)
            await self._sent_card(run, at, cfg)
        else:
            local = at.astimezone(ZoneInfo(cfg.timezone))
            log.info("CBC: run %s, the send of %s failed: %s", run["id"], at, error)
            await self._set(run, failed=run["failed"] + 1, last_error=f"{local:%d.%m %H:%M}: {error}")
        clocks = await self._clocks(run)
        # A rule may be as often as every 5 minutes: after a downtime the moments gone are passed over at once.
        after = max(at, _now() - timedelta(seconds=cfg.run_timeout_s)) if run["sched"] == RULE else at
        nxt = next_moment(_when(run), clocks, after, cfg.timezone)
        if nxt is not None:
            await self._set(run, run_at=nxt.at, missing=nxt.missing)
        elif run["sched"] == ONCE:
            if run["sent"]:
                await self._set(run, state="done", finished_at=_now())
            else:
                await self._set(run, state="failed", error=error, finished_at=_now())
        else:
            await self._fail(run, f"стандартного времени st{run['std']} нет: /cbc addtime {run['std']} hh:mm"
                             if not clocks else "у расписания нет следующей даты")

    # ---- the report --------------------------------------------------------------------------------------
    def _text(self, run: dict[str, Any], cfg: CBCConfig, clocks: tuple[str, ...]) -> str:
        warn = f"\n⚠️ {run['removed']}" if run["removed"] else ""
        if run["kind"] == ADDPIC:
            if run["state"] == "wait":
                return f"{PREFIX} ⏳ жду изображение"
            if run["state"] == "queued":
                return f"{PREFIX} ⏳ сохраняю изображение №{run['pic_id']} в cbc db"
            if run["state"] == "done":
                return f"{PREFIX} ✅ изображение №{run['pic_id']} сохранено{warn}"
            return f"{PREFIX} ❌ {run['error']}{warn}"
        if run["kind"] == ADDTEXT:
            if run["state"] == "wait":
                return f"{PREFIX} ⏳ жду сообщение с текстом шаблона"
            if run["state"] == "done":
                links, words = run.get("links"), run.get("words")
                if links:
                    note = f", ссылок → nullink: {links}"
                elif words:
                    note = f", УЧАСТВОВАТЬ → ссылка: {words}"
                elif links is None:
                    note = ""
                else:
                    note = "\n⚠️ в тексте нет ссылки и слова УЧАСТВОВАТЬ: подставить пост будет некуда"
                return f"{PREFIX} ✅ шаблон №{run['text_id']} сохранён{note}{warn}"
            return f"{PREFIX} ❌ {run['error']}{warn}"
        zone = ZoneInfo(cfg.timezone)
        head = f"{PREFIX} #{run['id']}"
        if run["kind"] == WATCH:
            pic = f"изображение №{run['pic_id']}" if run["pic_id"] is not None else "без изображения"
            what = (f"👁 {run['watch_ref']}: пост со словом «{run['trg']}» → шаблон №{run['text_id']} · {pic} · "
                    + watch_timing(_watch_when(run), clocks, run["std"], run["delay_s"]))
            if run["state"] == "wait":
                return f"{head} ⏳ подключаю канал · {what}"
            if run["state"] == "confirm":
                return f"{head} ❓ жду ответа: {what}\nОтветьте да или нет на вопрос про слежение"
            if run["state"] == "queued":
                return f"{head} {what} → {cfg.bot}\nсработал: {run.get('hits', 0)}"
            mark = "🚫" if run["state"] == "cancelled" else "❌"
            return f"{head} {mark} {run['error']}\n{what}\nсработал: {run.get('hits', 0)}"
        sched = describe(_when(run), clocks, run["std"])
        pic = f" · изображение №{run['pic_id']}" if run["pic_id"] is not None else " · без изображения"
        what = (f"шаблон №{run['text_id']}{pic}" + (f" · пост {run['link']}" if run["link"] else "")
                + (f" · по 👁 #{run['parent']}" if run["parent"] else ""))
        progress = (f"\n✅ отправлено: {run['sent']}, последняя {run['last_at'].astimezone(zone):%d.%m %H:%M}"
                    if run["sent"] else "") + (f"\n❌ {run['last_error']}" if run["failed"] else "")
        once = run["sched"] == ONCE
        if run["state"] == "ask":
            return f"{head} ❓ публикуем без изображения? да / нет\nшаблон №{run['text_id']} · {sched}"
        if run["state"] == "wait":
            return f"{head} ⏳ жду пересланный пост · {what} · {sched}{warn}"
        if run["state"] == "confirm":
            return f"{head} ❓ жду ответа: {what} · {sched}\nОтветьте да или нет на вопрос «Отправляем?»{warn}"
        if run["state"] == "queued":
            nearest = f"{run['run_at'].astimezone(zone):%d.%m %H:%M}"
            if once and len(clocks) == 1:
                return f"{head} ⏳ запланировано на {sched} · {what} → {cfg.bot}{progress}{warn}"
            lead = f"⏳ {sched}" if once else f"🔁 {sched}"
            return f"{head} {lead} · {what} → {cfg.bot}\n⏭ следующая {nearest}{progress}{warn}"
        if run["state"] == "done":
            times = f" · {run['sent']} раз" if run["sent"] > 1 else ""
            fails = f"\n❌ {run['last_error']}" if run["failed"] else ""
            return (f"{head} ✅ отправлено в {cfg.bot}: {what} + {cfg.command}{times} · аккаунт "
                    f"{run['account_id']}{fails}{warn}")
        mark = "🚫" if run["state"] == "cancelled" else "❌"
        return f"{head} {mark} {run['error']}\n{what} · {sched}{progress if run['state'] == 'cancelled' else ''}" \
               f"{warn}"

    async def _removals(self, run: dict[str, Any]) -> bool:
        """Deleting the messages taken from the group: True while one is on its way; a refusal goes to the report."""
        rows = await self.svc.db.pool.fetch(
            "SELECT status, finished_at FROM outbound_tasks WHERE dedup_key LIKE $1",
            f"{NAME}:{run['id']}:remove:%")
        if any(r["finished_at"] is not None and r["status"] != "delivered" for r in rows) and not run["removed"]:
            await self._set(run, removed=NO_RIGHTS)
        return any(r["finished_at"] is None for r in rows)

    async def _report(self, run: dict[str, Any], cfg: CBCConfig) -> None:
        """Sent once as an answer to the command, then edited to the current state; it stays (D-CBC-6). In cbcdb
        each state is a new message deleted after 3 minutes; a message sent there gets one only for a failure or
        a delete refused (its card is the answer, D-CBC-12)."""
        pool = self.svc.db.pool
        if run["how"] == CONTENT:  # its failures go to the work group as they happen (_content_told)
            if run["state"] in FINAL and not run["closed"]:
                await self._set(run, closed=True)
            return
        if run["kind"] == ADDTEXT and run["state"] == "done" and "links" not in run:
            row = await pool.fetchrow("SELECT links, words FROM cbc.texts WHERE id = $1", run["text_id"])
            run["links"], run["words"] = (row["links"], row["words"]) if row is not None else (None, None)
        removing = await self._removals(run)
        clocks = await self._clocks(run) if run["kind"] in (POST, WATCH) else ()
        if run["kind"] == WATCH:
            run["hits"] = await pool.fetchval("SELECT count(*) FROM cbc.runs WHERE parent = $1", run["id"])
        text = self._text(run, cfg, clocks)
        final = run["state"] in FINAL and not removing
        in_db = self._role(run["chat_id"]) == DB_ROLE
        if run["how"] not in ("command", "watch"):
            text = (f"{PREFIX} ❌ {run['error']}" if run["state"] == "failed" else "") + (
                f"\n⚠️ {run['removed']}" if run["removed"] else "")
            text = text.strip()
        if not text or text == run["shown"]:
            if final and not run["closed"]:
                await self._set(run, closed=True)
            return
        key = f"{NAME}:{run['id']}:report"
        if in_db or run["how"] not in ("command", "watch"):
            edits = run["edits"] + 1
            await self._outbox(OutboundDraft(
                chat_id=run["chat_id"], text=text, rule="cbc.report", kind="command_reply",
                reply_to=run["cmd_msg_id"] if run["how"] == "command" else None, delete_after_s=DB_TTL_S,
                dedup_key=f"{key}:{edits}"))
            await self._set(run, shown=text, edits=edits, closed=final)
            return
        sent = await pool.fetchrow(
            "SELECT status, delivered_msg_id, account_id, finished_at FROM outbound_tasks WHERE dedup_key = $1", key)
        if sent is None:
            await self._outbox(OutboundDraft(
                chat_id=run["chat_id"], text=text, rule="cbc.report", kind="command_reply",
                reply_to=run["cmd_msg_id"], dedup_key=key))
            await self._set(run, shown=text, closed=final)
            return
        if sent["finished_at"] is None:
            return  # the report is on its way: edited once Telegram gave it a number
        if sent["status"] != "delivered" or sent["delivered_msg_id"] is None:
            if final:
                await self._set(run, closed=True)  # nothing to edit
            return
        edits = run["edits"] + 1
        await self._outbox(OutboundDraft(
            chat_id=run["chat_id"], text=text, rule="cbc.report.edit", kind="command_reply", action="edit",
            target_msg_id=sent["delivered_msg_id"], via_account=sent["account_id"], dedup_key=f"{key}:edit:{edits}"))
        await self._set(run, shown=text, edits=edits, closed=final)


# The smallest free number of a table: a deleted one is used again (D-CBC-9); one writer, under the lock.
_FREE = ("coalesce((SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM {table} WHERE id = 1)), "
         "(SELECT min(t.id) + 1 FROM {table} t WHERE NOT EXISTS (SELECT 1 FROM {table} u WHERE u.id = t.id + 1)))")


def _reply(ctx: Context, text: str, entities: list[dict[str, Any]] | None = None, *, ttl: bool = False) -> None:
    """An answer to the command; in cbcdb it is deleted after 3 minutes (D-CBC-12)."""
    draft = ctx.reply(text, rule=f"command.{COMMAND}", kind="command_reply")
    draft.entities = entities or None
    draft.priority = PRIORITY
    if ttl:
        draft.delete_after_s = DB_TTL_S


_DEL_REPLY = re.compile(r"^\s*/cbc(?:@\w+)?\s+del\s*$", re.IGNORECASE)  # /cbc del as an answer to a card


def _card_key(kind: str, row: dict[str, Any], chat: int) -> str:
    """One card per text / picture and cbcdb: numbers are used again, so the moment it was added is in the key;
    the group too - a new cbcdb gets the cards again (D-CBC-14)."""
    return f"{NAME}:card:{kind}:{row['id']}:{int(row['created_at'].timestamp())}:{chat}"


def _card_link(row: Any) -> str | None:
    if row["card_chat"] is None or row["card_msg"] is None:
        return None
    return message_link(row["card_chat"], row["card_msg"])


def _when(run: dict[str, Any]) -> When:
    return When(run["sched"] or ONCE, day=run["sday"], on=run["son"], year_given=run["year_given"],
                rule=_entity_of(run["rule"]))


def _entity_of(value: Any) -> dict[str, Any] | None:
    """A jsonb entity as asyncpg gives it: a string, a dict or NULL."""
    if value is None:
        return None
    data = json.loads(value) if isinstance(value, str) else value
    return dict(data)


def _source(run: dict[str, Any]) -> str:
    """What a run of a post sends: a template, or a mailing of Content of the bot."""
    return f"Content → {run['ctarget']}" if run["how"] == CONTENT else f"шаблон №{run['text_id']}"


def _head(run: Any) -> str:
    return f"{PREFIX} #{run['id']}"


def _channel_link(run: dict[str, Any]) -> str:
    """The channel of a watcher as an example link: it has no post yet (D-CBC-16)."""
    user = run["watch_user"]
    template = "https://t.me/{username}" if user else "https://t.me/c/{channel}"
    return post_link(template, run["watch_chat"], 0, user or "")


def _watch_when(run: dict[str, Any]) -> When | None:
    """The day of a watcher: None - the nearest time on any day."""
    return When(run["sched"], day=run["sday"]) if run["sched"] else None


def _rid(run: Any) -> str:
    """The run in the keys of its sends: a mailing started again (`gen`) sends anew, cancelled tasks do not count."""
    return f"{run['id']}g{run['gen']}" if run["gen"] else str(run["id"])


def _send_key(run_id: str, at: datetime, attempt: int = 0) -> str:
    """The dedup key of the steps of one send: one per run, moment and attempt (an attempt > 0 is a send of
    Content again by another account of the pool after the post was not delivered, 2026-12-18)."""
    return f"{NAME}:{run_id}:{int(at.timestamp())}:step" + (f":r{attempt}" if attempt else "")


async def _attempts(pool: Any, run_id: str, at: datetime) -> list[Any]:
    """The posts (step 0) of the attempts of one send, in order: dedup key, status, account."""
    keys = [f"{_send_key(run_id, at, n)}:0" for n in range(MAX_ATTEMPTS)]
    rows = {r["dedup_key"]: r for r in await pool.fetch(
        "SELECT dedup_key, status, finished_at, account_id FROM outbound_tasks WHERE dedup_key = ANY($1)", keys)}
    out = []
    for k in keys:
        if k not in rows:
            break
        out.append(rows[k])
    return out


async def _current_key(pool: Any, run_id: str, at: datetime) -> str:
    """The key of step 0 of the latest attempt of a send (what /cbc del and «отмена» cancel)."""
    n = max(len(await _attempts(pool, run_id, at)) - 1, 0)
    return f"{_send_key(run_id, at, n)}:0"


async def _cancel(pool: Any, key: str, author: int | str, *, retrying: bool = False) -> bool:
    """As /cancel does: a task not being sent is finished; a worker that wakes for it drops it. `retrying` - also one
    refused by Telegram that waits for its next try (its stage stays `sending`): for an edit, which harms nothing."""
    done = await pool.fetchval(
        "UPDATE outbound_tasks SET status = 'cancelled', reason_code = $2, finished_at = now(), "
        "cancelled_by = $3, wait_until = NULL "
        "WHERE dedup_key = $1 AND finished_at IS NULL AND (stage <> 'sending' OR ($4 AND status = 'waiting')) "
        "RETURNING id", key, str(Reason.CANCELLED_BY_USER), str(author), retrying)
    return done is not None


def _plain(ev: RawEvent) -> str:
    return ev.plain if ev.plain is not None else ev.text


def _json(entities: Any) -> str:
    return json.dumps(list(entities or []), ensure_ascii=False)


def _entities(value: Any) -> list[dict[str, Any]]:
    data = json.loads(value) if isinstance(value, str) else value
    return list(data or [])


def _now() -> datetime:
    return datetime.now(UTC)


__all__ = ["CBCConfig", "CBContentModule"]
