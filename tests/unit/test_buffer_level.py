"""The level of the SQLite buffer follows the backlog of the upload, not the size of the file (D-OBX-13)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from autocash.core.buffer import sqlite_buffer
from autocash.core.buffer.sqlite_buffer import BACKLOG_ENTER, SqliteBuffer

PAD = "x" * 1500


def record(i: int) -> dict[str, Any]:
    return {"ukey": f"k{i}", "trace_id": f"t{i}", "src_priority": 5, "text": PAD}


async def fill(buf: SqliteBuffer, start: int, count: int) -> None:
    await asyncio.gather(*(buf.append(record(i)) for i in range(start, start + count)))


async def upload_all(buf: SqliteBuffer) -> None:
    while rows := await buf.fetch_pending(1000):
        await buf.mark_uploaded([r.seq for r in rows])


async def test_a_big_file_with_a_few_events_waiting_does_not_flap(tmp_path: Path) -> None:
    """The file stays big after a purge: a live message that waits for the next batch is not a backlog."""
    buf = SqliteBuffer(tmp_path / "b.sqlite", soft_limit_mb=1, hard_limit_mb=2000)
    levels: list[tuple[str, int]] = []
    buf.on_level = lambda level, size, pending: levels.append((level, pending))
    await buf.start()
    try:
        await fill(buf, 0, 1500)  # ~2.3 MB: over the soft limit
        await upload_all(buf)
        assert buf._size() >= buf._soft
        for i in range(1500, 1560):  # live messages: each waits a moment for its upload
            await buf.append(record(i))
            await upload_all(buf)
        assert levels == [] and buf.level == "ok"
    finally:
        await buf.stop()


async def test_a_real_backlog_raises_the_level_once_and_clears_it_with_hysteresis(tmp_path: Path) -> None:
    buf = SqliteBuffer(tmp_path / "b.sqlite", soft_limit_mb=1, hard_limit_mb=2000)
    levels: list[tuple[str, int]] = []
    buf.on_level = lambda level, size, pending: levels.append((level, pending))
    await buf.start()
    try:
        await fill(buf, 0, BACKLOG_ENTER + 500)
        await buf.append(record(10_000))  # the level is looked at before each batch of appends
        assert [level for level, _ in levels] == ["soft"] and levels[0][1] >= BACKLOG_ENTER
        rows = await buf.fetch_pending(BACKLOG_ENTER)  # the upload catches up, but not to the end
        await buf.mark_uploaded([r.seq for r in rows])
        await buf.append(record(10_001))
        assert buf.level == "soft"  # still more than BACKLOG_LEAVE waiting: no "back to normal" yet
        await upload_all(buf)
        await buf.append(record(10_002))
        assert [level for level, _ in levels] == ["soft", "ok"]
    finally:
        await buf.stop()


async def test_a_file_that_is_mostly_free_pages_is_rebuilt_at_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                    caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setattr(sqlite_buffer, "SHRINK_MIN_BYTES", 0)
    path = tmp_path / "b.sqlite"
    buf = SqliteBuffer(path)
    await buf.start()
    await fill(buf, 0, 1500)
    await upload_all(buf)
    keep = await buf.fetch_pending(10)
    assert keep == []
    await buf.purge(-1.0)  # everything uploaded goes: the pages are free, the file is as big as before
    await buf.append(record(99_999))  # one event that waits stays through the rebuild
    await buf.stop()
    big = path.stat().st_size
    assert big > 1_000_000

    again = SqliteBuffer(path)
    with caplog.at_level("INFO"):
        await again.start()
    try:
        assert path.stat().st_size < big / 4
        assert "file rebuilt" in caplog.text
        rows = await again.fetch_pending(10)
        assert [r.payload["ukey"] for r in rows] == ["k99999"]
    finally:
        await again.stop()


def test_the_warning_about_the_buffer_is_rate_limited_and_back_to_normal_follows_a_warning() -> None:
    from functools import partial
    from types import SimpleNamespace

    from autocash.core.app import App

    seen: list[tuple[str, str]] = []
    fake = SimpleNamespace(
        alerts=SimpleNamespace(alarm=lambda c: seen.append(("alarm", str(c.title))),
                               logs=lambda c: seen.append(("logs", str(c.title)))),
        _buffer_alarm_at=float("-inf"), _buffer_alarmed=False)
    level = partial(App._on_buffer_level, fake)  # type: ignore[arg-type]
    mb = 1024 * 1024
    level("ok", 600 * mb, 0)  # nothing was said: nothing to take back
    level("soft", 600 * mb, 3000)
    level("ok", 600 * mb, 10)
    level("soft", 600 * mb, 3000)  # again within the half hour: silent
    level("ok", 600 * mb, 10)  # ... and so is the return
    level("hard", 1100 * mb, 9000)  # the limit itself is always told
    assert seen == [("alarm", "Буфер SQLite приближается к лимиту"), ("logs", "Буфер SQLite вернулся в норму"),
                    ("alarm", "Буфер SQLite достиг лимита")]
