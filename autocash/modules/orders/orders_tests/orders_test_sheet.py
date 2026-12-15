"""orders: the Google sheet of the kassas (D-ORDERS-21) - the CSV is parsed by its header, its rows replace the old
ones, the manager of a row goes to the kassa with the same name. No network: the fetch is replaced."""

from __future__ import annotations

from typing import Any

import pytest

from autocash.modules.orders import orders_sheet
from autocash.modules.orders.orders_tests.orders_test_banks import orders_app
from autocash.modules.orders.orders_tests.orders_test_cassa import cassa
from tests.conftest import AppFactory
from tests.fake_telegram.server import FakeTelegram

HEAD = ("Структура,Касса,cash_name Название кассы,cash_work_tg_account Контактные данные,cash_group Канал в тг,"
        "Менеджер,cash_city Город,cashier_tg_id ID TG,manager_name ,manager_work_tg_account ,manager_tg_id \n")
CSV = HEAD + ("Россия RUB,1494248,Echo Pay,@Akpref,,Лена,Ульяновск,8939400914,\n"
              "Россия RUB,1349261,Pulpy,,https://t.me/x,Vlad,Москва,8259310634,Мен.\n"
              ",,,,,,,,\n"
              "Россия RUB,1359023,Premier,,,Vlad,Москва,нет,\n")


def test_parse_by_the_header() -> None:
    rows = orders_sheet.parse(CSV)
    assert [(r.row_no, r.name, r.manager, r.cashier_tg, r.epos) for r in rows] == [
        (2, "Echo Pay", "Лена", 8939400914, "1494248"), (3, "Pulpy", "Vlad", 8259310634, "1349261"),
        (5, "Premier", "Vlad", None, "1359023")]
    with pytest.raises(ValueError):
        orders_sheet.parse("a,b\n1,2\n")


async def test_sync_replaces_rows_and_sets_managers(app_factory: AppFactory, fake: FakeTelegram,
                                                    config: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    app = await orders_app(app_factory, fake, config)
    pool = app.db.pool
    pulpy = await cassa(pool, "Pulpy")
    texts = iter([CSV, HEAD + "Россия RUB,1349261,Pulpy,,,Данил,Москва,8259310634,\n"])
    monkeypatch.setattr(orders_sheet, "_fetch", lambda url, timeout_s: next(texts))
    services = app.modules[[m.name for m in app.modules].index("orders")].services
    assert services is not None
    assert await orders_sheet.sync(services, "x", "Лист2") == 3
    assert await pool.fetchval("SELECT manager FROM orders_cassa WHERE cassa_id = $1", pulpy) == "Vlad"
    assert await pool.fetchval("SELECT cassa_id FROM orders_cassa_sheet WHERE name = 'Pulpy'") == pulpy
    assert await orders_sheet.sync(services, "x", "Лист2") == 1  # the rows of the tab are replaced
    assert await pool.fetchval("SELECT count(*) FROM orders_cassa_sheet") == 1
    assert await pool.fetchval("SELECT manager FROM orders_cassa WHERE cassa_id = $1", pulpy) == "Данил"
