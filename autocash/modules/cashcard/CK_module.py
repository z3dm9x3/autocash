"""CK: Cashcard - a card of a ticket for the kassa (CK_readme.md, D-CK-1..5).

An operator forwards a deposit request of the platform ([ДЕПОЗИТ ТРЕУГОЛЬНИК], [ДЕПОЗИТ] with a check …) into a group
with the role `failcheck` or `sup`. CK writes a short card (MelID, TGID, Касса, Заявка, Сумма …) and deletes the
request. The answer of an operator to the card is its reason: the card is edited, the answer deleted. "+" of a manager,
admin or dev closes the card (the "+" is deleted). A `sup` group has a pinned board of its open cards, published at
the slots of the working hours and edited in between; at the end of the day a report goes into the group `ts`.

The state lives in the database; the periodic tick turns it into Outbox tasks (send, edit, delete, pin): a restart
or a lost task loses nothing, and the next text is always built from the database.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from autocash.core import logcard
from autocash.core.alerts import as_card
from autocash.core.commands.rights import deny
from autocash.core.directory import MANAGERS, STAFF
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.telegram.api import RawEvent
from autocash.core.trace.codes import Reason, Status
from autocash.modules.api import Context, Event, Module, Services
from autocash.modules.cashcard import CK_eyes
from autocash.modules.cashcard import CK_text as T

log = logging.getLogger(__name__)

PREFIX = "CK"
NAME = "cashcard"
COMMAND = "ck"
ROLES = ("failcheck", "sup")
BOARD_ROLE = "sup"
REPORT_ROLE = "ts"
MESSAGE_TYPE = "cashcard.message"
HELP = ("Cashcard — карточки тикетов для кассы:\n"
        "перешлите заявку [ДЕПОЗИТ…] — будет карточка; ответ на карточку — причина; «+» (manager и выше) — закрыть\n"
        "/ck — состояние группы\n"
        "/ck on | /ck off — включить / выключить карточки в этой группе\n"
        "/ck report — отчёт sup за сегодня сейчас (в группу ts)")
_CMD = re.compile(r"^/ck(?:@\S+)?(?:\s+(\S+))?\s*$", re.I)


class CKConfig(BaseModel):
    timezone: str = "Europe/Moscow"
    # The working hours of Cashcard (customer, 2026-12-02): boards from `work_from` every `board_every_h` hours while
    # before `work_to`; no board and no edits outside them; the report at `work_to` (24:00: midnight).
    work_from: str = "07:00"
    work_to: str = "24:00"
    board_every_h: float = Field(default=5.0, gt=0)
    edit_every_s: float = 10.0  # the board is edited not more often (the last text goes)
    default_on: dict[str, bool] = {"sup": True, "failcheck": False}  # a group without /ck on|off
    placeholder: str = "Укажите причину"  # failcheck: the reason not given yet
    board_title: str = "Висящие тикеты"
    kassa_from_orders: bool = True  # «Касса»: the kassa of the deposit in orders, else the method of the request
    task_ttl_s: float = 86400.0


class CashcardModule(Module):
    name: ClassVar[str] = NAME
    subscriptions: ClassVar[list[str]] = [MESSAGE_TYPE, f"command.{COMMAND}"]
    commands: ClassVar[list[str]] = [COMMAND]
    config_model: ClassVar[type[BaseModel] | None] = CKConfig
    migrations: ClassVar[Path | None] = Path(__file__).parent / "CK_migrations"
    periodic_s: ClassVar[float | None] = 3.0
    reaction_path: ClassVar[bool] = True  # 👀 of a pool account on a request card -> sup (D-CK-6)

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._bg: set[asyncio.Task[None]] = set()

    def reaction(self, event: RawEvent, received: float) -> None:
        if event.my_reactions is None or event.chat_id is None or event.chat_id >= 0:
            return
        task = asyncio.create_task(self._eyes(event))
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    async def _eyes(self, event: RawEvent) -> None:
        try:
            await CK_eyes.on_reaction(self, event)
        except Exception:
            log.exception("CK: 👀 of %s on %s/%s", event.account_id, event.chat_id, event.msg_id)

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    def cfg(self) -> CKConfig:
        mod = self.svc.runtime().config.modules.get(NAME)
        return CKConfig.model_validate(mod.config if mod is not None else {})

    def _zone(self) -> ZoneInfo:
        return ZoneInfo(self.cfg().timezone)

    async def _outbox(self, draft: OutboundDraft) -> int | None:
        assert self.svc.outbox is not None
        task = await self.svc.outbox(draft, NAME)
        if task is None and draft.dedup_key:
            found: int | None = await self.svc.db.pool.fetchval(
                "SELECT id FROM outbound_tasks WHERE dedup_key = $1", draft.dedup_key)
            return found
        return task

    async def _journal(self, card_id: int | None, board_id: int | None, event: str, note: str = "") -> None:
        await self.svc.db.pool.execute(
            "INSERT INTO ck_journal (card_id, board_id, event, note) VALUES ($1, $2, $3, $4)",
            card_id, board_id, event, note)

    async def enabled(self, chat_id: int, role: str) -> bool:
        value = await self.svc.db.pool.fetchval("SELECT enabled FROM ck_groups WHERE chat_id = $1", chat_id)
        return bool(value) if value is not None else bool(self.cfg().default_on.get(role, False))

    # ---- events ---------------------------------------------------------------------------------------------
    async def handle(self, event: Event, ctx: Context) -> None:
        rec = event.record
        if rec.origin == "system":
            return  # our own cards and boards
        if event.msg_type == f"command.{COMMAND}":
            await self._command(event, ctx)
            return
        role = self.svc.runtime().group_role(rec.chat_id)
        if role not in ROLES or rec.source != "live" or rec.event != "new":
            return  # the history (/scan) and edits make no cards
        if not await self.enabled(rec.chat_id, role):
            return
        async with self._lock:
            if rec.reply_to is not None and await self._answer(event, role):
                pass
            elif T.is_request(rec.text):
                await self._request(event, role)
            else:
                return
            await self._sync()

    async def _request(self, event: Event, role: str) -> None:
        """A forwarded request: a card (one per request message), the request goes to the trash."""
        rec = event.record
        pool = self.svc.db.pool
        parsed = json.loads(await pool.fetchval("SELECT orders_parse($1::text, NULL)::text", rec.text) or "{}")
        deposit = int(parsed["deposit_id"]) if str(parsed.get("deposit_id") or "").isdigit() else None
        kassa = parsed.get("method")
        if deposit is not None and self.cfg().kassa_from_orders:
            found = await pool.fetchval(
                "SELECT k.kassa FROM orders_deposits d JOIN orders_kassas k USING (chat_id) WHERE d.deposit_id = $1",
                deposit)
            kassa = found or kassa
        tg = parsed.get("tg_id")
        card_id = await pool.fetchval(
            "INSERT INTO ck_cards (chat_id, role, src_msg_id, src_account, author, deposit_id, mel_id, tg_id, tg_name, "
            "deposits_ok, kassa, amount) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12) "
            "ON CONFLICT (chat_id, src_msg_id) DO NOTHING RETURNING id",
            rec.chat_id, role, rec.msg_id, rec.account_id, rec.sender_id, deposit, parsed.get("mel_id"),
            int(tg) if str(tg or "").isdigit() else None, parsed.get("name") or parsed.get("username"),
            T.deposits_ok(rec.text), kassa, parsed.get("amount"))
        if card_id is None:
            return  # the same request again (a repeat of the event)
        await self._trash(rec.chat_id, rec.msg_id, rec.account_id, "request", card_id)
        await self._journal(card_id, None, "created", f"deposit {deposit}, by {rec.sender_id}")

    async def _answer(self, event: Event, role: str) -> bool:
        """An answer to a card: "+" closes it (manager and higher), any other text is its reason."""
        rec = event.record
        pool = self.svc.db.pool
        query = "SELECT * FROM ck_cards WHERE chat_id = $1 AND card_msg_id = $2"
        card = await pool.fetchrow(query, rec.chat_id, rec.reply_to)
        if card is None:
            await self._locate()  # the card may be delivered a moment ago: its number is known after this
            card = await pool.fetchrow(query, rec.chat_id, rec.reply_to)
        if card is None:
            return False
        text = (rec.text or "").strip()
        if not text:
            return True  # a picture without a caption: not a reason
        rt = self.svc.runtime()
        if text == T.PLUS:
            if rt.directory.user_role(rec.sender_id) not in MANAGERS:
                deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, "ck +")  # the chat gets nothing (D-RM-8)
                return True
            if card["closed_at"] is None:
                await pool.execute("UPDATE ck_cards SET closed_at = now(), closed_by = $2 WHERE id = $1",
                                   card["id"], rec.sender_id)
                await self._journal(int(card["id"]), None, "closed", f"by {rec.sender_id}")
            await self._trash(rec.chat_id, rec.msg_id, rec.account_id, "plus", int(card["id"]))
            return True
        await pool.execute("UPDATE ck_cards SET reason = $2 WHERE id = $1", card["id"], text)
        await self._journal(int(card["id"]), None, "reason", f"by {rec.sender_id}")
        await self._trash(rec.chat_id, rec.msg_id, rec.account_id, "reason", int(card["id"]))
        return True

    async def _trash(self, chat_id: int, msg_id: int, account: int | None, kind: str, card_id: int | None) -> None:
        await self.svc.db.pool.execute(
            "INSERT INTO ck_trash (chat_id, msg_id, account_id, kind, card_id) VALUES ($1, $2, $3, $4, $5) "
            "ON CONFLICT (chat_id, msg_id) DO NOTHING", chat_id, msg_id, account, kind, card_id)

    # ---- /ck ------------------------------------------------------------------------------------------------
    async def _command(self, event: Event, ctx: Context) -> None:
        rec = event.record
        rt = self.svc.runtime()
        role = rt.directory.user_role(rec.sender_id)
        if role not in STAFF:
            deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, COMMAND)
            ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
            return
        m = _CMD.match(rec.text or "")
        word = (m.group(1) or "").lower() if m else "help"
        group_role = rt.group_role(rec.chat_id)
        if word in ("on", "off", "report") and role not in MANAGERS:
            deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, f"{COMMAND} {word}")
            ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
            return
        if word == "report":
            text = await self.report(datetime.now(UTC), force=True)
        elif group_role not in ROLES:
            text = f"{PREFIX}: /ck работает в группе с ролью {' или '.join(ROLES)}.\n{HELP}"
        elif word in ("on", "off"):
            await self.svc.db.pool.execute(
                "INSERT INTO ck_groups (chat_id, enabled, changed_by) VALUES ($1, $2, $3) ON CONFLICT (chat_id) "
                "DO UPDATE SET enabled = EXCLUDED.enabled, changed_by = EXCLUDED.changed_by, changed_at = now()",
                rec.chat_id, word == "on", rec.sender_id)
            self.svc.notify(as_card(f"{PREFIX}: карточки в группе {rec.chat_id} ({group_role}) "
                            f"{'включены' if word == 'on' else 'выключены'}; автор {rec.sender_id}", logcard.NOTICE))
            text = f"{PREFIX}: карточки {'включены' if word == 'on' else 'выключены'}."
        elif word == "":
            text = await self._status(rec.chat_id, group_role or "")
        else:
            text = HELP
        ctx.reply(text, rule=f"command.{COMMAND}", kind="command_reply")

    async def _status(self, chat_id: int, role: str) -> str:
        pool = self.svc.db.pool
        row = await pool.fetchrow("SELECT count(*) FILTER (WHERE closed_at IS NULL) AS open, count(*) AS total "
                                  "FROM ck_cards WHERE chat_id = $1", chat_id)
        on = await self.enabled(chat_id, role)
        return (f"{PREFIX}: группа {role}, карточки {'включены' if on else 'выключены'} (/ck on|off). "
                f"Открыто {row['open']}, всего {row['total']}.")

    # ---- the tick: database -> Outbox -----------------------------------------------------------------------
    async def periodic(self) -> None:
        async with self._lock:
            try:
                await self._sync()
                await self.report(datetime.now(UTC))
            except Exception:
                log.exception("CK: the periodic work failed")

    async def _sync(self) -> None:
        await self._locate()
        await self._cards()
        await CK_eyes.sweep(self)
        await self._delete_trash()
        await self._boards()

    async def _locate(self) -> None:
        """Where each card is now: the message and account of its last delivered task (an edit may resend it)."""
        pool = self.svc.db.pool
        for row in await pool.fetch(
                "SELECT c.id, c.card_msg_id, c.card_task, t.status, t.finished_at, t.delivered_msg_id, t.account_id "
                "FROM ck_cards c JOIN outbound_tasks t ON t.id = coalesce(c.edit_task, c.card_task) "
                "WHERE t.finished_at IS NOT NULL AND (t.status <> 'delivered' OR c.card_msg_id IS DISTINCT FROM "
                "t.delivered_msg_id OR c.card_account IS DISTINCT FROM t.account_id)"):
            if row["status"] == "delivered" and row["delivered_msg_id"] is not None:
                await pool.execute("UPDATE ck_cards SET card_msg_id = $2, card_account = $3 WHERE id = $1",
                                   row["id"], row["delivered_msg_id"], row["account_id"])
            elif row["card_msg_id"] is None:
                # The card never came: it is sent again with a new key; an edit that failed is retried by text.
                await pool.execute("UPDATE ck_cards SET card_task = NULL, edit_task = NULL, plain = NULL, "
                                   "edits = edits + 1 WHERE id = $1", row["id"])
            else:
                await pool.execute("UPDATE ck_cards SET edit_task = NULL, plain = NULL WHERE id = $1 "
                                   "AND edit_task IS NOT NULL", row["id"])

    async def _cards(self) -> None:
        cfg = self.cfg()
        pool = self.svc.db.pool
        # The cards that may still change: open ones and those of the last month (a late reason).
        for row in await pool.fetch("SELECT * FROM ck_cards WHERE removed_at IS NULL AND (closed_at IS NULL OR "
                                    "created_at > now() - interval '30 days') ORDER BY id"):
            text = T.card(T.Card(row["role"], row["deposit_id"], row["mel_id"], row["tg_id"], row["tg_name"],
                                 row["deposits_ok"], row["kassa"], row["amount"], row["reason"]), cfg.placeholder)
            if row["plain"] == text:
                continue
            busy = [t for t in (row["card_task"], row["edit_task"]) if t is not None]
            if busy and await pool.fetchval("SELECT bool_or(finished_at IS NULL) FROM outbound_tasks "
                                            "WHERE id = ANY($1::bigint[])", busy):
                continue  # one task at a time: the next text waits
            if row["card_task"] is None:
                task = await self._outbox(OutboundDraft(
                    chat_id=int(row["chat_id"]), text=text, rule="ck.card", priority=3,
                    prefer_account=row["src_account"], dedup_key=f"{NAME}:card:{row['id']}:{row['edits']}"))
                await pool.execute("UPDATE ck_cards SET card_task = $2, plain = $3, queued_at = now() WHERE id = $1",
                                   row["id"], task, text)
            elif row["card_msg_id"] is not None and row["card_account"] is not None:
                task = await self._outbox(OutboundDraft(
                    chat_id=int(row["chat_id"]), text=text, rule="ck.card.edit", action="edit", priority=3,
                    target_msg_id=int(row["card_msg_id"]), via_account=int(row["card_account"]), may_resend=True,
                    dedup_key=f"{NAME}:card:{row['id']}:edit:{row['edits'] + 1}"))
                await pool.execute("UPDATE ck_cards SET edit_task = $2, plain = $3, queued_at = now(), "
                                   "edits = edits + 1 WHERE id = $1", row["id"], task, text)

    async def _delete_trash(self) -> None:
        """The request goes once its card is delivered; a reason and a "+" once the card shows it. No rights: the
        Outbox ends the task DELETE_FAILED and tells `logs` - nothing else is done (customer, 2026-12-02)."""
        pool = self.svc.db.pool
        for row in await pool.fetch(
                "SELECT x.id, x.chat_id, x.msg_id, x.account_id, x.kind FROM ck_trash x "
                "LEFT JOIN ck_cards c ON c.id = x.card_id "
                "WHERE x.task_id IS NULL AND (c.id IS NULL OR (c.card_msg_id IS NOT NULL AND (c.edit_task IS NULL OR "
                "EXISTS (SELECT 1 FROM outbound_tasks t WHERE t.id = c.edit_task AND t.finished_at IS NOT NULL)))) "
                "ORDER BY x.id LIMIT 100"):
            task = await self._outbox(OutboundDraft(
                chat_id=int(row["chat_id"]), text="", rule=f"ck.delete.{row['kind']}", action="delete", priority=4,
                target_msg_id=int(row["msg_id"]), prefer_account=row["account_id"],
                dedup_key=f"{NAME}:delete:{row['id']}"))
            await pool.execute("UPDATE ck_trash SET task_id = $2 WHERE id = $1", row["id"], task or -1)

    # ---- the board of sup -----------------------------------------------------------------------------------
    def _groups(self, role: str) -> list[int]:
        rt = self.svc.runtime()
        return [c for c in sorted(self.svc.chats()) if c < 0 and rt.group_role(c) == role]

    async def _boards(self) -> None:
        cfg, zone = self.cfg(), self._zone()
        pool = self.svc.db.pool
        now = datetime.now(UTC)
        slot = T.slot_now(now, cfg.work_from, cfg.work_to, cfg.board_every_h, zone)
        for chat in self._groups(BOARD_ROLE):
            if not await self.enabled(chat, BOARD_ROLE):
                continue
            if slot is not None:
                await pool.execute("INSERT INTO ck_boards (chat_id, day, slot) VALUES ($1, $2, $3) "
                                   "ON CONFLICT (chat_id, day, slot) DO NOTHING", chat, slot[0], slot[1])
            await self._locate_boards(chat)
            if T.working(now, cfg.work_from, cfg.work_to, zone):
                board = await pool.fetchrow("SELECT * FROM ck_boards WHERE chat_id = $1 AND delete_task IS NULL "
                                            "ORDER BY day DESC, slot DESC LIMIT 1", chat)
                if board is not None:
                    await self._show(dict(board), cfg, zone, now)
            await self._delete_old_boards(chat)

    async def _locate_boards(self, chat: int) -> None:
        pool = self.svc.db.pool
        for row in await pool.fetch(
                "SELECT b.id, b.msg_id, t.status, t.delivered_msg_id, t.account_id, t.action FROM ck_boards b "
                "JOIN outbound_tasks t ON t.id = b.task_id WHERE b.chat_id = $1 AND b.delete_task IS NULL "
                "AND t.finished_at IS NOT NULL AND (b.msg_id IS DISTINCT FROM t.delivered_msg_id "
                "OR b.account_id IS DISTINCT FROM t.account_id)", chat):
            if row["status"] == "delivered" and row["delivered_msg_id"] is not None:
                await pool.execute("UPDATE ck_boards SET msg_id = $2, account_id = $3 WHERE id = $1",
                                   row["id"], row["delivered_msg_id"], row["account_id"])
            elif row["action"] == "send" and row["msg_id"] is None:
                await pool.execute("UPDATE ck_boards SET task_id = NULL, attempt = attempt + 1, plain = NULL "
                                   "WHERE id = $1", row["id"])
            else:
                await pool.execute("UPDATE ck_boards SET plain = NULL WHERE id = $1", row["id"])

    async def _show(self, board: dict[str, Any], cfg: CKConfig, zone: ZoneInfo, now: datetime) -> None:
        pool = self.svc.db.pool
        if board["task_id"] is not None and await pool.fetchval(
                "SELECT finished_at IS NULL FROM outbound_tasks WHERE id = $1", board["task_id"]):
            return  # its task is on the way: the next text waits for it
        rows = await pool.fetch("SELECT kassa, deposit_id, amount, created_at, card_msg_id FROM ck_cards "
                                "WHERE chat_id = $1 AND closed_at IS NULL ORDER BY created_at, id", board["chat_id"])
        lines = [T.Line(r["kassa"], r["deposit_id"], r["amount"], r["created_at"],
                        T.link(int(board["chat_id"]), r["card_msg_id"])) for r in rows]
        text, entities = T.board(lines, now, zone, cfg.board_title)
        # The time in the head and the ages change every minute: compare without them, so an unchanged list is
        # not edited (the text shown is that of its last change).
        key = json.dumps([[r["deposit_id"], r["card_msg_id"]] for r in rows])
        if board["plain"] == key:
            return
        if board["task_id"] is None:
            draft = OutboundDraft(chat_id=int(board["chat_id"]), text=text, entities=entities or None, rule="ck.board",
                                  pin_after_send=True, priority=6,
                                  dedup_key=f"{NAME}:board:{board['id']}:{board['attempt']}")
            event = "published"
        else:
            if board["msg_id"] is None or board["account_id"] is None:
                return
            if board["queued_at"] is not None and (now - board["queued_at"]).total_seconds() < cfg.edit_every_s:
                return
            draft = OutboundDraft(chat_id=int(board["chat_id"]), text=text, entities=entities or None,
                                  rule="ck.board.edit", action="edit", target_msg_id=int(board["msg_id"]),
                                  via_account=int(board["account_id"]), may_resend=True, pin_after_send=True,
                                  priority=6, dedup_key=f"{NAME}:board:{board['id']}:edit:{board['edits'] + 1}")
            event = "edited"
        task = await self._outbox(draft)
        await pool.execute("UPDATE ck_boards SET task_id = $2, plain = $3, entities = $4::jsonb, queued_at = now(), "
                           "edits = edits + $5 WHERE id = $1", board["id"], task, key,
                           json.dumps(entities, ensure_ascii=False), 1 if event == "edited" else 0)
        await self._journal(None, int(board["id"]), event, f"task {task}")

    async def _delete_old_boards(self, chat: int) -> None:
        """One board pinned at a time: an older board goes once a newer one is delivered (its pin goes with it)."""
        pool = self.svc.db.pool
        for row in await pool.fetch(
                "SELECT b.id, b.msg_id, b.account_id, b.task_id FROM ck_boards b WHERE b.chat_id = $1 "
                "AND b.delete_task IS NULL AND EXISTS (SELECT 1 FROM ck_boards n WHERE n.chat_id = b.chat_id "
                "AND (n.day, n.slot) > (b.day, b.slot) AND n.msg_id IS NOT NULL)", chat):
            if row["task_id"] is not None and await pool.fetchval(
                    "SELECT finished_at IS NULL FROM outbound_tasks WHERE id = $1", row["task_id"]):
                continue  # an edit (maybe a resend) is on the way: delete where it ends up
            if row["msg_id"] is None:
                await pool.execute("UPDATE ck_boards SET delete_task = -1 WHERE id = $1", row["id"])
                continue
            task = await self._outbox(OutboundDraft(
                chat_id=chat, text="", rule="ck.board.delete", action="delete", target_msg_id=int(row["msg_id"]),
                prefer_account=row["account_id"], priority=6, dedup_key=f"{NAME}:board-delete:{row['id']}"))
            await pool.execute("UPDATE ck_boards SET delete_task = $2 WHERE id = $1", row["id"], task or -1)
            await self._journal(None, int(row["id"]), "deleted", f"task {task}")

    # ---- the report of sup into ts --------------------------------------------------------------------------
    async def report(self, now: datetime, force: bool = False) -> str:
        """At `work_to` (24:00) the report of the day that ends; `force` (/ck report): of today, now."""
        cfg, zone = self.cfg(), self._zone()
        local = now.astimezone(zone)
        if force:
            day = local.date()
        else:
            end = T.hhmm(cfg.work_to)
            # The day the report is due for: with work_to 24:00 - yesterday, from 00:00 on.
            day = (local - timedelta(days=1)).date() if end == T.time.max else local.date()
            if end != T.time.max and local.time() < end:
                return ""
            if await self.svc.db.pool.fetchval("SELECT 1 FROM ck_reports WHERE day = $1", day):
                return ""
            day_end = datetime.combine(day, T.time(0, 0), zone) + timedelta(days=1)
            if not await self.svc.db.pool.fetchval("SELECT 1 FROM ck_cards WHERE role = 'sup' AND created_at < $1 "
                                                   "LIMIT 1", day_end):
                return ""  # Cashcard did not work in sup yet that day
        start = datetime.combine(day, T.time(0, 0), zone)
        finish = start + timedelta(days=1)
        pool = self.svc.db.pool
        chats = self._groups(BOARD_ROLE)
        created = {r["kassa"] or "—": int(r["n"]) for r in await pool.fetch(
            "SELECT kassa, count(*) AS n FROM ck_cards WHERE role = 'sup' AND created_at >= $1 AND created_at < $2 "
            "GROUP BY kassa", start, finish)}
        solved = int(await pool.fetchval("SELECT count(*) FROM ck_cards WHERE role = 'sup' AND closed_at >= $1 "
                                         "AND closed_at < $2 AND removed_at IS NULL", start, finish) or 0)
        ages = [float(r[0]) for r in await pool.fetch(
            "SELECT extract(epoch FROM ($1 - created_at)) FROM ck_cards WHERE role = 'sup' AND closed_at IS NULL "
            "AND created_at < $1", min(now, finish))]
        times = [float(r[0]) for r in await pool.fetch(
            "SELECT extract(epoch FROM (closed_at - created_at)) FROM ck_cards WHERE role = 'sup' "
            "AND closed_at IS NOT NULL AND removed_at IS NULL")]
        text = T.report(day, created, solved, len(ages), ages, times)
        target = next(iter(self._groups(REPORT_ROLE)), None)
        if target is None:
            self.svc.notify(as_card(f"{PREFIX}: отчёт за {day:%d.%m.%Y} не отправлен — нет группы с ролью ts",
                                    logcard.FAIL))
            return f"{PREFIX}: нет группы с ролью ts.\n{text}"
        key = f"{NAME}:report:{day.isoformat()}" + (f":now:{int(now.timestamp())}" if force else "")
        task = await self._outbox(OutboundDraft(chat_id=target, text=text, rule="ck.report", priority=6,
                                                dedup_key=key))
        if not force:
            await pool.execute("INSERT INTO ck_reports (day, chat_id, task_id, text) VALUES ($1, $2, $3, $4) "
                               "ON CONFLICT (day) DO NOTHING", day, target, task, text)
        log.info("CK: the report of %s (sup groups %s) -> %s, task %s", day, chats, target, task)
        return f"{PREFIX}: отчёт отправлен в группу ts."
