"""The internal error journal `errors` and the daily report 00:00 (TZ-00, D-ERR-1).

Every processing error of the core and of the modules goes through ONE function, `ErrorJournal.record`: the record
is written in detail to the table `errors` (through the shared batch writer, never blocking the caller) and as one
WARNING line to `run.log` (without the texts of messages). While PostgreSQL is down the record goes to
`data/errors.pending.jsonl` and is loaded into the table when PostgreSQL is back (`flush_pending`); every record has
its own `rid`, so a record can not come twice.

There are no separate cards or summaries of errors: the daily report (`DailyReport`, 00:00 in `report_timezone`) is
the one card in `logs`, with the line «Ошибок: X» or «Ошибок нет». Other daily lines join it as `sections`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import traceback as tb
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import asyncpg

from autocash.core import logcard
from autocash.core.storage.pg import Database, is_connection_error
from autocash.core.storage.writer import BatchWriter

log = logging.getLogger(__name__)

# kind -> the line of the daily report. Other TZ add their kinds here (TZ-03, 04, 07, 09).
KINDS: dict[str, str] = {
    "ingest_fixed": "сообщения исправлены",
    "ingest_skeleton": "скелеты сообщений",
    "ingest_rejected": "сообщения не приняты",
    "module_retry": "сбои модулей (повтор)",
    "module_failed": "модуль не обработал",
    "buffer_restart": "перезапуски буфера",
    "outbox_simplified": "отправлено упрощённо",
    "outbox_internal": "внутренние ошибки Outbox",
}

PENDING_FILE = "errors.pending.jsonl"
_COLUMNS = ("rid", "at", "source", "kind", "module", "account_id", "chat_id", "msg_id", "trace_id", "task_id",
            "error", "details", "traceback")
_INSERT = (
    f"INSERT INTO errors ({', '.join(_COLUMNS)}) "
    "VALUES ($1::uuid, $2::timestamptz, $3, $4, $5, $6, $7, $8, $9::uuid, $10, $11, $12, $13) "
    "ON CONFLICT (rid) DO NOTHING"
)


def clean(value: Any) -> str | None:
    """A text PostgreSQL accepts: NUL is escaped (text and jsonb do not take it)."""
    if value is None:
        return None
    return str(value).replace("\x00", "\\x00")


def _uuid(value: Any) -> str | None:
    if value is None:
        return None
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return None


def _int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if -(2**63) <= n < 2**63 else None


class ErrorJournal:
    def __init__(self, db: Database, writer: BatchWriter, pending_path: Path) -> None:
        self._db = db
        self._writer = writer
        self.pending_path = pending_path
        self._unconfirmed: dict[str, dict[str, Any]] = {}
        self._closed = False
        self._flush_lock = asyncio.Lock()
        self.recorded = 0

    # ---- recording ---------------------------------------------------------------------------------
    def record(self, kind: str, source: str, *, error: str | None = None, exc: BaseException | None = None,
               details: str | None = None, module: str | None = None, account_id: int | None = None,
               chat_id: int | None = None, msg_id: int | None = None, trace_id: Any = None,
               task_id: int | None = None) -> str:
        """One error into the journal; returns its `rid`. Never raises and never blocks."""
        try:
            return self._record(kind, source, error=error, exc=exc, details=details, module=module,
                                account_id=account_id, chat_id=chat_id, msg_id=msg_id, trace_id=trace_id,
                                task_id=task_id)
        except Exception:  # the journal of errors must not become a source of errors
            log.exception("errors: the record %s / %s failed", kind, source)
            return ""

    def _record(self, kind: str, source: str, *, error: str | None, exc: BaseException | None,
                details: str | None, module: str | None, account_id: int | None, chat_id: int | None,
                msg_id: int | None, trace_id: Any, task_id: int | None) -> str:
        trace = None
        if exc is not None:
            error = error or f"{type(exc).__name__}: {exc}"
            trace = "".join(tb.format_exception(exc))
        tid = _uuid(trace_id)
        if trace_id is not None and tid is None:
            details = f"{details or ''}\ntrace_id: {trace_id}".strip()
        rid = str(uuid.uuid4())
        row: dict[str, Any] = {
            "rid": rid, "at": datetime.now(UTC).isoformat(), "source": clean(source) or "?", "kind": clean(kind) or "?",
            "module": clean(module), "account_id": _int(account_id), "chat_id": _int(chat_id), "msg_id": _int(msg_id),
            "trace_id": tid, "task_id": _int(task_id), "error": clean(error), "details": clean(details),
            "traceback": clean(trace),
        }
        self.recorded += 1
        # One line in run.log; no details there: they may hold the texts of players (TZ-00, step 2).
        log.warning("errors: %s [%s%s] chat=%s msg=%s task=%s %s", kind, source, f"/{module}" if module else "",
                    chat_id, msg_id, task_id, (error or "")[:300])
        if self._closed or not self._db.available:
            self._spill([row])
            return rid
        self._unconfirmed[rid] = row
        self._writer.submit(lambda conn: self._insert(conn, [row]),
                            after=lambda _: self._confirmed(rid),
                            on_error=lambda e: self._rejected(rid, e))
        return rid

    def record_file(self, kind: str, source: str, **kwargs: Any) -> str:
        """The record straight to the file, synchronously: before the process ends (TZ-07, buffer_restart)."""
        closed, self._closed = self._closed, True
        try:
            return self.record(kind, source, **kwargs)
        finally:
            self._closed = closed

    def _confirmed(self, rid: str) -> None:
        self._unconfirmed.pop(rid, None)

    def _rejected(self, rid: str, exc: BaseException) -> None:
        row = self._unconfirmed.pop(rid, None)
        log.error("errors: the record %s was not accepted by PostgreSQL: %r (%s)", rid, exc,
                  json.dumps(row, ensure_ascii=False)[:2000] if row else "")

    @staticmethod
    async def _insert(conn: asyncpg.Connection, rows: list[dict[str, Any]]) -> None:
        def at(value: Any) -> datetime:
            return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))

        await conn.executemany(_INSERT, [
            (r["rid"], at(r["at"]), r["source"], r["kind"], r.get("module"), r.get("account_id"), r.get("chat_id"),
             r.get("msg_id"), r.get("trace_id"), r.get("task_id"), r.get("error"), r.get("details"),
             r.get("traceback")) for r in rows])

    # ---- the file of records made while PostgreSQL was down ------------------------------------------
    def _spill(self, rows: list[dict[str, Any]]) -> None:
        try:
            self.pending_path.parent.mkdir(parents=True, exist_ok=True)
            with self.pending_path.open("a", encoding="utf-8") as f:
                for row in rows:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            log.exception("errors: %d records could not be saved to %s", len(rows), self.pending_path)

    def close(self) -> None:
        """At the stop: records not yet committed go to the file (loaded at the next start)."""
        self._closed = True
        if self._unconfirmed:
            rows, self._unconfirmed = list(self._unconfirmed.values()), {}
            self._spill(rows)

    async def flush_pending(self) -> int:
        """Records of the file -> the table (ON CONFLICT rid: never twice). The file is renamed first, so records
        added meanwhile wait for the next flush."""
        async with self._flush_lock:
            work = self.pending_path.with_suffix(".processing")
            if not work.exists():
                if not self.pending_path.exists():
                    return 0
                self.pending_path.replace(work)
            rows = []
            for line in work.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    log.warning("errors: a broken line of %s is skipped: %r", work.name, line[:200])
                    continue
                if isinstance(row, dict) and row.get("rid") and row.get("kind"):
                    rows.append(row)
            if rows:
                try:
                    async with self._db.pool.acquire() as conn:
                        await self._insert(conn, rows)
                except Exception as exc:
                    if not is_connection_error(exc):
                        log.exception("errors: %s could not be loaded", work.name)
                    raise
            work.unlink()
            if rows:
                log.info("errors: %d records of %s loaded", len(rows), PENDING_FILE)
            return len(rows)

    async def purge(self, days: int, batch: int = 5000) -> int:
        """Records older than `days` (retention.errors_days), in batches."""
        removed = 0
        while True:
            status = await self._db.pool.execute(
                "DELETE FROM errors WHERE id IN (SELECT id FROM errors WHERE at < now() - make_interval(days => $1) "
                "ORDER BY id LIMIT $2)", days, batch)
            n = int(status.split()[-1])
            removed += n
            if n < batch:
                return removed
            await asyncio.sleep(0.05)


# ---- the daily report -----------------------------------------------------------------------------------
# A section of the report: (day start, day end) -> its lines (label, value); no lines - no section that day.
Section = Callable[[datetime, datetime], Awaitable[list[tuple[str, str]]]]
CHECK_S = 60.0


async def error_lines(conn: asyncpg.Connection, start: datetime, end: datetime) -> tuple[int, list[tuple[str, str]]]:
    """«Ошибок: X» and its breakdown by kind (most first), modules in brackets."""
    rows = await conn.fetch(
        "SELECT kind, module, count(*) AS n FROM errors WHERE at >= $1 AND at < $2 GROUP BY kind, module",
        start, end)
    by_kind: dict[str, dict[str, int]] = {}
    for r in rows:
        by_kind.setdefault(r["kind"], {})[r["module"] or ""] = int(r["n"])
    total = sum(sum(m.values()) for m in by_kind.values())
    lines = []
    for kind, mods in sorted(by_kind.items(), key=lambda kv: (-sum(kv[1].values()), kv[0])):
        n = sum(mods.values())
        named = sorted(((m, c) for m, c in mods.items() if m), key=lambda mc: (-mc[1], mc[0]))
        value = str(n) + (f" ({', '.join(f'{m} {c}' for m, c in named)})" if named else "")
        lines.append((KINDS.get(kind, kind), value))
    return total, lines


class DailyReport:
    """One card in `logs` per day of `report_timezone`, at 00:00 for the day that ended; a day missed while
    Autocash was down - at the next start (only the last day). `daily_reports` keeps the days already sent."""

    def __init__(self, timezone: Callable[[], str], db: Database,
                 send: Callable[[asyncpg.Connection, logcard.Card, str], Awaitable[int | None]],
                 enqueue: Callable[[list[int]], None]) -> None:
        self._tz = timezone
        self._db = db
        self._send = send
        self._enqueue = enqueue
        self.sections: list[Section] = []
        self.after_send: list[Callable[[], None]] = []  # e.g. counters of the day start again (TZ-10)

    def bounds(self, now: datetime | None = None) -> tuple[date, datetime, datetime]:
        tz = ZoneInfo(self._tz())
        day = (now or datetime.now(UTC)).astimezone(tz).date() - timedelta(days=1)
        start = datetime.combine(day, time(0), tz)
        return day, start, datetime.combine(day + timedelta(days=1), time(0), tz)

    async def build(self, day: date, start: datetime, end: datetime) -> tuple[logcard.Card, int]:
        async with self._db.pool.acquire() as conn:
            total, lines = await error_lines(conn, start, end)
        extra: list[tuple[str, str]] = []
        for section in self.sections:
            try:
                extra += await section(start, end)
            except Exception as exc:
                if is_connection_error(exc):
                    raise
                log.exception("daily report: a section failed")
        title = f"Отчёт за {day:%d.%m}"
        if total:
            c = logcard.card("Ядро", title, logcard.ERROR).row("Ошибок", str(total))
            for label, value in lines:
                c.row(label, value)
        else:
            c = logcard.card("Ядро", title).row("", "Ошибок нет")
        for label, value in extra:
            c.row(label, value)
        return c, total

    async def tick(self, now: datetime | None = None) -> bool:
        """Send the report of the day that ended, unless it was sent; True when sent now."""
        day, start, end = self.bounds(now)
        if await self._db.pool.fetchval("SELECT 1 FROM daily_reports WHERE day = $1", day):
            return False
        card, total = await self.build(day, start, end)
        async with self._db.pool.acquire() as conn, conn.transaction():
            fresh = await conn.fetchval(
                "INSERT INTO daily_reports (day, errors, text) VALUES ($1, $2, $3) "
                "ON CONFLICT DO NOTHING RETURNING day",
                day, total, card.plain())
            if fresh is None:
                return False
            task_id = await self._send(conn, card, f"daily_report:{day.isoformat()}")
        if task_id:
            self._enqueue([task_id])
        for hook in self.after_send:
            hook()
        log.info("daily report for %s sent: %d errors", day, total)
        return True

    async def run(self, every: float = CHECK_S) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if not is_connection_error(exc):
                    log.exception("daily report failed")
            await asyncio.sleep(every)
