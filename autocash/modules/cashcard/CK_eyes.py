"""CK: 👀 on a request card -> the group `sup` (CK_readme.md, D-CK-6/7; customer 2026-12-04, 2026-12-08).

D-CK-7 (2026-12-08): any 👀 counts, whoever put it (the counts of every emoji of the update), on a request card in any
group of the pool; a withdrawal becomes a card too (no forward); the send and the delete have the priority
`sup_priority` (10). The lines below tell the first version.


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

from autocash.core.config.loader import bare_group_id
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.telegram.api import RawEvent
from autocash.modules.cashcard import CK_text as T
from autocash.modules.ticket_system import TS_contract as TS_flags

if TYPE_CHECKING:
    from autocash.modules.cashcard.CK_module import CashcardModule

log = logging.getLogger(__name__)

EYES = "👀"
SUP = "sup"


KASSA_OF_METHOD = (
    "SELECT k.kassa FROM (SELECT chat_id FROM orders_v_deposits WHERE method = $1 ORDER BY deposit_id DESC LIMIT 50) d "
    "JOIN orders_v_kassas k USING (chat_id) GROUP BY k.kassa ORDER BY count(*) DESC LIMIT 1")


async def kassa_of(pool: Any, method: str | None) -> str | None:
    """The kassa of a payment method: the usual kassa of the latest deposits with this method in orders, else the
    method itself («[PDF] Моментальная выдача QR 📱» -> «Favorit Cash»)."""
    if not method:
        return method
    # A kassa name is no method: the search below would read every deposit of orders and find nothing (8 s).
    if await pool.fetchval("SELECT 1 FROM orders_v_kassas WHERE kassa = $1 LIMIT 1", method):
        return method
    return await pool.fetchval(KASSA_OF_METHOD, method) or method


async def order_of(pool: Any, chat_id: int, msg_id: int) -> tuple[str, str] | None:
    """(order_key, kind) of a request card: a deposit (triangle or receipt) or a withdrawal; None - not a request."""
    dep = await pool.fetchval("SELECT deposit_id FROM orders_v_deposit_messages WHERE chat_id = $1 AND msg_id = $2 "
                              "AND kind IN ('request', 'receipt')", chat_id, msg_id)
    if dep is not None:
        return f"d:{dep}", "deposit"
    # One key for the twins of a basic group (a message per account, D-ORDERS-19): 👀 seen by two accounts is one
    # request, one card.
    main = await pool.fetchval("SELECT orders_ww_main(chat_id, msg_id) FROM orders_v_withdrawals WHERE chat_id = $1 "
                               "AND msg_id = $2", chat_id, msg_id)
    if main is not None:
        # The main of the twins moves when a copy with a smaller number is recorded later: a request already marked
        # keeps the key it was made with (D-CK-20, vqAH 2026-12-21).
        made = await pool.fetchval(
            "SELECT e.order_key FROM orders_v_withdrawals w "
            "JOIN ck_cards k ON k.src_chat = w.chat_id AND k.code = w.code "
            "JOIN ck_eyes e ON e.card_id = k.id AND e.kind = 'withdrawal' "
            "WHERE w.chat_id = $1 AND w.msg_id = $2 AND orders_ww_main(k.src_chat, k.src_msg) = $3 "
            "ORDER BY e.removed_at IS NULL DESC, e.created_at DESC LIMIT 1", chat_id, msg_id, main)
        return made or f"w:{chat_id}:{main}", "withdrawal"
    return None


ANYONE = 0  # the mark of a 👀 counted from the emoji of the message, whoever put it (D-CK-7)
HEART = "💔"  # on a deposit card: a failcheck (D-CK-15)
# The mark of a 💔 (whoever put it) is -<the account that saw it>, its order key f:<deposit_id>: an account takes off
# only its own mark, the card goes when no account sees a 💔 (an update of another account may come late, without
# the 💔 yet: 1561416, 2026-12-10, D-CK-17).
FAILCHECK = "failcheck"


async def on_reaction(mod: CashcardModule, ev: RawEvent) -> None:
    """The reactions of a group message changed: 🕊 on a failcheck card (D-CK-9); 👀 on a request card brings the
    request into `sup`, its removal takes it out (D-CK-6/7). With the counts of every emoji (`ev.emoji`) any 👀
    counts, whoever put it; without them - the own 👀 of the account (`my_reactions`)."""
    if ev.chat_id is None or ev.chat_id >= 0 or ev.msg_id is None:
        return
    if ev.emoji is not None and await _dove(mod, ev):
        return
    if ev.emoji is None and ev.my_reactions is None:
        return
    pool = mod.svc.db.pool
    found = await order_of(pool, ev.chat_id, ev.msg_id)
    if found is None:
        return
    key, kind = found
    if kind == "deposit" and ev.emoji is not None:
        await _heart(mod, ev, "f:" + key[2:])
    async with mod._lock:
        if ev.emoji is not None:
            if any(e == EYES and n > 0 for e, n in ev.emoji):
                await pool.execute(
                    "INSERT INTO ck_eyes_marks (chat_id, msg_id, account_id, order_key) VALUES ($1, $2, $3, $4) "
                    "ON CONFLICT DO NOTHING", ev.chat_id, ev.msg_id, ANYONE, key)
            else:  # no 👀 on the message at all: every mark of 👀 goes
                await pool.execute("DELETE FROM ck_eyes_marks WHERE chat_id = $1 AND msg_id = $2 AND account_id >= 0",
                                   ev.chat_id, ev.msg_id)
        elif ev.my_reactions is not None and EYES in ev.my_reactions:
            await pool.execute(
                "INSERT INTO ck_eyes_marks (chat_id, msg_id, account_id, order_key) VALUES ($1, $2, $3, $4) "
                "ON CONFLICT DO NOTHING", ev.chat_id, ev.msg_id, ev.account_id, key)
        else:
            await pool.execute("DELETE FROM ck_eyes_marks WHERE chat_id = $1 AND msg_id = $2 AND account_id = $3",
                               ev.chat_id, ev.msg_id, ev.account_id)
        await _apply(mod, key, kind, ev)
        await mod._sync()


async def _heart(mod: CashcardModule, ev: RawEvent, key: str) -> None:
    """💔 on a deposit card (the triangle or the receipt card), whoever put it: the deposit goes into the group
    failcheck as a card - one per deposit; every 💔 taken off - the card is deleted (D-CK-15)."""
    assert ev.emoji is not None and ev.chat_id is not None and ev.msg_id is not None
    pool = mod.svc.db.pool
    deposit = int(key[2:])
    async with mod._lock:
        if any(e == HEART and n > 0 for e, n in ev.emoji):
            await pool.execute(
                "INSERT INTO ck_eyes_marks (chat_id, msg_id, account_id, order_key) VALUES ($1, $2, $3, $4) "
                "ON CONFLICT DO NOTHING", ev.chat_id, ev.msg_id, -ev.account_id, key)
        else:
            await pool.execute("DELETE FROM ck_eyes_marks WHERE chat_id = $1 AND msg_id = $2 AND account_id = $3",
                               ev.chat_id, ev.msg_id, -ev.account_id)
        marks = int(await pool.fetchval("SELECT count(*) FROM ck_eyes_marks WHERE order_key = $1", key) or 0)
        row = await pool.fetchrow("SELECT * FROM ck_eyes WHERE order_key = $1", key)
        alive = row is not None and row["removed_at"] is None
        if marks and not alive:
            groups = [c for c in mod._groups(FAILCHECK) if await mod.enabled(c, FAILCHECK)]
            if not groups:
                log.info("CK: 💔 on %s — no group failcheck with Cashcard on", key)
                return
            chat = groups[0]
            if row is None and await pool.fetchval(
                    "SELECT 1 FROM ck_cards WHERE chat_id = $1 AND deposit_id = $2 AND removed_at IS NULL",
                    chat, deposit):
                card_id = None  # already there (a forwarded request): no second card, 💔 off deletes nothing
            elif row is not None and row["card_id"] is not None and await pool.fetchval(
                    "SELECT 1 FROM ck_cards WHERE id = $1 AND removed_at IS NULL", row["card_id"]):
                card_id = row["card_id"]  # it stayed with its outcome when the 💔 went (D-CK-24)
            else:
                card_id = await _deposit_card(mod, chat, deposit, ev, row, FAILCHECK)
            await pool.execute(
                "INSERT INTO ck_eyes (order_key, kind, sup_chat, src_chat, src_msg, src_account, card_id) "
                "VALUES ($1, 'deposit', $2, $3, $4, $5, $6) ON CONFLICT (order_key) DO UPDATE SET sup_chat = $2, "
                "src_chat = $3, src_msg = $4, src_account = $5, card_id = coalesce($6, ck_eyes.card_id), "
                "del_task = NULL, lives = ck_eyes.lives + 1, removed_at = NULL",
                key, chat, ev.chat_id, ev.msg_id, ev.account_id, card_id)
            await mod._journal(card_id, None, "heart_on", f"{key} by {ev.account_id}")
        elif not marks and alive and row is not None:
            await pool.execute("UPDATE ck_eyes SET removed_at = now() WHERE order_key = $1", key)
            if row["card_id"] is not None:  # one with a choice or an outcome stays (D-CK-24)
                await pool.execute("UPDATE ck_cards SET removed_at = now(), closed_at = coalesce(closed_at, now()) "
                                   "WHERE id = $1 AND NOT (buttons AND fc_state <> 'new')", row["card_id"])
            await mod._journal(row["card_id"], None, "heart_off", f"{key} by {ev.account_id}")
        else:
            return
        await mod._sync()


async def _dove(mod: CashcardModule, ev: RawEvent) -> bool:
    """🕊 on a failcheck card: inactive (closed, struck on the board); taken back: active again (D-CK-9).
    True - the message is a failcheck card."""
    assert ev.emoji is not None and ev.chat_id is not None
    pool = mod.svc.db.pool
    card = await pool.fetchrow("SELECT id, dove_at, closed_by, buttons FROM ck_cards "
                               "WHERE chat_id = $1 AND card_msg_id = $2 "
                               "AND role = 'failcheck'", ev.chat_id, ev.msg_id)
    if card is None:
        return False
    if card["buttons"]:
        return True  # the outcome is set by the buttons and on the site: 🕊 means nothing (D-CK-24)
    dove = any(T.is_dove(e) and n > 0 for e, n in ev.emoji)
    async with mod._lock:
        if dove and card["dove_at"] is None:
            await pool.execute("UPDATE ck_cards SET dove_at = now(), closed_at = coalesce(closed_at, now()) "
                               "WHERE id = $1", card["id"])
            await credited(pool, int(card["id"]), True)
            await mod._journal(int(card["id"]), None, "dove", f"seen by {ev.account_id}")
        elif not dove and card["dove_at"] is not None:
            await pool.execute("UPDATE ck_cards SET dove_at = NULL, closed_at = CASE WHEN closed_by IS NULL THEN NULL "
                               "ELSE closed_at END WHERE id = $1", card["id"])
            if card["closed_by"] is None:
                await credited(pool, int(card["id"]), False)
            await mod._journal(int(card["id"]), None, "dove_off", f"seen by {ev.account_id}")
        else:
            return True
        await mod._sync()
    return True


async def credited(pool: Any, card_id: int, on: bool, who: int | None = None) -> None:
    """The way of before the buttons (🕊, «+»): the state of the failcheck goes with it, for the site (D-CK-24)."""
    if on:
        await pool.execute("UPDATE ck_cards SET fc_prev = NULL, fc_state = 'done', final_at = now(), final_by = $2 "
                           "WHERE id = $1 AND fc_state <> 'done'", card_id, who)
    else:
        await pool.execute("UPDATE ck_cards SET fc_state = CASE WHEN fc_kind IS NULL THEN 'new' ELSE 'chosen' END, "
                           "final_at = NULL, final_by = NULL WHERE id = $1", card_id)


async def _order_kassa(mod: CashcardModule, kind: str, key: str) -> str | None:
    """The kassa of the request, as its card shows it: the kassa in orders, else by the method (D-CK-10)."""
    pool = mod.svc.db.pool
    if kind == "deposit":
        row = await pool.fetchrow(
            "SELECT k.kassa, d.method FROM orders_v_deposits d LEFT JOIN orders_v_kassas k ON k.chat_id = d.chat_id "
            "WHERE d.deposit_id = $1", int(key[2:]))
    else:
        chat, msg = (int(x) for x in key[2:].split(":"))
        row = await pool.fetchrow(
            "SELECT k.kassa, w.method FROM orders_v_withdrawals w LEFT JOIN orders_v_kassas k ON k.chat_id = w.chat_id "
            "WHERE w.chat_id = $1 AND w.msg_id = $2", chat, msg)
    if row is None:
        return None
    return (row["kassa"] if mod.cfg().kassa_from_orders else None) or await kassa_of(pool, row["method"])


async def sup_kassas(mod: CashcardModule) -> dict[int, list[str]]:
    """The groups sup of kassas (`/grole <ID> sup <КАССА> …`, D-RM-29, D-RM-34): marked chat id -> its kassas."""
    rows = await mod.svc.db.pool.fetch("SELECT group_tg_id, kassa FROM rm_v_sup_kassas ORDER BY group_tg_id, pos")
    bound: dict[int, list[str]] = {}
    for r in rows:
        bound.setdefault(int(r["group_tg_id"]), []).append(str(r["kassa"]))
    return {c: bound[bare_group_id(c)] for c in mod._groups(SUP) if bare_group_id(c) in bound}


async def _sup_group(mod: CashcardModule, kassa: str | None) -> int | None:
    """The sup of the kassa of the request if it has one, else the common sup (the first one without a kassa)."""
    groups = mod._groups(SUP)
    kassas = await sup_kassas(mod)
    if kassa:
        own = [c for c, names in kassas.items() if kassa.lower() in (k.lower() for k in names)]
        if own:
            return own[0]
    common = [c for c in groups if c not in kassas]
    return common[0] if common else None


async def _apply(mod: CashcardModule, key: str, kind: str, ev: RawEvent) -> None:
    pool = mod.svc.db.pool
    marks = int(await pool.fetchval("SELECT count(*) FROM ck_eyes_marks WHERE order_key = $1", key) or 0)
    # 👀 = a manual appeal about the order: Ticket System keeps the flag of the order (D-TS-16).
    await TS_flags.mark(pool, key, TS_flags.MANUAL, "eyes", on=bool(marks))
    row = await pool.fetchrow("SELECT * FROM ck_eyes WHERE order_key = $1", key)
    alive = row is not None and row["removed_at"] is None
    if marks and not alive:
        sup = await _sup_group(mod, await _order_kassa(mod, kind, key))
        if sup is None or not await mod.enabled(sup, SUP):
            log.info("CK: 👀 on %s — no group sup with Cashcard on", key)
            return
        fwd_task = None  # withdrawals were forwarded before D-CK-7; now every request is a card
        if kind == "deposit":
            card_id = await _deposit_card(mod, sup, int(key[2:]), ev, row)
        else:
            card_id = await _withdrawal_card(mod, sup, key, ev, row)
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


async def _deposit_card(mod: CashcardModule, sup: int, deposit: int, ev: RawEvent, row: Any,
                        role: str = SUP) -> int | None:
    """A card of Cashcard for the deposit: from the text of its newest card in the kassa (the receipt card when
    there is one), else from orders. A card taken out before comes back as a new message."""
    back = await _back(mod, row)
    if back is not None:
        return back
    pool = mod.svc.db.pool
    text = await pool.fetchval(
        "SELECT m.text FROM orders_v_deposit_messages d "
        "JOIN messages m ON m.chat_id = d.chat_id AND m.msg_id = d.msg_id "
        "WHERE d.deposit_id = $1 AND d.kind IN ('request', 'receipt') AND m.text IS NOT NULL "
        "ORDER BY d.kind = 'receipt' DESC, m.version DESC LIMIT 1", deposit)
    parsed = json.loads(await pool.fetchval("SELECT orders_parse($1::text, NULL)::text", text) or "{}") if text else {}
    dep = await pool.fetchrow(
        "SELECT d.tg_id, d.mel_id, d.user_name, coalesce(d.receipt_amount, d.amount) AS amount, d.method, k.kassa "
        "FROM orders_v_deposits d LEFT JOIN orders_v_kassas k ON k.chat_id = d.chat_id WHERE d.deposit_id = $1",
        deposit)
    tg = parsed.get("tg_id") or (dep["tg_id"] if dep is not None else None)
    kassa = (dep["kassa"] if dep is not None and mod.cfg().kassa_from_orders else None) or await kassa_of(
        pool, parsed.get("method") or (dep["method"] if dep is not None else None))
    reason = None
    if role == FAILCHECK:  # the 15 minutes are written into a later version of the triangle (D-CK-15)
        every = await pool.fetch(
            "SELECT m.text FROM orders_v_deposit_messages d JOIN messages m ON m.chat_id = d.chat_id "
            "AND m.msg_id = d.msg_id WHERE d.deposit_id = $1 AND m.text IS NOT NULL", deposit)
        reason = T.auto_reason("\n".join(r["text"] for r in every), mod.cfg().auto_reasons)
    card_id: int | None = await pool.fetchval(
        "INSERT INTO ck_cards (chat_id, role, src_msg_id, src_account, author, deposit_id, mel_id, tg_id, tg_name, "
        "deposits_ok, kassa, amount, src_chat, src_msg, reason, buttons) VALUES ($1, $13, $2, $3, $3, $4, $5, $6, $7, "
        "$8, $9, $10, $11, $12, $14, $15) "
        "ON CONFLICT (chat_id, src_msg_id) DO NOTHING RETURNING id",
        sup, -deposit, ev.account_id, deposit,
        parsed.get("mel_id") or (dep["mel_id"] if dep is not None else None),
        int(str(tg)) if str(tg or "").isdigit() else None,
        parsed.get("name") or parsed.get("username") or (dep["user_name"] if dep is not None else None),
        T.deposits_ok(text) if text else None, kassa,
        parsed.get("amount") or (dep["amount"] if dep is not None else None), ev.chat_id, ev.msg_id,
        role, reason, role == FAILCHECK and mod.buttons_on())
    return card_id


async def _back(mod: CashcardModule, row: Any) -> int | None:
    """A card taken out before comes back as a new message."""
    if row is None or row["card_id"] is None:
        return None
    back: int | None = await mod.svc.db.pool.fetchval(
        "UPDATE ck_cards SET removed_at = NULL, closed_at = NULL, closed_by = NULL, card_task = NULL, "
        "card_msg_id = NULL, card_account = NULL, edit_task = NULL, plain = NULL, posted_at = NULL, "
        "edits = edits + 1, created_at = now(), fc_state = 'new', fc_kind = NULL, fc_prev = NULL, chosen_at = NULL, "
        "chosen_by = NULL, final_at = NULL, final_by = NULL, buttons = role = 'failcheck' AND $2 "
        "WHERE id = $1 RETURNING id", row["card_id"], mod.buttons_on())
    return back


async def _withdrawal_card(mod: CashcardModule, sup: int, key: str, ev: RawEvent, row: Any) -> int | None:
    """A card of Cashcard for a withdrawal (D-CK-7), from orders; its link - the withdrawal card in the kassa."""
    back = await _back(mod, row)
    if back is not None:
        return back
    pool = mod.svc.db.pool
    _, chat, msg = key.split(":")
    w = await pool.fetchrow(
        "SELECT w.tg_id, w.mel_id, w.user_name, w.amount, w.method, w.code, k.kassa FROM orders_v_withdrawals w "
        "LEFT JOIN orders_v_kassas k ON k.chat_id = w.chat_id WHERE w.chat_id = $1 AND w.msg_id = $2",
        int(chat), int(msg))
    if w is None:
        return None
    kassa = (w["kassa"] if mod.cfg().kassa_from_orders else None) or w["method"]
    # A key of its own among the cards of the group: below every deposit key (-deposit_id).
    src_key = -(10**15 + (abs(int(chat)) % 10**6) * 10**9 + int(msg))
    card_id: int | None = await pool.fetchval(
        "INSERT INTO ck_cards (chat_id, role, kind, src_msg_id, src_account, author, mel_id, tg_id, tg_name, kassa, "
        "amount, code, src_chat, src_msg) VALUES ($1, 'sup', 'withdrawal', $2, $3, $3, $4, $5, $6, $7, $8, $9, $10, "
        "$11) ON CONFLICT (chat_id, src_msg_id) DO NOTHING RETURNING id",
        sup, src_key, ev.account_id, w["mel_id"], w["tg_id"], w["user_name"], kassa, w["amount"], w["code"],
        int(chat), int(msg))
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
                chat_id=int(row["sup_chat"]), text="", rule="ck.eyes.delete", action="delete",
                priority=mod.cfg().sup_priority,
                target_msg_id=int(row["delivered_msg_id"]), prefer_account=row["account_id"],
                dedup_key=f"cashcard:eyes:del:{row['order_key']}:{row['lives']}")) or -1
        await pool.execute("UPDATE ck_eyes SET del_task = $2 WHERE order_key = $1", row["order_key"], task)
