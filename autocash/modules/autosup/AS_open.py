"""AS: the opening of a ticket - greeting, the ID and the type before any flow (AS_readme.md, D-AS-10).

The first `open_wait_s` (5 s) from the first message of a ticket Autosup writes nothing: it waits for the player's
messages with the ID and the signs of the type (C-ticket of TS looks for them at the same time); the PlayerID of
the TGID is known at once (players). Then, by what came:

- no ID, type D / WW  -> «Здравствуйте! Пришлите ваш ID, чтобы решить ваш вопрос с депозитом|выводом»,
  case DQ-id / WQ-id;
- an ID, no type yet  -> «Здравствуйте! Уточните, обращаетесь по поводу вывода или депозита?», case CQ-type;
- an ID and D / WW    -> «Здравствуйте!», then the flow of the type;
- neither             -> nothing: the C-ticket goes on (its first minute).

Later: a type found while waiting for it -> the flow (the greeting was in the question); the ID received while it
was asked -> the flow; in the C state an ID -> «Уточните…», a type -> «Пришлите ваш ID…»; the C-ticket ends with
Q and no ID -> Q-id. The answer to «Уточните…» is awaited `ww_wait_hours` working hours (the ticket looks for
the triggers that long, TS_api.prolong). The flows: WW -> AS_ww (the code, the search, the forward); D -> D1 for
now (its flow comes later). The ID is asked always, even from a known player: a MelID other than the known one
is written to players (a new link). Staff and the bots of the kassas get no openings (no tickets at all).
Out of the working hours of the account the writes wait for the start of the working time (Outbox not_before).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import asyncpg

from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.modules.autosup.AS_ids import FoundId, find_id
from autocash.modules.ticket_system import TS_api
from autocash.modules.ticket_system.TS_api import OpenTicket

if TYPE_CHECKING:
    from autocash.modules.autosup.AS_module import AutosupModule

log = logging.getLogger(__name__)

TYPED = ("D", "WW")


class Opening:
    def __init__(self, mod: AutosupModule) -> None:
        self.mod = mod
        # Tickets opened since this moment get an opening; older ones (from before the openings) go the old way.
        self.since = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=1)

    @property
    def pool(self) -> asyncpg.Pool:
        return self.mod.svc.db.pool

    def _on(self) -> bool:
        return self.mod.enabled and TS_api.config(self.mod.svc.runtime()) is not None

    async def _row(self, ticket_id: int) -> Any:
        return await self.pool.fetchrow("SELECT * FROM as_openings WHERE ticket_id = $1", ticket_id)

    async def _ensure(self, t: OpenTicket) -> Any:
        """The opening of a ticket, made by whoever comes first: the first message or the protocol of the type
        (TS writes the type and the protocol before Autosup is back from handing the message over). None: the
        ticket was opened before the openings existed (the old way)."""
        row = await self._row(t.id)
        if row is not None:
            return row
        first = await TS_api.first_msg(self.pool, t.id)
        if first is None or first[1] < self.since:
            return None
        wait = self.mod.cfg().open_wait_s
        await self.pool.execute(
            "INSERT INTO as_openings (ticket_id, tg_id, account_id, opened_at, check_at) "
            "VALUES ($1, $2, $3, $4, $5) ON CONFLICT DO NOTHING",
            t.id, t.tg_id, t.account_id, first[1], first[1] + timedelta(seconds=wait))
        return await self._row(t.id)

    async def _move(self, ticket_id: int, state: str, expect: tuple[str, ...]) -> bool:
        """The opening goes to `state` if it is in one of `expect` (one task wins a race)."""
        return bool(await self.pool.fetchval(
            "UPDATE as_openings SET state = $2, updated_at = now() WHERE ticket_id = $1 AND state = ANY($3::text[]) "
            "RETURNING 1", ticket_id, state, list(expect)))

    # ---- entries -----------------------------------------------------------------------------------
    async def on_message(self, tg_id: int, account_id: int, msg_id: int, text: str) -> None:
        """A private message of a player, already in his ticket (AS_module.handle, after TS)."""
        if not self._on():
            return
        t = await TS_api.open_ticket(self.pool, tg_id)
        if t is None:
            return
        row = await self._ensure(t)
        if row is None or row["state"] != "c" or not text:
            return
        fid = find_id(text)  # the C state: an ID now -> «Уточните…» (after_register)
        if fid is not None:
            await self.mod._register(tg_id, account_id, "ticket", "reply", msg_id, fid)

    async def periodic(self) -> None:
        """The end of the first seconds of the openings that are due."""
        if not self._on():
            return
        due = await self.pool.fetch("SELECT ticket_id FROM as_openings WHERE state = 'wait' AND check_at <= now() "
                                    "ORDER BY check_at LIMIT 50")
        for row in due:
            await self._check(int(row["ticket_id"]))

    async def on_typed(self, ticket_id: int, ticket: str) -> bool:
        """The protocol ticket.d | ticket.ww | ticket.q. Returns False when the ticket has no opening (an older
        ticket: the caller goes the old way)."""
        t = await TS_api.ticket(self.pool, ticket_id)
        row = await self._ensure(t) if t is not None else None
        if row is None:
            return False
        if not self._on():
            return True
        state = row["state"]
        if t is None or state == "wait":
            return True  # the end of the first seconds decides
        if state == "c":
            if ticket in TYPED:
                await self._ask_id(t, expect=("c",))
            elif await self._move(ticket_id, "done", ("c",)):
                await TS_api.set_case(self.pool, ticket_id, "Q-id", expect=(None,), note="ни ID, ни признака")
        elif state == "asked_type":
            if ticket in TYPED:
                await self._flow(t, expect=("asked_type",), greet=False)
            else:
                await self._move(ticket_id, "done", ("asked_type",))
        return True

    async def after_register(self, tg_id: int, mel_id: str, msg_id: int) -> bool:
        """The ID of the player was taken (AS_module._register). False: no opening is waiting for it."""
        if not self._on():
            return False
        t = await TS_api.open_ticket(self.pool, tg_id)
        if t is None:
            return False
        row = await self._row(t.id)
        if row is None:
            return False
        await self.pool.execute("UPDATE as_openings SET mel_id = $2, id_msg = $3, updated_at = now() "
                                "WHERE ticket_id = $1", t.id, mel_id, msg_id)
        state = row["state"]
        if state == "asked_id":
            await self._flow(t, expect=("asked_id",), greet=False)
        elif state == "c":
            await self._ask_type(t, expect=("c",))
        return True

    def asked_id(self, state: str | None) -> bool:
        """The opening has asked the ID itself, or has it: the first-contact protocol does not ask again."""
        return state in ("asked_id", "asked_type", "flow")

    async def state_of(self, tg_id: int) -> str | None:
        if not self._on():
            return None
        t = await TS_api.open_ticket(self.pool, tg_id)
        if t is None:
            return None
        value: str | None = await self.pool.fetchval("SELECT state FROM as_openings WHERE ticket_id = $1", t.id)
        return value

    # ---- the end of the first seconds --------------------------------------------------------------
    async def _check(self, ticket_id: int) -> None:
        row = await self._row(ticket_id)
        t = await TS_api.ticket(self.pool, ticket_id)
        if row is None or t is None or row["state"] != "wait":
            return
        has_id = row["mel_id"] is not None
        if not has_id:
            found = await self._id_in_messages(t, row["opened_at"])
            if found is not None:
                # Registered here (pin, players); after_register sees the state wait and only notes the ID.
                await self.mod._register(t.tg_id, t.account_id, "ticket", "reply", found[0], found[1])
                has_id = True
        t = await TS_api.ticket(self.pool, ticket_id) or t
        if t.ticket in TYPED:
            if has_id:
                await self._flow(t, expect=("wait",), greet=True)
            else:
                await self._ask_id(t, expect=("wait",))
        elif t.ticket == "Q":
            if await self._move(ticket_id, "done", ("wait",)) and not has_id:
                await TS_api.set_case(self.pool, ticket_id, "Q-id", expect=(None,), note="ни ID, ни признака")
        elif has_id:
            await self._ask_type(t, expect=("wait",))
        else:
            await self._move(ticket_id, "c", ("wait",))  # the C-ticket goes on; nothing is written

    async def _id_in_messages(self, t: OpenTicket, since: datetime) -> tuple[int, FoundId] | None:
        messages = await self.pool.fetch(
            "SELECT msg_id, text FROM messages WHERE chat_id = $1 AND sender_id = $1 AND account_id = $2 "
            "AND event = 'new' AND msg_date >= $3::timestamptz - interval '1 second' AND text IS NOT NULL "
            "ORDER BY msg_date, msg_id", t.tg_id, t.account_id, since)
        return self.mod._one_id([(int(m["msg_id"]), str(m["text"])) for m in messages], t.tg_id)

    # ---- the steps ----------------------------------------------------------------------------------
    async def _ask_id(self, t: OpenTicket, *, expect: tuple[str, ...]) -> None:
        """The type is known, the ID is not: «Здравствуйте! Пришлите ваш ID, чтобы решить ваш вопрос с …»."""
        if not await self._move(t.id, "asked_id", expect):
            return
        cfg = self.mod.cfg()
        kind = t.ticket or "WW"
        case = "WQ-id" if kind == "WW" else "DQ-id"
        now = datetime.now(UTC)
        await TS_api.set_case(self.pool, t.id, case, expect=(None,), deadline=self.mod.ww._deadline(t, now),
                              asked=True, note="тип известен, ID нет")
        # The ID is awaited in any later message (AS_module.handle -> _register -> after_register).
        await self.pool.execute(
            "INSERT INTO as_dialogs (tg_id, account_id, contact, state, contact_at, asked_at, expires_at) "
            "VALUES ($1, $2, 'ticket', 'awaiting_id', now(), now(), now() + make_interval(secs => $3::float8)) "
            "ON CONFLICT (tg_id) DO UPDATE SET account_id = EXCLUDED.account_id, state = 'awaiting_id', "
            "asked_at = now(), ask_skipped_at = NULL, expires_at = EXCLUDED.expires_at, updated_at = now()",
            t.tg_id, t.account_id, cfg.wait_days * 86400)
        text = cfg.open_ask_id_ww_text if kind == "WW" else cfg.open_ask_id_d_text
        await self.mod.ww._to_player(t, OutboundDraft(
            chat_id=t.tg_id, text=text, rule="open_ask_id", kind="client_reply", via_account=t.account_id,
            dedup_key=f"{self.mod.name}:open:{t.id}:ask_id"))

    async def _ask_type(self, t: OpenTicket, *, expect: tuple[str, ...]) -> None:
        """The ID is known, the type is not: «Здравствуйте! Уточните, … вывода или депозита?»; the ticket looks for
        the triggers `ww_wait_hours` working hours more."""
        if not await self._move(t.id, "asked_type", expect):
            return
        until = self.mod.ww._deadline(t, datetime.now(UTC))
        if until is not None:
            await TS_api.prolong(self.pool, t.id, until)
        await TS_api.set_case(self.pool, t.id, "CQ-type", expect=(None,), deadline=None, asked=True,
                              note="ID есть, типа нет")
        await self.mod.ww._to_player(t, OutboundDraft(
            chat_id=t.tg_id, text=self.mod.cfg().open_ask_type_text, rule="open_ask_type", kind="client_reply",
            via_account=t.account_id, dedup_key=f"{self.mod.name}:open:{t.id}:ask_type"))

    async def _flow(self, t: OpenTicket, *, expect: tuple[str, ...], greet: bool) -> None:
        """The ID and the type are known: «Здравствуйте!» (when nothing was written yet), then the flow."""
        if not await self._move(t.id, "flow", expect):
            return
        if greet:
            await self.mod.ww._to_player(t, OutboundDraft(
                chat_id=t.tg_id, text=self.mod.cfg().open_hello_text, rule="open_hello", kind="client_reply",
                via_account=t.account_id, dedup_key=f"{self.mod.name}:open:{t.id}:hello"))
        t = await TS_api.ticket(self.pool, t.id) or t
        if t.ticket == "WW":
            await self.mod.ww.enter(t)
        else:
            await TS_api.set_case(self.pool, t.id, "D1", expect=(t.case_state,), deadline=None,
                                  note="ID получен; флоу депозита — позже")
