"""EW: /endwork - the appeals of the day the support answered (EW_readme.md, D-AS-26, customer 2026-12-03).

An appeal here is a private chat of a player with an account of the pool that the account answered in the day: the
operator typed a message, or Autosup / QuickKast sent one. The report:

    Обращений всего: 169 (+12)
    На Alex Support: 115 (-3)
    На Dmitry: 54 (+5)
    Ночных: 14 (+2)
    Не решено: 21 (-5)

«Ночных» - answered chats whose first message of the player in the day came out of the working hours of the account;
«Не решено» - chats where the player wrote in the day and the account did not answer. In brackets: against the
previous day up to the same time. The day is the Moscow day.

/endwork (manager and above, the group logs) - the report now. By itself in `logs`: at the times of `reports`
(16:45 by Dmitry, 22:45 by a random account of the pool that works till 23:00), a new message each time (nothing is
pinned); the last report of a Monday adds the medians of the last week, of the 1st - of the last month.
"""

from __future__ import annotations

import logging
import random
import statistics
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from autocash.core.commands.rights import deny
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.pool import hours as AS_accounts
from autocash.core.pool.hours import Schedule, ScheduleError
from autocash.core.trace.codes import Reason, Status
from autocash.modules.api import Context, Event, Module, Services

log = logging.getLogger(__name__)

PREFIX = "EW"
NAME = "endwork"
COMMAND = "endwork"
MSK = ZoneInfo("Europe/Moscow")
ROLES = ("manager", "admin", "dev")  # who may run /endwork (customer 2026-12-03)
OPERATOR_MODULES = ("autosup", "autosup_1_0", "quickkast", "quickcast2")  # writes that answer the player


class Slot(BaseModel):
    time: str  # "HH:MM", Moscow
    account: int | None = None  # this account writes; None: a random account of the pool working till `until`
    until: str = "23:00"


class EWConfig(BaseModel):
    reports: list[Slot] = Field(default_factory=lambda: [Slot(time="16:45", account=8201927395),
                                                         Slot(time="22:45")])
    accounts_dir: str | None = None  # None: the one of Autosup


@dataclass
class Day:
    total: int = 0
    by_account: dict[int, int] = field(default_factory=dict)
    night: int = 0
    unresolved: int = 0
    orders: int = 0  # appeals about a deposit or a withdrawal (not «как вывести») of the day
    found: int = 0  # of them: the order offered to the player (D-AS-27)


class EndworkModule(Module):
    name: ClassVar[str] = NAME
    subscriptions: ClassVar[list[str]] = [f"command.{COMMAND}"]
    commands: ClassVar[list[str]] = [COMMAND]
    commands_logs_chat: ClassVar[list[str]] = [COMMAND]
    config_model: ClassVar[type[BaseModel] | None] = EWConfig
    migrations: ClassVar[Path | None] = Path(__file__).parent / "EW_migrations"
    periodic_s: ClassVar[float | None] = 30.0
    timeout_s: ClassVar[float] = 120.0

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    def cfg(self) -> EWConfig:
        mod = self.svc.runtime().config.modules.get(NAME)
        return EWConfig.model_validate(mod.config if mod is not None else {})

    # ---- the counts ----------------------------------------------------------------------------------
    def _schedule(self, account_id: int) -> Schedule:
        folder = AS_accounts.accounts_dir(self.svc.runtime(), self.cfg().accounts_dir)
        try:
            return AS_accounts.load(folder, account_id)[0]
        except ScheduleError:
            return AS_accounts.DEFAULT

    async def day(self, start: datetime, end: datetime) -> Day:
        pool = self.svc.db.pool
        not_players = ("(SELECT tg_id FROM rm_users WHERE is_bot OR role NOT IN ('user', 'user_vip', 'guest') "
                       "UNION SELECT account_id FROM accounts)")
        answered = await pool.fetch(
            "SELECT DISTINCT account_id, chat_id FROM ("
            "  SELECT account_id, chat_id FROM messages WHERE chat_id > 0 AND sender_id = account_id "
            "    AND origin = 'human' AND event = 'new' AND msg_date >= $1 AND msg_date < $2 "
            "  UNION SELECT coalesce(account_id, dialog_account_id), chat_id FROM outbound_tasks "
            "    WHERE chat_id > 0 AND module = ANY($3::text[]) AND action IN ('send', 'forward') "
            "    AND status = 'delivered' AND finished_at >= $1 AND finished_at < $2) x "
            f"WHERE account_id IS NOT NULL AND chat_id NOT IN {not_players}", start, end, list(OPERATOR_MODULES))
        wrote = await pool.fetch(
            "SELECT account_id, chat_id, min(msg_date) AS first_at FROM messages WHERE chat_id > 0 "
            "AND sender_id = chat_id AND event = 'new' AND msg_date >= $1 AND msg_date < $2 "
            f"AND chat_id NOT IN {not_players} GROUP BY 1, 2", start, end)
        pairs = {(int(r["account_id"]), int(r["chat_id"])) for r in answered}
        first = {(int(r["account_id"]), int(r["chat_id"])): r["first_at"] for r in wrote}
        out = Day(total=len(pairs))
        for account, _ in pairs:
            out.by_account[account] = out.by_account.get(account, 0) + 1
        schedules: dict[int, Schedule] = {}
        for pair in pairs:
            at = first.get(pair)
            if at is None:
                continue
            schedule = schedules.setdefault(pair[0], self._schedule(pair[0]))
            if not schedule.is_open(at):
                out.night += 1
        out.unresolved = len(set(first) - pairs)
        if await pool.fetchval("SELECT to_regclass('as1_appeals') IS NOT NULL"):
            # The appeals of Autosup 1.0 (pool and bot), not of 0.5 (off since 07.12): a temporary source until TS
            # keeps the appeals (TZ-13 part 2.2 -> part 3, ts_v_appeals). Debug appeals and «how to» do not count.
            row = await pool.fetchrow(
                "SELECT count(*) AS n, count(*) FILTER (WHERE fields ? 'deposit_id' OR fields ? 'ww_chat') AS found "
                "FROM as1_appeals WHERE opened_at >= $1 AND opened_at < $2 AND NOT debug "
                "AND category IN ('DOP', 'WW') AND coalesce(case_type, '') NOT LIKE 'HOW2%'", start, end)
            out.orders, out.found = int(row["n"]), int(row["found"])
            return out
        if await pool.fetchval("SELECT to_regclass('ts_appeals') IS NULL"):
            return out  # no ticket_system: no orders to count
        row = await pool.fetchrow(
            "SELECT count(*) AS n, count(*) FILTER (WHERE EXISTS (SELECT 1 FROM ts_journal j WHERE j.entity = 'appeal' "
            "  AND j.entity_id = a.id AND j.field = 'stage' AND j.after IN ('W-order', 'D-order'))) AS found "
            "FROM ts_appeals a WHERE a.opened_at >= $1 AND a.opened_at < $2 "
            "AND a.category IN ('deposit', 'withdrawal') AND a.case_type IS DISTINCT FROM 'Как вывести'", start, end)
        out.orders, out.found = int(row["n"]), int(row["found"])
        return out

    async def _names(self) -> dict[int, str]:
        rows = await self.svc.db.pool.fetch("SELECT account_id, name FROM accounts")
        out = {}
        for r in rows:
            name = str(r["name"] or r["account_id"])
            parts = name.split(" ", 1)
            out[int(r["account_id"])] = parts[1] if parts[0].startswith("acc_") and len(parts) > 1 else name
        return out

    async def report(self, now: datetime | None = None) -> str:
        """The report of the Moscow day up to now, against the previous day up to the same time."""
        now = now or datetime.now(UTC)
        local = now.astimezone(MSK)
        start = datetime.combine(local.date(), time(0), MSK)
        today = await self.day(start, now)
        before = await self.day(start - timedelta(days=1), now - timedelta(days=1))
        names = await self._names()
        lines = [f"Обращений всего: {today.total} ({_diff(today.total, before.total)})"]
        for account in sorted(set(today.by_account) | set(before.by_account), key=lambda a: names.get(a, str(a))):
            now_n, then_n = today.by_account.get(account, 0), before.by_account.get(account, 0)
            lines.append(f"На {names.get(account, account)}: {now_n} ({_diff(now_n, then_n)})")
        lines.append(f"Ночных: {today.night} ({_diff(today.night, before.night)})")
        lines.append(f"Не решено: {today.unresolved} ({_diff(today.unresolved, before.unresolved)})")
        if today.orders:
            share = round(100 * today.found / today.orders)
            lines.append(f"Заявка найдена: {today.found} из {today.orders} ({share}%)")
        return "\n".join(lines)

    async def period(self, first: date, last: date, title: str) -> str:
        """The medians per day of [first, last] (and the sums), against the period of the same length before."""
        n = (last - first).days + 1
        cur = [await self._whole_day(first + timedelta(days=i)) for i in range(n)]
        prev = [await self._whole_day(first - timedelta(days=n - i)) for i in range(n)]
        names = await self._names()

        def med(days: list[Day], f: Any) -> float:
            return statistics.median([f(d) for d in days]) if days else 0.0

        def row(label: str, f: Any) -> str:
            m, p = med(cur, f), med(prev, f)
            return f"{label}: {_num(m)} ({_diff(m, p)}) · всего {sum(f(d) for d in cur)}"

        lines = [f"{title} {first:%d.%m}–{last:%d.%m}: медиана в день (к прошлому периоду) · сумма",
                 row("Обращений всего", lambda d: d.total)]
        accounts = sorted({a for d in cur + prev for a in d.by_account}, key=lambda a: names.get(a, str(a)))
        for account in accounts:
            lines.append(row(f"На {names.get(account, account)}", lambda d, a=account: d.by_account.get(a, 0)))
        lines.append(row("Ночных", lambda d: d.night))
        lines.append(row("Не решено", lambda d: d.unresolved))
        return "\n".join(lines)

    async def _whole_day(self, day: date) -> Day:
        start = datetime.combine(day, time(0), MSK)
        return await self.day(start, start + timedelta(days=1))

    # ---- /endwork --------------------------------------------------------------------------------------
    async def handle(self, event: Event, ctx: Context) -> None:
        rec = event.record
        if event.msg_type != f"command.{COMMAND}" or rec.origin == "system":
            return
        rt = self.svc.runtime()
        if rt.directory.user_role(rec.sender_id) not in ROLES:
            deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, COMMAND)  # the chat gets nothing (D-RM-8)
            ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
            return
        ctx.reply(await self.report(), rule=f"command.{COMMAND}", kind="command_reply")

    # ---- by itself ------------------------------------------------------------------------------------
    async def periodic(self) -> None:
        logs = self.svc.runtime().config.service_chats.logs
        if logs is None:
            return
        now = datetime.now(UTC)
        local = now.astimezone(MSK)
        slots = self.cfg().reports
        for i, slot in enumerate(slots):
            hh, mm = (int(x) for x in slot.time.split(":"))
            at = datetime.combine(local.date(), time(hh, mm), MSK)
            if not at <= now < at + timedelta(hours=1):
                continue
            account = self._writer(slot, now)
            if account is None:
                continue
            day = local.date()
            if not await self.svc.db.pool.fetchval(
                    "INSERT INTO ew_reports (day, slot, account_id) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING "
                    "RETURNING 1", day, slot.time, account):
                continue  # sent already
            texts = [await self.report(now)]
            if i == len(slots) - 1:  # the last report of the day: the week on Mondays, the month on the 1st
                if day.weekday() == 0:
                    texts.append(await self.period(day - timedelta(days=7), day - timedelta(days=1), "Неделя"))
                if day.day == 1:
                    last = day - timedelta(days=1)
                    texts.append(await self.period(last.replace(day=1), last, "Месяц"))
            for n, text in enumerate(texts):
                await self._send(logs, account, text, f"{NAME}:{day}:{slot.time}:{n}")

    def _writer(self, slot: Slot, now: datetime) -> int | None:
        """The account that writes this report: the one named, if it is in the pool and works today; else a random
        account of the pool that works today till `until`."""
        active = list(self.svc.accounts())
        today = now.astimezone(MSK).date()
        if slot.account is not None:
            return slot.account if slot.account in active and today.weekday() in self._schedule(slot.account).days \
                else None
        hh, mm = (int(x) for x in slot.until.split(":"))
        until = time(hh, mm)
        able = [a for a in active if today.weekday() in self._schedule(a).days
                and (self._schedule(a).end == time.max or self._schedule(a).end >= until)]
        return random.choice(able) if able else None

    async def _send(self, chat: int, account: int, text: str, key: str) -> None:
        create = self.svc.outbox
        if create is None:
            raise RuntimeError("the Outbox is not available to the module")
        await create(OutboundDraft(chat_id=chat, text=text, rule="endwork", kind="notify", via_account=account,
                                   dedup_key=key), NAME)


def _num(x: float) -> str:
    return f"{x:g}"


def _diff(now: float, before: float) -> str:
    d = now - before
    return f"+{_num(d)}" if d >= 0 else f"-{_num(-d)}"
