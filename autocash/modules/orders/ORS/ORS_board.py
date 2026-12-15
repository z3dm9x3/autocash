"""ORS: the board of every kassa - the card of /stat for each kassa at once (the site autocash/web/kassa_site).

The same columns and counts as /stat (ORS_stat.D_COLUMNS, COUNTS), grouped by the kassa (`orders_kassas.kassa`, the
last group a deposit was sent to). A part of a period is additive: counts and sums add, the medians are taken from the
lists of their values (`amts`, `checks`) - so a long period is read once for its past days and only today is read
again (customer, 2026-12-15). Withdrawals: only whether a kassa is on (no statistics of withdrawals is ready).
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from autocash.modules.orders.ORS.ORS_stat import CHECK_OF, COUNTS, D_COLUMNS, LIMIT_OF, Stats

__all__ = ["Part", "active", "merge", "read", "stats_of"]

ACTIVE_MINUTES = 30  # a kassa is on when a request came in the last 30 minutes

BOARD_SQL = f"""
WITH d AS (
    SELECT k.kassa, {D_COLUMNS}
    FROM orders_deposits d JOIN orders_kassas k ON k.chat_id = d.chat_id
    WHERE k.kassa IS NOT NULL AND d.created_at >= $1 AND d.created_at < $2
)
SELECT kassa, {COUNTS},
       coalesce(array_agg(amt::float8) FILTER ({LIMIT_OF}), '{{}}') AS amts,
       coalesce(array_agg(check_s::float8) FILTER ({CHECK_OF}), '{{}}') AS checks
FROM d GROUP BY kassa
"""
# The appeals of support of a kassa, as /stat counts them (ORS_stat.APPEALS_CASHCARD_SQL), by kassa.
APPEALS_SQL = """
SELECT lower(c.kassa) AS kassa, count(DISTINCT coalesce(c.deposit_id::text, c.id::text)) AS n FROM ck_v_cards c
WHERE c.role = 'sup' AND c.removed_at IS NULL AND c.created_at >= $1 AND c.created_at < $2 AND c.kassa IS NOT NULL
GROUP BY lower(c.kassa)
"""
ACTIVE_SQL = {
    "deposits": "SELECT DISTINCT k.kassa FROM orders_deposits d JOIN orders_kassas k ON k.chat_id = d.chat_id "
                "WHERE k.kassa IS NOT NULL AND d.created_at >= $1",
    "withdrawals": "SELECT DISTINCT k.kassa FROM orders_withdrawals w JOIN orders_kassas k ON k.chat_id = w.chat_id "
                   "WHERE k.kassa IS NOT NULL AND w.message_date >= $1",
}
KASSAS_SQL = {
    "deposits": "SELECT DISTINCT kassa FROM orders_kassas WHERE kassa IS NOT NULL AND role IN ('dop', 'polygon')",
    "withdrawals": "SELECT DISTINCT kassa FROM orders_kassas WHERE kassa IS NOT NULL AND role = 'ww'",
}


@dataclass(slots=True)
class Part:
    """The deposits of one kassa in a part of a period."""

    total: int = 0
    ok: int = 0
    with_check: int = 0
    bad: int = 0
    unpaid: int = 0
    turnover: float = 0.0
    lt2000: int = 0
    lt1000: int = 0
    appeals: int = 0
    amts: list[float] = field(default_factory=list)
    checks: list[float] = field(default_factory=list)


def merge(a: Part, b: Part) -> Part:
    return Part(a.total + b.total, a.ok + b.ok, a.with_check + b.with_check, a.bad + b.bad, a.unpaid + b.unpaid,
                a.turnover + b.turnover, a.lt2000 + b.lt2000, a.lt1000 + b.lt1000, a.appeals + b.appeals,
                a.amts + b.amts, a.checks + b.checks)


def stats_of(p: Part, appeals: bool = True) -> Stats:
    """The numbers of the card of /stat from a part (ORS_text.card renders them)."""
    return Stats(total=p.total, ok=p.ok, with_check=p.with_check, bad=p.bad, unpaid=p.unpaid, turnover=p.turnover,
                 median_limit=statistics.median(p.amts) if p.amts else None, lt2000=p.lt2000, lt1000=p.lt1000,
                 median_check_s=statistics.median(p.checks) if p.checks else None,
                 appeals=p.appeals if appeals else None)


async def read(db: Any, start: datetime, end: datetime, timeout_ms: int = 30000) -> tuple[dict[str, Part], bool]:
    """Every kassa with deposits in [start, end): its part; and whether the appeals (Cashcard) are there."""
    async with db.acquire() as con, con.transaction(readonly=True):
        await con.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
        parts = {str(r["kassa"]): Part(
            int(r["total"]), int(r["ok"]), int(r["with_check"]), int(r["bad"]), int(r["unpaid"]), float(r["turnover"]),
            int(r["lt2000"]), int(r["lt1000"]), 0, list(r["amts"]), list(r["checks"]))
            for r in await con.fetch(BOARD_SQL, start, end)}
        has_appeals = not await con.fetchval("SELECT to_regclass('ck_v_cards') IS NULL")
        if has_appeals:
            names = {k.lower(): k for k in parts}
            for r in await con.fetch(APPEALS_SQL, start, end):
                name = names.get(r["kassa"])
                if name is not None:
                    parts[name].appeals = int(r["n"])
    return parts, has_appeals


async def active(db: Any, kind: str, now: datetime) -> tuple[list[str], set[str]]:
    """Every kassa of the kind (deposits: dop / polygon groups, withdrawals: ww) and those with a request in the last
    ACTIVE_MINUTES."""
    async with db.acquire() as con, con.transaction(readonly=True):
        kassas = [str(r[0]) for r in await con.fetch(KASSAS_SQL[kind])]
        on = {str(r[0]) for r in await con.fetch(ACTIVE_SQL[kind], now - timedelta(minutes=ACTIVE_MINUTES))}
    return sorted(set(kassas) | on, key=str.lower), on
