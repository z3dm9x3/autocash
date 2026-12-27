"""TZ-07: the thread of the SQLite buffer never dies silently; a dead or hung thread restarts the process (D-BUF-1)."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from autocash.core.buffer.sqlite_buffer import SqliteBuffer
from tests.conftest import BOT, KASSA, LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for


def _record(n: int) -> dict[str, Any]:
    return {"ukey": f"k{n}", "trace_id": f"00000000-0000-0000-0000-{n:012d}", "kind": "message", "text": f"t{n}"}


async def test_a_failing_level_check_does_not_stop_the_intake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    buf = SqliteBuffer(tmp_path / "b.sqlite")
    await buf.start()
    try:
        def broken(conn: Any) -> None:
            raise OSError("stat failed")

        monkeypatch.setattr(buf, "_update_level", broken)
        assert await buf.append(_record(1)) == 1
        assert await buf.append(_record(2)) == 1
        assert (await buf.stats())["pending"] == 2
    finally:
        await buf.stop()


async def test_an_error_of_one_operation_fails_its_callers_and_the_thread_goes_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    buf = SqliteBuffer(tmp_path / "b.sqlite")
    await buf.start()
    try:
        real = buf._append
        calls = {"n": 0}

        def once(conn: Any, ops: Any) -> None:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("unexpected")
            real(conn, ops)

        monkeypatch.setattr(buf, "_append", once)
        with pytest.raises(RuntimeError):
            await asyncio.wait_for(buf.append(_record(1)), 5)
        assert await asyncio.wait_for(buf.append(_record(2)), 5) == 1
        assert await asyncio.wait_for(buf.ping(), 5) is None
        assert buf.alive()
    finally:
        await buf.stop()


async def test_a_dead_thread_raises_the_alarm_and_ends_the_process(
    app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]
) -> None:
    config["buffer"] = {"health_interval_s": 0.2, "health_timeout_s": 0.3}
    app = await started(app_factory(cfg=config))
    fake.post(KASSA, BOT, "note before")
    await app.idle()
    exits: list[int] = []
    app.exit = exits.append  # type: ignore[method-assign]
    app.buffer._ops.put(None)  # the thread ends as if it died
    await wait_for(lambda: exits, 15, "the exit")
    assert exits == [3]
    alarms = [t for _, chat, t, _ in fake.sent if chat == LOGS and "Буфер SQLite не отвечает" in t]
    assert len(alarms) == 1 and "поток жив: нет" in alarms[0]
    pending = (await asyncio.to_thread(app.errors.pending_path.read_text, encoding="utf-8")).splitlines()
    assert [json.loads(line)["kind"] for line in pending] == ["buffer_restart"]


async def test_the_stats_read_the_indexes_only(tmp_path: Path) -> None:
    """The stats are asked every second: they must not scan the table, whose rows carry the payloads (2026-12-27: a
    scan of 400k rows took 1.3 s and the ping waited behind it). The numbers stay the same."""
    buf = SqliteBuffer(tmp_path / "b.sqlite")
    await buf.start()
    try:
        for n in range(1, 6):
            assert await buf.append(_record(n)) == 1
        rows = await buf.fetch_pending(10)
        await buf.mark_uploaded([r.seq for r in rows[:3]])
        stats = await buf.stats()
        assert (stats["pending"], stats["total"]) == (2, 5) and stats["oldest_age"] >= 0
        plans: list[str] = []
        conn = sqlite3.connect(tmp_path / "b.sqlite")
        for query in ("SELECT count(*), min(buffered_at) FROM events WHERE uploaded_at IS NULL",
                      "SELECT count(*) FROM events WHERE uploaded_at IS NOT NULL"):
            plans += [str(r[3]) for r in conn.execute("EXPLAIN QUERY PLAN " + query)]
        conn.close()
        assert all("INDEX" in p for p in plans), plans
    finally:
        await buf.stop()
