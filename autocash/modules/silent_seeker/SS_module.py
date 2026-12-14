"""SS: Silent Seeker - a manual, quiet scan of the whole history of the DOP and WW groups into orders.

`/ss scan` starts it (SS_readme.md, D-SS-1..6): every group with the role dop / ww (Role Manager) or, without
a role, with such a title, where an account of the pool is a member, is read from its first message to the
last, a page at a time, at 30 % of the standard read limit of the account (SS_scanner.py). The cards of the
platform bot are written into orders by its own SQL (orders_apply): deposits and withdrawals. Nothing is
written to the DOP / WW groups; the end of a scan is told to `logs`.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel, Field

from autocash.core.commands import render
from autocash.core.commands.rights import can_run, deny
from autocash.core.trace.codes import Reason, Status
from autocash.modules.api import Context, Event, Module, Services
from autocash.modules.silent_seeker.SS_check import Checker
from autocash.modules.silent_seeker.SS_history import History, logs_card, parse
from autocash.modules.silent_seeker.SS_scanner import Scanner, when

log = logging.getLogger(__name__)

PREFIX = "SS"
NAME = "silent_seeker"
COMMAND = "ss"
HELP = ("Silent Seeker — тихий скан истории групп DOP и WW в заявки (orders):\n"
        "/ss scan — начать или продолжить (с места остановки; открытые заявки последних дней перечитываются)\n"
        "/ss scan dop|ww — только группы этой роли (можно несколько: /ss scan dop ww)\n"
        "/ss scan full [роль] — прочитать всю историю заново\n"
        "/ss scan back — дочитать более старые сообщения, найденные ночной проверкой границ\n"
        "/ss stop — остановить (прогресс сохраняется)\n"
        "/ss — состояние")
SCAN = "scan"  # /scan (D-SS-11): admin and dev only
SCAN_ROLES = frozenset({"admin", "dev"})
HISTORY = "history"  # /history <TGID> (D-SS-13): admin and dev only, SCAN_ROLES
SCAN_HELP = ("/scan — эта группа от границ прочитанного, /scan full — эта группа целиком\n"
             "/scan all [full] — все группы аккаунта (кроме роли other)\n"
             "/scan <роль> [full] — группы этой роли (dop, ww, failcheck, sup, …)\n"
             "Кассы (dop, ww, polygon) — карточки в заявки; остальные роли — все сообщения в базу. "
             "/ss — состояние, /ss stop — остановить.")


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
    # The daily check of the borders and the reading back (SS_check.py, D-SS-10). All times are Moscow time.
    check_enabled: bool = True
    check_at: str = "00:00"  # the check starts at this time every day
    check_per_minute: float = Field(default=5.0, gt=0)  # requests a minute of one account
    check_wait_scan_h: float = 6.0  # a scan that runs at that hour is waited for this long, then the day is skipped
    back_night_until: str = "07:00"  # the reading back goes at `share` until this time, then at `back_day_share`
    back_day_share: float = Field(default=0.10, gt=0, le=1)
    # /history (SS_history.py, D-SS-13): pages a minute of the account that reads, and the most messages in a file.
    history_per_minute: float = Field(default=3.0, gt=0)
    history_max: int = Field(default=2000, ge=1, le=20000)


class SilentSeekerModule(Module):
    name: ClassVar[str] = NAME
    migrations: ClassVar[Path | None] = Path(__file__).parent / "SS_migrations"
    subscriptions: ClassVar[list[str]] = [f"command.{COMMAND}", f"command.{SCAN}", f"command.{HISTORY}"]
    commands: ClassVar[list[str]] = [COMMAND, SCAN, HISTORY]
    commands_logs_chat: ClassVar[list[str]] = [COMMAND, SCAN, HISTORY]
    commands_any_chat: ClassVar[list[str]] = [SCAN, HISTORY]  # in a group that is not read: the answer says why
    config_model: ClassVar[type[BaseModel] | None] = SSConfig
    periodic_s: ClassVar[float | None] = 0.5  # the scanner paces itself (SSConfig.share)
    timeout_s: ClassVar[float] = 60.0

    def __init__(self) -> None:
        self.scanner = Scanner(self)
        self.checker = Checker(self)  # the daily check of the borders (D-SS-10)
        self.history = History(self)  # /history (D-SS-13)

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    def cfg(self) -> SSConfig:
        mod = self.svc.runtime().config.modules.get(NAME)
        return SSConfig.model_validate(mod.config if mod is not None else {})

    async def start(self) -> None:
        if await self.svc.db.pool.fetchval("SELECT to_regclass('orders_v_deposits') IS NULL"):
            raise RuntimeError("silent_seeker needs the module orders in `modules` of the configuration")
        await self.scanner.restore()

    async def periodic(self) -> None:
        cfg = self.cfg()
        await self.scanner.tick(cfg)
        await self.checker.tick(cfg)
        await self._gets()

    async def _gets(self) -> None:
        """SS get (D-SS-12, SS_cli): the files of a chat whose name ends with the extension, found in its history of
        the last `days`, are saved to the folder - read by an account of the pool that is in the chat."""
        pool = self.svc.db.pool
        row = await pool.fetchrow("UPDATE ss_gets SET state = 'running' WHERE id = (SELECT id FROM ss_gets "
                                  "WHERE state = 'queued' ORDER BY id LIMIT 1) RETURNING *")
        if row is None:
            return
        result, state = "", "done"
        try:
            members = self.svc.chats().get(int(row["chat_id"]))
            read, download = self.svc.read_dialog, self.svc.download
            if not members or not members[0] or read is None or download is None:
                raise RuntimeError("no account of the pool is in the chat")
            account = members[0][0]
            since = datetime.now(UTC) - timedelta(days=float(row["days"]))
            events = await read(account, int(row["chat_id"]), since, 5000)
            ext = str(row["ext"]).lower()
            files = [e for e in events if (e.file_name or "").lower().endswith(ext)]
            folder = Path(str(row["dir"]))
            await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
            saved = []
            for e in files:
                name = f"{e.msg_id}_{e.file_name}"
                got = await download(account, int(row["chat_id"]), e.msg_id, str(folder / name))
                if got:
                    saved.append(got)
            result = f"messages {len(events)}, files {len(files)}, saved: " + "; ".join(saved)
        except Exception as exc:  # the row tells it; SS goes on
            state, result = "failed", repr(exc)[:500]
            log.warning("SS: get %s failed", row["id"], exc_info=True)
        await pool.execute("UPDATE ss_gets SET state = $2, result = $3, done_at = now() WHERE id = $1",
                           row["id"], state, result)

    # ---- /ss -----------------------------------------------------------------------------------------
    async def handle(self, event: Event, ctx: Context) -> None:
        rec = event.record
        if event.msg_type == f"command.{SCAN}" and rec.origin != "system":
            await self.scan_command(event, ctx)
            return
        if event.msg_type == f"command.{HISTORY}" and rec.origin != "system":
            await self.history_command(event, ctx)
            return
        if event.msg_type != f"command.{COMMAND}" or rec.origin == "system":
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

    async def history_command(self, event: Event, ctx: Context) -> None:
        """/history <TGID> [N] (D-SS-13): the dialog of the account that got the command with the person, as a file."""
        rec = event.record
        rt = self.svc.runtime()
        if rt.directory.user_role(rec.sender_id) not in SCAN_ROLES:
            deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, HISTORY)  # the chat gets nothing (D-RM-8)
            ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
            return
        cfg = self.cfg()
        args = [str(a).lower() for a in rec.fields.get("args") or []]
        # The answer goes to the chat of the command, but never into the dialog of a player (the operator who writes
        # from the account itself may be in it): then it goes to `logs`.
        player_dialog = rec.chat_id > 0 and rec.chat_id != rec.sender_id
        chat = rt.config.service_chats.logs if player_dialog else rec.chat_id
        account: int | None = None
        tgid = 0
        try:
            tgid, limit = parse(args, cfg.history_max)
            account = self.history.reader(rec.sender_id, rec.account_id)
            if account is None:
                raise ValueError("Нет активного аккаунта пула, который мог бы прочитать диалог.")
            text = self.history.start(cfg, account, tgid, limit, chat, None if player_dialog else rec.msg_id,
                                      f"{account}:{tgid}:{rec.chat_id}:{rec.msg_id}")
        except ValueError as exc:
            text, account = str(exc), None
        if player_dialog:
            self.svc.notify(logs_card(account, tgid, rec.sender_id, rec.chat_id) if account is not None else text)
            return
        ctx.reply(render.clip(text), rule=f"command.{HISTORY}", kind="command_reply")

    async def scan_command(self, event: Event, ctx: Context) -> None:
        rec = event.record
        rt = self.svc.runtime()
        if rt.directory.user_role(rec.sender_id) not in SCAN_ROLES:
            deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, SCAN)  # the chat gets nothing (D-RM-8)
            ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
            return
        args = [str(a).lower() for a in rec.fields.get("args") or []]
        logs = rec.chat_id in (rt.config.service_chats.logs, rt.config.service_chats.debug)
        try:
            text = await self.scan(args, rec.sender_id, rec.chat_id, rec.account_id, logs, rec.msg_id)
        except ValueError as exc:
            text = str(exc)
        ctx.reply(render.clip(text), rule=f"command.{SCAN}", kind="command_reply")

    async def scan(self, args: list[str], author: int | None, chat_id: int, account: int | None,
                   logs: bool = False, msg_id: int | None = None) -> str:
        """/scan [all | role …] [full] (D-SS-11): read by the account that got the command; borders are kept unless
        `full`. Without `all` or a role: this group (not in `logs`)."""
        cfg = self.cfg()
        full = "full" in args
        words = [w for w in args if w != "full"]
        if words in (["help"], ["?"]):
            return SCAN_HELP
        everything = "all" in words
        roles = [w for w in words if w != "all"]
        known = set(self.svc.runtime().directory.roles_of("group")) - {"other"}
        unknown = [w for w in roles if w not in known]
        if unknown or (everything and roles):
            raise ValueError(f"Формат: /scan [all | роль] [full] (неизвестно: {', '.join(unknown) or 'all с ролью'})."
                             f"\nРоли: {', '.join(sorted(known))}.\n{SCAN_HELP}")
        chat: int | None = None
        if not everything and not roles:
            if logs or chat_id > 0:
                raise ValueError(f"Здесь /scan без аргументов не работает: укажите all или роль.\n{SCAN_HELP}")
            chat = chat_id
        mapped = ["dop" if r == "polygon" else r for r in roles]  # Polygon is read as dop (D-RM-22)
        run_id, chats = await self.scanner.begin(cfg, author, full, roles=roles + mapped if roles else None,
                                                 any_role=True, chat=chat, account=account)
        if msg_id is not None:  # the end is answered to this command (D-SS-11)
            await self.svc.db.pool.execute(
                "UPDATE ss_runs SET reply_chat = $2, reply_msg = $3, reply_account = $4 WHERE run_id = $1",
                run_id, chat_id, msg_id, account)
        by_role = {r: sum(1 for c in chats if c["role"] == r) for r in sorted({c["role"] for c in chats})}
        what = ("эта группа" if chat is not None else "все группы" if everything else "роль " + ", ".join(roles))
        log.info("SS: /scan run %s by %s (%s, %s), %d chats", run_id, author, what, "full" if full else "borders",
                 len(chats))
        return (f"SS: сканирование #{run_id} начато ({what}, {'целиком' if full else 'от границ'}) — чатов {len(chats)}"
                f" ({', '.join(f'{r} {n}' for r, n in by_role.items())}).\n"
                f"Темп: страница из {cfg.page} сообщений раз в {self.scanner.base_interval(cfg):.0f} с на аккаунт. "
                "Итог придёт в logs, состояние — /ss.")

    async def run(self, args: list[str], author: int | None) -> str:
        cfg = self.cfg()
        what = args[0] if args else "status"
        if what == "scan":
            words = args[1:]
            if words == ["back"]:
                run_id, chats, unsafe = await self.scanner.begin_back(cfg, author)
                return (f"SS: дочитывание назад #{run_id} начато — чатов {len(chats)}. До {cfg.back_night_until} МСК "
                        f"темп {cfg.share:.0%} лимита чтений, потом {cfg.back_day_share:.0%}. Итог придёт в logs."
                        + (f"\nНе читаются (обычные группы, номера сообщений у каждого аккаунта свои): "
                           f"{', '.join(unsafe[:5])}." if unsafe else ""))
            full = "full" in words
            roles = [w for w in words if w != "full"]
            unknown = [w for w in roles if w not in cfg.roles]
            if unknown:
                raise ValueError(f"Формат: /ss scan [full] [{'|'.join(cfg.roles)}] | /ss scan back "
                                 f"(неизвестно: {', '.join(unknown)})")
            run_id, chats = await self.scanner.begin(cfg, author, full, roles=roles or None)
            by_role = {r: sum(1 for c in chats if c["role"] == r) for r in sorted({c["role"] for c in chats})}
            log.info("SS: run %s started by %s (%s%s), %d chats", run_id, author, "full" if full else "resume",
                     f", {','.join(roles)}" if roles else "", len(chats))
            return (f"SS: сканирование #{run_id} начато — чатов {len(chats)} "
                    f"({', '.join(f'{r.upper()} {n}' for r, n in by_role.items())}).\n"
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
        kind = ("дочитывание назад" if run["kind"] == "back" else
                "вся история" if run["mode"] == "full" else "продолжение")
        if run["roles"]:
            kind += f", {', '.join(run['roles'])}"
        lines = [f"SS: сканирование #{run['run_id']} ({kind}) — "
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
        pending = await db.fetchval("SELECT count(*) FROM ss_chats WHERE older_from IS NOT NULL")
        check = await db.fetchrow("SELECT state, started_at, found, probes, note FROM ss_checks "
                                  "ORDER BY check_id DESC LIMIT 1")
        if check is not None:
            lines.append(f"Проверка границ: {when(check['started_at'])} МСК, "
                         + ("пропущена" if check["state"] == "skipped" else
                            "идёт" if check["state"] == "running" else
                            f"запросов {check['probes']}, старше границы в {check['found']} чатах")
                         + (f"; ждут дочитывания назад: {pending} (/ss scan back)" if pending else ""))
        for c in [c for c in chats if c["state"] == "error"][:5]:
            lines.append(f"✖ {c['title'] or c['chat_id']}: {c['last_error']}")
        top = sorted((c for c in chats if c["cards"]), key=lambda c: -int(c["cards"]))[:5]
        if top:
            lines.append("Больше всего карточек: " + ", ".join(
                f"{c['title'] or c['chat_id']} {c['cards']}" for c in top))
        return "\n".join(lines)
