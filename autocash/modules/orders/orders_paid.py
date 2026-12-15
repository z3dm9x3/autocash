"""orders: the sweep of the paid withdrawals - 💯 on the card (orders_readme.md, D-ORDERS-16; customer 2026-12-02).

The matching of orders_match runs by itself every `paid_sweep_s`: the groups (kassa + requisite) of the withdrawals
with «✅ Успех» not yet paid, touched since the last pass (a withdrawal or a deposit of that kassa and requisite
changed), are walked again. A group paid in full (the paying deposits reach its sum) gets the reaction 💯 on every
card of it, through the Outbox with the priority `paid_priority` (8: low), and a row in orders_paid - once: the
result of a withdrawal never changes in the WW groups (customer), so a 💯 is never taken back.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from autocash.core.config.loader import bare_group_id
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.modules.orders import orders_match

log = logging.getLogger(__name__)

MSK = ZoneInfo("Europe/Moscow")
LOG_ROLE = "wwlogs"  # the group of the log of the closed withdrawals (D-ORDERS-17)

OVERLAP = timedelta(seconds=60)  # a row committed late with an earlier updated_at is still seen


async def _keys(db: Any, start: Any, mark: Any) -> set[tuple[str, str]]:
    """The (kassa, requisite) of the unpaid withdrawals with «✅ Успех»; after the first pass only those touched."""
    rows = await db.fetch(
        "SELECT DISTINCT k.kassa, orders_req_norm(w.requisites) AS req, max(w.updated_at) OVER "
        "(PARTITION BY k.kassa, orders_req_norm(w.requisites)) AS touched "
        "FROM orders_withdrawals w JOIN orders_kassas k ON k.chat_id = w.chat_id "
        "WHERE w.result = ANY($1::text[]) AND w.message_date >= $2 AND orders_req_norm(w.requisites) IS NOT NULL "
        "AND w.msg_id = orders_ww_main(w.chat_id, w.msg_id) "
        "AND NOT EXISTS (SELECT 1 FROM orders_paid p WHERE p.chat_id = w.chat_id AND p.msg_id = w.msg_id)",
        list(orders_match.SUCCESS), start)
    if mark is None:
        return {(r["kassa"], r["req"]) for r in rows}
    changed = {(r["kassa"], r["req"]) for r in await db.fetch(
        "SELECT DISTINCT k.kassa, orders_req_norm(d.requisite) AS req FROM orders_deposits d "
        "JOIN orders_kassas k ON k.chat_id = d.chat_id WHERE d.updated_at >= $1 AND d.requisite IS NOT NULL", mark)}
    return {(r["kassa"], r["req"]) for r in rows if r["touched"] >= mark or (r["kassa"], r["req"]) in changed}


async def sweep(svc: Any, module: str, cfg: Any) -> int:
    """One pass; returns the number of withdrawals found paid now. `cfg`: OrdersConfig (paid_*)."""
    db = svc.db.pool
    start = await orders_match.since(db)
    if start is None:
        return 0
    now = await db.fetchval("SELECT now()")
    mark = await db.fetchval("SELECT last_at FROM orders_paid_sweep WHERE id = 1")
    found = 0
    for kassa, req in sorted(await _keys(db, start, mark)):
        for group in await orders_match.groups_of(db, kassa, req, start):
            if not group.full:
                continue
            for card in group.cards:
                if await db.fetchval("SELECT 1 FROM orders_paid WHERE chat_id = $1 AND msg_id = $2",
                                     card.chat_id, card.msg_id):
                    continue
                old = cfg.paid_log_from is not None and card.at < cfg.paid_log_from
                await react(svc, module, card.chat_id, card.msg_id, cfg.paid_reaction,
                            cfg.paid_old_priority if old else cfg.paid_priority)
                if not old:  # the backfill of the old ones: only the 💯 (D-ORDERS-22)
                    await _log(svc, module, cfg, card, kassa, group.paying, group.closed_at)
                await db.execute(
                    "INSERT INTO orders_paid (chat_id, msg_id, kassa, req, amount, paid, deposit_ids, closed_at) "
                    "VALUES ($1, $2, $3, $4, $5, $6, $7, $8) ON CONFLICT DO NOTHING", card.chat_id, card.msg_id,
                    kassa, req, group.amount, group.paid, group.paying, group.closed_at)
                found += 1
    await db.execute("UPDATE orders_paid_sweep SET last_at = $1 WHERE id = 1", now - OVERLAP)
    if found:
        log.info("orders: %d withdrawals found paid", found)
    return found


async def react(svc: Any, module: str, chat_id: int, msg_id: int, reaction: str, priority: int,
                key: str = "paid") -> None:
    """A reaction on a card of a kassa group (💯 of a paid withdrawal; 👀 of a hold, Autosup)."""
    # A basic group numbers its messages per account: the account that has the card reacts (a supergroup: any).
    account = None
    if not str(chat_id).startswith("-100"):
        account = await svc.db.pool.fetchval(
            "SELECT account_id FROM messages WHERE chat_id = $1 AND msg_id = $2 LIMIT 1", chat_id, msg_id)
    await svc.outbox(OutboundDraft(
        chat_id=chat_id, text=reaction, rule="orders_paid", kind="notify", action="react", target_msg_id=msg_id,
        via_account=int(account) if account is not None else None, priority=priority,
        dedup_key=f"orders:{key}:{chat_id}:{msg_id}"), module)


def _link(chat_id: int, msg_id: int) -> str | None:
    """A link to a message of a supergroup; a basic group has none."""
    return f"https://t.me/c/{bare_group_id(chat_id)}/{msg_id}" if str(chat_id).startswith("-100") else None


def _utf16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def duration(seconds: float) -> str:
    """3 д 4 ч · 2 ч 5 мин · 12 мин · <1 мин (as on the boards of the tickets)."""
    s = max(0, int(seconds))
    days, rest = divmod(s, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return f"{days} д {hours} ч"
    if hours:
        return f"{hours} ч {minutes} мин"
    return f"{minutes} мин" if minutes else "<1 мин"


def money(amount: Any) -> str:
    return f"{Decimal(str(amount)):.2f}" if amount is not None else "—"


async def _log(svc: Any, module: str, cfg: Any, card: orders_match.Card, kassa: str, paying: list[int],
               closed_at: datetime | None = None) -> None:
    """The card of a closed withdrawal in the group wwlogs, in the form of the cards of sup / failcheck (customer
    2026-12-15, D-ORDERS-24): MelID, TGID, Вывод, Касса, Заявка (its code - a link to the card of the withdrawal),
    Сумма, Чеки (the paying deposits - links to the cards with the receipt, else the triangle; a basic group has no
    links), Закрыта: dd.mm HH:MM (how long after the request). One per card (D-ORDERS-17)."""
    rt = svc.runtime()
    groups = sorted(c for c in svc.chats() if c < 0 and rt.group_role(c) == LOG_ROLE)
    if not groups or not paying:
        return
    pool = svc.db.pool
    rows = await pool.fetch(
        "SELECT DISTINCT ON (deposit_id) deposit_id, chat_id, msg_id FROM orders_deposit_messages "
        "WHERE deposit_id = ANY($1::bigint[]) AND kind IN ('receipt', 'request') "
        "ORDER BY deposit_id, kind = 'receipt' DESC, message_date DESC", paying)
    where = {int(r["deposit_id"]): (int(r["chat_id"]), int(r["msg_id"])) for r in rows}
    name = (await pool.fetchval("SELECT user_name FROM orders_withdrawals WHERE chat_id = $1 AND msg_id = $2",
                                card.chat_id, card.msg_id) or "").strip()
    entities: list[dict[str, Any]] = []
    text = ""

    def add(part: str, url: str | None = None) -> None:
        nonlocal text
        if url is not None:
            entities.append({"_": "MessageEntityTextUrl", "offset": _utf16(text), "length": _utf16(part),
                             "url": url})
        text += part

    add(f"MelID: {card.mel_id or '—'}\n")
    add(f"TGID: {card.tg_id if card.tg_id is not None else '—'}" + (f" @{name.lstrip('@')}" if name else "") + "\n")
    add(f"Вывод\nКасса: {kassa or '—'}\nЗаявка: ")
    add(card.code or "—", _link(card.chat_id, card.msg_id))
    add(f"\nСумма: {money(card.amount)}\nЧеки: ")
    for i, dep in enumerate(paying):
        if i:
            add(", ")
        add(str(dep), _link(*where[dep]) if dep in where else None)
    if closed_at is not None:
        add(f"\nЗакрыта: {closed_at.astimezone(MSK):%d.%m %H:%M} "
            f"({duration((closed_at - card.at).total_seconds())})")
    await svc.outbox(OutboundDraft(
        chat_id=groups[0], text=text, entities=entities or None, rule="orders_paid_log", kind="notify",
        priority=cfg.paid_log_priority, dedup_key=f"orders:paid_log:{card.chat_id}:{card.msg_id}"), module)
