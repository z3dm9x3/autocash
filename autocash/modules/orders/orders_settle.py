"""orders: users and players from the cards (orders_readme.md, D-ORDERS-4, D-ORDERS-5).

The SQL (orders_settle_cards) gives roles to the users of the cards changed since the last run of a reader
(`source`: ss, ...) and writes their pairs TGID - MelID; Python then joins the pairs into players a batch at a
time (players_store.heal) and tells the in-memory directory about the roles.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from autocash.modules.players import players_contract as players_store

if TYPE_CHECKING:
    from autocash.modules.api import Services

HEAL_BATCH = 500  # links joined into players per transaction: the lock of the graph is never held long


async def settle_cards(svc: Services, source: str, exclude: list[int], *, author: str) -> dict[str, Any]:
    """Cashiers (who issued requisites), users, pairs and names of the cards changed since the last settle of
    `source`; then the pairs join players. Returns the result of the SQL ({roles, users, cashiers,
    cashiers_skipped, links, names}) and `joined`. «Тип пользователя» of the cards is not read (D-ORDERS-10);
    a user with a PlayerID never becomes staff here (D-RM-18)."""
    pool = svc.db.pool
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL statement_timeout = '600s'")
        raw = await conn.fetchval("SELECT orders_settle_cards($1, $2::bigint[])", source, exclude)
    res: dict[str, Any] = json.loads(raw) if isinstance(raw, str) else dict(raw or {})
    roles = {int(k): str(v) for k, v in (res.get("roles") or {}).items()}
    if roles:
        svc.runtime().directory.set_users(roles)
    joined = 0
    while True:
        n = await players_store.heal(pool, HEAL_BATCH)
        joined += n
        if n < HEAL_BATCH:
            break
    res["joined"] = joined
    return res
