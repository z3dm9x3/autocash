"""AS: the map of a ticket after the player confirmed his withdrawal (D-AS-15, D-TS-12): the decision (W-solved),
the term (W-wait), the hold (W-hold), the extra question (F-more) and the farewell (F-bye) - on the fake Telegram.

The kassa, the withdrawal and its deposits come from AS_test_check (the same group of a kassa and requisite).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from autocash.core.app import App
from autocash.modules.autosup.AS_module import ASConfig
from autocash.modules.autosup.AS_tests.AS_test_check import DOPG, PLAYER, WWG, card, check_app, paid_deposit, to_ww2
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
                         "autosup": {"config": {"default_enabled": True, "ask_amount_date": True, "reply_wait_s": 0.3,
                                                "grace_s": 1.0, "greetings": ["Здравствуйте!"], "open_wait_s": 0.3,
                                                "accounts_dir": str(tmp_path / "accounts")}},
                         "ticket_system": {"config": {"burst_s": 3.0}}}
    return config


async def appeal(app: App) -> Any:
    return await app.db.pool.fetchrow("SELECT id, stage, status, case_type, is_open, close_reason FROM ts_appeals "
                                      "WHERE tg_id = $1 ORDER BY id DESC LIMIT 1", PLAYER)


async def at(app: App, stage: str) -> bool:
    row = await appeal(app)
    return row is not None and row["stage"] == stage


def to_player(fake: FakeTelegram) -> list[str]:
    return [t for _, c, t, _ in fake.sent if c == PLAYER]


def fast(cfg: dict[str, Any], **values: Any) -> None:
    cfg["modules"]["autosup"]["config"].update(values)


async def test_paid_in_full_sends_the_receipts_then_the_text_then_the_extra_question_and_closes_quietly(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    fast(cfg, more_after_minutes=1.0 / 60, more_silence_hours=2.0 / 3600)  # 1 s, 2 s
    app = await check_app(app_factory, fake, cfg)
    await card(app, fake, "Ab1c")
    receipt = await paid_deposit(app, fake, 11, 3000)
    await to_ww2(app, fake, "Ab1c")
    await wait_for(lambda: at(app, "W-solved"), what="W-solved")
    await wait_for(lambda: C.ww_solved_text in to_player(fake), what="«Успешно зачислено»")
    assert any((f[1], f[2], f[3]) == (PLAYER, DOPG, receipt) for f in fake.forwards)  # the receipt to the player
    await wait_for(lambda: at(app, "F-more"), what="the extra question after the silence")
    await wait_for(lambda: C.more_texts[0] in to_player(fake), what="«Могу ещё чем-нибудь помочь?»")
    texts = to_player(fake)
    assert texts.index(C.ww_solved_text) < texts.index(C.more_texts[0])
    await wait_for(lambda: app.db.pool.fetchval("SELECT NOT is_open FROM ts_appeals WHERE tg_id = $1", PLAYER),
                   what="closed")
    row = await appeal(app)
    assert (row["status"], row["close_reason"]) == ("ignored", "more_silence")  # закрыто игнором (D-TS-14)
    assert not any(t in to_player(fake) for t in C.bye_texts)  # no farewell


async def test_a_partly_paid_withdrawal_in_48_hours_gets_the_term(app_factory: AppFactory, fake: FakeTelegram,
                                                                 cfg: dict[str, Any]) -> None:
    app = await check_app(app_factory, fake, cfg)
    await card(app, fake, "Ab1c")
    await paid_deposit(app, fake, 11, 1000)
    await to_ww2(app, fake, "Ab1c")
    await wait_for(lambda: at(app, "W-wait"), what="W-wait")
    await wait_for(lambda: C.ww_wait_partial_text in to_player(fake), what="the term")


async def test_48_hours_after_the_tick_are_a_hold_with_eyes_on_the_order(app_factory: AppFactory,
                                                                          fake: FakeTelegram,
                                                                          cfg: dict[str, Any]) -> None:
    app = await check_app(app_factory, fake, cfg)
    pool = app.db.pool
    await pool.execute("UPDATE orders_match_settings SET since = now() - interval '5 days'")
    order = await card(app, fake, "Ab1c")
    await pool.execute("UPDATE orders_withdrawals SET message_date = now() - interval '50 hours', "
                       "edit_date = now() - interval '50 hours' WHERE chat_id = $1 AND msg_id = $2", WWG, order)
    await to_ww2(app, fake, "Ab1c")
    await wait_for(lambda: at(app, "W-hold"), what="W-hold")
    row = await appeal(app)
    assert (row["status"], row["case_type"]) == ("waiting_casher", "Вывод48")
    await wait_for(lambda: C.ww_hold_text in to_player(fake), what="the hold text")
    await wait_for(lambda: (ACCOUNT, WWG, order, C.ww_hold_reaction) in fake.reactions, what="👀 on the order")
    priority = await pool.fetchval("SELECT priority FROM outbound_tasks WHERE chat_id = $1 AND action = 'react'", WWG)
    assert priority == 8


async def test_an_answer_after_the_decision_goes_to_the_operator(app_factory: AppFactory, fake: FakeTelegram,
                                                                 cfg: dict[str, Any]) -> None:
    app = await check_app(app_factory, fake, cfg)
    await card(app, fake, "Ab1c")
    await paid_deposit(app, fake, 11, 3000)
    await to_ww2(app, fake, "Ab1c")
    await wait_for(lambda: at(app, "W-solved"), what="W-solved")
    fake.post(PLAYER, PLAYER, "деньги не пришли")
    await wait_for(lambda: at(app, "Q"), what="Q")


async def test_the_operator_asks_the_extra_question_anywhere_and_a_farewell_closes(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await check_app(app_factory, fake, cfg)
    await card(app, fake, "Ab1c")
    fake.post(PLAYER, PLAYER, "вывод Ab1c")
    await wait_for(lambda: appeal(app), what="the appeal")
    fake.post(PLAYER, ACCOUNT, "Здравствуйте! У вас остались вопросы?")  # the operator, through the account
    await wait_for(lambda: at(app, "F-more"), what="F-more by the operator")
    fake.post(PLAYER, ACCOUNT, "Всегда рад помочь!")
    await wait_for(lambda: app.db.pool.fetchval("SELECT NOT is_open FROM ts_appeals WHERE tg_id = $1", PLAYER),
                   what="closed")
    row = await appeal(app)
    assert (row["stage"], row["status"], row["close_reason"]) == ("F-bye", "done", "bye")
