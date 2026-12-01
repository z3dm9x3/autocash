"""orders: the module "orders" - deposits and withdrawals of the kassas (orders_readme.md, D-ORDERS-1..7).

The cards come only from Telegram (D-INDEP-1): Silent Seeker reads the history of the DOP and WW groups, the
live intake takes the new cards and issued requisites as they come (orders_live.py, D-ORDERS-11); both write by
the SQL of this module (orders_take_card). The module answers the staff commands /dev dep and
/dev ww, written in the group logs. A reply and the command are deleted after `delete_after_s` (the Outbox
action delete: the sender first, then the other accounts).
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from autocash.core.commands import render
from autocash.core.commands.rights import can_run, deny
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.trace.codes import Reason, Status
from autocash.modules.api import Context, EntityDecl, Event, Module, Services
from autocash.modules.orders import orders_live, orders_store
from autocash.modules.orders.orders_store import Found
from autocash.modules.players import players_store

log = logging.getLogger(__name__)

NAME = "orders"
COMMAND = "dev"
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
    delete_after_s: float = 300.0  # /dev: the command and its reply are deleted (0: kept)
    list_limit: int = 20  # lines of a reply by default
    list_max: int = 60
    # Live intake (D-ORDERS-11): the bots whose cards are taken (never users of a kassa), the answer of the bot
    # that issues a requisite itself (Top Pay: no cashier).
    bots: list[int] = [7185799444, 7973286850]  # the kassa platform bot, the Polygon coordinator
    integration_heads: list[str] = ["✅ Реквизиты выданы"]


class OrdersModule(Module):
    name: ClassVar[str] = NAME
    migrations: ClassVar[Path | None] = Path(__file__).parent / "orders_migrations"
    subscriptions: ClassVar[list[str]] = [f"command.{COMMAND}", orders_live.CARD, orders_live.REQUISITE]
    commands: ClassVar[list[str]] = [COMMAND]
    commands_logs_chat: ClassVar[list[str]] = [COMMAND]
    entities: ClassVar[list[EntityDecl]] = [EntityDecl("order", "orders_deposits, orders_withdrawals")]
    config_model: ClassVar[type[BaseModel] | None] = OrdersConfig
    timeout_s: ClassVar[float] = 30.0

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    def cfg(self) -> OrdersConfig:
        mod = self.svc.runtime().config.modules.get(NAME)
        return OrdersConfig.model_validate(mod.config if mod is not None else {})

    async def start(self) -> None:
        if await self.svc.db.pool.fetchval("SELECT to_regclass('players_links') IS NULL OR "
                                           "to_regclass('rm_users') IS NULL"):
            raise RuntimeError("orders needs the modules role_manager and players in `modules` of the configuration")

    # ---- /dev ------------------------------------------------------------------------------------
    async def handle(self, event: Event, ctx: Context) -> None:
        rec = event.record
        if event.msg_type == orders_live.CARD:
            await orders_live.take_card(self.svc, rec, set(self.cfg().bots))
            return
        if event.msg_type == orders_live.REQUISITE:
            cfg = self.cfg()
            await orders_live.take_requisite(self.svc, rec, set(cfg.bots), tuple(cfg.integration_heads))
            return
        if event.msg_type != f"command.{COMMAND}" or not event.external:
            return
        rt = self.svc.runtime()
        if not can_run(rt, rec.sender_id, rec.chat_id, COMMAND):
            deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, COMMAND)  # the chat gets nothing (D-RM-8)
            ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
            return
        cfg = self.cfg()
        args = [str(a) for a in rec.fields.get("args") or []]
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
            return _deposits_text(title, await orders_store.deposits(db, tgs, mels, limit), by)
        return _withdrawals_text(title, await orders_store.withdrawals(db, tgs, mels, limit), by)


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


def _deposits_text(title: str, found: Found, by: str) -> str:
    if not found.total:
        return f"Депозитов {title} нет."
    parts = []
    for status in ("success", "rejected", "cancelled", "receipt", "open"):
        n, s = found.by_status.get(status, (0, 0.0))
        if n:
            money = f" на {_money(s)} ₽" if status == "success" else ""
            parts.append(f"{DEPOSIT_MARK[status].split()[0]} {n}{money}")
    lines = [f"Депозиты {title}: {found.total} · " + " · ".join(parts) + _period(found)]
    for r in found.rows:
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
    if found.total > len(found.rows):
        lines.append(f"… и ещё {found.total - len(found.rows)}")
    return "\n".join(lines)


def _withdrawals_text(title: str, found: Found, by: str) -> str:
    if not found.total:
        return f"Выводов {title} нет."
    ok = [found.by_status.get(s, (0, 0.0)) for s in ("success", "bare_ok")]
    bad = sum(found.by_status.get(s, (0, 0.0))[0] for s in ("fail", "bare_fail"))
    none = found.by_status.get("none", (0, 0.0))[0]
    head = f"Выводы {title}: {found.total} · ✅ {ok[0][0] + ok[1][0]} на {_money(ok[0][1] + ok[1][1])} ₽"
    head += (f" · ❌ {bad}" if bad else "") + (f" · ⏳ {none}" if none else "")
    lines = [head + _period(found)]
    for r in found.rows:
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
    if found.total > len(found.rows):
        lines.append(f"… и ещё {found.total - len(found.rows)}")
    return "\n".join(lines)
