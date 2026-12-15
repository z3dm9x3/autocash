"""ORS_board: the card of every kassa equals /stat; parts of a period add up; which kassas are on (the site)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from autocash.modules.orders.ORS import ORS_board, ORS_stat, ORS_text
from autocash.modules.orders.ORS.ORS_tests.ORS_test_stat import BLADE, KAMELOT, TODAY, fill, make_app, put
from tests.conftest import AppFactory

DAY = datetime(2025, 12, 20, 21, 0, tzinfo=UTC)  # 21.12.2025 00:00 MSK


async def test_the_board_card_is_the_stat_card(app_factory: AppFactory, config: dict[str, Any]) -> None:
    app = await make_app(app_factory, config, cashcard=True)
    await fill(app)
    await app.db.pool.execute(
        "INSERT INTO ck_cards (chat_id, role, src_msg_id, deposit_id, kassa, created_at) VALUES "
        "(1, 'sup', 1, 1, 'Blade', '2025-12-21 12:00+03'), (1, 'sup', 3, 4, 'blade', '2025-12-21 12:00+03')")
    parts, appeals = await ORS_board.read(app.db.pool, DAY, DAY + timedelta(days=1))
    assert appeals and set(parts) == {"Blade", "Kamelot"}
    for kassa in ("Blade", "Kamelot"):
        stat = await ORS_stat.run(app.db.pool, [kassa, "21.12.2025"], TODAY)
        start = DAY.date() + timedelta(days=1)
        board = ORS_text.card(kassa, start, start, ORS_board.stats_of(parts[kassa]), None)
        assert board == stat


async def test_two_parts_add_up_to_the_whole_period(app_factory: AppFactory, config: dict[str, Any]) -> None:
    app = await make_app(app_factory, config)
    await fill(app)
    await put(app, 95, BLADE, "success", 700, day="2025-12-21", check_s=30)
    first, _ = await ORS_board.read(app.db.pool, DAY - timedelta(days=1), DAY)
    second, _ = await ORS_board.read(app.db.pool, DAY, DAY + timedelta(days=1))
    whole, _ = await ORS_board.read(app.db.pool, DAY - timedelta(days=1), DAY + timedelta(days=1))
    merged = ORS_board.merge(first["Blade"], second["Blade"])
    assert ORS_board.stats_of(merged) == ORS_board.stats_of(whole["Blade"])  # medians from the merged values too
    assert ORS_board.stats_of(merged).total == 9


async def test_a_kassa_is_on_with_a_request_in_the_last_30_minutes(app_factory: AppFactory,
                                                                   config: dict[str, Any]) -> None:
    app = await make_app(app_factory, config)
    await fill(app)
    now = datetime.now(UTC)
    await app.db.pool.execute(
        "INSERT INTO orders_deposits (deposit_id, amount, status, chat_id, created_at) "
        "VALUES (500, 100, 'open', $1, $2)",
        KAMELOT, now - timedelta(minutes=10))
    kassas, on = await ORS_board.active(app.db.pool, "deposits", now)
    assert kassas == ["Blade", "Kamelot"] and on == {"Kamelot"}
    kassas, on = await ORS_board.active(app.db.pool, "withdrawals", now)
    assert kassas == ["Blade"] and on == set()  # Blade has a WW group; no withdrawal for 30 minutes
