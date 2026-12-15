"""orders: the reactions on the messages of the requests (D-ORDERS-23, the reaction book of the Outbox D-OBX-17).

`orders_deposit_messages.reactions` / `orders_withdrawals.reactions` (a message each; in a basic group every twin has
its own row): {"<account>": [own emoji], "all": {emoji: count}}. The Outbox asks `of` which account of the pool
already has a reaction on the message (it gives the task to another one) and tells `done` what a checked reaction
task left there; the reaction events of the Gateway (`on_event`) keep it up to date between them, also for the
reactions put by hand from the app of an account.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from autocash.core.telegram.api import RawEvent

log = logging.getLogger(__name__)

TABLES = ("orders_deposit_messages", "orders_withdrawals")
ALL = "all"


async def _set(pool: Any, chat_id: int, msg_id: int, account: int | None, own: tuple[str, ...] | None,
               counts: tuple[tuple[str, int], ...] | None) -> None:
    patch: dict[str, Any] = {}
    if account is not None and own is not None:
        patch[str(account)] = list(own)
    if counts is not None:
        patch[ALL] = {e: n for e, n in counts if n > 0}
    if not patch:
        return
    for table in TABLES:
        await pool.execute(f"UPDATE {table} SET reactions = coalesce(reactions, '{{}}'::jsonb) || $3::jsonb "
                           "WHERE chat_id = $1 AND msg_id = $2", chat_id, msg_id, json.dumps(patch, ensure_ascii=False))


class ReactionBook:
    """The hook of the Outbox (Services.set_reaction_book)."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool

    async def of(self, chat_id: int, msg_id: int) -> dict[int, tuple[str, ...]] | None:
        for table in TABLES:
            raw = await self._pool.fetchval(f"SELECT reactions FROM {table} WHERE chat_id = $1 AND msg_id = $2 "
                                            "AND reactions IS NOT NULL LIMIT 1", chat_id, msg_id)
            if raw is not None:
                data = json.loads(raw) if isinstance(raw, str) else dict(raw)
                return {int(k): tuple(v) for k, v in data.items() if k != ALL and k.lstrip("-").isdigit()}
        return None

    async def done(self, chat_id: int, msg_id: int, account: int, own: tuple[str, ...],
                   counts: tuple[tuple[str, int], ...]) -> None:
        await _set(self._pool, chat_id, msg_id, account, own, counts)


async def on_event(pool: Any, ev: RawEvent) -> None:
    """A reaction event: the own emoji of the account (when Telegram gives them) and the counts."""
    if ev.chat_id is None or ev.chat_id >= 0 or (ev.my_reactions is None and ev.emoji is None):
        return
    await _set(pool, ev.chat_id, ev.msg_id, ev.account_id, ev.my_reactions, ev.emoji)
