"""IF: the contract for other modules (D-ARCH-4) - the only file of informator another module imports.

The bot (BOT_informator.py) makes the dialog of «ℹ️ Informator ℹ️» of these: the draft (`store`), the numbers of players
(`players`), the texts (`text`). The mailing itself is sent by the module (IF_module.py).

A one-off text to one player (orders, D-ORDERS-28): `send_to_user` - the text once into the group info, then
`/send_to_user <TGID>` as an answer to it from the same account (the mechanics of a mailing to players, IF_module.py),
no mailing and no report; `cancel_send` takes back what has not gone yet.
"""

from __future__ import annotations

from typing import Any

from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.trace.codes import Reason
from autocash.modules.informator import IF_players as players
from autocash.modules.informator import IF_store as store
from autocash.modules.informator import IF_text as text
from autocash.modules.informator.IF_store import Group

NAME = "informator"
PENDING, DELIVERED = "pending", "delivered"
_FIELDS = "status, finished_at, delivered_msg_id, account_id, stage, reason_code"


async def _task(pool: Any, key: str) -> dict[str, Any] | None:
    row = await pool.fetchrow(f"SELECT {_FIELDS} FROM outbound_tasks WHERE dedup_key = $1", key)
    return dict(row) if row is not None else None


async def send_to_user(svc: Any, key: str, tg_id: int, body: str, *, priority: int = 6) -> str:
    """One step of a one-off send; call it again until it is not "pending". Idempotent: the tasks are
    `<key>:text` and `<key>:cmd`. Returns "pending", "delivered" (the command went) or "failed: <why>"."""
    if svc.outbox is None:
        return "failed: нет Outbox"
    pool = svc.db.pool
    sent = await _task(pool, f"{key}:text")
    if sent is None:
        chat = store.info_chat(svc)
        if chat is None:
            return "failed: нет группы info с аккаунтом пула"
        accounts = svc.accounts()
        users = sorted(a for a in svc.chats().get(chat, ([], None))[0] if accounts.get(a) == "user")
        if not users:
            return "failed: нет пользовательского аккаунта пула в группе info"
        await svc.outbox(OutboundDraft(chat_id=chat, text=body, rule="if.one.text", kind="notify", priority=priority,
                                       sender="user", via_account=users[0], dedup_key=f"{key}:text"), NAME)
        return PENDING
    if sent["finished_at"] is None:
        return PENDING
    if sent["status"] != "delivered" or sent["delivered_msg_id"] is None:
        return f"failed: текст не отправлен ({sent['reason_code'] or sent['status']})"
    cmd = await _task(pool, f"{key}:cmd")
    if cmd is None:
        chat = await pool.fetchval("SELECT chat_id FROM outbound_tasks WHERE dedup_key = $1", f"{key}:text")
        await svc.outbox(OutboundDraft(
            chat_id=int(chat), text=f"/send_to_user {int(tg_id)}", rule="if.one.command", kind="notify",
            priority=priority, sender="user", via_account=int(sent["account_id"]),
            reply_to=int(sent["delivered_msg_id"]), dedup_key=f"{key}:cmd"), NAME)
        return PENDING
    if cmd["finished_at"] is None:
        return PENDING
    if cmd["status"] != "delivered":
        return f"failed: команда не отправлена ({cmd['reason_code'] or cmd['status']})"
    return DELIVERED


async def cancel_send(pool: Any, key: str) -> bool:
    """The tasks of `send_to_user` not being sent now are cancelled. True: the command will never go out."""
    await pool.execute(
        "UPDATE outbound_tasks SET status = 'cancelled', reason_code = $2, finished_at = now(), "
        "cancelled_by = 'orders', wait_until = NULL "
        "WHERE dedup_key = ANY($1::text[]) AND finished_at IS NULL AND stage <> 'sending'",
        [f"{key}:text", f"{key}:cmd"], str(Reason.CANCELLED_BY_USER))
    cmd = await _task(pool, f"{key}:cmd")
    if cmd is not None:
        return cmd["finished_at"] is not None and cmd["status"] != "delivered"
    sent = await _task(pool, f"{key}:text")
    return sent is None or sent["finished_at"] is not None


__all__ = ["DELIVERED", "PENDING", "Group", "cancel_send", "players", "send_to_user", "store", "text"]
