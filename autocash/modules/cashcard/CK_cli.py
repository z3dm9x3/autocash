"""CK: the test failcheck from the command line (D-CK-24). It writes one row of `ck_drive`; the running Autocash does
the work through the Outbox. Only its own test cards: they are not in the numbers and have no link to YouTrack.

    python -m autocash.modules.cashcard.CK_cli create
    python -m autocash.modules.cashcard.CK_cli press <card> <freebet|freespin|done|refuse|back> <account>
    python -m autocash.modules.cashcard.CK_cli show <card>
    python -m autocash.modules.cashcard.CK_cli remove <card>

The DSN: $AUTOCASH_PG_DSN (never printed).
"""

from __future__ import annotations

import asyncio
import os
import sys
from typing import Any

import asyncpg

from autocash.modules.cashcard.CK_buttons import PRESS

WAIT_S = 60


async def queue(con: Any, action: str, card: int | None = None, data: str | None = None,
                account: int | None = None) -> Any:
    drive = await con.fetchval("INSERT INTO ck_drive (action, card_id, data, account_id) VALUES ($1, $2, $3, $4) "
                               "RETURNING id", action, card, data, account)
    for _ in range(WAIT_S * 2):
        row = await con.fetchrow("SELECT * FROM ck_drive WHERE id = $1", drive)
        if row["done_at"] is not None:
            return row
        await asyncio.sleep(0.5)
    raise SystemExit("Autocash не забрал строку за минуту")


async def show(con: Any, card: int) -> None:
    row = await con.fetchrow("SELECT c.fc_state, c.fc_kind, c.card_msg_id, c.card_account, t.status, t.text, t.markup "
                             "FROM ck_cards c LEFT JOIN outbound_tasks t ON t.id = coalesce(c.edit_task, c.card_task) "
                             "WHERE c.id = $1 AND c.test", card)
    print(dict(row) if row is not None else "нет такой тестовой карточки")


async def main(args: list[str]) -> None:
    con = await asyncpg.connect(os.environ["AUTOCASH_PG_DSN"])
    try:
        match args:
            case ["create"]:
                row = await queue(con, "create")
            case ["press", card, action, account]:
                row = await queue(con, "press", int(card), f"{PRESS}{action}:{int(card)}", int(account))
            case ["remove", card]:
                row = await queue(con, "remove", int(card))
            case ["show", card]:
                await show(con, int(card))
                return
            case _:
                raise SystemExit(__doc__)
        print(row["error"] or f"готово: карточка {row['card_id']}, задача {row['task_id']}")
    finally:
        await con.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
