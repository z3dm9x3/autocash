"""orders: the banks players write in their withdrawals (orders_readme.md, D-ORDERS-13).

A bank is a canonical bank and its aliases (orders_banks, orders_bank_aliases; 008_banks_match.sql). The bank of a
new withdrawal card (live intake) without an alias becomes a new bank of its own, and `logs` gets
«orders: обнаружен новый банк «тьанк». Записать алиас?». A person's answer to that message with any alias of a
known bank («тбанк») makes the new bank an alias of that bank - everything written with it counts as that bank
from then on (the bank of a card is found through its alias when it is read, so nothing is rewritten). Until the
answer the new bank counts as a bank of its own. /orders banklist lists the banks without their aliases.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from autocash.core import logcard
from autocash.core.alerts import as_card
from autocash.core.outbox.OBX_tasks import OutboundDraft

if TYPE_CHECKING:
    from autocash.core.record import MessageRecord
    from autocash.modules.api import Services

log = logging.getLogger(__name__)

NAME = "orders"
NOTICE = ("orders: Новый банк — «{bank}»\n"
          "ответьте на это сообщение названием банка из /orders banklist, чтобы записать алиас")
MERGED = "orders: «{bank}» записан алиасом банка {target}."
UNKNOWN_ALIAS = "orders: «{alias}» — не алиас известного банка; «{bank}» остаётся новым банком."


async def note_withdrawal(svc: Services, f: dict[str, Any], chat_id: int, msg_id: int, cfg: Any) -> None:
    """The bank of a live withdrawal card: a text without an alias -> a new bank and its notice in `logs`."""
    bank = str(f.get("bank") or "").strip()
    if not bank:
        return
    pool = svc.db.pool
    raw = await pool.fetchval("SELECT orders_bank_note($1, $2, $3)", bank, chat_id, msg_id)
    got: dict[str, Any] | None = json.loads(raw) if isinstance(raw, str) else raw
    if not got or not got.get("new"):
        return
    bank_id = int(got["bank_id"])
    logs = svc.runtime().config.service_chats.logs
    if logs is None or svc.outbox is None:
        log.info("orders: a new bank %r (%s), no group logs to ask about it", bank, bank_id)
        return
    text, entities = as_card(cfg.bank_new_text.format(bank=bank), logcard.NOTICE).render()  # D-LOG-1
    task = await svc.outbox(OutboundDraft(chat_id=logs, text=text, rule="bank_new", kind="notify",
                                          entities=entities or None, dedup_key=f"{NAME}:bank:{bank_id}"), NAME)
    if task is not None:
        await pool.execute("UPDATE orders_banks SET notice_task = $2 WHERE bank_id = $1", bank_id, task)


async def answer(svc: Services, rec: MessageRecord, cfg: Any) -> bool:
    """A reply in `logs`: an answer to a notice of a new bank -> an alias. False: not an answer to a notice."""
    pool = svc.db.pool
    bank = await pool.fetchrow(
        "SELECT b.bank_id, b.name, b.state FROM orders_banks b JOIN outbound_tasks t ON t.id = b.notice_task "
        "WHERE t.chat_id = $1 AND t.delivered_msg_id = $2", rec.chat_id, rec.reply_to)
    if bank is None:
        return False
    alias = (rec.text or "").strip()
    logs = rec.chat_id
    if bank["state"] != "new":
        return True  # answered already
    target = await pool.fetchval("SELECT orders_bank_merge($1, $2, $3)", bank["bank_id"], alias, rec.sender_id)
    if target is None:
        text = cfg.bank_unknown_text.format(alias=alias, bank=bank["name"])
        key = f"{NAME}:bank:{bank['bank_id']}:unknown:{rec.msg_id}"
    else:
        name = await pool.fetchval("SELECT name FROM orders_banks WHERE bank_id = $1", target)
        text = cfg.bank_merged_text.format(bank=bank["name"], target=name)
        key = f"{NAME}:bank:{bank['bank_id']}:merged"
        log.info("orders: bank %r (%s) -> alias of %s (%s) by %s", bank["name"], bank["bank_id"], name, target,
                 rec.sender_id)
    if svc.outbox is not None:
        await svc.outbox(OutboundDraft(chat_id=logs, text=text, rule="bank_alias", kind="notify", reply_to=rec.msg_id,
                                       dedup_key=key), NAME)
    return True


async def banklist(db: Any) -> str:
    """The banks players wrote: canonical and new (not answered yet), without aliases; with the number of
    withdrawal cards of each."""
    rows = await db.fetch(
        "WITH w AS (SELECT orders_bank_key(bank) AS k, count(*) AS n FROM orders_withdrawals "
        "           WHERE bank IS NOT NULL GROUP BY 1) "
        "SELECT coalesce(b.merged_into, b.bank_id) AS id, sum(w.n) AS n FROM w "
        "JOIN orders_bank_aliases a ON a.alias = w.k JOIN orders_banks b ON b.bank_id = a.bank_id GROUP BY 1")
    counts = {int(r["id"]): int(r["n"]) for r in rows}
    banks = await db.fetch("SELECT bank_id, name, state FROM orders_banks WHERE state IN ('known', 'new') "
                           "ORDER BY state, name")
    known = [b for b in banks if b["state"] == "known" and counts.get(int(b["bank_id"]))]
    new = [b for b in banks if b["state"] == "new"]
    known.sort(key=lambda b: -counts[int(b["bank_id"])])
    lines = [f"Банки в выводах игроков: {len(known)}"]
    lines += [f"• {b['name']} — {counts[int(b['bank_id'])]}" for b in known]
    if new:
        lines.append(f"\nНовые, ждут алиаса: {len(new)}")
        lines += [f"• {b['name']} — {counts.get(int(b['bank_id']), 0)}" for b in new]
    return "\n".join(lines)
