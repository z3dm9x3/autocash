"""TS: the ticket of a withdrawal (TS_readme.md, D-TS-8; customer 2026-12-01).

Made by the operator's «проверяю заявку» (Autosup, AS_check) for the withdrawal the player confirmed: kept here, in
ts_tickets, first; Autosup publishes its visible part in the group with the role ts. TS writes nothing to
Telegram: a proof (a message answered with the TicketID in a group dop / ww / tech / ts) is written here and handed
on with the protocol ticket.ww_proof, Autosup updates the published ticket.

TicketID - DDMM-GHHMM-SW, MSK time of the creation:
  DD   the day; a one-digit day is written with 5 before it (9 December -> 59);
  MM   the month; G the last digit of the year (2026 -> 6); HHMM the time;
  S    the last digit of the second; W - a withdrawal, D - a deposit. 01.12.2026 12:49:25 -> 5112-61249-5W.
  The same TicketID again (one minute, one last digit of the second): the number of the coincidence goes before
  the second - 7, 8, 9, then 1, 2 ... (the second ticket of 12:49:28 -> …-78W, the third -> …-88W).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from autocash.core.config.loader import bare_group_id
from autocash.core.protocols import emit

MSK = ZoneInfo("Europe/Moscow")
PROOF_PROTOCOL = "ticket.proof"
PROOF_ROLES = ("dop", "polygon", "ww", "tech", "ts")  # groups where an answer with a TicketID is a proof
CODE_RX = re.compile(r"(?<![0-9A-Za-z])([0-9]{4}-[0-9]{5}-[0-9]{1,3}[WwDd])(?![0-9A-Za-z])")
FILES = ("photo", "pdf", "document")  # media_type of a proof_check (any picture or file is a receipt)
_REPEAT = ["", "7", "8", "9", "1", "2", "3", "4", "5", "6", "0"]  # the number of a coincidence (customer)


def ticket_code(at: datetime, repeat: int = 0, kind: str = "W") -> str:
    """The TicketID of a ticket made at `at` (any time zone; written in MSK); `repeat`: the coincidence number."""
    t = at.astimezone(MSK)
    day = f"5{t.day}" if t.day < 10 else f"{t.day:02d}"
    mark = _REPEAT[repeat] if repeat < len(_REPEAT) else str(repeat)
    return f"{day}{t.month:02d}-{t.year % 10}{t.hour:02d}{t.minute:02d}-{mark}{t.second % 10}{kind}"


def link(chat_id: int, msg_id: int) -> str:
    """A link to a message of a supergroup (t.me/c/…); a basic group has none - its ids are written."""
    if str(chat_id).startswith("-100"):
        return f"https://t.me/c/{bare_group_id(chat_id)}/{msg_id}"
    return f"{chat_id}/{msg_id}"


@dataclass(slots=True)
class Ticket:
    id: int
    code: str
    appeal_id: int
    tg_id: int
    mel_id: str | None
    player_id: int | None
    account_id: int
    withdraw_at: datetime | None
    amount: Decimal | None
    codes: list[str]
    cards: list[list[int]]
    kassa: str | None
    req: str | None
    paid: Decimal
    paid_full: bool
    matched: bool
    deposit_ids: list[int]
    post_chat: int | None
    created_at: datetime
    updated_at: datetime
    closed: bool
    closed_at: datetime | None
    source: str
    vip: bool
    category: str = "withdrawal"
    status: str = "new"
    fields: dict[str, Any] | None = None


def _row(r: Any) -> Ticket:
    cards = r["cards"]
    return Ticket(
        id=int(r["id"]), code=r["code"], appeal_id=int(r["appeal_id"]), tg_id=int(r["tg_id"]), mel_id=r["mel_id"],
        player_id=r["player_id"], account_id=int(r["account_id"]), withdraw_at=r["withdraw_at"], amount=r["amount"],
        codes=list(r["codes"]), cards=json.loads(cards) if isinstance(cards, str) else list(cards), kassa=r["kassa"],
        req=r["req"], paid=r["paid"], paid_full=r["paid_full"], matched=r["matched"],
        deposit_ids=[int(d) for d in r["deposit_ids"]], post_chat=r["post_chat"], created_at=r["created_at"],
        updated_at=r["updated_at"], closed=r["closed"], closed_at=r["closed_at"], source=r["source"], vip=r["vip"],
        category=r["category"], status=r["status"],
        fields=json.loads(r["fields"]) if isinstance(r["fields"], str) else dict(r["fields"]))


async def get(db: Any, *, ticket_id: int | None = None, appeal_id: int | None = None,
              code: str | None = None) -> Ticket | None:
    if ticket_id is not None:
        row = await db.fetchrow("SELECT * FROM ts_tickets WHERE id = $1", ticket_id)
    elif appeal_id is not None:
        row = await db.fetchrow("SELECT * FROM ts_tickets WHERE appeal_id = $1", appeal_id)
    else:
        row = await db.fetchrow("SELECT * FROM ts_tickets WHERE upper(code) = upper($1)", code)
    return _row(row) if row is not None else None


@dataclass(frozen=True, slots=True)
class Facts:
    """What the check of the withdrawal found (Autosup, from orders_match)."""
    tg_id: int
    account_id: int
    mel_id: str | None
    player_id: int | None
    withdraw_at: datetime | None
    amount: Decimal | None
    codes: list[str]
    cards: list[tuple[int, int]]
    kassa: str | None
    req: str | None
    paid: Decimal
    paid_full: bool
    deposit_ids: list[int]
    match_note: str | None


KIND = {"withdrawal": "W", "deposit": "D"}  # the last letter of the TicketID


async def create(conn: Any, appeal_id: int, category: str, tg_id: int, account_id: int) -> Ticket:
    """The ticket of an appeal whose category is defined (a new TicketID); made once - a repeat returns it."""
    row = await conn.fetchrow("SELECT * FROM ts_tickets WHERE appeal_id = $1", appeal_id)
    if row is not None:
        return _row(row)
    await conn.execute("SELECT pg_advisory_xact_lock(hashtext('ts_tickets'))")
    now = await conn.fetchval("SELECT now()")
    repeat = 0
    while True:
        row = await conn.fetchrow(
            "INSERT INTO ts_tickets (code, appeal_id, tg_id, account_id, category, template, created_at, updated_at) "
            "VALUES ($1, $2, $3, $4, $5, $5, $6, $6) ON CONFLICT (code) DO NOTHING RETURNING *",
            ticket_code(now, repeat, KIND[category]), appeal_id, tg_id, account_id, category, now)
        if row is not None:
            return _row(row)
        repeat += 1


async def save(pool: Any, appeal_id: int, facts: Facts, post_chat: int | None) -> tuple[Ticket, bool]:
    """The check of the withdrawal of the appeal `appeal_id` written to its ticket (made with the category; made here
    for an appeal from before that), checked again later (the facts are updated; the amount only while nobody
    changed it). Returns (the ticket, checked for the first time)."""
    cards = json.dumps([list(c) for c in facts.cards])
    async with pool.acquire() as conn, conn.transaction():
        first = await conn.fetchval("SELECT NOT (fields ? 'checked') FROM ts_tickets WHERE appeal_id = $1",
                                    appeal_id)
        if first is None:
            await create(conn, appeal_id, "withdrawal", facts.tg_id, facts.account_id)
            first = True
        row = await conn.fetchrow(
            "UPDATE ts_tickets SET mel_id = $2, player_id = $3, withdraw_at = $5, "
            "amount = CASE WHEN amount IS NOT DISTINCT FROM cards_amount THEN $6 ELSE amount END, cards_amount = $6, "
            "codes = $7, cards = $8::jsonb, kassa = $9, req = $10, paid = $11, paid_full = $12, matched = $13, "
            "deposit_ids = $14, match_note = $15, post_chat = coalesce(post_chat, $16), "
            "fields = fields || '{\"checked\": true}'::jsonb, updated_at = now() "
            "WHERE appeal_id = $1 AND $4::bigint IS NOT NULL RETURNING *",  # the author stays the first one
            appeal_id, facts.mel_id, facts.player_id, facts.account_id, facts.withdraw_at, facts.amount, facts.codes,
            cards, facts.kassa, facts.req, facts.paid, facts.paid_full, bool(facts.deposit_ids), facts.deposit_ids,
            facts.match_note, post_chat)
        await conn.execute(
            "INSERT INTO ts_ticket_deposits (ticket_id, deposit_id, reason) SELECT $1, unnest($2::bigint[]), 'match' "
            "ON CONFLICT DO NOTHING", row["id"], facts.deposit_ids)
        return _row(row), bool(first)


async def add_deposit(db: Any, appeal_id: int, deposit_id: int, amount: Any, reason: str) -> None:
    """A deposit of the ticket of the appeal (the one the player confirmed, …)."""
    await db.execute(
        "INSERT INTO ts_ticket_deposits (ticket_id, deposit_id, amount, reason) "
        "SELECT id, $2, $3, $4 FROM ts_tickets WHERE appeal_id = $1 ON CONFLICT DO NOTHING",
        appeal_id, deposit_id, amount, reason)


async def proofs(db: Any, ticket_id: int) -> dict[str, list[str]]:
    rows = await db.fetch("SELECT kind, chat_id, msg_id FROM ts_ticket_proofs WHERE ticket_id = $1 ORDER BY id",
                          ticket_id)
    out: dict[str, list[str]] = {"proof": [], "proof_check": []}
    for r in rows:
        out[r["kind"]].append(link(int(r["chat_id"]), int(r["msg_id"])))
    return out


def _money(x: Decimal | None) -> str:
    if x is None:
        return ""
    return f"{x:,.0f}".replace(",", " ") if x == int(x) else f"{x:,.2f}".replace(",", " ")


def render(t: Ticket, found: dict[str, list[str]]) -> str:
    """The visible part of the ticket (as the customer wrote the names of the fields)."""
    when = t.withdraw_at.astimezone(MSK).strftime("%d.%m.%y %H:%M") if t.withdraw_at is not None else ""
    lines = [
        f"TicketID: {t.code}",
        f"MelID: {t.mel_id or ''}",
        f"Date time: {when}",
        f"Amount: {_money(t.amount)}",
        f"Withdraw: {', '.join(t.codes)}",
        f"Cassa: {t.kassa or ''}",
        "",
        f"Req: {t.req or ''}",
        f"Paid: {'+' if t.paid_full else _money(t.paid)}",
        f"Match: {'+' if t.matched else ''}",
        f"Match deposit id: {', '.join(str(d) for d in t.deposit_ids)}",
        f"Proof: {', '.join(found['proof'])}",
        f"Proof_check: {', '.join(found['proof_check'])}",
    ]
    return "\n".join(lines)


async def add_proof(pool: Any, code: str, chat_id: int, msg_id: int, reply_msg: int, author: int | None,
                    media_type: str | None) -> int | None:
    """An answer with the TicketID `code` to the message `msg_id` of `chat_id`: a proof of that ticket, and the
    protocol ticket.ww_proof (Autosup updates the published ticket). None: no such ticket, or the proof is in."""
    kind = "proof_check" if media_type in FILES else "proof"
    async with pool.acquire() as conn, conn.transaction():
        ww = await conn.fetchval("SELECT id FROM ts_tickets WHERE upper(code) = upper($1)", code)  # W or D
        if ww is None:
            return None
        proof = await conn.fetchval(
            "INSERT INTO ts_ticket_proofs (ticket_id, kind, chat_id, msg_id, reply_msg, author) "
            "VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT (ticket_id, chat_id, msg_id) DO NOTHING RETURNING id",
            ww, kind, chat_id, msg_id, reply_msg, author)
        if proof is None:
            return None
        await conn.execute("UPDATE ts_tickets SET updated_at = now() WHERE id = $1", ww)
        await emit(conn, PROOF_PROTOCOL, int(proof), {"ticket_id": int(ww), "kind": kind})
    return int(proof)
