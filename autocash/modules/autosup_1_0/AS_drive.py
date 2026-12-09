"""AS 1.0: the test drive (D-AS-34). Messages put into as1_drive (AS_cli say) are sent through the Outbox by the
running Autosup 1.0, from an account of the pool, only:
- in a private dialog between two accounts of `drive_accounts` (the test player and the account under test);
- into a group with the role asdebug or tech.
Anything else is refused and written to `error`. Nothing is sent when `drive_accounts` is empty.
A row with `action = click` presses the button with the data `text` under the message `target_msg_id` of the dialog
of the account with a bot (D-BOT-6); `priority` - of the Outbox task (the tests of the bot: 10, the lowest).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from autocash.core.outbox.OBX_tasks import OutboundDraft

if TYPE_CHECKING:
    from autocash.modules.autosup_1_0.AS_module import Autosup10Module

log = logging.getLogger(__name__)

GROUP_ROLES = ("asdebug", "tech")


def refusal(mod: Autosup10Module, account_id: int, chat_id: int) -> str | None:
    """Why this message may not be driven; None - it may."""
    accounts = mod.cfg().drive_accounts
    if account_id not in accounts:
        return f"аккаунт {account_id} не в drive_accounts"
    if account_id not in mod.svc.accounts():
        return f"аккаунт {account_id} не в пуле"
    if chat_id > 0:
        return None if chat_id in accounts and chat_id != account_id else f"личный чат {chat_id} не из drive_accounts"
    role = mod.svc.runtime().group_role(chat_id)
    return None if role in GROUP_ROLES else f"группа {chat_id} с ролью {role}: только {', '.join(GROUP_ROLES)}"


async def drive(mod: Autosup10Module) -> None:
    pool = mod.svc.db.pool
    for row in await pool.fetch("SELECT * FROM as1_drive WHERE done_at IS NULL ORDER BY id LIMIT 20"):
        why = refusal(mod, int(row["account_id"]), int(row["chat_id"]))
        task = None
        if why is None:
            assert mod.svc.outbox is not None
            click = row["action"] == "click"  # a button of the bot pressed by the test player (D-BOT-6)
            task = await mod.svc.outbox(OutboundDraft(
                chat_id=int(row["chat_id"]), text=str(row["text"]), rule="as1.drive.click" if click else "as1.drive",
                kind="notify", via_account=int(row["account_id"]), reply_to=None if click else row["reply_to"],
                action="click" if click else "send", target_msg_id=row["target_msg_id"] if click else None,
                priority=int(row["priority"]), dedup_key=f"as1:drive:{row['id']}"), "autosup_1_0")
        else:
            log.warning("AS1 drive #%s refused: %s", row["id"], why)
        await pool.execute("UPDATE as1_drive SET done_at = now(), task_id = $2, error = $3 WHERE id = $1",
                           row["id"], task if isinstance(task, int) else None, why)
