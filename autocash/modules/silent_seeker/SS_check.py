"""SS: the daily check of the borders - is there anything older than what was read (SS_readme.md, D-SS-10).

A chat is read in one piece, so its coverage is the stretch of dates `covered_from .. covered_to` (ss_chats). Every
day at `check_at` (00:00 MSK) every active user account of the pool asks, for every scanned chat it is a member of,
for the OLDEST ordinary message it sees (one request of PROBE_LIMIT messages: service ones are dropped):
older than `covered_from` - the chat is marked
(`older_from`, the date of the oldest message found) and, when the check is over, a reading back is started: the
older stretches are read up to the old border (Scanner.begin_back), at the standard tempo until `back_night_until`
(07:00 MSK) and at `back_day_share` (10 %) after it. The accounts are asked independently: an account with an older
history that joins the pool is found without being named anywhere, and an account that is gone changes nothing -
the borders are dates, not ids, and belong to no account.

The first check of a chat that has no `covered_from` yet only sets it: from the account that read the chat (the
last reader), else from the first account that answers. Each account makes `check_per_minute` (5) requests a minute.
The start and the end are told to `logs`. A scan that is running at that hour is waited for up to `check_wait_scan_h`
(6) hours, then the day is skipped (a line in `logs`). A day missed (the machine was off) is made up for at the first
opportunity of that day.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from autocash.core import logcard
from autocash.core.alerts import as_card
from autocash.core.telegram.api import FloodWait, TelegramError
from autocash.modules.silent_seeker.SS_scanner import MSK, hhmm, when

if TYPE_CHECKING:
    from autocash.modules.silent_seeker.SS_module import SilentSeekerModule, SSConfig

log = logging.getLogger(__name__)

TOLERANCE_S = 2.0  # the dates of Telegram have whole seconds: "older" means older by more than this
CHECK_EVERY_S = 30.0  # how often tick() looks at the clock
# The oldest messages of a group are often service ones (created, joined), which the history drops: one request
# asks for this many so the first ordinary message is among them - the same one the scan read first.
PROBE_LIMIT = 50


def check_due(now: datetime, last_started: datetime | None, check_at: str) -> bool:
    """The check of the day is due: the time has come and no check was started since it."""
    local = now.astimezone(MSK)
    today = datetime.combine(local.date(), hhmm(check_at), MSK)
    return local >= today and (last_started is None or last_started.astimezone(MSK) < today)


class Checker:
    def __init__(self, module: SilentSeekerModule) -> None:
        self.module = module
        self.task: asyncio.Task[None] | None = None
        self.tick_at = float("-inf")
        self.results: dict[str, Any] = {}

    async def tick(self, cfg: SSConfig, now: datetime | None = None) -> None:
        """Called by the module every half second; starts the check of the day when it is due."""
        if not cfg.check_enabled or (self.task is not None and not self.task.done()):
            return
        if now is None:
            if time.monotonic() - self.tick_at < CHECK_EVERY_S:
                return
            self.tick_at = time.monotonic()
            now = datetime.now(MSK)
        pool = self.module.svc.db.pool
        last = await pool.fetchval("SELECT max(started_at) FROM ss_checks")
        if not check_due(now, last, cfg.check_at):
            return
        scan = self.module.scanner.run_id
        if scan is not None:
            started = datetime.combine(now.astimezone(MSK).date(), hhmm(cfg.check_at), MSK)
            if now - started > timedelta(hours=cfg.check_wait_scan_h):
                await pool.execute("INSERT INTO ss_checks (state, finished_at, note) VALUES ('skipped', now(), $1)",
                                   f"идёт запуск #{scan}")
                self.module.svc.notify(as_card(f"SS: проверка границ пропущена — запуск #{scan} идёт больше "
                                       f"{cfg.check_wait_scan_h:g} ч", logcard.NOTICE))
            return  # a scan is going: wait for it
        self.task = asyncio.create_task(self._guard(cfg))

    async def _guard(self, cfg: SSConfig) -> None:
        try:
            await self.run(cfg)
        except Exception:
            log.exception("SS: the check of the borders failed")
            self.module.svc.notify(as_card("SS: проверка границ прервана ошибкой, подробности в журнале Autocash",
                                           logcard.ERROR))

    # ---- the check ----------------------------------------------------------------------------------------
    async def run(self, cfg: SSConfig) -> dict[str, Any]:
        """The check of the borders over every scanned chat and every user account of the pool."""
        svc = self.module.svc
        pool = svc.db.pool
        began = time.monotonic()
        chats = [dict(r) for r in await pool.fetch(
            "SELECT chat_id, title, covered_from, account_id FROM ss_chats WHERE state IN ('done', 'scan') "
            "AND (last_msg_id > 0 OR state = 'done') ORDER BY chat_id")]
        members = svc.chats()
        accounts = [a for a, kind in svc.accounts().items() if kind == "user"]
        work = {a: [c for c in chats if a in members.get(c["chat_id"], ([], None))[0]] for a in accounts}
        work = {a: cs for a, cs in work.items() if cs}
        check_id = await pool.fetchval("INSERT INTO ss_checks (accounts, chats) VALUES ($1, $2) RETURNING check_id",
                                       len(work), len({c["chat_id"] for cs in work.values() for c in cs}))
        minutes = max((len(cs) for cs in work.values()), default=0) / max(cfg.check_per_minute, 0.1)
        svc.notify(as_card(
            f"SS: проверка границ начата — чатов {len({c['chat_id'] for cs in work.values() for c in cs})}, "
            f"аккаунтов {len(work)}, примерно {minutes:.0f} мин", logcard.INFO))
        res: dict[str, Any] = {"probes": 0, "errors": 0, "found": {}, "calibrated": 0}
        await asyncio.gather(*(self._account(a, cs, cfg, res) for a, cs in work.items()))
        found: dict[int, str] = res["found"]
        took = time.monotonic() - began
        await pool.execute("UPDATE ss_checks SET state = 'done', finished_at = now(), probes = $2, found = $3, "
                           "errors = $4 WHERE check_id = $1", check_id, res["probes"], len(found), res["errors"])
        names = ", ".join(found.values() if len(found) <= 5 else [*list(found.values())[:5], f"и ещё {len(found) - 5}"])
        text = (f"SS: проверка границ завершена за {took / 60:.0f} мин — запросов {res['probes']}, "
                + (f"сообщения старше границы найдены в {len(found)} чатах ({names})" if found
                   else "старше границы ничего нет")
                + (f", границ установлено {res['calibrated']}" if res["calibrated"] else "")
                + (f", ошибок {res['errors']}" if res["errors"] else ""))
        svc.notify(as_card(text, logcard.SUCCESS))
        if found:
            await self._read_back(cfg)
        self.results = res
        return res

    async def _read_back(self, cfg: SSConfig) -> None:
        svc = self.module.svc
        try:
            run_id, chats, unsafe = await self.module.scanner.begin_back(cfg)
        except ValueError as exc:
            svc.notify(as_card(f"SS: дочитывание назад не начато — {exc}", logcard.FAIL))
            return
        svc.notify(as_card(
            f"SS: дочитывание назад #{run_id} начато — чатов {len(chats)}; до {cfg.back_night_until} МСК "
            f"обычный темп ({cfg.share:.0%} лимита чтений), потом {cfg.back_day_share:.0%}"
            + (f". Не читаются (обычные группы, номера сообщений у аккаунтов свои): {', '.join(unsafe[:5])}"
            if unsafe else ""), logcard.INFO))

    async def _account(self, account: int, chats: list[dict[str, Any]], cfg: SSConfig, res: dict[str, Any]) -> None:
        """One account asks for the oldest message of each of its chats, `check_per_minute` a minute."""
        svc = self.module.svc
        assert svc.read_history is not None, "the core does not give read_history"
        pause = 60.0 / max(cfg.check_per_minute, 0.1)
        for chat in chats:
            try:
                events = await svc.read_history(account, chat["chat_id"], 0, PROBE_LIMIT)
            except FloodWait as exc:
                res["errors"] += 1
                log.warning("SS: check: FloodWait %.0f s on account %s", exc.seconds, account)
                await asyncio.sleep(exc.seconds * cfg.flood_extra)
                continue
            except TelegramError as exc:
                res["errors"] += 1
                log.warning("SS: check: %s via %s: %s", chat["title"] or chat["chat_id"], account, exc.code)
                await asyncio.sleep(pause)
                continue
            res["probes"] += 1
            dates = [e.date for e in events if e.date is not None]
            if dates:
                await self._border(account, chat, min(dates), res)
            await asyncio.sleep(pause)

    async def _border(self, account: int, chat: dict[str, Any], oldest: datetime, res: dict[str, Any]) -> None:
        pool = self.module.svc.db.pool
        row = await pool.fetchrow("SELECT covered_from, account_id FROM ss_chats WHERE chat_id = $1", chat["chat_id"])
        if row is None:
            return
        border = row["covered_from"]
        if border is None:
            # Not known yet: the account that read the chat tells it (what the scan read from the start is what that
            # account sees); when it is not among the askers (gone), the first one that answers does.
            reader = row["account_id"]
            members = self.module.svc.accounts()
            if reader is not None and reader != account and reader in members:
                return
            await pool.execute("UPDATE ss_chats SET covered_from = $2, checked_at = now() WHERE chat_id = $1 "
                               "AND covered_from IS NULL", chat["chat_id"], oldest)
            res["calibrated"] += 1
            return
        if (border - oldest).total_seconds() > TOLERANCE_S:
            await pool.execute(
                "UPDATE ss_chats SET older_from = least(coalesce(older_from, $2), $2), older_account = $3, "
                "checked_at = now() WHERE chat_id = $1", chat["chat_id"], oldest, account)
            res["found"][chat["chat_id"]] = f"{chat['title'] or chat['chat_id']} с {when(oldest)}"
        else:
            await pool.execute("UPDATE ss_chats SET checked_at = now() WHERE chat_id = $1", chat["chat_id"])
