"""ORS: /stat sup - the appeals of sup of a period, a kassa (D-CK-14)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from autocash.modules.orders.ORS import ORS_sup
from autocash.modules.orders.ORS.ORS_tests.ORS_test_stat import TODAY, make_app
from tests.conftest import AppFactory


def test_took_minutes_and_hours() -> None:
    assert ORS_sup.took(43 * 60 + 10) == "43 мин"
    assert ORS_sup.took(125 * 60) == "2 ч 5 мин"


def test_split_keeps_whole_lines() -> None:
    lines = [f"{n}. " + "x" * 100 for n in range(100)]
    parts = ORS_sup.split(lines)
    assert len(parts) > 1 and all(len(p) <= ORS_sup.LIMIT for p in parts)
    assert "\n".join(parts).split("\n") == lines


async def test_stat_sup_lists_every_appeal_of_the_kassa(app_factory: AppFactory, config: dict[str, Any]) -> None:
    app = await make_app(app_factory, config, cashcard=True)
    pool = app.db.pool
    await pool.execute("INSERT INTO orders_kassas (chat_id, title, kassa, role) VALUES (-1001000000999, 'Fav', "
                       "'Favorit Cash', 'ww')")
    await pool.execute(
        "INSERT INTO ck_cards (chat_id, role, kind, src_msg_id, deposit_id, code, kassa, amount, created_at, "
        "removed_at) VALUES "
        "(1, 'sup', 'withdrawal', -1, NULL, 'mQ75', 'Favorit Cash', 5000, '2026-12-01 09:47+00', "
        "'2026-12-01 10:30+00'), "
        "(1, 'sup', 'deposit', -2, 2, NULL, 'Favorit Cash', 2003, '2026-12-01 10:02+00', NULL), "
        "(1, 'sup', 'deposit', -3, 3, NULL, 'Pulpy', 900, '2026-12-01 11:00+00', '2026-12-01 13:05+00')")
    now = datetime(2026, 12, 1, 12, 7, tzinfo=UTC)
    [text] = await ORS_sup.run(pool, ["favorit", "cash", "01.12"], TODAY, now)
    assert text.splitlines() == [
        "👀 Обращения sup · Favorit Cash · 01.12.2026",
        "1. 01.12 12:47 WW Favorit Cash 5000.00 — снята 01.12 13:30 (43 мин)",
        "2. 01.12 13:02 DOP Favorit Cash 2003.00 — висит (2 ч 5 мин)",
        "Итого: 2 · 7003.00 · депозитов 1 · выводов 1"]
    [every] = await ORS_sup.run(pool, [], TODAY, now)
    assert "3. 01.12 14:00 DOP Pulpy 900.00 — снята 01.12 16:05 (2 ч 5 мин)" in every
    assert every.endswith("Итого: 3 · 7903.00 · депозитов 2 · выводов 1")
