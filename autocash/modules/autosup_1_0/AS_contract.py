"""AS 1.0: the contract for other modules (TZ-15, D-ARCH-4) - the only file of Autosup 1.0 another module (the bot,
botsup) imports.

Appeals of the bot (D-BOT-2, D-BOT-5): `open_bot`, `active_bot`, `take_bot`, `close_bot`, `AppealOpen`; the engine
for botsup: `bound`, `bind`, `Channel`, `CHANNELS`, `channel`, `fields_of`; the stack of «Назад»: `push_stack`,
`set_stack`; the debug mode: `debug_on`, `debug_off`, `debug_as`, `debug_is_on`, `DebugState`,
`DEBUG_MARK`; the drive of the tests:
`drive` (in the group cbc with `entities`, `pic_id`, `bot_task`, D-AS-53); the variants of texts:
`pick`; a template to a player in a DM of a pool account (orders, D-ORDERS-28): `send_template`,
`template_state`, `cancel_template`.
Read: the views as1_v_appeals, as1_v_messages, as1_v_categories, as1_v_case_types, as1_v_stages, as1_v_drive.
"""

from typing import Any

from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.trace.codes import Reason
from autocash.modules.autosup_1_0.AS_api import (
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
    drive,
    open_bot,
    push_stack,
    set_stack,
    take_bot,
)
from autocash.modules.autosup_1_0.AS_debug import MARK as DEBUG_MARK
from autocash.modules.autosup_1_0.AS_debug import State as DebugState
from autocash.modules.autosup_1_0.AS_engine import fields_of
from autocash.modules.autosup_1_0.AS_variants import pick

AS_MODULE = "autosup_1_0"
TEMPLATE_RULE = "as1.template"


async def send_template(svc: Any, tg_id: int, account_id: int, text: str, dedup_key: str, *,
                        priority: int = 6) -> int | None:
    """A text into the DM (player `tg_id`, pool account `account_id`) through the Outbox, once per `dedup_key`.

    The task is made under the lock of that dialog (D-AS-47) when Autosup 1.0 runs, so it never cuts into a step of an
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


async def debug_is_on(pool: Any, tg_id: int, account_id: int) -> bool:
    """The debug mode /asd is on in the dialog (Autosup 1.5 keeps silent there, D-AS-54); False when the tables of 1.0
    are not there."""
    if await pool.fetchval("SELECT to_regclass('as1_debug') IS NULL"):
        return False
    return bool(await pool.fetchval("SELECT EXISTS (SELECT 1 FROM as1_debug WHERE tg_id = $1 AND account_id = $2)",
                                    tg_id, account_id))


__all__ = ["CHANNELS", "DEBUG_MARK", "AppealOpen", "Channel", "DebugState", "active_bot", "bind", "bound",
           "cancel_template", "channel", "close_bot", "debug_as", "debug_is_on", "debug_off", "debug_on", "drive",
           "fields_of", "open_bot", "pick", "push_stack", "send_template", "set_stack", "take_bot", "template_state"]
