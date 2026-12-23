"""orders: the module "orders" - deposits and withdrawals of the kassas (orders_readme.md, D-ORDERS-1..7).

The cards come only from Telegram (D-INDEP-1): Silent Seeker reads the history of the DOP and WW groups, the
live intake takes the new cards and issued requisites as they come (orders_live.py, D-ORDERS-11); both write by
the SQL of this module (orders_take_card). The module answers the staff commands /dev dep and
/dev ww, written in the group logs. A reply and the command are deleted after `delete_after_s` (the Outbox
action delete: the sender first, then the other accounts).
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from autocash.core.commands import render
from autocash.core.commands.rights import can_run, deny
from autocash.core.logcard import msg_url
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.record import MessageRecord
from autocash.core.telegram.api import RawEvent
from autocash.core.trace.codes import Reason, Status
from autocash.modules.api import Context, EntityDecl, Event, Module, Services
from autocash.modules.orders import (
    orders_banks,
    orders_cassa,
    orders_live,
    orders_paid,
    orders_reactions,
    orders_requests,
    orders_search,
    orders_sheet,
    orders_store,
)
from autocash.modules.orders.orders_store import Found
from autocash.modules.orders.ORS import ORS_args, ORS_stat, ORS_sup
from autocash.modules.players import players_contract as players_store

log = logging.getLogger(__name__)

NAME = "orders"
COMMAND = "dev"
ORDERS_COMMAND = "orders"  # /orders banklist (D-ORDERS-13)
STAT_COMMANDS = ["ors", "stat"]  # the statistics of a kassa (ORS, D-ORDERS-18): both names give the same card
# /rq on | off | (state): the requests to players (D-ORDERS-29); /rq <type> <number>: one by hand (D-ORDERS-30)
RQ_COMMAND = orders_requests.SWITCH
RQ_LIST = 5  # orders shown when the number fits several
RQ_ROLES = frozenset({"admin", "dev"})
RQ_TITLE = "Реквесты игрокам"
ORDERS_HELP = "Команды:\n/orders banklist — банки, которые указывали игроки в выводах (без алиасов)"
MSK = ZoneInfo("Europe/Moscow")  # business time of the project

HELP = ("Команды:\n"
        "/dev dep mel <MelID> [N] — депозиты MelID\n"
        "/dev dep tg <TGID> [N] — депозиты TGID\n"
        "/dev dep player <TGID | MelID | tg:… | mel:… | #игрок> [N] — депозиты всех аккаунтов игрока\n"
        "/dev ww mel|tg|player … [N] — то же для выводов\n"
        "Заявки заносит Silent Seeker: /ss")

DEPOSIT_MARK = {"success": "✅", "rejected": "❌ отклонён", "cancelled": "✖ отменён", "receipt": "🧾 чек",
                "open": "⏳ открыт"}
WITHDRAWAL_MARK = {"success": "✅", "bare_ok": "✅ (без текста)", "fail": "❌", "bare_fail": "❌ (без текста)",
                   "none": "⏳ без итога"}


class OrdersConfig(BaseModel):
    stat_prepare_text: str = "Подготавливаю отчёт по {kassa}..."  # ORS: sent before the card is counted
    stat_all_name: str = "Rucash"  # ORS: the name of the whole project in that text (no kassa given)
    stat_timeout_ms: int = 30000  # ORS: the time the card may be counted (the reports pool cuts at 1 s)
    appeals_source: str = "cashcard"  # ORS: where the appeals come from: cashcard (cards of `sup`) | ts (not yet)
    delete_after_s: float = 300.0  # /dev: the command and its reply are deleted (0: kept)
    list_limit: int = 20  # lines of a reply by default
    list_max: int = 60
    # Live intake (D-ORDERS-11): the bots whose cards are taken (never users of a kassa), the answer of the bot
    # that issues a requisite itself (Top Pay: no cashier).
    bots: list[int] = [7185799444, 7973286850]  # the kassa platform bot, the Polygon coordinator
    integration_heads: list[str] = ["✅ Реквизиты выданы"]
    # The banks of the players (D-ORDERS-13): the notice of a new bank in `logs` and the answers to it.
    bank_new_text: str = orders_banks.NOTICE
    bank_merged_text: str = orders_banks.MERGED
    bank_unknown_text: str = orders_banks.UNKNOWN_ALIAS
    # The paid withdrawals (D-ORDERS-16): the matching runs by itself, a paid card gets the reaction.
    paid_sweep: bool = True
    paid_reaction: str = "💯"
    paid_priority: int = 8  # the Outbox: 1 the highest, 10 the lowest
    # The log of the closed withdrawals in the group wwlogs (D-ORDERS-17); the deposits go after the text.
    paid_log_priority: int = 10
    # A withdrawal older than this (the backfill from 23.11, D-ORDERS-22): its 💯 goes with the lowest priority and
    # no log in wwlogs. None: every one as usual.
    paid_log_from: datetime | None = datetime.fromisoformat("2026-12-01T00:00:00+03:00")
    paid_old_priority: int = 20
    # The Google sheet of the kassas (D-ORDERS-21): the manager of a kassa, the kassa of a cashier (the bot, D-BOT-8).
    sheet_id: str = ""  # the id of the sheet (config/autocash.yaml); "" - not read
    sheet_tab: str = "Все кассы"  # all the kassas
    sheet_every_min: float = 60.0
    # Requests to players (D-ORDERS-28): the words, the templates, the waits.
    requests: orders_requests.RequestsConfig = orders_requests.RequestsConfig()


SWEEP_EVERY_S = 60.0  # the sheet, «новая касса», the paid withdrawals: once a minute, as before D-ORDERS-28


class OrdersModule(Module):
    name: ClassVar[str] = NAME
    migrations: ClassVar[Path | None] = Path(__file__).parent / "orders_migrations"
    subscriptions: ClassVar[list[str]] = [f"command.{COMMAND}", f"command.{ORDERS_COMMAND}",
                                          *(f"command.{c}" for c in STAT_COMMANDS), f"command.{RQ_COMMAND}",
                                          orders_live.CARD, orders_live.REQUISITE, "unknown"]
    commands: ClassVar[list[str]] = [COMMAND, ORDERS_COMMAND, *STAT_COMMANDS, RQ_COMMAND]
    commands_logs_chat: ClassVar[list[str]] = [COMMAND, ORDERS_COMMAND, *STAT_COMMANDS, RQ_COMMAND]
    logs_chat_replies: ClassVar[bool] = True  # an answer to «обнаружен новый банк» (D-ORDERS-13)
    entities: ClassVar[list[EntityDecl]] = [EntityDecl("order", "orders_deposits, orders_withdrawals")]
    config_model: ClassVar[type[BaseModel] | None] = OrdersConfig
    timeout_s: ClassVar[float] = 30.0
    # The watchdog of the requests to players (D-ORDERS-28); the sweeps of D-ORDERS-16/20/21 - every SWEEP_EVERY_S.
    periodic_s: ClassVar[float | None] = 10.0
    reaction_path: ClassVar[bool] = True  # the reactions on the messages of the requests (D-ORDERS-23)

    def __init__(self) -> None:
        super().__init__()
        self._react_bg: set[asyncio.Task[None]] = set()
        self._sweep_next = 0.0

    def reaction(self, event: RawEvent, received: float) -> None:
        task = asyncio.create_task(self._reaction(event))
        self._react_bg.add(task)
        task.add_done_callback(self._react_bg.discard)

    async def _reaction(self, event: RawEvent) -> None:
        try:
            await orders_reactions.on_event(self.svc.db.pool, event)
        except Exception:
            log.exception("orders: the reactions of %s/%s", event.chat_id, event.msg_id)
        try:
            await orders_requests.on_reaction(self.svc, event, self.cfg().requests)  # 🕊 gone: closed (D-ORDERS-28)
        except Exception as exc:
            log.exception("orders: the requests of %s/%s", event.chat_id, event.msg_id)
            self.svc.error("orders.requests", exc=exc, chat_id=event.chat_id, msg_id=event.msg_id)

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    def cfg(self) -> OrdersConfig:
        mod = self.svc.runtime().config.modules.get(NAME)
        return OrdersConfig.model_validate(mod.config if mod is not None else {})

    async def start(self) -> None:
        if await self.svc.db.pool.fetchval("SELECT to_regclass('players_v_links') IS NULL OR "
                                           "to_regclass('rm_v_users') IS NULL"):
            raise RuntimeError("orders needs the modules role_manager and players in `modules` of the configuration")
        self.svc.set_reaction_book(orders_reactions.ReactionBook(self.svc.db.pool))  # D-OBX-17
        # /rq: a new large feature ships off (D-ORDERS-29, D-CORE-1)
        await self.svc.switches.register(RQ_COMMAND, title=RQ_TITLE, default=False, module=orders_requests.MODULE)

    async def periodic(self) -> None:
        cfg = self.cfg()
        if cfg.requests.enabled:  # /rq off: only the requests made by hand are sent (D-ORDERS-30)
            try:
                await orders_requests.tick(self.svc, cfg.requests, manual_only=not self.svc.switches.is_on(RQ_COMMAND))
            except Exception as exc:  # the sweeps below go on
                log.exception("orders: the requests to players")
                self.svc.error("orders.requests", exc=exc)
        now = time.monotonic()
        if now < self._sweep_next:
            return
        self._sweep_next = now + SWEEP_EVERY_S
        await self._sheet(cfg)
        await orders_cassa.announce(self.svc, NAME)  # «новая касса» in logs (D-ORDERS-20)
        if cfg.paid_sweep:
            await orders_paid.sweep(self.svc, NAME, cfg)

    async def _sheet(self, cfg: OrdersConfig) -> None:
        """The sheet of the kassas once in `sheet_every_min` (D-ORDERS-21); a failure - `errors`, a try in 10 min."""
        now = time.monotonic()
        if not cfg.sheet_id or now < getattr(self, "_sheet_next", 0.0):
            return
        try:
            await orders_sheet.sync(self.svc, cfg.sheet_id, cfg.sheet_tab)
            self._sheet_next = now + cfg.sheet_every_min * 60
        except Exception as exc:
            self._sheet_next = now + 600
            log.warning("orders: the sheet of the kassas: %r", exc)
            self.svc.error("orders.sheet", exc=exc)

    # ---- /dev ------------------------------------------------------------------------------------
    def wants(self, record: MessageRecord) -> bool:
        """Of the untyped messages a reply of a person in `logs` (an answer to a notice of a new bank) and an answer in
        a group with a request word (D-ORDERS-28)."""
        if record.msg_type != "unknown":
            return True
        return self._logs_reply(record) or self._request(record)

    def _logs_reply(self, record: MessageRecord) -> bool:
        logs = self.svc.runtime().config.service_chats.logs if self.services is not None else None
        return logs is not None and record.chat_id == logs and record.reply_to is not None

    def _request(self, record: MessageRecord) -> bool:
        return (self.services is not None and self.services.switches.is_on(RQ_COMMAND)
                and orders_requests.wants(record, self.cfg().requests))

    async def handle(self, event: Event, ctx: Context) -> None:
        rec = event.record
        if event.msg_type == "unknown":
            if self._logs_reply(rec):
                if rec.origin == "external" and rec.event == "new":
                    await orders_banks.answer(self.svc, rec, self.cfg())
            elif self._request(rec):
                cfg = self.cfg()
                await orders_requests.capture(self.svc, rec, ctx, cfg.requests, set(cfg.bots))
            return
        if event.msg_type == orders_live.CARD:
            f = await orders_live.take_card(self.svc, rec, set(self.cfg().bots))
            if f is not None and f.get("kind") == "withdrawal" and rec.source == "live" and rec.event == "new":
                await orders_banks.note_withdrawal(self.svc, f, rec.chat_id, rec.msg_id, self.cfg())
            return
        if event.msg_type == orders_live.REQUISITE:
            cfg = self.cfg()
            await orders_live.take_requisite(self.svc, rec, set(cfg.bots), tuple(cfg.integration_heads))
            return
        if event.msg_type == f"command.{RQ_COMMAND}":
            if rec.origin != "system" and rec.source == "live":
                await self._rq(rec, ctx)
            return
        known = (f"command.{COMMAND}", f"command.{ORDERS_COMMAND}", *(f"command.{c}" for c in STAT_COMMANDS))
        if event.msg_type not in known or rec.origin == "system":
            return
        command = event.msg_type.removeprefix("command.")
        rt = self.svc.runtime()
        if not can_run(rt, rec.sender_id, rec.chat_id, command):
            deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, command)  # the chat gets nothing (D-RM-8)
            ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
            return
        cfg = self.cfg()
        args = [str(a) for a in rec.fields.get("args") or []]
        if command in STAT_COMMANDS and args and args[0].lower() == "sup":  # /stat sup [касса] [период] (D-CK-14)
            try:
                parts = await ORS_sup.run(self.svc.db.reports, args[1:], datetime.now(MSK).date())
            except ValueError as exc:
                parts = [str(exc)]
            for n, part in enumerate(parts):
                ctx.reply(part, rule=f"command.{command}.sup" + (f".{n}" if n else ""), kind="command_reply")
            return
        if command in STAT_COMMANDS:  # no players' data in the card: the reply stays
            await self._stat_prepare(rec, args, cfg)
            try:
                text = await ORS_stat.run(self.svc.db.reports, args, datetime.now(MSK).date(), cfg.appeals_source,
                                    cfg.stat_timeout_ms)
            except ValueError as exc:
                text = str(exc)
            ctx.reply(render.clip(text), rule=f"command.{command}", kind="command_reply")
            return
        if command == ORDERS_COMMAND:
            what = args[0].lower() if args else ""
            text = await orders_banks.banklist(self.svc.db.reports) if what == "banklist" else ORDERS_HELP
            ctx.reply(render.clip(text), rule=f"command.{command}", kind="command_reply")
            return
        try:
            text = await self.run(args, cfg)
        except ValueError as exc:
            text = str(exc)
        reply = ctx.reply(render.clip(text), rule=f"command.{COMMAND}", kind="command_reply")
        if cfg.delete_after_s > 0:
            # The reply carries players' data: it and the command go away (D-ORDERS-7, D-OBX-8).
            reply.delete_after_s = cfg.delete_after_s
            ctx.drafts.append(OutboundDraft(
                chat_id=rec.chat_id, text="", rule=f"command.{COMMAND}.delete", kind="command_reply",
                action="delete", target_msg_id=rec.msg_id, not_before_s=cfg.delete_after_s,
                prefer_account=rec.account_id))

    async def _rq(self, rec: MessageRecord, ctx: Context) -> None:
        """/rq on | off | (state): the switch of the requests to players (D-ORDERS-29); /rq <type> <number> - one by
        hand (D-ORDERS-30). Admin and dev."""
        rt = self.svc.runtime()
        if rt.directory.user_role(rec.sender_id) not in RQ_ROLES:
            deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, RQ_COMMAND)  # the chat gets nothing (D-RM-8)
            ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
            return
        args = [str(a) for a in rec.fields.get("args") or []]
        word = args[0].lower() if args else ""
        if word in ("on", "off"):
            changed = await self.svc.switches.set(RQ_COMMAND, word == "on", rec.sender_id)  # the card: the registry's
            text = rq_state(self.svc, "" if changed else "уже ")
        elif word == "":
            text = rq_state(self.svc)
        else:
            await self._rq_ask(rec, ctx, args)
            return
        ctx.reply(text, rule=f"command.{RQ_COMMAND}", kind="command_reply")

    async def _rq_ask(self, rec: MessageRecord, ctx: Context, args: list[str]) -> None:
        """/rq <type> <number> [MelID | TGID] [депозит | вывод], the type first or last (D-ORDERS-30)."""
        cfg = self.cfg()
        rule = f"command.{RQ_COMMAND}"

        def answer(text: str, private: bool = False) -> None:
            reply = ctx.reply(render.clip(text), rule=rule, kind="command_reply")
            if private and cfg.delete_after_s > 0:  # players' data, as /dev (D-ORDERS-7)
                reply.delete_after_s = cfg.delete_after_s

        parsed = orders_requests.command(args, cfg.requests.aliases)
        if parsed is None:
            answer(RQ_HELP)
            return
        kind, rest = parsed
        sides = {RQ_KINDS[a.lower()] for a in rest if a.lower() in RQ_KINDS}
        rest = [a for a in rest if a.lower() not in RQ_KINDS]
        player = rest[1] if len(rest) == 2 else None
        if not 1 <= len(rest) <= 2 or len(sides) > 1 or (player is not None and not player.isdigit()):
            answer(RQ_HELP)
            return
        if not cfg.requests.enabled:
            answer("❌ Реквесты выключены в конфигурации (requests.enabled).")
            return
        number, pool = rest[0], self.svc.db.pool
        found = orders_search.distinct(await orders_search.find(pool, number, player=player,
                                                                kind=next(iter(sides), None)))
        if not found:
            answer(f"❌ Заявка {number} не найдена" + (f" у игрока {player}" if player else ""))
            return
        if len(found) > 1:
            answer(_rq_choice(number, orders_requests.NAMES[kind], found), private=True)
            return
        order = found[0]
        if order.tg_id is None:
            answer(f"❌ {_order_name(order)}: на карточке нет TGID игрока, отправить некому")
            return
        card = await orders_requests.card_of(self.svc, order)
        assert rec.sender_id is not None  # an admin or a dev
        async with ctx.tx() as conn:
            rid, state = await orders_requests.ask(self.svc, conn, order, kind, rec.sender_id, card)
            answer(_rq_answer(order, orders_requests.NAMES[kind], state, dove=card[1] is not None))
        if ctx.tx_state == "committed" and state == "new":
            orders_requests.announce(self.svc, rid, kind, order.kind, order.order_id, rec.sender_id, order.chat_id,
                                     card[0])

    async def _stat_prepare(self, rec: MessageRecord, args: list[str], cfg: OrdersConfig) -> None:
        """«Подготавливаю отчёт по КАССА...» goes out at once, before the card is counted (ORS, D-ORDERS-18)."""
        if self.svc.outbox is None:
            return
        try:
            q = ORS_args.parse(args, datetime.now(MSK).date())
        except ValueError:
            return  # the card itself tells what is wrong with the arguments
        text = cfg.stat_prepare_text.format(kassa=q.kassa or cfg.stat_all_name)
        await self.svc.outbox(OutboundDraft(chat_id=rec.chat_id, text=text, rule=f"command.{COMMAND}.prepare",
                                            kind="command_reply", reply_to=rec.msg_id,
                                            dedup_key=f"stat-prepare:{rec.chat_id}:{rec.msg_id}"), NAME)

    async def run(self, args: list[str], cfg: OrdersConfig) -> str:
        if not args:
            return HELP
        what = args[0].lower()
        if what in ("dep", "ww"):
            return await self._orders(what, args[1:], cfg)
        raise ValueError(f"Неизвестная команда /dev {args[0]}.\n{HELP}")

    async def _orders(self, what: str, args: list[str], cfg: OrdersConfig) -> str:
        if len(args) < 2 or args[0].lower() not in ("mel", "tg", "player"):
            raise ValueError(f"Формат: /dev {what} mel|tg|player <идентификатор> [N]")
        by, ident = args[0].lower(), args[1]
        limit = min(int(args[2]), cfg.list_max) if len(args) > 2 and args[2].isdigit() else cfg.list_limit
        db = self.svc.db.reports
        if by == "mel":
            tgs, mels, title = [], [ident], f"MelID {ident}"
        elif by == "tg":
            if not ident.isdigit():
                raise ValueError("TGID — число.")
            tgs, mels, title = [int(ident)], [], f"TGID {ident}"
        else:
            found = await players_store.resolve(db, ident)
            if found.ambiguous:
                return (f"«{ident}» есть у нескольких игроков (#{', #'.join(map(str, found.ambiguous))}). "
                        f"Уточните: tg:{ident}, mel:{ident} или #игрок.")
            if found.player_id is None:
                return f"Игрок «{ident}» не найден."
            ids = await players_store.idents(db, found.player_id)
            tgs, mels = [int(t) for t in ids["tg"]], ids["mel"]
            title = f"игрока #{found.player_id} (TGID {len(tgs)}, MelID {len(mels)})"
        if what == "dep":
            deps = await orders_store.deposits(db, tgs, mels, limit)
            keys = [str(r["deposit_id"]) for r in deps.rows]
            reqs = await orders_requests.of_orders(db, "dep", keys)
            return _deposits_text(title, deps, by, [reqs.get(k, []) for k in keys])
        wws = await orders_store.withdrawals(db, tgs, mels, limit)
        keys = await orders_requests.ww_orders(db, wws.rows)
        reqs = await orders_requests.of_orders(db, "ww", keys)
        return _withdrawals_text(title, wws, by, [reqs.get(k, []) for k in keys])


# ---- texts -----------------------------------------------------------------------------------------------
def _money(x: Any) -> str:
    if x is None:
        return "—"
    v = float(x)
    text = f"{v:,.0f}" if v == int(v) else f"{v:,.2f}"
    return text.replace(",", " ")


def _when(dt: datetime | None) -> str:
    return dt.astimezone(MSK).strftime("%d.%m.%y %H:%M") if dt is not None else "—"


def _period(found: Found) -> str:
    if found.first is None:
        return ""
    return f"\nс {_when(found.first)} по {_when(found.last)} (МСК)"


RQ_HELP = ("/rq on — включить реквесты игрокам (только заявки, появившиеся после включения)\n"
           "/rq off — выключить\n/rq — состояние\n"
           "/rq <тип> <номер> — отправить реквест по одной заявке, работает и при выключенных "
           "(можно и /rq <номер> <тип>)\n"
           "Тип: видео, выписка, чек, почта, разделение чека, реквизиты\n"
           "Номер: Deposit ID, код вывода или ссылка на карточку\n"
           "Подошло несколько заявок — добавьте MelID или TGID игрока: /rq видео sj6q 5550001234; "
           "или слово депозит / вывод")
RQ_KINDS = {"депозит": orders_search.DEPOSIT, "вывод": orders_search.WITHDRAWAL}


def _order_name(o: orders_search.Order) -> str:
    return f"{'Депозит' if o.kind == orders_search.DEPOSIT else 'Вывод'} {o.number}"


def _order_line(o: orders_search.Order) -> str:
    marks = DEPOSIT_MARK if o.kind == orders_search.DEPOSIT else WITHDRAWAL_MARK
    parts = [_order_name(o), _when(o.at), f"{_money(o.amount)} ₽", marks.get(o.status, o.status),
             f"MelID {o.mel_id or '—'}", f"TGID {o.tg_id or '—'}", o.kassa or "", msg_url(o.chat_id, o.msg_id) or ""]
    return " · ".join(p for p in parts if p)


def _rq_choice(number: str, name: str, found: list[orders_search.Order]) -> str:
    lines = [f"⚠️ {number}: подходит заявок — {len(found)}. Реквест не отправлен, уточните:"]
    lines += [f"{n}. {_order_line(o)}" for n, o in enumerate(found[:RQ_LIST], 1)]
    if len(found) > RQ_LIST:
        lines.append(f"… и ещё {len(found) - RQ_LIST}, показаны последние")
    top = found[0]
    if len({o.kind for o in found}) > 1 and len({o.mel_id for o in found}) == 1:
        lines.append(f"Например: /rq {name} {number} вывод")
    else:
        lines.append(f"Например: /rq {name} {number} {top.mel_id or top.tg_id or '<MelID>'}")
    return "\n".join(lines)


def _rq_answer(o: orders_search.Order, name: str, state: str, dove: bool) -> str:
    order = f"{_order_name(o)} от {_when(o.at)}" + (f", {o.kassa}" if o.kassa else "")
    if state == "waiting":
        return f"⚠️ Реквест {name} уже отправлен, ждёт ответа. {order}"
    if state in ("requested", "sending"):
        return f"⚠️ Реквест {name} уже отправляется. {order}"
    tail = "" if dove else "\n🕊 не будет: карточки нет у аккаунтов пула, после отправки реквест закроется сам"
    return f"✅ Реквест {name} отправляется, итог — в logs. {order}{tail}"


def rq_state(svc: Services, already: str = "") -> str:
    """«Реквесты игрокам: включены с 21.12.2026 14:05 МСК» (or «выключены …»)."""
    on, since = svc.switches.is_on(RQ_COMMAND), svc.switches.since(RQ_COMMAND)
    when = f" с {since.astimezone(MSK):%d.%m.%Y %H:%M} МСК" if since is not None else ""
    return f"{RQ_TITLE}: {already}{'включены' if on else 'выключены'}{when}"


def _requests(requests: list[list[Any]] | None, n: int) -> list[str]:
    """The requests to the player of the n-th order (D-ORDERS-28)."""
    return orders_requests.lines(requests[n], _when) if requests is not None and n < len(requests) else []


def _deposits_text(title: str, found: Found, by: str, requests: list[list[Any]] | None = None) -> str:
    if not found.total:
        return f"Депозитов {title} нет."
    parts = []
    for status in ("success", "rejected", "cancelled", "receipt", "open"):
        n, s = found.by_status.get(status, (0, 0.0))
        if n:
            money = f" на {_money(s)} ₽" if status == "success" else ""
            parts.append(f"{DEPOSIT_MARK[status].split()[0]} {n}{money}")
    lines = [f"Депозиты {title}: {found.total} · " + " · ".join(parts) + _period(found)]
    for n, r in enumerate(found.rows):
        who = []
        if by != "mel":
            who.append(f"mel {r['mel_id'] or '—'}")
        if by != "tg":
            who.append(f"tg {r['tg_id'] or '—'}")
        amount = r["receipt_amount"] if r["status"] == "success" and r["receipt_amount"] is not None else r["amount"]
        mark = DEPOSIT_MARK.get(r["status"], r["status"])
        if r["status"] in ("cancelled", "rejected") and r["cancel_reason"]:
            mark += f" ({r['cancel_reason'][:40]})"
        lines.append(f"• {_when(r['created_at'])} #{r['deposit_id']} · {r['title'] or r['chat_id']} · "
                     f"{_money(amount)} · {mark} · " + ", ".join(who))
        lines += _requests(requests, n)
    if found.total > len(found.rows):
        lines.append(f"… и ещё {found.total - len(found.rows)}")
    return "\n".join(lines)


def _withdrawals_text(title: str, found: Found, by: str, requests: list[list[Any]] | None = None) -> str:
    if not found.total:
        return f"Выводов {title} нет."
    ok = [found.by_status.get(s, (0, 0.0)) for s in ("success", "bare_ok")]
    bad = sum(found.by_status.get(s, (0, 0.0))[0] for s in ("fail", "bare_fail"))
    none = found.by_status.get("none", (0, 0.0))[0]
    head = f"Выводы {title}: {found.total} · ✅ {ok[0][0] + ok[1][0]} на {_money(ok[0][1] + ok[1][1])} ₽"
    head += (f" · ❌ {bad}" if bad else "") + (f" · ⏳ {none}" if none else "")
    lines = [head + _period(found)]
    for n, r in enumerate(found.rows):
        who = []
        if by != "mel":
            who.append(f"mel {r['mel_id'] or '—'}")
        if by != "tg":
            who.append(f"tg {r['tg_id'] or '—'}")
        mark = WITHDRAWAL_MARK.get(r["result"], r["result"])
        if r["result"] == "fail" and r["result_text"]:
            mark += f" {r['result_text'][:50]}"
        lines.append(f"• {_when(r['created_at'])} · {r['title'] or r['chat_id']} · {_money(r['amount'])} · {mark} · "
                     + ", ".join(who))
        lines += _requests(requests, n)
    if found.total > len(found.rows):
        lines.append(f"… и ещё {found.total - len(found.rows)}")
    return "\n".join(lines)
