"""TZ-10: separate PostgreSQL pools of the core, the modules and the reports; at most 4 connections a module
(D-DB-1)."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

import pytest

from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.modules.api import Context, Event, Module
from tests.conftest import KASSA, KASSA2, PLAYER, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for


class Hog(Module):
    """Takes its connections with long queries."""

    name: ClassVar[str] = "hog"
    subscriptions: ClassVar[list[str]] = ["test.keyed"]

    async def handle(self, event: Event, ctx: Context) -> None:
        return None

    async def hog(self, n: int, seconds: float) -> None:
        assert self.services is not None
        pool = self.services.db.pool
        await asyncio.gather(*(pool.execute("SELECT pg_sleep($1)", seconds) for _ in range(n)))


class Quick(Module):
    name: ClassVar[str] = "quick"
    subscriptions: ClassVar[list[str]] = ["test.note"]

    def __init__(self) -> None:
        self.done: list[float] = []

    async def handle(self, event: Event, ctx: Context) -> None:
        await ctx.fetchrow("SELECT 1")
        self.done.append(time.monotonic())


async def test_a_greedy_module_holds_back_neither_the_core_nor_other_modules(
    app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    hog, quick = Hog(), Quick()
    app = await started(app_factory(cfg=config, modules=[hog, quick]))
    caplog.set_level(logging.WARNING)
    busy = asyncio.create_task(hog.hog(10, 3.0))
    await asyncio.sleep(0.5)  # the hog has its 4 connections, 6 more queries wait for them
    t0 = time.monotonic()
    fake.post(KASSA, PLAYER, "note fast")
    await wait_for(lambda: quick.done, 5, "the other module")
    assert quick.done[0] - t0 < 1.5
    create = quick.services.outbox  # type: ignore[union-attr]
    assert create is not None
    t1 = time.monotonic()
    await create(OutboundDraft(chat_id=KASSA2, text="out", rule="t", kind="notify", dedup_key="t:iso"), "quick")
    await wait_for(lambda: any(c == KASSA2 for _, c, _, _ in fake.sent), 5, "the send")
    assert time.monotonic() - t1 < 1.5
    # The hog never had more than 4 connections at once, and its waits were noticed.
    assert app.db.module_pool("hog").max_used <= 4
    await busy
    assert any("hog" in r.getMessage() and "ожидание соединения" in r.getMessage() for r in caplog.records)
    assert app.db.waits.get("hog", 0) >= 1


async def test_the_daily_report_shows_db_waits_over_the_threshold(
    app_factory: AppFactory, config: dict[str, Any]
) -> None:
    config["db"] = {"wait_report_min": 2}
    app = await started(app_factory(cfg=config))
    day, start, end = app.daily_report.bounds(datetime.now(UTC) + timedelta(days=1))
    card, _ = await app.daily_report.build(day, start, end)
    assert "Ожидание БД" not in card.plain()
    app.db.waits.update({"cbc": 3, "orders": 1})
    card, _ = await app.daily_report.build(day, start, end)
    assert "Ожидание БД: 4 (cbc 3, orders 1)" in card.plain()
