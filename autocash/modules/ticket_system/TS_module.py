"""TS: the ticket system - appeals of players and their tickets, the L1/L2 processes (TS_readme.md, D-TS-1..10).

TS keeps the data and runs the processes, but writes nothing to Telegram: it takes facts from other
modules (`TS_api.receive`) and hands results on through protocols (appeal.deposit | appeal.withdrawal |
appeal.unknown, ticket.proof).
Now: appeals are opened and their category is defined (C); an appeal that found no trigger in its first
`burst_s` is decided without a category here, in the background. The tickets (TS_ticket) take their proofs here:
an answer with a TicketID to a message in a group dop / ww / tech / ts (protocol ticket.proof).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel

from autocash.core.record import MessageRecord
from autocash.modules.api import Context, Event, Module, Services
from autocash.modules.ticket_system import TS_api, TS_ticket
from autocash.modules.ticket_system.TS_rules import Q

log = logging.getLogger(__name__)

PREFIX = "TS"


class TicketSystemModule(Module):
    name: ClassVar[str] = TS_api.NAME
    config_model: ClassVar[type[BaseModel] | None] = TS_api.TSConfig
    migrations: ClassVar[Path | None] = Path(__file__).parent / "TS_migrations"
    periodic_s: ClassVar[float | None] = 2.0  # the end of the first minute of an appeal
    subscriptions: ClassVar[list[str]] = ["unknown"]  # only answers with a TicketID (see wants)

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    async def start(self) -> None:
        # Whole seconds: Telegram dates have no fractions, a message of this very second still counts.
        moment = datetime.now(UTC).replace(microsecond=0)
        TS_api.accept_from(moment)
        log.info("TS: appeals are made from messages written since %s", moment.isoformat())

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

    async def periodic(self) -> None:
        pool = self.svc.db.pool
        due = await pool.fetch("SELECT id FROM ts_appeals WHERE classified_at IS NULL AND decide_by <= now() "
                               "ORDER BY decide_by LIMIT 100")
        emitted = False
        for row in due:
            async with pool.acquire() as conn, conn.transaction():
                still = await conn.fetchval("SELECT classified_at IS NULL FROM ts_appeals WHERE id = $1 FOR UPDATE",
                                            row["id"])
                if still:
                    emitted |= await TS_api.set_category(conn, int(row["id"]), Q, "none", [], None)
        if emitted:
            self.svc.wake_protocols()
