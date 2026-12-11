"""TZ-12: ctx.tx() - writes of a module with their results, the reply and the mark of the core atomic (D-CTX-1)."""

from __future__ import annotations

import asyncio
from typing import ClassVar

from autocash.core.app import App
from autocash.core.record import MessageRecord
from autocash.modules.api import Context, Event, Module
from tests.conftest import KASSA, PLAYER, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started

TABLE = "CREATE TABLE IF NOT EXISTS test_appeals (id bigserial PRIMARY KEY, text text NOT NULL)"


class Appeals(Module):
    """Opens an «appeal», reads its number and answers with it - in one ctx.tx()."""

    name: ClassVar[str] = "appeals"
    subscriptions: ClassVar[list[str]] = ["test.note"]

    def __init__(self) -> None:
        self.calls = 0
        self.fail_after_insert = False

    async def handle(self, event: Event, ctx: Context) -> None:
        self.calls += 1
        async with ctx.tx() as conn:
            number = await conn.fetchval("INSERT INTO test_appeals (text) VALUES ($1) RETURNING id",
                                         event.record.text)
            ctx.execute("UPDATE test_appeals SET text = text || ' (отмечено)' WHERE id = $1", number)
            ctx.reply(f"Обращение #{number}", rule="test.appeal")
            if self.fail_after_insert:
                raise RuntimeError("broken after the insert")


async def _app(app_factory: AppFactory, mod: Appeals) -> App:
    app = await started(app_factory(modules=[mod]))
    await app.db.pool.execute(TABLE)
    return app


def _replies(fake: FakeTelegram) -> list[str]:
    return [t for _, chat, t, _ in fake.sent if chat == KASSA and t.startswith("Обращение")]


async def test_insert_reply_and_mark_are_atomic(app_factory: AppFactory, fake: FakeTelegram) -> None:
    mod = Appeals()
    app = await _app(app_factory, mod)
    fake.post(KASSA, PLAYER, "note один")
    await app.idle()
    rows = await app.db.pool.fetch("SELECT id, text FROM test_appeals")
    assert [(r["id"], r["text"]) for r in rows] == [(1, "note один (отмечено)")]
    assert _replies(fake) == ["Обращение #1"]
    status = await app.db.pool.fetchval("SELECT status FROM trace_module WHERE module = 'appeals'")
    assert status == "processed"


async def test_an_exception_writes_nothing_and_sends_nothing(app_factory: AppFactory, fake: FakeTelegram) -> None:
    mod = Appeals()
    mod.fail_after_insert = True
    app = await _app(app_factory, mod)
    fake.post(KASSA, PLAYER, "note сбой")
    await app.idle(timeout=30)
    assert await app.db.pool.fetchval("SELECT count(*) FROM test_appeals") == 0
    assert _replies(fake) == []
    assert await app.db.pool.fetchval(
        "SELECT count(*) FROM outbound_tasks WHERE module = 'appeals'") == 0
    # The core repeated it (TZ-04, retry_safe False: one repeat) and gave up: failed, still nothing written.
    assert mod.calls == 2
    assert await app.db.pool.fetchval("SELECT status FROM trace_module WHERE module = 'appeals'") == "failed"


async def test_a_repeat_of_a_processed_event_changes_nothing(app_factory: AppFactory, fake: FakeTelegram) -> None:
    mod = Appeals()
    app = await _app(app_factory, mod)
    fake.post(KASSA, PLAYER, "note один")
    await app.idle()
    row = await app.db.pool.fetchrow("SELECT * FROM messages WHERE text = 'note один'")
    app.queues.queue("appeals").force(MessageRecord.from_row(row))  # the same event once more (a crash, a refill)
    app.queues.queue("appeals").wake.set()
    await asyncio.sleep(0.2)
    await app.idle()
    assert mod.calls == 2
    assert await app.db.pool.fetchval("SELECT count(*) FROM test_appeals") == 1  # the second insert rolled back
    assert _replies(fake) == ["Обращение #1"]


async def test_tx_only_inside_handle_and_only_once(app_factory: AppFactory, fake: FakeTelegram) -> None:
    class Twice(Appeals):
        name: ClassVar[str] = "twice"
        errors: ClassVar[list[str]] = []

        async def handle(self, event: Event, ctx: Context) -> None:
            async with ctx.tx():
                pass
            try:
                async with ctx.tx():
                    pass
            except RuntimeError as exc:
                self.errors.append(str(exc))

    mod = Twice()
    app = await _app(app_factory, mod)
    fake.post(KASSA, PLAYER, "note x")
    await app.idle()
    assert mod.errors == ["one ctx.tx() per handle()"]
    outside = Context(Event(MessageRecord.from_row(await app.db.pool.fetchrow("SELECT * FROM messages LIMIT 1"))),
                      "x", app.db, {}, "v")
    try:
        async with outside.tx():
            pass
    except RuntimeError as exc:
        assert "inside handle" in str(exc)
    else:
        raise AssertionError("ctx.tx() outside handle must fail")
