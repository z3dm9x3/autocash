"""TS: the orders of a player for the flow of the problems (D-TS-11, customer 2026-12-02).

The player is every TGID and MelID he has: his own TGID, his active MelIDs and every node of his PlayerID
(players). Orders are looked for `search_days` back (3 days), or on the day the player named.
  - withdrawals: by the codes of his messages (TS_codes order: TGID, MelID, PlayerID) - every withdrawal found;
  - deposits: his deposits (orders_deposits), by the amount and the numbers of the file name when they are known.
A withdrawal is checked from its «✅ Успех» (the edit of the card that wrote it), a deposit by its status:
the request of a deposit-triangle without the receipt of the kassa, a receipt without ✅, ❌.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from autocash.modules.ticket_system.TS_codes import Withdrawal, _hit

MSK = ZoneInfo("Europe/Moscow")
TRIANGLE = "[ДЕПОЗИТ ТРЕУГОЛЬНИК]"
_W_COLUMNS = ("w.chat_id, w.msg_id, w.code, w.tg_id, w.mel_id, w.amount, w.result, w.message_date, w.edit_date, "
              "k.kassa")
_W_FROM = "FROM orders_withdrawals w LEFT JOIN orders_kassas k ON k.chat_id = w.chat_id"


async def ready(db: Any) -> bool:
    return bool(await db.fetchval("SELECT to_regclass('orders_withdrawals') IS NOT NULL "
                                  "AND to_regclass('players_links') IS NOT NULL"))


async def player_ids(db: Any, tg_id: int) -> tuple[list[int], list[str]]:
    """Every TGID and MelID of the player of `tg_id` (his own TGID first)."""
    tgs, mels = [tg_id], [str(r["mel_id"]) for r in await db.fetch(
        "SELECT DISTINCT mel_id FROM players_links WHERE tg_id = $1 AND state = 'active'", tg_id)]
    player = await db.fetchval("SELECT player_id FROM players_nodes WHERE kind = 'tg' AND value = $1", str(tg_id))
    if player is not None:
        for r in await db.fetch("SELECT kind, value FROM players_nodes WHERE player_id = $1", player):
            if r["kind"] == "tg" and int(r["value"]) not in tgs:
                tgs.append(int(r["value"]))
            elif r["kind"] == "mel" and r["value"] not in mels:
                mels.append(str(r["value"]))
    return tgs, mels


def _window(days: float, day: date | None) -> tuple[datetime, datetime]:
    if day is None:
        now = datetime.now(MSK)
        return now - timedelta(days=days), now + timedelta(days=1)
    start = datetime(day.year, day.month, day.day, tzinfo=MSK)
    return start, start + timedelta(days=1)


# ---- withdrawals -------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Found:
    withdrawal: Withdrawal
    success_at: datetime | None  # «✅ Успех»: the edit of the card that wrote the result


def _found(row: Any, by: str) -> Found:
    w = _hit(row, by)
    success = (row["edit_date"] or row["message_date"]) if row["result"] == "success" else None
    return Found(w, success)


async def withdrawals_by_codes(db: Any, tg_id: int, codes: Sequence[str], days: float) -> list[Found]:
    """Every withdrawal of the player with one of `codes` in the last `days` (the latest card of each code)."""
    codes = list(dict.fromkeys(codes))
    if not codes or not await ready(db):
        return []
    tgs, mels = await player_ids(db, tg_id)
    since, _ = _window(days, None)
    rows = await db.fetch(
        f"SELECT DISTINCT ON (w.code) {_W_COLUMNS} {_W_FROM} WHERE w.code = ANY($1::text[]) "
        "AND (w.tg_id = ANY($2::bigint[]) OR w.mel_id = ANY($3::text[])) AND w.message_date >= $4 "
        "ORDER BY w.code, w.message_date DESC, w.msg_id DESC", codes, tgs, mels, since)
    return [_found(r, "tg" if r["tg_id"] == tg_id else "player") for r in rows]


async def withdrawals_on(db: Any, tg_id: int, day: date) -> list[Found]:
    """The withdrawals of the player made on `day` (MSK)."""
    if not await ready(db):
        return []
    tgs, mels = await player_ids(db, tg_id)
    since, until = _window(0, day)
    rows = await db.fetch(
        f"SELECT {_W_COLUMNS} {_W_FROM} WHERE (w.tg_id = ANY($1::bigint[]) OR w.mel_id = ANY($2::text[])) "
        "AND w.message_date >= $3 AND w.message_date < $4 ORDER BY w.message_date", tgs, mels, since, until)
    return [_found(r, "tg" if r["tg_id"] == tg_id else "player") for r in rows]


async def withdrawals_recent(db: Any, tg_id: int, days: float) -> list[Found]:
    """The withdrawals of the player made in the last `days` (D-AS-16: one of them is offered without the code)."""
    if not await ready(db):
        return []
    tgs, mels = await player_ids(db, tg_id)
    since, until = _window(days, None)
    rows = await db.fetch(
        f"SELECT {_W_COLUMNS} {_W_FROM} WHERE (w.tg_id = ANY($1::bigint[]) OR w.mel_id = ANY($2::text[])) "
        "AND w.message_date >= $3 AND w.message_date < $4 AND w.result IN ('none', 'success', 'bare_ok') "
        "ORDER BY w.message_date DESC", tgs, mels, since, until)
    return [_found(r, "tg" if r["tg_id"] == tg_id else "player") for r in rows]


# ---- deposits ----------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Deposit:
    deposit_id: int
    amount: Decimal | None
    receipt_amount: Decimal | None
    status: str  # open / receipt / success / rejected / cancelled (orders)
    triangle: bool  # a request of a deposit-triangle
    chat_id: int | None  # the card WITH the receipt ([ДЕПОЗИТ]) to forward; None: no receipt card - not shown
    msg_id: int | None
    created_at: datetime | None
    kassa: str | None
    receipt_file: str | None = None  # the name of the PDF the player attached in the bot (D-AS-23)
    receipt_at: datetime | None = None  # when the card with the receipt came (D-AS-24)
    requisite: str | None = None  # the requisite given to the player
    requisite_at: datetime | None = None  # when the requisite was given (the payment comes after it)
    final_at: datetime | None = None  # ✅ / ❌ / the cancel
    cancel_reason: str | None = None  # «Время ожидания оплаты истекло (15 минут)», «Отклонена кассиром», …

    def describe(self) -> str:
        return self.kassa or str(self.chat_id)


async def deposit_status(db: Any, deposit_id: int) -> str | None:
    """The status of a deposit now (orders)."""
    value: str | None = await db.fetchval("SELECT status FROM orders_deposits WHERE deposit_id = $1", deposit_id)
    return value


async def deposit_state(db: Any, deposit_id: int) -> tuple[str | None, datetime | None]:
    """The status of a deposit now and the time of its receipt (the card [ДЕПОЗИТ]): the 30 min of the regulation
    count from it (customer 2026-12-02)."""
    row = await db.fetchrow("SELECT status, receipt_at FROM orders_deposits WHERE deposit_id = $1", deposit_id)
    return (None, None) if row is None else (row["status"], row["receipt_at"])


_D_SELECT = (
    "SELECT d.deposit_id, d.amount, d.receipt_amount, d.status, d.created_at, k.kassa, r.chat_id, r.msg_id, "
    "d.receipt_file, d.requisite, d.receipt_at, d.requisite_at, d.final_at, d.cancel_reason, "
    "coalesce(m.fields->>'header', '') LIKE $1 AS triangle "
    "FROM orders_deposits d "
    "LEFT JOIN LATERAL (SELECT chat_id, msg_id, fields FROM orders_deposit_messages x "
    "    WHERE x.deposit_id = d.deposit_id AND x.kind = 'request' ORDER BY x.message_date DESC LIMIT 1) m ON true "
    # The card the player is shown is the one WITH the receipt ([ДЕПОЗИТ]), never the request (a triangle): the
    # customer 2026-12-03, a hotfix.
    "LEFT JOIN LATERAL (SELECT chat_id, msg_id FROM orders_deposit_messages x "
    "    WHERE x.deposit_id = d.deposit_id AND x.kind = 'receipt' ORDER BY x.message_date DESC LIMIT 1) r ON true "
    "LEFT JOIN orders_kassas k ON k.chat_id = coalesce(r.chat_id, m.chat_id) ")


def _deposit(r: Any) -> Deposit:
    return Deposit(int(r["deposit_id"]), r["amount"], r["receipt_amount"], str(r["status"]), bool(r["triangle"]),
                   r["chat_id"], r["msg_id"], r["created_at"], r["kassa"], receipt_file=r["receipt_file"],
                   requisite=r["requisite"], receipt_at=r["receipt_at"], requisite_at=r["requisite_at"],
                   final_at=r["final_at"], cancel_reason=r["cancel_reason"])


async def deposits(db: Any, tg_id: int, *, days: float, day: date | None = None, amount: Decimal | None = None,
                   numbers: Sequence[str] = ()) -> list[Deposit]:
    """The deposits of the player created in the last `days` (or on `day`): with `amount` - of that amount (asked or
    received); with `numbers` (of a file name) - a deposit whose number or amount is among them, if any is."""
    if not await db.fetchval("SELECT to_regclass('orders_deposits') IS NOT NULL") or not await ready(db):
        return []
    tgs, mels = await player_ids(db, tg_id)
    since, until = _window(days, day)
    rows = await db.fetch(
        _D_SELECT + "WHERE (d.tg_id = ANY($2::bigint[]) OR d.mel_id = ANY($3::text[])) AND d.created_at >= $4 "
        "AND d.created_at < $5 ORDER BY d.created_at DESC", TRIANGLE + "%", tgs, mels, since, until)
    out = [_deposit(r) for r in rows]
    if amount is not None:
        out = [d for d in out if amount in (d.amount, d.receipt_amount)]
    if numbers:
        nums = set(numbers)
        hit = [d for d in out if str(d.deposit_id) in nums or any(
            x is not None and _plain(x) in nums for x in (d.amount, d.receipt_amount))]
        if hit:
            out = hit
    return out


async def deposit_by_id(db: Any, deposit_id: int) -> Deposit | None:
    """A deposit by its number (Deposit ID, «Заявка #…» of the bot), whoever's it is."""
    if not await db.fetchval("SELECT to_regclass('orders_deposits') IS NOT NULL"):
        return None
    row = await db.fetchrow(_D_SELECT + "WHERE d.deposit_id = $2", TRIANGLE + "%", deposit_id)
    return None if row is None else _deposit(row)


async def is_players(db: Any, tg_id: int, deposit_id: int) -> bool:
    """The deposit is of a TGID or a MelID of this player."""
    tgs, mels = await player_ids(db, tg_id)
    return bool(await db.fetchval(
        "SELECT 1 FROM orders_deposits WHERE deposit_id = $1 AND (tg_id = ANY($2::bigint[]) "
        "OR mel_id = ANY($3::text[]))", deposit_id, tgs, mels))


TIMEOUT_CANCEL = "Время ожидания оплаты истекло"  # the kassa bot cancels a request unpaid in 15 minutes


def is_candidate(d: Deposit, now: datetime, success_hours: float) -> bool:
    """A deposit the player may complain about (customer 2026-12-03, D-AS-26): not final (a receipt without ✅ or a
    request still open), refused by the kassa, cancelled by the 15 minutes of the payment after the requisite was
    given (the player may have paid), or credited in the last `success_hours` (he did not see it yet)."""
    if d.status in ("open", "receipt", "rejected"):
        return True
    if d.status == "cancelled":
        return d.requisite is not None and TIMEOUT_CANCEL in (d.cancel_reason or "")
    if d.status == "success":
        at = d.final_at or d.receipt_at
        return at is not None and now - at <= timedelta(hours=success_hours)
    return False


async def candidates(db: Any, tg_id: int, *, days: float, success_hours: float) -> list[Deposit]:
    """The deposits of the player of the last `days` he may complain about, the newest first."""
    now = datetime.now(MSK)
    return [d for d in await deposits(db, tg_id, days=days) if is_candidate(d, now, success_hours)]


def same_requisite(given: str | None, hint: str) -> bool:
    """The requisite of a deposit is the one the player quotes: the same digits, or a masked «•••• 1234» with the
    same last four."""
    if not given:
        return False
    a, b = re.sub(r"\D", "", given), re.sub(r"\D", "", hint)
    if not a or not b:
        return False
    if "•" in given or "*" in given:
        return len(a) == 4 and b.endswith(a)
    return a == b or (len(a) >= 10 and len(b) >= 10 and a[-10:] == b[-10:])  # +7 / 8 of a phone


def _plain(x: Decimal) -> str:
    return str(int(x)) if x == int(x) else str(x)


def file_numbers(name: str | None) -> list[str]:
    """The numbers of a file name: a deposit number or an amount may be there."""
    return re.findall(r"\d{3,}", name or "")


def case_type(status: str, triangle: bool) -> str | None:
    """The type of the case of a deposit the player confirmed (customer 2026-12-02): a deposit-triangle without the
    receipt of the kassa -> Сбойчек; another request without a receipt -> unknown (None); a receipt of the kassa
    without ✅ -> Завис; ❌ -> Отказ кассы; ✅ -> none."""
    if status in ("rejected", "cancelled"):
        return "Отказ кассы"
    if status == "receipt":
        return "Завис"
    if status == "open" and triangle:
        return "Сбойчек"
    return None
