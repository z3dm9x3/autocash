"""TS: the flag «appeal» of an order (customer 2026-12-07, D-TS-16, D-ORDERS-19).

A source makes an order the target of a ticket with `mark(..., on=True)` and ends it with `on=False`:
- AUTO - Autosup: on when its appeal found the order, off when that appeal is closed;
- MANUAL - 👀 of an operator on the order (Cashcard): on while a 👀 is there, off when the last is taken.

The marks live in TS (ts_order_marks); the flag in orders is computed from them only here and written by the orders
function orders_set_appeal_flag, so no module writes the flag over another:
an open auto mark -> auto (it is above manual); else an open manual -> manual; else a mark ever -> solved; else NULL.
Marks of one order are changed under a transaction lock of its key, so two sources at once give the right flag.
"""

from __future__ import annotations

import logging
from typing import Any

import asyncpg

log = logging.getLogger(__name__)

AUTO, MANUAL, SOLVED = "auto", "manual", "solved"


def deposit_key(deposit_id: int) -> str:
    return f"d:{deposit_id}"


def withdrawal_key(chat_id: int, msg_id: int) -> str:
    return f"w:{chat_id}:{msg_id}"


async def mark(pool: Any, order_key: str, source: str, ref: str, *, on: bool) -> str | None:
    """Put (on) or take off (off) the mark of `source`/`ref` on the order; returns the flag of the order now.
    Without Ticket System in the database (no ts_order_marks) nothing happens: None."""
    if source not in (AUTO, MANUAL):
        raise ValueError(f"TS: unknown source of a mark {source!r}")
    try:
        async with pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext('ts_order_marks:' || $1))", order_key)
            if on:
                await conn.execute(
                    "INSERT INTO ts_order_marks (order_key, source, ref) VALUES ($1, $2, $3) "
                    "ON CONFLICT (order_key, source, ref) WHERE closed_at IS NULL DO NOTHING", order_key, source, ref)
            else:
                await conn.execute("UPDATE ts_order_marks SET closed_at = now() WHERE order_key = $1 AND source = $2 "
                                   "AND ref = $3 AND closed_at IS NULL", order_key, source, ref)
            return await _apply(conn, order_key)
    except asyncpg.UndefinedTableError:
        log.info("TS: no ts_order_marks (Ticket System is not set up): the mark of %s is not kept", order_key)
        return None


async def flag(conn: Any, order_key: str) -> str | None:
    """The flag of the order by its marks."""
    row = await conn.fetchrow(
        "SELECT bool_or(closed_at IS NULL AND source = 'auto') AS auto, "
        "bool_or(closed_at IS NULL AND source = 'manual') AS manual, count(*) AS n "
        "FROM ts_order_marks WHERE order_key = $1", order_key)
    if row is None or not row["n"]:
        return None
    return AUTO if row["auto"] else MANUAL if row["manual"] else SOLVED


async def _apply(conn: Any, order_key: str) -> str | None:
    value = await flag(conn, order_key)
    try:
        async with conn.transaction():
            await conn.execute("SELECT orders_set_appeal_flag($1, $2)", order_key, value)
    except asyncpg.UndefinedFunctionError:
        log.info("TS: orders has no appeal flag yet: %s stays %s in TS only", order_key, value)
    return value

