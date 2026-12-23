"""orders: the search of an order (customer 2026-12-23, D-ORDERS-30; orders_readme.md «Поиск заявки»).

One format for everybody who looks for an order: `/rq <type> <number>` now, the site later (through orders_contract).
`find` takes what a person typed and returns `Order`s, the latest first; it chooses nothing and sends nothing:
  * a number          - the deposit with this Deposit ID, and the withdrawals with this code (a code may be digits);
  * a code            - the withdrawals with it, the case aside, in every kassa;
  * a link t.me/c/... - the order of that message (supergroups only: a basic group has no links).
`player` (a TGID or a MelID) and `kind` narrow it.

A code is not unique (knowledge/withdrawals.md 5.2): the platform gives one code to different players, a third of the
stored codes is there more than once. A withdrawal is (MelID, code); the player who typed the code again has several
cards of it. `distinct` keeps the latest card of each - who needs exactly one order looks at its length.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import re2

DEPOSIT: Literal["dep"] = "dep"
WITHDRAWAL: Literal["ww"] = "ww"
LIMIT = 100  # cards of one code read at most, the latest first

_LINK = re2.compile(r"^(?:https?://)?t(?:elegram)?\.me/c/([0-9]{1,18})/(?:[0-9]{1,18}/)?([0-9]{1,18})/?(?:\?.*)?$")
_MAX_BIGINT = 2**63 - 1

_DEPOSITS = """
SELECT d.deposit_id, d.tg_id, d.mel_id, coalesce(d.receipt_amount, d.amount) AS amount, d.status, k.kassa,
       c.chat_id, c.msg_id, coalesce(d.created_at, c.message_date) AS at
FROM orders_deposits d
CROSS JOIN LATERAL (SELECT m.chat_id, m.msg_id, m.message_date FROM orders_deposit_messages m
                    WHERE m.deposit_id = d.deposit_id
                    ORDER BY m.kind IN ('request', 'receipt') DESC, m.message_date DESC, m.msg_id LIMIT 1) c
LEFT JOIN orders_kassas k ON k.chat_id = c.chat_id
WHERE d.deposit_id = $1"""
_WITHDRAWALS = """
SELECT w.code, w.tg_id, w.mel_id, w.amount, w.result, k.kassa, w.chat_id, w.msg_id, w.message_date AS at
FROM (SELECT x.*, orders_ww_main(x.chat_id, x.msg_id) AS main FROM orders_withdrawals x WHERE {where}
      ORDER BY x.message_date DESC, x.msg_id LIMIT {limit}) w
LEFT JOIN orders_kassas k ON k.chat_id = w.chat_id
WHERE w.msg_id = w.main ORDER BY w.message_date DESC, w.msg_id"""


@dataclass(frozen=True, slots=True)
class Order:
    kind: Literal["dep", "ww"]
    number: str  # the Deposit ID or the code of the withdrawal as it is on the card
    chat_id: int  # the card: of a deposit - its last request or receipt, of a withdrawal - the main twin
    msg_id: int
    at: datetime  # a deposit: created; a withdrawal: the card
    tg_id: int | None
    mel_id: str | None
    amount: Any
    status: str  # orders_deposits.status or orders_withdrawals.result
    kassa: str | None

    @property
    def order_id(self) -> str:
        """The key of the order in orders_requests."""
        return self.number if self.kind == DEPOSIT else f"{self.chat_id}:{self.msg_id}"


def link(text: str) -> tuple[int, int] | None:
    """(chat, message) of a link t.me/c/<id>/[<topic>/]<message>."""
    m = _LINK.match(text.strip())
    return (int(f"-100{m.group(1)}"), int(m.group(2))) if m is not None else None


async def find(db: Any, query: str, *, player: str | None = None, kind: str | None = None) -> list[Order]:
    """The orders of `query`, the latest first; [] - none. `db`: a pool or a connection."""
    query = query.strip().removeprefix("#")
    if not query:
        return []
    found: list[Order] = []
    at = link(query)
    if at is not None:
        found = await _by_message(db, *at)
    else:
        if query.isascii() and query.isdigit() and int(query) <= _MAX_BIGINT:
            found += [_deposit(r) for r in await db.fetch(_DEPOSITS, int(query))]
        rows = await db.fetch(_WITHDRAWALS.format(where="lower(x.code) = lower($1)", limit=LIMIT), query)
        found += [_withdrawal(r) for r in rows]
    if kind is not None:
        found = [o for o in found if o.kind == kind]
    if player is not None:
        found = [o for o in found if player in (o.mel_id, str(o.tg_id))]
    return sorted(found, key=lambda o: o.at, reverse=True)


async def _by_message(db: Any, chat_id: int, msg_id: int) -> list[Order]:
    dep = await db.fetchval("SELECT deposit_id FROM orders_deposit_messages WHERE chat_id = $1 AND msg_id = $2",
                            chat_id, msg_id)
    if dep is not None:
        return [_deposit(r) for r in await db.fetch(_DEPOSITS, dep)]
    where = "x.chat_id = $1 AND x.msg_id = orders_ww_main($1, $2)"
    return [_withdrawal(r) for r in await db.fetch(_WITHDRAWALS.format(where=where, limit=1), chat_id, msg_id)]


def distinct(orders: Sequence[Order]) -> list[Order]:
    """One card per order: of a withdrawal typed again (the same player and code) the latest; the order is kept."""
    seen: set[tuple[Any, ...]] = set()
    out: list[Order] = []
    for o in sorted(orders, key=lambda o: o.at, reverse=True):
        if o.kind == DEPOSIT:
            key: tuple[Any, ...] = (o.kind, o.number)
        elif o.mel_id or o.tg_id is not None:
            key = (o.kind, o.number, o.mel_id or f"tg:{o.tg_id}")
        else:
            key = (o.kind, o.number, o.chat_id, o.msg_id)  # nobody on the card: an order of its own
        if key not in seen:
            seen.add(key)
            out.append(o)
    return out


def _deposit(r: Any) -> Order:
    return Order(DEPOSIT, str(r["deposit_id"]), r["chat_id"], r["msg_id"], r["at"], r["tg_id"], r["mel_id"],
                 r["amount"], r["status"], r["kassa"])


def _withdrawal(r: Any) -> Order:
    return Order(WITHDRAWAL, str(r["code"] or ""), r["chat_id"], r["msg_id"], r["at"], r["tg_id"], r["mel_id"],
                 r["amount"], r["result"], r["kassa"])
