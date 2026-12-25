"""TS: the store of the appeals (TZ-13 part 3, D-TS-17, D-TS-18) - the API for Python callers.

The appeal belongs to the player; its dialogs are channels (TGID + account of the pool or the bot). The writes are the
SQL functions of the migration TS 018 (ts_open, ts_find_open, ts_take, ts_update, ts_merge): this module only calls
them, in the transaction of the caller (`conn`, ctx.tx() of TZ-12). The processors in SQL (the views of Autosup 1.0)
call the same functions. The readers read the views ts_v_appeals / ts_v_appeal_channels / ts_v_appeal_messages.

Channels and merging (3.4): a message of a channel bound to an open appeal is of that appeal (`find_open`, the channel
becomes the one that answers - where the player wrote last); a new channel opens a new appeal; an order found for an
open appeal (`fields.deposit_id`, `fields.ww_chat` + `ww_msg`) merges it with any other open appeal of the same order
(of any player): the smaller number stays, the channels and the messages move, the other one is `merged`.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

OPEN = ("open", "operator")


async def find_open(conn: Any, tg_id: int, account_id: int) -> int | None:
    """The open appeal of the channel; the channel becomes the one that answers."""
    found = await conn.fetchval("SELECT ts_find_open($1::bigint, $2::bigint)", tg_id, account_id)
    return None if found is None else int(found)


async def open(conn: Any, tg_id: int, account_id: int, *, origin: str, actor: str, category: str | None = None,
               case_type: str | None = None, status: str = "open", stage: str | None = None,
               fields: dict[str, Any] | None = None, debug: bool = False) -> int:
    """A new appeal with its first channel."""
    return int(await conn.fetchval(
        "SELECT ts_open($1::bigint, $2::bigint, $3, $4, $5, $6::jsonb, $7, $8, $9, $10)", tg_id, account_id, origin,
        debug, stage, json.dumps(fields or {}, ensure_ascii=False), category, case_type, status, actor))


async def take(conn: Any, appeal_id: int, msg_id: int, at: datetime, text: str, media: str | None = None,
               file_name: str | None = None, *, tg_id: int | None = None, account_id: int | None = None) -> bool:
    """A message of the player in the appeal (the channel: the given one, else the answering one); False - kept
    already."""
    return bool(await conn.fetchval("SELECT ts_take($1, $2, $3, $4, $5, $6, $7, $8, 'in')", appeal_id, tg_id,
                                    account_id, msg_id, at, text, media, file_name))


async def said(conn: Any, appeal_id: int, msg_id: int, at: datetime, text: str, *, tg_id: int | None = None,
               account_id: int | None = None) -> bool:
    """A message to the player in the appeal."""
    return bool(await conn.fetchval("SELECT ts_take($1, $2, $3, $4, $5, $6, NULL, NULL, 'out')", appeal_id, tg_id,
                                    account_id, msg_id, at, text))


async def update(conn: Any, appeal_id: int, actor: str, **values: Any) -> int | None:
    """Change the appeal: category, case_type, status, close_reason, closed_at, fields (whole), last_msg_at, stage;
    the rest stays. Returns the appeal it was merged into (the same order), or None."""
    row = await conn.fetchrow("SELECT * FROM ts_appeals WHERE id = $1", appeal_id)
    if row is None:
        return None
    cur = dict(row)
    cur.update(values)
    fields = cur["fields"]
    keep = await conn.fetchval(
        "SELECT ts_update($1, $2, $3, $4, $5, $6, $7::jsonb, $8, $9, $10)", appeal_id, cur["category"],
        cur["case_type"], cur["status"], cur["close_reason"], cur["closed_at"],
        fields if isinstance(fields, str) else json.dumps(fields, ensure_ascii=False), cur["last_msg_at"],
        cur["stage"], actor)
    return None if keep is None else int(keep)


async def close(conn: Any, appeal_id: int, reason: str, actor: str) -> None:
    await conn.execute(
        "SELECT ts_update(a.id, NULL, NULL, 'closed', $2, now(), NULL, a.last_msg_at, a.stage, $3) "
        "FROM ts_appeals a WHERE a.id = $1 AND a.status IN ('open', 'operator')", appeal_id, reason, actor)


async def set_flag(conn: Any, appeal_id: int, flag: str, source: str, reason: str | None = None) -> bool:
    """A flag of the appeal (D-TS-19): True - set now, False - it stands already."""
    return bool(await conn.fetchval("SELECT ts_set_flag($1, $2, $3, $4)", appeal_id, flag, source, reason))


async def clear_flag(conn: Any, appeal_id: int, flag: str, source: str, reason: str | None = None) -> bool:
    """The flag of this source is taken off, its row stays as the history: True - now, False - it did not stand."""
    return bool(await conn.fetchval("SELECT ts_clear_flag($1, $2, $3, $4)", appeal_id, flag, source, reason))


async def merge(conn: Any, keep_id: int, gone_id: int, reason: str, actor: str) -> int:
    """Two appeals become one: the smaller number stays. Returns it."""
    keep, gone = min(keep_id, gone_id), max(keep_id, gone_id)
    # both under locks, by the number: two merges of the same pair do not lock each other (TZ-13 3.6)
    await conn.execute("SELECT id FROM ts_appeals WHERE id = ANY($1::bigint[]) ORDER BY id FOR UPDATE", [keep, gone])
    await conn.execute("SELECT ts_merge($1, $2, $3, $4)", keep, gone, reason, actor)
    return keep
