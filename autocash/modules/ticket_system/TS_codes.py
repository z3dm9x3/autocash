"""TS: withdrawal codes of a player - the lookup in the withdrawals of orders (D-TS-5, D-AS-9).

A code is not unique (knowledge/withdrawals.md §5.2): one code is given to different players, so a code is
looked up only together with the player who sent it, strictly in this order:
  1. the TGID of the sender + the code;
  2. the MelIDs of the sender (his active links in players) + the code;
  3. every TGID and MelID of his PlayerID + the code.
A code alone (without the player) is never looked up (customer, 2026-11-25). The case matters (§5.1).
Several cards of one withdrawal (the code entered again, §5.2): the latest card is taken.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

_COLUMNS = "w.chat_id, w.msg_id, w.code, w.tg_id, w.mel_id, w.amount, w.result, w.message_date, k.kassa"
_FROM = "FROM orders_v_withdrawals w LEFT JOIN orders_v_kassas k ON k.chat_id = w.chat_id"
_ORDER = "ORDER BY array_position($1::text[], w.code), w.message_date DESC, w.msg_id DESC LIMIT 1"


@dataclass(frozen=True, slots=True)
class Withdrawal:
    chat_id: int  # the WW group of the card
    msg_id: int  # the card
    code: str
    tg_id: int | None
    mel_id: str | None
    amount: Any
    result: str
    message_date: datetime
    kassa: str | None  # the name of the kassa (orders_kassas.kassa)
    by: str  # what matched: tg | mel | player

    def describe(self) -> str:
        return self.kassa or str(self.chat_id)


async def find(db: Any, tg_id: int, codes: Sequence[str]) -> Withdrawal | None:
    """The withdrawal of this player with one of `codes` (the first code of the list wins), or None.

    `db`: a pool or a connection. Without the tables of orders / players (the modules are not configured)
    nothing is found.
    """
    codes = list(dict.fromkeys(codes))
    if not codes:
        return None
    if not await db.fetchval("SELECT to_regclass('orders_v_withdrawals') IS NOT NULL "
                             "AND to_regclass('players_v_links') IS NOT NULL"):
        return None
    row = await db.fetchrow(f"SELECT {_COLUMNS} {_FROM} WHERE w.code = ANY($1::text[]) AND w.tg_id = $2 {_ORDER}",
                            codes, tg_id)
    if row is not None:
        return _hit(row, "tg")
    mels = [r["mel_id"] for r in await db.fetch(
        "SELECT DISTINCT mel_id FROM players_v_links WHERE tg_id = $1 AND state = 'active'", tg_id)]
    if mels:
        row = await db.fetchrow(
            f"SELECT {_COLUMNS} {_FROM} WHERE w.code = ANY($1::text[]) AND w.mel_id = ANY($2::text[]) {_ORDER}",
            codes, mels)
        if row is not None:
            return _hit(row, "mel")
    player = await db.fetchval("SELECT player_id FROM players_v_nodes WHERE kind = 'tg' AND value = $1", str(tg_id))
    if player is None:
        return None
    nodes = await db.fetch("SELECT kind, value FROM players_v_nodes WHERE player_id = $1", player)
    tgs = [int(r["value"]) for r in nodes if r["kind"] == "tg"]
    mels = [r["value"] for r in nodes if r["kind"] == "mel"]
    row = await db.fetchrow(
        f"SELECT {_COLUMNS} {_FROM} WHERE w.code = ANY($1::text[]) "
        f"AND (w.tg_id = ANY($2::bigint[]) OR w.mel_id = ANY($3::text[])) {_ORDER}", codes, tgs, mels)
    return _hit(row, "player") if row is not None else None


def _hit(row: Any, by: str) -> Withdrawal:
    return Withdrawal(chat_id=int(row["chat_id"]), msg_id=int(row["msg_id"]), code=row["code"],
                      tg_id=row["tg_id"], mel_id=row["mel_id"], amount=row["amount"], result=row["result"],
                      message_date=row["message_date"], kassa=row["kassa"], by=by)
