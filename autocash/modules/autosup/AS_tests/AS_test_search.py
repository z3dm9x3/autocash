"""AS: the deposit found with no question about the amount or the time (customer 2026-12-03, D-AS-26) - the number of
the order the player gave, the file name, the text of the PDF (PDFR) among the candidates, the number asked last.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from autocash.modules.autosup.AS_flow import parse_amount
from autocash.modules.autosup.AS_module import ASConfig
from autocash.modules.autosup.AS_receipt import facts, match, order_numbers
from autocash.modules.autosup.AS_tests.AS_test_flow import (
    CONFIRM,
    KNOWN,
    KNOWN_MEL,
    asked,
    deposit,
    stage_is,
    to,
    ww_app,
)
from autocash.modules.pdf_reader.PDFR_tests.PDFR_make import make_pdf
from autocash.modules.ticket_system.TS_search import MSK, Deposit, is_candidate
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
                         "autosup": {"config": {"default_enabled": True, "ask_amount_date": False,
                                                "reply_wait_s": 0.3, "grace_s": 1.0, "open_wait_s": 0.3,
                                                "greetings": ["Здравствуйте!"],
                                                "accounts_dir": str(tmp_path / "accounts")}},
                         "ticket_system": {"config": {"burst_s": 1.0}}}
    return config


def forwarded(fake: FakeTelegram) -> list[int]:
    return [src for _, chat, _, src, _ in fake.forwards if chat == KNOWN]


async def test_the_number_of_the_order_finds_it_with_no_receipt(app_factory: AppFactory, fake: FakeTelegram,
                                                                 cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    await deposit(app, fake, 1537286, 440, triangle=False)
    card = await deposit(app, fake, 1537287, 440, triangle=False)
    fake.post(KNOWN, KNOWN, f"проверьте платёж {KNOWN_MEL}")
    fake.post(KNOWN, KNOWN, "Заявка #1 537 287 создана.\nEPOS ID: 1496632\nID: 1854182953")
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the order by its number")
    assert forwarded(fake) == [card]
    assert not asked(fake, KNOWN, C.d_receipt_text)


async def test_no_receipt_asks_the_receipt_not_the_recent_deposit(app_factory: AppFactory, fake: FakeTelegram,
                                                                   cfg: dict[str, Any]) -> None:
    app = await ww_app(app_factory, fake, cfg)
    await deposit(app, fake, 1537001, 500, triangle=False)
    fake.post(KNOWN, KNOWN, f"депозит не пришёл {KNOWN_MEL}")
    await wait_for(lambda: asked(fake, KNOWN, C.d_receipt_text), what="the receipt asked")
    assert forwarded(fake) == []


async def test_the_text_of_the_pdf_names_the_candidate(app_factory: AppFactory, fake: FakeTelegram,
                                                       cfg: dict[str, Any]) -> None:
    """Two open deposits of 1000: the requisite in the receipt names one of them."""
    app = await ww_app(app_factory, fake, cfg)
    await deposit(app, fake, 1537001, 1000, triangle=False)
    card = await deposit(app, fake, 1537002, 1000, triangle=False)
    await app.db.pool.execute("UPDATE orders_deposits SET requisite = CASE deposit_id WHEN 1537002 "
                              "THEN '+79785715073' ELSE '2200 0305 8278 5078' END, requisite_at = now()")
    fake.files["receipt_03.12.2026.pdf"] = make_pdf(
        ["Perevod po SBP", "Summa 1 000 RUB", "03.12.2026 16:28:55", "Phone +7 (978) 571-50-73"])
    fake.post(KNOWN, KNOWN, f"депозит не пришёл {KNOWN_MEL}")
    fake.post(KNOWN, KNOWN, "", media_type="pdf", file_name="receipt_03.12.2026.pdf")
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the deposit by the text of the receipt")
    assert forwarded(fake) == [card]
    assert not asked(fake, KNOWN, C.d_amount_text)


async def test_no_candidate_asks_the_number_and_the_number_finds_it(app_factory: AppFactory, fake: FakeTelegram,
                                                                    cfg: dict[str, Any]) -> None:
    """Only credited long ago and cancelled by the player: the number is asked; the answer «1537003» finds it."""
    app = await ww_app(app_factory, fake, cfg)
    card = await deposit(app, fake, 1537003, 700, triangle=False, status="success")
    await deposit(app, fake, 1537004, 700, triangle=False, status="cancelled")
    await app.db.pool.execute("UPDATE orders_deposits SET final_at = now() - interval '1 day', "
                              "cancel_reason = 'Отменена пользователем'")
    fake.post(KNOWN, KNOWN, f"депозит не пришёл {KNOWN_MEL}")
    fake.post(KNOWN, KNOWN, "", media_type="pdf", file_name="unknown.pdf")
    await wait_for(lambda: asked(fake, KNOWN, C.d_number_text), what="the number asked")
    assert await stage_is(app, KNOWN, "D-number")
    fake.post(KNOWN, KNOWN, "1537003")
    await wait_for(lambda: CONFIRM in to(fake, KNOWN), what="the order by the number given")
    assert forwarded(fake) == [card]


def test_the_number_of_an_order_in_the_messages() -> None:
    assert order_numbers("Заявка #1 537 287 создана.\nEPOS ID: 1496632\nID: 1854182953") == [1537287]
    assert order_numbers("❌ Заявка #1538310 отменена") == [1538310]
    assert order_numbers("[ДЕПОЗИТ]\nDeposit ID: 1537485\nID: 1589196781") == [1537485]
    assert order_numbers("1537702") == [] and order_numbers("1537702", bare=True) == [1537702]
    assert order_numbers("1854182953", bare=True) == []  # a MelID is not a number of an order


def test_the_receipt_facts_and_the_match() -> None:
    f = facts("Сумма 1 000 ₽\nКомиссия 0 ₽\nДата 03.12.2026 16:28:55\nТелефон получателя +7 (978) 571-50-73")
    assert f.amounts == {Decimal(1000)} and f.phones == {"9785715073"}
    at = datetime(2026, 12, 3, 16, 20, tzinfo=MSK)
    by_phone = Deposit(1, Decimal(500), None, "open", False, -1, 1, at, None, requisite="89785715073",
                       requisite_at=at)
    by_amount_time = Deposit(2, Decimal(1000), None, "open", False, -1, 2, at, None, requisite="2200 1111 2222 3333",
                             requisite_at=at)
    by_amount = Deposit(3, Decimal(1000), None, "open", False, -1, 3, at - timedelta(days=2), None,
                        requisite="2200 4444 5555 6666", requisite_at=at - timedelta(days=2))
    assert match(f, [by_phone, by_amount_time, by_amount]) == [by_phone]
    assert match(f, [by_amount_time, by_amount]) == [by_amount_time]
    assert match(f, [by_amount]) == []  # the amount alone is not enough


def test_the_candidates() -> None:
    now = datetime.now(MSK)

    def d(status: str, **kw: Any) -> Deposit:
        return Deposit(1, Decimal(100), None, status, False, None, None, now, None, **kw)

    assert all(is_candidate(d(status), now, 2) for status in ("receipt", "open", "rejected"))
    assert is_candidate(d("cancelled", requisite="+79990000000",
                          cancel_reason="Время ожидания оплаты истекло (15 минут)"), now, 2)
    assert not is_candidate(d("cancelled", requisite="+79990000000", cancel_reason="Отменена пользователем"), now, 2)
    assert not is_candidate(d("cancelled", cancel_reason="Время ожидания оплаты истекло (15 минут)"), now, 2)
    assert is_candidate(d("success", final_at=now - timedelta(minutes=30)), now, 2)
    assert not is_candidate(d("success", final_at=now - timedelta(hours=5)), now, 2)


def test_no_amount_from_a_file_name_or_a_date() -> None:
    assert parse_amount("Документ-2026-12-03-165231.pdf") is None
    assert parse_amount("receipt_03.12.2026.pdf") is None
    assert parse_amount("Пополнение 540р") == 540 and parse_amount("на 5 000 р") == 5000
