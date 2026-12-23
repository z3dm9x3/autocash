"""CKT (a submodule of Cashcard): 💯 / 👎 on the deposits of Top Pay by their result (D-CK-12).

Top Pay writes no «✅ Успех» into its card: the deposit is approved by the separate message «✅ Депозит принят #N»
and rejected by a cancel of the cashier after the receipt (knowledge/deposits.md §14). orders keeps that result in
`orders_v_deposits.status` (success / rejected); its own queue reads it and puts the reaction on the card
[ДЕПОЗИТ ТРЕУГОЛЬНИК] (customer 2026-12-23, D-CK-22; before - the receipt card), through
the Outbox, once per result. Cancels before the receipt and hanging deposits get none.

The queue (D-CK-21, 2026-12-21): one pass at a time in a task of its own, started by the tick of Cashcard; it takes no
lock of Cashcard, so the cards in sup / failcheck and the reactions never wait for it.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from autocash.core.outbox.OBX_tasks import OutboundDraft

if TYPE_CHECKING:
    from autocash.modules.cashcard.CK_module import CashcardModule

log = logging.getLogger(__name__)

BATCH = 100
OVERLAP = "60 seconds"  # a row committed late with an earlier updated_at is still seen


class TopayQueue:
    def __init__(self, mod: CashcardModule) -> None:
        self._mod = mod
        self._task: asyncio.Task[None] | None = None

    def kick(self) -> None:
        """Starts a pass unless one is running."""
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _run(self) -> None:
        try:
            await sweep(self._mod)
        except Exception:
            log.exception("CKT: the pass of Top Pay failed")


async def sweep(mod: CashcardModule) -> None:
    cfg = mod.cfg()
    if not cfg.topay_methods or not cfg.topay_reactions:
        return
    pool = mod.svc.db.pool
    patterns = [f"{m.strip().lower()}%" for m in cfg.topay_methods]
    # orders_deposits is big: only the rows changed since the last pass (the index on updated_at).
    started = await pool.fetchval("SELECT now()")
    rows = await pool.fetch(
        "SELECT d.deposit_id, d.status, r.chat_id, r.msg_id FROM orders_v_deposits d "
        "CROSS JOIN ck_topay_since s "
        "JOIN LATERAL (SELECT m.chat_id, m.msg_id FROM orders_v_deposit_messages m WHERE m.deposit_id = d.deposit_id "
        "  AND m.kind = 'request' ORDER BY (m.chat_id = d.chat_id) DESC, m.msg_id DESC LIMIT 1) r ON true "
        "LEFT JOIN ck_topay t ON t.deposit_id = d.deposit_id "
        f"WHERE d.updated_at >= (SELECT mark FROM ck_topay_since) - interval '{OVERLAP}' "
        "AND d.status = ANY($1::text[]) AND d.final_at >= s.since "
        "AND lower(regexp_replace(d.method, '[[:space:]]+', ' ', 'g')) LIKE ANY($2::text[]) "
        "AND (t.deposit_id IS NULL OR t.status <> d.status) ORDER BY d.final_at LIMIT $3",
        list(cfg.topay_reactions), patterns, BATCH)
    for row in rows:
        chat, msg, status = int(row["chat_id"]), int(row["msg_id"]), str(row["status"])
        emoji = cfg.topay_reactions[status]
        account = None
        if not str(chat).startswith("-100"):  # a basic group numbers messages per account: the one that has it
            account = await pool.fetchval(
                "SELECT account_id FROM messages WHERE chat_id = $1 AND msg_id = $2 LIMIT 1", chat, msg)
        task = await mod._outbox(OutboundDraft(
            chat_id=chat, text=emoji, rule="ck.topay", kind="notify", action="react", target_msg_id=msg,
            via_account=int(account) if account is not None else None, priority=cfg.topay_priority,
            dedup_key=f"cashcard:topay:{row['deposit_id']}:{status}"))
        await pool.execute(
            "INSERT INTO ck_topay (deposit_id, status, chat_id, msg_id, emoji, task_id) "
            "VALUES ($1, $2, $3, $4, $5, $6) "
            "ON CONFLICT (deposit_id) DO UPDATE SET status = EXCLUDED.status, chat_id = EXCLUDED.chat_id, "
            "msg_id = EXCLUDED.msg_id, emoji = EXCLUDED.emoji, task_id = EXCLUDED.task_id, at = now()",
            row["deposit_id"], status, chat, msg, emoji, task)
    if len(rows) < BATCH:
        await pool.execute("UPDATE ck_topay_since SET mark = $1", started)
