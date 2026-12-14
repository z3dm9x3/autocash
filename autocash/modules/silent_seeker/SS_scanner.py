"""SS: the scan engine - pages of the history of the DOP and WW groups into orders (SS_readme.md, D-SS-1..6).

Quiet by construction:
  * Telegram: one getHistory (`page` messages, 100 at most) per account at a time, through the limiter of the
    account at the backfill priority (live work goes first), and never more often than `share` (30 %) of the
    standard read limit of the account: the stricter of `pool.api_rate_per_s.user` and
    `outbox.antiflood.user.reads_per_minute`. A FloodWait stops the account for its time x `flood_extra` and
    halves the tempo of SS on it (x2 slower, up to x16), back to normal after `flood_recovery_s` without one.
  * PostgreSQL: only the cards of the platform bot reach the database, one short transaction per page
    (ss_apply_page), nothing else of the chats is stored.
The progress of every chat is stored with its page: a restart, /ss stop or an error continues from there.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from datetime import time as day_time
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from autocash.core import logcard
from autocash.core.alerts import as_card
from autocash.core.config.loader import bare_group_id
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.pool.state import CHAT_GONE
from autocash.core.telegram.api import FloodWait, RawEvent, TelegramError
from autocash.modules.orders.orders_live import media_name
from autocash.modules.orders.orders_settle import settle_cards
from autocash.modules.silent_seeker import SS_memory

if TYPE_CHECKING:
    from autocash.modules.silent_seeker.SS_module import SilentSeekerModule, SSConfig

log = logging.getLogger(__name__)
MSK = ZoneInfo("Europe/Moscow")  # business time of the project

SUPERGROUP_FLOOR = -1_000_000_000_000  # -100<id>: message ids are shared by every member account
KASSA = ("dop", "ww")  # the roles whose cards go into orders; a chat of any other role is read as messages (D-SS-11)
CARD_HEADS = ("[ДЕПОЗИТ", "[ВЫВОД]", "❌ Заявка #", "✅ Депозит принят")  # as orders_parse knows them
MEMBERS_REFRESH_S = 300.0
QUEUE_CHECK_S = 15.0  # a run queued by SS_cli is looked for this often (one light query)


@dataclass(slots=True)
class Job:
    chat_id: int
    title: str
    role: str
    last_msg_id: int
    account_id: int | None  # the account of the last page; a basic group is read by it only
    members: list[int]
    errors: int = 0
    retry_at: float = 0.0
    gone: set[int] = field(default_factory=set)  # accounts Telegram told are not in the chat
    # msg_id -> (sender, the message it answers) of the last messages read: the bot answers a requisite a moment
    # later, often on the next page (pages go from old to new). Kept in a file after every page and read back
    # after a restart (SS_memory, D-SS-8).
    recent: dict[int, tuple[int, int | None]] = field(default_factory=dict)
    # Reading back (D-SS-10): the older stretch the check found; read until the date `stop_at` (the old border).
    back: bool = False
    stop_at: datetime | None = None

    @property
    def basic(self) -> bool:
        """A basic group: message ids belong to each account, the offset is valid for one account only."""
        return self.chat_id > SUPERGROUP_FLOOR


def hhmm(text: str) -> day_time:
    """"07:00" -> time(7, 0)."""
    hours, minutes = text.split(":")
    return day_time(int(hours), int(minutes))


def classify(title: str | None, role: str | None, cfg: SSConfig, any_role: bool = False) -> str | None:
    """'dop' / 'ww' by the role of the group (Role Manager); a group with no role or the default "other" by its
    title; any other role (tech, ...) is not a kassa: with `any_role` (/scan, D-SS-11) it is read as messages
    under its own role, else not scanned. None: not scanned."""
    if any_role and role not in (None, "other", "polygon", *KASSA):
        return role
    if role == "polygon":  # the groups of Polygon are dop groups (D-RM-22)
        role = "dop"
    if role in ("dop", "ww"):
        return role if role in cfg.roles else None
    if role not in (None, "other"):
        return None
    text = title or ""
    if "ww" in cfg.roles and any(re.search(p, text) for p in cfg.ww_titles):
        return "ww"
    if "dop" in cfg.roles and any(re.search(p, text) for p in cfg.dop_titles):
        return "dop"
    return None


def card_text(event: RawEvent) -> str:
    return event.plain if event.plain is not None else event.text


def is_card(event: RawEvent, bots: set[int]) -> bool:
    """A card of the platform bot (not a forwarded copy: in a WW group a forwarded [ДЕПОЗИТ] is a check)."""
    if event.sender_id not in bots or event.forwarded or event.kind not in ("new", "edit"):
        return False
    return card_text(event).lstrip().startswith(CARD_HEADS)


def senders(events: list[RawEvent], bots: set[int]) -> list[dict[str, Any]]:
    """People who wrote on the page (staff of the kassa, D-ORDERS-4): not the bots, not anonymous admins."""
    seen: dict[int, list[Any]] = {}
    for e in events:
        if e.sender_id is None or e.sender_id <= 0 or e.sender_id in bots or e.anonymous or e.date is None:
            continue
        row = seen.setdefault(e.sender_id, [0, e.date, e.date])
        row[0] += 1
        row[1], row[2] = min(row[1], e.date), max(row[2], e.date)
    return [{"tg": tg, "n": n, "first": a.isoformat(), "last": b.isoformat()} for tg, (n, a, b) in seen.items()]


RECENT_KEEP = 1000  # messages remembered per chat for the answers of the bot


def issues(job: Job, events: list[RawEvent], bots: set[int], heads: tuple[str, ...],
           integration: tuple[str, ...]) -> list[dict[str, Any]]:
    """Requisites issued on the page (D-ORDERS-10, D-ORDERS-11):
    - «Реквизиты успешно отправлены …» answers a cashier's message: he is the cashier, the message he answered
      is the request card;
    - «✅ Реквизиты выданы» (Top Pay) answers the request card itself: no cashier.
    The text of the bot goes along (the requisite, bank, recipient, bonus, total are parsed by orders). Remembers
    the senders of the page and what they answered for the next one."""
    for e in events:
        if e.sender_id is not None and e.sender_id > 0 and not e.anonymous:
            job.recent[e.msg_id] = (e.sender_id, e.reply_to)
    if len(job.recent) > RECENT_KEEP:
        for msg_id in sorted(job.recent)[:len(job.recent) - RECENT_KEEP]:
            del job.recent[msg_id]
    out = []
    for e in events:
        if e.sender_id not in bots or e.forwarded or e.reply_to is None or e.date is None:
            continue
        text = card_text(e)
        row: dict[str, Any] = {"msg": e.msg_id, "date": e.date.isoformat(), "text": text}
        if text.lstrip().startswith(integration):
            out.append(row | {"kind": "integration", "card_msg": e.reply_to})
        elif text.lstrip().startswith(heads):
            sender, card = job.recent.get(e.reply_to, (None, None))
            if sender is not None and sender not in bots:
                row |= {"cashier": sender, "cashier_msg": e.reply_to, "card_msg": card}
            out.append(row | {"kind": "cashier"})
    return out


def card_row(event: RawEvent) -> dict[str, Any]:
    return {"msg": event.msg_id, "sender": event.sender_id, "reply": event.reply_to,
            "date": event.date.isoformat() if event.date else None,
            "edit": event.edit_date.isoformat() if event.edit_date else None,
            "media": media_name(event.media_type), "file": event.file_name,
            "text": card_text(event)}


class Scanner:
    def __init__(self, module: SilentSeekerModule) -> None:
        self.module = module
        self.run_id: int | None = None
        self.jobs: dict[int, Job] = {}
        self.loaded = False
        self.members_at = 0.0
        self.next_at: dict[int, float] = {}  # account -> monotonic time of its next page
        self.slow: dict[int, float] = {}  # account -> tempo divider after FloodWaits
        self.flood_at: dict[int, float] = {}
        self.started = 0.0
        self.queue_at = float("-inf")
        self.kind = "scan"  # of the run: scan (forward) or back (the older stretches, D-SS-10)
        self.roles: list[str] | None = None  # the run is limited to these roles (None: all)

    # ---- tempo -------------------------------------------------------------------------------------
    def share(self, cfg: SSConfig, now: datetime | None = None) -> float:
        """The part of the read limit this run takes: `share`; a reading back (started by the nightly check) takes it
        until `back_night_until` (MSK) and `back_day_share` after it (customer, 2026-11-28)."""
        if self.kind != "back":
            return cfg.share
        local = (now or datetime.now(MSK)).astimezone(MSK)
        return cfg.share if local.time() < hhmm(cfg.back_night_until) else cfg.back_day_share

    def base_interval(self, cfg: SSConfig) -> float:
        """Seconds between two pages of one account: `share` of its standard read limit."""
        conf = self.module.svc.runtime().config
        limits = []
        rate = float(conf.pool.api_rate_per_s.get("user", 0) or 0)
        if rate > 0:
            limits.append(rate)
        af = conf.outbox.antiflood.get("user")
        if af is not None and af.reads_per_minute > 0:
            limits.append(af.reads_per_minute / 60.0)
        if not limits:
            return cfg.min_interval_s
        return max(cfg.min_interval_s, 1.0 / (min(limits) * self.share(cfg)))

    def interval(self, account: int, cfg: SSConfig) -> float:
        now = time.monotonic()
        if self.slow.get(account, 1.0) > 1.0 and now - self.flood_at.get(account, 0.0) > cfg.flood_recovery_s:
            self.slow[account] = 1.0
        return self.base_interval(cfg) * self.slow.get(account, 1.0)

    # ---- the run -------------------------------------------------------------------------------------
    async def restore(self) -> None:
        """At start: a run that was going on before a restart goes on."""
        row = await self.module.svc.db.pool.fetchrow("SELECT run_id, kind, roles FROM ss_runs WHERE state = 'running'")
        self.run_id = int(row["run_id"]) if row is not None else None
        self.kind = row["kind"] if row is not None else "scan"
        self.roles = list(row["roles"]) if row is not None and row["roles"] else None
        self.loaded = False
        if self.run_id is not None:
            log.info("SS: run %s (%s) continues after the start", self.run_id, self.kind)

    async def discover(self, cfg: SSConfig, any_role: bool = False,
                       account: int | None = None) -> list[dict[str, Any]]:
        """DOP and WW chats the pool is a member of: by the role of the group, else by the title; with `any_role` also
        the chats of every other role but `other` (D-SS-11). `account`: only the chats this account is in.
        `role` - how the chat is read (dop / ww: cards; else its group role: messages), `group_role` - of RM."""
        svc = self.module.svc
        pool = svc.db.pool
        directory = svc.runtime().directory
        chats = {c: v for c, v in svc.chats().items() if c < 0 and v[0] and (account is None or account in v[0])}
        # Titles the dialog lists did not give: as the intake saw them (sources), as Role Manager knows them.
        known = {int(r["chat_id"]): r["title"] for r in await pool.fetch(
            "SELECT chat_id, title FROM sources WHERE chat_id = ANY($1::bigint[]) AND title IS NOT NULL", list(chats))}
        groups: dict[int, str] = {}
        if await pool.fetchval("SELECT to_regclass('rm_v_groups') IS NOT NULL"):
            groups = {int(r["group_tg_id"]): r["title"] for r in
                      await pool.fetch("SELECT group_tg_id, title FROM rm_v_groups WHERE title IS NOT NULL")}
        out = []
        for chat_id in sorted(chats):
            bare = bare_group_id(chat_id)
            title = chats[chat_id][1] or known.get(chat_id) or groups.get(bare)
            group_role = directory.group_role(bare)
            role = classify(title, group_role, cfg, any_role)
            if role is not None:
                out.append({"chat_id": chat_id, "title": title or "", "role": role, "group_role": group_role})
        return out

    async def begin(self, cfg: SSConfig, author: int | None, full: bool, queued: int | None = None,
                    roles: list[str] | None = None, any_role: bool = False, chat: int | None = None,
                    account: int | None = None) -> tuple[int, list[dict[str, Any]]]:
        """A new run over every DOP / WW chat, or only over the chats of `roles` (`/ss scan dop`); `any_role`: the
        chats of every role but `other` (/scan, D-SS-11); `chat`: this chat only; `account`: only the chats this
        account is in. `queued`: the run queued by SS_cli becomes it. Raises ValueError when one is running already."""
        if self.run_id is not None:
            raise ValueError("SS: сканирование уже идёт. /ss — состояние, /ss stop — остановить.")
        chats = await self.discover(cfg, any_role or chat is not None, account)
        if roles:
            chats = [c for c in chats if c["role"] in roles or c["group_role"] in roles]
        if chat is not None:
            chats = [c for c in chats if c["chat_id"] == chat]
            if not chats:
                raise ValueError("SS: эта группа не сканируется: у неё роль other (или нет роли), либо аккаунт "
                                 "пула в ней не состоит.")
        if not chats:
            raise ValueError("SS: не найдено ни одной группы " + ("роли " + ", ".join(roles) if roles else
                                                                  "с ролью (кроме other)" if any_role else "DOP или WW")
                             + ", где состоят аккаунты пула (роль группы Role Manager или название по "
                             "ss.dop_titles / ss.ww_titles).")
        ids = [c["chat_id"] for c in chats]
        pool = self.module.svc.db.pool
        async with pool.acquire() as conn, conn.transaction():
            if queued is not None:
                run_id = await conn.fetchval(
                    "UPDATE ss_runs SET state = 'running', chats = $2, started_at = now(), updated_at = now() "
                    "WHERE run_id = $1 AND state = 'queued' RETURNING run_id", queued, len(chats))
                if run_id is None:
                    raise ValueError(f"SS: запуск #{queued} больше не в очереди")
            else:
                run_id = await conn.fetchval(
                    "INSERT INTO ss_runs (mode, started_by, chats, roles) VALUES ($1, $2, $3, $4) RETURNING run_id",
                    "full" if full else "resume", author, len(chats), roles or None)
            await conn.executemany(
                "INSERT INTO ss_chats AS s (chat_id, title, role, run_id, state, started_at) "
                "VALUES ($1, $2, $3, $4, 'wait', now()) "
                "ON CONFLICT (chat_id) DO UPDATE SET title = coalesce(nullif(EXCLUDED.title, ''), s.title), "
                "role = EXCLUDED.role, run_id = EXCLUDED.run_id, state = 'wait', errors = 0, last_error = NULL, "
                "done_at = NULL, started_at = now(), updated_at = now(), "
                "last_msg_id = CASE WHEN $5 THEN 0 ELSE s.last_msg_id END, "
                "account_id = CASE WHEN $5 THEN NULL ELSE s.account_id END, "
                "covered_from = CASE WHEN $5 THEN NULL ELSE s.covered_from END, "
                "covered_to = CASE WHEN $5 THEN NULL ELSE s.covered_to END, "
                "older_from = CASE WHEN $5 THEN NULL ELSE s.older_from END, back_msg_id = 0",
                [(c["chat_id"], c["title"], c["role"], run_id, full) for c in chats])
            if not full:
                # The final of a card comes by an edit later: cards still open of the last days are read again.
                await conn.execute(
                    "UPDATE ss_chats s SET last_msg_id = least(s.last_msg_id, x.m - 1) FROM ("
                    "  SELECT chat_id, min(msg_id) AS m FROM ("
                    "    SELECT m.chat_id, m.msg_id FROM orders_v_deposit_messages m JOIN orders_v_deposits d USING "
                    "    (deposit_id) WHERE d.status IN ('open', 'receipt') AND m.kind IN ('request', 'receipt') "
                    "    AND m.source = 'ss' AND m.message_date > now() - make_interval(days => $2) "
                    "    UNION ALL SELECT chat_id, msg_id FROM orders_v_withdrawals WHERE result = 'none' "
                    "    AND source = 'ss' AND message_date > now() - make_interval(days => $2)) u "
                    "  WHERE chat_id = ANY($1::bigint[]) GROUP BY chat_id) x "
                    "WHERE s.chat_id = x.chat_id", ids, cfg.refresh_days)
        if full:
            SS_memory.drop(SS_memory.folder(cfg.memory_dir))  # the history is read anew: so is the memory
        self.run_id = run_id
        self.kind = "scan"
        self.roles = roles or None
        self.loaded = False
        self.started = time.monotonic()
        return run_id, chats

    async def begin_back(self, cfg: SSConfig,
                         author: int | None = None) -> tuple[int, list[dict[str, Any]], list[str]]:
        """A run that reads the older stretches the check found (older_from): from the oldest message an account sees
        up to the old border covered_from (D-SS-10). Returns the run, its chats and the titles of the chats left out:
        in a BASIC group the message ids are the account's own, so what another account sees can not be written next
        to what the first one read (the same id may be another message): those stay marked. Raises ValueError: a
        run is going, or there is nothing to read."""
        if self.run_id is not None:
            raise ValueError("SS: сканирование уже идёт. /ss — состояние, /ss stop — остановить.")
        pool = self.module.svc.db.pool
        async with pool.acquire() as conn, conn.transaction():
            chats, unsafe = [], []
            for r in await conn.fetch("SELECT chat_id, title, role, account_id, older_account FROM ss_chats "
                                      "WHERE older_from IS NOT NULL AND covered_from IS NOT NULL "
                                      "ORDER BY role, chat_id"):
                same = r["older_account"] == r["account_id"]
                if int(r["chat_id"]) > SUPERGROUP_FLOOR and not same:
                    unsafe.append(r["title"] or str(r["chat_id"]))
                else:
                    chats.append({"chat_id": int(r["chat_id"]), "title": r["title"] or "", "role": r["role"]})
            if not chats:
                raise ValueError("SS: нечего дочитывать: проверка границ не нашла сообщений старше прочитанного"
                                 + (f"; в обычных группах ({', '.join(unsafe[:5])}) их видит другой аккаунт, а номера "
                                    "сообщений там у каждого аккаунта свои — дочитывать небезопасно" if unsafe else ""))
            run_id = await conn.fetchval("INSERT INTO ss_runs (kind, started_by, chats) VALUES ('back', $1, $2) "
                                         "RETURNING run_id", author, len(chats))
            await conn.execute("UPDATE ss_chats SET run_id = $1, state = 'wait', back_msg_id = 0, back_from = NULL, "
                               "errors = 0, last_error = NULL, started_at = now(), updated_at = now() "
                               "WHERE chat_id = ANY($2::bigint[])", run_id, [c["chat_id"] for c in chats])
        self.run_id = run_id
        self.kind = "back"
        self.roles = None
        self.loaded = False
        self.started = time.monotonic()
        return run_id, chats, unsafe

    async def stop(self) -> int | None:
        run_id = self.run_id
        await self.module.svc.db.pool.execute(
            "UPDATE ss_runs SET state = 'stopped', finished_at = now(), updated_at = now() WHERE state = 'running'")
        self.run_id = None
        self.kind = "scan"
        self.jobs = {}
        self.loaded = False
        return run_id

    async def _load(self, cfg: SSConfig) -> None:
        pool = self.module.svc.db.pool
        rows = await pool.fetch("SELECT * FROM ss_chats WHERE run_id = $1 AND state IN ('wait', 'scan') "
                                "ORDER BY role, chat_id", self.run_id)
        members = await self._members([int(r["chat_id"]) for r in rows])
        back = self.kind == "back"
        self.jobs = {int(r["chat_id"]): Job(
            int(r["chat_id"]), r["title"] or "", r["role"], int(r["back_msg_id"] if back else r["last_msg_id"]),
            (r["older_account"] or r["account_id"]) if back else r["account_id"], members.get(int(r["chat_id"]), []),
            back=back, stop_at=r["covered_from"] if back else None) for r in rows}
        # The memory of the DOP chats from before the restart (D-SS-8); a reading back starts without it.
        base = SS_memory.folder(cfg.memory_dir)
        restored = 0
        for job in self.jobs.values():
            if job.role == "dop" and job.last_msg_id > 0 and not job.back:
                job.recent = await asyncio.to_thread(SS_memory.load, base, job.chat_id, job.account_id, job.basic)
                restored += bool(job.recent)
        if restored:
            log.info("SS: the memory of %d chat(s) is restored from %s", restored, base)
        self.loaded = True
        self.members_at = time.monotonic()

    async def _members(self, chats: list[int]) -> dict[int, list[int]]:
        known = self.module.svc.chats()
        return {c: list(known[c][0]) for c in chats if c in known}

    def _reader(self, job: Job) -> int | None:
        state = self.module.svc.account_state
        if job.basic and job.account_id is not None:
            # Ids of a basic group are the account's own: only it may continue from the offset.
            return job.account_id if state(job.account_id) == "active" and job.account_id not in job.gone else None
        candidates = [a for a in job.members if a not in job.gone and state(a) == "active"]
        if job.account_id in candidates:
            return job.account_id
        return candidates[0] if candidates else None

    # ---- one tick (the periodic hook of the module) ---------------------------------------------------------
    async def take_queued(self, cfg: SSConfig) -> None:
        """A run queued by SS_cli (outside Telegram) starts as /ss scan would; looked for every QUEUE_CHECK_S."""
        now = time.monotonic()
        if now - self.queue_at < QUEUE_CHECK_S:
            return
        self.queue_at = now
        pool = self.module.svc.db.pool
        row = await pool.fetchrow("SELECT run_id, mode, started_by, roles FROM ss_runs WHERE state = 'queued' "
                                  "ORDER BY run_id LIMIT 1")
        if row is None:
            return
        try:
            run_id, chats = await self.begin(cfg, row["started_by"], row["mode"] == "full", queued=row["run_id"],
                                             roles=list(row["roles"]) if row["roles"] else None)
        except ValueError as exc:
            await pool.execute("UPDATE ss_runs SET state = 'stopped', last_error = $2, finished_at = now(), "
                               "updated_at = now() WHERE run_id = $1 AND state = 'queued'", row["run_id"], str(exc))
            log.warning("SS: the queued run %s is not started: %s", row["run_id"], exc)
            return
        log.info("SS: queued run %s started (%s), %d chats", run_id, row["mode"], len(chats))

    async def tick(self, cfg: SSConfig) -> None:
        if self.run_id is None:
            await self.take_queued(cfg)
        if self.run_id is None:
            return
        if not self.loaded:
            await self._load(cfg)
        now = time.monotonic()
        if now - self.members_at > MEMBERS_REFRESH_S and self.jobs:
            fresh = await self._members(list(self.jobs))
            for job in self.jobs.values():
                job.members = fresh.get(job.chat_id, job.members)
            self.members_at = now
        if not self.jobs:
            await self._finish(cfg)
            return
        # One page per account at a time: the first chat of each free reader whose turn has come.
        picked: dict[int, Job] = {}
        for job in self.jobs.values():
            if job.retry_at > now:
                continue
            reader = self._reader(job)
            if reader is None and job.back:
                # No account of the pool can read this older stretch now (the one that saw it is gone): it stays
                # marked (older_from) for the next check or `/ss scan back`.
                self.jobs.pop(job.chat_id, None)
                log.warning("SS: no account to read back %s: left marked", job.title or job.chat_id)
                break
            if reader is None or reader in picked or self.next_at.get(reader, 0.0) > now:
                continue
            picked[reader] = job
        for account, job in picked.items():
            await self._page(job, account, cfg)

    async def _page(self, job: Job, account: int, cfg: SSConfig) -> None:
        svc = self.module.svc
        assert svc.read_history is not None, "the core does not give read_history"
        run_id = self.run_id
        # The tempo counts from the start of a page: the wait for a read slot of the account (shared with the
        # live reads) is part of the interval, not added to it - else SS takes less than its share.
        begun = time.monotonic()
        try:
            events = await svc.read_history(account, job.chat_id, job.last_msg_id, cfg.page)
        except FloodWait as exc:
            self._flood(account, exc.seconds, cfg)
            await svc.db.pool.execute("UPDATE ss_runs SET floods = floods + 1, updated_at = now() WHERE run_id = $1",
                                      run_id)
            return
        except TelegramError as exc:
            await self._error(job, account, exc.code, cfg)
            return
        finally:
            self.next_at[account] = max(self.next_at.get(account, 0.0), begun + self.interval(account, cfg))
        bots = set(cfg.bots)
        dates = [e.date for e in events if e.date is not None]
        d_from, d_to = (min(dates), max(dates)) if dates else (None, None)
        kassa = job.role in KASSA
        if not kassa and events:
            # Not a kassa: every message goes the way of the live ones, as history (D-SS-11). Before the progress is
            # stored: a restart reads the page again, the pipeline takes a repeat as a duplicate.
            assert svc.deliver_history is not None, "the core does not give deliver_history"
            await svc.deliver_history(account, events)
        cards = [card_row(e) for e in events if is_card(e, bots)] if kassa else []
        issued = (issues(job, events, bots, tuple(cfg.requisite_heads), tuple(cfg.integration_heads))
                  if job.role == "dop" else [])
        last = max((e.msg_id for e in events), default=job.last_msg_id)
        done = not events  # an empty page: the newest message is behind (service messages are not returned)
        if job.back and job.stop_at is not None and d_to is not None and d_to >= job.stop_at:
            done = True  # the older stretch is read up to the old border (the page may reach over it: no harm)
        async with svc.db.pool.acquire() as conn, conn.transaction():
            await conn.execute(f"SET LOCAL statement_timeout = {int(cfg.statement_timeout_ms)}")
            raw = await conn.fetchval(
                "SELECT ss_apply_page($1, $2, $3, $4, $5, $6, $7::jsonb, $8::jsonb, $9::jsonb, $10, $11, $12)",
                run_id, job.chat_id, account, last, len(events), done, json.dumps(cards, ensure_ascii=False),
                json.dumps(senders(events, bots) if kassa else []), json.dumps(issued), d_from, d_to, job.back)
        res = json.loads(raw) if isinstance(raw, str) else dict(raw or {})
        job.last_msg_id, job.account_id, job.errors = last, account, 0
        if res.get("cards"):
            log.info("SS: %s (%s) up to %s: %s cards", job.title or job.chat_id, job.role, last, res["cards"])
        base = SS_memory.folder(cfg.memory_dir)
        if done:
            self.jobs.pop(job.chat_id, None)
            log.info("SS: %s (%s) is read %s", job.title or job.chat_id, job.role,
                     "back to the old border" if job.back else "to the end")
            if not job.back:
                await asyncio.to_thread(SS_memory.drop, base, job.chat_id)
        elif job.role == "dop" and events and not job.back:
            # After the page is committed: the memory never runs ahead of the stored progress (D-SS-8).
            try:
                await asyncio.to_thread(SS_memory.save, base, job.chat_id, account, last, dict(job.recent))
            except OSError as exc:
                log.warning("SS: the memory of %s is not saved: %s", job.title or job.chat_id, exc)

    def _flood(self, account: int, seconds: float, cfg: SSConfig) -> None:
        self.slow[account] = min(self.slow.get(account, 1.0) * 2.0, 16.0)
        self.flood_at[account] = time.monotonic()
        wait = seconds * cfg.flood_extra
        self.next_at[account] = time.monotonic() + wait + self.interval(account, cfg)
        log.warning("SS: FloodWait %.0f s on account %s: it rests %.0f s, the tempo of SS on it is /%.0f",
                    seconds, account, wait, self.slow[account])

    async def _error(self, job: Job, account: int, code: str, cfg: SSConfig) -> None:
        job.errors += 1
        job.retry_at = time.monotonic() + cfg.error_pause_s
        if code in CHAT_GONE:
            job.gone.add(account)  # another member account takes the chat, if there is one
        failed = job.errors >= cfg.max_errors or (self._reader(job) is None and code in CHAT_GONE)
        log.warning("SS: %s via %s: %s (%d in a row)%s", job.title or job.chat_id, account, code, job.errors,
                    " - the chat is left" if failed else "")
        await self.module.svc.db.pool.execute(
            "UPDATE ss_chats SET errors = $2, last_error = $3, state = CASE WHEN $4 THEN 'error' ELSE state END, "
            "updated_at = now() WHERE chat_id = $1", job.chat_id, job.errors, f"{code} (аккаунт {account})", failed)
        if failed:
            self.jobs.pop(job.chat_id, None)

    async def _finish(self, cfg: SSConfig) -> None:
        svc = self.module.svc
        run_id = self.run_id
        self.run_id = None
        self.kind = "scan"
        self.loaded = False
        row = await svc.db.pool.fetchrow(
            "UPDATE ss_runs SET state = 'done', finished_at = now(), updated_at = now() "
            "WHERE run_id = $1 AND state = 'running' RETURNING *", run_id)
        if row is None:
            return  # stopped meanwhile
        stats = await svc.db.pool.fetchrow(
            "SELECT count(*) FILTER (WHERE state = 'done') AS done, count(*) FILTER (WHERE state = 'error') AS failed "
            "FROM ss_chats WHERE run_id = $1", run_id)
        settled = ""
        if cfg.settle and row["cards"]:
            try:
                res = await settle_cards(svc, "ss", sorted({*cfg.bots, *cfg.exclude_tg}), author="ss")
                given = [str(v) for v in (res.get("roles") or {}).values()]
                skipped = res.get("cashiers_skipped", 0)
                settled = (f"; новых юзеров {res.get('users', 0)}, кассиров (casher) {given.count('casher')}"
                           + (f", выдавали реквизиты, но есть PlayerID (роль — вручную): {skipped}" if skipped else "")
                           + f", новых пар TGID—MelID {res.get('links', 0)}, склеено в игроков {res.get('joined', 0)}")
            except Exception as exc:
                log.exception("SS: the settle of the cards failed")
                settled = f"; роли и пары не разнесены: {type(exc).__name__}"
        took = _duration(row["finished_at"] - row["started_at"]) if row["finished_at"] else "?"
        title = "дочитывание назад (старше прежней границы)" if row["kind"] == "back" else "сканирование"
        if row["reply_chat"] is not None and svc.outbox is not None:
            # /scan: the end is told to the command itself, by the account that got it (D-SS-11).
            await svc.outbox(OutboundDraft(
                chat_id=int(row["reply_chat"]), text=f"Сканирование завершено ({took})", rule="ss.scan.done",
                kind="command_reply", reply_to=row["reply_msg"], via_account=row["reply_account"],
                dedup_key=f"ss:scan-done:{run_id}"), "silent_seeker")
        svc.notify(as_card(f"SS: {title} #{run_id} завершено за {took} — чатов {stats['done']}"
                   + (f" (с ошибкой {stats['failed']}: /ss)" if stats["failed"] else "")
                   + f", сообщений {row['messages']}, карточек {row['cards']}, FloodWait {row['floods']}{settled}",
                           logcard.SUCCESS))


def _duration(delta: Any) -> str:
    seconds = int(delta.total_seconds())
    hours, rest = divmod(seconds, 3600)
    return f"{hours} ч {rest // 60} мин" if hours else f"{rest // 60} мин {rest % 60} с"


def when(dt: datetime | None) -> str:
    return dt.astimezone(MSK).strftime("%d.%m.%y %H:%M") if dt is not None else "—"
