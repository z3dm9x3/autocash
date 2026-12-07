"""AS: the flow of a problem - deposit or withdrawal (AS_readme.md, D-AS-14, D-TS-11; customer 2026-12-02).

The opening (AS_open) waits `open_wait_s` (15 s) from the first message, the definition of the case (TS) gives the
category and the class: the triggers of a withdrawal (вывести …, a withdrawal code) or of a deposit (депозит …, a
PDF) are the triggers of a problem. No category, mixed triggers, promo or blocking -> Q (the operator). Then:

  ID         the MelID is asked unless the player sent it in this appeal (even when the base knows him);
  withdrawal W-code: the code (taken at once from any message of the appeal) -> the withdrawals of the player with
             the codes in the last `search_days` (TS_search): several -> status multi + logs; none -> W-date: «the
             date of the order?» -> the withdrawals of that day: exactly one -> it, else «Autosup could not find the
             order» (the ticket, logs) -> Q; one -> W-order: the card forwarded (through bufferbox when the account is
             not in its group; neither -> WE-permission) + «По этой заявке обращаетесь?»;
  deposit    D-receipt: the receipt (a PDF or a picture; a message with an amount instead goes on without one) ->
             a PDF whose file name names one deposit of the player -> it; else D-amount: «на какую сумму?» -> his
             deposits of that amount in the last `search_days`: several -> multi, none -> D-date (as above), one ->
             D-order: the request card forwarded + the question;
  the answer «нет» -> Q; «да» -> a withdrawal with ✅ is matched with its deposits (orders_match, D-AS-15):
             paid in full -> W-solved: the receipts + «Успешно зачислено вам на карту, проверьте»; not in full and
             less than 48 h from ✅ -> W-wait: «от 30 минут до 48 часов»; 48 h and more -> W-hold: the hold text,
             👀 on the card in the WW group (status waiting_casher, the operator works with the kassa); not matched
             (Top Pay, before the matching, no kassa) -> W-check as before. Without ✅ or with ❌ -> status
             unknown_ticket. A deposit (D-check) - the term from the message with the receipt (30 min) and the type
             of the case (TS_search.case_type). The term is written to the ticket and to `logs` (in_term / overdue).
  the map    W-solved / W-wait and `more_after_minutes` (5 min) of silence -> F-more: «Могу ещё чем-нибудь помочь?»;
             `more_silence_hours` (2 h) without an answer -> closed (done), no farewell. A message of the player at
             W-solved / W-wait / F-more -> Q (the operator: the triggers of the answers come later). The operator
             writes an extra question of `more_texts` -> F-more from any stage; a farewell of `bye_texts` -> F-bye,
             closed (done).
A request waits for the player; `silence_hours` (24 h) without his message closes the appeal (cancelled). Every
write to the player waits for the working time of the account (Outbox not_before) and carries the greeting when it
is due (AS_module.to_player). Autosup switched off (/as off): the flow does not move.
"""

from __future__ import annotations

import logging
import random
import re
import tempfile
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import asyncpg

from autocash.core import logcard
from autocash.core.outbox import OBX_bufferbox
from autocash.core.outbox.OBX_tasks import OutboundDraft, chain_step
from autocash.core.trace.codes import Reason
from autocash.modules.autosup import AS_receipt
from autocash.modules.orders import orders_match, orders_paid
from autocash.modules.pdf_reader import PDFR_reader
from autocash.modules.ticket_system import TS_api, TS_search, TS_ticket
from autocash.modules.ticket_system.TS_api import Appeal
from autocash.modules.ticket_system.TS_search import Deposit, Found

if TYPE_CHECKING:
    from autocash.modules.autosup.AS_module import AutosupModule

log = logging.getLogger(__name__)

MSK = ZoneInfo("Europe/Moscow")
CATEGORY_RU = {"withdrawal": "вывод", "deposit": "депозит", "promo": "промо", "blocking": "блокировка",
               "unknown": "не определена"}
RECEIPTS = ("pdf",)  # a receipt is a PDF only (customer 2026-12-02: even when the order had a screenshot)
TERM_RU = {"in_term": "срок не вышел", "overdue": "просрочено"}


class Flow:
    def __init__(self, mod: AutosupModule) -> None:
        self.mod = mod

    @property
    def pool(self) -> asyncpg.Pool:
        return self.mod.svc.db.pool

    def _on(self, account_id: int | None = None) -> bool:
        """Autosup is on (on that account) and TS is configured (without TS there are no appeals)."""
        on = self.mod.enabled if account_id is None else self.mod.on(account_id)
        return on and TS_api.config(self.mod.svc.runtime()) is not None

    def _days(self) -> float:
        cfg = TS_api.config(self.mod.svc.runtime())
        return cfg.search_days if cfg is not None else 3.0

    # ---- entries -----------------------------------------------------------------------------------------------
    async def start(self, t: Appeal) -> None:
        """The opening is over and the category has a flow: «как вывести» is answered at once (no ID, no order);
        otherwise the ID first."""
        if not self._on(t.account_id):
            return
        if t.category == TS_api.WITHDRAWAL and await self._how(t):
            return
        if t.category == TS_api.DEPOSIT and (await self._by_number(t, ("C",)) or await self._early_receipt(t)):
            return
        if await self._mel(t) is not None:
            await self._category_step(t, expect=("C",))
            return
        await self._ask_id(t)

    async def _how(self, t: Appeal) -> bool:
        """«Как вывести?» (D-AS-16): a question how to withdraw, no code in the appeal and no sign of a problem ->
        W-how: the factage and the instruction, a consultation."""
        cfg = self.mod.cfg()
        words = " ".join(_normal(x) for _, x in await TS_api.texts(self.pool, t.id))
        if not any(_normal(p) in words for p in cfg.how_patterns) or any(_normal(p) in words
                                                                         for p in cfg.problem_markers):
            return False
        if await TS_api.code_messages(self.pool, t.id):
            return False
        await self._consultation(t, "Как вывести")  # before the stage: the stage shows it at once
        if not await TS_api.set_stage(self.pool, t.id, "W-how", expect=("C",),
                                     deadline=_after(minutes=cfg.more_after_minutes), note="вопрос «как вывести»"):
            return True
        await self._ask(t, cfg.ww_how_text, "how")
        await self._log(t, "how", "вопрос «как вывести» — фактаж и инструкция (W-how, консультация)")
        return True

    async def _consultation(self, t: Appeal, case: str) -> None:
        await TS_api.set_class(self.pool, t.id, TS_api.CONSULTATION, note=case)
        await TS_api.set_case_type(self.pool, t.id, case)

    async def _problem(self, t: Appeal, case: str | None) -> None:
        await TS_api.set_class(self.pool, t.id, TS_api.PROBLEM, note=case)
        await TS_api.set_case_type(self.pool, t.id, case)

    async def after_id(self, t: Appeal) -> None:
        """The MelID of this appeal was taken (AS_module._register)."""
        if self._on(t.account_id) and t.stage == "ID":
            await self._category_step(t, expect=("ID",))

    async def on_message(self, t: Appeal, msg_id: int, text: str) -> None:
        """A message of the player in the flow, by the stage it stands at."""
        if not self._on(t.account_id):
            return
        try:
            await self._on_message(t, msg_id, text)
        finally:
            now = await TS_api.appeal(self.pool, t.id)
            if now is not None and now.stage != t.stage and t.stage in _ASK_OF:
                await self._drop_ask(t, _ASK_OF[t.stage])  # he answered before the question went: not sent

    async def _drop_ask(self, t: Appeal, what: str) -> None:
        """A question of the stage the appeal has left, not sent yet (the Outbox was slow): cancelled (D-AS-27)."""
        await self.pool.execute(
            "UPDATE outbound_tasks SET status = 'cancelled', reason_code = $2, finished_at = now(), wait_until = NULL "
            "WHERE dedup_key = $1 AND finished_at IS NULL AND stage <> 'sending'",
            f"{self._key(t)}:{what}", str(Reason.OBSOLETE))

    async def _on_message(self, t: Appeal, msg_id: int, text: str) -> None:
        cfg = self.mod.cfg()
        stage = t.stage
        if stage == "W-code":
            msgs = await TS_api.code_messages(self.pool, t.id, only_msg=msg_id)
            if msgs:
                await self._codes(t, msgs, expect=("W-code",))
        elif stage in ("W-date", "D-date"):
            day = parse_date(text, datetime.now(MSK).date())
            if day is not None:
                await (self._w_date(t, day, msg_id) if stage == "W-date" else self._d_date(t, day, msg_id))
        elif stage in ("W-order", "D-order"):
            if said(text, cfg.no_answers):
                await self._to_q(t, stage, "игрок: не эта заявка", msg_id=msg_id)
            elif said(text, cfg.yes_answers):
                await (self._w_check(t, msg_id) if stage == "W-order" else self._d_check(t, msg_id))
        elif stage == "R-open":
            await self._back(t, msg_id)
        elif stage in WATCHED:
            return  # the deposit is watched: the next word to the player is «Успешно зачислено» (D-AS-17)
        elif stage == "D-receipt":
            media = await self.pool.fetchval("SELECT media_type FROM ts_appeal_messages WHERE appeal_id = $1 "
                                             "AND msg_id = $2", t.id, msg_id)
            if media in RECEIPTS:
                await self._receipt(t, msg_id, expect=("D-receipt",))
            elif media == "photo":
                await self._ask(t, cfg.d_receipt_text, "ask_receipt_pdf")  # a screenshot: the PDF again, once
            else:
                amount = amount_of(text)
                if amount is not None:
                    await self._d_amount(t, amount, msg_id, expect=("D-receipt",))
        elif stage == "D-number":
            await self._on_number(t, msg_id, text)
        elif stage == "D-amount":
            amount = amount_of(text)
            if amount is not None:
                await self._d_amount(t, amount, msg_id, expect=("D-amount",))
        elif stage in AFTER_DECISION:
            if from_closing(text, cfg.done_answers):
                await self._bye(t, stage, msg_id)  # «нет», «спасибо», «понял» - the question is closed
            else:
                # Another question after the extra question is a new appeal (AS_module.handle); an objection to the
                # decision goes to the operator.
                await self._to_q(t, stage, f"игрок ответил на стадии {stage} — решает оператор", msg_id=msg_id)

    async def _back(self, t: Appeal, msg_id: int) -> None:
        """The player came back after «закрыто игнором» (D-AS-17): the same code or a PDF -> the order is checked again
        at once; anything else -> the order of the appeal again and «По этой заявке обращаетесь?»."""
        f = await TS_api.fields(self.pool, t.id)
        if f.get("order_chat") is None:
            return
        kind = "W" if t.category == TS_api.WITHDRAWAL else "D"
        same = False
        if kind == "W":
            codes = {c.lower() for _, cs in await TS_api.code_messages(self.pool, t.id, only_msg=msg_id) for c in cs}
            same = str(f.get("code") or "").lower() in codes
        else:
            media = await self.pool.fetchval("SELECT media_type FROM ts_appeal_messages WHERE appeal_id = $1 "
                                             "AND msg_id = $2", t.id, msg_id)
            same = media in RECEIPTS
        if same:
            if await TS_api.set_stage(self.pool, t.id, f"{kind}-order", expect=("R-open",), msg_id=msg_id,
                                      note="вернулся с тем же кодом / чеком"):
                t = await TS_api.appeal(self.pool, t.id) or t
                await (self._w_check(t, msg_id) if kind == "W" else self._d_check(t, msg_id))
            return
        what = f"заявка обращения снова ({f.get('code') or f.get('deposit_id')})"
        await self._forward(t, kind, int(f["order_chat"]), int(f["order_msg"]), msg_id, ("R-open",), what, {})

    async def _bye(self, t: Appeal, stage: str, msg_id: int) -> None:
        """The player has no more questions: a farewell (one at random), the appeal is closed (done)."""
        cfg = self.mod.cfg()
        if not await TS_api.set_stage(self.pool, t.id, "F-bye", expect=(stage,), msg_id=msg_id,
                                     note="вопросов больше нет"):
            return
        await self._ask(t, random.choice(cfg.bye_texts), "bye")
        await TS_api.close(self.pool, t.id, "bye", "done")
        await self._log(t, "bye", "вопросов больше нет — прощание, обращение решено (done)")

    async def on_operator(self, tg_id: int, account_id: int, msg_id: int, text: str) -> None:
        """The operator typed a template of the map in the dialog (D-AS-15): an extra question -> F-more from any stage
        (its 2 h of silence close the appeal); a farewell -> F-bye, the appeal is closed (done)."""
        if TS_api.config(self.mod.svc.runtime()) is None:
            return
        t = await TS_api.open_appeal(self.pool, tg_id, account_id)
        if t is None or t.stage in WATCHED:
            return  # the deposit is watched: the operator's words do not stop Autosup (D-AS-17)
        cfg = self.mod.cfg()
        anywhere = (None, *TS_api.STAGES)
        if _ends_with(text, cfg.more_texts):
            if await TS_api.set_stage(self.pool, t.id, "F-more", expect=anywhere, asked=True, msg_id=msg_id,
                                     deadline=_after(hours=cfg.more_silence_hours), note="доп. вопрос оператора"):
                await self._log(t, f"more:{msg_id}", f"оператор задал доп. вопрос (было: {t.stage or '—'}) · F-more")
        elif _ends_with(text, cfg.bye_texts):
            if await TS_api.set_stage(self.pool, t.id, "F-bye", expect=anywhere, msg_id=msg_id,
                                      note="прощание оператора"):
                await TS_api.close(self.pool, t.id, "bye", "done")
                await self._log(t, f"bye:{msg_id}", "оператор попрощался — обращение решено (done)")
        else:
            await self._operator_phrase(t, msg_id, text)

    async def _operator_phrase(self, t: Appeal, msg_id: int, text: str) -> None:
        """The operator's own words move the appeal (D-AS-16): «взяли в работу» -> O-work, «запросили у кассы» ->
        O-hold (waiting_casher), «успешно зачислено» -> O-solved (then the extra question after the silence)."""
        cfg = self.mod.cfg()
        if t.stage in ("F-more", "F-bye", "CQ-actual"):
            return
        anywhere = (None, *TS_api.STAGES)
        if _contains(text, cfg.solved_texts):
            if await TS_api.set_stage(self.pool, t.id, "O-solved", expect=anywhere, msg_id=msg_id,
                                      deadline=_after(minutes=cfg.more_after_minutes), note="решение оператора"):
                await self._log(t, f"osolved:{msg_id}", f"оператор дал решение (было: {t.stage or '—'}) · O-solved")
        elif _contains(text, cfg.hold_texts):
            if await TS_api.set_stage(self.pool, t.id, "O-hold", expect=anywhere, msg_id=msg_id,
                                      status="waiting_casher", note="оператор ждёт кассу"):
                await self._log(t, f"ohold:{msg_id}", f"оператор ждёт кассу (было: {t.stage or '—'}) · O-hold")
        elif (_contains(text, cfg.work_texts) and t.stage not in ("O-work", "O-hold", "W-hold", "W-ticket")
              and await TS_api.set_stage(self.pool, t.id, "O-work", expect=anywhere, msg_id=msg_id,
                                         note="оператор взял в работу")):
            await self._log(t, f"owork:{msg_id}", f"оператор взял в работу (было: {t.stage or '—'}) · O-work")

    async def periodic(self) -> None:
        """The timers (customer 2026-12-02, D-AS-17): asked the ID / the code / the receipt / «эта заявка?» and
        `silence_hours` (2 h) of silence -> «закрыто игнором» (not the dates: the code or the receipt is there, the
        order is not found); no category `no_type_hours` (6 h) -> cancelled; «закрыто игнором» `final_hours` (24 h)
        -> closed for good; the watched deposits."""
        if not self._on():
            return
        cfg = self.mod.cfg()
        hours = cfg.silence_hours
        rows = await self.pool.fetch(
            "SELECT id FROM ts_appeals WHERE status = 'waiting_player' "
            "AND stage NOT IN ('CQ-actual', 'F-more', 'W-date', 'D-date', 'C-ask') "
            "AND greatest(last_msg_at, stage_asked_at) <= now() - make_interval(secs => $1::float8) LIMIT 50",
            hours * 3600)
        for row in rows:
            t = await TS_api.appeal(self.pool, int(row["id"]))
            if (t is not None and self.mod.on(t.account_id)
                    and await TS_api.close(self.pool, t.id, "silence", "ignored")):
                await self._log(t, "silence", f"игрок молчит {hours:g} ч на стадии {t.stage}: закрыто игнором "
                                              f"(откроется, если напишет в течение {cfg.final_hours:g} ч)")
        for row in await self.pool.fetch(
                "SELECT id FROM ts_appeals WHERE is_open AND NOT held AND (category IS NULL OR category = 'unknown') "
                "AND stage IN ('C', 'Q', 'C-ask') AND last_msg_at <= now() - make_interval(secs => $1::float8) "
                "LIMIT 50",
                cfg.no_type_hours * 3600):
            t = await TS_api.appeal(self.pool, int(row["id"]))
            if t is not None and self.mod.on(t.account_id) and await TS_api.close(self.pool, t.id, "no_type"):
                await self._log(t, "no_type", f"{cfg.no_type_hours:g} ч без типа кейса — обращение отменено")
        await TS_api.finalize_ignored(self.pool, cfg.final_hours)
        await self._watch()
        # The decision and the silence of the player -> the extra question (D-AS-15).
        for row in await self.pool.fetch("SELECT id FROM ts_appeals WHERE is_open AND stage = ANY($1::text[]) "
                                         "AND stage_deadline <= now() LIMIT 50", list(DECIDED)):
            t = await TS_api.appeal(self.pool, int(row["id"]))
            if t is not None and self.mod.on(t.account_id) and await TS_api.set_stage(
                    self.pool, t.id, "F-more", expect=DECIDED, asked=True,
                    deadline=_after(hours=cfg.more_silence_hours), note=f"тишина {cfg.more_after_minutes:g} мин"):
                await self._ask(t, cfg.more_texts[0], "more")
        # No answer to the extra question -> closed quietly (done), no farewell.
        for row in await self.pool.fetch("SELECT id FROM ts_appeals WHERE is_open AND stage = 'F-more' "
                                         "AND stage_deadline <= now() LIMIT 50"):
            t = await TS_api.appeal(self.pool, int(row["id"]))
            if (t is not None and self.mod.on(t.account_id)
                    and await TS_api.close(self.pool, t.id, "more_silence", "ignored")):
                await self._log(t, "more_silence", f"нет ответа на доп. вопрос {cfg.more_silence_hours:g} ч — "
                                                   f"закрыто игнором (окончательно через {cfg.final_hours:g} ч)")

    # ---- the ID ------------------------------------------------------------------------------------------------
    async def _mel(self, t: Appeal) -> str | None:
        value: str | None = await self.pool.fetchval("SELECT mel_id FROM as_openings WHERE appeal_id = $1", t.id)
        return value

    async def _ask_id(self, t: Appeal) -> None:
        if not await TS_api.set_stage(self.pool, t.id, "ID", expect=("C",), asked=True, note="MelID не прислан"):
            return
        cfg = self.mod.cfg()
        # The ID is awaited in any later message (AS_module.handle -> _register -> Opening.after_register).
        await self.pool.execute(
            "INSERT INTO as_dialogs (tg_id, account_id, contact, state, contact_at, asked_at, expires_at) "
            "VALUES ($1, $2, 'ticket', 'awaiting_id', now(), now(), now() + make_interval(secs => $3::float8)) "
            "ON CONFLICT (tg_id) DO UPDATE SET account_id = EXCLUDED.account_id, state = 'awaiting_id', "
            "asked_at = now(), ask_skipped_at = NULL, expires_at = EXCLUDED.expires_at, updated_at = now()",
            t.tg_id, t.account_id, cfg.wait_days * 86400)
        text = cfg.open_ask_id_d_text if t.category == TS_api.DEPOSIT else cfg.open_ask_id_ww_text
        await self._to_player(t, OutboundDraft(
            chat_id=t.tg_id, text=text, rule="open_ask_id", kind="client_reply", via_account=t.account_id,
            dedup_key=f"{self._key(t)}:ask_id"))

    async def _category_step(self, t: Appeal, *, expect: tuple[str, ...]) -> None:
        """The ID is known: a withdrawal - the code; a deposit - the receipt (taken at once when they are in the
        appeal already)."""
        cfg = self.mod.cfg()
        last = await TS_api.last_msg(self.pool, t.id)
        if t.category == TS_api.WITHDRAWAL:
            msgs = await TS_api.code_messages(self.pool, t.id)
            if msgs:
                await self._codes(t, msgs, expect=expect)
                return
            # No code: the only withdrawal of the player in the last days is offered (the player confirms it).
            recent = await TS_search.withdrawals_recent(self.pool, t.tg_id, self._days())
            chosen = recent[0] if len(recent) == 1 else pick_withdrawal(recent, datetime.now(UTC))
            if chosen is not None and last is not None:
                await self._forward_w(t, chosen, last, expect)
            elif await TS_api.set_stage(self.pool, t.id, "W-code", expect=expect, asked=True):
                await self._ask(t, cfg.ww_code_text, "ask_code")
            return
        if await self._by_number(t, expect):
            return  # the player gave the number of the order (D-AS-26)
        files = await TS_api.media_messages(self.pool, t.id, RECEIPTS)
        if files:
            await self._receipt(t, files[-1][0], expect=expect)
            return
        if last is not None and await self._by_hints(t, last, expect):
            return
        # No receipt: the receipt is asked (D-AS-26). The older chain (ask_amount_date) offered the only deposit of
        # the player in the last hours first.
        recent_d = (await TS_search.deposits(self.pool, t.tg_id, days=cfg.recent_deposit_hours / 24)
                    if cfg.ask_amount_date else [])
        if len(recent_d) == 1 and last is not None and recent_d[0].chat_id is not None:
            await self._forward_d(t, recent_d[0], last, expect)
        elif await TS_api.set_stage(self.pool, t.id, "D-receipt", expect=expect, asked=True):
            await self._ask(t, cfg.d_receipt_text, "ask_receipt")

    # ---- a withdrawal ------------------------------------------------------------------------------------------
    async def _codes(self, t: Appeal, msgs: list[tuple[int, list[str]]], *, expect: tuple[str, ...]) -> None:
        codes = list(dict.fromkeys(c for _, cs in msgs for c in cs))
        msg_id = msgs[0][0]
        await self._react(t, msg_id)
        found = await TS_search.withdrawals_by_codes(self.pool, t.tg_id, codes, self._days())
        if len(found) > 1:
            await self._multi(t, expect, f"выводы по кодам {', '.join(f.withdrawal.code for f in found)}",
                              code=", ".join(codes), code_msg=msg_id)
        elif not found:
            if await TS_api.set_stage(self.pool, t.id, "W-date", expect=expect, asked=True, msg_id=msg_id,
                                     note=f"коды {', '.join(codes)}: вывод не найден", code=", ".join(codes),
                                     code_msg=msg_id):
                day = await self._said_date(t)
                if day is not None:
                    await self._w_date(t, day, msg_id)  # the player named the date already
                elif not self.mod.cfg().ask_amount_date:
                    await self._not_found(t, "W-date", f"коды {', '.join(codes)}: вывод не найден; дата не "
                                                       "спрашивается (D-AS-25)")
                else:
                    await self._ask(t, self.mod.cfg().ww_date_text, "ask_date")
        else:
            await self._forward_w(t, found[0], msg_id, expect)

    async def _w_date(self, t: Appeal, day: date, msg_id: int) -> None:
        await self._react_on(t, "code_msg")
        found = await TS_search.withdrawals_on(self.pool, t.tg_id, day)
        await TS_api.set_fields(self.pool, t.id, date=day.isoformat())
        if len(found) == 1:
            await self._forward_w(t, found[0], msg_id, ("W-date",))
        else:
            await self._not_found(t, "W-date", f"выводов за {day:%d.%m.%Y}: {len(found)}")

    async def _forward_w(self, t: Appeal, f: Found, reply_to: int, expect: tuple[str, ...]) -> None:
        w = f.withdrawal
        what = {"code": w.code, "order_chat": w.chat_id, "order_msg": w.msg_id, "kassa": w.describe(),
                "amount": str(w.amount) if w.amount is not None else None,
                "success_at": f.success_at.isoformat() if f.success_at is not None else None}
        await self._forward(t, "W", w.chat_id, w.msg_id, reply_to, expect, f"вывод {w.code} в «{w.describe()}»",
                            what)

    async def _w_check(self, t: Appeal, msg_id: int) -> None:
        """The player confirmed the withdrawal: ✅ -> the term from it; no ✅ or ❌ -> unknown_ticket."""
        f = await TS_api.fields(self.pool, t.id)
        success = f.get("success_at")
        if success is None:
            if await TS_api.set_stage(self.pool, t.id, "W-check", expect=("W-order",), status="unknown_ticket",
                                     msg_id=msg_id, note="у заявки нет ✅"):
                await TS_api.set_ticket_status(self.pool, t.id, "unknown_ticket")
                await self._log(t, "check", f"игрок подтвердил вывод {f.get('code')}: у заявки нет ✅ (или ❌) — "
                                            "статус unknown_ticket")
            return
        cfg = self.mod.cfg()
        hours = cfg.ww_term_hours
        term = _term(datetime.fromisoformat(success), timedelta(hours=hours))
        code = f.get("code")
        group = await orders_match.group_of(self.pool, int(f["order_chat"]), int(f["order_msg"])) \
            if f.get("order_chat") is not None else None
        paid: dict[str, Any] = {}
        partial = False
        if group is not None and group.reason is None:
            paid = {"paid": str(group.paid), "group_amount": str(group.amount), "paying": group.paying}
            said = f"выплачено {group.paid} из {group.amount}"
            partial = group.paid > 0
            if group.full:
                await self._solved(t, msg_id, code, group, term, paid)
                return
        else:
            why = group.reason if group is not None else "карточка не найдена в orders"
            said = f"сопоставления нет ({why})"
        # Not paid in full (or not known): the regulation is 48 h from ✅ (customer 2026-12-02).
        if term == "in_term":
            await self._consultation(t, "Вывод до 48 ч")  # the class and the type before the stage
            if await TS_api.set_stage(self.pool, t.id, "W-wait", expect=("W-order",), msg_id=msg_id, term=term,
                                     deadline=_after(minutes=cfg.more_after_minutes), note=said, **paid):
                await self._ask(t, cfg.ww_wait_partial_text if partial else cfg.ww_wait_text, "wait")
                await self._log(t, "check", f"игрок подтвердил вывод {code}: {said}, от ✅ меньше {hours:g} ч — "
                                            "срок 30 мин – 48 ч (W-wait, консультация)")
        else:
            await self._problem(t, "Вывод48")
            if not await TS_api.set_stage(self.pool, t.id, "W-hold", expect=("W-order",), msg_id=msg_id, term=term,
                                         status="waiting_casher", note=said, **paid):
                return
            await self._ask(t, cfg.ww_hold_text, "hold")
            await orders_paid.react(self.mod.svc, self.mod.name, int(f["order_chat"]), int(f["order_msg"]),
                                    cfg.ww_hold_reaction, cfg.ww_hold_priority, key="hold")
            await self._log(t, "check", f"игрок подтвердил вывод {code}: {said}, от ✅ {hours:g} ч и больше — холд "
                                        "(W-hold, Вывод48, waiting_casher), 👀 на заявку; работа с кассой — оператор")

    async def _solved(self, t: Appeal, msg_id: int, code: Any, group: orders_match.Group, term: str,
                      paid: dict[str, Any]) -> None:
        """Paid in full: the receipts of the paying deposits (pictures and PDF), then «Успешно зачислено …»."""
        cfg = self.mod.cfg()
        await self._consultation(t, "Вывод финал")
        if not await TS_api.set_stage(self.pool, t.id, "W-solved", expect=("W-order",), msg_id=msg_id, term=term,
                                     deadline=_after(minutes=cfg.more_after_minutes), note="вывод оплачен", **paid):
            return
        for deposit in group.paying:
            await TS_ticket.add_deposit(self.pool, t.id, deposit, None, "match")
        rt, chats = self.mod.svc.runtime(), self.mod.svc.chats()
        receipts = [(d, c, m) for d, c, m in await orders_match.receipts(self.pool, group.paying)
                    if OBX_bufferbox.reachable(t.account_id, c, chats, rt.directory.group_role)]
        done = OutboundDraft(chat_id=t.tg_id, text=cfg.ww_solved_text, rule="flow_solved", kind="client_reply",
                             via_account=t.account_id, dedup_key=f"{self._key(t)}:solved")
        for i, (_, chat, msg) in enumerate(receipts):
            last = i == len(receipts) - 1  # the text goes after the last receipt (the chain keeps the order)
            await self._to_player(t, OutboundDraft(
                chat_id=t.tg_id, text="", rule="flow_receipt", kind="client_reply", via_account=t.account_id,
                action="forward", fwd_chat_id=chat, fwd_msg_id=msg,
                chain=[chain_step(done, reply_prev=False)] if last else [],
                dedup_key=f"{self._key(t)}:receipt:{chat}:{msg}"))
        if not receipts:
            await self._to_player(t, done)
        await self._log(t, "check", f"игрок подтвердил вывод {code}: оплачен полностью ({group.paid} из "
                                    f"{group.amount}), чеков игроку: {len(receipts)} из {len(group.paying)} — "
                                    "«Успешно зачислено» (W-solved)")

    # ---- a deposit ---------------------------------------------------------------------------------------------
    async def _receipt(self, t: Appeal, msg_id: int, *, expect: tuple[str, ...]) -> None:
        """The receipt of the player: its time is the start of the term; a PDF names its deposit by the file name."""
        row = await self.pool.fetchrow("SELECT msg_date, media_type FROM ts_appeal_messages WHERE appeal_id = $1 "
                                       "AND msg_id = $2", t.id, msg_id)
        name = await self.pool.fetchval("SELECT file_name FROM messages WHERE chat_id = $1 AND msg_id = $2 "
                                        "AND account_id = $3 ORDER BY version DESC LIMIT 1", t.tg_id, msg_id,
                                        t.account_id)
        await TS_api.set_fields(self.pool, t.id, receipt_msg=msg_id, receipt_at=row["msg_date"].isoformat(),
                                receipt_file=name)
        await self._react(t, msg_id)
        if row["media_type"] == "pdf" and not self.mod.cfg().ask_amount_date:
            await self._find_deposit(t, msg_id, name, row["msg_date"], expect)
            return
        if row["media_type"] == "pdf":
            match = await self._by_receipt(t, name, row["msg_date"])
            if match is not None:
                await self._forward_d(t, match, msg_id, expect)
                return
        if await self._by_hints(t, msg_id, expect):
            return
        if await self._quoted_requisites(t):
            # The bot gave a requisite no deposit of his has: the order is not in orders (a kassa not read) - an
            # amount alone would name old deposits (03.12 #1996: five of 2000 ₽, none his).
            if await TS_api.set_stage(self.pool, t.id, "Q", expect=expect, msg_id=msg_id, not_found=True,
                                      note="реквизит из сообщения бота не найден в заявках игрока"):
                await self._log(t, "notfound", "реквизит из сообщения бота не найден в заявках игрока — заявки "
                                               "нет в orders (касса не читается?) · Q")
            return
        if row["media_type"] == "pdf":
            numbers = TS_search.file_numbers(name)
            found = await TS_search.deposits(self.pool, t.tg_id, days=self._days(), numbers=numbers) if numbers \
                else []
            if len(found) == 1 and numbers:
                await self._forward_d(t, found[0], msg_id, expect)
                return
        hint = await self._hint_amount(t)
        if hint is not None:
            await self._d_amount(t, hint, msg_id, expect=expect)  # the amount the bot named: not asked
            return
        if not self.mod.cfg().ask_amount_date:
            # The order is not found by the receipt: the amount and the date are not asked for now (D-AS-25).
            if await TS_api.set_stage(self.pool, t.id, "Q", expect=expect, msg_id=msg_id, not_found=True,
                                      note="заявка по чеку не определена; сумма и дата не спрашиваются"):
                await self._log(t, "notfound", "автосап не определил заявку по чеку (сумма и дата не "
                                               "спрашиваются) · Q")
            return
        if await TS_api.set_stage(self.pool, t.id, "D-amount", expect=expect, asked=True, msg_id=msg_id,
                                 note="чек получен"):
            await self._ask(t, self.mod.cfg().d_amount_text, "ask_amount")

    async def _by_receipt(self, t: Appeal, name: str | None, at: datetime) -> Deposit | None:
        """The deposit of a PDF of the player (D-AS-23, D-AS-24): the same file name as the receipt he attached in
        the bot - the nearest before the PDF when the name is common («Чек.pdf»); else his only deposit whose receipt
        came in `receipt_window_hours` before the PDF (he sent another file of the same payment)."""
        window = timedelta(hours=self.mod.cfg().receipt_window_hours)
        mine = [d for d in await TS_search.deposits(self.pool, t.tg_id, days=self._days())
                if d.chat_id is not None]
        if name:
            named = [d for d in mine if d.receipt_file == name]
            if len(named) == 1:
                return named[0]
            near = [d for d in named if d.receipt_at is not None and at - window <= d.receipt_at <= at]
            if near:
                return max(near, key=lambda d: d.receipt_at or at)
        recent = [d for d in mine if d.receipt_at is not None
                  and at - window <= d.receipt_at <= at + timedelta(minutes=5)]
        return recent[0] if len(recent) == 1 else None

    async def _early_receipt(self, t: Appeal) -> bool:
        """A PDF of the player names his deposit before the ID is asked (D-AS-24): the deposit is offered at once -
        the ID is on its card."""
        files = await TS_api.media_messages(self.pool, t.id, RECEIPTS)
        if not files:
            return False
        msg_id, at, _ = files[-1]
        name = await self.pool.fetchval("SELECT file_name FROM messages WHERE chat_id = $1 AND msg_id = $2 "
                                        "AND account_id = $3 ORDER BY version DESC LIMIT 1", t.tg_id, msg_id,
                                        t.account_id)
        match = await self._by_receipt(t, name, at)
        if match is None:
            return False
        await TS_api.set_fields(self.pool, t.id, receipt_msg=msg_id, receipt_at=at.isoformat(), receipt_file=name)
        await self._react(t, msg_id)
        await self._forward_d(t, match, msg_id, ("C",))
        return True

    # ---- the deposit by the number, the file name, the candidates and the text of the receipt (D-AS-26) ---------
    async def _by_number(self, t: Appeal, expect: tuple[str, ...], *, bare_msg: int | None = None) -> bool:
        """The number of an order the player gave («Заявка #1 537 287 создана», «❌ Заявка #… отменена»,
        «Deposit ID: …»; at D-number - a 7-digit number alone): its deposit is offered."""
        for msg_id, text in reversed(await TS_api.texts(self.pool, t.id)):
            for number in AS_receipt.order_numbers(text, bare=msg_id == bare_msg):
                d = await TS_search.deposit_by_id(self.pool, number)
                if d is None:
                    continue
                if not await TS_search.is_players(self.pool, t.tg_id, number):
                    await self._log(t, f"foreign:{number}", f"заявка {number} из сообщения игрока записана на "
                                                            "другой TGID/MelID — предложена как есть")
                await self._forward_d(t, d, msg_id, expect)
                return True
        return False

    async def _find_deposit(self, t: Appeal, msg_id: int, name: str | None, at: datetime,
                            expect: tuple[str, ...]) -> None:
        """The customer's chain (2026-12-03, D-AS-26), no amount and no time asked:
        1. the file name of the PDF is the receipt of exactly one deposit of the player -> it;
        2. the requisite of the bot the player forwarded (D-AS-23) -> it;
        3. the candidates (not final, refused, cancelled by the 15 minutes of the payment, credited lately): the
           text of the PDF (PDFR) names one of them -> it; else the receipt time window (D-AS-24), else the only one;
        4. none -> the number of the order from the bot is asked (D-number)."""
        cfg = self.mod.cfg()
        days = cfg.candidate_days
        if name:
            named = [d for d in await TS_search.deposits(self.pool, t.tg_id, days=days) if d.receipt_file == name]
            if len(named) == 1:
                await self._forward_d(t, named[0], msg_id, expect)
                return
        if await self._by_hints(t, msg_id, expect):
            return
        cands = await TS_search.candidates(self.pool, t.tg_id, days=days, success_hours=cfg.success_hours)
        if cands:
            text = await self._pdf_text(t, msg_id)
            facts = AS_receipt.facts(text) if text else None
            hits = AS_receipt.match(facts, cands) if facts is not None and not facts.empty() else []
            if len(hits) == 1:
                await TS_api.set_fields(self.pool, t.id, found_by="pdf_text")
                await self._forward_d(t, hits[0], msg_id, expect)
                return
            among = hits or cands
            window = timedelta(hours=cfg.receipt_window_hours)
            near = [d for d in among if d.receipt_at is not None
                    and at - window <= d.receipt_at <= at + timedelta(minutes=5)]
            pick = near[0] if len(near) == 1 else among[0] if len(among) == 1 else None
            if pick is not None:
                await TS_api.set_fields(self.pool, t.id, found_by="candidate")
                await self._forward_d(t, pick, msg_id, expect)
                return
            note = (f"кандидатов {len(cands)}, по тексту чека {len(hits)}"
                    + ("" if text else " (текст чека не прочитан)"))
        else:
            note = "у игрока нет заявок не в финале, с отказом или отменой 15 минут"
        await self._ask_number(t, msg_id, expect, note)

    async def _ask_number(self, t: Appeal, msg_id: int, expect: tuple[str, ...], note: str) -> None:
        if await TS_api.set_stage(self.pool, t.id, "D-number", expect=expect, asked=True, msg_id=msg_id, note=note):
            await self._ask(t, self.mod.cfg().d_number_text, "ask_number")
            await self._log(t, "ask_number", f"заявка по чеку не определена ({note}) — спросили номер заявки")

    async def _on_number(self, t: Appeal, msg_id: int, text: str) -> None:
        """D-number: the number of the order, another PDF or the forwarded requisite of the bot."""
        if await self._by_number(t, ("D-number",), bare_msg=msg_id):
            return
        numbers = AS_receipt.order_numbers(text, bare=True)
        if numbers:
            await self._not_found(t, "D-number", f"заявки {numbers[0]} нет в orders (группа кассы не читается?)")
            return
        media = await self.pool.fetchval("SELECT media_type FROM ts_appeal_messages WHERE appeal_id = $1 "
                                         "AND msg_id = $2", t.id, msg_id)
        if media in RECEIPTS:
            await self._receipt(t, msg_id, expect=("D-number",))
            return
        await self._by_hints(t, msg_id, ("D-number",))

    async def _pdf_text(self, t: Appeal, msg_id: int) -> str | None:
        """The text of the PDF of the player (downloaded by the account of the dialog, PDFR); None: not read."""
        download = self.mod.svc.download
        if download is None:
            return None
        try:
            with tempfile.TemporaryDirectory(prefix="as_receipt_") as folder:
                path = await download(t.account_id, t.tg_id, msg_id, str(Path(folder) / "receipt.pdf"), urgent=True)
                if path is None:
                    return None
                return await PDFR_reader.to_text(path)
        except Exception as exc:  # a receipt that cannot be read only means: no text
            log.info("AS: the PDF %s of %s is not read: %r", msg_id, t.tg_id, exc)
            return None

    async def _hint_amount(self, t: Appeal) -> Decimal | None:
        """The amount of the order the deposit bot named in a message the player forwarded (the newest)."""
        for _, text in reversed(await TS_api.texts(self.pool, t.id)):
            amount = bot_amount(text)
            if amount is not None:
                return amount
        return None

    async def _quoted_requisites(self, t: Appeal) -> list[str]:
        return [m.group(1).strip() for _, x in await TS_api.texts(self.pool, t.id) for m in _REQUISITE.finditer(x)]

    async def _by_hints(self, t: Appeal, msg_id: int, expect: tuple[str, ...]) -> bool:
        """The requisite the deposit bot gave the player («Реквизиты: …», forwarded by him) and the amount it named
        find his deposit with no question (D-AS-23)."""
        texts = [x for _, x in await TS_api.texts(self.pool, t.id)]
        requisites = [m.group(1).strip() for x in texts for m in _REQUISITE.finditer(x)]
        if not requisites:
            return False
        amount = await self._hint_amount(t)
        found = [d for d in await TS_search.deposits(self.pool, t.tg_id, days=self._days())
                 if any(TS_search.same_requisite(d.requisite, r) for r in requisites)
                 and (amount is None or amount in (d.amount, d.receipt_amount))]
        if len(found) != 1:
            return False
        await self._forward_d(t, found[0], msg_id, expect)
        return True

    async def _d_amount(self, t: Appeal, amount: Decimal, msg_id: int, *, expect: tuple[str, ...]) -> None:
        await TS_api.set_fields(self.pool, t.id, amount=str(amount))
        await self._react_on(t, "receipt_msg")
        found = await TS_search.deposits(self.pool, t.tg_id, days=self._days(), amount=amount)
        if len(found) > 1 and (chosen := pick_deposit(found, datetime.now(UTC))) is not None:
            await self._forward_d(t, chosen, msg_id, expect)  # the not final, the newest (D-AS-27)
        elif len(found) > 1:
            await self._multi(t, expect, f"депозиты на {amount}: {', '.join(str(d.deposit_id) for d in found)}")
        elif not found:
            if await TS_api.set_stage(self.pool, t.id, "D-date", expect=expect, asked=True, msg_id=msg_id,
                                     note=f"депозит на {amount} не найден"):
                day = await self._said_date(t)
                if day is not None:
                    await self._d_date(t, day, msg_id)  # the player named the date already
                elif not self.mod.cfg().ask_amount_date:
                    await self._not_found(t, "D-date", f"депозит на {amount} не найден; дата не спрашивается "
                                                       "(D-AS-25)")
                else:
                    await self._ask(t, self.mod.cfg().d_date_text, "ask_date")
        else:
            await self._forward_d(t, found[0], msg_id, expect)

    async def _d_date(self, t: Appeal, day: date, msg_id: int) -> None:
        f = await TS_api.fields(self.pool, t.id)
        amount = Decimal(f["amount"]) if f.get("amount") else None
        await self._react_on(t, "receipt_msg")
        found = await TS_search.deposits(self.pool, t.tg_id, days=0, day=day, amount=amount)
        if not found and amount is not None:
            found = await TS_search.deposits(self.pool, t.tg_id, days=0, day=day)  # the amount may be wrong
        await TS_api.set_fields(self.pool, t.id, date=day.isoformat())
        if len(found) == 1:
            await self._forward_d(t, found[0], msg_id, ("D-date",))
        else:
            await self._not_found(t, "D-date", f"депозитов за {day:%d.%m.%Y}: {len(found)}")

    async def _forward_d(self, t: Appeal, d: Deposit, reply_to: int, expect: tuple[str, ...]) -> None:
        what = {"deposit_id": d.deposit_id, "order_chat": d.chat_id, "order_msg": d.msg_id, "kassa": d.describe(),
                "deposit_status": d.status, "triangle": d.triangle}
        if d.chat_id is None or d.msg_id is None:
            # Only a card with the receipt is shown to the player (customer 2026-12-03): no triangle, no request -
            # the order is named in a text instead (D-AS-27); the kassa only from orders_kassas, never a chat title.
            if d.triangle:  # a triangle request without a receipt: never named to the player (hotfix 2026-12-03)
                await self._not_found(t, expect[0], f"депозит {d.deposit_id} — треугольник без чека, игроку не "
                                                    "называется")
            else:
                await self._confirm_by_text(t, d, expect, what)
            return
        await self._forward(t, "D", int(d.chat_id), int(d.msg_id), reply_to, expect,
                            f"депозит {d.deposit_id} в «{d.describe()}»", what)

    async def _confirm_by_text(self, t: Appeal, d: Deposit, expect: tuple[str, ...], what: dict[str, Any]) -> None:
        cfg = self.mod.cfg()
        at = d.created_at.astimezone(MSK).strftime("%d.%m %H:%M") if d.created_at else ""
        amount = d.amount if d.amount is not None else d.receipt_amount
        text = (cfg.d_confirm_kassa_text if d.kassa else cfg.d_confirm_text).format(
            deposit=d.deposit_id, amount=_money(amount), date=at, kassa=d.kassa or "")
        fields = {**what, "order_chat": None, "order_msg": None, "by_text": True}
        if await TS_api.set_stage(self.pool, t.id, "D-order", expect=expect, asked=True,
                                  note=f"депозит {d.deposit_id} — без карточки с чеком, подтверждение текстом",
                                  **fields):
            await self._ask(t, text, f"confirm_text:{d.deposit_id}")
            await self._log(t, f"order:text:{d.deposit_id}", f"найден депозит {d.deposit_id} без карточки с чеком — "
                                                             "спросили текстом")

    async def _stuck(self, t: Appeal, deposit: int, receipt_at: datetime, *, expect: tuple[str, ...],
                     msg_id: int | None = None) -> None:
        """Депозит 30+ (D-AS-17): no ✅ and no ❌ 25 min after the receipt card - «Ускорим ваше зачисление» to the
        player, «Проверьте заявку» to the cashiers (an answer to the receipt card in the DOP group), a record in ts."""
        cfg = self.mod.cfg()
        await self._problem(t, "Депозит 30+")
        if not await TS_api.set_stage(self.pool, t.id, "D-stuck", expect=expect, msg_id=msg_id,
                                     note=f"от чека {_minutes(receipt_at)} мин", stuck_at=datetime.now(UTC).isoformat(),
                                     receipt_card_at=receipt_at.isoformat()):
            return
        await TS_ticket.add_deposit(self.pool, t.id, deposit, None, "appeal")
        await self._ask(t, cfg.d_stuck_text, "stuck")
        card = await self.pool.fetchrow(
            "SELECT m.chat_id, m.msg_id, d.mel_id, k.kassa FROM orders_deposits d "
            "LEFT JOIN LATERAL (SELECT chat_id, msg_id FROM orders_deposit_messages x "
            "  WHERE x.deposit_id = d.deposit_id AND x.kind = 'receipt' "
            "  ORDER BY x.message_date DESC LIMIT 1) m ON true "
            "LEFT JOIN orders_kassas k ON k.chat_id = m.chat_id WHERE d.deposit_id = $1", deposit)
        kassa = card["kassa"] if card is not None else None
        if card is None or card["chat_id"] is None:
            await self._log(t, "stuck", f"депозит {deposit} завис, но карточки с чеком нет — кассе не написали")
        elif not any(c == card["chat_id"] for c in self.mod.svc.chats()):
            await self._log(t, "stuck", f"депозит {deposit} завис, но ни один аккаунт не состоит в группе "
                                        f"{card['chat_id']} — кассе не написали")
        else:
            tags = " ".join(f"@{u}" for u in await orders_match.cashiers(self.pool, kassa))
            text = cfg.d_kassa_text.format(deposit=deposit, mel=card["mel_id"] or "")
            await self.mod._outbox(OutboundDraft(
                chat_id=int(card["chat_id"]), text=f"{tags}\n{text}" if tags else text, rule="flow_kassa",
                kind="notify", reply_to=int(card["msg_id"]), dedup_key=f"{self._key(t)}:kassa:{deposit}"))
        await self._ts_log(t, "stuck", cfg.d_stuck_log_text.format(
            id=t.id, kassa=kassa or "—", deposit=deposit, minutes=_minutes(receipt_at),
            player=await self.mod.who(t.tg_id)))

    async def _credited(self, t: Appeal, deposit: int) -> None:
        """The watched deposit got ✅: «Успешно зачислено», then the extra question after the silence; the delay of
        the kassa goes to ts when the deposit was stuck."""
        cfg = self.mod.cfg()
        f = await TS_api.fields(self.pool, t.id)
        if not await TS_api.set_stage(self.pool, t.id, "D-solved", expect=WATCHED, note="депозит зачислен",
                                     deadline=_after(minutes=cfg.more_after_minutes), deposit_status="success"):
            return
        await self._ask(t, cfg.d_credited_text, "credited")
        final = await self.pool.fetchval("SELECT final_at FROM orders_deposits WHERE deposit_id = $1", deposit)
        if t.stage == "D-stuck" and f.get("receipt_card_at"):
            receipt = datetime.fromisoformat(f["receipt_card_at"])
            asked = datetime.fromisoformat(f["stuck_at"]) if f.get("stuck_at") else None
            at = final or datetime.now(UTC)
            kassa = await self.pool.fetchval(
                "SELECT k.kassa FROM orders_deposit_messages m JOIN orders_kassas k ON k.chat_id = m.chat_id "
                "WHERE m.deposit_id = $1 ORDER BY m.message_date DESC LIMIT 1", deposit)
            await self._ts_log(t, "credited", cfg.d_credited_log_text.format(
                id=t.id, kassa=kassa or "—", deposit=deposit, minutes=_minutes(receipt, at),
                after=_minutes(asked, at) if asked else "—", player=await self.mod.who(t.tg_id)))
        await self._log(t, "credited", f"депозит {deposit} зачислен — «Успешно зачислено» (D-solved)")

    async def _watch(self) -> None:
        """The watched deposits (D-wait, D-stuck): ✅ -> «Успешно зачислено»; D-wait 25 min from the receipt card
        without ✅ -> D-stuck. ❌ changes nothing for now (customer: the reasons are many)."""
        cfg = self.mod.cfg()
        if not await self.pool.fetchval("SELECT to_regclass('orders_deposits') IS NOT NULL"):
            return  # no module orders: no deposits to watch
        rows = await self.pool.fetch(
            "SELECT a.id, (t.fields->>'deposit_id')::bigint AS deposit, d.status, d.receipt_at FROM ts_appeals a "
            "JOIN ts_tickets t ON t.appeal_id = a.id "
            "JOIN orders_deposits d ON d.deposit_id = (t.fields->>'deposit_id')::bigint "
            "WHERE a.is_open AND a.stage = ANY($1::text[]) LIMIT 100", list(WATCHED))
        for r in rows:
            t = await TS_api.appeal(self.pool, int(r["id"]))
            if t is None:
                continue
            if r["status"] == "success":
                await self._credited(t, int(r["deposit"]))
            elif (t.stage == "D-wait" and r["status"] == "receipt" and r["receipt_at"] is not None
                  and datetime.now(UTC) - r["receipt_at"] >= timedelta(minutes=cfg.d_stuck_minutes)):
                await self._stuck(t, int(r["deposit"]), r["receipt_at"], expect=("D-wait",))

    async def _d_check(self, t: Appeal, msg_id: int) -> None:
        """The player confirmed the deposit: the type of the case by its status; the term from his receipt."""
        f = await TS_api.fields(self.pool, t.id)
        deposit = int(f["deposit_id"])
        status_now, receipt_at = await TS_search.deposit_state(self.pool, deposit)
        status = status_now or f.get("deposit_status") or ""
        cfg = self.mod.cfg()
        if t.stage != "D-order":
            return
        # The consultations (D-AS-16): ✅ -> D-solved; the receipt is with the kassa and its 30 min have not run out
        # (the regulation counts from the receipt) -> D-wait.
        decision = None
        if status == "success":
            decision = ("D-solved", "Депозит успех", cfg.d_solved_text, "депозит в успехе")
        elif status == "receipt" and receipt_at is not None:
            if datetime.now(UTC) - receipt_at >= timedelta(minutes=cfg.d_stuck_minutes):
                await self._stuck(t, deposit, receipt_at, expect=("D-order",), msg_id=msg_id)
                return
            decision = ("D-wait", "Депозит до 30 мин", cfg.d_wait_text, "от чека меньше 25 мин")
        if decision is not None:
            stage, case_name, text, why = decision
            await self._consultation(t, case_name)
            # D-wait is watched (no extra question till the deposit is credited); D-solved: the extra question.
            deadline = None if stage == "D-wait" else _after(minutes=cfg.more_after_minutes)
            if await TS_api.set_stage(self.pool, t.id, stage, expect=("D-order",), msg_id=msg_id, note=why,
                                     deadline=deadline, deposit_status=status, receipt_card_at=receipt_at.isoformat()
                                     if receipt_at else None):
                await TS_ticket.add_deposit(self.pool, t.id, deposit,
                                            Decimal(f["amount"]) if f.get("amount") else None, "appeal")
                await self._ask(t, text, stage.lower())
                await self._log(t, "check", f"игрок подтвердил депозит {deposit}: {why} — фактаж ({stage}, "
                                            "консультация)")
            return
        case = TS_search.case_type(status, bool(f.get("triangle")))
        minutes = self.mod.cfg().d_term_minutes
        term = _term(datetime.fromisoformat(f["receipt_at"]), timedelta(minutes=minutes)) \
            if f.get("receipt_at") else None
        note = f"{case or 'тип не определён'}" + (f", {TERM_RU[term]}" if term else ", без чека")
        await self._problem(t, case)  # before the stage: D-check shows it at once
        if not await TS_api.set_stage(self.pool, t.id, "D-check", expect=("D-order",), msg_id=msg_id, note=note,
                                     term=term):
            return
        await TS_ticket.add_deposit(self.pool, t.id, deposit, Decimal(f["amount"]) if f.get("amount") else None,
                                    "appeal")
        if status != f.get("deposit_status"):
            await TS_api.set_fields(self.pool, t.id, deposit_status=status)
        await self._log(t, "check", f"игрок подтвердил депозит {f.get('deposit_id')}: тип кейса {case or '—'}; "
                                    + (f"от чека {TERM_RU[term]} ({minutes:g} мин)" if term else "чека нет")
                                    + " — статус in_progress")

    # ---- the common steps --------------------------------------------------------------------------------------
    async def _forward(self, t: Appeal, kind: str, chat: int, card: int, reply_to: int, expect: tuple[str, ...],
                       what: str, fields: dict[str, Any]) -> None:
        """The card of the order to the player + «По этой заявке обращаетесь?» (through bufferbox when needed)."""
        mod = self.mod
        if not OBX_bufferbox.reachable(t.account_id, chat, mod.svc.chats(), mod.svc.runtime().directory.group_role):
            if await TS_api.set_stage(self.pool, t.id, f"{kind}E-permission", expect=expect, note=what, **fields):
                await self._log(t, "permission", f"{what} найден, но у аккаунта {t.account_id} нет доступа к "
                                                 f"группе {chat} (и через bufferbox) · стадия {kind}E-permission")
            return
        if not await TS_api.set_stage(self.pool, t.id, f"{kind}-order", expect=expect, asked=True, note=what,
                                     **fields):
            return
        await self._log(t, f"order:{chat}:{card}", f"найден {what} — переслан игроку")
        question = OutboundDraft(chat_id=t.tg_id, text=mod.cfg().ww_confirm_text, rule="flow_confirm",
                                 kind="client_reply", dedup_key=f"{self._key(t)}:confirm:{chat}:{card}")
        await self._to_player(t, OutboundDraft(
            chat_id=t.tg_id, text="", rule="flow_order", kind="client_reply", via_account=t.account_id,
            action="forward", fwd_chat_id=chat, fwd_msg_id=card, reply_to=reply_to,
            chain=[chain_step(question, reply_prev=False)],
            dedup_key=f"{self._key(t)}:order:{chat}:{card}"))

    async def _multi(self, t: Appeal, expect: tuple[str, ...], what: str, **fields: Any) -> None:
        if await TS_api.set_stage(self.pool, t.id, "Q", expect=expect, status="multi", note=what, **fields):
            await self._log(t, "multi", f"мультобращение — {what} · статус multi")

    async def _not_found(self, t: Appeal, stage: str, what: str) -> None:
        if await TS_api.set_stage(self.pool, t.id, "Q", expect=(stage,), note=what, not_found=True):
            await self._log(t, "notfound", f"автосап не смог найти заявку, по которой обращается игрок ({what}) · Q")

    async def _to_q(self, t: Appeal, stage: str, what: str, *, msg_id: int | None = None) -> None:
        if await TS_api.set_stage(self.pool, t.id, "Q", expect=(stage,), msg_id=msg_id, note=what):
            await self._log(t, "q", f"{what} · Q")

    async def _ask(self, t: Appeal, text: str, what: str) -> None:
        await self._to_player(t, OutboundDraft(chat_id=t.tg_id, text=text, rule=f"flow_{what}", kind="client_reply",
                                               via_account=t.account_id,
                                               dedup_key=f"{self._key(t)}:{what}"))

    async def _react_on(self, t: Appeal, field: str) -> None:
        """👀 on the message the search is about (the code of the withdrawal, the receipt): a search began."""
        msg = (await TS_api.fields(self.pool, t.id)).get(field)
        if msg:
            await self._react(t, int(msg))

    async def _react(self, t: Appeal, msg_id: int) -> None:
        await self._to_player(t, OutboundDraft(
            chat_id=t.tg_id, text=self.mod.cfg().ww_reaction, rule="flow_react", kind="client_reply",
            via_account=t.account_id, action="react", target_msg_id=msg_id,
            dedup_key=f"{self._key(t)}:react:{msg_id}"))

    # ---- helpers -----------------------------------------------------------------------------------------------
    def _key(self, t: Appeal) -> str:
        """The prefix of the dedup keys of the appeal: a reopened appeal asks and forwards again (D-TS-14)."""
        return f"{self.mod.name}:flow:{t.id}" + (f".r{t.reopens}" if t.reopens else "")

    async def _ts_log(self, t: Appeal, what: str, text: str) -> None:
        """A record of the appeal in the group with the role ts (the delays of the kassas, D-AS-17)."""
        chat = self.mod.check._ts_group()
        if chat is None:
            await self._log(t, f"ts:{what}", text)
            return
        c = logcard.card("AS", f"Обращение #{t.id} · {CATEGORY_RU.get(t.category or '', 'не определена')}",
                         logcard.SUCCESS if what == "credited" else logcard.NOTICE)
        c.row("", *logcard.auto(text))
        body, entities = c.render()
        await self.mod._outbox(OutboundDraft(chat_id=chat, text=body, rule="flow_ts_log", kind="notify",
                                             entities=entities or None, dedup_key=f"{self._key(t)}:ts:{what}"))

    async def _said_date(self, t: Appeal) -> date | None:
        """A date the player wrote in the appeal («29 ноября», «29.11»), the newest; «вчера» does not count here: it
        may be about anything."""
        today = datetime.now(MSK).date()
        for _, text in reversed(await TS_api.texts(self.pool, t.id)):
            day = parse_date(text, today, relative=False)
            if day is not None:
                return day
        return None

    def _deadline(self, t: Appeal, since: datetime | None = None) -> datetime | None:
        """`ww_wait_hours` of WORKING time of the account from `since` (now): the wait of the CA question."""
        hours = self.mod.cfg().ww_wait_hours
        return self.mod.schedule(t.account_id).add_open(since or datetime.now(UTC), hours * 3600)

    async def _to_player(self, t: Appeal, draft: OutboundDraft, *, greet: bool = True,
                         only_greeting: bool = False) -> None:
        """A write to the player (AutosupModule.to_player): the working time, the greeting when it is due."""
        await self.mod.to_player(t.tg_id, t.account_id, draft, greet=greet, only_greeting=only_greeting)

    async def _log(self, t: Appeal, what: str, text: str) -> None:
        """A card of the appeal in `logs` (D-LOG-1): the appeal and its category, what happened, the player."""
        c = logcard.card("AS", f"Обращение #{t.id} · {CATEGORY_RU.get(t.category or '', 'не определена')}",
                         log_kind(what))
        c.row("", *logcard.auto(text))
        c.row("игрок", *await self.mod.who_parts(t.tg_id))
        self.mod.svc.notify(c, dedup_key=f"{self._key(t)}:log:{what}")


# The kind of a record in `logs` by its key (D-LOG-1): the emoji of the card.
_LOG_KINDS = (("order", logcard.SUCCESS), ("credited", logcard.SUCCESS), ("bye", logcard.SUCCESS),
              ("notfound", logcard.FAIL), ("ask_number", logcard.FAIL), ("multi", logcard.FAIL),
              ("permission", logcard.NOTICE), ("stuck", logcard.NOTICE), ("foreign", logcard.NOTICE),
              ("ca_timeout", logcard.NOTICE), ("ts:", logcard.NOTICE))


def log_kind(what: str) -> str:
    return next((kind for key, kind in _LOG_KINDS if what.startswith(key)), logcard.INFO)


# The question each waiting stage asked (the end of its dedup key): unsent when the stage is left (D-AS-27).
_ASK_OF = {"W-code": "ask_code", "D-receipt": "ask_receipt", "D-amount": "ask_amount", "W-date": "ask_date",
           "D-date": "ask_date", "C-ask": "ask_type"}

# The decisions: then the silence -> the extra question (D-AS-15, D-AS-16).
DECIDED = ("W-solved", "W-wait", "D-solved", "W-how", "O-solved")
# The deposits Autosup watches till ✅ (D-AS-17): the player's and the operator's messages change nothing there.
WATCHED = ("D-wait", "D-stuck")
# A message of the player there: thanks -> the farewell; anything else -> the operator (Q).
AFTER_DECISION = (*DECIDED, "F-more")


def _after(*, hours: float = 0.0, minutes: float = 0.0) -> datetime:
    return datetime.now(UTC) + timedelta(hours=hours, minutes=minutes)


def _ends_with(text: str, templates: list[str]) -> bool:
    """The operator's message is a template (after a greeting, in any case and punctuation)."""
    norm = _normal(text)
    return bool(norm) and any(_normal(x) and norm.endswith(_normal(x)) for x in templates)


def _minutes(start: datetime, end: datetime | None = None) -> int:
    return max(0, int(((end or datetime.now(UTC)) - start).total_seconds() // 60))


def _money(x: Any) -> str:
    if x is None:
        return "—"
    v = Decimal(str(x))
    return f"{v:,.0f}".replace(",", " ") if v == v.to_integral_value() else f"{v:,.2f}".replace(",", " ")


def pick_deposit(found: list[Deposit], now: datetime) -> Deposit | None:
    """Several deposits fit (D-AS-27): the not final ones (no ✅, no ❌) first; of those made in the last 24 h - the
    newest (its receipt, else its creation). None: none in 24 h."""
    def when(d: Deposit) -> datetime | None:
        return d.receipt_at or d.created_at
    open_ = [d for d in found if d.status in ("open", "receipt")]
    pool = open_ or found
    fresh = [d for d in pool if (w := when(d)) is not None and now - timedelta(hours=24) <= w <= now]
    return max(fresh, key=lambda d: when(d) or now) if fresh else None


def pick_withdrawal(found: list[Found], now: datetime) -> Found | None:
    """Several withdrawals and no code (D-AS-27): the newest of the last 24 h by its ✅ (else its card)."""
    def when(f: Found) -> datetime:
        return f.success_at or f.withdrawal.message_date
    fresh = [f for f in found if now - timedelta(hours=24) <= when(f) <= now]
    return max(fresh, key=when) if fresh else None


def _contains(text: str, phrases: list[str]) -> bool:
    """The operator's message has one of the phrases (any case and punctuation)."""
    norm = f" {_normal(text)} "
    return any(_normal(p) and f" {_normal(p)} " in norm for p in phrases)


def from_closing(text: str, answers: list[str]) -> bool:
    """«нет», «спасибо», «нет, спасибо», «понял, спасибо» - the whole answer is one or two of `answers`."""
    from autocash.modules.autosup.AS_open import closing
    return closing(text, answers)


def _term(start: datetime, term: timedelta) -> str:
    return "in_term" if datetime.now(UTC) - start < term else "overdue"


# ---- the answers of the player -----------------------------------------------------------------------------------
_NOT_WORD = re.compile(r"[^0-9a-zа-я+ ]+")


def _normal(text: str) -> str:
    return " ".join(_NOT_WORD.sub(" ", (text or "").lower().replace("ё", "е")).split())


def said(text: str, answers: list[str]) -> bool:
    """The whole answer is one of `answers` («да», «да, эта») or starts with one of them followed by more words."""
    norm = _normal(text)
    if not norm:
        return False
    known = {_normal(a) for a in answers}
    words = norm.split()
    return any(" ".join(words[:i]) in known for i in range(len(words), 0, -1))


_DATE = re.compile(r"(?<!\d)(\d{1,2})[./-](\d{1,2})(?:[./-](\d{2,4}))?(?!\d)")
_RELATIVE = {"сегодня": 0, "вчера": 1, "позавчера": 2}
_MONTHS = ("январ", "феврал", "март", "апрел", "ма", "июн", "июл", "август", "сентябр", "октябр", "ноябр", "декабр")
# «30го», «30-го», «30-ого», «30 числа», «30го числа»: that day of this month, or of the last one.
_DAY_ONLY = re.compile(r"(?<![\d.,])(\d{1,2})\s*(?:-\s*)?(?:го|ого|числа)(?![а-я])")
_WORD_DATE = re.compile(r"(?<!\d)(\d{1,2})\s+(январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|"
                        r"декабр)[а-я]*(?:\s+(\d{4}))?")


def parse_date(text: str, today: date, *, relative: bool = True) -> date | None:
    """«12.11», «12.11.26», «12/11/2026», «29 ноября», «сегодня», «вчера», «позавчера» (`relative`); a date without
    a year is the last such day up to today."""
    norm = _normal(text)
    if relative:
        for word, back in _RELATIVE.items():
            if word in norm.split():
                return today - timedelta(days=back)
    m = _DATE.search(text or "")
    w = _WORD_DATE.search(norm) if m is None else None
    if m is None and w is None:
        d = _DAY_ONLY.search((text or "").lower())
        if d is None or not 1 <= int(d.group(1)) <= 31:
            return None
        day = int(d.group(1))
        year, month = today.year, today.month
        for _ in range(3):  # this month, else the months before (a day that is not in a month is skipped)
            try:
                found = date(year, month, day)
            except ValueError:
                found = None
            if found is not None and found <= today:
                return found
            year, month = (year - 1, 12) if month == 1 else (year, month - 1)
        return None
    if m is not None:
        day, month, given = int(m.group(1)), int(m.group(2)), m.group(3)
    else:
        assert w is not None
        stem = w.group(2)
        day, month, given = int(w.group(1)), _MONTHS.index("ма" if stem in ("май", "мая") else stem) + 1, w.group(3)
    year = int(given) if given else today.year
    if year < 100:
        year += 2000
    try:
        found = date(year, month, day)
    except ValueError:
        return None
    if given is None and found > today:
        try:
            found = date(year - 1, month, day)
        except ValueError:
            return None
    return found


_REQUISITE = re.compile(r"Реквизиты:\s*([^\n]+)")
_BOT_AMOUNT = re.compile(r"(?:точную сумму|Выбрана сумма|Сумма пополнения:?|Сумма:)\s*"
                         r"([\d][\d  ]*(?:[.,]\d{1,2})?)", re.IGNORECASE)
_BOT_TEXT = re.compile(r"Метод пополнения|EPOS ID|Реквизиты:|Профиль пользователя|Заявка\s*#", re.IGNORECASE)


def bot_amount(text: str) -> Decimal | None:
    """The amount the deposit bot named («Переведите точную сумму 1000 рублей», «Выбрана сумма 1 000 ₽»)."""
    m = _BOT_AMOUNT.search(text or "")
    if m is None:
        return None
    try:
        return Decimal(re.sub(r"\s", "", m.group(1)).replace(",", "."))
    except InvalidOperation:
        return None


def amount_of(text: str) -> Decimal | None:
    """The amount in a message of the player: the bot's phrase first; another forwarded bot message (the method
    with its limits «310 - 2 001», the profile, the order) names no amount (D-AS-23: 310 was taken so)."""
    named = bot_amount(text)
    if named is not None:
        return named
    if _BOT_TEXT.search(text or ""):
        return None
    return parse_amount(text)


# Not a number glued to a file name or a date («Документ-2026-12-03…», «receipt_03.12.2026»).
_AMOUNT = re.compile(r"(?<![\d.,\-_A-Za-zА-Яа-яЁё])(\d{1,3}(?:[  ]\d{3})+|\d{2,7})(?:[.,](\d{1,2}))?(?![\d\-_])")


def parse_amount(text: str) -> Decimal | None:
    """The amount of an order in a message: «5000», «5 000», «1500.50», «5000р» (the first number of 2-7 digits)."""
    m = _AMOUNT.search(text or "")
    if m is None:
        return None
    whole = re.sub(r"\s", "", m.group(1))
    try:
        return Decimal(f"{whole}.{m.group(2)}" if m.group(2) else whole)
    except InvalidOperation:
        return None
