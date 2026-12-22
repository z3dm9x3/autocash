"""The switch «Outbox» of an account (the site, tab Accounts, D-POOL-SW-1): off - nothing is sent through it, the
task waits; on again - it goes."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

import pytest

from autocash.core.outbox import OBX_outbox
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.pool import switches
from autocash.modules.api import Context, Event, Module
from tests.conftest import ACCOUNT, KASSA, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for


class Owner(Module):
    name: ClassVar[str] = "owner"

    async def handle(self, event: Event, ctx: Context) -> None:
        return None


@pytest.mark.parametrize("bound", [False, True])
async def test_an_account_with_outbox_off_sends_nothing(app_factory: AppFactory, fake: FakeTelegram,
                                                        config: dict[str, Any], tmp_path: Path,
                                                        monkeypatch: pytest.MonkeyPatch, bound: bool) -> None:
    monkeypatch.setattr(OBX_outbox, "MUTED_RECHECK_S", 0.3)
    monkeypatch.setattr(switches, "CHECK_EVERY_S", 0.0)
    file = tmp_path / switches.FILE
    switches.save(file, {ACCOUNT: {"outbox": False}})
    owner = Owner()
    app = await started(app_factory(cfg=config, modules=[owner]))
    app.outbox.switches = switches.Switches(file)
    create = owner.services.outbox  # type: ignore[union-attr]
    assert create is not None
    task_id = await create(OutboundDraft(chat_id=KASSA, text="итог", rule="t", kind="notify", dedup_key="t:sw",
                                         via_account=ACCOUNT if bound else None), "owner")

    async def status() -> str:
        return str(await app.db.pool.fetchval("SELECT status FROM outbound_tasks WHERE id = $1", task_id))

    await wait_for(lambda: _waiting(app, task_id), 10, "the task waits")
    assert not [s for s in fake.sent if s[1] == KASSA]
    switches.save(file, {ACCOUNT: {"outbox": True}})

    async def delivered() -> bool:
        return await status() == "delivered"

    await wait_for(delivered, 15, "delivered after the switch is on")
    assert [t for _, chat, t, _ in fake.sent if chat == KASSA] == ["итог"]


async def _waiting(app: Any, task_id: int) -> bool:
    row = await app.db.pool.fetchrow("SELECT status, last_wait_reason FROM outbound_tasks WHERE id = $1", task_id)
    return row is not None and row["last_wait_reason"] == "ACCOUNT_PAUSED"
