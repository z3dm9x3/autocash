"""orders: the live intake of the groups dop and ww (orders_readme.md, D-ORDERS-11).

The sorter types the messages of the platform bot in the groups with the role dop / ww (the template of their
role, `defaults.template_by_role`): a card - `orders.card`, an answer «Реквизиты успешно отправлены …» or
«✅ Реквизиты выданы» - `orders.requisite`. Groups without these roles are not read at all.

- A card goes through orders_take_card - the same SQL as Silent Seeker uses, so the scan and the live intake give
  the same result; an older version never replaces a newer one. An edit of a card comes as a new version of the
  message (pushed by Telegram), it is taken the same way. A forwarded copy is not a card.
- The person of a card (ID) is a user: written to rm_users once (source cards, D-RM-18); his pair TGID - MelID
  goes to the players at once (active, or staff for the personnel).
- A requisite: the cashier is the sender of the message the bot answered (read from `messages`, no call to
  Telegram); the request card is the message the cashier answered. The cashier gets the role casher if he has no
  role or `user` and no PlayerID (D-ORDERS-10, D-RM-18); the change is told to `logs`.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from autocash.core import logcard
from autocash.core.alerts import as_card
from autocash.core.config.loader import bare_group_id
from autocash.core.directory import CASHER_POLYGON, NOT_PLAYERS, POLYGON, USER, USERS
from autocash.modules.players import players_store

if TYPE_CHECKING:
    from autocash.core.record import MessageRecord
    from autocash.modules.api import Services

log = logging.getLogger(__name__)

CARD = "orders.card"
REQUISITE = "orders.requisite"
# media_type of the core -> the name orders keep (as Telethon calls the media of a message)
MEDIA = {"photo": "MessageMediaPhoto", "document": "MessageMediaDocument", "pdf": "MessageMediaDocument"}


def media_name(media_type: str | None) -> str | None:
    if not media_type:
        return None
    return MEDIA.get(media_type, media_type)


async def _message(svc: Services, rec: MessageRecord) -> Any:
    """What the record does not carry: the attachment, its file, whether it is forwarded, the edit time."""
    return await svc.db.pool.fetchrow(
        "SELECT media_type, file_name, forwarded, edit_date FROM messages WHERE trace_id = $1::uuid "
        "ORDER BY ingest_id DESC LIMIT 1", rec.trace_id)


async def take_card(svc: Services, rec: MessageRecord, bots: set[int]) -> dict[str, Any] | None:
    row = await _message(svc, rec)
    if row is not None and row["forwarded"]:
        return None  # a copy, not the card of the bot
    date = datetime.fromtimestamp(rec.msg_date, UTC)
    pool = svc.db.pool
    async with pool.acquire() as conn, conn.transaction():
        raw = await conn.fetchval(
            "SELECT orders_take_card($1, $2, $3, $4, $5, $6, $7, $8, $9, 'live', $10)",
            rec.chat_id, rec.msg_id, rec.sender_id, rec.reply_to, date, row["edit_date"] if row else None,
            media_name(row["media_type"]) if row else None, row["file_name"] if row else None, rec.text,
            rec.trace_id)
        if raw is None:
            return None
        await _kassa(conn, rec.chat_id)
    f: dict[str, Any] = raw if isinstance(raw, dict) else json.loads(raw)
    await _person(svc, f, rec, date, bots)
    return f


async def _kassa(conn: Any, chat_id: int) -> None:
    """A group that got its role after the kassas were filled: its kassa by its title (D-ORDERS-9)."""
    await conn.execute(
        "INSERT INTO orders_kassas (chat_id, title, kassa, role) "
        "SELECT $1, g.title, orders_kassa_name(g.title), g.role FROM rm_groups g WHERE g.group_tg_id = $2 "
        "ON CONFLICT (chat_id) DO NOTHING", chat_id, bare_group_id(chat_id))


async def _person(svc: Services, f: dict[str, Any], rec: MessageRecord, date: datetime, bots: set[int]) -> None:
    """The person of the card is a user (once); his pair TGID - MelID goes to the players at once."""
    tg = str(f.get("tg_id") or "")
    if not tg.isdigit() or int(tg) in bots:
        return
    tg_id = int(tg)
    pool = svc.db.pool
    directory = svc.runtime().directory
    async with pool.acquire() as conn, conn.transaction():
        added = await conn.fetchval(
            "INSERT INTO rm_users (tg_id, role, source, username) VALUES ($1, 'user', 'cards', $2) "
            "ON CONFLICT (tg_id) DO NOTHING RETURNING tg_id", tg_id, f.get("username"))
        if added is not None:
            await conn.execute("INSERT INTO rm_history (author, entity, tg_id, before, after) "
                               "VALUES (NULL, 'user', $1, NULL, 'user')", tg_id)
        if f.get("name") or f.get("username"):
            await players_store.note_name(conn, tg_id, f.get("username"), f.get("name"))
    if added is not None:
        directory.set_user(tg_id, USER)
    mel = str(f.get("mel_id") or "").strip()
    if mel and mel.strip("0"):  # «ID: 0» of a card made by the personnel is no account (D-ORDERS-15)
        kind = "ww" if f.get("kind") == "withdrawal" else "dep"
        await players_store.add_link(pool, tg_id, mel, source=f"cards:{kind}", ref=f"{rec.chat_id}:{rec.msg_id}",
                                     staff=directory.user_role(tg_id) in NOT_PLAYERS, at=date)


async def take_requisite(svc: Services, rec: MessageRecord, bots: set[int], integration: tuple[str, ...]) -> int:
    """An answer of the bot about an issued requisite; returns how many requisites were new (0 or 1)."""
    row = await _message(svc, rec)
    if (row is not None and row["forwarded"]) or rec.reply_to is None:
        return 0
    date = datetime.fromtimestamp(rec.msg_date, UTC)
    issue: dict[str, Any] = {"msg": rec.msg_id, "date": date.isoformat(), "text": rec.text}
    pool = svc.db.pool
    cashier: int | None = None
    if rec.text.lstrip().startswith(integration):
        issue |= {"kind": "integration", "card_msg": rec.reply_to}
    else:
        answered = await pool.fetchrow(
            "SELECT sender_id, reply_to FROM messages WHERE chat_id = $1 AND msg_id = $2 AND scope_id IN (0, $3) "
            "ORDER BY version LIMIT 1", rec.chat_id, rec.reply_to, rec.scope_id)
        issue["kind"] = "cashier"
        if answered is not None and answered["sender_id"] is not None and answered["sender_id"] not in bots:
            cashier = int(answered["sender_id"])
            issue |= {"cashier": cashier, "cashier_msg": rec.reply_to, "card_msg": answered["reply_to"]}
    new: int = await pool.fetchval("SELECT orders_add_requisites($1, $2::jsonb, 'live')", rec.chat_id,
                                   json.dumps([issue], ensure_ascii=False))
    if cashier is not None:
        await _cashier(svc, cashier, rec.chat_id)
    return new


async def _cashier(svc: Services, tg_id: int, chat_id: int) -> None:
    """casher for a person with no role or `user` and no PlayerID; a user with a PlayerID - only by hand.
    In a group of Polygon: casher_polygon for a person who is not personnel, PlayerID or not (D-RM-22)."""
    pool = svc.db.pool
    polygon = svc.runtime().group_role(chat_id) == POLYGON
    role = CASHER_POLYGON if polygon else "casher"
    async with pool.acquire() as conn, conn.transaction():
        before = await conn.fetchval("SELECT role FROM rm_users WHERE tg_id = $1 FOR UPDATE", tg_id)
        if before is not None and before not in USERS:  # user_vip is the same as user (D-RM-20)
            return
        if not polygon and await conn.fetchval(
                "SELECT 1 FROM players_links WHERE tg_id = $1 AND state = 'active' LIMIT 1", tg_id):
            return
        await conn.execute(
            "INSERT INTO rm_users (tg_id, role, source) VALUES ($1, $2, 'requisites') "
            "ON CONFLICT (tg_id) DO UPDATE SET role = $2, updated_at = now()", tg_id, role)
        await conn.execute("INSERT INTO rm_history (author, entity, tg_id, before, after) "
                           "VALUES (NULL, 'user', $1, $2, $3)", tg_id, before, role)
        kassa = await conn.fetchval("SELECT coalesce(kassa, title) FROM orders_kassas WHERE chat_id = $1", chat_id)
    svc.runtime().directory.set_user(tg_id, role)
    svc.notify(as_card(
        f"orders: кассир {tg_id} — выдал реквизит в кассе {kassa or chat_id}; роль {before or 'нет'} → {role}",
                       logcard.INFO))
