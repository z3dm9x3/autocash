"""FC - Focus: tags of pool accounts in groups -> a notice and a board in the group with the role focus (FC_readme.md).

  * a tag (D-FC-1): a message of a group with the role dop, ww, polygon or sup (`groups`, D-FC-10) that a human
    (not a bot, not an account of the pool) wrote and that tags an account of the pool (@username or a mention by
    name) is a request. Every account of the pool sees it; the request is one (a unique key in PostgreSQL), so is
    its notice (a dedup key of the Outbox task);
  * the notice «Нужна помощь <роли> в <группа>!» goes to the group focus at once; the group name links to the tag;
  * a reaction on the tagged message answers the request (D-FC-2): Telegram's own updates of reactions, seen by
    any account of the pool - no polling. A reply of a human (not the author) to the tagged message answers it the
    same way; a tagged message deleted closes its request ✅ (the hook `delete_path`); a request not answered by the
    end of its shift is missed 💀 (D-FC-10). The notice is deleted, the board is edited;
  * the counted time (D-FC-5) runs 11:05-23:55 MSK only; the mark is by counted minutes, a reaction outside the
    window is 🔵 «<1 мин»; /fc close [N] closes requests by hand (🤖). 🔵 🤖 💀 (missed) ✅ are not in the median;
  * the board (D-FC-6): at the start of the shift (11:00 MSK) and every 4 hours a new one with every request of the
    shift; the one before is deleted once the new one is delivered; the last one of a shift stays. It is edited when
    a request comes or is closed. Every board is pinned when it is created, a resent one is pinned again (D-FC-3,
    D-FC-6). FC never writes itself and never chooses accounts: the Outbox does (D-FC-3).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

from pydantic import BaseModel, field_validator

from autocash.core import logcard
from autocash.core.alerts import as_card
from autocash.core.commands.rights import deny
from autocash.core.directory import COMMAND_ROLE, STAFF
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.telegram.api import RawEvent
from autocash.core.trace.codes import Reason, Status
from autocash.modules.api import Context, Event, Module, Services
from autocash.modules.focus import FC_text as T

log = logging.getLogger(__name__)

NAME = "focus"
PREFIX = "FC"
COMMAND = "fc"
ROLE = "focus"  # the group role (RM migration 008_rm_focus_role.sql)
PERIODIC_S = 1.0
NOTICE_PRIORITY = 3  # a notice goes before the board edits
BOARD_PRIORITY = 6
OLD_BOARDS_DAYS = 3  # boards of shifts this old are still edited when their request is closed
HELP = ("FC: /fc close — закрыть все обращения без ответа; /fc close N — закрыть обращение N текущего списка; "
        "/fc add username — реагировать на теги юзернейма; /fc del username — не реагировать; "
        "/fc list — на что реагирует фокус; /fc off — в этой группе теги не попадают в фокус; /fc on — снова попадают")

_WATCH = re.compile(r"^\s*/fc(?:@\w+)?\s+(add|del|list)(?:\s+@?([A-Za-z][A-Za-z0-9_]{3,31}))?\s*$", re.IGNORECASE)
_MUTE = re.compile(r"^\s*/fc(?:@\w+)?\s+(on|off)\s*$", re.IGNORECASE)
_CLOSE = re.compile(r"^\s*/fc(?:@\w+)?\s+close(?:\s+#?(\d+))?\s*$", re.IGNORECASE)


class FCConfig(BaseModel):
    timezone: str = "Europe/Moscow"
    # The group roles whose tags (and replies) count (customer, 2026-12-21, D-FC-10).
    groups: list[str] = ["dop", "ww", "polygon", "sup"]
    shift: str = "11:00-23:00"  # the shift of the group focus: the boards (customer, 2026-11-27)
    counted: str = "11:05-23:55"  # the counted time of a reaction (customer, 2026-11-27)
    board_every_h: float = 4.0
    notice_text: str = "Нужна помощь {role} в {group}!"
    # The role of the person who tagged, as «помощь кому»; a user (no staff role) - no word (customer).
    roles: dict[str, str] = {"casher": "кассиру", "support": "саппорту", "manager": "манагеру",
                             "admin": "администратору", "dev": "администратору"}
    edit_every_s: float = 10.0  # at most one edit of a board this often: the latest text wins
    notice_ttl_s: float = 86400.0
    board_ttl_s: float = 4 * 3600.0
    # D-FC-9: Telegram does not push every reaction; open requests are re-read this often (0 - never), at most
    # `poll_chats` chats a pass (one getMessages each), requests not older than `poll_days`.
    poll_every_s: float = 120.0
    poll_chats: int = 5
    poll_days: int = 2

    @field_validator("shift", "counted")
    @classmethod
    def _window(cls, value: str) -> str:
        T.Window.parse(value)
        return value


class FocusModule(Module):
    name: ClassVar[str] = NAME
    subscriptions: ClassVar[list[str]] = [f"command.{COMMAND}"]
    commands: ClassVar[list[str]] = [COMMAND]
    commands_any_chat: ClassVar[list[str]] = [COMMAND]  # the group focus is not read: /fc comes this way
    config_model: ClassVar[type[BaseModel] | None] = FCConfig
    migrations: ClassVar[Path | None] = Path(__file__).parent / "FC_migrations"
    periodic_s: ClassVar[float | None] = PERIODIC_S
    express_path: ClassVar[bool] = True  # every live group message, before the buffer: tags (D-FC-1)
    reaction_path: ClassVar[bool] = True  # reactions of group messages (D-FC-2)
    delete_path: ClassVar[bool] = True  # deletions of messages of any group: a deleted tag closes ✅ (D-FC-10)

    def __init__(self) -> None:
        self._cfg: tuple[str, FCConfig] | None = None
        self._bg: set[asyncio.Task[Any]] = set()
        self._lock = asyncio.Lock()  # the periodic work and /fc close change boards and requests one at a time
        self._extra: frozenset[str] = frozenset()  # /fc add (D-FC-7): usernames besides the pool
        self._removed: frozenset[str] = frozenset()  # /fc del: pool usernames not watched
        self._muted: frozenset[int] = frozenset()  # /fc off (D-FC-8): groups whose tags are not requests
        self._loaded = False
        self._polled = 0.0  # loop time of the last poll of reactions (D-FC-9)
        self._polling = False
        self._poll_from = 0  # the chats of a pass go round when there are more than `poll_chats`

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    def cfg(self) -> FCConfig:
        rt = self.svc.runtime()
        if self._cfg is None or self._cfg[0] != rt.version:
            mod = rt.config.modules.get(NAME)
            self._cfg = (rt.version, FCConfig.model_validate(mod.config if mod is not None else {}))
        return self._cfg[1]

    def _zone(self) -> ZoneInfo:
        return ZoneInfo(self.cfg().timezone)

    def _focus(self) -> int | None:
        """The group focus: the first group with the role the pool is in (there is one, customer)."""
        rt = self.svc.runtime()
        for chat in sorted(self.svc.chats()):
            if chat < 0 and rt.group_role(chat) == ROLE:
                return chat
        return None

    def _spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    async def _outbox(self, draft: OutboundDraft) -> int | None:
        assert self.svc.outbox is not None
        return await self.svc.outbox(draft, NAME)

    # ---- tags (D-FC-1), replies (D-FC-10) -------------------------------------------------------------------------
    def express(self, event: RawEvent, origin: str, received: float) -> None:
        chat = event.chat_id
        if chat is None or chat >= 0 or event.date is None:
            return
        rt = self.svc.runtime()
        service = rt.config.service_chats
        if chat in (service.logs, service.debug) or rt.group_role(chat) == ROLE:
            return
        if rt.group_role(chat) not in self.cfg().groups or not self._human(event, origin, rt):
            return  # only groups dop / ww / polygon / sup, only a human (D-FC-10)
        if event.reply_to is not None:  # a reply answers the request of the replied message as a reaction does
            self._spawn(self._answer(event, received, kind="reply"))
        if chat in self._muted:
            return
        usernames = self.svc.usernames()
        pool = set(self.svc.chats().get(chat, ([], None))[0]) | set(usernames)
        text = event.plain if event.plain is not None else event.text
        extra, removed = self._extra, self._removed
        found = T.tagged(text, event.entities, pool, usernames, removed)
        names = T.tagged_names(text, event.entities, extra) if extra else []
        if found or names:
            self._spawn(self._request(event, found, received, names))

    def _human(self, event: RawEvent, origin: str, rt: Any) -> bool:
        """A message a human wrote himself (D-FC-10): not Autocash, not forwarded, not anonymous, not a channel, not an
        account of the pool (any of them, a member of this chat or not), not a bot - Telegram's flag, or the mark of
        Role Manager (the flag is missing in "min" updates), or a sender of `defaults.senders` (the kassa bot: its
        order card names the @username of the one who made it, D-FC-9)."""
        sender = event.sender_id
        if origin == "system" or event.forwarded or event.anonymous or sender is None or sender <= 0:
            return False
        members = self.svc.chats().get(event.chat_id, ([], None))[0] if event.chat_id is not None else []
        if sender in self.svc.accounts() or sender in self.svc.usernames() or sender in members:
            return False
        return not (event.sender_bot or sender in rt.directory.bots or sender in rt.config.defaults.senders)

    async def _request(self, ev: RawEvent, tagged: list[int], received: float, names: list[str] | None = None) -> None:
        assert ev.chat_id is not None and ev.date is not None
        cfg, zone = self.cfg(), self._zone()
        at = datetime.fromtimestamp(received, UTC)
        shared = ev.chat_kind in ("supergroup", "channel")
        ukey = f"{ev.chat_id}:{ev.msg_id}" if shared else f"{ev.chat_id}:{ev.sender_id}:{int(ev.date.timestamp())}"
        title = ev.chat_title or self.svc.chats().get(ev.chat_id, ([], None))[1] or str(ev.chat_id)
        role = self.svc.runtime().directory.user_role(ev.sender_id)
        key = "0" if shared else str(ev.account_id)
        try:
            row = await self.svc.db.pool.fetchrow(
                "INSERT INTO fc_requests (ukey, chat_id, msg_id, msg_ids, chat_title, link, author_id, author_role, "
                "tagged, seen_by, requested_at, shift_date, tagged_names) VALUES ($1, $2, $3, $4::jsonb, $5, $6, $7, "
                "$8, $9, ARRAY[$10::bigint], $11, $12, $13) ON CONFLICT (ukey) DO UPDATE SET "
                "msg_ids = fc_requests.msg_ids || EXCLUDED.msg_ids, seen_by = CASE WHEN $10 = ANY(fc_requests.seen_by) "
                "THEN fc_requests.seen_by ELSE fc_requests.seen_by || $10::bigint END "
                "RETURNING id, (xmax = 0) AS inserted",
                ukey, ev.chat_id, ev.msg_id, json.dumps({key: ev.msg_id}), title, T.message_link(ev.chat_id, ev.msg_id),
                ev.sender_id, role, tagged, ev.account_id, at,
                T.shift_of(at, T.Window.parse(cfg.shift), zone), names or [])
        except Exception:
            log.exception("FC: the request of message %s in %s is not stored", ev.msg_id, ev.chat_id)
            return
        if row["inserted"]:
            log.info("FC: request #%s - %s tagged %s in %s (%s)", row["id"], ev.sender_id, tagged, title, ev.chat_id)
            await self._journal(row["id"], None, "request",
                                f"tagged {tagged + (names or [])} by {ev.sender_id} ({role})")
            await self._notice(int(row["id"]))

    async def _notice(self, request_id: int) -> None:
        """«Нужна помощь …» for an open request without one; once (the dedup key), whoever calls."""
        focus = self._focus()
        if focus is None:
            return
        pool = self.svc.db.pool
        row = await pool.fetchrow("SELECT chat_title, link, author_role, notice_task, closed_at FROM fc_requests "
                                  "WHERE id = $1", request_id)
        if row is None or row["notice_task"] is not None or row["closed_at"] is not None:
            return
        cfg = self.cfg()
        text, entities = T.notice(cfg.notice_text, cfg.roles.get(row["author_role"] or ""), row["chat_title"],
                                  row["link"])
        task = await self._outbox(OutboundDraft(
            chat_id=focus, text=text, entities=entities or None, rule="fc.notice", priority=NOTICE_PRIORITY,
            dedup_key=f"{NAME}:notice:{request_id}"))
        if task is None:
            task = await pool.fetchval("SELECT id FROM outbound_tasks WHERE dedup_key = $1",
                                       f"{NAME}:notice:{request_id}")
        await pool.execute("UPDATE fc_requests SET notice_task = $2 WHERE id = $1 AND notice_task IS NULL",
                           request_id, task)

    # ---- reactions (D-FC-2) -------------------------------------------------------------------------------------
    def reaction(self, event: RawEvent, received: float) -> None:
        if event.chat_id is None or event.chat_id >= 0 or not event.reactions:
            return
        self._spawn(self._answer(event, received))

    async def _answer(self, ev: RawEvent, received: float, polled: bool = False, kind: str = "reaction") -> None:
        """A reaction on the tagged message (kind "reaction") or a reply to it (kind "reply": `ev` is the reply, the
        request is that of `ev.reply_to`, the author's own reply does not count) closes the request (D-FC-2,
        D-FC-10)."""
        cfg, zone = self.cfg(), self._zone()
        at = datetime.fromtimestamp(received, UTC)
        key = "0" if ev.chat_kind in ("supergroup", "channel") else str(ev.account_id)
        reply = kind == "reply"
        msg_id = ev.reply_to if reply else ev.msg_id
        if msg_id is None:
            return
        row = await self.svc.db.pool.fetchrow(
            "SELECT id, requested_at FROM fc_requests WHERE chat_id = $1 AND (msg_ids ->> $2)::bigint = $3 "
            "AND closed_at IS NULL AND ($4::bigint IS NULL OR author_id IS DISTINCT FROM $4)",
            ev.chat_id, key, msg_id, ev.sender_id if reply else None)
        if row is None:
            return
        window = T.Window.parse(cfg.counted)
        seconds = T.counted_s(row["requested_at"], at, window, zone)
        mark = T.mark_of(seconds, at, window, zone)
        done = await self.svc.db.pool.fetchval(
            "UPDATE fc_requests SET answered_at = $2, answered_by = $3, closed_at = $2, closed_kind = $6, "
            "wait_s = $4, mark = $5 WHERE id = $1 AND closed_at IS NULL RETURNING id",
            row["id"], at, ev.account_id, seconds, mark, kind)
        if done:
            log.info("FC: request #%s answered by a %s in %s s (%s)", row["id"], kind, seconds, mark)
            await self._journal(row["id"], None, "answered", f"{kind}, {seconds} s, {mark}, seen by {ev.account_id}"
                                + (" (poll)" if polled else "")
                                + (f", reply {ev.msg_id} by {ev.sender_id}" if reply else ""))
            self._spawn(self._tick())

    # ---- deleted tags (D-FC-10) ---------------------------------------------------------------------------------
    def deleted(self, event: RawEvent, received: float) -> None:
        if event.chat_id is not None and event.chat_id >= 0:
            return
        self._spawn(self._deleted(event.chat_id, event.account_id, event.msg_id))

    async def _deleted(self, chat: int | None, account: int, msg_id: int, how: str = "update") -> None:
        """The tagged message is deleted: its open request is closed ✅, out of the median. A supergroup gives its
        chat (one id for all); a basic group does not: the request whose number at that account is this one."""
        try:
            if chat is not None:
                ids = await self.svc.db.pool.fetch(
                    "UPDATE fc_requests SET closed_at = now(), closed_kind = 'deleted', mark = 'deleted', "
                    "wait_s = NULL "
                    "WHERE chat_id = $1 AND (msg_ids ->> '0')::bigint = $2 AND closed_at IS NULL RETURNING id",
                    chat, msg_id)
            else:
                ids = await self.svc.db.pool.fetch(
                    "UPDATE fc_requests SET closed_at = now(), closed_kind = 'deleted', mark = 'deleted', "
                    "wait_s = NULL "
                    "WHERE chat_id > -1000000000000 AND (msg_ids ->> $1)::bigint = $2 AND closed_at IS NULL "
                    "RETURNING id", str(account), msg_id)
        except Exception:
            log.exception("FC: the deletion of message %s in %s is not applied", msg_id, chat)
            return
        for row in ids:
            log.info("FC: request #%s closed - the tagged message is deleted (%s)", row["id"], how)
            await self._journal(row["id"], None, "deleted", f"message {msg_id} deleted ({how}, account {account})")
        if ids:
            self._spawn(self._tick())

    # ---- /fc close ----------------------------------------------------------------------------------------------
    async def handle(self, event: Event, ctx: Context) -> None:
        rec = event.record
        if event.msg_type != f"command.{COMMAND}" or rec.origin == "system":
            return
        rt = self.svc.runtime()
        if rt.directory.user_role(rec.sender_id) not in STAFF:
            deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, COMMAND)  # the chat gets nothing (D-RM-8)
            ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
            return
        mute = _MUTE.match(rec.text or "")
        if mute is not None:  # in a group of any role (D-FC-8)
            if rec.chat_id >= 0:
                _reply(ctx, f"{PREFIX}: /fc {mute.group(1).lower()} работает только в группе")
                return
            async with self._lock:
                _reply(ctx, await self._mute(rec.chat_id, mute.group(1).lower() == "off", rec.sender_id))
            return
        if rt.group_role(rec.chat_id) not in (ROLE, COMMAND_ROLE):
            _reply(ctx, f"{PREFIX}: команда /{COMMAND} работает только в группе с ролью {ROLE}")
            return
        w = _WATCH.match(rec.text or "")
        if w is not None:
            async with self._lock:
                _reply(ctx, await self._watch(w.group(1).lower(), (w.group(2) or "").lower(), rec.sender_id))
            return
        m = _CLOSE.match(rec.text or "")
        if m is None:
            _reply(ctx, HELP)
            return
        async with self._lock:
            text = await self._close(int(m.group(1)) if m.group(1) else None, rec.sender_id)
        _reply(ctx, text)
        self._spawn(self._tick())

    # ---- /fc add, /fc del, /fc list (D-FC-7) ----------------------------------------------------------------------
    async def _load_watch(self) -> None:
        rows = await self.svc.db.pool.fetch("SELECT username, active FROM fc_watch")
        self._extra = frozenset(r["username"] for r in rows if r["active"])
        self._removed = frozenset(r["username"] for r in rows if not r["active"])
        self._muted = frozenset(int(r["chat_id"]) for r in await self.svc.db.pool.fetch("SELECT chat_id FROM fc_mute"))
        self._loaded = True

    def _pool_names(self) -> set[str]:
        return {name.lower() for name in self.svc.usernames().values()}

    def _watched(self) -> list[str]:
        """What focus reacts to: the pool usernames without the taken off ones, and the added ones."""
        return sorted((self._pool_names() - self._removed) | self._extra)

    async def _watch(self, verb: str, name: str, who: int | None) -> str:
        pool = self.svc.db.pool
        if not self._loaded:
            await self._load_watch()
        if verb == "list":
            names = self._watched()
            if not names:
                return f"{PREFIX}: фокус ни на что не реагирует"
            mine = self._pool_names()
            return f"{PREFIX}: фокус реагирует на теги:\n" + "\n".join(
                f"@{n}" + (" (аккаунт Autocash)" if n in mine else "") for n in names)
        if not name:
            return HELP
        pool_names = self._pool_names()
        if verb == "add":
            if name in pool_names:
                await pool.execute("DELETE FROM fc_watch WHERE username = $1", name)
                text = f"{PREFIX}: @{name} уже в списке (аккаунт Autocash)" if name not in self._removed \
                    else f"{PREFIX}: @{name} снова в списке (аккаунт Autocash)"
            elif name in self._extra:
                return f"{PREFIX}: @{name} уже в списке"
            else:
                await pool.execute("INSERT INTO fc_watch (username, active, by_user) VALUES ($1, true, $2) "
                                   "ON CONFLICT (username) DO UPDATE SET active = true, by_user = $2, at = now()",
                                   name, who)
                text = f"{PREFIX}: добавлено @{name}"
        else:
            if name not in self._watched():
                return f"{PREFIX}: @{name} нет в списке"
            if name in pool_names:
                await pool.execute("INSERT INTO fc_watch (username, active, by_user) VALUES ($1, false, $2) "
                                   "ON CONFLICT (username) DO UPDATE SET active = false, by_user = $2, at = now()",
                                   name, who)
            else:
                await pool.execute("DELETE FROM fc_watch WHERE username = $1", name)
            text = f"{PREFIX}: убрано @{name}"
        await self._load_watch()
        self.svc.notify(as_card(f"{PREFIX}: /fc {verb} @{name} ({who})", logcard.SUCCESS))
        return text

    async def _mute(self, chat: int, off: bool, who: int | None) -> str:
        """/fc off: tags of this group are not requests; /fc on: they are again (D-FC-8)."""
        pool = self.svc.db.pool
        if off:
            await pool.execute("INSERT INTO fc_mute (chat_id, by_user) VALUES ($1, $2) "
                               "ON CONFLICT (chat_id) DO UPDATE SET by_user = $2, at = now()", chat, who)
        else:
            await pool.execute("DELETE FROM fc_mute WHERE chat_id = $1", chat)
        await self._load_watch()
        self.svc.notify(as_card(f"{PREFIX}: /fc {'off' if off else 'on'} ({who}) в чате {chat}", logcard.SUCCESS))
        return (f"{PREFIX}: теги из этой группы не попадают в фокус" if off
                else f"{PREFIX}: теги из этой группы снова попадают в фокус")

    async def _close(self, number: int | None, who: int | None) -> str:
        """/fc close: every open request; /fc close N: request N of the current board, open or answered (D-FC-5)."""
        pool = self.svc.db.pool
        now = datetime.now(UTC)
        if number is None:
            ids = [r["id"] for r in await pool.fetch(
                "UPDATE fc_requests SET closed_at = $1, closed_kind = 'manual', closed_by = $2, mark = 'robot' "
                "WHERE closed_at IS NULL RETURNING id", now, who)]
            for rid in ids:
                await self._journal(rid, None, "closed", f"/fc close by {who}")
            if ids:
                self.svc.notify(as_card(f"{PREFIX}: /fc close ({who}) — закрыто обращений: {len(ids)}",
                                        logcard.SUCCESS))
            return f"{PREFIX}: закрыто обращений без ответа: {len(ids)}"
        # The numbers of the current list: the shift of the latest board, before the first one - of this moment.
        cfg = self.cfg()
        day = await pool.fetchval("SELECT max(shift_date) FROM fc_boards")
        if day is None:
            day = T.shift_of(now, T.Window.parse(cfg.shift), self._zone())
        rows = await pool.fetch("SELECT id FROM fc_requests WHERE shift_date = $1 ORDER BY requested_at, id", day)
        if not 1 <= number <= len(rows):
            return f"{PREFIX}: обращения {number} в списке за {day:%d.%m.%Y} нет"
        rid = rows[number - 1]["id"]
        await pool.execute(
            "UPDATE fc_requests SET closed_at = coalesce(closed_at, $2), closed_kind = 'manual', closed_by = $3, "
            "mark = 'robot' WHERE id = $1", rid, now, who)
        await self._journal(rid, None, "closed", f"/fc close {number} by {who}")
        self.svc.notify(as_card(
            f"{PREFIX}: /fc close {number} ({who}) — обращение {number} за {day:%d.%m.%Y} закрыто", logcard.SUCCESS))
        return f"{PREFIX}: обращение {number} закрыто 🤖"

    # ---- the periodic work: notices, their deletion, boards -------------------------------------------------------
    async def periodic(self) -> None:
        if not self._loaded:
            try:
                await self._load_watch()
            except Exception:
                log.exception("FC: the watch list is not loaded")
        await self._tick()
        every = self.cfg().poll_every_s
        now = asyncio.get_running_loop().time()
        if every > 0 and now - self._polled >= every and not self._polling:
            self._polled = now
            self._polling = True
            self._spawn(self._poll())

    async def _poll(self) -> None:
        """D-FC-9: open requests re-read by number; one with reactions is answered (the time is that of the read)."""
        try:
            cfg = self.cfg()
            read = self.svc.read_messages
            if read is None:
                return
            rows = await self.svc.db.pool.fetch(
                "SELECT chat_id, msg_ids, seen_by FROM fc_requests WHERE closed_at IS NULL "
                "AND requested_at > now() - make_interval(days => $1) ORDER BY requested_at DESC", cfg.poll_days)
            members = self.svc.chats()
            active = self.svc.accounts()
            jobs: dict[tuple[int, int], set[int]] = {}  # (account, chat) -> message ids of that account
            # Supergroup messages the reading account itself saw: missing from a successful read means deleted.
            sure: set[tuple[int, int, int]] = set()
            for r in rows:
                ids = json.loads(r["msg_ids"]) if isinstance(r["msg_ids"], str) else r["msg_ids"]
                chat = int(r["chat_id"])
                in_chat = [a for a in members.get(chat, ([], None))[0] if a in active]
                for key, msg in ids.items():
                    if key == "0":
                        acc = next((a for a in r["seen_by"] if a in in_chat), in_chat[0] if in_chat else None)
                    else:
                        acc = int(key) if int(key) in in_chat else None
                    if acc is not None:
                        jobs.setdefault((acc, chat), set()).add(int(msg))
                        if key == "0" and acc in r["seen_by"]:
                            sure.add((acc, chat, int(msg)))
            if self._poll_from >= len(jobs):
                self._poll_from = 0
            for (acc, chat), ids_set in list(jobs.items())[self._poll_from:self._poll_from + cfg.poll_chats]:
                asked = sorted(ids_set)[:100]
                try:
                    events = await read(acc, chat, asked)
                except Exception as exc:
                    log.warning("FC: re-read of %s in %s by %s failed: %s", asked, chat, acc, exc)
                    continue  # a failed read says nothing about deletions
                received = datetime.now(UTC).timestamp()
                for ev in events:
                    if ev.reactions and ev.chat_id is not None and ev.chat_id < 0:
                        await self._answer(ev, received, polled=True)
                # D-FC-10: a successful read skips missing messages (Telethon: None / MessageEmpty) - deleted.
                got = {ev.msg_id for ev in events}
                for msg in asked:
                    if msg not in got and (acc, chat, msg) in sure:
                        await self._deleted(chat, acc, msg, how="poll")
            self._poll_from += cfg.poll_chats
        except Exception:
            log.exception("FC: the poll of reactions failed")
        finally:
            self._polling = False

    async def _tick(self) -> None:
        if self._lock.locked():
            return
        async with self._lock:
            try:
                await self._missed()
                await self._notices()
                await self._boards()
            except Exception:
                log.exception("FC: the periodic work failed")

    async def _missed(self) -> None:
        """Open requests of a shift that is over (its counted window has ended) are missed 💀 (D-FC-10)."""
        cfg = self.cfg()
        last = T.last_over(datetime.now(UTC), T.Window.parse(cfg.counted), self._zone())
        rows = await self.svc.db.pool.fetch(
            "UPDATE fc_requests SET closed_at = now(), closed_kind = 'missed', mark = 'missed', wait_s = NULL "
            "WHERE closed_at IS NULL AND shift_date <= $1 RETURNING id, shift_date", last)
        for row in rows:
            log.info("FC: request #%s missed - the shift %s is over", row["id"], row["shift_date"])
            await self._journal(row["id"], None, "missed", f"no answer by the end of the shift {row['shift_date']}")

    async def _notices(self) -> None:
        pool = self.svc.db.pool
        for row in await pool.fetch("SELECT id FROM fc_requests WHERE notice_task IS NULL AND closed_at IS NULL "
                                    "ORDER BY id LIMIT 50"):
            await self._notice(int(row["id"]))
        # Closed requests: their notice goes once it is delivered (its number is known only then).
        for row in await pool.fetch(
                "SELECT r.id, r.notice_task, t.status, t.finished_at, t.delivered_msg_id, t.account_id, t.chat_id "
                "FROM fc_requests r LEFT JOIN outbound_tasks t ON t.id = r.notice_task "
                "WHERE r.closed_at IS NOT NULL AND r.notice_del_task IS NULL ORDER BY r.id LIMIT 50"):
            if row["notice_task"] is None or (row["finished_at"] is not None and row["status"] != "delivered") \
                    or (row["status"] == "delivered" and row["delivered_msg_id"] is None):
                await pool.execute("UPDATE fc_requests SET notice_del_task = -1 WHERE id = $1", row["id"])
                continue
            if row["status"] != "delivered":
                continue  # not sent yet: deleted once it is
            task = await self._outbox(OutboundDraft(
                chat_id=int(row["chat_id"]), text="", rule="fc.notice.delete", action="delete",
                target_msg_id=int(row["delivered_msg_id"]), prefer_account=row["account_id"],
                priority=NOTICE_PRIORITY, dedup_key=f"{NAME}:notice-delete:{row['id']}"))
            await pool.execute("UPDATE fc_requests SET notice_del_task = $2 WHERE id = $1", row["id"], task or -1)

    async def _boards(self) -> None:
        focus = self._focus()
        if focus is None:
            return
        cfg, zone = self.cfg(), self._zone()
        pool = self.svc.db.pool
        now = datetime.now(UTC)
        slot = T.slot_now(now, T.Window.parse(cfg.shift), cfg.board_every_h, zone)
        if slot is not None:
            await pool.execute("INSERT INTO fc_boards (shift_date, slot, chat_id) VALUES ($1, $2, $3) "
                               "ON CONFLICT (shift_date, slot) DO NOTHING", slot[0], slot[1], focus)
        await self._locate()
        since = (now.astimezone(zone) - timedelta(days=OLD_BOARDS_DAYS)).date()
        boards = await pool.fetch(
            "SELECT DISTINCT ON (shift_date) * FROM fc_boards WHERE shift_date >= $1 AND delete_task IS NULL "
            "ORDER BY shift_date, slot DESC", since)
        for board in boards:
            await self._show(dict(board), cfg, zone, now)
        await self._delete_old()

    async def _locate(self) -> None:
        """Where each board is now: the message and the account its last delivered task left (D-FC-3)."""
        pool = self.svc.db.pool
        for row in await pool.fetch(
                "SELECT b.id, b.msg_id, t.status, t.finished_at, t.delivered_msg_id, t.account_id, t.action "
                "FROM fc_boards b JOIN outbound_tasks t ON t.id = b.task_id "
                "WHERE b.delete_task IS NULL AND t.finished_at IS NOT NULL "
                "AND (b.msg_id IS DISTINCT FROM t.delivered_msg_id OR b.account_id IS DISTINCT FROM t.account_id)"):
            if row["status"] == "delivered" and row["delivered_msg_id"] is not None:
                await pool.execute("UPDATE fc_boards SET msg_id = $2, account_id = $3 WHERE id = $1",
                                   row["id"], row["delivered_msg_id"], row["account_id"])
                if row["msg_id"] is not None and row["msg_id"] != row["delivered_msg_id"]:
                    await self._journal(None, row["id"], "moved", f"{row['msg_id']} -> {row['delivered_msg_id']} "
                                                                  f"(account {row['account_id']})")
            elif row["status"] != "delivered" and row["action"] == "send" and row["msg_id"] is None:
                # The board never came: it is sent again (a new key).
                await pool.execute("UPDATE fc_boards SET task_id = NULL, attempt = attempt + 1, plain = NULL "
                                   "WHERE id = $1", row["id"])

    async def _show(self, board: dict[str, Any], cfg: FCConfig, zone: ZoneInfo, now: datetime) -> None:
        """Publish the board or edit it when its text is not what the requests say; one task at a time."""
        pool = self.svc.db.pool
        if board["task_id"] is not None and await pool.fetchval(
                "SELECT finished_at IS NULL FROM outbound_tasks WHERE id = $1", board["task_id"]):
            return  # its task is on the way: the next text waits for it
        text, entities = await self._render(board["shift_date"], zone)
        if board["plain"] == text and _same(board["entities"], entities):
            return
        if board["task_id"] is None:
            draft = OutboundDraft(chat_id=board["chat_id"], text=text, entities=entities or None, rule="fc.board",
                                  pin_after_send=True, priority=BOARD_PRIORITY,
                                  dedup_key=f"{NAME}:board:{board['id']}:{board['attempt']}")
            event = "published"
        else:
            if board["msg_id"] is None or board["account_id"] is None:
                return
            if board["queued_at"] is not None and (now - board["queued_at"]).total_seconds() < cfg.edit_every_s:
                return
            draft = OutboundDraft(chat_id=board["chat_id"], text=text, entities=entities or None, rule="fc.board.edit",
                                  action="edit", target_msg_id=int(board["msg_id"]),
                                  via_account=int(board["account_id"]), may_resend=True, pin_after_send=True,
                                  priority=BOARD_PRIORITY,
                                  dedup_key=f"{NAME}:board:{board['id']}:edit:{board['edits'] + 1}")
            event = "edited"
        task = await self._outbox(draft)
        if task is None:
            task = await pool.fetchval("SELECT id FROM outbound_tasks WHERE dedup_key = $1", draft.dedup_key)
        await pool.execute(
            "UPDATE fc_boards SET task_id = $2, plain = $3, entities = $4::jsonb, queued_at = now(), "
            "edits = edits + $5 WHERE id = $1", board["id"], task, text, json.dumps(entities, ensure_ascii=False),
            1 if event == "edited" else 0)
        await self._journal(None, board["id"], event, f"task {task}")

    async def _render(self, day: date, zone: ZoneInfo) -> tuple[str, T.Entities]:
        rows = await self.svc.db.pool.fetch(
            "SELECT chat_title, requested_at, link, mark, wait_s FROM fc_requests WHERE shift_date = $1 "
            "ORDER BY requested_at, id", day)
        lines = [T.Line(r["chat_title"], r["requested_at"], r["link"], r["mark"], r["wait_s"]) for r in rows]
        return T.board(day, lines, zone)

    async def _delete_old(self) -> None:
        """A board is deleted once a later board of the same shift is delivered; the last of a shift stays."""
        pool = self.svc.db.pool
        for row in await pool.fetch(
                "SELECT b.id, b.chat_id, b.msg_id, b.account_id, b.task_id FROM fc_boards b "
                "WHERE b.delete_task IS NULL AND EXISTS (SELECT 1 FROM fc_boards n "
                "WHERE n.shift_date = b.shift_date AND n.slot > b.slot AND n.msg_id IS NOT NULL)"):
            if row["task_id"] is not None and await pool.fetchval(
                    "SELECT finished_at IS NULL FROM outbound_tasks WHERE id = $1", row["task_id"]):
                continue  # an edit (maybe a resend) is on the way: delete where it ends up
            await self._locate()
            current = await pool.fetchrow("SELECT msg_id, account_id FROM fc_boards WHERE id = $1", row["id"])
            if current is None or current["msg_id"] is None:
                await pool.execute("UPDATE fc_boards SET delete_task = -1 WHERE id = $1", row["id"])
                continue
            task = await self._outbox(OutboundDraft(
                chat_id=int(row["chat_id"]), text="", rule="fc.board.delete", action="delete",
                target_msg_id=int(current["msg_id"]), prefer_account=current["account_id"], priority=BOARD_PRIORITY,
                dedup_key=f"{NAME}:board-delete:{row['id']}"))
            await pool.execute("UPDATE fc_boards SET delete_task = $2 WHERE id = $1", row["id"], task or -1)
            await self._journal(None, row["id"], "deleted", f"task {task}")

    async def _journal(self, request_id: int | None, board_id: int | None, event: str, note: str) -> None:
        await self.svc.db.pool.execute(
            "INSERT INTO fc_journal (request_id, board_id, event, note) VALUES ($1, $2, $3, $4)",
            request_id, board_id, event, note)


def _same(stored: Any, entities: T.Entities) -> bool:
    if stored is None:
        return not entities
    value = json.loads(stored) if isinstance(stored, str) else stored
    return bool(value == entities)


def _reply(ctx: Context, text: str) -> None:
    ctx.reply(text, rule=f"command.{COMMAND}", kind="command_reply")
