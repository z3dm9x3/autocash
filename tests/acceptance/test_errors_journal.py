"""TZ-00: the internal error journal `errors` and the daily report 00:00 (D-ERR-1)."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from autocash.core.app import App
from autocash.core.errors import ErrorJournal
from autocash.core.storage.pg import Database
from tests.acceptance.test_resilience import wait_for
from tests.conftest import LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.pgcluster import PgCluster


async def _rows(app: App) -> list[Any]:
    return list(await app.db.pool.fetch("SELECT * FROM errors ORDER BY id"))


async def test_record_with_postgres_available_goes_to_the_table(app: App) -> None:
    try:
        raise ValueError("bad\x00data")
    except ValueError as exc:
        rid = app.errors.record("module_retry", "queue", exc=exc, module="role_manager", chat_id=7001, msg_id=5,
                                trace_id="00000000-0000-0000-0000-000000000001", details="попытка 1")
    demo = next(m for m in app.modules if m.name == "demo")
    assert demo.services is not None
    rid2 = demo.services.error("module_failed", error="E", chat_id=1, trace_id="not-a-uuid")
    await app.writer.flush()
    rows = await _rows(app)
    assert [str(r["rid"]) for r in rows] == [rid, rid2]
    first, second = rows
    assert first["kind"] == "module_retry" and first["module"] == "role_manager" and first["source"] == "queue"
    assert first["error"] == "ValueError: bad\\x00data"  # NUL escaped: PostgreSQL takes no NUL
    assert "Traceback" in first["traceback"] and first["details"] == "попытка 1"
    assert str(first["trace_id"]) == "00000000-0000-0000-0000-000000000001"
    # Services.error of a module: the module is filled in; a broken trace id goes to the details.
    assert second["module"] == "demo" and second["source"] == "demo" and second["trace_id"] is None
    assert "not-a-uuid" in second["details"]


async def test_records_while_postgres_is_down_are_loaded_once(app: App, pg_cluster: PgCluster) -> None:
    await asyncio.to_thread(pg_cluster.stop)
    try:
        app.db.mark_down(OSError("test: down"))
        rids = [app.errors.record("ingest_skeleton", "uploader", error=f"e{i}") for i in range(3)]
        lines = app.errors.pending_path.read_text(encoding="utf-8").splitlines()
        assert [json.loads(line)["rid"] for line in lines] == rids
    finally:
        await asyncio.to_thread(pg_cluster.start)
    # PostgreSQL is back: the file goes to the table by itself (the db-change hook), and the file is gone.
    await app.db.wait_available()

    async def loaded() -> bool:
        return bool(await app.db.pool.fetchval("SELECT count(*) FROM errors") == 3)

    await wait_for(loaded, 30)
    await wait_for(lambda: not app.errors.pending_path.exists(), 10)
    # The same records again (a crash between the insert and the removal of the file): no duplicates.
    app.errors.pending_path.write_text("\n".join(lines) + "\n{broken", encoding="utf-8")
    assert await app.errors.flush_pending() == 3
    assert [str(r["rid"]) for r in await _rows(app)] == rids


async def test_records_not_committed_at_the_stop_survive_in_the_file(app: App, pg_dsn: str, tmp_path: Any) -> None:
    journal = ErrorJournal(app.db, app.writer, tmp_path / "errors.pending.jsonl")
    await app.writer.stop(drain=False)  # the writer is gone: the record stays unconfirmed
    rid = journal.record("buffer_restart", "buffer", error="dead")
    journal.close()
    assert json.loads(journal.pending_path.read_text(encoding="utf-8"))["rid"] == rid
    db = Database(pg_dsn)
    await db.connect()
    try:
        assert await ErrorJournal(db, app.writer, journal.pending_path).flush_pending() == 1
        assert await db.pool.fetchval("SELECT kind FROM errors WHERE rid = $1::uuid", rid) == "buffer_restart"
    finally:
        await db.close()


def _later(days: int) -> datetime:
    return datetime.now(UTC) + timedelta(days=days)


async def test_daily_report_without_errors(app: App, fake: FakeTelegram) -> None:
    now = _later(2)
    day, _, _ = app.daily_report.bounds(now)
    assert await app.daily_report.tick(now) is True
    await app.idle()
    texts = [text for _, chat, text, _ in fake.sent if chat == LOGS and "Отчёт за" in text]
    assert texts == [f"[Ядро] Отчёт за {day:%d.%m}\n└ Ошибок нет"]


async def test_daily_report_with_errors_breakdown_and_once_a_day(
    app_factory: AppFactory, fake: FakeTelegram
) -> None:
    app = app_factory()
    await app.start()
    await asyncio.wait_for(app.ready.wait(), 240)
    now = _later(3)
    day, start, _ = app.daily_report.bounds(now)
    at = start + timedelta(hours=5)
    rows = [("module_failed", "role_manager")] * 3 + [("module_failed", "autosup_1_0"), ("ingest_skeleton", None)]
    await app.db.pool.executemany(
        "INSERT INTO errors (rid, at, source, kind, module) VALUES (gen_random_uuid(), $1, 'x', $2, $3)",
        [(at, kind, module) for kind, module in rows])
    # Outside the day: not counted.
    await app.db.pool.execute(
        "INSERT INTO errors (rid, at, source, kind) VALUES (gen_random_uuid(), $1, 'x', 'ingest_fixed')",
        start - timedelta(seconds=1))
    assert await app.daily_report.tick(now) is True
    assert await app.daily_report.tick(now) is False
    await app.idle()
    texts = [text for _, chat, text, _ in fake.sent if chat == LOGS and "Отчёт за" in text]
    assert texts == [
        f"[Ядро] 🧱 Отчёт за {day:%d.%m}\n"
        "├ Ошибок: 5\n"
        "├ модуль не обработал: 4 (role_manager 3, autosup_1_0 1)\n"
        "└ скелеты сообщений: 1"
    ]
    # A restart the same day sends no second report.
    await app.stop()
    again = app_factory()
    await again.start()
    await asyncio.wait_for(again.ready.wait(), 240)
    assert await again.daily_report.tick(now) is False
    assert await again.db.pool.fetchval("SELECT errors FROM daily_reports WHERE day = $1", day) == 5


async def test_daily_report_sections_are_extension_points(app: App) -> None:
    async def waits(start: datetime, end: datetime) -> list[tuple[str, str]]:
        return [("Ожидание БД", "25 (cbc 25)")]

    app.daily_report.sections.append(waits)
    day, start, end = app.daily_report.bounds(_later(4))
    card, total = await app.daily_report.build(day, start, end)
    assert total == 0
    assert card.plain() == f"[Ядро] Отчёт за {day:%d.%m}\n├ Ошибок нет\n└ Ожидание БД: 25 (cbc 25)"


async def test_the_journal_starts_today_no_report_for_yesterday(app: App) -> None:
    """The migration marks yesterday as reported: the first report is for the day of the release."""
    assert await app.daily_report.tick() is False
