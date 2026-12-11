"""AW: the away reply works on its own - with Autosup switched off on the account (D-AS-19)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from autocash.core.app import App
from autocash.core.pool import hours
from autocash.modules.autosup_1_0.AS_module import Autosup10Module
from autocash.modules.autosup_1_0.AW.AW_module import AwayModule, AWConfig
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for

NEW = 9201  # writes for the first time ever


def accounts_dir(root: Path, hours: dict[int, str]) -> str:
    """Folders of the accounts with account.yaml (D-AS-8): account -> its content."""
    for account_id, text in hours.items():
        folder = root / f"acc_{account_id} test"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "account.yaml").write_text(text, encoding="utf-8")
    return str(root)


def closed_today() -> str:
    """account.yaml of an account that does not work today (whatever the time of the run)."""
    today = datetime.now(hours.MSK).weekday()
    days = ", ".join(d for i, d in enumerate(hours.DAYS) if i != today)
    return f'work_hours: "11:00-17:00"\nwork_days: [{days}]\n'


async def as_app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> App:
    if NEW not in fake.chats:
        fake.add_chat(NEW, "private", f"user {NEW}", members=(ACCOUNT,))
    return await started(app_factory(cfg=cfg, modules=[RoleManagerModule({}), PlayersModule(), AwayModule()]))


def sent_to(fake: FakeTelegram, user: int) -> list[str]:
    return [text for _, chat, text, _ in fake.sent if chat == user]



@pytest.fixture
def cfg(config: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    # Autosup is off on the account (no switch, default off); the account does not work today.
    config["modules"] = {"role_manager": {}, "players": {},
                         "away": {"config": {"away_text": "Сейчас нерабочее время"}}}
    config.setdefault("pool", {})["accounts_dir"] = accounts_dir(tmp_path / "closed", {ACCOUNT: closed_today()})
    return config


async def test_the_away_reply_goes_with_autosup_off(app_factory: AppFactory, fake: FakeTelegram,
                                                    cfg: dict[str, Any]) -> None:
    app = await as_app(app_factory, fake, cfg)
    fake.post(NEW, NEW, "Здравствуйте, вопрос по выводу")
    await wait_for(lambda: sent_to(fake, NEW) == ["Сейчас нерабочее время"], what="the away reply")
    fake.post(NEW, NEW, "ау")  # the same non-working period: no second reply
    await app.idle()
    assert sent_to(fake, NEW) == ["Сейчас нерабочее время"]
    assert AWConfig().away_text  # the default text exists


async def test_no_away_reply_in_the_debug_mode_of_autosup_1_0(app_factory: AppFactory, fake: FakeTelegram,
                                                             cfg: dict[str, Any]) -> None:
    """/asd (D-AS-30) on: the dialog is led by the debug of AS 1.0, the away reply stays silent."""
    cfg["modules"] |= {"orders": {}, "autosup_1_0": {"config": {"accounts": [], "open_wait_s": 0.3,
                                                                "reply_wait_s": 0.3}}}
    fake.add_chat(NEW, "private", f"user {NEW}", members=(ACCOUNT,))
    app = await started(app_factory(cfg=cfg, modules=[
        RoleManagerModule({}), PlayersModule(), OrdersModule(), AwayModule(), Autosup10Module()]))
    fake.post(NEW, ACCOUNT, "/asd")  # the account itself turns debug on for NEW
    await wait_for(lambda: any("Отладка AS 1.0 включена" in t for t in sent_to(fake, NEW)), what="debug on")
    fake.post(NEW, NEW, "Здравствуйте, вопрос по выводу")
    await wait_for(lambda: any("🧪" in t for t in sent_to(fake, NEW)[1:]) or len(sent_to(fake, NEW)) > 1,
                   what="the answer of the debug")
    await app.idle()
    assert "Сейчас нерабочее время" not in sent_to(fake, NEW)
    assert await app.db.pool.fetchval("SELECT count(*) FROM as1_away") == 0
