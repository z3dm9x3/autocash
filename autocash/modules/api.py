"""Module API (FT-8.1..8.3, 8.11).

A module declares what it subscribes to and handles events. Its writes and external actions
are collected in the Context and committed by the core in ONE transaction together with the
processing mark, so a repeated run of the same event changes nothing (FT-8.2).
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel

from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.record import MessageRecord
from autocash.core.storage.pg import Database
from autocash.core.switches import Switches
from autocash.core.telegram.api import ChatInfo, CustomEmoji, EmojiSet, InviteInfo, RawEvent


@dataclass(frozen=True, slots=True)
class EntityDecl:
    type: str
    storage: str = "entities"  # shared entity store or a module-owned table


@dataclass(frozen=True, slots=True)
class Event:
    record: MessageRecord

    @property
    def trace_id(self) -> str:
        return self.record.trace_id

    @property
    def msg_type(self) -> str:
        return self.record.msg_type or ""

    @property
    def fields(self) -> dict[str, Any]:
        return self.record.fields

    @property
    def chat_id(self) -> int:
        return self.record.chat_id

    @property
    def external(self) -> bool:
        """Reactions fire only for senders outside the pool (FT-2.10)."""
        return self.record.origin == "external"


class Context:
    def __init__(self, event: Event, module: str, db: Database, config: dict[str, Any], config_version: str) -> None:
        self.event = event
        self.module = module
        self.config = config
        self.config_version = config_version
        self._db = db
        self.ops: list[tuple[str, tuple[Any, ...]]] = []
        self.drafts: list[OutboundDraft] = []
        self.final: tuple[str, str] | None = None
        # The processing transaction (TZ-12, D-CTX-1): set by the queue manager.
        self.core: Database | None = None  # the database of the core: the transaction holds the mark of the core
        self.commit_hook: Callable[[Any, Context], Awaitable[list[int] | None]] | None = None
        self.tx_state: str | None = None  # None: no tx; "committed"; "duplicate" (processed before: rolled back)
        self.tx_ids: list[int] = []  # outbound tasks made by the committed tx

    def finish(self, status: str, reason: str) -> None:
        """End the task with a status other than "processed" (e.g. cancelled + ACCESS_DENIED)."""
        self.final = (str(status), str(reason))

    # ---- deferred writes: applied atomically with the processing mark -------------------
    def execute(self, sql: str, *args: Any) -> None:
        self.ops.append((sql, args))

    def upsert_entity(self, entity_type: str, key: str, *, state: str | None = None,
                      attrs: dict[str, Any] | None = None) -> None:
        self.execute(
            "INSERT INTO entities (entity_type, entity_key, state, attrs) VALUES ($1, $2, $3, $4::jsonb) "
            "ON CONFLICT (entity_type, entity_key) DO UPDATE SET state = coalesce(EXCLUDED.state, entities.state), "
            "attrs = entities.attrs || EXCLUDED.attrs, updated_at = now()",
            entity_type, key, state, json.dumps(attrs or {}, ensure_ascii=False),
        )

    # ---- external actions: become outbound tasks ----------------------------------------
    def send(self, chat_id: int, text: str, *, rule: str, kind: str = "notify", reply_to: int | None = None,
             rule_version: str | None = None, via_account: int | None = None) -> OutboundDraft:
        """`via_account`: the account of a private dialog; groups are routed by the Output."""
        draft = OutboundDraft(chat_id=chat_id, text=text, rule=rule, kind=kind, reply_to=reply_to,
                              rule_version=rule_version, via_account=via_account)
        self.drafts.append(draft)
        return draft

    def reply(self, text: str, *, rule: str, kind: str = "client_reply",
              rule_version: str | None = None) -> OutboundDraft:
        rec = self.event.record
        # In a private dialog the player is answered by the account they wrote to (FT-9.4).
        via = rec.account_id if rec.chat_id > 0 else None
        return self.send(rec.chat_id, text, rule=rule, kind=kind, reply_to=rec.msg_id, rule_version=rule_version,
                         via_account=via)

    # ---- the processing transaction (TZ-12, D-CTX-1) --------------------------------------
    @asynccontextmanager
    async def tx(self) -> AsyncIterator[Any]:
        """`async with ctx.tx() as conn:` - writes of the module that read their results (RETURNING) in an open
        transaction of the core. On a clean exit the core, in the SAME transaction, marks the event processed, applies
        the deferred `ctx.execute`, stores `ctx.reply/send` drafts and the final status, then commits; an event already
        processed (a repeat) rolls everything back. An exception (or the timeout of handle) rolls back: nothing is
        written, the processing is a failure (TZ-04 repeats it). One tx per handle; no calls to Telegram inside."""
        if self.core is None or self.commit_hook is None:
            raise RuntimeError("ctx.tx() is available only inside handle()")
        if self.tx_state is not None:
            raise RuntimeError("one ctx.tx() per handle()")
        self.tx_state = "open"
        async with self.core.pool.acquire() as conn:
            tr = conn.transaction()
            await tr.start()
            try:
                yield conn
                ids = await self.commit_hook(conn, self)
            except BaseException:
                await tr.rollback()
                self.tx_state = None
                raise
            if ids is None:
                await tr.rollback()
                self.tx_state = "duplicate"
            else:
                await tr.commit()
                self.tx_state, self.tx_ids = "committed", ids

    # ---- reads ---------------------------------------------------------------------------
    async def fetch(self, sql: str, *args: Any) -> list[Any]:
        rows: list[Any] = await self._db.pool.fetch(sql, *args)
        return rows

    async def fetchrow(self, sql: str, *args: Any) -> Any:
        return await self._db.pool.fetchrow(sql, *args)


@dataclass(slots=True)
class Services:
    """What the core gives a module outside of event handling (bound by the App)."""

    db: Database
    reread: Callable[[int, list[int]], Awaitable[bool]]  # chat, message ids -> re-read through the pool
    # A card (or a plain text) to the staff group `logs` (autocash.core.logcard, D-LOG-1); dedup_key= - once per key
    notify: Callable[..., None]
    runtime: Callable[[], Any]  # the current configuration Runtime
    enqueue: Callable[[list[int]], None] = lambda ids: None  # hand outbound tasks written outside an event
    account_state: Callable[[int], str] = lambda account_id: "active"
    wake_protocols: Callable[[], None] = lambda: None  # after autocash.core.protocols.emit (D-RM-12)
    # A task for the Outbox outside event handling (protocols, background): (draft, module) -> task id.
    # The dedup key of the draft makes it once only (D-OBX-1).
    outbox: Callable[[OutboundDraft, str], Awaitable[int | None]] | None = None
    # (account, chat, since, limit) -> messages of a dialog, oldest first; a background read (D-AS-3).
    read_dialog: Callable[[int, int, datetime, int], Awaitable[list[RawEvent]]] | None = None
    # The express lane of the Outbox (D-QK-2), only for modules with `express_path` or `draft_path`:
    # (account, drafts, module, ttl_s, *, clear_draft=False) -> ExpressRun; raises ExpressRefused.
    express: Callable[..., Awaitable[Any]] | None = None
    # (account, chat, after msg id, limit) -> ONE page of the history of a chat forward in time (ids > after,
    # 0: from the very first message), oldest first; one getHistory through the limiter of the account at
    # the backfill priority. Raises FloodWait / TelegramError as is (Silent Seeker, D-SS-2).
    read_history: Callable[[int, int, int, int], Awaitable[list[RawEvent]]] | None = None
    # (account, events of read_history) -> they go the way of the live updates (Gateway -> ... -> modules), marked
    # source=backfill: stored in `messages`, external actions of modules are dropped (FT-8.8). /scan (D-SS-11).
    deliver_history: Callable[[int, list[RawEvent]], Awaitable[None]] | None = None
    # (account, chat, message, path) -> the file of the message saved there; a read through the limiter of that
    # account at the background priority (SS get, D-SS-12).
    # (account, chat, message, path, *, urgent=False) -> the saved path (D-SS-12; urgent - a read, D-AS-26)
    download: Callable[..., Awaitable[str | None]] | None = None
    # Custom emoji (CBC Bank, D-CBC-23), reads at the background priority: (account, numbers) -> their pictures;
    # (account) -> the sets added to it; (account, set) -> the numbers of its emoji.
    custom_emoji: Callable[[int, list[int]], Awaitable[list[CustomEmoji]]] | None = None
    emoji_sets: Callable[[int], Awaitable[list[EmojiSet]]] | None = None
    emoji_set: Callable[[int, EmojiSet], Awaitable[list[int]]] | None = None
    # (account, numbers of custom emoji) -> the set of each, added to the account or not (D-CBC-24)
    emoji_sets_of: Callable[[int, list[int]], Awaitable[dict[int, EmojiSet]]] | None = None
    # The names of all commands of all modules (D-WEB-10: a command typed on the site).
    commands: Callable[[], set[str]] = set
    # chat -> (accounts of the pool in it, its title from the dialog lists or None): the membership map in memory.
    chats: Callable[[], dict[int, tuple[list[int], str | None]]] = lambda: {}
    # (account, @username) -> the marked id; one read through the limiter of that account, which keeps the
    # access hash and so may write there afterwards. Raises FloodWait / TelegramError as is (D-CB-3).
    resolve: Callable[[int, str], Awaitable[int]] | None = None
    # (account, @username or marked id) -> the id, the title, the @username and the kind of a bot, a channel or a group;
    # one read through the limiter of that account. Raises FloodWait / TelegramError as is (D-CBC-28).
    chat_info: Callable[[int, int | str], Awaitable[ChatInfo]] | None = None
    # (account, invite link) -> where the link leads, without joining; a read as above (D-CBC-28).
    check_invite: Callable[[int, str], Awaitable[InviteInfo]] | None = None
    # (account, ids) -> the @username (no @) of each of these people now; one the account has never met or without a
    # username is not there. One getUsers through its limiter as a read; raises as is (D-WEB-11).
    user_names: Callable[[int, list[int]], Awaitable[dict[int, str]]] | None = None
    # (account, chat) -> the rights of the account there: admin / post / edit / delete; one read through its limiter.
    # Raises FloodWait / TelegramError as is (Content 3.0, D-BOT-12).
    rights: Callable[[int, int], Awaitable[dict[str, bool]]] | None = None
    # (account, chat) -> seconds until the account may write there (FloodWait, antiflood), 0 - now; None - it may not at
    # all. No request to Telegram (the check before a post of CBC, D-CBC-27).
    write_wait: Callable[[int, int], float | None] = lambda account, chat: 0.0
    # The ACTIVE accounts of the pool: account -> kind ("user" / "bot") (D-CB-3).
    accounts: Callable[[], dict[int, str]] = lambda: {}
    # Every account of the pool (any state) -> its @username without @, lower case, where it has one (D-FC-1).
    usernames: Callable[[], dict[int, str]] = lambda: {}
    # (account, chat, message ids) -> those messages (with `reactions` - how many they have now); one getMessages
    # through the limiter of that account as a read. Raises FloodWait / TelegramError as is (FC, D-FC-9).
    read_messages: Callable[[int, int, list[int]], Awaitable[list[RawEvent]]] | None = None
    # An error of processing into the internal journal `errors` (TZ-00, D-ERR-1), the module is filled in:
    # (kind, *, error=None, exc=None, details=None, account_id=None, chat_id=None, msg_id=None, trace_id=None,
    # task_id=None) -> rid. Errors go there, not to separate cards: the daily report 00:00 counts them.
    error: Callable[..., str] = lambda *args, **kwargs: ""
    # The reaction book of the Outbox (D-OBX-17): a module that knows the reactions on its messages (orders) sets it;
    # an object with `of(chat, msg)` and `done(chat, msg, account, own, counts)` (autocash.core.outbox.OBX_outbox).
    set_reaction_book: Callable[[Any], None] = lambda book: None
    # The switch registry (D-CORE-1): every global `/<name> on|off` - `register` at start, `is_on`, `since`, `set`.
    switches: Switches = field(default_factory=Switches)
    # Restart Autocash like /rac (who: the author for the card of the next start): the site of the kassas (D-WEB-3).
    restart: Callable[[str], None] = lambda who: None


TraceResolver = Callable[[str], Awaitable[list[str]]]


class Module(ABC):
    name: ClassVar[str]
    subscriptions: ClassVar[list[str]] = []  # message types, masks allowed: "deposit.*", "*"
    entities: ClassVar[list[EntityDecl]] = []
    commands: ClassVar[list[str]] = []
    # Commands also accepted from groups that are not read (policy presence/meta), e.g. /rm ? (D-RM-4).
    commands_any_chat: ClassVar[list[str]] = []
    # Commands accepted in the staff group `logs`, which is otherwise never read (FT-2.4, D-ORDERS-6).
    commands_logs_chat: ClassVar[list[str]] = []
    # Replies of people in the group `logs` to its messages (D-ORDERS-13): they come untyped ("unknown"); the module
    # subscribes to "unknown" and picks them in `wants`.
    logs_chat_replies: ClassVar[bool] = False
    # Every message of private dialogs, whatever its type (also untyped): Role Manager (D-RM-11).
    private_dialogs: ClassVar[bool] = False
    # Protocols this module takes part in (D-RM-12); it gets them in `on_protocol`.
    protocols: ClassVar[list[str]] = []
    config_model: ClassVar[type[BaseModel] | None] = None
    concurrency: ClassVar[int] = 16
    timeout_s: ClassVar[float] = 5.0
    # A failed handle() is repeated by the core (TZ-04, D-QUEUE-1): 3 times when True, once when False. True only
    # when every write of handle() goes through ctx, or its direct writes are idempotent (ON CONFLICT, functions).
    retry_safe: ClassVar[bool] = False
    periodic_s: ClassVar[float | None] = None  # run `periodic()` this often, if set
    migrations: ClassVar[Path | None] = None  # the module's own SQL migrations (P-1: not in the core)
    # The stores this module keeps its data in: module -> its migrations. They are applied first, even when that module
    # is not connected (TZ-13: Autosup 1.0 keeps its appeals in Ticket System).
    migrate_after: ClassVar[dict[str, Path]] = {}
    # An exception module (D-QK-1): `express()` sees every live new message in the Gateway, before the
    # buffer, and may write through the express lane of the Outbox (Services.express).
    express_path: ClassVar[bool] = False
    # An exception module (D-QK2-1): `draft()` sees every change of a cloud draft of a private dialog of
    # a pool account, in the Gateway; it gets the express lane too.
    draft_path: ClassVar[bool] = False
    # `reaction()` sees every change of the reactions of a group message, in the Gateway (D-FC-2). The update is
    # never stored; Telegram sends it to some accounts and not to others, so every account of the pool counts.
    reaction_path: ClassVar[bool] = False
    # `deleted()` sees every deletion of a message ("delete" event) of any group, whatever its policy, in the Gateway
    # (D-FC-10); the Gateway still stores the delete record as before. A basic group gives no chat (chat_id None).
    delete_path: ClassVar[bool] = False
    # `callback()` sees every press of a button under a message of a bot account of the pool, in the Gateway (D-BOT-2).
    callback_path: ClassVar[bool] = False
    services: Services | None = None

    def bind(self, services: Services) -> None:
        self.services = services

    async def on_protocol(self, protocol: str, subject: int, data: dict[str, Any]) -> None:  # noqa: B027
        """A protocol run (D-RM-12); must be idempotent: it may come again after a crash."""

    async def start(self) -> None:  # noqa: B027 - optional hook, a no-op unless the module needs it
        """Called once at start, after migrations and before any event reaches the module."""

    async def stop(self) -> None:  # noqa: B027 - optional hook, a no-op unless the module needs it
        """Called once at the stop of Autocash: own clients and tasks of the module (the bot, D-BOT-1)."""

    async def periodic(self) -> None:  # noqa: B027 - optional hook, a no-op unless the module needs it
        """Periodic work of the module (sweeps, reconciliation); runs outside event handling."""

    def express(self, event: RawEvent, origin: str, received: float) -> None:  # noqa: B027
        """The express hook (express_path): synchronous, must not block; starts its own task to act."""

    def draft(self, event: RawEvent, received: float) -> None:  # noqa: B027
        """The draft hook (draft_path): synchronous, must not block; starts its own task to act."""

    def reaction(self, event: RawEvent, received: float) -> None:  # noqa: B027
        """The reaction hook (reaction_path): synchronous, must not block; starts its own task to act."""

    def deleted(self, event: RawEvent, received: float) -> None:  # noqa: B027
        """The delete hook (delete_path): synchronous, must not block; starts its own task to act."""

    def callback(self, event: RawEvent, received: float) -> None:  # noqa: B027
        """The callback hook (callback_path): synchronous, must not block; starts its own task to act."""

    def wants(self, record: MessageRecord) -> bool:
        """Last filter of delivery; for "unknown" a module gets the message only if it wants it."""
        return record.msg_type != "unknown"

    def trace_resolver(self) -> TraceResolver | None:
        """Turns a module key (e.g. an entity id) into trace ids for /trace."""
        return None

    @abstractmethod
    async def handle(self, event: Event, ctx: Context) -> None:
        """Process one event. Must be idempotent; all effects go through `ctx`."""

    async def reconcile(self, chat_id: int) -> bool:
        """Hook: re-read open entities of a source from history after a gap (FT-2.7).

        Modules implement it in stage 2. Return True when the source was reconciled.
        """
        return False
