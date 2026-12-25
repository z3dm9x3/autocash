"""AS 1.5: the appeals of the engine in Ticket System and the running module - a copy of the one of Autosup 1.0 with its
own `_MODULE` and `CHANNELS` (D-AS-54). The bot and botsup stay on Autosup 1.0: nothing is registered here by them.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Protocol

STAGE = "HANDOVER"  # «передано оператору»: the appeal waits for a person

# The appeals are kept by Ticket System (TZ-13 part 3, D-AS-45, D-TS-17): as15_appeals / as15_messages are the views of
# AS1.5 over its contracts. A message of the player finds the open appeal of its channel by FIND_OPEN (the channel
# becomes the one that answers); a look without a message - by IS_OPEN. A message is kept by TAKE.
FIND_OPEN = "SELECT ts_find_open($1::bigint, $2::bigint)"
IS_OPEN = "SELECT appeal_id FROM ts_v_appeal_channels WHERE tg_id = $1 AND account_id = $2 AND open"
# The open appeal of the pair led by another one (Autosup 1.0, the bot): 1.5 does not touch it (D-AS-54). A plain look:
# FIND_OPEN would change the active channel of that appeal.
FOREIGN = ("SELECT c.appeal_id FROM ts_v_appeal_channels c WHERE c.tg_id = $1 AND c.account_id = $2 AND c.open "
           "AND NOT EXISTS (SELECT 1 FROM as15_runs r WHERE r.appeal_id = c.appeal_id)")
TAKE = "SELECT ts_take($1::bigint, NULL, NULL, $2::bigint, $3, $4, $5, $6)"
# The appeals that ever had the channel (pair) - the last one first.
OF_CHANNEL = ("SELECT a.* FROM as15_appeals a WHERE a.id IN (SELECT appeal_id FROM ts_v_appeal_channels "
              "WHERE tg_id = $1 AND account_id = $2)")


class Channel(Protocol):
    """Who writes to the player of an appeal of another origin than the pool (the bot)."""

    async def say(self, row: Any, stage: Any, text: str) -> None: ...

    async def handover(self, row: Any) -> None: ...

    async def closed(self, row: Any, how: str) -> None: ...


CHANNELS: dict[str, Channel] = {}  # origin -> channel; registered by the module of the origin at its start
_MODULE: list[Any] = []  # the running Autosup15Module (set at its start)


def channel(row: Any) -> Channel | None:
    origin = row["origin"]
    return None if origin == "pool" else CHANNELS.get(origin)


def bind(module: Any) -> None:
    _MODULE[:] = [module]


def bound() -> Any:
    """The running Autosup15Module (its engine, `session()`), or None when AS 1.5 is not loaded."""
    return _MODULE[0] if _MODULE else None


class AppealOpen(Exception):
    """The player already has an open appeal in the bot."""

    def __init__(self, appeal_id: int) -> None:
        super().__init__(f"appeal {appeal_id} is open")
        self.appeal_id = appeal_id


async def _journal(conn: Any, appeal_id: int, field: str, before: str | None, after: str | None, note: str) -> None:
    await conn.execute("INSERT INTO as15_journal (appeal_id, field, before, after, note) VALUES ($1, $2, $3, $4, $5)",
                       appeal_id, field, before, after, note)


async def open_bot(pool: Any, tg_id: int, bot_id: int, *, category: str, case_type: str = "N/A",
                   reason: str) -> int:
    """A new appeal of the bot; raises AppealOpen when the player has one open there (one per player and bot)."""
    async with pool.acquire() as conn, conn.transaction():
        found = await conn.fetchval(FIND_OPEN, tg_id, bot_id)
        if found is not None:
            raise AppealOpen(int(found))
        appeal_id: int = await conn.fetchval(
            "INSERT INTO as15_appeals (tg_id, account_id, category, case_type, stage, status, origin, fields) "
            "VALUES ($1, $2, $3, $4, $5, 'operator', 'bot', $6::jsonb) RETURNING id",
            tg_id, bot_id, category, case_type, STAGE, json.dumps({"bot_reason": reason}, ensure_ascii=False))
        await _journal(conn, appeal_id, "status", None, "operator", f"бот: {reason}")
    return appeal_id


async def active_bot(pool: Any, tg_id: int, bot_id: int) -> Any:
    """The open appeal of the player in the bot, or None."""
    return await pool.fetchrow("SELECT * FROM as15_appeals WHERE id = (" + FIND_OPEN + ") AND origin = 'bot'",
                               tg_id, bot_id)


async def take_bot(pool: Any, appeal_id: int, msg_id: int, at: datetime, text: str, media: str | None = None,
                   file_name: str | None = None) -> None:
    """A message of the player kept in the appeal."""
    await pool.execute(TAKE, appeal_id, msg_id, at, text, media, file_name)
    await pool.execute("UPDATE as15_appeals SET last_msg_at = greatest(coalesce(last_msg_at, $2), $2), "
                       "updated_at = now() WHERE id = $1", appeal_id, at)


async def close_bot(pool: Any, appeal_id: int, reason: str) -> bool:
    """Close the appeal; False when it was closed already."""
    async with pool.acquire() as conn, conn.transaction():
        before = await conn.fetchval("UPDATE as15_appeals a SET status = 'closed', close_reason = $2, "
                                     "closed_at = now(), updated_at = now() FROM as15_appeals old "
                                     "WHERE a.id = $1 AND old.id = a.id AND a.status <> 'closed' "
                                     "RETURNING old.status", appeal_id, reason)
        if before is None:
            return False
        await _journal(conn, appeal_id, "status", before, "closed", reason)
    return True


# ---- the writes of the bot into the data of AS 1.5 (TZ-14, D-ARCH-1: the functions of the owner) -----------------
async def push_stack(pool: Any, appeal_id: int, stage: str) -> None:
    """Botsup: the stage the player saw with its buttons goes on the stack of «Назад» (once in a row)."""
    await pool.execute(
        "UPDATE as15_appeals SET fields = jsonb_set(fields, '{bs_stack}', "
        "coalesce(fields->'bs_stack', '[]'::jsonb) || to_jsonb($2::text)) "
        "WHERE id = $1 AND coalesce(fields->'bs_stack'->>-1, '') <> $2", appeal_id, stage)


async def set_stack(pool: Any, appeal_id: int, stack: list[str]) -> None:
    await pool.execute("UPDATE as15_appeals SET fields = fields || jsonb_build_object('bs_stack', $2::jsonb) "
                       "WHERE id = $1", appeal_id, json.dumps(stack))


async def debug_on(pool: Any, tg_id: int, account_id: int, *, fast: bool = True) -> None:
    await pool.execute("INSERT INTO as15_debug (tg_id, account_id, fast) VALUES ($1, $2, $3) "
                       "ON CONFLICT (tg_id, account_id) DO UPDATE SET fast = EXCLUDED.fast", tg_id, account_id, fast)


async def debug_off(pool: Any, tg_id: int, account_id: int) -> None:
    await pool.execute("DELETE FROM as15_debug WHERE tg_id = $1 AND account_id = $2", tg_id, account_id)


async def debug_as(pool: Any, tg_id: int, account_id: int, as_tg: int | None, as_mel: str | None) -> None:
    await pool.execute("UPDATE as15_debug SET as_tg = $3, as_mel = $4 WHERE tg_id = $1 AND account_id = $2",
                       tg_id, account_id, as_tg, as_mel)
