"""ORS: the arguments of /stat and /ors, the numbers of the card, `global`, the command in `logs` (D-ORDERS-18)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest

from autocash.core.app import App
from autocash.modules.cashcard.CK_module import CashcardModule
from autocash.modules.orders import orders_module
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.orders.orders_tests.orders_test_commands import DEV, answer
from autocash.modules.orders.ORS import ORS_args, ORS_stat
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import LOGS, PLAYER, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import sent_by, started, wait_for

TODAY = date(2026, 12, 2)
BLADE, BLADE_WW, KAMELOT = -1001000000201, -1001000000202, -1001000000203


# ---- the arguments ---------------------------------------------------------------------------------------
@pytest.mark.parametrize(("args", "kassa", "start", "end", "world"), [
    ([], None, None, None, False),
    (["pulpy", "20.12", "-", "25.12"], "pulpy", date(2026, 12, 20), date(2026, 12, 25), False),
    (["pulpy", "20.12"], "pulpy", date(2026, 12, 20), date(2026, 12, 20), False),
    (["20.12", "-", "15.03"], None, date(2025, 12, 20), date(2026, 3, 15), False),  # start after end: the year before
    (["Top", "pay", "#1", "20.12-25.12", "global"], "Top pay #1", date(2026, 12, 20), date(2026, 12, 25), True),
    (["20.12.2025", "-", "15.03.26"], None, date(2025, 12, 20), date(2026, 3, 15), False),
    (["Trust", "Pay", "2.0"], "Trust Pay 2.0", None, None, False),  # «2.0» is no date
    (["Global"], None, None, None, True),
    (["01.12", "–", "02.12"], None, date(2026, 12, 1), date(2026, 12, 2), False),
])
def test_arguments(args: list[str], kassa: str | None, start: date | None, end: date | None, world: bool) -> None:
    q = ORS_args.parse(args, TODAY)
    assert (q.kassa, q.start, q.end, q.world) == (kassa, start, end, world)


@pytest.mark.parametrize("args", [["1.1", "2.2", "3.3"], ["20.12", "25.12"], ["20.12.2026", "-", "25.12.2025"]])
def test_bad_arguments_are_a_text_for_the_person(args: list[str]) -> None:
    with pytest.raises(ValueError):
        ORS_args.parse(args, TODAY)


# ---- the numbers -----------------------------------------------------------------------------------------
def at(day: str, hm: str) -> datetime:
    return datetime.fromisoformat(f"{day}T{hm}:00+00:00").astimezone(UTC)


async def put(app: App, dep: int, chat: int, status: str, amount: float, *, day: str = "2025-12-21",
              check_s: int | None = None, no_check: bool = False) -> None:
    created = at(day, "09:00")
    receipt_at = None if no_check or status in ("open", "cancelled") else created
    final = None if receipt_at is None or check_s is None else datetime.fromtimestamp(
        receipt_at.timestamp() + check_s, UTC)
    await app.db.pool.execute(
        "INSERT INTO orders_deposits (deposit_id, amount, receipt_amount, status, chat_id, created_at, receipt_at, "
        "final_at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
        dep, amount, amount if status == "success" else None, status, chat, created, receipt_at, final)


async def fill(app: App) -> None:
    pool = app.db.pool
    await pool.execute("INSERT INTO orders_kassas (chat_id, title, cards, kassa, role) VALUES "
                       "($1, 'Blade Dop', 1, 'Blade', 'dop'), ($2, 'Blade WW', 1, 'Blade', 'ww'), "
                       "($3, 'Kamelot DOP', 1, 'Kamelot', 'dop')", BLADE, BLADE_WW, KAMELOT)
    for dep, status, amount, check_s in [(1, "success", 5000, 240), (2, "success", 900, 120),
                                         (3, "success", 1500, 300), (4, "rejected", 2000, None),
                                         (5, "cancelled", 3000, None), (6, "open", 3000, None),
                                         (7, "receipt", 3000, None)]:
        await put(app, dep, BLADE, status, amount, check_s=check_s)
    for dep in (11, 12, 13):
        await put(app, dep, KAMELOT, "success", 10000, check_s=60)
    # The edges of the MSK day: 23:59 of the 20th and 00:00 of the 22nd are not the 21st.
    await put(app, 90, BLADE, "success", 1000, day="2025-12-20")
    await pool.execute("UPDATE orders_deposits SET created_at = $2 WHERE deposit_id = $1", 90,
                       at("2025-12-20", "20:59"))
    await put(app, 91, BLADE, "success", 1000, day="2025-12-21")
    await pool.execute("UPDATE orders_deposits SET created_at = $2 WHERE deposit_id = $1", 91,
                       at("2025-12-21", "21:00"))


async def make_app(app_factory: AppFactory, config: dict[str, Any], cashcard: bool = False) -> App:
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {}, **({"cashcard": {}} if cashcard else {})}
    modules: list[Any] = [RoleManagerModule({DEV: "dev"}), PlayersModule(), OrdersModule()]
    if cashcard:
        modules.append(CashcardModule())
    return await started(app_factory(cfg=config, modules=modules))


async def test_card_numbers_and_the_day_edges(app_factory: AppFactory, config: dict[str, Any]) -> None:
    app = await make_app(app_factory, config, cashcard=True)
    await fill(app)
    await app.db.pool.execute(
        "INSERT INTO ck_cards (chat_id, role, src_msg_id, deposit_id, kassa, created_at) VALUES "
        "(1, 'sup', 1, 1, 'Blade', '2025-12-21 12:00+03'), (1, 'sup', 2, 1, 'Blade', '2025-12-21 12:00+03'), "
        "(1, 'sup', 3, 4, 'blade', '2025-12-21 12:00+03'), (1, 'failcheck', 4, 2, 'Blade', '2025-12-21 12:00+03'), "
        "(1, 'sup', 5, 9, 'Other', '2025-12-21 12:00+03')")  # the appeals: deposits 1 and 4 (a failcheck card is none)
    text = await ORS_stat.run(app.db.pool, ["blade", "21.12.2025"], TODAY)
    assert text.splitlines() == [
        "📊 Blade · 21.12.2025",
        "Оборот: 7 400",
        "Заявок: 7",
        "Конверсия: 5 из 7 (71.4%)",
        "Успешных: 3 (42.9%)",
        "Не успешных: 2 (28.6%)",
        "Не оплаченных: 2 (28.6%)",
        "Средний лимит: 1 500",
        "<2000: 2 (66.7%)",
        "<1000: 1 (33.3%)",
        "Обращений: 2 (28.6%)",
        "Среднее время чека: 4 мин 0 с",
    ]
    assert "Заявок: 1\n" in await ORS_stat.run(app.db.pool, ["blade", "20.12.2025"], TODAY)
    assert "Заявок: 8\n" in await ORS_stat.run(app.db.pool, ["blade", "20.12.2025", "-", "21.12.2025"], TODAY)
    assert "Заявок: 9\n" in await ORS_stat.run(app.db.pool, ["blade"], TODAY)  # all time: the 22nd as well


async def test_global_compares_with_the_whole_project(app_factory: AppFactory, config: dict[str, Any]) -> None:
    app = await make_app(app_factory, config, cashcard=True)
    await fill(app)
    await app.db.pool.execute("INSERT INTO ck_cards (chat_id, role, src_msg_id, deposit_id, kassa, created_at) "
                              "VALUES (1, 'sup', 1, 11, 'Other', '2025-12-21 12:00+03')")
    lines = (await ORS_stat.run(app.db.pool, ["Blade", "21.12.2025", "global"], TODAY)).splitlines()
    assert "Оборот: 7 400 [19.8%]" in lines  # 7 400 of 37 400
    assert "Заявок: 7 [70.0%]" in lines  # 7 of 10
    assert "Успешных: 3 (42.9%) [60.0%]" in lines  # the rate of the project
    assert "Средний лимит: 1 500 [7 500]" in lines  # the median of the project: 900 1500 5000 10000 x3
    assert "Обращений: 0 (0.0%) [10.0%]" in lines
    assert "Среднее время чека: 4 мин 0 с [1 мин 30 с]" in lines
    whole = await ORS_stat.run(app.db.pool, ["21.12.2025", "global"], TODAY)  # no kassa: the project itself
    assert "Заявок: 10\n" in whole and "[" not in whole.split("\n", 1)[1].split("global")[0].replace("global не", "")
    assert "global без кассы не нужен" in whole


async def test_names_and_empty_period(app_factory: AppFactory, config: dict[str, Any]) -> None:
    app = await make_app(app_factory, config)
    await fill(app)
    await app.db.pool.execute("INSERT INTO orders_kassas (chat_id, title, cards, kassa, role) VALUES "
                              "(-1001000000204, 'Kamel DOP #2', 1, 'Kamel #2', 'dop')")
    assert (await ORS_stat.run(app.db.pool, ["BLA"], TODAY)).startswith("📊 Blade")  # a part of the name
    assert "нет" in await ORS_stat.run(app.db.pool, ["Blade", "01.01.2025"], TODAY)
    for bad in (["Nope"], ["Kamel"]):  # unknown; two kassas fit (Kamelot, Kamel #2)
        with pytest.raises(ValueError, match=r"не найдена|нескольким"):
            await ORS_stat.run(app.db.pool, bad, TODAY)
    assert "Обращений: —" in await ORS_stat.run(app.db.pool, ["Blade", "21.12.2025"], TODAY)  # no Cashcard here
    with pytest.raises(ValueError, match="ещё не подключён"):
        await ORS_stat.run(app.db.pool, ["Blade"], TODAY, source="ts")


# ---- the command ------------------------------------------------------------------------------------------
async def test_stat_and_ors_answer_alike_and_need_admin(app_factory: AppFactory, fake: FakeTelegram,
                                                        config: dict[str, Any]) -> None:
    app = await make_app(app_factory, config)
    await fill(app)
    _, stat = await answer(fake, "/stat Blade 21.12.2025", expect="📊 Blade")
    texts = [t for _, t in sent_by(fake, LOGS)]
    assert "Подготавливаю отчёт по Blade..." in texts
    assert texts.index("Подготавливаю отчёт по Blade...") < texts.index(stat)  # the notice goes first
    _, ors = await answer(fake, "/ors Blade 21.12.2025", expect="📊 Blade")
    await wait_for(lambda: [t for _, t in sent_by(fake, LOGS)].count("Подготавливаю отчёт по Blade...") == 2,
                   what="a notice per command")
    await answer(fake, "/stat", expect="📊 Все кассы")
    assert "Подготавливаю отчёт по Rucash..." in [t for _, t in sent_by(fake, LOGS)]
    assert stat == ors and "Оборот: 7 400" in stat
    assert orders_module.STAT_COMMANDS == ["ors", "stat"]
    before = len(sent_by(fake, LOGS))
    fake.post(LOGS, PLAYER, "/stat Blade")  # a user without rights: nothing in the chat
    await answer(fake, "/stat Nope", expect="не найдена")
    assert [t for _, t in sent_by(fake, LOGS)[before:] if "Blade" in t] == []
