"""ORS: /stat sup [касса] [период] - every appeal of sup (👀 on a request, Cashcard) of the period (D-CK-14).

    1. 09.12 12:47 WW Favorit Cash 5000.00 — снята 09.12 13:30 (43 мин)
    2. 09.12 13:02 DOP Pulpy 2003.00 — висит (2 ч 5 мин)
    Итого: 2 · 7003.00 · депозитов 1 · выводов 1

The cards of sup stay in `ck_v_cards` after 👀 is taken off (`removed_at`): they are the record. A card closed with «+»
is «закрыта». Arguments as /stat (ORS_args): a kassa, a period.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from autocash.modules.orders.ORS import ORS_args, ORS_stat

LIMIT = 3900  # one message of Telegram (4096) with a margin

SQL = """
SELECT c.created_at, c.kind, c.kassa, c.amount, c.removed_at, c.closed_at, c.closed_by
FROM ck_v_cards c
WHERE c.role = 'sup' AND ($1::timestamptz IS NULL OR c.created_at >= $1)
  AND ($2::timestamptz IS NULL OR c.created_at < $2)
  AND ($3::text IS NULL OR lower(c.kassa) = lower($3))
ORDER BY c.created_at, c.id
"""


def took(seconds: float) -> str:
    """43 мин; 2 ч 5 мин (over 60 minutes)."""
    minutes = max(int(seconds // 60), 0)
    if minutes < 60:
        return f"{minutes} мин"
    return f"{minutes // 60} ч {minutes % 60} мин"


def line(n: int, row: Any, now: datetime) -> str:
    at = row["created_at"].astimezone(ORS_stat.MSK)
    kind = "WW" if row["kind"] == "withdrawal" else "DOP"
    amount = f"{Decimal(row['amount']):.2f}" if row["amount"] is not None else "—"
    head = f"{n}. {at:%d.%m %H:%M} {kind} {row['kassa'] or '—'} {amount}"
    for word, end in (("снята", row["removed_at"]), ("закрыта", row["closed_at"])):
        if end is not None:
            spent = took((end - row["created_at"]).total_seconds())
            return f"{head} — {word} {end.astimezone(ORS_stat.MSK):%d.%m %H:%M} ({spent})"
    return f"{head} — висит ({took((now - row['created_at']).total_seconds())})"


def total(rows: list[Any]) -> str:
    amount = sum((Decimal(r["amount"]) for r in rows if r["amount"] is not None), Decimal(0))
    deposits = sum(1 for r in rows if r["kind"] != "withdrawal")
    parts = [f"Итого: {len(rows)}", f"{amount:.2f}"]
    if deposits:
        parts.append(f"депозитов {deposits}")
    if len(rows) - deposits:
        parts.append(f"выводов {len(rows) - deposits}")
    return " · ".join(parts)


def split(lines: list[str]) -> list[str]:
    """Messages of at most LIMIT characters, whole lines."""
    parts: list[str] = []
    cur = ""
    for ln in lines:
        if cur and len(cur) + 1 + len(ln) > LIMIT:
            parts.append(cur)
            cur = ln
        else:
            cur = f"{cur}\n{ln}" if cur else ln
    if cur:
        parts.append(cur)
    return parts


async def run(db: Any, words: list[str], today: Any, now: datetime | None = None) -> list[str]:
    """The messages of /stat sup; ValueError is the text of the answer to the person."""
    q = ORS_args.parse(words, today)
    title = None if q.kassa is None else (await ORS_stat.find_kassa(db, q.kassa))[0]
    if await db.fetchval("SELECT to_regclass('ck_v_cards') IS NULL"):
        raise ValueError("Обращения sup не ведутся: модуль Cashcard не загружен.")
    start, end = ORS_stat.period(q)
    rows = await db.fetch(SQL, start, end, title)
    if q.start is None:
        when = "всё время"
    elif q.end is None:
        when = f"с {q.start:%d.%m.%Y}"
    elif q.start == q.end:
        when = f"{q.start:%d.%m.%Y}"
    else:
        when = f"{q.start:%d.%m.%Y} – {q.end:%d.%m.%Y}"
    head = f"👀 Обращения sup · {title or 'все кассы'} · {when}"
    if not rows:
        return [f"{head}\nнет"]
    moment = now or datetime.now(UTC)
    return split([head, *(line(n, r, moment) for n, r in enumerate(rows, 1)), total(rows)])
