"""CK: 👀 on a request card -> the group `sup` (CK_readme.md, D-CK-6; customer 2026-12-04).

A pool account puts 👀 on a request card in a group of a kassa (a deposit - the triangle or the card with the receipt,
a withdrawal): the request goes into the first group with the role `sup` (Cashcard on there). A deposit becomes a card
of Cashcard - once per deposit, whichever of its cards has the 👀; a withdrawal is forwarded as is. When 👀 is taken
back from every card of the request (by every account), the card (the forward) is deleted from `sup`.
The 👀 also makes the order the target of a manual appeal: its flag in orders (Ticket System, D-TS-16).

Telegram tells an account its own reactions only (`RawEvent.my_reactions`), so every account keeps its own mark.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.telegram.api import RawEvent
from autocash.modules.cashcard import CK_text as T
from autocash.modules.ticket_system import TS_flags

if TYPE_CHECKING:
    from autocash.modules.cashcard.CK_module import CashcardModule

log = logging.getLogger(__name__)

EYES = "👀"
SUP = "sup"


async def order_of(pool: Any, chat_id: int, msg_id: int) -> tuple[str, str] | None:
    """(order_key, kind) of a request card: a deposit (triangle or receipt) or a withdrawal; None - not a request."""
    dep = await pool.fetchval("SELECT deposit_id FROM orders_deposit_messages WHERE chat_id = $1 AND msg_id = $2 "
                              "AND kind IN ('request', 'receipt')", chat_id, msg_id)
    if dep is not None:
        return f"d:{dep}", "deposit"
    if await pool.fetchval("SELECT 1 FROM orders_withdrawals WHERE chat_id = $1 AND msg_id = $2", chat_id, msg_id):
        return f"w:{chat_id}:{msg_id}", "withdrawal"
    return None


async def on_reaction(mod: CashcardModule, ev: RawEvent) -> None:
    """The own reactions of an account on a group message changed: its 👀 mark is set or taken, then the request is
    brought into `sup` or taken out of it."""
    if ev.my_reactions is None or ev.chat_id is None or ev.chat_id >= 0 or ev.msg_id is None:
        return
    pool = mod.svc.db.pool
    found = await order_of(pool, ev.chat_id, ev.msg_id)
    if found is None:
        return
    key, kind = found
    async with mod._lock:
        if EYES in ev.my_reactions:
            await pool.execute(
                "INSERT INTO ck_eyes_marks (chat_id, msg_id, account_id, order_key) VALUES ($1, $2, $3, $4) "
                "ON CONFLICT DO NOTHING", ev.chat_id, ev.msg_id, ev.account_id, key)
        else:
            await pool.execute("DELETE FROM ck_eyes_marks WHERE chat_id = $1 AND msg_id = $2 AND account_id = $3",
                               ev.chat_id, ev.msg_id, ev.account_id)
        await _apply(mod, key, kind, ev)
        await mod._sync()


def _sup_group(mod: CashcardModule) -> int | None:
    groups = mod._groups(SUP)
    return groups[0] if groups else None


async def _apply(mod: CashcardModule, key: str, kind: str, ev: RawEvent) -> None:
    pool = mod.svc.db.pool
    marks = int(await pool.fetchval("SELECT count(*) FROM ck_eyes_marks WHERE order_key = $1", key) or 0)
    # 👀 = a manual appeal about the order: Ticket System keeps the flag of the order (D-TS-16).
    await TS_flags.mark(pool, key, TS_flags.MANUAL, "eyes", on=bool(marks))
    row = await pool.fetchrow("SELECT * FROM ck_eyes WHERE order_key = $1", key)
    alive = row is not None and row["removed_at"] is None
    if marks and not alive:
        sup = _sup_group(mod)
        if sup is None or not await mod.enabled(sup, SUP):
            log.info("CK: 👀 on %s — no group sup with Cashcard on", key)
            return
        lives = 1 if row is None else int(row["lives"]) + 1
        card_id = fwd_task = None
        if kind == "deposit":
            card_id = await _deposit_card(mod, sup, int(key[2:]), ev, row)
        else:
            fwd_task = await mod._outbox(OutboundDraft(
                chat_id=sup, text="", rule="ck.eyes.forward", action="forward", fwd_chat_id=ev.chat_id,
                fwd_msg_id=ev.msg_id, prefer_account=ev.account_id, priority=3,
                dedup_key=f"cashcard:eyes:fwd:{key}:{lives}"))
        await pool.execute(
            "INSERT INTO ck_eyes (order_key, kind, sup_chat, src_chat, src_msg, src_account, card_id, fwd_task) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8) ON CONFLICT (order_key) DO UPDATE SET sup_chat = $3, "
            "src_chat = $4, src_msg = $5, src_account = $6, card_id = $7, fwd_task = $8, del_task = NULL, "
            "lives = ck_eyes.lives + 1, removed_at = NULL", key, kind, sup, ev.chat_id, ev.msg_id, ev.account_id,
            card_id, fwd_task)
        await mod._journal(card_id, None, "eyes_on", f"{key} by {ev.account_id}")
    elif not marks and alive and row is not None:
        await pool.execute("UPDATE ck_eyes SET removed_at = now() WHERE order_key = $1", key)
        if row["card_id"] is not None:
            await pool.execute("UPDATE ck_cards SET removed_at = now(), closed_at = coalesce(closed_at, now()) "
                               "WHERE id = $1", row["card_id"])
        await mod._journal(row["card_id"], None, "eyes_off", f"{key} by {ev.account_id}")


async def _deposit_card(mod: CashcardModule, sup: int, deposit: int, ev: RawEvent, row: Any) -> int | None:
    """A card of Cashcard for the deposit: from the text of its newest card in the kassa (the receipt card when
    there is one), else from orders. A card taken out before comes back as a new message."""
    pool = mod.svc.db.pool
    if row is not None and row["card_id"] is not None:
        back: int | None = await pool.fetchval(
            "UPDATE ck_cards SET removed_at = NULL, closed_at = NULL, closed_by = NULL, card_task = NULL, "
            "card_msg_id = NULL, card_account = NULL, edit_task = NULL, plain = NULL, edits = edits + 1, "
            "created_at = now() WHERE id = $1 RETURNING id", row["card_id"])
        if back is not None:
            return back
    text = await pool.fetchval(
        "SELECT m.text FROM orders_deposit_messages d JOIN messages m ON m.chat_id = d.chat_id AND m.msg_id = d.msg_id "
        "WHERE d.deposit_id = $1 AND d.kind IN ('request', 'receipt') AND m.text IS NOT NULL "
        "ORDER BY d.kind = 'receipt' DESC, m.version DESC LIMIT 1", deposit)
    parsed = json.loads(await pool.fetchval("SELECT orders_parse($1::text, NULL)::text", text) or "{}") if text else {}
    dep = await pool.fetchrow(
        "SELECT d.tg_id, d.mel_id, d.user_name, coalesce(d.receipt_amount, d.amount) AS amount, d.method, k.kassa "
        "FROM orders_deposits d LEFT JOIN orders_kassas k ON k.chat_id = d.chat_id WHERE d.deposit_id = $1", deposit)
    tg = parsed.get("tg_id") or (dep["tg_id"] if dep is not None else None)
    kassa = (dep["kassa"] if dep is not None and mod.cfg().kassa_from_orders else None) or parsed.get("method") or (
        dep["method"] if dep is not None else None)
    card_id: int | None = await pool.fetchval(
        "INSERT INTO ck_cards (chat_id, role, src_msg_id, src_account, author, deposit_id, mel_id, tg_id, tg_name, "
        "deposits_ok, kassa, amount) VALUES ($1, 'sup', $2, $3, $3, $4, $5, $6, $7, $8, $9, $10) "
        "ON CONFLICT (chat_id, src_msg_id) DO NOTHING RETURNING id",
        sup, -deposit, ev.account_id, deposit,
        parsed.get("mel_id") or (dep["mel_id"] if dep is not None else None),
        int(str(tg)) if str(tg or "").isdigit() else None,
        parsed.get("name") or parsed.get("username") or (dep["user_name"] if dep is not None else None),
        T.deposits_ok(text) if text else None, kassa,
        parsed.get("amount") or (dep["amount"] if dep is not None else None))
    return card_id


async def sweep(mod: CashcardModule) -> None:
    """Out of `sup`: a removed deposit card once its message is known; a removed forward once it is delivered."""
    pool = mod.svc.db.pool
    for row in await pool.fetch(
            "SELECT id, chat_id, card_msg_id, card_account FROM ck_cards WHERE removed_at IS NOT NULL "
            "AND card_msg_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM ck_trash x WHERE x.chat_id = ck_cards.chat_id "
            "AND x.msg_id = ck_cards.card_msg_id)"):
        await mod._trash(int(row["chat_id"]), int(row["card_msg_id"]), row["card_account"], "eyes", None)
    for row in await pool.fetch(
            "SELECT e.order_key, e.sup_chat, e.lives, t.delivered_msg_id, t.account_id FROM ck_eyes e "
            "JOIN outbound_tasks t ON t.id = e.fwd_task WHERE e.removed_at IS NOT NULL AND e.del_task IS NULL "
            "AND t.finished_at IS NOT NULL"):
        task = -1
        if row["delivered_msg_id"] is not None:
            task = await mod._outbox(OutboundDraft(
                chat_id=int(row["sup_chat"]), text="", rule="ck.eyes.delete", action="delete", priority=4,
                target_msg_id=int(row["delivered_msg_id"]), prefer_account=row["account_id"],
                dedup_key=f"cashcard:eyes:del:{row['order_key']}:{row['lives']}")) or -1
        await pool.execute("UPDATE ck_eyes SET del_task = $2 WHERE order_key = $1", row["order_key"], task)
