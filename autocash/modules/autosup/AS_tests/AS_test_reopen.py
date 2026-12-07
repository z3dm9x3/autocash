"""AS: the deposit 30+, «закрыто игнором» and the return of the player, the timers, the pinned ID (D-AS-17, D-TS-14,
customer 2026-12-02) - on the fake Telegram.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from autocash.modules.autosup.AS_module import ASConfig, plain_id
from autocash.modules.autosup.AS_tests.AS_test_flow import (
    BOT,
    CONFIRM,
    DOPG,
    KNOWN,
    KNOWN_MEL,
    WWG,
    as_logs,
    asked,
    deposit,
    stage_is,
    to,
    withdrawal,
    ww_app,
)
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
                                                "reply_wait_s": 0.3, "grace_s": 1.0, "open_wait_s": 0.3,
                                                "greetings": ["Здравствуйте!"], "more_after_minutes": 1.0 / 60,
                                                "accounts_dir": str(tmp_path / "accounts")}},
                         "ticket_system": {"config": {"burst_s": 1.0}}}
    return config


def fast(cfg: dict[str, Any], **values: Any) -> None:
    cfg["modules"]["autosup"]["config"].update(values)


async def row(app: Any) -> Any:
    return await app.db.pool.fetchrow("SELECT id, stage, status, class, case_type, is_open, close_reason, reopens "
                                      "FROM ts_appeals WHERE tg_id = $1 ORDER BY id DESC LIMIT 1", KNOWN)


async def status_is(app: Any, status: str) -> bool:
    r = await row(app)
    return r is not None and r["status"] == status


async def receipt_card(app: Any, fake: FakeTelegram, dep: int, minutes_ago: int) -> int:
    """The card [ДЕПОЗИТ] with the receipt of the deposit in the DOP group; the deposit waits (no ✅, no ❌)."""
    msg = fake.post(DOPG, BOT, f"[ДЕПОЗИТ]\nDeposit ID: {dep}\nID: {KNOWN_MEL}")
    pool = app.db.pool
    await pool.execute(
        "INSERT INTO orders_deposit_messages (chat_id, msg_id, deposit_id, kind, message_date, fields, source) "
        "VALUES ($1, $2, $3, 'receipt', now() - make_interval(mins => $4), '{}', 'test')",
        DOPG, msg.id_for(0), dep, minutes_ago)
    await pool.execute("UPDATE orders_deposits SET status = 'receipt', receipt_at = now() - make_interval(mins => $2) "
                       "WHERE deposit_id = $1", dep, minutes_ago)
    return msg.id_for(0)


async def test_a_deposit_stuck_25_minutes_asks_the_kassa_and_is_watched_till_it_is_credited(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    await deposit(app, fake, 31415, 5000, triangle=False)
    await receipt_card(app, fake, 31415, 27)
    fake.post(KNOWN, KNOWN, f"пополнил, не пришло {KNOWN_MEL}")
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the deposit offered")
    fake.post(KNOWN, KNOWN, "да")
    await wait_for(lambda: asked(fake, KNOWN, C.d_stuck_text), what="«Ускорим ваше зачисление»")
    r = await row(app)
    assert (r["stage"], r["class"], r["case_type"]) == ("D-stuck", "problem", "Депозит 30+")
    # No cashier is known: the request to the kassa has no tags.
    await wait_for(lambda: f"Проверьте заявку 31415\n{KNOWN_MEL}" in to(fake, DOPG), what="the request to the kassa")
    await wait_for(lambda: any("завис" in t for t in as_logs(fake)), what="the record of the delay")
    fake.post(KNOWN, KNOWN, "ну что там?")  # the player is not answered while the deposit is watched
    fake.post(KNOWN, ACCOUNT, "Успешно зачислено")  # nor does the operator switch Autosup off
    await asyncio.sleep(1.5)
    assert (await row(app))["stage"] == "D-stuck"
    await app.db.pool.execute("UPDATE orders_deposits SET status = 'success', final_at = now() "
                              "WHERE deposit_id = 31415")
    await wait_for(lambda: asked(fake, KNOWN, C.d_credited_text), what="«Успешно зачислено»")
    await wait_for(lambda: any("зачислен через" in t for t in as_logs(fake)), what="the delay of the kassa")
    await wait_for(lambda: asked(fake, KNOWN, C.more_texts[0]), what="the extra question")


async def test_a_deposit_under_25_minutes_is_watched_and_becomes_stuck(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    fast(cfg, d_stuck_minutes=10.0)
    app = await ww_app(app_factory, fake, cfg)
    await deposit(app, fake, 31415, 5000, triangle=False)
    await receipt_card(app, fake, 31415, 5)
    fake.post(KNOWN, KNOWN, f"пополнил, не пришло {KNOWN_MEL}")
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the deposit offered")
    fake.post(KNOWN, KNOWN, "да")
    await wait_for(lambda: asked(fake, KNOWN, C.d_wait_text), what="the factage of the term")
    await asyncio.sleep(1.0)
    assert (await row(app))["stage"] == "D-wait"  # no extra question while the deposit is watched
    await app.db.pool.execute("UPDATE orders_deposits SET receipt_at = now() - interval '11 minutes'")
    await wait_for(lambda: stage_is(app, KNOWN, "D-stuck"), what="D-stuck after the minutes")
    await wait_for(lambda: asked(fake, KNOWN, C.d_stuck_text), what="«Ускорим ваше зачисление»")


async def test_a_screenshot_is_not_a_receipt(app_factory: AppFactory, fake: FakeTelegram,
                                             cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    await deposit(app, fake, 31415, 5000)
    await deposit(app, fake, 27182, 7000)
    fake.post(KNOWN, KNOWN, f"депозит не пришёл {KNOWN_MEL}")
    await wait_for(lambda: asked(fake, KNOWN, C.d_receipt_text), what="the PDF asked")
    fake.post(KNOWN, KNOWN, "", media_type="photo")
    await wait_for(lambda: sum(t.endswith(C.d_receipt_text) for t in to(fake, KNOWN)) == 2, what="the PDF again")
    assert (await row(app))["stage"] == "D-receipt"


async def test_the_silence_after_the_extra_question_is_ignored_and_the_player_comes_back(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    fast(cfg, more_silence_hours=1.0 / 3600)
    app = await ww_app(app_factory, fake, cfg)
    await withdrawal(app, fake, WWG, tg=KNOWN, mel=KNOWN_MEL, code="Ab1c", success=True)
    fake.post(KNOWN, KNOWN, f"вывод не пришёл {KNOWN_MEL}")
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the withdrawal offered")
    fake.post(KNOWN, KNOWN, "да")
    await wait_for(lambda: status_is(app, "ignored"), what="закрыто игнором")
    first = await row(app)
    assert not first["is_open"]
    fake.post(KNOWN, KNOWN, "так и не пришло")
    # The same appeal opens again and the order is offered again.
    await wait_for(lambda: sum(t == CONFIRM for t in to(fake, KNOWN)) == 2, what="the order again")
    r = await row(app)
    assert (r["id"], r["is_open"], r["reopens"], r["stage"]) == (first["id"], True, 1, "W-order")
    fake.post(KNOWN, KNOWN, "да")
    await wait_for(lambda: stage_is(app, KNOWN, "W-wait"), what="the decision again")


async def test_the_same_code_after_the_silence_skips_the_question(app_factory: AppFactory, fake: FakeTelegram,
                                                                  cfg: dict[str, Any]) -> None:
    fast(cfg, more_silence_hours=1.0 / 3600)
    app = await ww_app(app_factory, fake, cfg)
    await withdrawal(app, fake, WWG, tg=KNOWN, mel=KNOWN_MEL, code="Ab1c", success=True)
    fake.post(KNOWN, KNOWN, f"вывод Ab1c {KNOWN_MEL}")
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the withdrawal")
    fake.post(KNOWN, KNOWN, "да")
    await wait_for(lambda: status_is(app, "ignored"), what="закрыто игнором")
    fake.post(KNOWN, KNOWN, "Ab1c")
    await wait_for(lambda: app.db.pool.fetchval("SELECT reopens = 1 FROM ts_appeals WHERE tg_id = $1", KNOWN),
                   what="opened again")
    await wait_for(lambda: sum(t.endswith(C.ww_wait_text) for t in to(fake, KNOWN)) == 2, what="the decision again")
    assert sum(t == CONFIRM for t in to(fake, KNOWN)) == 1  # not asked again


async def test_ignored_at_the_code_then_closed_for_good(app_factory: AppFactory, fake: FakeTelegram,
                                                        cfg: dict[str, Any]) -> None:
    fast(cfg, silence_hours=1.0 / 3600, final_hours=3.0 / 3600)
    app = await ww_app(app_factory, fake, cfg)
    await withdrawal(app, fake, WWG, tg=KNOWN, mel=KNOWN_MEL, code="Ab1c")
    await withdrawal(app, fake, WWG, tg=KNOWN, mel=KNOWN_MEL, code="Cd2e")
    await app.db.pool.execute("UPDATE orders_withdrawals SET message_date = now() - interval '2 days'")  # D-AS-27
    fake.post(KNOWN, KNOWN, f"вывод не пришёл {KNOWN_MEL}")
    await wait_for(lambda: asked(fake, KNOWN, C.ww_code_text), what="the code asked")
    await wait_for(lambda: status_is(app, "ignored"), what="закрыто игнором")
    await wait_for(lambda: status_is(app, "cancelled"), what="closed for good")


async def test_no_category_in_6_hours_is_cancelled(app_factory: AppFactory, fake: FakeTelegram,
                                                   cfg: dict[str, Any]) -> None:
    fast(cfg, no_type_hours=2.0 / 3600)
    app = await ww_app(app_factory, fake, cfg)
    fake.post(KNOWN, KNOWN, "Здравствуйте")
    await wait_for(lambda: status_is(app, "cancelled"), what="cancelled")
    assert (await row(app))["close_reason"] == "no_type"


def test_the_message_pinned_is_the_melid_alone_or_with_the_code() -> None:
    assert plain_id("1234567890", "1234567890")
    assert plain_id("1234567890 Ab1c", "1234567890")
    assert plain_id("Ab1c\n1234567890", "1234567890")
    assert not plain_id("ID 1234567890", "1234567890")
    assert not plain_id("мой айди 1234567890", "1234567890")
    assert not plain_id("1234567890 вывод не пришёл", "1234567890")
