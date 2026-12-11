"""TZ-04: a failed module processing is repeated by the core (D-QUEUE-1)."""

from __future__ import annotations

import asyncio
import time
from typing import Any, ClassVar

from autocash.core.app import App
from autocash.modules.api import Context, Event, Module
from tests.conftest import KASSA, PLAYER, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import wait_for


class Flaky(Module):
    """Fails the first `fails` runs of every message whose key is in `bad`; records the order of the runs."""

    name: ClassVar[str] = "flaky"
    subscriptions: ClassVar[list[str]] = ["test.keyed"]
    concurrency: ClassVar[int] = 4
    retry_safe: ClassVar[bool] = True

    def __init__(self, fails: int = 1, bad: tuple[str, ...] = ("A",)) -> None:
        self.fails = fails
        self.bad = bad
        self.tries: dict[str, int] = {}
        self.done: list[tuple[str, str, float]] = []

    async def handle(self, event: Event, ctx: Context) -> None:
        key, n = event.fields["key"], event.fields["n"]
        tag = f"{key}{n}"
        self.tries[tag] = self.tries.get(tag, 0) + 1
        if key in self.bad and n == "1" and self.tries[tag] <= self.fails:
            raise RuntimeError(f"boom {tag}")
        self.done.append((key, n, time.monotonic()))
        ctx.upsert_entity("test.last", key, attrs={"n": n})


class Unsafe(Flaky):
    name: ClassVar[str] = "unsafe"
    retry_safe: ClassVar[bool] = False


def _cfg(config: dict[str, Any], delays: list[float]) -> dict[str, Any]:
    return {**config, "queue": {"retry_delays_s": delays}}


async def _start(app_factory: AppFactory, config: dict[str, Any], modules: list[Module],
                 delays: list[float]) -> App:
    app = app_factory(cfg=_cfg(config, delays), modules=modules)
    await app.start()
    await asyncio.wait_for(app.ready.wait(), 240)
    return app


async def _status(app: App, module: str) -> list[tuple[str, str, str | None, int]]:
    rows = await app.db.pool.fetch(
        "SELECT m.text, t.status, t.reason_code, t.attempt FROM trace_module t JOIN messages m USING (trace_id) "
        "WHERE t.module = $1 ORDER BY m.ingest_id", module)
    return [(r["text"], r["status"], r["reason_code"], r["attempt"]) for r in rows]


async def _kinds(app: App) -> list[tuple[str, str]]:
    await app.writer.flush()
    return [(r["kind"], r["details"]) for r in await app.db.pool.fetch("SELECT kind, details FROM errors ORDER BY id")]


async def test_one_failure_is_processed_on_the_repeat_key_order_kept_other_keys_go_on(
    app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]
) -> None:
    flaky = Flaky()
    app = await _start(app_factory, config, [flaky], [1.0])
    started = time.monotonic()
    for n in (1, 2, 3):
        fake.post(KASSA, PLAYER, f"key: A\nn: {n}")
    fake.post(KASSA, PLAYER, "key: B\nn: 1")
    await app.idle(timeout=30)
    # A1 failed once and was processed by the repeat; A2, A3 waited for it; B went on without waiting.
    assert [(k, n) for k, n, _ in flaky.done if k == "A"] == [("A", "1"), ("A", "2"), ("A", "3")]
    when = {f"{k}{n}": t - started for k, n, t in flaky.done}
    assert when["B1"] < 0.9 <= when["A1"] <= when["A2"] <= when["A3"]
    rows = await _status(app, "flaky")
    assert [r[1] for r in rows] == ["processed"] * 4
    assert rows[0][3] == 1  # one repeat
    kinds = await _kinds(app)
    assert [k for k, _ in kinds] == ["module_retry"] and "повтор 1 из 3" in kinds[0][1]


async def test_retry_safe_gives_three_repeats_unsafe_one_then_failed(
    app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]
) -> None:
    safe, unsafe = Flaky(fails=99), Unsafe(fails=99)
    app = await _start(app_factory, config, [safe, unsafe], [0.05, 0.05, 0.05])
    fake.post(KASSA, PLAYER, "key: A\nn: 1")
    fake.post(KASSA, PLAYER, "key: A\nn: 2")
    await app.idle(timeout=30)
    assert safe.tries["A1"] == 4 and unsafe.tries["A1"] == 2  # 1 + 3 repeats / 1 + 1 repeat
    # The key is free after the final refusal: the next message of the key is processed.
    assert [(k, n) for k, n, _ in safe.done] == [("A", "2")] and [(k, n) for k, n, _ in unsafe.done] == [("A", "2")]
    assert (await _status(app, "flaky"))[0][1:] == ("failed", "MODULE_ERROR", 3)
    assert (await _status(app, "unsafe"))[0][1:] == ("failed", "MODULE_ERROR", 1)
    inbound = await app.db.pool.fetchval(
        "SELECT i.status FROM trace_inbound i JOIN messages m USING (trace_id) WHERE m.text = 'key: A\nn: 1'")
    assert inbound == "failed"
    kinds = sorted(k for k, _ in await _kinds(app))
    assert kinds == ["module_failed"] * 2 + ["module_retry"] * 4
    # /retry can repeat a failed one by hand.
    safe.fails = 0
    trace = await app.db.pool.fetchval("SELECT trace_id::text FROM trace_module WHERE module = 'flaky' "
                                       "AND status = 'failed'")
    assert await app.queues.retry([(trace, "flaky")]) == [(trace, "flaky")]
    await app.idle(timeout=30)
    assert (await _status(app, "flaky"))[0][1] == "processed"


async def test_a_planned_repeat_survives_a_restart(
    app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]
) -> None:
    flaky = Flaky(fails=1)
    app = await _start(app_factory, config, [flaky], [3.0])
    fake.post(KASSA, PLAYER, "key: A\nn: 1")

    async def planned() -> bool:
        return bool((await _status(app, "flaky")) and (await _status(app, "flaky"))[0][1] == "retry")

    await wait_for(planned, 15, "the repeat is planned")
    retry_at = await app.db.pool.fetchval("SELECT extract(epoch FROM retry_at) FROM trace_module")
    await app.stop()

    again = Flaky(fails=0)
    app2 = await _start(app_factory, config, [again], [3.0])
    await wait_for(lambda: again.done, 20, "the repeat after the restart")
    assert time.time() >= float(retry_at) - 0.2  # not before its time
    await app2.idle(timeout=30)
    rows = await _status(app2, "flaky")
    assert rows[0][1] == "processed"


async def test_stuck_waiting_tasks_go_back_to_work_once(
    app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]
) -> None:
    """Step 5: the one-time migration 030 turns the old 'waiting' MODULE_TIMEOUT into a planned repeat."""
    from autocash.core.storage.pg import MIGRATIONS_DIR

    broken = Flaky(fails=99)
    app = await _start(app_factory, config, [broken], [0.05])
    fake.post(KASSA, PLAYER, "key: A\nn: 1")
    await app.idle(timeout=30)
    # The state before TZ-04: finished as 'waiting', the inbound task waiting too.
    await app.db.pool.execute("UPDATE trace_module SET status = 'waiting', reason_code = 'MODULE_TIMEOUT', attempt = 0")
    await app.db.pool.execute("UPDATE trace_inbound SET status = 'waiting', finished_at = NULL")
    await app.stop()

    fixed = Flaky(fails=0)
    app2 = await _start(app_factory, config, [fixed], [0.05])
    await app2.db.pool.execute((MIGRATIONS_DIR / "030_retry_stuck.sql").read_text(encoding="utf-8"))
    assert (await _status(app2, "flaky"))[0][1:] == ("retry", "MODULE_TIMEOUT", 0)
    await app2.db.pool.execute("UPDATE trace_module SET retry_at = now()")  # not a minute in the test
    await app2.stop()
    app3 = await _start(app_factory, config, [fixed], [0.05])
    await wait_for(lambda: fixed.done, 90, "the stuck message processed")
    await app3.idle(timeout=30)
    assert (await _status(app3, "flaky"))[0][1] == "processed"
    assert await app3.db.pool.fetchval("SELECT status FROM trace_inbound") == "processed"
