"""orders: the kassas (кассы) - CassaID, names, registration (orders_readme.md «Кассы», D-ORDERS-20).

A DOP / WW group finds its kassa by name in PostgreSQL (the trigger `orders_kassas_cassa`, migration 014); a name no
kassa has makes a new kassa. Here: the card «новая касса» in `logs` for every kassa made that way, once.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from autocash.core import logcard
from autocash.core.logcard import Code
from autocash.core.outbox.OBX_tasks import OutboundDraft

if TYPE_CHECKING:
    from autocash.modules.api import Services

log = logging.getLogger(__name__)

ROLE = {"dop": "DOP", "ww": "WW"}


async def announce(svc: Services, module: str) -> int:
    """The card «новая касса» in `logs` for each kassa not announced yet; the number of cards made."""
    logs = svc.runtime().config.service_chats.logs
    if logs is None or svc.outbox is None:
        return 0
    pool = svc.db.pool
    rows = await pool.fetch(
        "SELECT c.cassa_id, orders_cassa_main(c.cassa_id) AS name, "
        "coalesce(json_agg(json_build_object('chat', k.chat_id, 'title', k.title, 'role', k.role) "
        "ORDER BY k.chat_id) FILTER (WHERE k.chat_id IS NOT NULL), '[]') AS groups "
        "FROM orders_cassa c LEFT JOIN orders_kassas k ON k.cassa_id = c.cassa_id "
        "WHERE c.announced_at IS NULL GROUP BY c.cassa_id ORDER BY c.cassa_id")
    for r in rows:
        text, entities = card(r["cassa_id"], r["name"], r["groups"]).render()  # D-LOG-1
        await svc.outbox(OutboundDraft(chat_id=logs, text=text, rule="cassa_new", kind="notify",
                                       entities=entities or None, dedup_key=f"{module}:cassa:{r['cassa_id']}"), module)
        await pool.execute("UPDATE orders_cassa SET announced_at = now() WHERE cassa_id = $1", r["cassa_id"])
        log.info("orders: a new kassa %s %r", r["cassa_id"], r["name"])
    return len(rows)


def card(cassa_id: int, name: str | None, groups: Any) -> logcard.Card:
    items = json.loads(groups) if isinstance(groups, str) else list(groups or [])
    c = logcard.card("Orders", ["Новая касса ", Code(str(cassa_id)), f" {name or '—'}"], logcard.NOTICE)
    for g in items:
        c.row(ROLE.get(str(g.get("role")), str(g.get("role"))), str(g.get("title") or "—"), Code(str(g.get("chat"))))
    c.row("", "Имя по названию группы; другая касса — добавить имя группы к ней")
    return c
