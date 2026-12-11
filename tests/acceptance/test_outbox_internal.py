"""TZ-09: internal errors of the Outbox are attempts, never a loop once a second (D-OBX-15)."""

from __future__ import annotations

import asyncio
import itertools
import time
from typing import Any, ClassVar

import pytest

from autocash.core.app import App
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.modules.api import Context, Event, Module
from tests.conftest import ACCOUNT, KASSA, KASSA2, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for


class Owner(Module):
    """A module that makes outbound tasks and listens to `outbox.failed` of its own tasks."""

    name: ClassVar[str] = "owner"
    protocols: ClassVar[list[str]] = ["outbox.failed"]

    def __init__(self) -> None:
        self.failed: list[tuple[int, dict[str, Any]]] = []

    async def handle(self, event: Event, ctx: Context) -> None:
        return None

    async def on_protocol(self, protocol: str, subject: int, data: dict[str, Any]) -> None:
        self.failed.append((subject, data))


class Other(Owner):
    name: ClassVar[str] = "other"


@pytest.fixture
def cfg(config: dict[str, Any]) -> dict[str, Any]:
    config["outbox"] = {**config["outbox"], "retry_base_s": 0.05, "max_attempts": 4}
    return config


async def _app(app_factory: AppFactory, cfg: dict[str, Any], *modules: Module) -> App:
    return await started(app_factory(cfg=cfg, modules=list(modules)))


async def _create(app: App, draft: OutboundDraft, module: str = "owner") -> int:
    create = app.modules[0].services.outbox  # type: ignore[union-attr]
    assert create is not None
    task_id = await create(draft, module)
    assert task_id is not None
    return task_id


async def _task(app: App, task_id: int) -> Any:
    return await app.db.pool.fetchrow("SELECT * FROM outbound_tasks WHERE id = $1", task_id)


async def _kinds(app: App) -> list[str]:
    await app.writer.flush()
    return [r["kind"] for r in await app.db.pool.fetch("SELECT kind FROM errors ORDER BY id")]


async def test_broken_formatting_goes_as_plain_text(app_factory: AppFactory, fake: FakeTelegram,
                                                    cfg: dict[str, Any]) -> None:
    owner = Owner()
    app = await _app(app_factory, cfg, owner)
    client = app.pool.accounts[ACCOUNT].client
    real = client.send_message

    async def picky(chat_id: int, text: str, **kw: Any) -> int:
        if kw.get("entities") or kw.get("markup"):
            raise ValueError("our conversion of the formatting broke")
        return await real(chat_id, text, **kw)

    client.send_message = picky  # type: ignore[method-assign]
    task_id = await _create(app, OutboundDraft(chat_id=KASSA, text="итог: 5", rule="t", kind="notify",
                                               entities=[{"_": "MessageEntityBold", "offset": 0, "length": 4}],
                                               dedup_key="t:fmt"))
    await wait_for(lambda: _task(app, task_id), what="the task")

    async def delivered() -> bool:
        return (await _task(app, task_id))["status"] == "delivered"

    await wait_for(delivered, 15, "delivered simplified")
    row = await _task(app, task_id)
    assert row["simplified"] is True and row["attempts"] == 2
    assert [t for _, chat, t, _ in fake.sent if chat == KASSA] == ["итог: 5"]
    kinds = await _kinds(app)
    assert kinds == ["outbox_internal", "outbox_simplified"]
    details = await app.db.pool.fetchval("SELECT details FROM errors WHERE kind = 'outbox_simplified'")
    assert "entities" in details
    assert owner.failed == []


async def test_nothing_to_simplify_ends_internal_error_and_the_owner_hears_once(
    app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]
) -> None:
    owner, other = Owner(), Other()
    app = await _app(app_factory, cfg, owner, other)
    client = app.pool.accounts[ACCOUNT].client

    async def broken_pin(chat_id: int, msg_id: int) -> None:
        raise TypeError("our code broke on the pin")

    client.pin_message = broken_pin  # type: ignore[method-assign]
    started_at = time.monotonic()
    broken = await _create(app, OutboundDraft(chat_id=KASSA, text="", rule="t.pin", kind="notify", action="pin",
                                              pin_msg_id=1, dedup_key="t:pin"))
    good = [await _create(app, OutboundDraft(chat_id=KASSA2, text=f"ok {i}", rule="t", kind="notify",
                                             dedup_key=f"t:ok:{i}"), "other") for i in range(3)]

    async def finished() -> bool:
        return (await _task(app, broken))["finished_at"] is not None

    await wait_for(finished, 15, "the final status")
    row = await _task(app, broken)
    assert (row["status"], row["reason_code"]) == ("not_delivered", "INTERNAL_ERROR")
    assert row["attempts"] <= 4
    codes = [r["error_code"] for r in await app.db.pool.fetch(
        "SELECT error_code FROM outbound_attempts WHERE task_id = $1 ORDER BY id", broken)]
    assert codes and all(c.startswith("INTERNAL:") for c in codes)
    # The other tasks did not wait for it.
    for task_id in good:
        async def sent(t: int = task_id) -> bool:
            return (await _task(app, t))["status"] == "delivered"

        await wait_for(sent, 5, f"task {task_id} delivered")
    assert time.monotonic() - started_at < 10
    await app.protocols.run_pending()
    await wait_for(lambda: owner.failed, 10, "the protocol")
    assert [s for s, _ in owner.failed] == [broken]
    data = owner.failed[0][1]
    assert (data["module"], data["action"], data["reason"]) == ("owner", "pin", "INTERNAL_ERROR")
    assert other.failed == []  # only the owner of the task hears of it
    assert "outbox_internal" in await _kinds(app)
    # A restart does not repeat the protocol.
    await app.stop()
    owner2 = Owner()
    app2 = await _app(app_factory, cfg, owner2, Other())
    await app2.protocols.run_pending()
    await asyncio.sleep(0.3)
    assert owner2.failed == []


async def test_a_routing_error_is_retried_with_a_pause_then_final(
    app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]
) -> None:
    owner = Owner()
    app = await _app(app_factory, cfg, owner)
    real = app.outbox._choose
    calls: list[float] = []

    def choose(task: Any) -> Any:
        if task.chat_id == KASSA:
            calls.append(time.monotonic())
            raise KeyError("a bug of the router")
        return real(task)

    app.outbox._choose = choose  # type: ignore[method-assign]
    broken = await _create(app, OutboundDraft(chat_id=KASSA, text="x", rule="t", kind="notify", dedup_key="t:r"))
    good = await _create(app, OutboundDraft(chat_id=KASSA2, text="y", rule="t", kind="notify", dedup_key="t:g"))

    async def finished() -> bool:
        return (await _task(app, broken))["finished_at"] is not None

    await wait_for(finished, 15, "the final status")
    row = await _task(app, broken)
    assert (row["status"], row["reason_code"], row["attempts"]) == ("not_delivered", "INTERNAL_ERROR", 4)
    assert len(calls) == 4
    gaps = [b - a for a, b in itertools.pairwise(calls)]
    assert gaps[-1] > gaps[0]  # the pause grows
    assert (await _task(app, good))["status"] == "delivered"
