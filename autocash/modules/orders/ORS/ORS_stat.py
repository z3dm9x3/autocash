"""ORS: the statistics of the deposits of a kassa for a period - /ors and /stat (ORS_readme.md, D-ORDERS-18).

One SQL over `orders_deposits` per selection (the kassa; the whole project for `global`), then the card of the
kassa. The day is the MSK one; the date of a deposit is the time of its first request card (`created_at`), its kassa is
the last one it was sent to (`chat_id`, after redirects).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import asyncpg

from autocash.modules.orders.ORS import ORS_args, ORS_text

__all__ = ["Stats", "run"]

MSK = ZoneInfo("Europe/Moscow")
SOURCES = ("cashcard", "ts")  # where the appeals come from (`appeals_source` of the module config)
CANDIDATES = 10  # kassas named in an answer to an ambiguous name

# «has a check»: the check came (status receipt, rejected, success) - the rest has none.
_FILTER = ("($1::timestamptz IS NULL OR d.created_at >= $1) AND ($2::timestamptz IS NULL OR d.created_at < $2) "
           "AND ($3::bigint[] IS NULL OR d.chat_id = ANY($3))")
# The columns of a deposit and the counts of the card: one text for /stat and for the board of every kassa (ORS_board).
D_COLUMNS = """d.status, coalesce(d.receipt_amount, d.amount) AS amt,
           (d.status IN ('success', 'rejected', 'receipt') OR d.receipt_at IS NOT NULL) AS has_check,
           extract(epoch FROM d.final_at - d.receipt_at) AS check_s"""
COUNTS = """count(*) AS total,
       count(*) FILTER (WHERE status = 'success') AS ok,
       count(*) FILTER (WHERE has_check) AS with_check,
       count(*) FILTER (WHERE has_check AND status <> 'success') AS bad,
       count(*) FILTER (WHERE NOT has_check) AS unpaid,
       coalesce(sum(amt) FILTER (WHERE status = 'success'), 0)::float8 AS turnover,
       count(*) FILTER (WHERE status = 'success' AND amt < 2000) AS lt2000,
       count(*) FILTER (WHERE status = 'success' AND amt < 1000) AS lt1000"""
LIMIT_OF = "WHERE status = 'success'"  # the deposits of «Средний лимит» (their amt)
CHECK_OF = "WHERE status = 'success' AND check_s >= 0"  # those of «Среднее время чека» (their check_s)
STATS_SQL = f"""
WITH d AS (
    SELECT {D_COLUMNS}
    FROM orders_deposits d WHERE {_FILTER}
)
SELECT {COUNTS},
       (percentile_cont(0.5) WITHIN GROUP (ORDER BY amt) FILTER ({LIMIT_OF}))::float8 AS median_limit,
       (percentile_cont(0.5) WITHIN GROUP (ORDER BY check_s) FILTER ({CHECK_OF}))::float8 AS median_check_s
FROM d
"""
# The appeals of support (D-CK-11): the cards of sup (Cashcard: 👀 on a deposit or a withdrawal) made in the period,
# of the kassa when one is asked - the kassa that sends the request into its own sup; a card taken off (👀 removed) is
# not an appeal.
APPEALS_CASHCARD_SQL = """
SELECT count(DISTINCT coalesce(c.deposit_id::text, c.id::text)) FROM ck_v_cards c
WHERE c.role = 'sup' AND c.removed_at IS NULL
  AND ($1::timestamptz IS NULL OR c.created_at >= $1) AND ($2::timestamptz IS NULL OR c.created_at < $2)
  AND ($3::text IS NULL OR lower(c.kassa) = lower($3))
"""


@dataclass(frozen=True, slots=True)
class Stats:
    total: int
    ok: int
    with_check: int
    bad: int
    unpaid: int
    turnover: float
    median_limit: float | None
    lt2000: int
    lt1000: int
    median_check_s: float | None
    appeals: int | None  # None: the source is not there


def _key(s: str) -> str:
    return re.sub(r"[^0-9a-zа-я]", "", s.lower().replace("ё", "е"))


async def find_kassa(db: Any, name: str) -> tuple[str, list[int]]:
    """The kassa by any of its names (case, spaces and signs do not matter; D-ORDERS-20): its main name and the groups
    (DOP, WW)."""
    rows = await db.fetch(
        "SELECT k.kassa, array_agg(k.chat_id) AS chats, (SELECT array_agg(n.name) FROM orders_cassa_names n "
        "WHERE n.cassa_id = min(k.cassa_id)) AS names FROM orders_kassas k WHERE k.kassa IS NOT NULL "
        "GROUP BY k.kassa ORDER BY k.kassa")
    want = _key(name)
    if not want:
        raise ValueError("Имя кассы пустое.")

    def keys(r: Any) -> set[str]:
        return {_key(n) for n in [r["kassa"], *(r["names"] or [])]}

    exact = [r for r in rows if want in keys(r)]
    near = exact or [r for r in rows if any(want in k for k in keys(r))]
    if not near:
        raise ValueError(f"Касса «{name}» не найдена.")
    if len(near) > 1:
        names = ", ".join(r["kassa"] for r in near[:CANDIDATES])
        more = f" и ещё {len(near) - CANDIDATES}" if len(near) > CANDIDATES else ""
        raise ValueError(f"«{name}» подходит нескольким кассам: {names}{more}. Уточните имя.")
    return str(near[0]["kassa"]), [int(c) for c in near[0]["chats"]]


def period(q: ORS_args.Query) -> tuple[datetime | None, datetime | None]:
    """The period as moments: the MSK days from the start to the end of the last one."""
    start = None if q.start is None else datetime.combine(q.start, time(0), MSK).astimezone(UTC)
    end = None if q.end is None else datetime.combine(q.end + timedelta(days=1), time(0), MSK).astimezone(UTC)
    return start, end


async def appeals_cashcard(db: Any, args: tuple[Any, ...], kassa: str | None) -> int | None:
    if await db.fetchval("SELECT to_regclass('ck_v_cards') IS NULL"):
        return None
    return int(await db.fetchval(APPEALS_CASHCARD_SQL, args[0], args[1], kassa))


async def appeals_ts(db: Any, args: tuple[Any, ...], kassa: str | None) -> int | None:
    """Ready for the tickets of TS: the count by the current tickets comes when they work (ORS_readme.md)."""
    raise ValueError("Источник обращений «ts» ещё не подключён: тикеты не заработали.")


APPEALS = {"cashcard": appeals_cashcard, "ts": appeals_ts}


async def stats(db: Any, args: tuple[Any, ...], source: str, kassa: str | None = None) -> Stats:
    row = await db.fetchrow(STATS_SQL, *args)
    appeals = await APPEALS[source](db, args, kassa)
    return Stats(appeals=appeals, **dict(row))


async def run(db: Any, words: list[str], today: date, source: str = "cashcard", timeout_ms: int = 30000) -> str:
    """The card for the arguments of /ors and /stat; ValueError is the text of the answer to the person.

    The reports pool cuts a statement at 1 s; the card reads the whole table of deposits, so its own transaction
    gets `timeout_ms`.
    """
    if source not in APPEALS:
        raise ValueError(f"appeals_source: «{source}» неизвестен ({', '.join(SOURCES)}).")
    q = ORS_args.parse(words, today)
    try:
        async with db.acquire() as con, con.transaction(readonly=True):
            await con.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
            title, chats = (None, None) if q.kassa is None else await find_kassa(con, q.kassa)
            start, end = period(q)
            own = await stats(con, (start, end, chats), source, title)
            world = await stats(con, (start, end, None), source) if q.world and chats is not None else None
    except asyncpg.QueryCanceledError:
        raise ValueError(f"Отчёт не уложился в {timeout_ms // 1000} с. Сузьте период.") from None
    note = ""
    if q.world and chats is None:
        note = "global без кассы не нужен: это уже весь проект."
    if q.start is not None and q.start > today:
        note = (note + "\n" if note else "") + "Период ещё не наступил."
    return ORS_text.card(title, q.start, q.end, own, world, note)
