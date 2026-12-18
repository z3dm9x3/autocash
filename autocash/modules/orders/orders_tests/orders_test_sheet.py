"""orders: the Google sheet of the kassas (D-ORDERS-21) - the CSV is parsed by its header, its rows replace the old
ones, the manager of a row goes to the kassa with the same name. No network: the fetch is replaced."""

from __future__ import annotations

from typing import Any

import pytest

from autocash.modules.orders import orders_sheet
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.orders.orders_tests.orders_test_banks import orders_app
from autocash.modules.orders.orders_tests.orders_test_cassa import cassa
from autocash.modules.orders.orders_tests.orders_test_live import live_cfg
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started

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


# The sheet since 15.12 (D-ORDERS-25): English codes only, no header over the structure, the kassa and the manager;
# `manager_name` is another column.
NEW = (",,cash_name,cash_work_tg_account,cash_group,,cash_city,cashier_tg_id,manager_name,manager_work_tg_account,"
       "manager_tg_id\n"
       "Россия RUB,1333458,Vitalik Cash,@v1tOjlyk,https://t.me/x,Настя,Москва,5385872386,Мен. по открытию касс,"
       "@Milanazabota,7940643488\n"
       "Россия RUB,1412745,FastMarket,@goleodoro,,НАстя,Москва,,,,\n")


def test_parse_the_sheet_without_the_russian_header() -> None:
    rows = orders_sheet.parse(NEW)
    assert [(r.structure, r.epos, r.name, r.manager, r.city, r.cashier_tg) for r in rows] == [
        ("Россия RUB", "1333458", "Vitalik Cash", "Настя", "Москва", 5385872386),
        ("Россия RUB", "1412745", "FastMarket", "НАстя", "Москва", None)]
    with pytest.raises(ValueError):  # something stands over the place of the manager: not guessed
        orders_sheet.parse(NEW.replace("cash_group,,cash_city", "cash_group,x,cash_city", 1))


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


def test_the_contact_of_the_kassa_is_read() -> None:
    """D-BOT-11: `cash_work_tg_account` - the contact of the kassa; no column - no contact."""
    assert [r.contact for r in orders_sheet.parse(CSV)] == ["@Akpref", "", ""]
    assert [r.contact for r in orders_sheet.parse(NEW)] == ["@v1tOjlyk", "@goleodoro"]
    no_contact = NEW.replace("cash_work_tg_account", "x")
    assert [r.contact for r in orders_sheet.parse(no_contact)] == ["", ""]


async def test_refresh_reads_the_sheet_out_of_turn_not_often(app_factory: AppFactory, fake: FakeTelegram,
                                                             config: dict[str, Any],
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    """D-BOT-11: a cashier is not in the sheet - the bot reads it once more, not more often than once in the gap."""
    cfg = live_cfg(config)
    cfg["modules"]["orders"]["config"].update(sheet_id="x", sheet_tab="Все кассы", sheet_every_min=1000.0)
    app = await started(app_factory(cfg=cfg, modules=[RoleManagerModule(), PlayersModule(), OrdersModule()]))
    services = app.modules[[m.name for m in app.modules].index("orders")].services
    assert services is not None
    texts = iter([CSV, HEAD + "Россия RUB,1349261,Pulpy,,,Данил,Москва,8259310634,\n"])
    monkeypatch.setattr(orders_sheet, "_fetch", lambda url, timeout_s: next(texts))
    monkeypatch.setattr(orders_sheet, "_last_refresh", 0.0)
    assert await orders_sheet.refresh(services) is True
    assert await app.db.pool.fetchval("SELECT count(*) FROM orders_cassa_sheet") == 3
    assert await orders_sheet.refresh(services) is False  # too soon: the sheet is not read
    assert await app.db.pool.fetchval("SELECT count(*) FROM orders_cassa_sheet") == 3
    assert await orders_sheet.refresh(services, gap_s=0.0) is True
    assert await app.db.pool.fetchval("SELECT count(*) FROM orders_cassa_sheet") == 1


async def test_the_cashiers_of_the_sheet_become_casher_polygon(app_factory: AppFactory, fake: FakeTelegram,
                                                               config: dict[str, Any],
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """D-ORDERS-27: from no role or `user` - casher_polygon; a casher and a manager stay."""
    app = await orders_app(app_factory, fake, config)
    pool = app.db.pool
    await pool.execute("INSERT INTO rm_users (tg_id, role) VALUES (8939400914, 'casher'), (8259310634, 'user')")
    await pool.execute("INSERT INTO rm_users (tg_id, role) VALUES (7000001, 'manager')")
    csv = CSV + "Россия RUB,1,New,,,Vlad,Москва,7000001,\nРоссия RUB,2,Fresh,,,Vlad,Москва,7000002,\n"
    monkeypatch.setattr(orders_sheet, "_fetch", lambda url, timeout_s: csv)
    services = app.modules[[m.name for m in app.modules].index("orders")].services
    assert services is not None
    await orders_sheet.sync(services, "x", "Все кассы")
    roles = dict(await pool.fetch("SELECT tg_id, role FROM rm_users WHERE tg_id = ANY($1::bigint[])",
                                  [8939400914, 8259310634, 7000001, 7000002]))
    assert roles == {8939400914: "casher", 8259310634: "casher_polygon", 7000001: "manager", 7000002: "casher_polygon"}


def test_the_geo_by_the_structure() -> None:
    cells = ["Россия RUB", "RU / Москва", "Кыргызстан KGS", "KG / Ош", "УЗБ", "TJ / Вахш", "МД", "", "Марс"]
    assert [orders_sheet.geo_of(c) for c in cells] == [
        "Россия", "Россия", "Кыргызстан", "Кыргызстан", "Узбекистан", "Таджикистан", "Молдова", None, None]
