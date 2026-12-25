"""Application wiring: Gateway -> Extractor -> SQLite -> Uploader -> PostgreSQL -> Sorter ->
Queue manager -> Modules -> Output (item 3.1 of the TZ)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from collections.abc import Iterable
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, cast
from zoneinfo import ZoneInfo

import asyncpg

from autocash import platform
from autocash.actions.entities import expire_states, shutdown_executor
from autocash.core import logcard
from autocash.core.alerts import Alerts
from autocash.core.backfill import Backfill
from autocash.core.buffer.sqlite_buffer import BufferPragmaError, SqliteBuffer
from autocash.core.commands.service import SystemCommands
from autocash.core.config.loader import ConfigStore, Runtime
from autocash.core.errors import PENDING_FILE, DailyReport, ErrorJournal
from autocash.core.extractor.extractor import CompiledManifest, extract
from autocash.core.gateway.gateway import Gateway, OwnMessages
from autocash.core.outbox.OBX_outbox import Outbox
from autocash.core.outbox.OBX_tasks import OutboundDraft, insert_outbound
from autocash.core.pool.limiter import BACKFILL, READ
from autocash.core.pool.poller import Poller
from autocash.core.pool.pool import AccountPool
from autocash.core.pool.scheduler import Scheduler
from autocash.core.pool.sessions import ClientFactory, SessionError, SessionWatcher, load_key
from autocash.core.pool.state import AccountState
from autocash.core.protocols import Protocols
from autocash.core.queue.manager import QueueManager
from autocash.core.sorter.sorter import Sorter
from autocash.core.storage.pg import Database, is_connection_error
from autocash.core.storage.writer import BatchWriter
from autocash.core.switches import Switches
from autocash.core.telegram.api import (
    ChatInfo,
    CustomEmoji,
    EmojiSet,
    InviteInfo,
    RawEvent,
    TelegramClient,
    TelegramError,
)
from autocash.core.trace.monitor import TraceMonitor
from autocash.core.uploader.uploader import Uploader
from autocash.modules.api import Module, Services
from autocash.web.server import WebAdmin

log = logging.getLogger(__name__)

BUFFER_ALERT_EVERY_S = 1800.0  # the warning "the buffer is close to the limit" at most this often (D-OBX-13)


async def reextract(db: Database, manifest: CompiledManifest, *, batch: int = 200) -> int:
    """Recompute features of stored texts after a manifest change (FT-3.9)."""
    total = 0
    while True:
        rows = await db.pool.fetch(
            "SELECT ingest_id, text FROM messages WHERE text IS NOT NULL AND policy = 'full' "
            "AND manifest_version IS DISTINCT FROM $1 ORDER BY ingest_id LIMIT $2",
            manifest.version, batch,
        )
        if not rows:
            return total
        updates = [
            {"ingest_id": r["ingest_id"], "features": extract(r["text"], manifest).features} for r in rows
        ]
        await db.pool.execute(
            "UPDATE messages m SET features = x.features, manifest_version = $2 "
            "FROM jsonb_to_recordset($1::jsonb) AS x(ingest_id bigint, features jsonb) "
            "WHERE m.ingest_id = x.ingest_id",
            json.dumps(updates, ensure_ascii=False), manifest.version,
        )
        total += len(rows)
        await asyncio.sleep(0.05)  # low priority: yield to the live flow


class App:
    def __init__(
        self,
        *,
        config_path: Path,
        sqlite_path: Path,
        pg_dsn: str,
        modules: list[Module],
        client: TelegramClient | None = None,
        clients: list[TelegramClient] | None = None,
        client_factory: ClientFactory | None = None,
        maintenance_interval_s: float = 60.0,
    ) -> None:
        self.store = ConfigStore(config_path)
        self._data_dir = Path(sqlite_path).parent  # data/: the buffer, the error journal file, backup.status.json
        self._backup_seen: set[str] = set()  # failures of backups already put into `logs`
        cfg = self.store.current.config
        # Users, groups and rights (D-RM-7): the local snapshot first, so the gateway and the rights
        # work before PostgreSQL is reachable; Role Manager refreshes it from rm_* at start (the only
        # source of truth: the snapshot is a cache, never edited).
        self.store.directory.load(Path(sqlite_path).parent / "directory.json")
        # Accounts connected at start; more join and leave at run time through `self.pool`
        # or through the sessions directory (FT-1.2).
        self._clients: list[TelegramClient] = [*([client] if client is not None else []), *(clients or [])]
        self._client_factory = client_factory
        self.sessions: SessionWatcher | None = None
        self.buffer = SqliteBuffer(
            sqlite_path, journal_mode=cfg.buffer.journal_mode, synchronous=cfg.buffer.synchronous,
            soft_limit_mb=cfg.buffer.soft_limit_mb, hard_limit_mb=cfg.buffer.hard_limit_mb,
            top_priority=cfg.buffer.top_priority,
        )
        self.db = Database(pg_dsn, max_size=cfg.db.core_pool_size, reports_timeout_ms=cfg.reports.statement_timeout_ms,
                           reports_size=cfg.reports.pool_size, modules_size=cfg.db.modules_pool_size,
                           per_module_max=cfg.db.per_module_max, wait_warn_s=cfg.db.wait_warn_s)
        self.writer = BatchWriter(self.db, flush_interval_ms=cfg.writer.flush_interval_ms,
                                  batch_max=cfg.writer.batch_max)
        self.own = OwnMessages()
        self.pool = AccountPool(self.store, self.db, self.writer)
        self.scheduler = Scheduler(self.store, self.pool, self.writer)
        self.poller = Poller(self.store, self.pool, self.scheduler)
        self.outbox = Outbox(self.store, self.db, self.writer, self.own, self.pool, self.scheduler)
        self.alerts = Alerts(self.store, self.db, self.writer, self.outbox)
        self.switches = Switches(self.db, self.alerts.logs)  # every global /<name> on|off (D-CORE-1)
        # The internal error journal and the daily report 00:00 (TZ-00, D-ERR-1).
        self.errors = ErrorJournal(self.db, self.writer, Path(sqlite_path).parent / PENDING_FILE)
        self.outbox.on_error = self.errors.record  # internal errors of the Outbox (TZ-09)
        self.daily_report = DailyReport(lambda: self.store.current.config.report_timezone, self.db,
                                        lambda conn, c, key: self.alerts.insert(conn, c, dedup_key=key, priority=10),
                                        self.outbox.enqueue)
        self.daily_report.sections.append(self._db_waits)
        self.daily_report.after_send.append(self.db.waits.clear)
        self.protocols = Protocols(self.db, lambda: self.modules, self.alerts.logs,  # D-RM-12
                                   self._module_enabled)
        self.outbox.on_failure = self.alerts.logs  # OBX_Finalized: final failures (D-OBX-4)
        self.outbox.wake_protocols = self.protocols.wake  # outbox.failed (TZ-09)
        self.pool.on_account_added = self.protocols.wake  # pool.account_added (D-AS-8)
        # Every Telegram call of every account goes through the Outbox budgets and fuse (D-OBX-7).
        self.pool.read_gate = self.outbox.read_gate
        self.pool.on_flood = self.outbox.on_flood
        self.pool.pick_reader = self.outbox.pick_reader
        self.gateway = Gateway(self.store, self.buffer, self.own, self.alerts.logs)
        self.gateway.pool_user_ids = self.pool.user_ids
        self.outbox.on_echo = self.gateway.on_event  # a send «as a person» seen from its sender (D-OBX-23)
        self.pool.bind(self.gateway.on_event, self.alerts.alarm, self.alerts.logs)
        self.pool.subscribe(self.scheduler.request)
        self.pool.subscribe(self.outbox.on_pool_change)
        self.queues = QueueManager(self.store, self.db, self.writer, self.outbox.enqueue, self.alerts.logs,
                                   self.errors.record)
        # Debug and control commands are a core module (stage 1c).
        self.commands = SystemCommands(self)
        self.modules: list[Module] = []
        for module in [*modules, self.commands]:
            self.add_module(module)
        self.gateway.on_command = self.commands.emergency
        self.monitor = TraceMonitor(self.store, self.db, self._buffer_backlog, self.alerts.alarm)
        self.backfill = Backfill(self.store, self.db, self.pool, self.scheduler, self._pipeline_backlog)
        self.pool.on_gap = self.backfill.gap
        self.notifier = platform.notifier()  # systemd on Linux, nothing on Windows (TZ-11)
        self.web = WebAdmin(self)  # stage 5: started when `web.enabled`
        self.sorter = Sorter(self.store, self.db, self.writer, self.queues.dispatch, self.queues.subscribers,
                             self.alerts.debug)
        self.uploader = Uploader(self.store, self.buffer, self.db, self.sorter.submit, self.sorter.recover_nowait,
                                 self.errors.record)
        self._maintenance_interval = maintenance_interval_s
        self._tasks: list[asyncio.Task[Any]] = []
        self._bg: set[asyncio.Task[Any]] = set()
        self.started_at = 0.0
        self.ready_at: float | None = None  # NFT-17: time to full readiness
        self.ready = asyncio.Event()
        # Set by the runner (cli/run.py): /rac ends the process through it; the watchdog starts it again.
        self.request_restart: Any = None
        # Where /rac was written: the runner keeps it for the next start, which answers there (D-CORE-2).
        self.restart_reply: dict[str, Any] | None = None
        # A dead or hung buffer thread ends the process with this code (TZ-07); tests replace it.
        self.exit: Any = os._exit
        self._dying: asyncio.Task[None] | None = None

        self.store.on_error = self.alerts.logs
        self.store.subscribe(self._on_config_change)
        self.db.on_change = self._on_db_change
        self.buffer.on_level = self._on_buffer_level
        self._buffer_alarm_at = float("-inf")  # monotonic time of the last warning about the buffer
        self._buffer_alarmed = False

    # ---- lifecycle -----------------------------------------------------------------------
    async def start(self) -> None:
        self.started_at = time.time()
        try:
            await self.buffer.start()
        except BufferPragmaError as exc:
            # FT-4.5: alarm and stop.
            log.critical("%s", exc)
            self.pool.intake = False  # nothing may be accepted without the buffer
            for client in self._clients:
                await self.pool.add(client)
            self.alerts.alarm(f"Остановка: {exc}")
            await asyncio.sleep(0)
            await asyncio.gather(*self.alerts._tasks, return_exceptions=True)
            await self.pool.stop()
            raise
        # The watchdog heartbeat comes from the main loop: a hung loop stops it (NFT-16).
        self._tasks.append(asyncio.create_task(self.notifier.heartbeat(), name="watchdog"))
        # The buffer thread is watched from the start: the intake depends on it, not on PostgreSQL (TZ-07).
        self._tasks.append(asyncio.create_task(self._buffer_watch(), name="buffer-watch"))
        # Intake into SQLite starts immediately and does not depend on PostgreSQL (NFT-17).
        for client in self._clients:
            await self.pool.add(client)
        await self._start_sessions()
        task = asyncio.create_task(self._start_pipeline(), name="pipeline-start")
        task.add_done_callback(self._pipeline_started)
        self._tasks.append(task)

    def _pipeline_started(self, task: asyncio.Task[Any]) -> None:
        """A failure of the pipeline start must not be silent: intake goes on, processing does not."""
        if task.cancelled() or task.exception() is None:
            return
        exc = task.exception()
        log.critical("pipeline start failed: %r", exc, exc_info=exc)
        self.alerts.alarm(f"Конвейер не запустился: {exc!r}. Приём в SQLite продолжается, обработка стоит.")

    async def _start_sessions(self) -> None:
        cfg = self.store.current.config.pool
        if not cfg.sessions_dir or self._client_factory is None:
            return
        try:
            key = load_key()
        except SessionError as exc:
            self.alerts.alarm(f"Каталог сессий не используется: {exc}")
            return
        self.sessions = SessionWatcher(Path(cfg.sessions_dir), key, self._client_factory, self.pool,
                                       cfg.scan_interval_s)
        await self.sessions.start()

    async def _start_pipeline(self) -> None:
        await self.db.wait_available()
        await self.db.migrate(*module_migrations(self.modules))
        await self._flush_errors()
        await self.switches.refresh()  # the registry before the modules register their switches (D-CORE-1)
        self._tasks.append(asyncio.create_task(self.switches.run(), name="switches"))
        for module in self.modules:
            await module.start()  # e.g. Role Manager loads the directory before any event is handled
        self.protocols.start()
        self.writer.start()
        self._record_config(self.store.current)
        # Stored FloodWait pauses are applied before any active call is allowed (FT-10.3).
        await self.pool.load_state()
        await self.queues.start()
        self.sorter.start()
        await self.sorter.recover()
        await self.outbox.start()
        self.uploader.start()
        self.poller.start()
        self.monitor.start()
        self.backfill.start()
        for module in self.modules:
            if module.periodic_s:
                self._tasks.append(asyncio.create_task(self._periodic(module, module.periodic_s),
                                                       name=f"periodic-{module.name}"))
        self._tasks.append(asyncio.create_task(self._maintenance(), name="maintenance"))
        self._tasks.append(asyncio.create_task(self.daily_report.run(), name="daily-report"))
        self._tasks.append(asyncio.create_task(self._backup_watch(), name="backup-watch"))
        if self.store.current.config.web.enabled:
            try:
                await self.web.start()
            except OSError as exc:
                self.alerts.alarm(f"Веб-админка не запустилась: {exc}")
        self.ready_at = time.time()
        self.ready.set()
        self.notifier.ready(f"ready in {self.ready_at - self.started_at:.1f} s")
        log.info("pipeline ready in %.2f s", self.ready_at - self.started_at)

    async def stop(self) -> None:
        self.notifier.stopping()
        await self.web.stop()
        for module in self.modules:  # own clients and tasks of modules (the bot, D-BOT-1)
            try:
                await asyncio.wait_for(module.stop(), 5.0)
            except Exception:
                log.exception("stop of the module %s", module.name)
        await self.protocols.stop()
        await self.monitor.stop()
        await self.backfill.stop()
        if self.sessions is not None:
            await self.sessions.stop()
        await self.poller.stop()
        self.scheduler.stop()
        await self.pool.stop()
        for task in [*self._tasks, *self._bg]:
            if task is not self._dying:
                task.cancel()
        await asyncio.gather(*(t for t in [*self._tasks, *self._bg] if t is not self._dying), return_exceptions=True)
        await self.uploader.stop()
        await self.sorter.stop()
        await self.queues.stop()
        await self.outbox.stop()
        if self.ready.is_set() and self.db.available:
            # Update counters of chats and the last state changes: a restart continues from them.
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.writer.flush(), 3.0)
        await self.writer.stop(drain=False)
        self.errors.close()  # records not yet committed -> data/errors.pending.jsonl (TZ-00)
        await self.buffer.stop()
        await self.db.close()
        shutdown_executor()

    # ---- reactions to state changes -----------------------------------------------------------
    def reload_config(self) -> tuple[bool, str]:
        """Hot reload (FT-13.3). An invalid config is not applied; the error goes to `logs`."""
        return self.store.reload()

    def add_module(self, module: Module) -> None:
        """Register a module before start: queue, reconcile hook, services, /trace resolver."""
        self.queues.register(module)
        self.pool.reconcilers.append(module.reconcile)
        # A module works with its own limited pool of connections (TZ-10), never with those of the core.
        module.bind(Services(self.db.module_db(module.name), self._reread, self.alerts.logs, lambda: self.store.current,
                             self.outbox.enqueue, lambda account_id: str(self.pool.state(account_id)),
                             self.protocols.wake, self._create_outbound,
                             self._read_dialog,
                             self._express if module.express_path or module.draft_path else None,
                             read_history=self._read_history, deliver_history=self._deliver_history,
                             download=self._download, custom_emoji=self._custom_emoji,
                             emoji_sets=self._emoji_sets, emoji_set=self._emoji_set,
                             emoji_sets_of=self._emoji_sets_of, commands=lambda: set(self.gateway.all_commands),
                             chats=self._chats, resolve=self._resolve, rights=self._rights,
                             write_wait=self._write_wait,
                             user_names=self._user_names,
                             chat_info=self._chat_info, check_invite=self._check_invite,
                             accounts=self._active_accounts, usernames=self._usernames,
                             read_messages=self._read_messages,
                             set_reaction_book=lambda book: setattr(self.outbox, "reaction_book", book),
                             restart=self.commands.restart_later,
                             error=partial(self._module_error, module.name), switches=self.switches))
        if module.reaction_path:
            self.gateway.reaction_hooks.append(module.reaction)
        if module.delete_path:
            self.gateway.delete_hooks.append(module.deleted)
        if module.callback_path:
            self.gateway.callback_hooks.append(module.callback)
        if module.express_path:
            self.gateway.express_hooks.append(module.express)
        if module.draft_path:
            self.gateway.draft_hooks.append(module.draft)
        self.gateway.any_chat_commands.update(module.commands_any_chat)
        self.gateway.all_commands.update(module.commands)
        self.gateway.logs_chat_commands.update(module.commands_logs_chat)
        self.gateway.logs_chat_replies = self.gateway.logs_chat_replies or module.logs_chat_replies
        resolver = module.trace_resolver()
        if resolver is not None:
            self.commands.resolvers.append(resolver)
        self.modules.append(module)

    async def _db_waits(self, start: datetime, end: datetime) -> list[tuple[str, str]]:
        """The line «Ожидание БД» of the daily report (TZ-10): waits for a connection over `db.wait_warn_s` since the
        last report, when there were more than `db.wait_report_min`. Not an error: not in «Ошибок: X»."""
        waits = dict(self.db.waits)
        total = sum(waits.values())
        if total <= self.store.current.config.db.wait_report_min:
            return []
        parts = ", ".join(f"{m} {n}" for m, n in sorted(waits.items(), key=lambda mn: (-mn[1], mn[0])))
        return [("Ожидание БД", f"{total} ({parts})")]

    def _module_error(self, module: str, kind: str, **kwargs: Any) -> str:
        """Services.error of a module: the journal record with the module filled in (TZ-00)."""
        return self.errors.record(kind, module, module=module, **kwargs)

    def _module_enabled(self, name: str) -> bool:
        mcfg = self.store.current.config.modules.get(name)
        return mcfg is None or mcfg.enabled

    async def _create_outbound(self, draft: OutboundDraft, module: str) -> int | None:
        """A task for the Outbox outside event handling (protocols, background work, D-OBX-1)."""
        rt = self.store.current
        async with self.db.pool.acquire() as conn:
            task_id = await insert_outbound(conn, draft, parent_trace_id=None, module=module,
                                            ttl_s=rt.config.outbox.ttl_s.get(draft.kind, 3600.0),
                                            config_version=rt.version)
        if task_id:
            self.outbox.enqueue([task_id])
        return task_id

    async def _express(self, account_id: int, drafts: list[OutboundDraft], module: str, ttl_s: float, *,
                       clear_draft: bool = False) -> Any:
        """The express lane of the Outbox (D-QK-2) for an exception module."""
        if any(d.as_human for d in drafts):
            raise ValueError("the express lane does not send as a person (as_human)")
        return await self.outbox.express.run(account_id, drafts, module, ttl_s=ttl_s, clear_draft=clear_draft)

    async def _read_dialog(self, account_id: int, chat_id: int, since: datetime, limit: int) -> list[RawEvent]:
        """Messages of a dialog from `since`, oldest first, pages of 100 through the limiter of the
        account at the background priority (a read, not a write: the antiflood of sends does not apply)."""
        acc = self.pool.accounts.get(account_id)
        if acc is None:
            return []
        out: list[RawEvent] = []
        after = 0
        while len(out) < limit:
            page = await acc.limiter.call(BACKFILL, "getHistory", partial(
                acc.client.get_history, chat_id, after, since, min(100, limit - len(out))))
            if not page:
                break
            out += page
            after = page[-1].msg_id
        return out

    def _chats(self) -> dict[int, tuple[list[int], str | None]]:
        """The membership map: chat -> (pool accounts in it, title of the dialog list)."""
        ms = self.pool.membership
        return {chat: (sorted(accounts), ms.titles.get(chat)) for chat, accounts in ms.chats.items()}

    def _active_accounts(self) -> dict[int, str]:
        """The active accounts of the pool and their kind (D-CB-3)."""
        return {a: acc.kind for a, acc in self.pool.accounts.items() if self.pool.state(a) is AccountState.ACTIVE}

    def _usernames(self) -> dict[int, str]:
        """Every account of the pool -> its @username (lower case, no @), where it has one (D-FC-1)."""
        out = {}
        for a, acc in self.pool.accounts.items():
            name = getattr(acc.client, "username", None)
            if a and name:
                out[a] = str(name).lstrip("@").lower()
        return out

    async def _resolve(self, account_id: int, username: str) -> int:
        """@username -> marked id through the limiter of the account, as a read (D-CB-3)."""
        acc = self.pool.accounts.get(account_id)
        if acc is None:
            raise TelegramError("ACCOUNT_GONE", f"account {account_id} is not in the pool")
        return await acc.limiter.call(READ, "resolveUsername", partial(acc.client.resolve_username, username))

    async def _chat_info(self, account_id: int, ref: int | str) -> ChatInfo:
        """What an address is: its id, title, @username, kind; a read (D-CBC-28)."""
        acc = self.pool.accounts.get(account_id)
        if acc is None:
            raise TelegramError("ACCOUNT_GONE", f"account {account_id} is not in the pool")
        return await acc.limiter.call(READ, "chatInfo", partial(acc.client.chat_info, ref))

    async def _check_invite(self, account_id: int, link: str) -> InviteInfo:
        """Where an invite link leads, without joining; a read (D-CBC-28)."""
        acc = self.pool.accounts.get(account_id)
        if acc is None:
            raise TelegramError("ACCOUNT_GONE", f"account {account_id} is not in the pool")
        return await acc.limiter.call(READ, "checkInvite", partial(acc.client.check_invite, link))

    async def _user_names(self, account_id: int, ids: list[int]) -> dict[int, str]:
        """The usernames of people the account has met, as a read (D-WEB-11)."""
        acc = self.pool.accounts.get(account_id)
        if acc is None:
            raise TelegramError("ACCOUNT_GONE", f"account {account_id} is not in the pool")
        return await acc.limiter.call(READ, "getUsers", partial(acc.client.user_names, ids))

    async def _rights(self, account_id: int, chat_id: int) -> dict[str, bool]:
        """The rights of the account in a group or a channel, as a read (D-BOT-12)."""
        acc = self.pool.accounts.get(account_id)
        if acc is None:
            raise TelegramError("ACCOUNT_GONE", f"account {account_id} is not in the pool")
        return await self.pool.read_rights(acc, chat_id)

    def _write_wait(self, account_id: int, chat_id: int) -> float | None:
        """Seconds until the account may write to the chat: its FloodWait and the antiflood; None - it may not at all
        (not connected, limited, «Outbox» off, no right to write there as the Outbox knows it) (D-CBC-27)."""
        acc = self.pool.accounts.get(account_id)
        if acc is None or self.pool.state(account_id) not in (AccountState.ACTIVE, AccountState.PAUSED):
            return None
        if not self.outbox.switches.may_write(account_id):
            return None
        if chat_id < 0 and not self.pool.membership.members(chat_id).get(account_id, False):
            return None
        cfg = self.store.current.config.outbox.antiflood.get(acc.kind)
        wait = self.outbox.antiflood.delay(cfg, account_id, chat_id, self.outbox.fuse.factor(account_id))
        until = acc.limiter.paused_until()
        return max(wait, until - time.time()) if until is not None else wait

    async def _read_history(self, account_id: int, chat_id: int, after_id: int, limit: int) -> list[RawEvent]:
        """One page of the history of a chat, forward in time, through the limiter of the account at the
        backfill priority (D-SS-2); FloodWait and Telegram errors reach the caller."""
        acc = self.pool.accounts.get(account_id)
        if acc is None:
            raise TelegramError("ACCOUNT_GONE", f"account {account_id} is not in the pool")
        return await acc.limiter.call(BACKFILL, "getHistory", partial(
            acc.client.get_history, chat_id, after_id, datetime(2013, 8, 1, tzinfo=UTC), limit))

    async def _read_messages(self, account_id: int, chat_id: int, ids: list[int]) -> list[RawEvent]:
        """Messages by number through the limiter of the account, as a read (FC reactions, D-FC-9)."""
        acc = self.pool.accounts.get(account_id)
        if acc is None:
            raise TelegramError("ACCOUNT_GONE", f"account {account_id} is not in the pool")
        return await acc.limiter.call(READ, "getMessages", partial(acc.client.get_messages, chat_id, ids))

    async def _download(self, account_id: int, chat_id: int, msg_id: int, path: str, *,
                        urgent: bool = False) -> str | None:
        """The file of a message saved to `path` through the limiter of the account: background (D-SS-12), or a
        read for a dialog waiting for the answer (`urgent`: the receipt of a player, D-AS-26)."""
        acc = self.pool.accounts.get(account_id)
        if acc is None:
            raise TelegramError("ACCOUNT_GONE", f"account {account_id} is not in the pool")
        return await acc.limiter.call(READ if urgent else BACKFILL, "download",
                                      partial(acc.client.download_media, chat_id, msg_id, path))

    def _emoji_account(self, account_id: int) -> Any:
        acc = self.pool.accounts.get(account_id)
        if acc is None:
            raise TelegramError("ACCOUNT_GONE", f"account {account_id} is not in the pool")
        return acc

    async def _custom_emoji(self, account_id: int, ids: list[int]) -> list[CustomEmoji]:
        """Custom emoji for CBC Bank, in the background (D-CBC-23)."""
        acc = self._emoji_account(account_id)
        return cast("list[CustomEmoji]", await acc.limiter.call(
            BACKFILL, "download", partial(acc.client.custom_emoji, ids)))

    async def _emoji_sets(self, account_id: int) -> list[EmojiSet]:
        acc = self._emoji_account(account_id)
        return cast("list[EmojiSet]", await acc.limiter.call(BACKFILL, "getStickers", acc.client.emoji_sets))

    async def _emoji_sets_of(self, account_id: int, ids: list[int]) -> dict[int, EmojiSet]:
        acc = self._emoji_account(account_id)
        return cast("dict[int, EmojiSet]", await acc.limiter.call(
            BACKFILL, "getStickers", partial(acc.client.emoji_sets_of, ids)))

    async def _emoji_set(self, account_id: int, one: EmojiSet) -> list[int]:
        acc = self._emoji_account(account_id)
        return cast("list[int]", await acc.limiter.call(BACKFILL, "getStickers", partial(acc.client.emoji_set, one)))

    async def _deliver_history(self, account_id: int, events: list[RawEvent]) -> None:
        """Events of a history page go the way of the live updates, oldest first (source backfill, D-SS-11)."""
        acc = self.pool.accounts.get(account_id)
        if acc is None:
            raise TelegramError("ACCOUNT_GONE", f"account {account_id} is not in the pool")
        await self.pool.deliver(acc, sorted(events, key=lambda e: e.msg_id))

    async def _reread(self, chat_id: int, msg_ids: list[int]) -> bool:
        return await self.pool.reread(chat_id, msg_ids, self.scheduler.account_for("read", chat_id))

    async def _periodic(self, module: Module, every: float) -> None:
        while True:
            await asyncio.sleep(every)
            try:
                await module.periodic()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if isinstance(exc, TimeoutError):  # a slow query, not only a lost connection: never silent
                    log.warning("module %s: periodic work timed out: %r", module.name, exc)
                elif not is_connection_error(exc):
                    log.exception("module %s: periodic work failed", module.name)

    async def _pipeline_backlog(self) -> int:
        """Events accepted but not yet handed to the modules, plus what waits in module queues."""
        stats = await self.buffer.stats()
        queued = sum(q["size"] for q in self.queues.stats().values())
        return int(stats["pending"]) + self.sorter._queue.qsize() + queued

    async def _buffer_backlog(self) -> tuple[int, float, str | None]:
        stats = await self.buffer.stats()
        reason = next(iter(stats["waiting"]), None)
        return int(stats["pending"]), float(stats["oldest_age"]), reason

    def _spawn(self, coro: Any, name: str) -> None:
        task = asyncio.create_task(coro, name=name)
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    def _on_config_change(self, old: Runtime, new: Runtime) -> None:
        cfg = new.config
        self.buffer.set_limits(cfg.buffer.soft_limit_mb, cfg.buffer.hard_limit_mb, cfg.buffer.top_priority)
        self.writer.flush_interval = cfg.writer.flush_interval_ms / 1000
        self.writer.batch_max = cfg.writer.batch_max
        self._record_config(new)
        self.alerts.logs(logcard.card("Ядро", "Конфигурация перезагружена", logcard.SUCCESS)
                         .row("версия", logcard.Code(new.version)))
        if old.manifest.version != new.manifest.version and self.ready.is_set():
            self._spawn(self._reextract(new.manifest), "reextract")

    async def _reextract(self, manifest: CompiledManifest) -> None:
        try:
            count = await reextract(self.db, manifest)
            log.info("manifest %s: features recomputed for %d messages", manifest.version, count)
        except Exception:
            log.exception("reextract failed")

    def _record_config(self, rt: Runtime) -> None:
        content = json.dumps(rt.config.model_dump(mode="json"), ensure_ascii=False)

        async def write(conn: asyncpg.Connection) -> None:
            await conn.execute(
                "INSERT INTO config_versions (version, content) VALUES ($1, $2::jsonb) ON CONFLICT DO NOTHING",
                rt.version, content,
            )

        self.writer.submit(write)

    def _on_db_change(self, available: bool, detail: str) -> None:
        if available:
            self._spawn(self._flush_errors(), "errors-flush")
            if self.ready.is_set():
                self.alerts.logs(logcard.card("Ядро", "PostgreSQL снова доступен", logcard.SUCCESS)
                                 .row("", "выгружаю накопленное из SQLite"))
        else:
            self.alerts.alarm(logcard.card("Ядро", "PostgreSQL недоступен", logcard.ERROR)
                              .row("", "приём продолжается в SQLite, обработка ждёт")
                              .row("код", logcard.Code("[DB_UNAVAILABLE]")))

    def _on_buffer_level(self, level: str, size: int, pending: int = 0) -> None:
        """The level of the buffer changed (D-OBX-13): a backlog of the upload, not the size of the file. A warning
        at most once in BUFFER_ALERT_EVERY_S; "back to normal" only after a warning that was sent."""
        mb = size // (1024 * 1024)
        now = time.monotonic()
        if level == "ok":
            if self._buffer_alarmed:
                self._buffer_alarmed = False
                self.alerts.logs(logcard.card("Ядро", "Буфер SQLite вернулся в норму", logcard.SUCCESS)
                                 .row("файл", f"{mb} МБ").row("ждут выгрузки", str(pending)))
            return
        if level == "soft" and now - self._buffer_alarm_at < BUFFER_ALERT_EVERY_S:
            return
        self._buffer_alarm_at, self._buffer_alarmed = now, True
        if level == "soft":
            self.alerts.alarm(logcard.card("Ядро", "Буфер SQLite приближается к лимиту", logcard.IMPORTANT)
                              .row("файл", f"{mb} МБ").row("ждут выгрузки", str(pending)))
        else:
            self.alerts.alarm(logcard.card("Ядро", "Буфер SQLite достиг лимита", logcard.ERROR)
                              .row("файл", f"{mb} МБ").row("ждут выгрузки", str(pending))
                              .row("", "принимаются только источники высшего приоритета"))

    # ---- backups of PostgreSQL (TZ-01, D-OPS-1) -----------------------------------------------------------------
    BACKUP_CHECK_S = 600.0

    async def _backup_watch(self) -> None:
        while True:
            try:
                self.backup_check()
            except Exception:
                log.exception("backup: the status file is not read")
            await asyncio.sleep(self.BACKUP_CHECK_S)

    def backup_check(self) -> bool:
        """`data/backup.status.json` of deploy/windows/autocash-backup.ps1: a failure -> one card in `logs` per failure
        (the key is its time). True when a card was made."""
        path = self._data_dir / "backup.status.json"
        if not path.exists():
            return False
        status = json.loads(path.read_text(encoding="utf-8-sig"))
        if status.get("ok", True):
            return False
        verify = status.get("what") == "verify"
        at = str(status.get("at") or "")
        key = f"backup:{status.get('what')}:{at}"
        if key in self._backup_seen:
            return False
        self._backup_seen.add(key)
        try:
            tz = ZoneInfo(self.store.current.config.report_timezone)
            shown = datetime.fromisoformat(at.replace("Z", "+00:00")).astimezone(tz).strftime("%d.%m %H:%M")
        except ValueError:
            shown = at
        c = (logcard.card("Бекап", "Проверка восстановления" if verify else "Бекап не создан",
                          logcard.FAIL if verify else logcard.ERROR)
             .row("вид", str(status.get("kind") or status.get("file") or ""))
             .row("ошибка", logcard.Code(str(status.get("error") or "")[:300]))
             .row("время", shown))
        self.alerts.logs(c, dedup_key=key)
        return True

    # ---- the health of the buffer thread (TZ-07, D-BUF-1) -------------------------------------------------------
    async def _buffer_watch(self) -> None:
        """A ping through the queue of the buffer thread every `buffer.health_interval_s`; two failures in a row - the
        thread is dead or hung: the alarm and the exit of the process (the watchdog / systemd starts it again)."""
        fails = 0
        while True:
            cfg = self.store.current.config.buffer
            await asyncio.sleep(cfg.health_interval_s)
            alive = self.buffer.alive()
            ok = alive
            if alive:
                try:
                    await asyncio.wait_for(self.buffer.ping(), cfg.health_timeout_s)
                except TimeoutError:
                    ok = False
                except Exception:
                    log.warning("buffer: the ping failed", exc_info=True)
                    ok = False
            if ok:
                fails = 0
                continue
            fails += 1
            log.warning("buffer: the thread does not answer (alive=%s), %d in a row", alive, fails)
            if fails >= 2 and self._dying is None:
                self._dying = asyncio.create_task(self._buffer_dead(alive), name="buffer-dead")
                return

    async def _buffer_dead(self, alive: bool) -> None:
        pending = self.buffer.last_pending
        log.critical("buffer: the thread is %s - the process ends with code 3", "hung" if alive else "dead")
        self.alerts.alarm(logcard.card("Ядро", "Буфер SQLite не отвечает — перезапуск", logcard.RESTART)
                          .row("поток жив", "да" if alive else "нет")
                          .row("ожидающих выгрузки", str(pending)))
        if self.alerts._tasks:
            await asyncio.wait(list(self.alerts._tasks), timeout=5.0)
        self.errors.record_file("buffer_restart", "buffer", error="the buffer thread does not answer",
                                details=f"поток жив: {'да' if alive else 'нет'}; ожидающих выгрузки: {pending}")
        try:
            await asyncio.wait_for(self.stop(), 20.0)
        except Exception:
            log.exception("buffer: the stop before the restart failed")
        self.exit(3)

    # ---- periodic maintenance ------------------------------------------------------------------
    async def _maintenance(self) -> None:
        while True:
            try:
                await self.run_maintenance()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if not is_connection_error(exc):
                    log.exception("maintenance failed")
            await asyncio.sleep(self._maintenance_interval)

    async def _flush_errors(self) -> None:
        """Records of the error journal made while PostgreSQL was down -> the table (TZ-00)."""
        try:
            await self.errors.flush_pending()
        except Exception as exc:
            if not is_connection_error(exc):
                log.exception("errors: the pending records were not loaded")

    async def run_maintenance(self) -> None:
        cfg = self.store.current.config
        await self._flush_errors()
        await self.errors.purge(cfg.retention.errors_days)
        await self.buffer.purge(cfg.buffer.retention_hours * 3600)
        self._flush_presence()
        # FT-5.3: the text is removed when its term expires; extracted fields stay forever. The text of private dialogs
        # is kept forever (D-CORE-3): also the messages stored before, which still carry a term.
        await self.db.pool.execute(
            "UPDATE messages SET text = NULL WHERE text IS NOT NULL AND text_expires_at < now() AND chat_id < 0"
        )
        # set_state with a timeout (FT-8.4): passed timeouts move entities to their timeout state.
        async with self.db.pool.acquire() as conn:
            await expire_states(conn)

    def _flush_presence(self) -> None:
        dirty = [(chat_id, p) for chat_id, p in self.gateway.presence.items() if p.get("dirty")]
        if not dirty:
            return
        rt = self.store.current
        rows = []
        for chat_id, p in dirty:
            p["dirty"] = False
            rows.append((chat_id, p["kind"], p["title"], sorted(rt.source(chat_id).roles), p["policy"],
                         p["dedup_approx"], p["known"], p["last_seen"]))

        async def write(conn: asyncpg.Connection) -> None:
            await conn.executemany(
                "INSERT INTO sources (chat_id, kind, title, roles, policy, dedup_approx, known, last_seen) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7, to_timestamp($8::float8)) "
                "ON CONFLICT (chat_id) DO UPDATE SET kind = EXCLUDED.kind, "
                "title = coalesce(EXCLUDED.title, sources.title), roles = EXCLUDED.roles, policy = EXCLUDED.policy, "
                "dedup_approx = EXCLUDED.dedup_approx, known = EXCLUDED.known, last_seen = EXCLUDED.last_seen",
                rows,
            )

        self.writer.submit(write)

    # ---- introspection (used by tests now, by /status in stage 1c) ---------------------------------
    async def idle(self, timeout: float = 30.0) -> None:
        """Wait until everything accepted so far is uploaded, sorted, processed and sent."""
        deadline = time.monotonic() + timeout
        stable = 0
        while time.monotonic() < deadline:
            await asyncio.sleep(0.05)
            if not self.ready.is_set():
                continue
            stats = await self.buffer.stats()
            queues = self.queues.stats()
            busy = (
                stats["pending"] or len(self.writer) or self.sorter._queue.qsize()
                or self.uploader.busy or self.sorter.busy or self.outbox.busy or self.poller.busy
                or any(q["size"] or q["running"] or q["overflow"] for q in queues.values())
            )
            stable = 0 if busy else stable + 1
            if stable >= 3:
                await self.writer.flush()
                return
        raise TimeoutError("pipeline did not become idle")


def module_migrations(modules: Iterable[Module]) -> tuple[dict[str, Path], dict[str, tuple[str, ...]]]:
    """The migrations of the modules and the order between them: the stores a module needs (`migrate_after`) go
    first, connected or not (TZ-13)."""
    found: dict[str, Path] = {}
    after: dict[str, tuple[str, ...]] = {}
    for m in modules:
        if m.migrations is not None:
            found[m.name] = m.migrations
        for dep, path in m.migrate_after.items():
            found.setdefault(dep, path)
        if m.migrate_after:
            after[m.name] = tuple(m.migrate_after)
    return found, after
