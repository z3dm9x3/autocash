"""Gateway: receives push updates of pool accounts and turns them into buffered records.

No Telegram API calls happen on this path (A-8): only the update itself and config are used.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from autocash.core.buffer.sqlite_buffer import SqliteBuffer
from autocash.core.config.loader import ConfigStore, Runtime
from autocash.core.directory import COMMAND_ROLE
from autocash.core.extractor.extractor import Extraction, extract
from autocash.core.extractor.normalize import clean_markup, text_hash
from autocash.core.telegram.api import RawEvent

log = logging.getLogger(__name__)

SHARED_ID_KINDS = ("supergroup", "channel")


class OwnMessages:
    """Texts recently sent through Output: lets the Gateway tell origin=system from human."""

    def __init__(self, ttl_s: float = 120.0) -> None:
        self._ttl = ttl_s
        self._sent: dict[tuple[int, str], float] = {}
        self._delivered: OrderedDict[tuple[int, int], None] = OrderedDict()

    def register(self, chat_id: int, text: str) -> None:
        """Called right before a send: the push update may come before the answer to the send."""
        now = time.monotonic()
        if len(self._sent) > 2000:
            self._sent = {k: t for k, t in self._sent.items() if now - t < self._ttl}
        self._sent[(chat_id, text_hash(clean_markup(text)[0]))] = now

    def typed(self, chat_id: int, text: str) -> None:
        """Called right before a send «as a person» (D-OBX-23): the same text sent by Autocash itself a moment ago
        must not make this one `system`."""
        self._sent.pop((chat_id, text_hash(clean_markup(text)[0])), None)

    def delivered(self, chat_id: int, msg_id: int) -> None:
        """Called with the id of a delivered message. Exact only where ids are shared by all
        accounts (supergroups, channels): there it also marks later edits of our message."""
        if chat_id <= -1_000_000_000_000:
            self._delivered[(chat_id, msg_id)] = None
            if len(self._delivered) > 20_000:
                self._delivered.popitem(last=False)

    def is_own(self, chat_id: int, hash_: str, msg_id: int | None = None) -> bool:
        if msg_id is not None and (chat_id, msg_id) in self._delivered:
            return True
        ts = self._sent.get((chat_id, hash_))
        return ts is not None and time.monotonic() - ts < self._ttl


class Gateway:
    def __init__(
        self,
        store: ConfigStore,
        buffer: SqliteBuffer,
        own: OwnMessages,
        notify_logs: Callable[[str], None],
    ) -> None:
        self._store = store
        self._buffer = buffer
        self._own = own
        self._notify_logs = notify_logs
        self.pool_user_ids: set[int] = set()
        self.presence: dict[int, dict[str, Any]] = {}
        self._announced: set[int] = set()
        self._last_hash: OrderedDict[tuple[int, int, int], tuple[str, int]] = OrderedDict()
        self.accepted = 0
        self.on_command: Callable[[dict[str, Any]], None] | None = None
        # Commands accepted from groups that are not read (policy presence/meta), e.g. /rm ? (D-RM-4).
        self.any_chat_commands: set[str] = set()
        self.all_commands: set[str] = set()  # every command of every module: taken in a group with the role `command`
        # Commands accepted in the group `logs`; nothing else of it is read (FT-2.4, D-ORDERS-6).
        self.logs_chat_commands: set[str] = set()
        # Replies of people in the group `logs` (an answer to a message of a module, e.g. a bank alias, D-ORDERS-13):
        # taken when a module asks for them (Module.logs_chat_replies); they come to it untyped ("unknown").
        self.logs_chat_replies = False
        # Express hooks (D-QK-1): called synchronously with every live new message BEFORE it is buffered;
        # (event, origin, received). A hook must not block: it starts its own task when it acts.
        self.express_hooks: list[Callable[[RawEvent, str, float], None]] = []
        # Draft hooks (D-QK2-1): every change of a cloud draft of a private dialog, (event, received);
        # a draft is never stored and goes nowhere else. Same rule: no blocking.
        self.draft_hooks: list[Callable[[RawEvent, float], None]] = []
        # Reaction hooks (D-FC-2): every change of the reactions of a group message, (event, received); it is
        # never stored and goes nowhere else. Same rule: no blocking.
        self.reaction_hooks: list[Callable[[RawEvent, float], None]] = []
        # Delete hooks (D-FC-10): every deletion of a message, (event, received), before the policy check - a module
        # sees deletions of groups that are not read; the delete record is stored as before. Same rule: no blocking.
        self.delete_hooks: list[Callable[[RawEvent, float], None]] = []
        # Callback hooks (D-BOT-2): every press of a button under a message of a bot account, (event, received); it
        # is never stored and goes nowhere else. Same rule: no blocking.
        self.callback_hooks: list[Callable[[RawEvent, float], None]] = []
        self.duplicates = 0
        self.rejected = 0
        self.ignored = 0

    def _remember(self, key: tuple[int, int, int], value: tuple[str, int]) -> None:
        self._last_hash[key] = value
        self._last_hash.move_to_end(key)
        if len(self._last_hash) > 50_000:
            self._last_hash.popitem(last=False)

    def _touch(self, ev: RawEvent, policy: str, known: bool, approx: bool) -> None:
        assert ev.chat_id is not None
        self.presence[ev.chat_id] = {
            "kind": ev.chat_kind, "title": ev.chat_title, "policy": policy, "known": known,
            "dedup_approx": approx, "last_seen": time.time(), "dirty": True,
        }

    async def on_event(self, ev: RawEvent) -> None:
        """Entry point for every update. Must not await before the record is enqueued."""
        received = time.time()
        if self.express_hooks and ev.kind == "new" and ev.source == "live" and ev.chat_id is not None:
            self._express(ev, received)
        if ev.kind == "reaction":
            for hook in self.reaction_hooks:
                try:
                    hook(ev, received)
                except Exception:
                    log.exception("reaction hook failed (chat %s, message %s)", ev.chat_id, ev.msg_id)
            return
        if ev.kind == "callback":
            for hook in self.callback_hooks:
                try:
                    hook(ev, received)
                except Exception:
                    log.exception("callback hook failed (chat %s, message %s)", ev.chat_id, ev.msg_id)
            return
        if ev.kind == "draft":
            for hook in self.draft_hooks:
                try:
                    hook(ev, received)
                except Exception:
                    log.exception("draft hook failed (chat %s)", ev.chat_id)
            return
        rt = self._store.current
        trace_id = str(uuid.uuid4())

        if ev.kind in ("joined", "left"):
            return  # membership events are handled by the pool
        if ev.kind == "delete":
            for hook in self.delete_hooks:
                try:
                    hook(ev, received)
                except Exception:
                    log.exception("delete hook failed (chat %s, message %s)", ev.chat_id, ev.msg_id)
            scope = 0 if ev.chat_id is not None and ev.chat_kind in SHARED_ID_KINDS else ev.account_id
            if ev.chat_id is not None and rt.source(ev.chat_id).policy in ("ignore", "presence"):
                return
            rec: dict[str, Any] = {
                "kind": "delete", "ukey": f"d:{scope}:{ev.chat_id or 0}:{ev.msg_id}", "trace_id": trace_id,
                "scope_id": scope, "chat_id": ev.chat_id or 0, "msg_id": ev.msg_id, "account_id": ev.account_id,
                "received_at": received, "extracted_at": received, "config_version": rt.version,
                "src_priority": rt.source(ev.chat_id).cfg.priority if ev.chat_id is not None else 5,
            }
            await self._store_record(rec)
            return

        if ev.chat_id is None or ev.date is None:
            return
        src = rt.source(ev.chat_id)
        exact = ev.chat_kind in SHARED_ID_KINDS
        if src.policy == "ignore":
            command = self._logs_chat_command(ev, rt)
            if command is None:
                self.ignored += 1
                return
        else:
            self._touch(ev, src.policy, src.known, approx=ev.chat_kind == "group")
            if not src.known and ev.chat_id not in self._announced:
                # Only the monitor log: an account sits in hundreds of groups without a role ("other"), and
                # a notice per group to `logs` after every start would flood it (AGENTS.md, rule 9; D-RM-15).
                self._announced.add(ev.chat_id)
                log.info("chat without a role: %s (%s), intake policy: %s", ev.chat_title or "", ev.chat_id,
                         src.policy)
            command = self._any_chat_command(ev, src.policy, rt)
        if src.policy == "presence" and command is None:
            return

        scope = 0 if exact else ev.account_id
        version = 0 if ev.kind == "new" else int((ev.edit_date or ev.date).timestamp())
        own_sender = ev.sender_id is not None and ev.sender_id in self.pool_user_ids
        # A command from a group that is not read is stored and processed as one message of a read group.
        policy = "full" if command is not None else src.policy
        full = policy == "full"
        text, hash_, features, is_command = "", "", [], False
        manifest_version = None
        if full:
            ex = command or extract(ev.text, rt.manifest)
            text, hash_, features = ex.text, ex.text_hash, ex.features
            manifest_version = rt.manifest.version
            key = (scope, ev.chat_id, ev.msg_id)
            last = self._last_hash.get(key)
            if ev.kind == "edit" and last is not None and last[0] == hash_ and last[1] != version:
                return  # a later edit that did not change the text: no new version (FT-5.2)
            # The same version arriving on another pool account passes: it gets a "seen" mark (FT-2.2).
            self._remember(key, (hash_, version))
            is_command = ex.command is not None and not ev.anonymous
        extracted = time.time()
        origin = "external"
        if own_sender:
            origin = "system" if self._own.is_own(ev.chat_id, hash_, ev.msg_id) else "human"
        date_ts = ev.date.timestamp()
        if exact or ev.chat_kind == "private":
            dedup_key, dedup_exact = f"{ev.chat_id}:{ev.msg_id}", True
        else:
            dedup_key, dedup_exact = f"{ev.sender_id}:{int(date_ts)}:{version}:{hash_[:16]}", False
        rec = {
            "kind": "message", "ukey": f"m:{ev.account_id}:{ev.chat_id}:{ev.msg_id}:{version}",
            "trace_id": trace_id, "scope_id": scope, "chat_id": ev.chat_id, "msg_id": ev.msg_id,
            "version": version, "msg_date": date_ts, "account_id": ev.account_id, "event": ev.kind,
            "source": ev.source, "policy": policy, "origin": origin, "sender_id": ev.sender_id,
            "sender_role": rt.sender_role(src, ev.sender_id, ev.anonymous, bot=ev.sender_bot),
            "can_command": not ev.anonymous,
            "source_roles": sorted(src.roles), "src_priority": src.cfg.priority,
            "edit_date": ev.edit_date.timestamp() if ev.edit_date else None, "received_at": received,
            "extracted_at": extracted, "reply_to": ev.reply_to, "media_type": ev.media_type,
            "media_ref": ev.media_ref, "file_name": ev.file_name, "forwarded": ev.forwarded,
            "text": text if full else None, "text_hash": hash_ if full else None,
            "features": features if full else None, "is_command": is_command,
            "manifest_version": manifest_version, "config_version": rt.version,
            "dedup_key": dedup_key, "dedup_exact": dedup_exact,
        }
        await self._store_record(rec)

    def _express(self, ev: RawEvent, received: float) -> None:
        """The express lane (D-QK-1): no await, nothing but the update itself and memory."""
        assert ev.chat_id is not None
        origin = "external"
        if ev.sender_id is not None and ev.sender_id in self.pool_user_ids:
            own = self._own.is_own(ev.chat_id, text_hash(clean_markup(ev.text)[0]), ev.msg_id)
            origin = "system" if own else "human"
        for hook in self.express_hooks:
            try:
                hook(ev, origin, received)
            except Exception:
                log.exception("express hook failed (chat %s, message %s)", ev.chat_id, ev.msg_id)

    def _logs_chat_command(self, ev: RawEvent, rt: Runtime) -> Extraction | None:
        """A command of `logs_chat_commands` written in the group logs by a person (not a pool account), or - when a
        module asks for them - a reply of a person to a message there."""
        if (not (self.logs_chat_commands or self.logs_chat_replies) or ev.chat_id != rt.config.service_chats.logs
                or ev.kind != "new" or ev.anonymous or ev.sender_id in self.pool_user_ids):
            return None
        if not (ev.text or "").lstrip().startswith("/"):
            if self.logs_chat_replies and ev.reply_to is not None and (ev.text or "").strip():
                return extract(ev.text, rt.manifest)
            return None
        ex = extract(ev.text, rt.manifest)
        return ex if ex.command is not None and ex.command["name"] in self.logs_chat_commands else None

    def _any_chat_command(self, ev: RawEvent, policy: str, rt: Runtime) -> Extraction | None:
        if policy not in ("presence", "meta") or not self.any_chat_commands or ev.kind != "new" or ev.anonymous:
            return None
        if not (ev.text or "").lstrip().startswith("/"):
            return None
        ex = extract(ev.text, rt.manifest)
        in_command_group = ev.chat_id is not None and rt.group_role(ev.chat_id) == COMMAND_ROLE
        allowed = self.all_commands if in_command_group else self.any_chat_commands
        return ex if ex.command is not None and ex.command["name"] in allowed else None

    async def _store_record(self, rec: dict[str, Any]) -> None:
        result = await self._buffer.append(rec)
        if result > 0:
            self.accepted += 1
            if rec.get("is_command") and rec.get("event") == "new" and self.on_command is not None:
                self.on_command(rec)  # the emergency channel answers it if PostgreSQL is down (NFT-18)
        elif result == 0:
            self.duplicates += 1  # the same update came again (push and getChannelDifference)
        else:
            self.rejected += 1
