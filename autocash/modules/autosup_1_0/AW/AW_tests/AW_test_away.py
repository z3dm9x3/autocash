"""AW: the away reply works on its own - with Autosup switched off on the account (D-AS-19)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from autocash.core.app import App
from autocash.core.pool import hours
from autocash.modules.autosup_1_0.AS_module import Autosup10Module
from autocash.modules.autosup_1_0.AW import AW_templates
from autocash.modules.autosup_1_0.AW.AW_module import AwayModule, AWConfig
from autocash.modules.autosup_1_5.AS_module import Autosup15Module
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
                         "away": {"config": {"away_text": "Сейчас нерабочее время",
                                             "templates_file": str(tmp_path / "away.json")}}}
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


async def test_no_away_reply_in_the_debug_mode_of_autosup_1_5(app_factory: AppFactory, fake: FakeTelegram,
                                                             cfg: dict[str, Any]) -> None:
    """/asd15 (D-AS-54): the same; Autosup 1.0 is not even loaded. After /asd15 off the away reply is back."""
    cfg["modules"] |= {"orders": {}, "autosup_1_5": {"config": {"open_wait_s": 0.3, "reply_wait_s": 0.3}}}
    fake.add_chat(NEW, "private", f"user {NEW}", members=(ACCOUNT,))
    app = await started(app_factory(cfg=cfg, modules=[
        RoleManagerModule({}), PlayersModule(), OrdersModule(), AwayModule(), Autosup15Module()]))
    fake.post(NEW, ACCOUNT, "/asd15")
    await wait_for(lambda: any("Отладка AS 1.5 включена" in t for t in sent_to(fake, NEW)), what="debug on")
    fake.post(NEW, NEW, "Здравствуйте, вопрос по бонусу")
    await wait_for(lambda: any("передано оператору" in t for t in sent_to(fake, NEW)), what="the answer of the debug")
    await app.idle()
    assert "Сейчас нерабочее время" not in sent_to(fake, NEW)
    fake.post(NEW, ACCOUNT, "/asd15 off")
    await wait_for(lambda: any("Отладка выключена" in t for t in sent_to(fake, NEW)), what="debug off")
    fake.post(NEW, NEW, "ау")
    await wait_for(lambda: "Сейчас нерабочее время" in sent_to(fake, NEW), what="the away reply")


async def test_the_own_template_of_the_account_and_off(app_factory: AppFactory, fake: FakeTelegram,
                                                       cfg: dict[str, Any], tmp_path: Path) -> None:
    """D-AW-3: the file of the templates (the site) wins over the config; own - its text, off - no reply."""
    path = tmp_path / "away.json"
    AW_templates.save(path, AW_templates.Templates("Общий", {ACCOUNT: {"mode": "own", "text": "Свой текст"}}))
    app = await as_app(app_factory, fake, cfg)
    fake.post(NEW, NEW, "Здравствуйте")
    await wait_for(lambda: sent_to(fake, NEW) == ["Свой текст"], what="the own template")
    await app.db.pool.execute("DELETE FROM as1_away")
    AW_templates.save(path, AW_templates.Templates("Общий", {ACCOUNT: {"mode": "own", "on": False,
                                                                       "text": "Свой текст"}}))
    fake.post(NEW, NEW, "ау")
    await app.idle()
    assert sent_to(fake, NEW) == ["Свой текст"]  # off: nothing more


def test_the_templates_file() -> None:
    t = AW_templates.parse({"common": " Общий ", "accounts": {"1": {"mode": "own", "text": ""},
                                                             "2": {"mode": "own", "text": "Два"},
                                                             "3": {"mode": "off"}, "5": {"on": False}}})
    assert (t.text_for(1), t.text_for(2), t.text_for(3), t.text_for(4)) == ("Общий", "Два", None, "Общий")
    assert t.text_for(5) is None and t.mode(3) == "common" and not t.on(3)
    assert AW_templates.seed("Текст", [5]).text_for(5) is None
    for bad in ({"common": ""}, {"common": "x", "accounts": {"a": {}}},
                {"common": "x", "accounts": {"1": {"mode": "?"}}}, {"common": "x" * (AW_templates.MAX_TEXT + 1)}):
        with pytest.raises(AW_templates.TemplateError):
            AW_templates.parse(bad)
