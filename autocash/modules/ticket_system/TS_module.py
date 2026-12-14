"""TS: the ticket system - the store of the appeals of players and of their tickets (TS_readme.md, D-TS-17, D-TS-18).

TS keeps the appeals, their channels (TGID + account), messages and journal; the processors (Autosup 1.0, the bot)
write them only through the functions of TS (`TS_store`, SQL ts_open / ts_find_open / ts_take / ts_update /
ts_merge), the readers read the views ts_v_*. Of the messages TS takes only the proofs of the tickets: an answer with
a TicketID to a message in a group dop / ww / tech / ts (protocol ticket.proof).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel

from autocash.core.record import MessageRecord
from autocash.modules.api import Context, Event, Module, Services
from autocash.modules.ticket_system import TS_api, TS_ticket

log = logging.getLogger(__name__)

PREFIX = "TS"


class TicketSystemModule(Module):
    name: ClassVar[str] = TS_api.NAME
    config_model: ClassVar[type[BaseModel] | None] = TS_api.TSConfig
    migrations: ClassVar[Path | None] = Path(__file__).parent / "TS_migrations"
    subscriptions: ClassVar[list[str]] = ["unknown"]  # only answers with a TicketID (see wants)

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    def wants(self, record: MessageRecord) -> bool:
        """An answer with a TicketID in a group dop / ww / tech / ts (a proof of a ticket of a withdrawal)."""
        if record.msg_type != "unknown":
            return False
        if record.chat_id >= 0 or record.reply_to is None or not TS_ticket.CODE_RX.search(record.text or ""):
            return False
        return self.services is not None and self.svc.runtime().group_role(record.chat_id) in TS_ticket.PROOF_ROLES

    async def handle(self, event: Event, ctx: Context) -> None:
        """Facts come from other modules; of the messages only the proofs of the tickets of withdrawals."""
        rec = event.record
        if not self.wants(rec) or rec.event != "new" or rec.reply_to is None:
            return
        pool = self.svc.db.pool
        media = await pool.fetchval(
            "SELECT media_type FROM messages WHERE chat_id = $1 AND msg_id = $2 AND scope_id IN (0, $3) "
            "ORDER BY version DESC LIMIT 1", rec.chat_id, rec.reply_to, rec.scope_id)
        added = False
        for code in dict.fromkeys(m.group(1) for m in TS_ticket.CODE_RX.finditer(rec.text or "")):
            proof = await TS_ticket.add_proof(pool, code, rec.chat_id, rec.reply_to, rec.msg_id, rec.sender_id,
                                                media)
            if proof is not None:
                log.info("TS: proof %s of the ticket %s: %s/%s (%s)", proof, code, rec.chat_id, rec.reply_to,
                         media or "text")
                added = True
        if added:
            self.svc.wake_protocols()
