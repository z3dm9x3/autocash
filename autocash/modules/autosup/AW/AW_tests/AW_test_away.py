"""AW: the away reply works on its own - with Autosup switched off on the account (D-AS-19)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from autocash.modules.autosup.AS_module import AutosupModule
from autocash.modules.autosup.AS_tests.AS_test_autosup import NEW, accounts_dir, as_app, closed_today, sent_to
from autocash.modules.autosup.AW.AW_module import AwayModule, AWConfig
from autocash.modules.autosup_1_0.AS_module import Autosup10Module
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for


@pytest.fixture
def cfg(config: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    # Autosup is off on the account (no switch, default off); the account does not work today.
    config["modules"] = {"role_manager": {}, "players": {}, "autosup": {"config": {
        "grace_s": 1.0, "accounts_dir": accounts_dir(tmp_path / "closed", {ACCOUNT: closed_today()})}},
        "away": {"config": {"away_text": "Сейчас нерабочее время"}}}
    return config


async def test_the_away_reply_goes_with_autosup_off(app_factory: AppFactory, fake: FakeTelegram,
                                                    cfg: dict[str, Any]) -> None:
    app = await as_app(app_factory, fake, cfg)
    fake.post(NEW, NEW, "Здравствуйте, вопрос по выводу")
    await wait_for(lambda: sent_to(fake, NEW) == ["Сейчас нерабочее время"], what="the away reply")
    fake.post(NEW, NEW, "ау")  # the same non-working period: no second reply
    await app.idle()
    assert sent_to(fake, NEW) == ["Сейчас нерабочее время"]
    assert await app.db.pool.fetchval("SELECT count(*) FROM as_dialogs") == 0  # Autosup itself does nothing
    assert AWConfig().away_text  # the default text exists


async def test_no_away_reply_in_the_debug_mode_of_autosup_1_0(app_factory: AppFactory, fake: FakeTelegram,
                                                             cfg: dict[str, Any]) -> None:
    """/asd (D-AS-30) on: the dialog is led by the debug of AS 1.0, the away reply stays silent."""
    cfg["modules"] |= {"orders": {}, "autosup_1_0": {"config": {"accounts": [], "open_wait_s": 0.3,
                                                                "reply_wait_s": 0.3}}}
    fake.add_chat(NEW, "private", f"user {NEW}", members=(ACCOUNT,))
    app = await started(app_factory(cfg=cfg, modules=[
        RoleManagerModule({}), PlayersModule(), OrdersModule(), AutosupModule(), AwayModule(), Autosup10Module()]))
    fake.post(NEW, ACCOUNT, "/asd")  # the account itself turns debug on for NEW
    await wait_for(lambda: any("Отладка AS 1.0 включена" in t for t in sent_to(fake, NEW)), what="debug on")
    fake.post(NEW, NEW, "Здравствуйте, вопрос по выводу")
    await wait_for(lambda: any("🧪" in t for t in sent_to(fake, NEW)[1:]) or len(sent_to(fake, NEW)) > 1,
                   what="the answer of the debug")
    await app.idle()
    assert "Сейчас нерабочее время" not in sent_to(fake, NEW)
    assert await app.db.pool.fetchval("SELECT count(*) FROM as_away") == 0
