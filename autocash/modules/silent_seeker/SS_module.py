"""SS: Silent Seeker - a manual, quiet scan of the whole history of the DOP and WW groups into orders.

`/ss scan` starts it (SS_readme.md, D-SS-1..6): every group with the role dop / ww (Role Manager) or, without
a role, with such a title, where an account of the pool is a member, is read from its first message to the
last, a page at a time, at 30 % of the standard read limit of the account (SS_scanner.py). The cards of the
platform bot are written into orders by its own SQL (orders_apply): deposits and withdrawals. Nothing is
written to the DOP / WW groups; the end of a scan is told to `logs`.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel, Field

from autocash.core.commands import render
from autocash.core.commands.rights import can_run, deny
from autocash.core.trace.codes import Reason, Status
from autocash.modules.api import Context, Event, Module, Services
from autocash.modules.silent_seeker.SS_scanner import Scanner, when

log = logging.getLogger(__name__)

PREFIX = "SS"
NAME = "silent_seeker"
COMMAND = "ss"
HELP = ("Silent Seeker — тихий скан истории групп DOP и WW в заявки (orders):\n"
        "/ss scan — начать или продолжить (с места остановки; открытые заявки последних дней перечитываются)\n"
        "/ss scan full — прочитать всю историю заново\n"
        "/ss stop — остановить (прогресс сохраняется)\n"
        "/ss — состояние")


class SSConfig(BaseModel):
    share: float = Field(default=0.3, gt=0, le=1)  # of the standard read limit of an account (D-SS-2)
    page: int = Field(default=100, ge=1, le=100)  # messages per getHistory (100: the maximum of Telegram)
    min_interval_s: float = Field(default=1.0, ge=0)  # floor between pages of one account
    roles: list[str] = ["dop", "ww"]  # group roles scanned
    # Groups without a role in Role Manager are taken by their title (knowledge/cashiers.md, withdrawals.md §11).
    dop_titles: list[str] = [r"(?i)\bdop\b"]
    ww_titles: list[str] = [r"(?i)\bww\b", r"(?i)вывод", r"(?i)withdraw"]
    bots: list[int] = [7185799444, 7973286850]  # the kassa platform bot, the Polygon coordinator
    refresh_days: int = 3  # /ss scan (not full) reads again open cards of so many last days
    flood_extra: float = Field(default=1.5, ge=1)  # a FloodWait rests the account this many times longer
    flood_recovery_s: float = 600.0  # the slower tempo after a FloodWait lasts this long
    error_pause_s: float = 60.0
    max_errors: int = 3  # errors in a row: the chat is left (state error, /ss shows it)
    statement_timeout_ms: int = 30000  # of the write of one page
    settle: bool = True  # after a scan: users, cashiers, pairs TGID - MelID, players (as orders, D-SS-5)
    # The answer of the bot to a requisite of a cashier (knowledge/cashiers.md §3, D-ORDERS-10).
    requisite_heads: list[str] = ["Реквизиты успешно отправлены"]
    integration_heads: list[str] = ["✅ Реквизиты выданы"]  # Top Pay: the bot answers the request card itself
    exclude_tg: list[int] = []
    # Where the memory of the scan is kept between restarts (SS_memory, D-SS-8); empty: SS_cache in the module folder.
    memory_dir: str = ""


class SilentSeekerModule(Module):
    name: ClassVar[str] = NAME
    migrations: ClassVar[Path | None] = Path(__file__).parent / "SS_migrations"
    subscriptions: ClassVar[list[str]] = [f"command.{COMMAND}"]
    commands: ClassVar[list[str]] = [COMMAND]
    commands_logs_chat: ClassVar[list[str]] = [COMMAND]
    config_model: ClassVar[type[BaseModel] | None] = SSConfig
    periodic_s: ClassVar[float | None] = 0.5  # the scanner paces itself (SSConfig.share)
    timeout_s: ClassVar[float] = 60.0

    def __init__(self) -> None:
        self.scanner = Scanner(self)

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    def cfg(self) -> SSConfig:
        mod = self.svc.runtime().config.modules.get(NAME)
        return SSConfig.model_validate(mod.config if mod is not None else {})

    async def start(self) -> None:
        if await self.svc.db.pool.fetchval("SELECT to_regclass('orders_deposits') IS NULL"):
            raise RuntimeError("silent_seeker needs the module orders in `modules` of the configuration")
        await self.scanner.restore()

    async def periodic(self) -> None:
        await self.scanner.tick(self.cfg())

    # ---- /ss -----------------------------------------------------------------------------------------
    async def handle(self, event: Event, ctx: Context) -> None:
        rec = event.record
        if event.msg_type != f"command.{COMMAND}" or not event.external:
            return
        rt = self.svc.runtime()
        if not can_run(rt, rec.sender_id, rec.chat_id, COMMAND):
            deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, COMMAND)  # the chat gets nothing (D-RM-8)
            ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
            return
        args = [str(a).lower() for a in rec.fields.get("args") or []]
        try:
            text = await self.run(args, rec.sender_id)
        except ValueError as exc:
            text = str(exc)
        ctx.reply(render.clip(text), rule=f"command.{COMMAND}", kind="command_reply")

    async def run(self, args: list[str], author: int | None) -> str:
        cfg = self.cfg()
        what = args[0] if args else "status"
        if what == "scan":
            full = len(args) > 1 and args[1] == "full"
            if len(args) > 1 and not full:
                raise ValueError("Формат: /ss scan [full]")
            run_id, chats = await self.scanner.begin(cfg, author, full)
            dop = sum(1 for c in chats if c["role"] == "dop")
            log.info("SS: run %s started by %s (%s), %d chats", run_id, author, "full" if full else "resume",
                     len(chats))
            return (f"SS: сканирование #{run_id} начато — чатов {len(chats)} (DOP {dop}, WW {len(chats) - dop}).\n"
                    f"Темп: страница из {cfg.page} сообщений раз в {self.scanner.base_interval(cfg):.0f} с на аккаунт "
                    f"({cfg.share:.0%} лимита чтений). Итог придёт в logs.")
        if what == "stop":
            stopped = await self.scanner.stop()
            if stopped is None:
                return "SS: сканирование не идёт."
            log.info("SS: run %s stopped by %s", stopped, author)
            return f"SS: сканирование #{stopped} остановлено, прогресс сохранён. /ss scan — продолжить."
        if what == "status":
            return await self.status(cfg)
        raise ValueError(f"Неизвестная команда /ss {what}.\n{HELP}")

    async def status(self, cfg: SSConfig) -> str:
        db = self.svc.db.reports
        run = await db.fetchrow("SELECT * FROM ss_runs ORDER BY run_id DESC LIMIT 1")
        if run is None:
            return f"SS: сканирований ещё не было.\n{HELP}"
        chats = await db.fetch("SELECT * FROM ss_chats WHERE run_id = $1 ORDER BY chat_id", run["run_id"])
        by: dict[str, int] = {}
        for c in chats:
            by[c["state"]] = by.get(c["state"], 0) + 1
        state = {"queued": "в очереди", "running": "идёт", "stopped": "остановлено",
                 "done": "завершено"}[run["state"]]
        lines = [f"SS: сканирование #{run['run_id']} ({'вся история' if run['mode'] == 'full' else 'продолжение'}) — "
                 f"{state}; начато {when(run['started_at'])}"
                 + (f", закончено {when(run['finished_at'])}" if run["finished_at"] else "") + " (МСК)",
                 f"Чаты: готово {by.get('done', 0)} из {len(chats)}"
                 + (f", ждут {by.get('wait', 0) + by.get('scan', 0)}" if by.get("wait", 0) + by.get("scan", 0) else "")
                 + (f", с ошибкой {by['error']}" if by.get("error") else ""),
                 f"Прочитано: страниц {run['pages']}, сообщений {run['messages']}, карточек {run['cards']}; "
                 f"FloodWait {run['floods']}"]
        if run["state"] == "running":
            now = time.monotonic()
            busy = [j for j in self.scanner.jobs.values() if j.last_msg_id > 0]
            if busy:
                lines.append("Сейчас: " + ", ".join(f"{j.title or j.chat_id} (до id {j.last_msg_id})"
                                                    for j in busy[:3]))
            slow = [f"{a} ×{s:.0f}" for a, s in self.scanner.slow.items() if s > 1]
            rest = [a for a, t in self.scanner.next_at.items() if t - now > 60]
            lines.append(f"Темп: страница раз в {self.scanner.base_interval(cfg):.0f} с на аккаунт "
                         f"({cfg.share:.0%} лимита чтений)" + (f"; замедлены после FloodWait: {', '.join(slow)}"
                                                              if slow else "")
                         + (f"; отдыхают: {', '.join(map(str, rest))}" if rest else ""))
        for c in [c for c in chats if c["state"] == "error"][:5]:
            lines.append(f"✖ {c['title'] or c['chat_id']}: {c['last_error']}")
        top = sorted((c for c in chats if c["cards"]), key=lambda c: -int(c["cards"]))[:5]
        if top:
            lines.append("Больше всего карточек: " + ", ".join(
                f"{c['title'] or c['chat_id']} {c['cards']}" for c in top))
        return "\n".join(lines)
