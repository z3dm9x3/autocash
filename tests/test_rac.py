"""/rac: restart through the runner hook; any group but dop / ww, never in private chats."""

from __future__ import annotations

import asyncio
from typing import Any

from autocash.core.commands import service
from autocash.core.config.loader import bare_group_id
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import sent_by, started, wait_for

TECH, OTHER, DOP = -1001000000801, -1001000000802, -1001000000803


async def test_rac(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any], monkeypatch: Any) -> None:
    monkeypatch.setattr(service, "RAC_DELAY_S", 0.0)
    for chat in (TECH, OTHER, DOP):
        fake.add_chat(chat, "supergroup", str(chat), members=(ACCOUNT,))
    config["users"] = {9001: ["admin"]}
    app = await started(app_factory(cfg=config))
    app.store.directory.set_group(bare_group_id(TECH), "tech")
    app.store.directory.set_group(bare_group_id(DOP), "dop")
    calls: list[str] = []
    app.request_restart = calls.append
    admin = 9001
    for chat in (TECH, OTHER):
        fake.post(chat, admin, "/rac")
        await wait_for(lambda c=chat: any("Перезапуск" in t for _, t in sent_by(fake, c)), what=f"/rac in {chat}")
    await wait_for(lambda: len(calls) == 2, what="two restarts")
    fake.post(DOP, admin, "/rac")
    await asyncio.sleep(1.0)
    assert not sent_by(fake, DOP) and len(calls) == 2
