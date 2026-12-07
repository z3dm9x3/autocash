"""AS: «проверяю заявку» - the operator checks the withdrawal of an appeal about a withdrawal (AS_readme.md, D-AS-11).

A semi-automatic command: the operator writes «проверяю заявку» (any case) as a plain message of the pool account in
the dialog with the player, after Autosup forwarded the card and asked «По этой заявке обращаетесь?» (W-order). Then:
  1. the group of the withdrawal (orders_match): its deposits - those given the requisites of the withdrawal in its
     kassa after it - and what they paid;
  2. the ticket of the withdrawal (TS_ticket) is made (or checked again) in the base first, then published in the
     group with the role ts; the appeal -> W-ticket;
  3. no deposit was given the requisites -> any account answers the card in the WW group:
         Нужны чеки <код вывода>
         <MelID>
         @<cashiers of the kassa>      (empty when none is known)
     the deposits were given them -> their numbers go to the ticket (Match «+»); when everything is paid (Paid «+»)
     the receipts of the deposits (pictures and PDF) are forwarded to the player - through bufferbox when the
     account is not in the DOP group (D-OBX-10).
A withdrawal made before this update or without «✅ Успех» is not matched: only a record in `logs`.
The command works at W-order, W-check (the player confirmed the order) and W-ticket (again).
A proof of the ticket (TS, protocol ticket.proof) updates the published ticket.
"""

from __future__ import annotations

import hashlib
import logging
import re
from typing import TYPE_CHECKING, Any

from autocash.core import logcard
from autocash.core.alerts import as_card
from autocash.core.outbox import OBX_bufferbox
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.record import MessageRecord
from autocash.modules.orders import orders_match
from autocash.modules.players import players_store
from autocash.modules.ticket_system import TS_api, TS_ticket
from autocash.modules.ticket_system.TS_api import Appeal
from autocash.modules.ticket_system.TS_ticket import Facts, Ticket

if TYPE_CHECKING:
    from autocash.modules.autosup.AS_module import AutosupModule

log = logging.getLogger(__name__)

TS_ROLE = "ts"  # the group of the tickets of withdrawals
# The card was forwarded; may be repeated (the ticket is updated); also after the decision of the map (D-AS-15).
CHECK_FROM = ("W-order", "W-check", "W-ticket", "W-solved", "W-wait", "W-hold")
_SPACES = re.compile(r"\s+")


def normal(text: str) -> str:
    return _SPACES.sub(" ", text.replace("ё", "е").replace("Ё", "Е")).strip(" .!").casefold()


class Check:
    def __init__(self, mod: AutosupModule) -> None:
        self.mod = mod

    @property
    def pool(self) -> Any:
        return self.mod.svc.db.pool

    def is_trigger(self, rec: MessageRecord) -> bool:
        """A plain message of the account itself (typed by the operator) in a private dialog: «проверяю заявку»."""
        return (rec.chat_id > 0 and rec.origin == "human" and rec.sender_id == rec.account_id and rec.event == "new"
                and rec.source != "backfill" and normal(rec.text or "") == normal(self.mod.cfg().check_trigger))

    async def run(self, tg_id: int, account_id: int, msg_id: int) -> None:
        mod, cfg = self.mod, self.mod.cfg()
        if TS_api.config(mod.svc.runtime()) is None:
            return
        t = await TS_api.open_appeal(self.pool, tg_id, account_id)
        order = await TS_api.fields(self.pool, t.id) if t is not None else {}
        if (t is None or t.category != TS_api.WITHDRAWAL or t.stage not in CHECK_FROM
                or order.get("order_chat") is None):
            stage = t.stage if t is not None else "нет тикета"
            await self._log(f"refused:{tg_id}:{msg_id}", cfg.check_refused_text.format(
                player=await mod.who(tg_id), stage=stage or "без этапа"))
            return
        chat, card = int(order["order_chat"]), int(order["order_msg"])
        group = await orders_match.group_of(self.pool, chat, card)
        if group is None:
            await self._log(f"nocard:{t.id}:{msg_id}", cfg.check_refused_text.format(
                player=await mod.who(tg_id), stage="карточка вывода не найдена в orders"))
            return
        asked = next(c for c in group.cards if (c.chat_id, c.msg_id) == (chat, card))
        if group.skip:
            await self._log(f"skip:{t.id}:{msg_id}", cfg.check_skip_text.format(
                id=t.id, player=await mod.who(tg_id), code=asked.code, reason=group.reason))
            return
        ts_chat = self._ts_group()
        facts = Facts(
            tg_id=tg_id, account_id=account_id, mel_id=asked.mel_id or await self._mel(tg_id),
            player_id=await players_store.player_of(self.pool, "tg", tg_id), withdraw_at=asked.at,
            amount=group.amount, codes=[c.code or "" for c in group.cards],
            cards=[(c.chat_id, c.msg_id) for c in group.cards], kassa=group.kassa, req=group.req, paid=group.paid,
            paid_full=group.full, deposit_ids=group.issued, match_note=group.reason)
        ww, made = await TS_ticket.save(self.pool, t.id, facts, ts_chat)
        await TS_api.set_stage(self.pool, t.id, "W-ticket", expect=CHECK_FROM, note=f"тикет вывода {ww.code}")
        await self.publish(ww)
        if not group.issued:
            await self._need_checks(ww, chat, card, asked.code, facts.mel_id, group.kassa)
        elif group.full and t.stage != "W-solved":  # W-solved: the flow sent the receipts already (D-AS-15)
            await self._receipts(ww, t, group.paying)
        await self._log(f"check:{ww.id}:{msg_id}", cfg.check_log_text.format(
            code=ww.code, id=t.id, player=await mod.who(tg_id), made="создан" if made else "обновлён",
            kassa=group.kassa or "—", deposits=", ".join(map(str, group.issued)) or "нет",
            paid=_money(group.paid), amount=_money(group.amount),
            note=f" · {group.reason}" if group.reason else ""))

    # ---- the steps -------------------------------------------------------------------------------
    async def _need_checks(self, ww: Ticket, chat: int, card: int, code: str | None, mel: str | None,
                           kassa: str | None) -> None:
        """No deposit was given the requisites: the kassa is asked for the receipts, as an answer to the card."""
        tags = " ".join(f"@{u}" for u in await orders_match.cashiers(self.pool, kassa))
        text = self.mod.cfg().check_need_text.format(code=code or "", mel=mel or "", cashiers=tags)
        await self.mod._outbox(OutboundDraft(chat_id=chat, text=text, rule="check_need", kind="notify", reply_to=card,
                                             dedup_key=f"{self.mod.name}:wwticket:{ww.id}:need"))

    async def _receipts(self, ww: Ticket, t: Appeal, deposit_ids: list[int]) -> None:
        """Everything is paid: the receipts of the deposits go to the player (pictures and PDF only)."""
        account_id = t.account_id
        rt = self.mod.svc.runtime()
        chats = self.mod.svc.chats()
        for deposit, chat, msg in await orders_match.receipts(self.pool, deposit_ids):
            if not OBX_bufferbox.reachable(account_id, chat, chats, rt.directory.group_role):
                await self._log(f"noaccess:{ww.id}:{chat}:{msg}", self.mod.cfg().check_noaccess_text.format(
                    code=ww.code, deposit=deposit, chat=chat))
                continue
            await self.mod.flow._to_player(t, OutboundDraft(
                chat_id=ww.tg_id, text="", rule="check_receipt", kind="client_reply", via_account=account_id,
                action="forward", fwd_chat_id=chat, fwd_msg_id=msg,
                dedup_key=f"{self.mod.name}:wwticket:{ww.id}:receipt:{chat}:{msg}"))

    async def publish(self, ww: Ticket) -> bool:
        """The visible part of the ticket in the group ts: sent once, then edited (resent by another account when
        its author can not edit, D-FC-3). False: the first send is not delivered yet (the caller tries later)."""
        if ww.post_chat is None:
            return True
        text = TS_ticket.render(ww, await TS_ticket.proofs(self.pool, ww.id))
        key = f"{self.mod.name}:wwticket:{ww.id}:post"
        last = await self.pool.fetchrow(
            "SELECT delivered_msg_id, account_id, text FROM outbound_tasks WHERE (dedup_key = $1 OR dedup_key LIKE $2) "
            "AND status = 'delivered' AND delivered_msg_id IS NOT NULL ORDER BY finished_at DESC, id DESC LIMIT 1",
            key, f"{key}:edit:%")
        if last is None:
            first = await self.pool.fetchval("SELECT finished_at IS NULL FROM outbound_tasks WHERE dedup_key = $1",
                                             key)
            if first is None:
                await self.mod._outbox(OutboundDraft(chat_id=ww.post_chat, text=text, rule="wwticket_post",
                                                     kind="notify", dedup_key=key))
                return True
            return not first  # still on its way: the caller comes back
        if last["text"] == text:
            return True
        digest = hashlib.sha1(text.encode()).hexdigest()[:12]
        await self.mod._outbox(OutboundDraft(
            chat_id=ww.post_chat, text=text, rule="wwticket_edit", kind="notify", action="edit",
            target_msg_id=int(last["delivered_msg_id"]), via_account=int(last["account_id"]), may_resend=True,
            dedup_key=f"{key}:edit:{digest}"))
        return True

    async def on_proof(self, data: dict[str, Any]) -> None:
        """A proof came (protocol ticket.proof): the published ticket shows it."""
        ww = await TS_ticket.get(self.pool, ticket_id=int(data["ticket_id"]))
        if ww is not None and not await self.publish(ww):
            raise RuntimeError(f"the ticket {ww.code} is not published yet")  # the protocol comes back later

    # ---- helpers ---------------------------------------------------------------------------------
    def _ts_group(self) -> int | None:
        rt = self.mod.svc.runtime()
        found = sorted(c for c in self.mod.svc.chats() if c < 0 and rt.group_role(c) == TS_ROLE)
        return found[0] if found else None

    async def _mel(self, tg_id: int) -> str | None:
        mels = await players_store.mels_of_tg(self.pool, tg_id)
        return mels[0] if mels else None

    async def _log(self, what: str, text: str) -> None:
        """A card in `logs` (D-LOG-1): a ticket made - ✅, anything else - ⚠️."""
        kind = logcard.SUCCESS if what.startswith("check:") else logcard.NOTICE
        self.mod.svc.notify(as_card(text, kind), dedup_key=f"{self.mod.name}:check:{what}")


def _money(x: Any) -> str:
    v = float(x or 0)
    return (f"{v:,.0f}" if v == int(v) else f"{v:,.2f}").replace(",", " ")
