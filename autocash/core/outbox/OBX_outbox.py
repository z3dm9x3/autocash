"""Outbox (OBX): the only component that writes to Telegram (OBX_readme.md, D-OBX-1).

Modules create tasks (OBX_tasks); the Outbox sends them by its rules:
  * OBX_Router (OBX_router.py): a task bound to an account (a private dialog, an account named by
    the module) goes to that account; while it is not active the task waits until its TTL with
    ACCOUNT_PAUSED / ACCOUNT_RESTRICTED / ACCOUNT_LOST. An unbound task (a group, a notification)
    goes to the least loaded account that may write there; with none it waits NO_ACCOUNT_IN_CHAT;
  * OBX_Antifloodwaiter (OBX_antiflood.py): writes of one account are spread evenly, within the
    limits of the configuration; a FloodWait pauses the account on top of it;
  * OBX_Finalized: a write is confirmed when Telegram returns the message number. No number within
    `confirm_timeout_s` (the connection or the account was lost): the same account repeats the send
    with the same random_id, and RANDOM_ID_DUPLICATE means "already delivered" (FT-9.3). A blocked
    user, a gone chat, a forbidden write: final "not delivered" at once. Past the TTL: final
    "expired". Final failures are reported to the group logs (throttled) and to the monitor log.
  * delete (D-OBX-8): the preferred account (the sender) first, then every other account of the pool in
    the chat; an account that could not delete the message is not tried again for that task. When no
    account is left the task ends not_delivered DELETE_FAILED, reported to the monitor log and to logs.
  * not_before: a task is not routed before its time (SCHEDULED); a send with delete_after_s makes a
    delete task of the sent message after delivery.
  * forward / edit and chains (D-CB-2): a forward is delivered like a send (its copy has a number); an edit
    changes an own message (MESSAGE_NOT_MODIFIED counts as done). A send or forward with a chain makes, after
    delivery, the task of the next step: the same account, the same chat, an answer to the delivered message
    when the step asks for it. A step that finally failed ends the chain.
  * an edit that may be resent (D-FC-3): its sender can not edit for `edit_resend_after_s` (paused, restricted,
    lost) or the message is gone - the text goes as a new message from another account of the chat, the old one
    is deleted; the task ends with the new message and its account.
  * a send may carry its formatting as is (`entities`, D-CBC-3) and the media of another message the account
    sees (`media_chat_id` / `media_msg_id`, D-CBC-5): one limiter call, which reads that message and sends.
  * a forward through bufferbox (D-OBX-10, OBX_bufferbox): the account of a forward is not in the group of the
    message - another account relays the message to bufferbox, the account reacts on the copy, forwards it and
    the copy is deleted (the lowest priority). Only then: a regular forward never goes through bufferbox.
  * join (D-OBX-25): an account enters a group or a channel by an invite link or a @username; the chat goes to
    `result_chat_id` and to the membership map at once. The link is a secret: it is never logged or reported.
Each account sends its tasks one by one, different accounts send in parallel (FT-9.2).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any

import asyncpg

from autocash import platform
from autocash.core import crashpoints, logcard
from autocash.core.config.loader import ConfigStore
from autocash.core.gateway.gateway import OwnMessages
from autocash.core.outbox import OBX_bufferbox, OBX_internal
from autocash.core.outbox.OBX_antiflood import Antiflood
from autocash.core.outbox.OBX_express import Express
from autocash.core.outbox.OBX_fuse import Fuse
from autocash.core.outbox.OBX_internal import FAILED_PROTOCOL
from autocash.core.outbox.OBX_router import Decision, choose, choose_reader
from autocash.core.outbox.OBX_tasks import SENDERS, OutboundDraft, insert_outbound, natural_sender, next_step
from autocash.core.pool.limiter import CLIENT_REPLY, COMMAND_REPLY, NOTIFY, READ
from autocash.core.pool.pool import Account, AccountPool
from autocash.core.pool.scheduler import SEND, Scheduler
from autocash.core.pool.state import BLOCKED, CHAT_GONE, WAIT_REASON, WRITE_FORBIDDEN, AccountState
from autocash.core.pool.switches import FILE as SWITCHES_FILE
from autocash.core.pool.switches import Switches
from autocash.core.protocols import emit
from autocash.core.storage.pg import Database, is_connection_error
from autocash.core.storage.writer import BatchWriter
from autocash.core.telegram.api import CLEAR_REACTION, FloodWait, RandomIdDuplicate, RawEvent, TelegramError
from autocash.core.trace.codes import Reason, Status

log = logging.getLogger(__name__)
MUTED_RECHECK_S = 30.0  # a task bound to an account with the switch «Outbox» off looks again this often

RIGHTS_AGAIN_S = 60.0  # nobody may write to the chat, by our map: the rights are read in Telegram this often (D-OBX-24)
RIGHTS_READ_S = 15.0
NO_MESSAGE = "сообщение не найдено"  # the check of a reaction: the message is gone

# Methods that write to Telegram: paced by the Outbox queue; every other method is a read (D-OBX-7).
WRITE_METHODS = frozenset({"send", "pin", "delete", "forward", "edit", "react", "invite", "read", "click", "join"})

# The answers of Telegram that end a join (D-OBX-25): another try gives the same. A request waits for an admin.
JOIN_REQUESTED = "INVITE_REQUEST_SENT"
_JOIN_FINAL = frozenset({
    JOIN_REQUESTED, "INVITE_HASH_EXPIRED", "INVITE_HASH_INVALID", "INVITE_HASH_EMPTY", "CHANNELS_TOO_MUCH",
    "USERS_TOO_MUCH", "USER_BANNED_IN_CHANNEL", "USER_KICKED", "CHANNEL_PRIVATE", "CHANNEL_INVALID",
    "USERNAME_INVALID", "USERNAME_NOT_OCCUPIED"})
# A join is no message to a chat: each has a key of its own in the per-chat interval of the antiflood.
_JOIN_CHAT = 10**15

# Task kind -> API budget class of the pool limiter (FT-10.2).
_BUDGET = {"command_reply": COMMAND_REPLY, "client_reply": CLIENT_REPLY}
AS_PHOTO_S = 60.0  # more time for a file read and uploaded again as a photo (D-OBX-21)
UPLOAD_BPS = 100_000  # a pessimistic upload speed: a file from the disk gets this much more time to go (D-SVS-1)


def _upload_s(path: str) -> float:
    """The extra seconds the send of a file from the disk may take; a missing file - none (the send fails)."""
    try:
        return os.path.getsize(path) / UPLOAD_BPS
    except OSError:
        return 0.0

_LOAD = """
SELECT id, priority, chat_id, dialog_account_id, stage, account_id, finished_at, kind, action, binding,
       extract(epoch FROM expires_at)::float8 AS expires, extract(epoch FROM not_before)::float8 AS not_before,
       prefer_account_id, target_msg_id, may_resend, extract(epoch FROM queued_at)::float8 AS queued,
       fwd_chat_id, fwd_msg_id, relay_task, relay_for, relay_msg, module, rule, sender, markup IS NOT NULL AS buttons
FROM outbound_tasks WHERE id = $1
"""
# The relay of a forward is delivered (D-OBX-10): the forward takes the copy in bufferbox.
_RELAYED = """
UPDATE outbound_tasks SET relay_chat = $2, relay_msg = $3, fwd_chat_id = $2, fwd_msg_id = $3
WHERE id = (SELECT relay_for FROM outbound_tasks WHERE id = $1) AND finished_at IS NULL
RETURNING id
"""
BUFFER_RELAY = "BUFFER_RELAY"  # a forward waits for its copy in bufferbox
BUFFER_RELAY_FAILED = "BUFFER_RELAY_FAILED"  # the copy could not be made
_ASSIGN = """
UPDATE outbound_tasks SET stage = 'assigned', status = 'in_progress', account_id = $2, reason_code = NULL,
       wait_until = NULL, assigned_at = now(), router_used = $3, router_load = $4::jsonb
WHERE id = $1 AND finished_at IS NULL
"""
_SENDING = """
UPDATE outbound_tasks SET stage = 'sending', status = 'in_progress', account_id = $2, reason_code = NULL,
       wait_until = NULL, assigned_at = coalesce(assigned_at, now()), sending_at = now(), attempts = attempts + 1
WHERE id = $1 AND finished_at IS NULL
RETURNING attempts
"""
_FINISH = """
UPDATE outbound_tasks SET stage = coalesce($2, stage), status = $3, reason_code = $4, finished_at = now(),
       delivered_msg_id = $5, wait_until = NULL, antiflood_wait_ms = antiflood_wait_ms + $6,
       confirmed_at = CASE WHEN $3 = 'delivered' THEN now() ELSE confirmed_at END
WHERE id = $1 AND finished_at IS NULL
"""
_WAIT = """
UPDATE outbound_tasks SET status = 'waiting', reason_code = $2, last_wait_reason = $2,
       wait_until = CASE WHEN $3::float8 IS NULL THEN expires_at ELSE to_timestamp($3::float8) END
WHERE id = $1 AND finished_at IS NULL
"""
# An edit of a message that is gone: an edit that may be resent goes as a new message (D-FC-3).
_EDIT_GONE = frozenset({"MESSAGE_ID_INVALID", "MESSAGE_AUTHOR_REQUIRED", "MESSAGE_EDIT_TIME_EXPIRED"})


def _entities(raw: Any) -> list[dict[str, Any]] | None:
    if raw is None:
        return None
    value: list[dict[str, Any]] = json.loads(raw) if isinstance(raw, str) else raw
    return value


_ATTEMPT = "INSERT INTO outbound_attempts (task_id, account_id, result, error_code) VALUES ($1, $2, $3, $4)"


@dataclass(slots=True, eq=False)
class _Task:
    id: int
    priority: int
    chat_id: int
    dialog_account_id: int | None
    expires: float | None
    kind: str = "notify"
    action: str = "send"
    bound: bool = False  # binding dialog / explicit: only dialog_account_id may send it
    pinned: int | None = None  # the account that must repeat a send whose outcome is unknown
    account: int | None = None  # assigned, waiting in that account's queue
    wait_reason: str | None = None
    retry: bool = False  # waiting for a retry of its own, not for the pool
    in_inbox: bool = False
    sending: bool = False
    timer: asyncio.TimerHandle | None = None
    waited_ms: int = 0  # held back by the antiflood
    not_before: float | None = None  # not routed before this time (epoch)
    prefer: int | None = None  # unbound task: the account tried first
    target: int | None = None  # action delete: the message
    tried: set[int] = field(default_factory=set)  # action delete: accounts that could not delete it
    may_resend: bool = False  # action edit (D-FC-3): may go as a new message from another account
    queued: float | None = None  # when the task was made (epoch)
    resend: bool = False  # the edit goes as a new message (D-FC-3)
    gone: bool = False  # the message of the edit is gone: nothing to delete after a resend
    fwd_chat: int | None = None  # action forward: the chat of the message
    fwd_msg: int | None = None
    relay_task: int | None = None  # a forward through bufferbox (D-OBX-10): its relay task
    relay_for: int | None = None  # a relay task: the forward it serves
    relay_msg: int | None = None  # the copy in bufferbox is made: the forward takes it
    counted: bool = False  # this attempt is already counted in outbound_tasks.attempts (the send started)
    attempts: int = 0
    simplified: list[str] | None = None  # sent without these optional parts (TZ-09)
    sender: str = "any"  # who of the pool writes it (D-OBX-16): user / bot / any
    # action react (D-OBX-17): the own reactions of the accounts of the pool on the message (the reaction book of a
    # module, orders); None - not asked yet / unknown.
    reacted: dict[int, tuple[str, ...]] | None = None


class Outbox:
    def __init__(self, store: ConfigStore, db: Database, writer: BatchWriter, own: OwnMessages,
                 pool: AccountPool, scheduler: Scheduler) -> None:
        self._store = store
        self._db = db
        self._writer = writer
        self._own = own
        self._pool = pool
        self._scheduler = scheduler
        self._inbox: asyncio.Queue[int] = asyncio.Queue()
        self._tasks: dict[int, _Task] = {}
        self._pending: set[int] = set()  # ids in the inbox that are not loaded yet
        self._queues: dict[int, asyncio.PriorityQueue[tuple[int, int]]] = {}
        self._workers: dict[int, asyncio.Task[None]] = {}
        self._router: asyncio.Task[None] | None = None
        self._routing = 0
        self._sending = 0
        self.antiflood = Antiflood()
        # The switch «Outbox» of an account (the site, tab Accounts, D-POOL-SW-1): off - nothing is sent through it.
        self.switches = Switches(platform.data_dir() / SWITCHES_FILE)
        # The express lane (D-QK-2): writes that skip the queue and the pacing, e.g. QuickKast.
        self.express = Express(self)
        # The fuse (D-OBX-14): a FloodWait lowers the limits of the account for a window, in steps; back by itself.
        self.fuse = Fuse(db, lambda text, **kw: self.on_failure(text, **kw) if self.on_failure is not None else None,
                         settings=lambda: (self._store.current.config.outbox.fuse_window_s,
                                           self._store.current.config.outbox.fuse_floor))
        self._started = False
        # Final failures go to the group logs (set by the App), throttled; never about the logs themselves.
        self.on_failure: Callable[..., None] | None = None
        # The error journal (TZ-00) and the wake of the protocol dispatcher (outbox.failed, TZ-09); set by the App.
        self.on_error: Callable[..., str] | None = None
        self.wake_protocols: Callable[[], None] = lambda: None
        # The entry of the Gateway for the echo of a send «as a person» (D-OBX-23); set by the App.
        self.on_echo: Callable[[RawEvent], Awaitable[None]] | None = None
        # The reaction book (D-OBX-17), set by a module (orders): `of(chat, msg)` -> {account: own emoji} of the
        # accounts of the pool on the message, None - unknown; `done(chat, msg, account, own, counts)` - a reaction
        # task checked by a read. The core knows no orders: only this hook.
        self.reaction_book: Any = None
        self._checks: set[asyncio.Task[None]] = set()
        self._changes = 0  # changes of the pool: one that came while a task was being parked is not lost
        self._rights_read: dict[tuple[int, int], float] = {}  # (account, chat) -> when its rights were read last
        self._failure_last = 0.0
        self._failure_count = 0
        self.delivered = 0
        self.failed = 0

    # ---- intake of tasks -----------------------------------------------------------------
    def enqueue(self, ids: list[int], priority: int = 2) -> None:
        for task_id in ids:
            if task_id in self._tasks:
                self._wake(self._tasks[task_id])
            elif task_id not in self._pending:
                self._pending.add(task_id)
                self._inbox.put_nowait(task_id)

    def _wake(self, task: _Task) -> None:
        if task.in_inbox or task.sending or task.id not in self._tasks:
            return
        self._clear_timer(task)
        task.in_inbox = True
        self._inbox.put_nowait(task.id)

    @staticmethod
    def _clear_timer(task: _Task) -> None:
        if task.timer is not None:
            task.timer.cancel()
            task.timer = None

    def _wake_later(self, task: _Task, delay: float) -> None:
        self._clear_timer(task)

        def fire() -> None:
            task.timer = None
            self._wake(task)

        task.timer = asyncio.get_running_loop().call_later(max(delay, 0.0) + 0.01, fire)

    def _forget(self, task: _Task) -> None:
        self._clear_timer(task)
        self._tasks.pop(task.id, None)

    def restart(self, ids: list[int]) -> None:
        """Tasks reopened or released by /retry: reload them from PostgreSQL and route again."""
        for task_id in ids:
            task = self._tasks.get(task_id)
            if task is not None and task.sending:
                continue  # its worker is about to send it anyway
            if task is not None:
                self._forget(task)
        self.enqueue(ids)

    def cancelled(self, ids: list[int]) -> None:
        """Tasks cancelled by /cancel are dropped from memory (a worker skips them)."""
        for task_id in ids:
            task = self._tasks.get(task_id)
            if task is not None and not task.sending:
                self._forget(task)

    def on_pool_change(self) -> None:
        """An account or a membership link changed: waiting and queued tasks are routed again (FT-11.8)."""
        if not self._started:
            return
        self._changes += 1
        for task in list(self._tasks.values()):
            if task.sending or task.in_inbox:
                continue
            if task.account is not None:
                if self._usable(task, task.account):
                    continue
                task.account = None
                self._wake(task)
            elif task.wait_reason is not None and not task.retry:
                self._wake(task)

    @property
    def busy(self) -> bool:
        """Work that will proceed by itself; tasks waiting for an account or a pause do not count."""
        return bool(
            self._inbox.qsize() or self._routing or self._sending
            or any(t.account is not None or t.retry for t in self._tasks.values())
        )

    def stats(self) -> dict[str, Any]:
        waiting: dict[str, int] = {}
        for task in self._tasks.values():
            if task.wait_reason:
                waiting[task.wait_reason] = waiting.get(task.wait_reason, 0) + 1
        return {"queued": {acc: q.qsize() for acc, q in self._queues.items()}, "waiting": waiting,
                "delivered": self.delivered, "failed": self.failed}

    # ---- lifecycle -----------------------------------------------------------------------
    async def start(self) -> None:
        await self._db.wait_available()
        await self.fuse.load()
        # Unfinished tasks continue from their last recorded stage (FT-11.6).
        rows = await self._db.pool.fetch(
            "SELECT id FROM outbound_tasks WHERE finished_at IS NULL ORDER BY priority, id")
        # The antiflood window survives a restart: the writes of the last minute (D-OBX-2).
        recent = await self._db.pool.fetch(
            "SELECT a.account_id, t.chat_id, extract(epoch FROM now() - a.at)::float8 AS age FROM outbound_attempts a "
            "JOIN outbound_tasks t ON t.id = a.task_id WHERE a.at > now() - interval '60 seconds' "
            "AND a.result IN ('delivered', 'duplicate', 'pinned', 'deleted', 'edited', 'resent') "
            "AND a.account_id IS NOT NULL "
            "ORDER BY a.at")
        now = time.monotonic()
        for rec in recent:
            self.antiflood.wrote(None, int(rec["account_id"]), int(rec["chat_id"]), at=now - float(rec["age"]))
        self._started = True
        self.enqueue([row["id"] for row in rows])
        self._router = asyncio.create_task(self._route_loop(), name="output-router")

    async def stop(self) -> None:
        self._started = False
        tasks = [t for t in (self._router, *self._workers.values()) if t is not None]
        for task in self._tasks.values():
            self._clear_timer(task)
        for worker in tasks:
            worker.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._router = None
        self._workers.clear()
        await self.express.close()

    # ---- every other Telegram call: reads (D-OBX-7) ----------------------------------------------
    async def read_gate(self, account_id: int, kind: str, method: str) -> None:
        """Before any Telegram call of an account: a read waits for its slot in the read budget of
        that account (priority 1 over the tasks of modules: reads have a budget of their own).
        Writes (send, pin) are paced by the Outbox queue itself and pass."""
        if method in WRITE_METHODS:
            return
        cfg = self._store.current.config.outbox.antiflood.get(kind)
        delay = self.antiflood.reserve_read(cfg, account_id, self.fuse.factor(account_id))
        if delay > 0:
            await asyncio.sleep(delay)

    def on_flood(self, account_id: int, method: str, seconds: float) -> None:
        self.fuse.trip(account_id, method, seconds)

    def pick_reader(self, candidates: list[int], duty: int | None) -> int | None:
        """OBX_Router for reads: the account with the fewest reads in the last minute; the duty on a tie."""
        return choose_reader(candidates, self.antiflood, duty)

    # ---- emergency channel (NFT-18) ------------------------------------------------------
    async def direct_send(self, chat_id: int, text: str, exclude: int | None = None) -> bool:
        """Send without PostgreSQL: alarms and notifications while the database is down.

        `exclude` is the account the alarm is about: another account or a bot is preferred.
        """
        members = self._pool.membership.members(chat_id)
        candidates = [a for a in self._pool.accounts.values()
                      if a.connected and not a.lost and not a.removed and not a.restricted]
        candidates.sort(key=lambda a: (
            a.account_id == exclude, a.state is not AccountState.ACTIVE,
            bool(members) and a.account_id not in members, a.kind != "bot", a.account_id,
        ))
        for acc in candidates[:3]:
            client = acc.client
            random_id = secrets.randbits(63) or 1
            self._own.register(chat_id, text)
            try:
                msg_id = await acc.limiter.call(
                    COMMAND_REPLY, "send", partial(client.send_message, chat_id, text, random_id=random_id))
            except Exception as exc:
                log.error("direct send to %s through %s failed: %r", chat_id, acc.account_id, exc)
                if isinstance(exc, TelegramError) and not isinstance(exc, FloodWait):
                    self._pool.apply_error(acc, exc.code, chat_id)
                continue
            self._own.delivered(chat_id, msg_id)
            return True
        return False

    # ---- routing -------------------------------------------------------------------------
    async def _route_loop(self) -> None:
        while True:
            task_id = await self._inbox.get()
            self._pending.discard(task_id)
            known = self._tasks.get(task_id)
            if known is not None:
                known.in_inbox = False
            self._routing += 1
            try:
                await self._route(task_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if is_connection_error(exc):
                    self._db.mark_down(exc)
                    await self._db.wait_available()
                    self.enqueue([task_id])
                else:
                    # Our own error (TZ-09): an attempt with a pause; the router takes the next task at once.
                    await self._internal_safe(task_id, exc, routing=True)
            finally:
                self._routing -= 1

    async def _route(self, task_id: int) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            row = await self._db.pool.fetchrow(_LOAD, task_id)
            if row is None or row["finished_at"] is not None:
                return
            task = _Task(row["id"], row["priority"], row["chat_id"], row["dialog_account_id"], row["expires"],
                         row["kind"], row["action"], row["binding"] != "none", not_before=row["not_before"],
                         prefer=row["prefer_account_id"], target=row["target_msg_id"],
                         may_resend=bool(row["may_resend"]), queued=row["queued"], fwd_chat=row["fwd_chat_id"],
                         fwd_msg=row["fwd_msg_id"], relay_task=row["relay_task"], relay_for=row["relay_for"],
                         relay_msg=row["relay_msg"])
            task.sender = self._sender_of(row)
            if row["sender"] is not None and self._wrong_kind(task):
                await self._finish(task, None, Status.NOT_DELIVERED, Reason.SENDER_KIND)
                self.failed += 1
                return
            if task.action == "delete":
                # Accounts that already failed to delete the message are not tried again (also after a restart).
                task.tried = {int(r["account_id"]) for r in await self._db.pool.fetch(
                    "SELECT DISTINCT account_id FROM outbound_attempts WHERE task_id = $1 AND result = 'not_deleted' "
                    "AND account_id IS NOT NULL", task_id)}
            if row["stage"] == "sending":
                # The process died during a send: only the same account can repeat it with the same
                # random_id and learn that the message was already delivered (FT-9.3).
                task.pinned = row["account_id"]
                if task.may_resend and task.pinned is not None and task.pinned != task.dialog_account_id:
                    task.resend = True  # it died resending: the same account repeats the send (D-FC-3)
            self._tasks[task_id] = task
        if task.sending:
            return
        self._clear_timer(task)
        task.retry = False
        if task.expires is not None and time.time() >= task.expires:
            # The final status keeps the last reason the task was waiting for (FT-9.6).
            await self._finish(task, None, Status.EXPIRED, Reason.TTL_EXPIRED)
            self.failed += 1
            return
        if task.not_before is not None and time.time() < task.not_before:
            await self._park(task, str(Reason.SCHEDULED), task.not_before)
            return
        if task.action == "delete" and task.tried and not self._delete_left(task):
            # Every account of the pool in the chat tried and could not: the end, nothing more is done.
            await self._finish(task, None, Status.NOT_DELIVERED, Reason.DELETE_FAILED)
            self.failed += 1
            return
        if await self._relay(task):
            return  # the copy in bufferbox is on its way (D-OBX-10)
        if (task.action == "react" and task.reacted is None and task.target is not None and task.chat_id < 0
                and self.reaction_book is not None):
            try:
                task.reacted = await self.reaction_book.of(task.chat_id, int(task.target)) or {}
            except Exception:
                log.exception("outbox: the reaction book of %s/%s", task.chat_id, task.target)
                task.reacted = {}
        changes = self._changes
        decision, reason, until = self._choose(task)
        if decision is None:
            assert reason is not None
            if reason is Reason.NO_ACCOUNT_IN_CHAT and until is None and self._read_rights(task):
                until = time.time() + RIGHTS_AGAIN_S
            await self._park(task, str(reason), until)
            if self._changes != changes and not task.in_inbox:
                self._wake(task)  # the pool changed while the wait was being written
            return
        account_id = decision.account_id
        task.account, task.wait_reason = account_id, None
        load = json.dumps({str(k): v for k, v in decision.load.items()}) if decision.load else None
        self._writer.submit(lambda conn: conn.execute(_ASSIGN, task_id, account_id, decision.routed, load))
        queue = self._queues.get(account_id)
        if queue is None:
            queue = self._queues[account_id] = asyncio.PriorityQueue()
        queue.put_nowait((task.priority, task.id))
        if account_id not in self._workers or self._workers[account_id].done():
            self._workers[account_id] = asyncio.create_task(self._worker(account_id), name=f"output-{account_id}")

    # ---- a forward through bufferbox (D-OBX-10) ----------------------------------------------------
    def _forward_account(self, task: _Task) -> int | None:
        """The account that must make a forward: the dialog's, the one named by the module, or the one repeating."""
        if task.pinned is not None:
            return task.pinned
        if task.chat_id > 0:
            return self._dialog_account(task)
        return task.dialog_account_id if task.bound else None

    async def _relay(self, task: _Task) -> bool:
        """A bound forward of a message of a group its account is not in: the relay to bufferbox is made (once) and
        the task waits for the copy. False: a regular task (nothing to relay, or no bufferbox to relay through)."""
        if (task.action != "forward" or task.relay_for is not None or task.relay_msg is not None
                or task.fwd_chat is None or task.fwd_msg is None or task.fwd_chat >= 0):
            return False
        account = self._forward_account(task)
        if account is None:
            return False
        membership, directory = self._pool.membership, self._store.current.directory
        route = OBX_bufferbox.plan(account, task.fwd_chat, membership.members,
                                   OBX_bufferbox.buffers(membership.chats, directory.group_role))
        if route is None:
            return False
        if task.relay_task is None:
            active = [a for a in route.helpers if self._pool.state(a) is AccountState.ACTIVE] or route.helpers
            found = choose(active, self.antiflood, lambda a: self._queues[a].qsize() if a in self._queues else 0,
                           None)
            helper = found.account_id if found is not None else active[0]
            relay_id = await self._writer.submit_sync(partial(self._insert_relay, task, route.buffer, helper))
            task.relay_task = relay_id
            if relay_id is not None:
                log.info("outbox: forward %s of %s/%s: account %s is not in the group, relay %s by %s via "
                         "bufferbox %s", task.id, task.fwd_chat, task.fwd_msg, account, relay_id, helper,
                         route.buffer)
                self.enqueue([relay_id])
        await self._park(task, BUFFER_RELAY, None)
        return True

    @staticmethod
    async def _insert_relay(task: _Task, buffer: int, helper: int, conn: asyncpg.Connection) -> int | None:
        row = await conn.fetchrow("SELECT trace_id, module, dedup_key, kind, config_version, "
                                  "extract(epoch FROM expires_at - now())::float8 AS left_s "
                                  "FROM outbound_tasks WHERE id = $1", task.id)
        draft = OutboundDraft(chat_id=buffer, text="", rule="obx.bufferbox", kind=row["kind"], via_account=helper,
                              action="forward", fwd_chat_id=task.fwd_chat, fwd_msg_id=task.fwd_msg,
                              dedup_key=f"{row['dedup_key']}:bufferbox")
        relay_id = await insert_outbound(conn, draft, parent_trace_id=str(row["trace_id"]), module=row["module"],
                                         ttl_s=max(float(row["left_s"] or 0), 60.0),
                                         config_version=row["config_version"] or "")
        if relay_id is None:  # made before a restart: the same key
            relay_id = await conn.fetchval("SELECT id FROM outbound_tasks WHERE dedup_key = $1",
                                           draft.dedup_key)
        await conn.execute("UPDATE outbound_tasks SET relay_for = $2 WHERE id = $1", relay_id, task.id)
        await conn.execute("UPDATE outbound_tasks SET relay_task = $2, relay_src_chat = $3, relay_src_msg = $4 "
                           "WHERE id = $1", task.id, relay_id, task.fwd_chat, task.fwd_msg)
        return int(relay_id) if relay_id is not None else None

    async def _relay_failed(self, forward_id: int, reason: str | None) -> None:
        """The copy in bufferbox could not be made: the forward ends not delivered."""
        task = self._tasks.get(forward_id)
        if task is None:
            row = await self._db.pool.fetchrow(_LOAD, forward_id)
            if row is None or row["finished_at"] is not None:
                return
            task = _Task(forward_id, row["priority"], row["chat_id"], row["dialog_account_id"], row["expires"],
                         row["kind"], row["action"])
        await self._finish(task, None, Status.NOT_DELIVERED, f"{BUFFER_RELAY_FAILED}:{reason or ''}".rstrip(":"))
        self.failed += 1

    def _sender_of(self, row: Any) -> str:
        """Who of the pool writes the task (D-OBX-16): the module's word, else outbox.sender of the config
        ("module.rule", then "module"), else the natural rule."""
        if row["sender"] in SENDERS:
            return str(row["sender"])
        by = self._store.current.config.outbox.sender
        module = row["module"] or ""
        named = by.get(f"{module}.{row['rule']}") or by.get(module)
        return named or natural_sender(row["action"], bool(row["buttons"]))

    def _wrong_kind(self, task: _Task) -> bool:
        """A task the module bound to an account of another kind than the sender it named."""
        if task.sender == "any" or not task.bound or task.dialog_account_id is None:
            return False
        acc = self._pool.accounts.get(task.dialog_account_id)
        return acc is not None and acc.kind != task.sender

    def _senders(self, chat_id: int, sender: str = "any", muted_too: bool = False) -> list[int]:
        """The active accounts of the chat that may send; `muted_too` - with the switch «Outbox» off as well."""
        pool = self._pool
        return [a for a, can_send in pool.membership.members(chat_id).items()
                if can_send and pool.state(a) is AccountState.ACTIVE and (muted_too or self.switches.may_write(a))
                and (sender == "any" or (a in pool.accounts and pool.accounts[a].kind == sender))]

    def _delete_left(self, task: _Task) -> list[int]:
        """Accounts that may still try to delete the message (any state): members of the chat not tried yet."""
        if task.chat_id > 0:
            own = task.prefer if task.prefer is not None else self._dialog_account(task)
            return [own] if own is not None and own not in task.tried else []
        return [a for a in self._pool.membership.members(task.chat_id) if a not in task.tried]

    def _usable(self, task: _Task, account_id: int) -> bool:
        if self._pool.state(account_id) is not AccountState.ACTIVE:
            return False
        if task.action == "delete":
            return account_id in self._delete_left(task)
        if (task.bound and task.dialog_account_id is not None and account_id != task.dialog_account_id
                and not task.resend):
            return False
        if not self.switches.may_write(account_id):
            return False
        if task.chat_id > 0 or task.pinned == account_id:
            return True
        return account_id in self._senders(task.chat_id, "any" if task.bound and not task.resend else task.sender)

    def _dialog_account(self, task: _Task) -> int | None:
        if task.dialog_account_id is not None:
            return task.dialog_account_id
        members = list(self._pool.membership.members(task.chat_id))
        if len(members) == 1:
            return members[0]
        live = self._pool.live()
        return live[0].account_id if len(live) == 1 and not members else None

    def _choose(self, task: _Task) -> tuple[Decision | None, Reason | None, float | None]:
        """The account for the task (OBX_Router), or the reason it has to wait (and until when)."""
        pool = self._pool
        if task.action == "delete":
            # Deleting needs no right to write: any member may try; the sender first (its own message).
            left = [a for a in self._delete_left(task) if pool.state(a) is AccountState.ACTIVE]
            if not left:
                return None, Reason.NO_ACCOUNT_IN_CHAT, None
            if task.prefer in left:
                return Decision(task.prefer, len(left) > 1), None, None
            found = choose(left, self.antiflood, lambda a: self._queues[a].qsize() if a in self._queues else 0,
                           self._scheduler.account_for(SEND, task.chat_id))
            return (found, None, None) if found is not None else (None, Reason.NO_ACCOUNT_IN_CHAT, None)
        if task.may_resend and task.pinned is None and task.chat_id < 0:
            return self._choose_edit(task)
        if task.pinned is not None:
            fixed: int | None = task.pinned
        elif task.chat_id > 0:
            fixed = self._dialog_account(task)
        elif task.bound:
            fixed = task.dialog_account_id  # an account named by the module
        else:
            fixed = None
        if task.pinned is not None or task.chat_id > 0 or task.bound:
            if fixed is None:
                return None, Reason.NO_ACCOUNT_IN_CHAT, None
            state = pool.state(fixed)
            if state is AccountState.ACTIVE and not self.switches.may_write(fixed):
                return None, Reason.ACCOUNT_PAUSED, time.time() + MUTED_RECHECK_S  # its switch «Outbox» is off
            if state is AccountState.ACTIVE:
                if task.chat_id < 0 and task.pinned is None and fixed not in self._senders(task.chat_id):
                    return None, Reason.NO_ACCOUNT_IN_CHAT, None
                return Decision(fixed, False), None, None
            acc = pool.accounts.get(fixed)
            until = acc.limiter.paused_until() if acc is not None and state is AccountState.PAUSED else None
            return None, WAIT_REASON[state], until
        skip = {a for a, own in (task.reacted or {}).items() if own} if task.action == "react" else set()
        decision = choose(self._senders(task.chat_id, task.sender), self.antiflood,
                          lambda a: self._queues[a].qsize() if a in self._queues else 0,
                          self._scheduler.account_for(SEND, task.chat_id),
                          share=self._share, limit=partial(self._limit, task.kind), rank=self._rank, skip=skip)
        if decision is None and self._senders(task.chat_id, task.sender, muted_too=True):
            return None, Reason.ACCOUNT_PAUSED, time.time() + MUTED_RECHECK_S  # only accounts with «Outbox» off
        if decision is None:
            return None, Reason.NO_ACCOUNT_IN_CHAT, None
        return decision, None, None

    # ---- the shares of the accounts (D-OBX-17) ------------------------------------------------------
    def _share(self, account_id: int) -> float:
        """Up to which part of its writes a minute the account takes a task itself: the account, else its kind."""
        cfg = self._store.current.config.outbox
        if account_id in cfg.share_accounts:
            return float(cfg.share_accounts[account_id])
        acc = self._pool.accounts.get(account_id)
        return float(cfg.share.get(acc.kind if acc is not None else "user", 0.5))

    def _limit(self, kind: str, account_id: int) -> int:
        cfg = self._store.current.config.outbox.antiflood.get(kind)
        per_minute = cfg.per_account_per_minute if cfg is not None else 20
        return max(1, int(per_minute * self.fuse.factor(account_id)))

    def _rank(self, account_id: int) -> int:
        """A bot takes a task of «any» before a person (D-OBX-17)."""
        acc = self._pool.accounts.get(account_id)
        return 0 if acc is not None and acc.kind == "bot" else 1

    def _choose_edit(self, task: _Task) -> tuple[Decision | None, Reason | None, float | None]:
        """An edit that may be resent (D-FC-3): its sender while it can; past `edit_resend_after_s` without it (or
        when its pause ends later than that, or the message is gone) another account of the chat sends it anew."""
        pool, sender = self._pool, task.dialog_account_id
        senders = self._senders(task.chat_id)
        if not task.resend and sender is not None and sender in senders:
            return Decision(sender, False), None, None
        now = time.time()
        deadline = (task.queued or now) + self._store.current.config.outbox.edit_resend_after_s
        state = pool.state(sender) if sender is not None else AccountState.LOST
        acc = pool.accounts.get(sender) if sender is not None else None
        until = acc.limiter.paused_until() if acc is not None and state is AccountState.PAUSED else None
        if not task.resend and now < deadline and (until is None or until < deadline):
            reason = WAIT_REASON.get(state, Reason.NO_ACCOUNT_IN_CHAT)
            return None, reason, min(until or deadline, deadline)
        task.resend = True
        senders = self._senders(task.chat_id, task.sender)  # a new message: of the sender's kind (D-OBX-16)
        found = choose([a for a in senders if a != sender] or senders, self.antiflood,
                       lambda a: self._queues[a].qsize() if a in self._queues else 0,
                       self._scheduler.account_for(SEND, task.chat_id))
        return (found, None, None) if found is not None else (None, Reason.NO_ACCOUNT_IN_CHAT, None)

    # ---- the rights read anew (D-OBX-24) ------------------------------------------------------------
    def _read_rights(self, task: _Task) -> bool:
        """Our map says nobody may write to the group: it may be out of date (a right given, a ban lifted since the
        connection). The accounts that could take the task ask Telegram, in the background; a right found wakes the
        task (`on_pool_change`). False: there is nobody to ask."""
        if task.chat_id > 0 or task.action == "delete":
            return False
        pool = self._pool
        if task.pinned is not None or (task.bound and not task.resend):
            wanted = [a for a in (task.pinned, task.dialog_account_id) if a is not None][:1]
        else:
            wanted = [a for a in pool.membership.members(task.chat_id) if a in pool.accounts
                      and task.sender in ("any", pool.accounts[a].kind)]
        wanted = [a for a in wanted if pool.state(a) is AccountState.ACTIVE and self.switches.may_write(a)]
        now = time.monotonic()
        for account in wanted:
            key = (account, task.chat_id)
            if now - self._rights_read.get(key, -1e9) < RIGHTS_AGAIN_S - 1.0:
                continue
            self._rights_read[key] = now
            check = asyncio.create_task(self._ask_rights(account, task.chat_id), name=f"outbox-rights-{account}")
            self._checks.add(check)
            check.add_done_callback(self._checks.discard)
        return bool(wanted)

    async def _ask_rights(self, account: int, chat_id: int) -> None:
        acc = self._pool.accounts.get(account)
        if acc is None:
            return
        had = self._pool.membership.members(chat_id).get(account, False)
        try:
            got = await asyncio.wait_for(self._pool.read_rights(acc, chat_id), RIGHTS_READ_S)
        except (FloodWait, TimeoutError, OSError):
            return  # asked again in RIGHTS_AGAIN_S
        except TelegramError as exc:
            log.info("outbox: the rights of %s in %s are not read: %s", account, chat_id, exc.code)
            return
        except Exception:
            log.exception("outbox: the rights of %s in %s", account, chat_id)
            return
        if got.get("send") and not had:
            log.info("outbox: account %s may write to %s again, its tasks go on", account, chat_id)

    async def _park(self, task: _Task, reason: str, until: float | None, retry: bool = False) -> None:
        task.account = None
        task.retry = retry
        if task.wait_reason != reason:
            # Transitions to 'waiting' are written synchronously (invariant 5).
            await self._write(_WAIT, task.id, reason, until)
            task.wait_reason = reason
        wake_at = min((t for t in (until, task.expires) if t is not None), default=None)
        if wake_at is not None:
            self._wake_later(task, wake_at - time.time())

    # ---- sending -------------------------------------------------------------------------
    async def _worker(self, account_id: int) -> None:
        queue = self._queues[account_id]
        while True:
            _, task_id = await queue.get()
            task = self._tasks.get(task_id)
            if task is None or task.account != account_id or task.sending:
                continue  # finished or routed elsewhere meanwhile
            acc = self._pool.accounts.get(account_id)
            task.sending = True
            self._sending += 1
            try:
                if acc is not None and self._usable(task, account_id):
                    await self._pace(acc, task)
                if acc is None or not self._usable(task, account_id):
                    self._release(task)
                    continue
                await self._send(acc, task)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if is_connection_error(exc):
                    self._db.mark_down(exc)
                    await self._db.wait_available()
                    self._release(task)
                else:
                    self._release(task)
                    await self._internal_safe(task_id, exc, routing=False)
            finally:
                task.sending = False
                self._sending -= 1
                if task.id in self._tasks and task.account is None and task.wait_reason is None:
                    self._wake(task)

    def _release(self, task: _Task) -> None:
        """Give the task back to the router (it is woken when the worker lets go of it)."""
        task.account = None
        task.wait_reason = None

    async def _pace(self, acc: Account, task: _Task) -> None:
        """OBX_Antifloodwaiter: wait until this account may write to this chat (D-OBX-2)."""
        cfg = self._store.current.config.outbox.antiflood.get(acc.kind)
        chat = _JOIN_CHAT + task.id if task.action == "join" else task.chat_id
        delay = self.antiflood.delay(cfg, acc.account_id, chat, self.fuse.factor(acc.account_id))
        if delay > 0:
            task.waited_ms += int(delay * 1000)
            await asyncio.sleep(delay)

    def _paced(self, acc: Account, task: _Task) -> None:
        cfg = self._store.current.config.outbox.antiflood.get(acc.kind)
        chat = _JOIN_CHAT + task.id if task.action == "join" else task.chat_id
        self.antiflood.wrote(cfg, acc.account_id, chat, factor=self.fuse.factor(acc.account_id))

    async def _write(self, sql: str, *args: Any, attempt: tuple[Any, ...] | None = None) -> Any:
        async def fn(conn: asyncpg.Connection) -> Any:
            result = await conn.fetchval(sql, *args) if "RETURNING" in sql else await conn.execute(sql, *args)
            if attempt is not None:
                await conn.execute(_ATTEMPT, *attempt)
            return result

        # Transitions to 'sending', 'waiting' and final statuses are written synchronously (invariant 5).
        return await self._writer.submit_sync(fn)

    async def _finish(self, task: _Task, stage: str | None, status: Status, reason: str | None,
                      msg_id: int | None = None, attempt: tuple[Any, ...] | None = None,
                      follow: list[OutboundDraft] | None = None, failed_protocol: bool = False,
                      result_chat: int | None = None) -> None:
        waited, task.waited_ms = task.waited_ms, 0

        relayed: list[int] = []
        emitted: list[bool] = []

        async def fn(conn: asyncpg.Connection) -> list[int]:
            done = await conn.fetchval(_FINISH + " RETURNING module", task.id, stage, str(status), reason, msg_id,
                                       waited) if failed_protocol else None
            if not failed_protocol:
                await conn.execute(_FINISH, task.id, stage, str(status), reason, msg_id, waited)
            if result_chat is not None:
                await conn.execute("UPDATE outbound_tasks SET result_chat_id = $2 WHERE id = $1", task.id, result_chat)
            if attempt is not None:
                await conn.execute(_ATTEMPT, *attempt)
            if failed_protocol and done is not None:
                # The owner module hears of it once, in the transaction of the final status (TZ-09).
                info = await conn.fetchrow("SELECT chat_id, action, rule, dedup_key FROM outbound_tasks WHERE id = $1",
                                           task.id)
                emitted.append(await emit(conn, FAILED_PROTOCOL, task.id, {
                    "_to": done, "module": done, "chat_id": info["chat_id"], "action": info["action"],
                    "rule": info["rule"], "dedup_key": info["dedup_key"], "reason": reason}))
            if task.relay_for is not None and status == Status.DELIVERED and msg_id is not None:
                # The copy is in bufferbox: the forward takes it (D-OBX-10).
                forward = await conn.fetchval(_RELAYED, task.id, task.chat_id, msg_id)
                if forward is not None:
                    relayed.append(int(forward))
            if not follow:
                return []
            # "Send, then pin" / "send, then delete later": tasks of their own (D-OBX-5, D-OBX-8).
            row = await conn.fetchrow("SELECT trace_id, module, dedup_key, config_version, "
                                      "extract(epoch FROM expires_at - now())::float8 AS left_s "
                                      "FROM outbound_tasks WHERE id = $1", task.id)
            ids = []
            for draft in follow:
                # A chain step brings its own key (D-CB-2); a pin / a delete of the sent message is keyed by it.
                draft.dedup_key = draft.dedup_key or f"{row['dedup_key']}:{draft.action}"
                left = max(float(row["left_s"] or 0), 3600.0 if draft.action == "delete" else 60.0)
                new_id = await insert_outbound(conn, draft, parent_trace_id=str(row["trace_id"]),
                                               module=row["module"], ttl_s=left,
                                               config_version=row["config_version"] or "")
                if new_id:
                    ids.append(new_id)
            return ids

        follow_ids = await self._writer.submit_sync(fn)
        self._forget(task)
        if any(emitted):
            self.wake_protocols()
        if status == Status.DELIVERED and task.simplified is not None and self.on_error is not None:
            self.on_error("outbox_simplified", "outbox", task_id=task.id, chat_id=task.chat_id,
                          details=f"убрано: {', '.join(task.simplified) or 'нечего'}")
        if follow_ids:
            self.enqueue(follow_ids)
        if relayed:
            self.restart(relayed)
        elif task.relay_for is not None and status != Status.DELIVERED:
            await self._relay_failed(task.relay_for, reason)
        elif task.relay_for is not None and msg_id is None:
            # Delivered by an earlier attempt (RANDOM_ID_DUPLICATE): the copy's number is unknown.
            await self._relay_failed(task.relay_for, "NO_MESSAGE_ID")
        if status in (Status.NOT_DELIVERED, Status.EXPIRED) and reason != JOIN_REQUESTED:
            self._report(task, reason)

    def _report(self, task: _Task, reason: str | None) -> None:
        """A final failure: the monitor log always, the group logs at most once per window (D-OBX-4)."""
        log.warning("outbox: task %s (%s) to %s finally failed: %s", task.id, task.action, task.chat_id, reason)
        logs = self._store.current.config.service_chats.logs
        # A failed delete is reported to logs even for a message in logs: the report itself is never deleted.
        if self.on_failure is None or (task.chat_id == logs and task.action != "delete"):
            return
        self._failure_count += 1
        now = time.monotonic()
        window = self._store.current.config.outbox.failure_notice_window_s
        if self._failure_last and now - self._failure_last < window:
            return
        self._failure_last, count, self._failure_count = now, self._failure_count, 0
        title = ("Сообщение не удалено" if task.action == "delete" else "Аккаунт не вошёл в чат"
                 if task.action == "join" else "Сообщение не доставлено")
        c = (logcard.card("Outbox", title, logcard.FAIL)
             .row("аккаунт" if task.action == "join" else "чат", logcard.Code(task.chat_id))
             .row("сообщение", logcard.Msg(task.target, task.chat_id, int(task.target)) if task.target else "")
             .row("задача", logcard.Code(task.id))
             .row("причина", logcard.Code(f"[{reason}]") if reason else "")
             .row("неудач с прошлого сообщения", str(count) if count > 1 else ""))
        self.on_failure(c)

    async def _send(self, acc: Account, task: _Task) -> None:
        cfg = self._store.current.config.outbox
        task.counted = False
        row = await self._db.pool.fetchrow(
            "SELECT text, random_id, reply_to, finished_at, pin_msg_id, pin_after_send, target_msg_id, "
            "delete_after_s, fwd_chat_id, fwd_msg_id, chain, entities, media_chat_id, media_msg_id, "
            "media_as_photo, file_name, file_text, file_path, markup, relay_chat, relay_msg, relay_reacted, "
            "read_after, simplified, as_human, "
            "(expires_at IS NOT NULL AND expires_at < now()) AS expired FROM outbound_tasks "
            "WHERE id = $1", task.id,
        )
        if row is None or row["finished_at"] is not None:
            self._forget(task)
            return
        if row["expired"]:
            await self._finish(task, None, Status.EXPIRED, Reason.TTL_EXPIRED)
            self.failed += 1
            return
        account, client, chat_id = acc.account_id, acc.client, task.chat_id
        timeout_s = cfg.confirm_timeout_s
        if row["simplified"]:
            # A send that failed in our own code goes without its optional parts (TZ-09, D-OBX-15).
            task.simplified = OBX_internal.dropped(row)
            row = {**dict(row), "entities": None, "markup": None, "media_chat_id": None, "media_msg_id": None,
                   "file_name": None, "file_text": None, "file_path": None, "reply_to": None,
                   "pin_after_send": False, "chain": None}
        attempts = await self._write(_SENDING, task.id, account)
        if attempts is None:
            self._forget(task)
            return
        task.counted, task.attempts = True, int(attempts)
        crashpoints.hit("output_before_send")
        if task.action == "pin":
            await self._pin(acc, task, int(row["pin_msg_id"]), attempts, cfg)
            return
        if task.action == "react":
            await self._pin(acc, task, int(row["target_msg_id"]), attempts, cfg, emoji=row["text"])
            return
        if task.action == "invite":
            await self._pin(acc, task, int(row["target_msg_id"]), attempts, cfg, invite=True)
            return
        if task.action == "click":
            await self._pin(acc, task, int(row["target_msg_id"]), attempts, cfg, click=row["text"])
            return
        if task.action == "read":
            await self._pin(acc, task, int(row["target_msg_id"]), attempts, cfg, read=True)
            return
        if task.action == "join":
            await self._join(acc, task, str(row["text"]), attempts, cfg)
            return
        if task.action == "delete":
            await self._delete(acc, task, int(row["target_msg_id"]), attempts, cfg)
            return
        if task.action == "edit" and task.resend:
            await self._resend(acc, task, row, attempts, cfg)
            return
        if task.action == "edit":
            await self._edit(acc, task, row, attempts, cfg)
            return
        if task.action == "forward":
            method = "forward"
            if row["relay_msg"] is not None and not row["relay_reacted"]:
                try:
                    await self._take_copy(acc, task, int(row["relay_chat"]), int(row["relay_msg"]), cfg)
                except FloodWait as exc:
                    await self._write(_ATTEMPT, task.id, account, "flood_wait", exc.args[0])
                    task.pinned = None
                    self._release(task)
                    return

            def call() -> Any:
                return client.forward_message(chat_id, int(row["fwd_chat_id"]), int(row["fwd_msg_id"]),
                                              random_id=row["random_id"], reply_to=row["reply_to"])
        else:
            method = "send"
            if row["as_human"]:
                self._own.typed(chat_id, row["text"])  # as typed by a person: origin human (D-OBX-23)
            else:
                self._own.register(chat_id, row["text"])
            extra: dict[str, Any] = {}
            if row["entities"] is not None:  # the formatting as is (D-CBC-3)
                raw = row["entities"]
                extra["entities"] = json.loads(raw) if isinstance(raw, str) else raw
            if row["media_chat_id"] is not None:  # the media of another message (D-CBC-5)
                extra["media_from"] = (int(row["media_chat_id"]), int(row["media_msg_id"]))
                if row["media_as_photo"]:  # downloaded and uploaded again (D-OBX-21): it takes longer
                    extra["as_photo"] = True
                    timeout_s = cfg.confirm_timeout_s + AS_PHOTO_S
            if row["file_name"] is not None:  # a text document, `text` is the caption (D-SS-13)
                extra["file"] = (str(row["file_name"]), str(row["file_text"]))
            if row["file_path"] is not None:  # a file from the disk (D-SVS-1): the upload takes longer
                extra["path"] = str(row["file_path"])
                if row["media_as_photo"]:  # a picture: it goes as a photo (D-CBC-25)
                    extra["as_photo"] = True
                timeout_s = cfg.confirm_timeout_s + _upload_s(str(row["file_path"]))
            if row["markup"] is not None:  # buttons of a bot (D-BOT-2)
                raw_markup = row["markup"]
                extra["markup"] = json.loads(raw_markup) if isinstance(raw_markup, str) else raw_markup

            def call() -> Any:
                return client.send_message(chat_id, row["text"], random_id=row["random_id"], reply_to=row["reply_to"],
                                           **extra)
        try:
            # OBX_Finalized: the message number must come back within confirm_timeout_s.
            msg_id: int | None = await acc.limiter.call(
                _BUDGET.get(task.kind, NOTIFY), method, lambda: asyncio.wait_for(call(), timeout_s))
            result = "delivered"
        except RandomIdDuplicate:
            msg_id, result = None, "duplicate"  # delivered by a previous attempt
        except FloodWait as exc:
            # The limiter paused the account and the pool moved its duties; the task is routed
            # again: to another account for a group, to waiting for a private dialog.
            await self._write(_ATTEMPT, task.id, account, "flood_wait", exc.args[0])
            task.pinned = None
            self._release(task)
            return
        except TelegramError as exc:
            await self._on_error(acc, task, exc.code, attempts, cfg.max_attempts, cfg.retry_base_s)
            return
        except (OSError, TimeoutError) as exc:
            task.pinned = account  # the outcome is unknown: only this account may repeat the send
            await self._retry(task, account, f"NETWORK:{type(exc).__name__}", attempts, cfg.max_attempts,
                              cfg.retry_base_s)
            return
        crashpoints.hit("output_after_send")
        self._paced(acc, task)
        if msg_id is not None and not row["as_human"]:
            self._own.delivered(chat_id, msg_id)
        follow = []
        if row["pin_after_send"] and msg_id is not None:
            follow.append(OutboundDraft(chat_id=chat_id, text="", rule="pin", kind=task.kind, via_account=account,
                                        action="pin", pin_msg_id=msg_id))
        if row["delete_after_s"] is not None and msg_id is not None:
            follow.append(OutboundDraft(chat_id=chat_id, text="", rule="delete", kind=task.kind, action="delete",
                                        target_msg_id=msg_id, not_before_s=float(row["delete_after_s"]),
                                        prefer_account=account))
        if task.action == "forward" and row["relay_msg"] is not None:
            # The copy in bufferbox has done its work: deleted, after everything else (D-OBX-10).
            follow.append(OutboundDraft(chat_id=int(row["relay_chat"]), text="", rule="obx.bufferbox.delete",
                                        kind=task.kind, action="delete", target_msg_id=int(row["relay_msg"]),
                                        prefer_account=account, priority=cfg.bufferbox_delete_priority))
        follow += self._chain_next(task, row["chain"], account, msg_id)
        if row["read_after"] and msg_id is not None and chat_id > 0:
            # The dialog is read up to this message (D-OBX-12): what the other side wrote after it stays unread.
            follow.append(OutboundDraft(chat_id=chat_id, text="", rule="read", kind=task.kind, via_account=account,
                                        action="read", target_msg_id=msg_id, priority=10))
        await self._finish(task, "delivered", Status.DELIVERED, None, msg_id,
                           attempt=(task.id, account, result, None), follow=follow)
        self.delivered += 1
        if row["as_human"]:
            echo = asyncio.create_task(self._echo(acc, task.id, chat_id, msg_id))
            self._checks.add(echo)
            echo.add_done_callback(self._checks.discard)

    async def _echo(self, acc: Account, task_id: int, chat_id: int, msg_id: int | None) -> None:
        """Telegram gives an account no update about its own message: a send «as a person» (D-OBX-23) is read once by
        its sender and goes to the Gateway as a live new message. The task is final already: a failure here is an
        entry of the journal `errors`, the send is never repeated."""
        try:
            if msg_id is None:
                raise LookupError("номер сообщения неизвестен (доставлено прежней попыткой)")
            events = await acc.limiter.call(READ, "getMessages", partial(acc.client.get_messages, chat_id, [msg_id]))
            if not events:
                raise LookupError(NO_MESSAGE)
            if self.on_echo is not None:
                await self.on_echo(replace(events[0], kind="new", source="live", edit_date=None))
        except Exception as exc:
            log.warning("outbox: the echo of task %s (%s/%s) failed: %r", task_id, chat_id, msg_id, exc)
            if self.on_error is not None:
                self.on_error("outbox_echo", "outbox", account_id=acc.account_id, chat_id=chat_id, msg_id=msg_id,
                              task_id=task_id, details="сообщение «как человек» не попало в обработку", exc=exc)

    async def _take_copy(self, acc: Account, task: _Task, buffer: int, copy: int, cfg: Any) -> None:
        """The reaction "taken" of the account on the copy in bufferbox (D-OBX-10), once. A failure does not stop
        the forward: the reaction is a mark for people, the copy is deleted anyway."""
        try:
            await acc.limiter.call(_BUDGET.get(task.kind, NOTIFY), "react", lambda: asyncio.wait_for(
                acc.client.send_reaction(buffer, copy, cfg.bufferbox_reaction), cfg.confirm_timeout_s))
            result, code = "reacted", None
        except FloodWait:
            raise  # the caller pauses the task as for any FloodWait
        except TelegramError as exc:
            result, code = "error", exc.code
        except (OSError, TimeoutError) as exc:
            result, code = "error", f"NETWORK:{type(exc).__name__}"
        cfg_af = self._store.current.config.outbox.antiflood.get(acc.kind)
        self.antiflood.wrote(cfg_af, acc.account_id, buffer, factor=self.fuse.factor(acc.account_id))
        await self._write("UPDATE outbound_tasks SET relay_reacted = true WHERE id = $1", task.id,
                          attempt=(task.id, acc.account_id, result, code))
        if code is not None:
            log.warning("outbox: reaction on the copy %s in bufferbox %s by %s failed: %s", copy, buffer,
                        acc.account_id, code)

    @staticmethod
    def _chain_next(task: _Task, chain: Any, account: int, msg_id: int | None) -> list[OutboundDraft]:
        """The next step of a chain (D-CB-2), bound to the account that delivered this one."""
        steps = json.loads(chain) if isinstance(chain, str) else chain
        if not steps:
            return []
        if msg_id is None:
            # Delivered by an earlier attempt (RANDOM_ID_DUPLICATE): the number is unknown, an answer to it
            # can not be made; the chain ends here, its owner sees the next step never came.
            log.warning("outbox: task %s delivered without a message number, its chain of %s step(s) ends",
                        task.id, len(steps))
            return []
        return [next_step(steps, task.chat_id, account, msg_id)]

    async def _edit(self, acc: Account, task: _Task, row: Any, attempts: int, cfg: Any) -> None:
        """Action "edit" (D-CB-2): a new text of an own message. MESSAGE_NOT_MODIFIED: the text is already there."""
        account, client, chat_id = acc.account_id, acc.client, task.chat_id
        msg_id, text = int(row["target_msg_id"]), row["text"]
        entities = _entities(row["entities"])
        raw_markup = row["markup"]  # buttons of a bot (D-BOT-8): the new ones; none - the old ones are removed
        markup = (json.loads(raw_markup) if isinstance(raw_markup, str) else raw_markup) if raw_markup else None
        self._own.register(chat_id, text)
        try:
            await acc.limiter.call(_BUDGET.get(task.kind, NOTIFY), "edit", lambda: asyncio.wait_for(
                client.edit_message(chat_id, msg_id, text, entities=entities, markup=markup), cfg.confirm_timeout_s))
        except FloodWait as exc:
            await self._write(_ATTEMPT, task.id, account, "flood_wait", exc.args[0])
            self._release(task)
            return
        except TelegramError as exc:
            if task.may_resend and exc.code in _EDIT_GONE:
                # The message is gone (deleted, not ours any more): its text goes as a new message (D-FC-3).
                await self._write(_ATTEMPT, task.id, account, "error", exc.code)
                task.resend, task.gone = True, True
                self._release(task)
                return
            if exc.code != "MESSAGE_NOT_MODIFIED":
                await self._on_error(acc, task, exc.code, attempts, cfg.max_attempts, cfg.retry_base_s)
                return
        except (OSError, TimeoutError) as exc:
            await self._retry(task, account, f"NETWORK:{type(exc).__name__}", attempts, cfg.max_attempts,
                              cfg.retry_base_s)
            return
        self._paced(acc, task)
        follow = []
        if row["delete_after_s"] is not None:
            follow.append(OutboundDraft(chat_id=chat_id, text="", rule="delete", kind=task.kind, action="delete",
                                        target_msg_id=msg_id, not_before_s=float(row["delete_after_s"]),
                                        prefer_account=account))
        await self._finish(task, "delivered", Status.DELIVERED, None, msg_id,
                           attempt=(task.id, account, "edited", None), follow=follow)
        self.delivered += 1

    async def _resend(self, acc: Account, task: _Task, row: Any, attempts: int, cfg: Any) -> None:
        """An edit resent (D-FC-3): the text as a new message of this account, then the old message is deleted
        (its sender first). The task ends with the new message number and this account."""
        account, client, chat_id = acc.account_id, acc.client, task.chat_id
        text, entities = row["text"], _entities(row["entities"])
        self._own.register(chat_id, text)
        try:
            msg_id: int | None = await acc.limiter.call(
                _BUDGET.get(task.kind, NOTIFY), "send", lambda: asyncio.wait_for(client.send_message(
                    chat_id, text, random_id=row["random_id"], entities=entities), cfg.confirm_timeout_s))
            result = "resent"
        except RandomIdDuplicate:
            msg_id, result = None, "duplicate"
        except FloodWait as exc:
            await self._write(_ATTEMPT, task.id, account, "flood_wait", exc.args[0])
            task.pinned = None
            self._release(task)
            return
        except TelegramError as exc:
            await self._on_error(acc, task, exc.code, attempts, cfg.max_attempts, cfg.retry_base_s)
            return
        except (OSError, TimeoutError) as exc:
            task.pinned = account  # the outcome is unknown: only this account may repeat the send
            await self._retry(task, account, f"NETWORK:{type(exc).__name__}", attempts, cfg.max_attempts,
                              cfg.retry_base_s)
            return
        self._paced(acc, task)
        if msg_id is not None:
            self._own.delivered(chat_id, msg_id)
        log.info("outbox: edit %s of message %s in %s resent by account %s as %s", task.id, row["target_msg_id"],
                 chat_id, account, msg_id)
        follow = []
        if row["pin_after_send"] and msg_id is not None:  # the old message was pinned: so is the new one (D-FC-6)
            follow.append(OutboundDraft(chat_id=chat_id, text="", rule="pin", kind=task.kind, via_account=account,
                                        action="pin", pin_msg_id=msg_id))
        if not task.gone and row["target_msg_id"] is not None:
            follow.append(OutboundDraft(chat_id=chat_id, text="", rule="delete", kind=task.kind, action="delete",
                                        target_msg_id=int(row["target_msg_id"]),
                                        prefer_account=task.dialog_account_id))
        await self._finish(task, "delivered", Status.DELIVERED, None, msg_id,
                           attempt=(task.id, account, result, None), follow=follow)
        self.delivered += 1

    async def _pin(self, acc: Account, task: _Task, msg_id: int, attempts: int, cfg: Any,
                   emoji: str | None = None, invite: bool = False, read: bool = False,
                   click: str | None = None) -> None:
        """Action "pin": silently, for both sides of a private dialog (D-OBX-5).
        With `emoji` - action "react" (D-OBX-9): the reaction on the message; done the same way.
        With `invite` - action "invite" (D-OBX-11): `msg_id` is the user added to the group; a member already is
        done too."""
        account, client, chat_id = acc.account_id, acc.client, task.chat_id
        method = "click" if click else "read" if read else "invite" if invite else "react" if emoji else "pin"

        keep: tuple[str, ...] = ()
        if emoji and emoji != CLEAR_REACTION:
            keep = tuple(e for e in (task.reacted or {}).get(account, ()) if e != emoji)  # added, not replaced

        def call() -> Any:
            if click:
                return client.press_button(chat_id, msg_id, click)
            if read:
                return client.read_history(chat_id, msg_id)
            if invite:
                return client.add_member(chat_id, msg_id)
            if emoji:
                return client.send_reaction(chat_id, msg_id, emoji, keep)
            return client.pin_message(chat_id, msg_id)
        try:
            await acc.limiter.call(_BUDGET.get(task.kind, NOTIFY), method, lambda: asyncio.wait_for(
                call(), cfg.confirm_timeout_s))
        except FloodWait as exc:
            await self._write(_ATTEMPT, task.id, account, "flood_wait", exc.args[0])
            self._release(task)
            return
        except TelegramError as exc:
            # Nothing to take back (D-CK-18): the account had no reaction there - done, not retried.
            if not (invite and exc.code == "USER_ALREADY_PARTICIPANT") and not (
                    emoji == CLEAR_REACTION and exc.code in ("REACTION_EMPTY", "MESSAGE_NOT_MODIFIED")):
                await self._on_error(acc, task, exc.code, attempts, cfg.max_attempts, cfg.retry_base_s)
                return
        except (OSError, TimeoutError) as exc:
            await self._retry(task, account, f"NETWORK:{type(exc).__name__}", attempts, cfg.max_attempts,
                              cfg.retry_base_s)
            return
        self._paced(acc, task)
        await self._finish(task, "delivered", Status.DELIVERED, None, msg_id,
                           attempt=(task.id, account, "read" if read else "invited" if invite
                                    else "reacted" if emoji else "pinned", None))
        self.delivered += 1
        if emoji and chat_id < 0:
            check = asyncio.create_task(self._check_reaction(task.id, chat_id, msg_id, account, emoji, keep))
            self._checks.add(check)
            check.add_done_callback(self._checks.discard)

    async def _join(self, acc: Account, task: _Task, ref: str, attempts: int, cfg: Any) -> None:
        """Action "join" (D-OBX-25): `ref` - an invite link or a @username. A repeat after a lost answer or a restart
        finds the account in the chat already: done. `ref` goes nowhere but to Telegram."""
        account = acc.account_id
        try:
            chat: int = await acc.limiter.call(_BUDGET.get(task.kind, NOTIFY), "join", lambda: asyncio.wait_for(
                acc.client.join(ref), cfg.confirm_timeout_s))
        except FloodWait as exc:
            await self._write(_ATTEMPT, task.id, account, "flood_wait", exc.args[0])
            self._release(task)
            return
        except TelegramError as exc:
            attempt = (task.id, account, "error", exc.code)
            if exc.code in _JOIN_FINAL:
                await self._finish(task, "sending", Status.NOT_DELIVERED, exc.code, attempt=attempt)
                self.failed += 1
            elif self._pool.apply_error(acc, exc.code):  # restricted or lost: the task waits for the account
                await self._write(_ATTEMPT, *attempt)
                self._release(task)
            else:
                await self._retry(task, account, exc.code, attempts, cfg.max_attempts, cfg.retry_base_s)
            return
        except (OSError, TimeoutError) as exc:
            await self._retry(task, account, f"NETWORK:{type(exc).__name__}", attempts, cfg.max_attempts,
                              cfg.retry_base_s)
            return
        crashpoints.hit("output_after_send")
        self._paced(acc, task)
        self._pool.membership.set(chat, account)  # at once, as the update «joined» does
        await self._finish(task, "delivered", Status.DELIVERED, None, attempt=(task.id, account, "joined", None),
                           result_chat=chat)
        self.delivered += 1

    async def _check_reaction(self, task_id: int, chat_id: int, msg_id: int, account: int, emoji: str,
                              keep: tuple[str, ...]) -> None:
        """A reaction task is final after a read of the message (D-OBX-17): any account of the chat reads it (the
        least read), its own reactions only the account itself (a basic group numbers per account, a taking back
        is seen only in the own list). Done - the reaction book learns the own reactions. Not seen (D-OBX-19): the
        account itself reads again later; still not - it puts the reaction once more; still not - the journal."""
        cfg = self._store.current.config.outbox
        what: str | None = None
        try:
            await asyncio.sleep(cfg.react_check_after_s)
            what = await self._reaction_missing(chat_id, msg_id, account, emoji, keep)
            if what is not None:
                await asyncio.sleep(cfg.react_recheck_after_s)
                what = await self._reaction_missing(chat_id, msg_id, account, emoji, keep, own_only=True)
            if what is not None and what != NO_MESSAGE:
                if await self._db.pool.fetchval(
                        "SELECT 1 FROM outbound_tasks WHERE id > $1 AND action = 'react' AND chat_id = $2 "
                        "AND target_msg_id = $3 LIMIT 1", task_id, chat_id, msg_id):
                    return  # a newer reaction of the message was asked for: this one is out of date
                acc = self._pool.accounts.get(account)
                if acc is None or self._pool.state(account) is not AccountState.ACTIVE:
                    self._reaction_failed(task_id, chat_id, msg_id, account, emoji, what)
                    return
                log.info("outbox: reaction %s of task %s on %s/%s is put again: %s", emoji, task_id, chat_id, msg_id,
                         what)
                await acc.limiter.call(NOTIFY, "react", partial(acc.client.send_reaction, chat_id, msg_id, emoji, keep))
                await asyncio.sleep(cfg.react_check_after_s)
                what = await self._reaction_missing(chat_id, msg_id, account, emoji, keep, own_only=True)
            if what is not None:
                self._reaction_failed(task_id, chat_id, msg_id, account, emoji, what)
        except Exception as exc:
            log.warning("outbox: the check of the reaction of task %s failed: %r", task_id, exc)
            if what is not None:  # seen missing before the error
                self._reaction_failed(task_id, chat_id, msg_id, account, emoji, what)

    async def _reaction_missing(self, chat_id: int, msg_id: int, account: int, emoji: str, keep: tuple[str, ...],
                                own_only: bool = False) -> str | None:
        """What is not as asked on the message now; None: all is there. `own_only`: read by the account itself."""
        pool = self._pool
        reader = account
        if not own_only and emoji != CLEAR_REACTION and str(chat_id).startswith("-100"):
            members = [a for a in pool.membership.members(chat_id) if pool.state(a) is AccountState.ACTIVE]
            reader = self.pick_reader(members, None) or account
        acc = pool.accounts.get(reader)
        if acc is None:
            return None
        events = await acc.limiter.call(READ, "getMessages", partial(acc.client.get_messages, chat_id, [msg_id]))
        if not events:
            return NO_MESSAGE
        ev = events[0]
        counts = tuple(ev.emoji or ())
        have = dict(counts)
        own: tuple[str, ...] | None
        if reader == account:
            own = tuple(ev.my_reactions or ())
            missing = list(own) if emoji == CLEAR_REACTION else [e for e in (*keep, emoji) if e not in own]
        else:
            missing = [e for e in (*keep, emoji) if have.get(e, 0) <= 0]
            own = tuple(dict.fromkeys((*keep, emoji))) if not missing else None
        if own is not None and self.reaction_book is not None:
            await self.reaction_book.done(chat_id, msg_id, account, own, counts)
        if not missing:
            return None
        return ("осталась " if emoji == CLEAR_REACTION else "нет ") + " ".join(missing)

    def _reaction_failed(self, task_id: int, chat_id: int, msg_id: int, account: int, emoji: str, what: str) -> None:
        """Not as asked: into the journal `errors` (D-ERR-1, counted by the daily report), no card of its own."""
        log.warning("outbox: reaction %s of task %s by %s on %s/%s not as asked: %s", emoji, task_id, account, chat_id,
                    msg_id, what)
        if self.on_error is not None:
            self.on_error("outbox_reaction", "outbox", account_id=account, chat_id=chat_id, msg_id=msg_id,
                          task_id=task_id,
                          details=f"реакция {'снять все' if emoji == CLEAR_REACTION else emoji}: {what}")

    async def _delete(self, acc: Account, task: _Task, msg_id: int, attempts: int, cfg: Any) -> None:
        """Action "delete" (D-OBX-8). Telegram refused, or deleted nothing: the next account of the chat tries."""
        account, client, chat_id = acc.account_id, acc.client, task.chat_id
        try:
            deleted = await acc.limiter.call(_BUDGET.get(task.kind, NOTIFY), "delete", lambda: asyncio.wait_for(
                client.delete_messages(chat_id, [msg_id]), cfg.confirm_timeout_s))
        except FloodWait as exc:
            await self._write(_ATTEMPT, task.id, account, "flood_wait", exc.args[0])
            self._release(task)
            return
        except TelegramError as exc:
            deleted, code = 0, exc.code
        except (OSError, TimeoutError) as exc:
            await self._retry(task, account, f"NETWORK:{type(exc).__name__}", attempts, cfg.max_attempts,
                              cfg.retry_base_s)
            return
        else:
            code = "NOT_DELETED"
        self._paced(acc, task)
        if deleted:
            await self._finish(task, "delivered", Status.DELIVERED, None, msg_id,
                               attempt=(task.id, account, "deleted", None))
            self.delivered += 1
            return
        if code == "NOT_DELETED" and await self._gone(acc, task, msg_id):
            # Nothing to delete: somebody (another task, a person) did it before (D-OBX-20).
            await self._finish(task, "delivered", Status.DELIVERED, None, msg_id,
                               attempt=(task.id, account, "already_gone", None))
            self.delivered += 1
            return
        # This account cannot delete it (not the sender, no admin right): another one tries.
        log.info("outbox: account %s could not delete message %s in %s: %s", account, msg_id, chat_id, code)
        await self._write(_ATTEMPT, task.id, account, "not_deleted", code)
        task.tried.add(account)
        self._release(task)

    async def _gone(self, acc: Account, task: _Task, msg_id: int) -> bool:
        """The message is not in the chat any more: read by the account itself. Only where the number is surely its
        own: a supergroup, or the account the number was given for; a bot does not see every message."""
        mine = acc.account_id in (task.prefer, task.dialog_account_id)
        if acc.kind == "bot" or not (str(task.chat_id).startswith("-100") or mine):
            return False
        try:
            return not await acc.limiter.call(READ, "getMessages", partial(
                acc.client.get_messages, task.chat_id, [msg_id]))
        except (FloodWait, TelegramError, OSError, TimeoutError) as exc:
            log.info("outbox: message %s in %s could not be read: %r", msg_id, task.chat_id, exc)
            return False

    async def _on_error(self, acc: Account, task: _Task, code: str, attempts: int, max_attempts: int,
                        retry_base_s: float) -> None:
        account = acc.account_id
        attempt = (task.id, account, "error", code)
        task.pinned = None  # Telegram answered: the message was not delivered by this attempt
        # FT-10.5: the pool learns first. CHAT_ADMIN_REQUIRED of a pin / delete / invite is a missing admin right, not a
        # ban on writing: the account stays a sender of the chat (D-OBX-18).
        admin_only = code == "CHAT_ADMIN_REQUIRED" and task.action not in ("send", "edit", "forward")
        changed = self._pool.apply_error(acc, code, None if admin_only else task.chat_id)
        if code in BLOCKED:
            await self._finish(task, "sending", Status.NOT_DELIVERED, Reason.USER_IS_BLOCKED, attempt=attempt)
        elif code in WRITE_FORBIDDEN and (task.chat_id > 0 or not self._senders(task.chat_id)):
            await self._finish(task, "sending", Status.NOT_DELIVERED, Reason.CHAT_WRITE_FORBIDDEN, attempt=attempt)
        elif code in CHAT_GONE and task.chat_id > 0:
            await self._finish(task, "sending", Status.NOT_DELIVERED, Reason.CHAT_DELETED, attempt=attempt)
        elif changed:
            # The account dropped out (restricted, lost, kicked, read-only): another account takes
            # the task, or it waits with a reason code (FT-9.5, FT-11.8).
            await self._write(_ATTEMPT, *attempt)
            self._release(task)
            return
        else:
            await self._retry(task, account, code, attempts, max_attempts, retry_base_s)
            return
        self.failed += 1

    async def _retry(self, task: _Task, account: int, code: str, attempts: int, max_attempts: int,
                     retry_base_s: float) -> None:
        attempt = (task.id, account, "error", code)
        if attempts >= max_attempts:
            # An unknown Telegram code is stored as is to extend the dictionary later (FT-11.5).
            await self._finish(task, "sending", Status.NOT_DELIVERED, code, attempt=attempt)
            self.failed += 1
            return
        delay = retry_base_s * 2 ** (attempts - 1)
        await self._write(_ATTEMPT, *attempt)
        task.wait_reason = None
        await self._park(task, code, time.time() + delay, retry=True)

    # ---- internal errors (TZ-09, D-OBX-15) --------------------------------------------------------------------
    async def _internal_safe(self, task_id: int, exc: Exception, *, routing: bool) -> None:
        try:
            await self._internal(task_id, exc, routing=routing)
        except asyncio.CancelledError:
            raise
        except Exception as again:
            if is_connection_error(again):
                self._db.mark_down(again)
                await self._db.wait_available()
            else:
                log.exception("output: the internal error of task %s could not be handled", task_id)
            loop = asyncio.get_running_loop()
            loop.call_later(self._store.current.config.outbox.retry_base_s, self.enqueue, [task_id])

    async def _internal(self, task_id: int, exc: Exception, *, routing: bool) -> None:
        """Our own error while routing / sending a task: an attempt within `max_attempts` with a growing pause. A
        send / edit is simplified once; nothing to simplify, the simplified one failed or no attempts left - the end
        `not_delivered / INTERNAL_ERROR` and `outbox.failed` to the owner module."""
        cfg = self._store.current.config.outbox
        code = OBX_internal.code(exc)
        task = self._tasks.get(task_id)
        counted = task is not None and task.counted and not routing
        if task is not None:
            task.counted = False
        attempts = task.attempts if counted and task is not None else await self._write(
            "UPDATE outbound_tasks SET attempts = attempts + 1 WHERE id = $1 AND finished_at IS NULL "
            "RETURNING attempts", task_id)
        if attempts is None:
            if task is not None:
                self._forget(task)
            return
        attempts = int(attempts)
        row = await self._db.pool.fetchrow(
            "SELECT module, chat_id, action, text, entities, markup, media_chat_id, file_name, file_path, reply_to, "
            "pin_after_send, chain, simplified, account_id FROM outbound_tasks WHERE id = $1", task_id)
        if row is None:
            return
        where = "маршрутизация" if routing else "отправка"
        if self.on_error is not None:
            self.on_error("outbox_internal", "outbox", exc=exc, module=row["module"], chat_id=row["chat_id"],
                          task_id=task_id, details=f"попытка {attempts} из {cfg.max_attempts}, {where}, "
                                                   f"действие {row['action']}")
        final = attempts >= cfg.max_attempts
        if not final and not routing:
            if row["simplified"] or not OBX_internal.can_simplify(row["action"], row):
                final = True  # nothing to simplify, or the simplified attempt failed too
            else:
                await self._write("UPDATE outbound_tasks SET simplified = true WHERE id = $1", task_id)
        account = row["account_id"]
        if task is None:
            task = _Task(task_id, 5, int(row["chat_id"]), None, None, action=row["action"])
            self._tasks[task_id] = task
        if final:
            await self._finish(task, None, Status.NOT_DELIVERED, OBX_internal.INTERNAL_ERROR,
                               attempt=(task_id, account, "error", code), failed_protocol=True)
            self.failed += 1
            return
        await self._write(_ATTEMPT, task_id, account, "error", code)
        task.wait_reason = None
        await self._park(task, code, time.time() + OBX_internal.pause(cfg.retry_base_s, attempts), retry=True)
