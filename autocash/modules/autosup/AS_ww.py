"""AS: the flow of a WW ticket - the withdrawal the player asks about (AS_readme.md, D-AS-9, knowledge/tickets.md).

The stages are the case of the ticket in TS (TS_api.set_case, D-TS-6):
  WQ-id      the player has no PlayerID: "Пришлите ваш ID" (unless the ID protocol asks already); the ID taken
             (AS_module._register) goes on to the code;
  WQ-code    "Пришлите ваш четырехзначный код вывода"; the code is awaited in ANY later message. A code that
             finds no withdrawal keeps the case here (the player gets nothing, another code is awaited);
  WW1        a code came: the reaction 👀 on it, the record in `logs` (the registration of the ticket - a stub
             for now), the lookup in the withdrawals of orders: TGID -> MelID -> PlayerID (TS_codes.find);
  WW2        found, and the account of the dialog is in the WW group of the card: the card is forwarded to the
             player as an answer to his code, then "По этой заявке обращаетесь?". Nothing after that yet;
  WE-permission  found, but the account is not in that group: an error in `logs`, the player gets nothing,
             no copy is sent instead;
  WE-timeout the request was not answered in `ww_wait_hours` WORKING hours of the account (non-working time
             is not counted); a record in `logs`. A code (or an ID) sent later is still taken.
A code already in the ticket when the flow begins (the first message, or sent while the ID was awaited) is
taken at once (WW1) without asking. Out of the working hours of the account the writes to the player (the
requests, the reaction, the forward) wait for the start of the working time (Outbox not_before); the lookup
and the records in `logs` are done at once. Autosup switched off (/as off): the flow does not start.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import asyncpg

from autocash.core.outbox.OBX_tasks import OutboundDraft, chain_step
from autocash.modules.players import players_store
from autocash.modules.ticket_system import TS_api, TS_codes
from autocash.modules.ticket_system.TS_api import OpenTicket
from autocash.modules.ticket_system.TS_codes import Withdrawal

if TYPE_CHECKING:
    from autocash.modules.autosup.AS_module import AutosupModule

log = logging.getLogger(__name__)

WW = "WW"
WAITING = ("WQ-id", "WQ-code", "DQ-id")  # requests with a deadline (DQ-id: the opening of a D ticket, AS_open)
TAKES_CODE = ("WQ-code", "WE-timeout")  # a message with a code is taken in these stages
REENTER = ("WQ-id", "WE-timeout")  # the ID was taken: the flow goes on from these stages


class WWFlow:
    def __init__(self, mod: AutosupModule) -> None:
        self.mod = mod

    @property
    def pool(self) -> asyncpg.Pool:
        return self.mod.svc.db.pool

    def _on(self) -> bool:
        """Autosup is on and TS is configured (without TS there are no tickets)."""
        return self.mod.enabled and TS_api.config(self.mod.svc.runtime()) is not None

    # ---- entries ---------------------------------------------------------------------------------
    async def enter(self, t: OpenTicket) -> None:
        """The opening (AS_open) is over - greeted, the ID and the type known: the flow of WW begins."""
        if self._on():
            await self._enter(t)

    async def start(self, ticket_id: int) -> None:
        """The protocol ticket.ww of a ticket without an opening (opened before AS_open): the old way - the flow
        begins (once: a ticket with a case is not started again)."""
        if not self._on():
            return
        t = await TS_api.ticket(self.pool, ticket_id)
        if t is None or t.ticket != WW or t.case_state is not None:
            return
        await self._enter(t)

    async def after_register(self, tg_id: int) -> None:
        """The ID of the player was taken (AS_module._register): a WW ticket waiting for it goes on."""
        if not self._on():
            return
        t = await TS_api.open_ticket(self.pool, tg_id)
        if t is not None and t.ticket == WW and t.case_state in REENTER:
            await self._enter(t)

    async def on_message(self, tg_id: int, msg_id: int) -> None:
        """A private message of the player (already in his ticket): a code while one is awaited -> WW1."""
        if not self._on():
            return
        t = await TS_api.open_ticket(self.pool, tg_id)
        if t is None or t.ticket != WW or t.case_state not in TAKES_CODE:
            return
        msgs = await TS_api.code_messages(self.pool, t.id, only_msg=msg_id)
        if msgs:
            await self._take_code(t, msgs)

    async def periodic(self) -> None:
        """Requests past their deadline -> WE-timeout; an ID request held back while the ID protocol had its
        grace is made once the grace is over."""
        if not self._on():
            return
        rows = await self.pool.fetch(
            "SELECT id FROM ts_tickets WHERE state = 'open' AND ticket IN ('WW', 'D') "
            "AND case_state = ANY($1::text[]) AND case_deadline <= now() ORDER BY case_deadline LIMIT 50",
            list(WAITING))
        for row in rows:
            t = await TS_api.ticket(self.pool, int(row["id"]))
            if t is None or t.case_state not in WAITING:
                continue
            timeout = "DE-timeout" if t.ticket == "D" else "WE-timeout"
            if await TS_api.set_case(self.pool, t.id, timeout, expect=(t.case_state,),
                                     note=f"нет ответа на {t.case_state}"):
                hours = self.mod.cfg().ww_wait_hours
                await self._log(t, f"timeout:{t.case_state}", self.mod.cfg().ww_timeout_text.format(
                    id=t.id, player=await self.mod.who(t.tg_id), stage=t.case_state,
                    what=TS_api.CASE_STAGES[t.case_state], hours=f"{hours:g}").replace("WE-timeout", timeout)
                    .replace("WW тикет", f"{t.ticket} тикет"))
        held = await self.pool.fetch(
            "SELECT t.id FROM ts_tickets t LEFT JOIN as_dialogs d ON d.tg_id = t.tg_id "
            "WHERE t.state = 'open' AND t.ticket = 'WW' AND t.case_state = 'WQ-id' AND t.case_asked_at IS NULL "
            "AND (d.state IS DISTINCT FROM 'grace' OR d.expires_at <= now()) LIMIT 50")
        for row in held:
            t = await TS_api.ticket(self.pool, int(row["id"]))
            if t is not None and t.case_state == "WQ-id" and t.case_asked_at is None:
                await self._ask_id(t)

    # ---- the stages ------------------------------------------------------------------------------
    async def _enter(self, t: OpenTicket) -> None:
        """No PlayerID -> WQ-id; a code in the ticket already -> WW1; else -> WQ-code."""
        if await players_store.player_of(self.pool, "tg", t.tg_id) is None:
            if t.case_state is None and not await TS_api.set_case(self.pool, t.id, "WQ-id", expect=(None,),
                                                                     note="у игрока нет PlayerID"):
                return
            await self._ask_id(t)
            return
        msgs = await TS_api.code_messages(self.pool, t.id)
        if msgs:
            await self._take_code(t, msgs)
            return
        deadline = self._deadline(t)
        if await TS_api.set_case(self.pool, t.id, "WQ-code", expect=(t.case_state,), deadline=deadline, asked=True):
            await self._to_player(t, OutboundDraft(
                chat_id=t.tg_id, text=self.mod.cfg().ww_code_text, rule="ww_ask_code", kind="client_reply",
                via_account=t.account_id, dedup_key=f"{self.mod.name}:ww:{t.id}:ask_code"))

    async def _ask_id(self, t: OpenTicket) -> None:
        """WQ-id: the ID in the ticket's messages is taken at once; else "Пришлите ваш ID" - unless the ID
        protocol has asked already or is in its grace (then it asks; this waits)."""
        mod, pool = self.mod, self.pool
        opened = await pool.fetchval("SELECT opened_at FROM ts_tickets WHERE id = $1", t.id)
        messages = await pool.fetch(
            "SELECT msg_id, text FROM messages WHERE chat_id = $1 AND sender_id = $1 AND account_id = $2 "
            "AND event = 'new' AND msg_date >= $3::timestamptz - interval '1 second' AND text IS NOT NULL "
            "ORDER BY msg_date, msg_id", t.tg_id, t.account_id, opened)
        found = mod._one_id([(int(m["msg_id"]), str(m["text"])) for m in messages], t.tg_id)
        if found is not None:
            await mod._register(t.tg_id, t.account_id, "ticket", "reply", found[0], found[1])
            return  # _register -> after_register goes on
        dlg = await pool.fetchrow("SELECT state, asked_at, ask_skipped_at, expires_at > now() AS live FROM as_dialogs "
                                  "WHERE tg_id = $1", t.tg_id)
        if dlg is not None and dlg["live"] and dlg["state"] == "grace":
            return  # the ID protocol asks when its grace ends; periodic() comes back then
        now = datetime.now(UTC)
        if dlg is not None and dlg["live"] and dlg["state"] == "awaiting_id" and dlg["ask_skipped_at"] is None:
            # Asked by the ID protocol already: the wait counts from its request.
            await TS_api.mark_asked(pool, t.id, self._deadline(t, dlg["asked_at"] or now))
            return
        cfg = mod.cfg()
        await pool.execute(
            "INSERT INTO as_dialogs (tg_id, account_id, contact, state, contact_at, asked_at, expires_at) "
            "VALUES ($1, $2, 'ticket', 'awaiting_id', now(), now(), now() + make_interval(secs => $3::float8)) "
            "ON CONFLICT (tg_id) DO UPDATE SET account_id = EXCLUDED.account_id, state = 'awaiting_id', "
            "asked_at = now(), ask_skipped_at = NULL, expires_at = EXCLUDED.expires_at, updated_at = now()",
            t.tg_id, t.account_id, cfg.wait_days * 86400)
        await TS_api.mark_asked(pool, t.id, self._deadline(t, now))
        await self._to_player(t, OutboundDraft(
            chat_id=t.tg_id, text=cfg.ask_text, rule="ww_ask_id", kind="client_reply", via_account=t.account_id,
            dedup_key=f"{mod.name}:ww:{t.id}:ask_id"))

    async def _take_code(self, t: OpenTicket, msgs: list[tuple[int, list[str]]]) -> None:
        """WW1: the code came. The message whose code finds a withdrawal wins; none -> the newest one."""
        hit: Withdrawal | None = None
        code_msg = msgs[0]
        for msg_id, codes in msgs:
            hit = await TS_codes.find(self.pool, t.tg_id, codes)
            if hit is not None:
                code_msg = (msg_id, codes)
                break
        msg_id = code_msg[0]
        code = hit.code if hit is not None else code_msg[1][0]
        if not await TS_api.set_case(self.pool, t.id, "WW1", expect=(t.case_state,), code=code, msg_id=msg_id,
                                     note=f"код {code}"):
            return
        mod, cfg = self.mod, self.mod.cfg()
        await self._to_player(t, OutboundDraft(
            chat_id=t.tg_id, text=cfg.ww_reaction, rule="ww_react", kind="client_reply", via_account=t.account_id,
            action="react", target_msg_id=msg_id, dedup_key=f"{mod.name}:ww:{t.id}:react:{msg_id}"))
        account = await self.pool.fetchval("SELECT name FROM accounts WHERE account_id = $1", t.account_id) \
            or t.account_id
        who = await mod.who(t.tg_id)
        found = (f"найдена в «{hit.describe()}» (по {_BY[hit.by]}, карточка {hit.msg_id})" if hit is not None
                 else "не найдена")
        await self._log(t, f"code:{msg_id}", cfg.ww_code_log_text.format(
            id=t.id, code=code, player=who, account=account, order=found))
        if hit is None:
            await TS_api.set_case(self.pool, t.id, "WQ-code", expect=("WW1",), deadline=self._deadline(t),
                                  note=f"код {code}: вывод не найден")
            return
        order = (hit.chat_id, hit.msg_id)
        members = mod.svc.chats().get(hit.chat_id, ([], None))[0]
        if t.account_id not in members:
            if await TS_api.set_case(self.pool, t.id, "WE-permission", expect=("WW1",), order=order,
                                     note=f"аккаунт {account} не в группе {hit.chat_id}"):
                await self._log(t, "permission", cfg.ww_permission_text.format(
                    id=t.id, code=code, player=who, account=account, kassa=hit.describe(), chat=hit.chat_id,
                    msg=hit.msg_id))
            return
        if not await TS_api.set_case(self.pool, t.id, "WW2", expect=("WW1",), order=order,
                                     note=f"заявка {hit.chat_id}/{hit.msg_id}"):
            return
        question = OutboundDraft(chat_id=t.tg_id, text=cfg.ww_confirm_text, rule="ww_confirm", kind="client_reply",
                                 dedup_key=f"{mod.name}:ww:{t.id}:confirm:{hit.chat_id}:{hit.msg_id}")
        await self._to_player(t, OutboundDraft(
            chat_id=t.tg_id, text="", rule="ww_order", kind="client_reply", via_account=t.account_id,
            action="forward", fwd_chat_id=hit.chat_id, fwd_msg_id=hit.msg_id, reply_to=msg_id,
            chain=[chain_step(question, reply_prev=False)],
            dedup_key=f"{mod.name}:ww:{t.id}:order:{hit.chat_id}:{hit.msg_id}"))

    # ---- helpers ---------------------------------------------------------------------------------
    def _deadline(self, t: OpenTicket, since: datetime | None = None) -> datetime | None:
        """`ww_wait_hours` of WORKING time of the account from `since` (now)."""
        hours = self.mod.cfg().ww_wait_hours
        return self.mod.schedule(t.account_id).add_open(since or datetime.now(UTC), hours * 3600)

    async def _to_player(self, t: OpenTicket, draft: OutboundDraft) -> None:
        """A write to the player; out of the working hours it waits for the start of the working time."""
        now = datetime.now(UTC)
        opens = self.mod.schedule(t.account_id).next_open(now)
        if opens is not None and opens > now:
            draft.not_before_s = (opens - now).total_seconds()
        await self.mod._outbox(draft)

    async def _log(self, t: OpenTicket, what: str, text: str) -> None:
        logs = self.mod.svc.runtime().config.service_chats.logs
        if logs is None:
            log.info("AS: %s", text)
            return
        await self.mod._outbox(OutboundDraft(chat_id=logs, text=text, rule="ww_log", kind="notify",
                                             dedup_key=f"{self.mod.name}:ww:{t.id}:log:{what}"))


_BY = {"tg": "TGID", "mel": "MelID", "player": "PlayerID"}
