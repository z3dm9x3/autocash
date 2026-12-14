"""AS 1.0 for other modules: appeals of the Telegram bot of Autosup (D-BOT-2).

The bot opens an appeal by a button, keeps the messages of the player in it and closes it by «Закрыть обращение».
Such an appeal is `origin = 'bot'`, its account is the bot, the status `operator` from the start: the engine of
AS 1.0 never leads it (the bot is not in `accounts`) and its idle sweep passes it by.

Botsup (BS, D-BOT-5): an appeal of the bot led by the engine of AS 1.0 by the same rules (`origin = 'bot'`, status
`open`). The engine writes to the player of such an appeal through its channel (`CHANNELS[origin]`: the buttons of the
bot) and tells it of the handover; the bot reaches the engine through `bound()` (the running module, its lock).
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Protocol

STAGE = "HANDOVER"  # «передано оператору»: the appeal waits for a person

# The appeals are kept by Ticket System (TZ-13 part 3, D-AS-45, D-TS-17): as1_appeals / as1_messages are the views of
# AS1 over its contracts. A message of the player finds the open appeal of its channel by FIND_OPEN (the channel
# becomes the one that answers); a look without a message - by IS_OPEN. A message is kept by TAKE.
FIND_OPEN = "SELECT ts_find_open($1::bigint, $2::bigint)"
IS_OPEN = "SELECT appeal_id FROM ts_v_appeal_channels WHERE tg_id = $1 AND account_id = $2 AND open"
TAKE = "SELECT ts_take($1::bigint, NULL, NULL, $2::bigint, $3, $4, $5, $6)"
# The appeals that ever had the channel (pair) - the last one first.
OF_CHANNEL = ("SELECT a.* FROM as1_appeals a WHERE a.id IN (SELECT appeal_id FROM ts_v_appeal_channels "
              "WHERE tg_id = $1 AND account_id = $2)")


class Channel(Protocol):
    """Who writes to the player of an appeal of another origin than the pool (the bot)."""

    async def say(self, row: Any, stage: Any, text: str) -> None: ...

    async def handover(self, row: Any) -> None: ...

    async def closed(self, row: Any, how: str) -> None: ...


CHANNELS: dict[str, Channel] = {}  # origin -> channel; registered by the module of the origin at its start
_MODULE: list[Any] = []  # the running Autosup10Module (set at its start)


def channel(row: Any) -> Channel | None:
    origin = row["origin"]
    return None if origin == "pool" else CHANNELS.get(origin)


def bind(module: Any) -> None:
    _MODULE[:] = [module]


def bound() -> Any:
    """The running Autosup10Module (its engine, `session()`), or None when AS 1.0 is not loaded."""
    return _MODULE[0] if _MODULE else None


class AppealOpen(Exception):
    """The player already has an open appeal in the bot."""

    def __init__(self, appeal_id: int) -> None:
        super().__init__(f"appeal {appeal_id} is open")
        self.appeal_id = appeal_id


async def _journal(conn: Any, appeal_id: int, field: str, before: str | None, after: str | None, note: str) -> None:
    await conn.execute("INSERT INTO as1_journal (appeal_id, field, before, after, note) VALUES ($1, $2, $3, $4, $5)",
                       appeal_id, field, before, after, note)


async def open_bot(pool: Any, tg_id: int, bot_id: int, *, category: str, case_type: str = "N/A",
                   reason: str) -> int:
    """A new appeal of the bot; raises AppealOpen when the player has one open there (one per player and bot)."""
    async with pool.acquire() as conn, conn.transaction():
        found = await conn.fetchval(FIND_OPEN, tg_id, bot_id)
        if found is not None:
            raise AppealOpen(int(found))
        appeal_id: int = await conn.fetchval(
            "INSERT INTO as1_appeals (tg_id, account_id, category, case_type, stage, status, origin, fields) "
            "VALUES ($1, $2, $3, $4, $5, 'operator', 'bot', $6::jsonb) RETURNING id",
            tg_id, bot_id, category, case_type, STAGE, json.dumps({"bot_reason": reason}, ensure_ascii=False))
        await _journal(conn, appeal_id, "status", None, "operator", f"бот: {reason}")
    return appeal_id


async def active_bot(pool: Any, tg_id: int, bot_id: int) -> Any:
    """The open appeal of the player in the bot, or None."""
    return await pool.fetchrow("SELECT * FROM as1_appeals WHERE id = (" + FIND_OPEN + ") AND origin = 'bot'",
                               tg_id, bot_id)


async def take_bot(pool: Any, appeal_id: int, msg_id: int, at: datetime, text: str, media: str | None = None,
                   file_name: str | None = None) -> None:
    """A message of the player kept in the appeal."""
    await pool.execute(TAKE, appeal_id, msg_id, at, text, media, file_name)
    await pool.execute("UPDATE as1_appeals SET last_msg_at = greatest(coalesce(last_msg_at, $2), $2), "
                       "updated_at = now() WHERE id = $1", appeal_id, at)


async def close_bot(pool: Any, appeal_id: int, reason: str) -> bool:
    """Close the appeal; False when it was closed already."""
    async with pool.acquire() as conn, conn.transaction():
        before = await conn.fetchval("UPDATE as1_appeals a SET status = 'closed', close_reason = $2, "
                                     "closed_at = now(), updated_at = now() FROM as1_appeals old "
                                     "WHERE a.id = $1 AND old.id = a.id AND a.status <> 'closed' "
                                     "RETURNING old.status", appeal_id, reason)
        if before is None:
            return False
        await _journal(conn, appeal_id, "status", before, "closed", reason)
    return True
