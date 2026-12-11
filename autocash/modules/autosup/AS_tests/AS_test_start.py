"""AS: «Добрый день» of the operator starts Autosup in the chat (D-AS-21, customer 2026-12-03)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from autocash.modules.autosup.AS_module import ASConfig
from autocash.modules.autosup.AS_tests.AS_test_flow import KNOWN, as_logs, asked, stage_is, ww_app
from autocash.modules.ticket_system import TS_api
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import wait_for

C = ASConfig()


@pytest.fixture
def cfg(config: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    folder = tmp_path / "accounts" / f"acc_{ACCOUNT} test"
    folder.mkdir(parents=True)
    (folder / "account.yaml").write_text('work_hours: "00:00-24:00"\n', encoding="utf-8")
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {},
                         "autosup": {"config": {"default_enabled": True, "ask_amount_date": True,
                                                "reply_wait_s": 0.3, "grace_s": 1.0,
                                                "open_wait_s": 0.3, "greetings": ["Здравствуйте!"],
                                                "accounts_dir": str(tmp_path / "accounts")}},
                         "ticket_system": {"config": {"burst_s": 1.0}}}
    return config


async def test_the_operator_hands_an_appeal_he_talks_in_to_autosup(app_factory: AppFactory, fake: FakeTelegram,
                                                                   cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    fake.post(KNOWN, KNOWN, "Здравствуйте")
    await wait_for(lambda: stage_is(app, KNOWN, "C-ask"), what="unknown -> «Какой у вас вопрос?»")
    fake.post(KNOWN, ACCOUNT, "Здравствуйте, слушаю")  # the operator: Autosup keeps away from now on
    fake.post(KNOWN, KNOWN, "вывод не пришёл")
    await wait_for(lambda: app.db.pool.fetchval("SELECT category = 'withdrawal' FROM ts_appeals"), what="category")
    await wait_for(lambda: stage_is(app, KNOWN, "Q"), what="the operator keeps it: Q")
    fake.post(KNOWN, ACCOUNT, "Добрый день")  # the operator hands the chat over
    await wait_for(lambda: asked(fake, KNOWN, C.open_ask_id_ww_text), what="the flow: the ID")
    await wait_for(lambda: any("запустил автосап" in t for t in as_logs(fake)), what="the record in logs")


async def test_messages_autosup_never_saw_make_an_appeal(app_factory: AppFactory, fake: FakeTelegram,
                                                         cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    TS_api.accept_from(datetime.now(UTC) + timedelta(hours=1))  # as if written before Autocash started
    fake.post(KNOWN, KNOWN, "депозит не пришёл")
    await app.idle()
    assert await app.db.pool.fetchval("SELECT count(*) FROM ts_appeals") == 0
    TS_api.accept_from(datetime.now(UTC) - timedelta(seconds=1))
    fake.post(KNOWN, ACCOUNT, "Добрый день")
    await wait_for(lambda: asked(fake, KNOWN, C.open_ask_id_d_text), what="the flow of a deposit: the ID")
    assert not any(t.startswith("Здравствуйте!") for _, c, t, _ in fake.sent if c == KNOWN)  # no second hello


async def test_each_account_leads_its_own_appeal_of_the_player(app_factory: AppFactory, fake: FakeTelegram,
                                                               cfg: dict[str, Any], tmp_path: Path) -> None:
    """D-TS-15: the player writes to two accounts; Autosup is off on the first, on on the second - two appeals, and
    the second account handles its own at once, with no «Добрый день»."""
    from autocash.modules.autosup.AS_module import AutosupModule
    from autocash.modules.autosup_1_0.AW.AW_module import AwayModule
    from autocash.modules.orders.orders_module import OrdersModule
    from autocash.modules.players import players_store
    from autocash.modules.players.players_module import PlayersModule
    from autocash.modules.role_manager.RM_module import RoleManagerModule
    from autocash.modules.ticket_system.TS_module import TicketSystemModule
    from tests.helpers import ACC2, started

    folder = tmp_path / "accounts" / f"acc_{ACC2} test2"
    folder.mkdir(parents=True)
    (folder / "account.yaml").write_text('work_hours: "00:00-24:00"\n', encoding="utf-8")
    fake.add_chat(KNOWN, "private", "player", members=(ACCOUNT,))
    rm = RoleManagerModule({KNOWN: "user"})
    app = await started(app_factory(cfg=cfg, accounts=(ACCOUNT, ACC2), modules=[
        rm, PlayersModule(), OrdersModule(), AutosupModule(), AwayModule(), TicketSystemModule()]))
    await players_store.add_link(app.db.pool, KNOWN, "5550001234", source="test")
    autosup = next(m for m in app.modules if isinstance(m, AutosupModule))
    autosup.switch[ACCOUNT] = False  # Dmitry: off
    fake.post(KNOWN, KNOWN, "вывод не пришёл")  # to the first account
    await wait_for(lambda: app.db.pool.fetchval("SELECT count(*) = 1 FROM ts_appeals"), what="the first appeal")
    fake.chats[KNOWN].members = {ACC2}  # now the player writes to the second account
    fake.post(KNOWN, KNOWN, "вывод не пришёл, помогите")
    await wait_for(lambda: app.db.pool.fetchval("SELECT count(*) = 2 FROM ts_appeals WHERE is_open"),
                   what="an appeal of each account")
    await wait_for(lambda: any(acc == ACC2 and chat == KNOWN and t.endswith(C.open_ask_id_ww_text)
                               for acc, chat, t, _ in fake.sent), what="the second account asks the ID")
    assert not any(acc == ACCOUNT and chat == KNOWN for acc, chat, _, _ in fake.sent)  # the first one is silent


async def test_messages_written_before_the_account_was_in_the_pool_are_read_from_telegram(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    """The player wrote before the account joined the pool: Autocash never got it. «Добрый день» reads the dialog."""
    from tests.fake_telegram.server import FakeMessage

    app = await ww_app(app_factory, fake, cfg)
    fake._acct_seq[ACCOUNT] += 1
    fake.chats[KNOWN].messages.append(FakeMessage(KNOWN, KNOWN, "вывод не пришёл, код Ab1c",
                                                  datetime.now(UTC) - timedelta(minutes=30),
                                                  {ACCOUNT: fake._acct_seq[ACCOUNT]}))
    assert await app.db.pool.fetchval("SELECT count(*) FROM messages WHERE chat_id = $1", KNOWN) == 0
    fake.post(KNOWN, ACCOUNT, "Добрый день")
    await wait_for(lambda: asked(fake, KNOWN, C.open_ask_id_ww_text), what="the flow of a withdrawal: the ID")
    assert await app.db.pool.fetchval("SELECT category FROM ts_appeals WHERE tg_id = $1", KNOWN) == "withdrawal"
