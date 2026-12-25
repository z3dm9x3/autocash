"""AS 1.5: the contract for other modules (TZ-15, D-ARCH-4) - the only file of Autosup 1.5 another module imports. The
same functions as in the contract of Autosup 1.0 over the data of 1.5, without the test drive (it is in 1.0). Nobody
uses it yet: the bot, botsup and the templates of orders stay on 1.0 (D-AS-54).

The chats «user + account» (D-AS-55): `chat_of`, `find_chats`; the processing tells them `set_pinned`, `add_redirect`.

Read: the views as15_v_appeals, as15_v_messages, as15_v_categories, as15_v_case_types, as15_v_stages, as15_v_debug,
as15_v_chats, as15_v_chat_appeals, as15_v_chat_messages.
"""

from typing import Any

from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.trace.codes import Reason
from autocash.modules.autosup_1_5.AS_api import (
    CHANNELS,
    AppealOpen,
    Channel,
    active_bot,
    bind,
    bound,
    channel,
    close_bot,
    debug_as,
    debug_off,
    debug_on,
    open_bot,
    push_stack,
    set_stack,
    take_bot,
)
from autocash.modules.autosup_1_5.AS_chats import add_redirect, set_pinned
from autocash.modules.autosup_1_5.AS_chats import find as find_chats
from autocash.modules.autosup_1_5.AS_chats import of as chat_of
from autocash.modules.autosup_1_5.AS_debug import MARK as DEBUG_MARK
from autocash.modules.autosup_1_5.AS_debug import State as DebugState
from autocash.modules.autosup_1_5.AS_engine import fields_of
from autocash.modules.autosup_1_5.AS_variants import pick

AS_MODULE = "autosup_1_5"
TEMPLATE_RULE = "as15.template"


async def send_template(svc: Any, tg_id: int, account_id: int, text: str, dedup_key: str, *,
                        priority: int = 6) -> int | None:
    """A text into the DM (player `tg_id`, pool account `account_id`) through the Outbox, once per `dedup_key`.

    The task is made under the lock of that dialog (D-AS-47) when Autosup 1.5 runs, so it never cuts into a step of an
    appeal being led there. Returns the task id (None: the task was made before or the Outbox is not there)."""
    if svc.outbox is None:
        return None
    draft = OutboundDraft(chat_id=int(tg_id), text=text, rule=TEMPLATE_RULE, kind="notify",
                          via_account=int(account_id), sender="user", priority=priority, dedup_key=dedup_key)
    mod = bound()
    if mod is None:
        task: int | None = await svc.outbox(draft, AS_MODULE)
        return task
    async with mod.locks.of(int(tg_id), int(account_id)):
        task = await svc.outbox(draft, AS_MODULE)
    return task


async def template_state(pool: Any, dedup_key: str) -> dict[str, Any] | None:
    """The task of `send_template`: status, finished_at, delivered_msg_id, account_id, stage; None - not made."""
    row = await pool.fetchrow("SELECT status, finished_at, delivered_msg_id, account_id, stage, reason_code "
                              "FROM outbound_tasks WHERE dedup_key = $1", dedup_key)
    return dict(row) if row is not None else None


async def cancel_template(pool: Any, dedup_key: str) -> bool:
    """The task of `send_template` is finished as cancelled unless it is being sent now (as /cancel does: a worker that
    wakes for it drops it), so it never goes out late. True: cancelled now or already finished undelivered."""
    done = await pool.fetchval(
        "UPDATE outbound_tasks SET status = 'cancelled', reason_code = $2, finished_at = now(), "
        "cancelled_by = 'orders', wait_until = NULL "
        "WHERE dedup_key = $1 AND finished_at IS NULL AND stage <> 'sending' RETURNING id",
        dedup_key, str(Reason.CANCELLED_BY_USER))
    if done is not None:
        return True
    row = await template_state(pool, dedup_key)
    return row is None or (row["finished_at"] is not None and row["status"] != "delivered")


__all__ = ["CHANNELS", "DEBUG_MARK", "AppealOpen", "Channel", "DebugState", "active_bot", "add_redirect", "bind",
           "bound", "cancel_template", "channel", "chat_of", "close_bot", "debug_as", "debug_off", "debug_on",
           "fields_of", "find_chats", "open_bot", "pick", "push_stack", "send_template", "set_pinned",
           "set_stack", "take_bot", "template_state"]
