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
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from autocash.core import logcard
from autocash.core.alerts import as_card
from autocash.core.commands.rights import deny
from autocash.core.directory import MANAGERS, STAFF
from autocash.core.outbox.OBX_internal import FAILED_PROTOCOL
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.telegram.api import RawEvent
from autocash.core.trace.codes import Reason, Status
from autocash.modules.api import Context, Event, Module, Services
from autocash.modules.cashcard import CK_buttons, CK_eyes, CK_fail, CK_ok, CK_refail
from autocash.modules.cashcard import CK_text as T
from autocash.modules.cashcard.CKT import CKT_topay

log = logging.getLogger(__name__)

PREFIX = "CK"
NAME = "cashcard"
COMMAND = "ck"
ROLES = ("failcheck", "sup")
BOARD_ROLE = "sup"
REPORT_ROLE = "ts"
MESSAGE_TYPE = "cashcard.message"
HELP = ("Cashcard — карточки тикетов для кассы:\n"
        "failcheck: перешлите заявку [ДЕПОЗИТ…] — карточка; ответ на неё — причина; 🕊 — неактивна\n"
        "sup: 👀 на заявке в любой группе — карточка, 👀 сняты — удалена\n"
        "«+» (manager и выше) — закрыть\n"
        "/ck — состояние группы\n"
        "/ck on | /ck off — включить / выключить карточки в этой группе\n"
        "/ck report — отчёт sup за сегодня сейчас (в группу ts)")
_CMD = re.compile(r"^/ck(?:@\S+)?(?:\s+(\S+))?(?:\s+(\S+))?\s*$", re.I)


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
    # failcheck: a phrase of the request -> its reason at once (customer, 2026-12-08, D-CK-8)
    auto_reasons: dict[str, str] = {"время ожидания оплаты истекло (15 минут)": "Не прикрепил чек в течение 15 минут"}
    # An account edits its message 48 h (Telegram edit_time_limit 172800 s); a card older than this is sent anew
    # with the new text, the old one deleted (D-CK-8).
    edit_limit_h: float = Field(default=47.0, gt=0)
    sup_priority: int = 10  # the send and the delete of a sup card (customer, 2026-12-08; lower goes first)
    refail_account: int = 8052249908  # /ck refail: whose 💔 (Alex, customer 2026-12-09, D-CK-16)
    board_full_s: float = 300.0  # the boards are built again at least this often, changed or not (D-CK-19)
    fboard_title: str = "Файлчеки"  # the board of failcheck (D-CK-9)
    # Top Pay (D-CK-12, customer 2026-12-09): the result of a deposit -> the reaction on its [ДЕПОЗИТ] card with the
    # receipt; methods by the start of their name, case and spaces ignored; [] - off.
    topay_methods: list[str] = ["Top Pay"]
    topay_reactions: dict[str, str] = {"success": "💯", "rejected": "👎"}
    topay_priority: int = 8
    # «Открыть на сайте» under a failcheck card (D-CK-24); "" - no button
    site_url: str = "https://dnd-bg.tailea916f.ts.net"


REISSUE_MAX = 3  # a card not published (outbox.failed) is sent again at most this many times (TZ-09)

class CashcardModule(Module):
    name: ClassVar[str] = NAME
    subscriptions: ClassVar[list[str]] = [MESSAGE_TYPE, f"command.{COMMAND}"]
    commands: ClassVar[list[str]] = [COMMAND]
    config_model: ClassVar[type[BaseModel] | None] = CKConfig
    migrations: ClassVar[Path | None] = Path(__file__).parent / "CK_migrations"
    periodic_s: ClassVar[float | None] = 3.0
    reaction_path: ClassVar[bool] = True  # 👀 on a request card -> sup (D-CK-6/7); 🕊 on a failcheck card (D-CK-9)
    callback_path: ClassVar[bool] = True  # the buttons of a failcheck card (D-CK-24)
    # A card / board the Outbox could not send at all (TZ-09): «не опубликована», reissued at the next update.
    protocols: ClassVar[list[str]] = [FAILED_PROTOCOL]

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._bg: set[asyncio.Task[None]] = set()
        self._last_reaction: asyncio.Task[None] | None = None
        self._topay = CKT_topay.TopayQueue(self)
        # The boards are built when the version of the cards moved, something was left waiting, the slot changed, or
        # once in `board_full_s` (D-CK-19).
        self._board_ver: int | None = None
        self._board_kassas: dict[int, list[str]] | None = None
        self._board_wait = False
        self._board_at = 0.0
        self._board_slot: Any = None
        self._ok: dict[tuple[int, int], tuple[int, str, list[int], int]] = {}  # 👌 in work (D-CK-18)
        self._kassas: dict[str, str] = {}  # a method -> its kassa, for cards made before D-CK-10

    async def start(self) -> None:
        await self.svc.switches.register(CK_fail.SWITCH, title=CK_fail.SWITCH_TITLE, default=False, command="",
                                         module="Cashcard")

    def buttons_on(self) -> bool:
        return self.svc.switches.is_on(CK_fail.SWITCH)

    def _bot_writes(self, chat_id: int) -> bool:
        """A bot of the pool may write to the chat now or soon, as the Outbox knows it (no request to Telegram)."""
        return any(kind == "bot" and self.svc.write_wait(account, chat_id) is not None
                   for account, kind in self.svc.accounts().items())

    async def _plain(self, card_id: int, why: str) -> Any:
        """The bot can not post the card with buttons (no right, not in the chat, refused): the card goes as before
        the buttons, from an account of the pool - «+» and 🕊 work for it (D-CK-25). Returns the row anew."""
        pool = self.svc.db.pool
        row = await pool.fetchrow("UPDATE ck_cards SET buttons = false, plain = NULL WHERE id = $1 AND buttons "
                                  "RETURNING *", card_id)
        if row is not None:
            log.warning("CK: card %s goes without buttons: %s", card_id, why)
            await self._journal(card_id, None, "no_buttons", why)
        return row

    def callback(self, event: RawEvent, received: float) -> None:
        if event.chat_id is None or event.chat_id >= 0 or not (event.text or "").startswith(CK_buttons.PRESS):
            return
        task = asyncio.create_task(self._pressed(event))
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    async def _pressed(self, event: RawEvent) -> None:
        try:
            await CK_buttons.press(self, event)
        except Exception as exc:
            log.exception("CK: a press on %s/%s", event.chat_id, event.msg_id)
            self.svc.error("ck.press", exc=exc, chat_id=event.chat_id, msg_id=event.msg_id)

    async def _kassa(self, kassa: str | None) -> str | None:
        if not kassa:
            return kassa
        if kassa not in self._kassas:
            try:
                self._kassas[kassa] = await CK_eyes.kassa_of(self.svc.db.pool, kassa) or kassa
            except TimeoutError:  # an old method: it must not break the tick (the reports, the 👌) again and again
                log.warning("CK: the kassa of %r not found in time, shown as it is", kassa)
                self._kassas[kassa] = kassa
        return self._kassas[kassa]

    def reaction(self, event: RawEvent, received: float) -> None:
        if (event.my_reactions is None and event.emoji is None) or event.chat_id is None or event.chat_id >= 0:
            return
        # One after another, in the order they came (D-CK-13): «👀 off» must not overtake an earlier «👀 on» (a card
        # deleted and made again), and the copies of two accounts must not race.
        task = asyncio.create_task(self._eyes(event, self._last_reaction))
        self._last_reaction = task
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    async def _eyes(self, event: RawEvent, before: asyncio.Task[None] | None) -> None:
        if before is not None:
            await asyncio.wait([before])
        try:
            await CK_ok.on_ok(self, event)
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

    async def on_protocol(self, protocol: str, subject: int, data: dict[str, Any]) -> None:
        """`outbox.failed` of a task of this module (TZ-09, D-OBX-15): the card / board is marked «not published»
        (`ck_journal`, event `not_published`) and reissued at the next update - at most REISSUE_MAX times for a
        card, so a card that always breaks the Outbox does not loop. Idempotent: the task id must still be the one
        the card / board waits for."""
        if protocol != FAILED_PROTOCOL:
            return
        pool = self.svc.db.pool
        note = f"task {subject}: {data.get('reason')} ({data.get('rule')})"
        card = await pool.fetchrow("SELECT id, card_msg_id, card_task, edit_task, buttons FROM ck_cards "
                                   "WHERE card_task = $1 OR edit_task = $1", subject)
        if card is not None:
            tries = await pool.fetchval(
                "SELECT count(*) FROM ck_journal WHERE card_id = $1 AND event = 'not_published'", card["id"])
            await self._journal(int(card["id"]), None, "not_published", note)
            if tries >= REISSUE_MAX:
                return
            if card["card_task"] == subject and card["card_msg_id"] is None:
                if card["buttons"]:
                    await self._plain(int(card["id"]), note)
                await pool.execute("UPDATE ck_cards SET card_task = NULL, plain = NULL, edits = edits + 1 "
                                   "WHERE id = $1 AND card_task = $2", card["id"], subject)
            elif card["buttons"]:
                await self._lost(int(card["id"]), subject)
            else:
                await pool.execute("UPDATE ck_cards SET edit_task = NULL, plain = NULL "
                                   "WHERE id = $1 AND edit_task = $2", card["id"], subject)
            self._board_wait = True
            return
        board = await pool.fetchrow("SELECT id, msg_id FROM ck_boards WHERE task_id = $1", subject)
        if board is not None:
            await self._journal(None, int(board["id"]), "not_published", note)
            if board["msg_id"] is None:
                await pool.execute("UPDATE ck_boards SET task_id = NULL, attempt = attempt + 1, plain = NULL "
                                   "WHERE id = $1 AND task_id = $2", board["id"], subject)
            else:
                await pool.execute("UPDATE ck_boards SET plain = NULL WHERE id = $1", board["id"])
            self._board_wait = True

    async def _lost(self, card_id: int, task: int) -> None:
        """The edit of a card with buttons failed. The Outbox does not send such an edit anew (a message of its own
        would come without the buttons): the card is sent again by us, at most REISSUE_MAX times."""
        pool = self.svc.db.pool
        tries = int(await pool.fetchval("SELECT count(*) FROM ck_journal WHERE card_id = $1 AND event = 'lost'",
                                        card_id))
        if tries >= REISSUE_MAX:  # the text it should have is remembered: tried again with the next change
            await pool.execute("UPDATE ck_cards SET edit_task = NULL WHERE id = $1 AND edit_task = $2", card_id, task)
            return
        old = await pool.fetchrow(
            "UPDATE ck_cards c SET card_task = NULL, edit_task = NULL, plain = NULL, card_msg_id = NULL, "
            "card_account = NULL, posted_at = NULL, edits = c.edits + 1 FROM ck_cards o WHERE c.id = $1 "
            "AND o.id = c.id AND c.edit_task = $2 RETURNING o.chat_id, o.card_msg_id, o.card_account", card_id, task)
        if old is not None:
            await self._trash(int(old["chat_id"]), int(old["card_msg_id"]), old["card_account"], "reissue", None)
            await self._journal(card_id, None, "lost", f"task {task}")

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
            elif role == "failcheck" and T.is_request(rec.text):  # sup: cards by 👀 only (D-CK-7)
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
                "SELECT k.kassa FROM orders_v_deposits d JOIN orders_v_kassas k USING (chat_id) "
                "WHERE d.deposit_id = $1",
                deposit)
            kassa = found or await CK_eyes.kassa_of(pool, kassa)
        tg = parsed.get("tg_id")
        if deposit is not None and await pool.fetchval(
                "SELECT 1 FROM ck_cards WHERE chat_id = $1 AND deposit_id = $2 AND removed_at IS NULL",
                rec.chat_id, deposit):
            await self._trash(rec.chat_id, rec.msg_id, rec.account_id, "request", None)  # one card a deposit
            return
        card_id = await pool.fetchval(
            "INSERT INTO ck_cards (chat_id, role, src_msg_id, src_account, author, deposit_id, mel_id, tg_id, tg_name, "
            "deposits_ok, kassa, amount, reason, buttons) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14) "
            "ON CONFLICT (chat_id, src_msg_id) DO NOTHING RETURNING id",
            rec.chat_id, role, rec.msg_id, rec.account_id, rec.sender_id, deposit, parsed.get("mel_id"),
            int(tg) if str(tg or "").isdigit() else None, parsed.get("name") or parsed.get("username"),
            T.deposits_ok(rec.text), kassa, parsed.get("amount"), T.auto_reason(rec.text, self.cfg().auto_reasons),
            self.buttons_on())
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
        if text == T.PLUS and card["role"] == "failcheck" and card["buttons"]:
            return True  # the outcome is set by the buttons and on the site only (D-CK-24)
        if text == T.PLUS:
            if rt.directory.user_role(rec.sender_id) not in MANAGERS:
                deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, "ck +")  # the chat gets nothing (D-RM-8)
                return True
            if card["closed_at"] is None:
                await pool.execute("UPDATE ck_cards SET closed_at = now(), closed_by = $2 WHERE id = $1",
                                   card["id"], rec.sender_id)
                if card["role"] == "failcheck":
                    await CK_eyes.credited(pool, int(card["id"]), True, rec.sender_id)
                await self._journal(int(card["id"]), None, "closed", f"by {rec.sender_id}")
            await self._trash(rec.chat_id, rec.msg_id, rec.account_id, "plus", int(card["id"]))
            return True
        if card["role"] != "failcheck":
            return True  # sup has no reason (D-CK-7): the answer stays as it is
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
        if word == "refail":  # the failchecks of the whole history into 💔 (D-CK-16), dev only, in failcheck
            if role != "dev" or group_role != "failcheck":
                deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, f"{COMMAND} refail")
                ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
                return
            go = bool(m and (m.group(2) or "").lower() == "go")
            task = asyncio.create_task(self._refail(rec.chat_id, rec.msg_id, go))
            self._bg.add(task)
            task.add_done_callback(self._bg.discard)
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

    async def _refail(self, chat: int, msg_id: int, go: bool) -> None:
        try:
            text = await CK_refail.run(self, chat, go, self.cfg().refail_account)
        except Exception as exc:
            log.exception("CK refail")
            text = f"CK refail: ошибка {type(exc).__name__}: {exc}"
        await self._outbox(OutboundDraft(chat_id=chat, text=text, rule="command.ck.refail", kind="command_reply",
                                         reply_to=msg_id, dedup_key=f"{NAME}:refail:{chat}:{msg_id}"))

    async def _status(self, chat_id: int, role: str) -> str:
        pool = self.svc.db.pool
        row = await pool.fetchrow("SELECT count(*) FILTER (WHERE closed_at IS NULL) AS open, count(*) AS total "
                                  "FROM ck_cards WHERE chat_id = $1", chat_id)
        on = await self.enabled(chat_id, role)
        return (f"{PREFIX}: группа {role}, карточки {'включены' if on else 'выключены'} (/ck on|off). "
                f"Открыто {row['open']}, всего {row['total']}.")

    # ---- the tick: database -> Outbox -----------------------------------------------------------------------
    async def stop(self) -> None:
        await self._topay.stop()

    async def periodic(self) -> None:
        self._topay.kick()  # its own queue: the cards never wait for Top Pay (D-CK-21)
        async with self._lock:
            try:
                await CK_buttons.drive(self)
                await self._sync()
                await CK_ok.sweep(self)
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
                "SELECT c.id, c.card_msg_id, c.card_task, c.edit_task, c.buttons, "
                "t.status, t.finished_at, t.delivered_msg_id, t.account_id "
                "FROM ck_cards c JOIN outbound_tasks t ON t.id = coalesce(c.edit_task, c.card_task) "
                "WHERE t.finished_at IS NOT NULL AND (t.status <> 'delivered' OR c.card_msg_id IS DISTINCT FROM "
                "t.delivered_msg_id OR c.card_account IS DISTINCT FROM t.account_id)"):
            if row["status"] == "delivered" and row["delivered_msg_id"] is not None:
                await pool.execute("UPDATE ck_cards SET posted_at = CASE WHEN card_msg_id IS DISTINCT FROM $2 "
                                   "THEN now() ELSE posted_at END, card_msg_id = $2, card_account = $3 WHERE id = $1",
                                   row["id"], row["delivered_msg_id"], row["account_id"])
            elif row["card_msg_id"] is None:
                # The card never came: it is sent again with a new key; an edit that failed is retried by text.
                if row["buttons"] and row["edit_task"] is None:
                    await self._plain(int(row["id"]), f"task {row['card_task']}: {row['status']}")
                await pool.execute("UPDATE ck_cards SET card_task = NULL, edit_task = NULL, plain = NULL, "
                                   "edits = edits + 1 WHERE id = $1", row["id"])
            elif row["buttons"] and row["edit_task"] is not None:
                await self._lost(int(row["id"]), int(row["edit_task"]))
            else:
                await pool.execute("UPDATE ck_cards SET edit_task = NULL, plain = NULL WHERE id = $1 "
                                   "AND edit_task IS NOT NULL", row["id"])

    async def _cards(self) -> None:
        cfg = self.cfg()
        pool = self.svc.db.pool
        # The cards that may still change: open ones and those of the last month (a late reason).
        for row in await pool.fetch("SELECT * FROM ck_cards WHERE removed_at IS NULL AND (closed_at IS NULL OR "
                                    "created_at > now() - interval '30 days') ORDER BY id"):
            if row["buttons"] and row["card_task"] is None and not self._bot_writes(int(row["chat_id"])):
                row = await self._plain(int(row["id"]), "the bot may not write to the chat")
                if row is None:
                    continue
            src = (row["src_chat"], row["src_msg"])
            if src[0] is None and row["deposit_id"] is not None:
                found = await pool.fetchrow(
                    "SELECT chat_id, msg_id FROM orders_v_deposit_messages WHERE deposit_id = $1 AND kind IN "
                    "('request', 'receipt') ORDER BY kind = 'request' DESC, msg_id LIMIT 1", row["deposit_id"])
                if found is not None:
                    src = (found["chat_id"], found["msg_id"])
                    await pool.execute("UPDATE ck_cards SET src_chat = $2, src_msg = $3 WHERE id = $1",
                                       row["id"], src[0], src[1])
            text, entities = T.card(T.Card(
                row["role"], row["deposit_id"], row["mel_id"], row["tg_id"], row["tg_name"], row["deposits_ok"],
                row["kassa"], row["amount"], row["reason"], row["kind"], row["code"],
                T.link(int(src[0]), src[1]) if src[0] is not None else None,
                CK_buttons.status(row["fc_state"], row["fc_kind"], row["test"]) if row["buttons"] else None),
                cfg.placeholder)
            markup = CK_buttons.markup(int(row["id"]), row["fc_state"], row["fc_kind"],
                                       cfg.site_url) if row["buttons"] else None
            plain = text + json.dumps(markup, ensure_ascii=False) if markup else text
            if row["plain"] == plain:
                continue
            sup = row["role"] == "sup"
            busy = [t for t in (row["card_task"], row["edit_task"]) if t is not None]
            if busy and await pool.fetchval("SELECT bool_or(finished_at IS NULL) FROM outbound_tasks "
                                            "WHERE id = ANY($1::bigint[])", busy):
                continue  # one task at a time: the next text waits
            if row["card_msg_id"] is not None and row["posted_at"] is not None and (
                    datetime.now(UTC) - row["posted_at"]).total_seconds() > cfg.edit_limit_h * 3600:
                # Too old to edit (48 h of Telegram): the card is sent anew, the old one deleted (D-CK-8).
                await self._trash(int(row["chat_id"]), int(row["card_msg_id"]), row["card_account"], "reissue", None)
                await pool.execute("UPDATE ck_cards SET card_task = NULL, edit_task = NULL, card_msg_id = NULL, "
                                   "card_account = NULL, posted_at = NULL, edits = edits + 1 WHERE id = $1", row["id"])
                await self._journal(int(row["id"]), None, "reissue", "")
                continue  # the next tick sends it
            if row["card_task"] is None:
                task = await self._outbox(OutboundDraft(
                    chat_id=int(row["chat_id"]), text=text, entities=entities or None, rule="ck.card",
                    priority=cfg.sup_priority if sup else 3,
                    prefer_account=None if markup else row["src_account"], markup=markup,
                    sender="bot" if markup else None,
                    dedup_key=f"{NAME}:card:{row['id']}:{row['edits']}"))
                await pool.execute("UPDATE ck_cards SET card_task = $2, plain = $3, queued_at = now() WHERE id = $1",
                                   row["id"], task, plain)
            elif row["card_msg_id"] is not None and row["card_account"] is not None:
                task = await self._outbox(OutboundDraft(
                    chat_id=int(row["chat_id"]), text=text, entities=entities or None, rule="ck.card.edit",
                    action="edit", priority=3,
                    target_msg_id=int(row["card_msg_id"]), via_account=int(row["card_account"]), may_resend=not markup,
                    markup=markup,
                    dedup_key=f"{NAME}:card:{row['id']}:edit:{row['edits'] + 1}"))
                await pool.execute("UPDATE ck_cards SET edit_task = $2, plain = $3, queued_at = now(), "
                                   "edits = edits + 1 WHERE id = $1", row["id"], task, plain)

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
                chat_id=int(row["chat_id"]), text="", rule=f"ck.delete.{row['kind']}", action="delete",
                priority=self.cfg().sup_priority if row["kind"] == "eyes" else 4,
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
        ver = await pool.fetchval("SELECT v FROM ck_version")
        mono = time.monotonic()
        kassas = await CK_eyes.sup_kassas(self)  # /grole changed the kassas of a sup: its board at once
        if (ver == self._board_ver and kassas == self._board_kassas and not self._board_wait
                and slot == self._board_slot and mono - self._board_at < cfg.board_full_s):
            return
        self._board_wait = False
        self._board_at, self._board_slot = mono, slot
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
        for chat in self._groups("failcheck"):
            if await self.enabled(chat, "failcheck"):
                await self._fboards(chat, cfg, zone, now)
        self._board_ver, self._board_kassas = ver, kassas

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
            self._board_wait = True
            return  # its task is on the way: the next text waits for it
        # The common sup shows the cards of every sup; the sup of one kassa - the cards of its kassa (D-CK-11).
        # A sup of several kassas: one message, a block per kassa (D-CK-23).
        kassas = (await CK_eyes.sup_kassas(self)).get(int(board["chat_id"]), [])
        rows = await pool.fetch(
            "SELECT c.chat_id, c.kassa, c.deposit_id, c.code, c.amount, c.card_msg_id, "
            "c.src_chat, c.src_msg, c.mel_id, "
            # the age: from the request itself, kept in the card (customer 2026-12-09, D-CK-19)
            "coalesce(c.request_at, c.created_at) AS created_at FROM ck_cards c "
            "WHERE role = 'sup' AND closed_at IS NULL AND removed_at IS NULL "
            "AND (cardinality($1::text[]) = 0 OR lower(kassa) = ANY($1::text[])) ORDER BY created_at, id",
            [k.lower() for k in kassas])
        lines = [T.Line(r["kassa"], r["deposit_id"], r["amount"], r["created_at"],
                        T.link(int(r["src_chat"]), r["src_msg"]) if r["src_chat"] is not None else None, r["code"],
                        r["mel_id"])
                 for r in rows]  # the link: the request in the group of the kassa (D-CK-14)
        text, entities = T.board(lines, now, zone, cfg.board_title, kassas)
        # The time in the head and the ages change every minute: compare without them, so an unchanged list is
        # not edited (the text shown is that of its last change).
        cards = [[r["chat_id"], r["deposit_id"], r["code"], r["card_msg_id"]] for r in rows]
        key = json.dumps([kassas, cards] if kassas else cards)
        if board["plain"] == key:
            return
        if board["task_id"] is None:
            draft = OutboundDraft(chat_id=int(board["chat_id"]), text=text, entities=entities or None, rule="ck.board",
                                  pin_after_send=True, priority=6,
                                  dedup_key=f"{NAME}:board:{board['id']}:{board['attempt']}")
            event = "published"
        else:
            if board["msg_id"] is None or board["account_id"] is None:
                self._board_wait = True
                return
            if board["queued_at"] is not None and (now - board["queued_at"]).total_seconds() < cfg.edit_every_s:
                self._board_wait = True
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

    # ---- the board of failcheck (D-CK-9) ----------------------------------------------------------------------
    async def _fboards(self, chat: int, cfg: CKConfig, zone: ZoneInfo, now: datetime) -> None:
        """One board a shift, published at its start and edited in it (a shift is shorter than the 48 h of edits, so
        no reissue is needed); none outside the shift. Two messages (≤1000, >1000 - an answer to the first) only when
        one is too long; once split, the day stays split."""
        pool = self.svc.db.pool
        await self._locate_boards(chat)
        if not T.working(now, cfg.work_from, cfg.work_to, zone):
            return
        day = now.astimezone(zone).date()
        await pool.execute("INSERT INTO ck_boards (chat_id, day, slot) VALUES ($1, $2, 0) "
                           "ON CONFLICT (chat_id, day, slot) DO NOTHING", chat, day)
        boards = {int(r["slot"]): dict(r) for r in await pool.fetch(
            "SELECT * FROM ck_boards WHERE chat_id = $1 AND day = $2 ORDER BY slot", chat, day)}
        rows = await pool.fetch(
            "SELECT c.mel_id, c.amount, coalesce(k.kassa, c.kassa) AS kassa, c.deposits_ok, c.card_msg_id, "
            "c.dove_at, c.created_at, c.fc_state FROM ck_cards c "
            "LEFT JOIN orders_v_deposits d ON d.deposit_id = c.deposit_id "
            "LEFT JOIN orders_v_kassas k ON k.chat_id = d.chat_id "
            "WHERE c.chat_id = $1 "
            "AND c.role = 'failcheck' AND c.removed_at IS NULL AND NOT c.test "
            # with the buttons only what waits: 🕐 and 🕊 (D-CK-24)
            "AND (c.closed_at IS NULL OR (NOT $3 AND c.dove_at >= $2)) "
            "ORDER BY c.created_at, c.id", chat, boards[0]["created_at"], self.buttons_on())
        lines = [T.FLine(f"{r['created_at'].astimezone(zone):%d.%m}", r["mel_id"], r["amount"],
                         await self._kassa(r["kassa"]), r["deposits_ok"], r["dove_at"] is not None,
                         T.link(chat, r["card_msg_id"]),
                         CK_fail.EMOJI[r["fc_state"]] if self.buttons_on() else None) for r in rows]
        parts = T.fboard(lines, day, cfg.fboard_title, split=1 in boards)
        if len(parts) == 2 and 1 not in boards:
            await pool.execute("INSERT INTO ck_boards (chat_id, day, slot) VALUES ($1, $2, 1) "
                               "ON CONFLICT (chat_id, day, slot) DO NOTHING", chat, day)
            boards[1] = dict(await pool.fetchrow("SELECT * FROM ck_boards WHERE chat_id = $1 AND day = $2 "
                                                 "AND slot = 1", chat, day))
        for slot, (text, entities) in enumerate(parts):
            if slot == 1 and boards[0]["msg_id"] is None:
                self._board_wait = True
                break  # the second answers the first: it waits for it
            await self._fshow(boards[slot], text, entities, cfg, now, boards[0]["msg_id"] if slot else None)
        for row in await pool.fetch(
                "SELECT id, msg_id, account_id, task_id FROM ck_boards WHERE chat_id = $1 AND day < $2 "
                "AND delete_task IS NULL", chat, day):
            if boards[0]["msg_id"] is None:
                self._board_wait = True
                break  # the old board goes once the new one is there
            if row["task_id"] is not None and await pool.fetchval(
                    "SELECT finished_at IS NULL FROM outbound_tasks WHERE id = $1", row["task_id"]):
                continue
            task = -1
            if row["msg_id"] is not None:
                task = await self._outbox(OutboundDraft(
                    chat_id=chat, text="", rule="ck.fboard.delete", action="delete", target_msg_id=int(row["msg_id"]),
                    prefer_account=row["account_id"], priority=6, dedup_key=f"{NAME}:board-delete:{row['id']}")) or -1
            await pool.execute("UPDATE ck_boards SET delete_task = $2 WHERE id = $1", row["id"], task)
            await self._journal(None, int(row["id"]), "deleted", f"task {task}")

    async def _fshow(self, board: dict[str, Any], text: str, entities: T.Entities, cfg: CKConfig, now: datetime,
                     reply_to: int | None) -> None:
        pool = self.svc.db.pool
        if board["task_id"] is not None and await pool.fetchval(
                "SELECT finished_at IS NULL FROM outbound_tasks WHERE id = $1", board["task_id"]):
            self._board_wait = True
            return
        key = text + json.dumps(entities, ensure_ascii=False)
        if board["plain"] == key:
            return
        if board["task_id"] is None:
            draft = OutboundDraft(chat_id=int(board["chat_id"]), text=text, entities=entities or None,
                                  rule="ck.fboard", reply_to=reply_to, pin_after_send=True, priority=6,
                                  dedup_key=f"{NAME}:board:{board['id']}:{board['attempt']}")
            event = "published"
        else:
            if board["msg_id"] is None or board["account_id"] is None:
                self._board_wait = True
                return
            if board["queued_at"] is not None and (now - board["queued_at"]).total_seconds() < cfg.edit_every_s:
                self._board_wait = True
                return
            draft = OutboundDraft(chat_id=int(board["chat_id"]), text=text, entities=entities or None,
                                  rule="ck.fboard.edit", action="edit", target_msg_id=int(board["msg_id"]),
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
                self._board_wait = True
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
