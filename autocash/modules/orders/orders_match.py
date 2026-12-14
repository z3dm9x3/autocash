"""orders: which deposits pay a withdrawal (orders_readme.md, D-ORDERS-14; customer 2026-12-01).

A kassa pays a withdrawal through deposits of other players: it gives the requisites of the withdrawing player to
their deposits (knowledge/withdrawals.md §6). The rules:
  * only withdrawals with «✅ Успех» made after this update (orders_match_settings.since) are matched;
  * the requisites are compared in their normal form (orders_req_norm: a phone 7XXXXXXXXXX, a card's digits); a
    masked requisite (Top Pay «•••• 6434») is never matched - Top Pay is confirmed by hand only;
  * only the same kassa: a deposit of the DOP group of the kassa of the withdrawal (orders_kassas.kassa). Money a
    kassa B sends to the requisites never pays a withdrawal made to a kassa A;
  * a withdrawal holds its requisites from its card on: every deposit given those requisites in its kassa after
    that pays it (partly) and nothing else. A later withdrawal with the same requisites in the same kassa while
    the first is not paid joins it: one group, one sum (1 000 + 500 -> 1 500 are awaited);
  * the group is closed when the paid deposits reach its sum; the requisites are free then and a deposit given
    them later means nothing (until a new withdrawal with them). A withdrawal may also be closed in ways we do not
    see (hidden payments, back to the balance): visible deposits only close it, they never decide it is open.
A deposit counts from the moment its requisite was given (requisite_at); it pays when its status is success,
with the amount of its receipt (receipt_amount, else the requested amount).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

SUCCESS = ("success",)  # only «✅ Успех» (customer, 2026-12-01); a bare ✅ is not matched


@dataclass(slots=True)
class Card:
    chat_id: int
    msg_id: int
    code: str | None
    amount: Decimal
    at: datetime
    tg_id: int | None
    mel_id: str | None


@dataclass(slots=True)
class Paid:
    deposit_id: int
    at: datetime  # the requisite was given
    status: str
    amount: Decimal  # what the receipt says (0 unless paid)


@dataclass(slots=True)
class Group:
    """The withdrawals that hold one requisite in one kassa together, and the deposits given that requisite."""
    kassa: str | None
    req: str | None
    cards: list[Card] = field(default_factory=list)
    deposits: list[Paid] = field(default_factory=list)
    paid: Decimal = Decimal(0)
    closed_at: datetime | None = None
    reason: str | None = None  # not matched: why (before the update, no ✅, no requisite, Top Pay ...)
    # Not a withdrawal of the matching at all (made before the update, no «✅ Успех»): nothing is done with it. Other
    # reasons (Top Pay, an unknown requisite or kassa) leave it to the receipts by hand.
    skip: bool = False

    @property
    def amount(self) -> Decimal:
        return sum((c.amount for c in self.cards), Decimal(0))

    @property
    def full(self) -> bool:
        return bool(self.cards) and self.paid >= self.amount

    @property
    def issued(self) -> list[int]:
        """Every deposit given the requisite while the group held it (paid or not)."""
        return [d.deposit_id for d in self.deposits]

    @property
    def paying(self) -> list[int]:
        return [d.deposit_id for d in self.deposits if d.status == "success"]


async def since(db: Any) -> datetime | None:
    return await db.fetchval("SELECT since FROM orders_match_settings WHERE id = 1")


async def group_of(db: Any, chat_id: int, msg_id: int) -> Group | None:
    """The group of the withdrawal card (chat_id, msg_id) with its deposits; None: no such withdrawal."""
    msg_id = int(await db.fetchval("SELECT orders_ww_main($1, $2)", chat_id, msg_id))  # a twin (D-ORDERS-19)
    w = await db.fetchrow(
        "SELECT w.chat_id, w.msg_id, w.code, w.amount, w.message_date, w.tg_id, w.mel_id, w.result, w.requisites, "
        "orders_req_norm(w.requisites) AS req, k.kassa FROM orders_withdrawals w "
        "LEFT JOIN orders_kassas k ON k.chat_id = w.chat_id WHERE w.chat_id = $1 AND w.msg_id = $2", chat_id, msg_id)
    if w is None:
        return None
    start = await since(db)
    group = Group(kassa=w["kassa"], req=w["req"], cards=[_card(w)])
    if start is None or w["message_date"] < start:
        group.reason, group.skip = "заявка создана до обновления", True
    elif w["result"] not in SUCCESS:
        group.reason, group.skip = "у заявки нет итога «✅ Успех»", True
    elif w["req"] is None:
        group.reason = ("реквизиты Top Pay (маска) не сопоставляются" if "•" in (w["requisites"] or "")
                        else "реквизиты не распознаны")
    elif w["kassa"] is None:
        group.reason = "касса заявки не известна"
    if group.reason is not None:
        return group
    cards = await db.fetch(
        "SELECT w.chat_id, w.msg_id, w.code, w.amount, w.message_date, w.tg_id, w.mel_id FROM orders_withdrawals w "
        "JOIN orders_kassas k ON k.chat_id = w.chat_id WHERE k.kassa = $1 AND w.result = ANY($2::text[]) "
        "AND w.message_date >= $3 AND orders_req_norm(w.requisites) = $4 AND w.msg_id = orders_ww_main(w.chat_id, "
        "w.msg_id) ORDER BY w.message_date, w.msg_id",
        w["kassa"], list(SUCCESS), start, w["req"])
    deposits = await db.fetch(
        "SELECT d.deposit_id, d.requisite_at, d.status, coalesce(d.receipt_amount, d.amount, 0) AS amount "
        "FROM orders_deposits d JOIN orders_kassas k ON k.chat_id = d.chat_id WHERE k.kassa = $1 "
        "AND d.requisite_at >= $2 AND d.requisite_kind IS DISTINCT FROM 'integration' "
        "AND orders_req_norm(d.requisite) = $3 ORDER BY d.requisite_at, d.deposit_id", w["kassa"], start, w["req"])
    return _walk(w["kassa"], w["req"], [_card(c) for c in cards],
                 [Paid(int(d["deposit_id"]), d["requisite_at"], d["status"], Decimal(d["amount"])) for d in deposits],
                 (chat_id, msg_id))


def _card(row: Any) -> Card:
    return Card(int(row["chat_id"]), int(row["msg_id"]), row["code"], Decimal(row["amount"] or 0),
                row["message_date"], row["tg_id"], row["mel_id"])


async def groups_of(db: Any, kassa: str, req: str, start: datetime) -> list[Group]:
    """Every group of the requisite `req` in the kassa `kassa` since `start` (the sweep of the paid, D-ORDERS-16)."""
    cards = await db.fetch(
        "SELECT w.chat_id, w.msg_id, w.code, w.amount, w.message_date, w.tg_id, w.mel_id FROM orders_withdrawals w "
        "JOIN orders_kassas k ON k.chat_id = w.chat_id WHERE k.kassa = $1 AND w.result = ANY($2::text[]) "
        "AND w.message_date >= $3 AND orders_req_norm(w.requisites) = $4 AND w.msg_id = orders_ww_main(w.chat_id, "
        "w.msg_id) ORDER BY w.message_date, w.msg_id",
        kassa, list(SUCCESS), start, req)
    deposits = await db.fetch(
        "SELECT d.deposit_id, d.requisite_at, d.status, coalesce(d.receipt_amount, d.amount, 0) AS amount "
        "FROM orders_deposits d JOIN orders_kassas k ON k.chat_id = d.chat_id WHERE k.kassa = $1 "
        "AND d.requisite_at >= $2 AND d.requisite_kind IS DISTINCT FROM 'integration' "
        "AND orders_req_norm(d.requisite) = $3 ORDER BY d.requisite_at, d.deposit_id", kassa, start, req)
    return _groups(kassa, req, [_card(c) for c in cards],
                   [Paid(int(d["deposit_id"]), d["requisite_at"], d["status"], Decimal(d["amount"])) for d in deposits])


def _walk(kassa: str, req: str, cards: list[Card], deposits: list[Paid], wanted: tuple[int, int]) -> Group | None:
    """The withdrawals and the deposits of one requisite of one kassa in time: the group that holds `wanted`."""
    for group in _groups(kassa, req, cards, deposits):
        if any((c.chat_id, c.msg_id) == wanted for c in group.cards):
            return group
    return None


def _groups(kassa: str, req: str, cards: list[Card], deposits: list[Paid]) -> list[Group]:
    """The withdrawals and the deposits of one requisite of one kassa in time, cut into groups."""
    events: list[tuple[datetime, int, Card | Paid]] = [(c.at, 0, c) for c in cards] + [(d.at, 1, d) for d in deposits]
    events.sort(key=lambda e: (e[0], e[1]))
    groups: list[Group] = []
    current: Group | None = None
    for _, _, item in events:
        if isinstance(item, Card):
            if current is None:
                current = Group(kassa=kassa, req=req)
                groups.append(current)
            current.cards.append(item)
            continue
        if current is None:
            continue  # the requisite is free: a deposit given it means nothing
        current.deposits.append(item)
        if item.status == "success":
            current.paid += item.amount
            if current.paid >= current.amount:
                current.closed_at = item.at
                current = None
    return groups


async def receipts(db: Any, deposit_ids: list[int]) -> list[tuple[int, int, int]]:
    """The receipts of paid deposits that are pictures or PDF: (deposit, chat, message), in the order of the
    deposits. Only these are proofs (customer, 2026-12-01)."""
    if not deposit_ids:
        return []
    rows = await db.fetch(
        "SELECT m.deposit_id, m.chat_id, m.msg_id FROM orders_deposit_messages m "
        "JOIN orders_deposits d ON d.deposit_id = m.deposit_id AND d.status = 'success' "
        "WHERE m.deposit_id = ANY($1::bigint[]) AND m.kind = 'receipt' AND (m.media = 'MessageMediaPhoto' "
        "OR (m.media = 'MessageMediaDocument' AND (m.file_name IS NULL OR lower(m.file_name) LIKE '%.pdf'))) "
        "ORDER BY array_position($1::bigint[], m.deposit_id), m.message_date, m.msg_id", deposit_ids)
    return [(int(r["deposit_id"]), int(r["chat_id"]), int(r["msg_id"])) for r in rows]


async def cashiers(db: Any, kassa: str | None) -> list[str]:
    """The @usernames of the cashiers of the kassa (role casher, gave requisites in a group of this kassa)."""
    if kassa is None:
        return []
    rows = await db.fetch(
        "SELECT DISTINCT u.username FROM orders_kassa_cashiers c JOIN rm_v_users u ON u.tg_id = c.tg_id "
        "WHERE c.kassa = $1 AND u.role IN ('casher', 'casher_polygon') AND u.username IS NOT NULL "
        "ORDER BY u.username", kassa)
    return [str(r["username"]) for r in rows]
