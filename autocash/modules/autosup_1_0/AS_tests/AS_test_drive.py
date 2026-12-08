"""AS 1.0: the test drive (D-AS-34) sends only between the accounts of `drive_accounts` and into asdebug / tech."""

from __future__ import annotations

from typing import Any

import pytest

from autocash.core.app import App
from autocash.modules.autosup_1_0.AS_module import Autosup10Module
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for

TESTER = 9642
STRANGER = 9643
GROUP = -1001000009642  # no role: refused


@pytest.fixture
def cfg(config: dict[str, Any]) -> dict[str, Any]:
    config["modules"] = {"role_manager": {},
                         "autosup_1_0": {"config": {"accounts": [], "drive_accounts": [ACCOUNT, TESTER]}}}
    return config


async def put(app: App, account: int, chat: int, text: str) -> int:
    drive_id: int = await app.db.pool.fetchval(
        "INSERT INTO as1_drive (account_id, chat_id, text) VALUES ($1, $2, $3) RETURNING id", account, chat, text)
    return drive_id


async def done(app: App, drive_id: int) -> bool:
    return bool(await app.db.pool.fetchval("SELECT done_at IS NOT NULL FROM as1_drive WHERE id = $1", drive_id))


async def test_the_drive_sends_only_where_allowed(app_factory: AppFactory, fake: FakeTelegram,
                                                  cfg: dict[str, Any]) -> None:
    for user in (TESTER, STRANGER):
        fake.add_chat(user, "private", f"user {user}", members=(ACCOUNT,))
    fake.add_chat(GROUP, "supergroup", "other", members=(ACCOUNT,))
    app = await started(app_factory(cfg=cfg, modules=[RoleManagerModule({TESTER: "admin"}), Autosup10Module()]))
    ok = await put(app, ACCOUNT, TESTER, "как пополнить?")
    bad = [await put(app, ACCOUNT, STRANGER, "x"), await put(app, ACCOUNT, GROUP, "y"),
           await put(app, 777, TESTER, "z")]
    for i in (ok, *bad):
        await wait_for(lambda i=i: done(app, i), timeout=30, what=f"drive #{i} taken")
    await wait_for(lambda: any(c == TESTER and t == "как пополнить?" for _, c, t, _ in fake.sent), timeout=30,
                   what="the allowed message sent")
    errors = [await app.db.pool.fetchval("SELECT error FROM as1_drive WHERE id = $1", i) for i in bad]
    assert all(errors) and not await app.db.pool.fetchval("SELECT error FROM as1_drive WHERE id = $1", ok)
    assert not any(c in (STRANGER, GROUP) for _, c, _, _ in fake.sent)
