"""AS 1.5: the engine of the stages (AS_manifest.md, D-AS-28).

A stage is an action + the waiting for its result. On entering a stage its action runs (ACTIONS): it gives a result
at once (a search, a check) or leaves the stage waiting - for a reply of the player (read by `expect` after his
silence), a timer (`wait_s`) or the timeout of the reply (`timeout_s`). The result goes through the transitions of the
directory: the next stage, the category and the case type to set, or the close of the appeal.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from autocash.core import logcard
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.modules.autosup_1_5 import AS_api, AS_debug, AS_greet, AS_locks, AS_receipt, AS_search, AS_variants
from autocash.modules.autosup_1_5.AS_directory import Stage
from autocash.modules.orders import orders_contract
from autocash.modules.ticket_system import TS_contract
from autocash.modules.ticket_system.TS_contract import code_candidates

if TYPE_CHECKING:
    from autocash.modules.autosup_1_5.AS_module import Autosup15Module

log = logging.getLogger(__name__)

PREFIX = "AS1.5"
PDF = "pdf"
MAX_HOPS = 20  # the results given at once in a row: more is a loop in the directory
RETRIES = 3  # a stage that fails (or hangs) this many times in a row goes to the operator (D-AS-31)
PDF_WAIT_S = 2.0  # the PDF of the receipt is still being read: the stage is entered again this soon (TZ-06)
RETRY_S = 60.0  # the pause before a failed stage is tried again
STUCK_S = 60.0  # an open appeal with nothing to wait for this long hangs
HOLD = "hold"  # the action of a hold stage (РО): it waits for an event outside the dialog, it never hangs
RETURN_HOURS = 24.0  # an appeal closed by the silence of the player: his return within this asks about its order


def fields_of(row: Any) -> dict[str, Any]:
    value = row["fields"]
    return dict(value) if isinstance(value, dict) else json.loads(value or "{}")


def _span(seconds: float) -> str:
    return f"{int(seconds // 60)} мин" if seconds >= 60 else f"{int(seconds)} с"


class Restricted(RuntimeError):
    """The account of the dialog cannot write now (PEER_FLOOD): the appeal goes to the operator at once."""


class Engine:
    def __init__(self, mod: Autosup15Module) -> None:
        self.mod = mod

    @property
    def pool(self) -> Any:
        return self.mod.svc.db.pool

    # ---- appeals ------------------------------------------------------------------------------------------------
    async def appeal(self, appeal_id: int) -> Any:
        """The appeal with its answering channel; None - merged into another one (TS, the same order) or deleted."""
        return await self.pool.fetchrow("SELECT * FROM as15_appeals WHERE id = $1", appeal_id)

    async def merged(self, appeal_id: int) -> None:
        """The appeal was merged by Ticket System into another one about the same order (TZ-13 3.4.3): its processing
        stops here, the kept appeal goes on (its channels - this one too)."""
        keep = await self.pool.fetchval("SELECT merged_into FROM ts_v_appeals WHERE id = $1", appeal_id)
        if keep is None:
            return
        await self.journal(appeal_id, "merged", None, keep, "та же заявка")
        if await self.appeal(int(keep)) is not None:
            await self.notify(int(keep), f"склеено с #{appeal_id} (та же заявка)", logcard.INFO)

    async def journal(self, appeal_id: int, what: str, before: Any, after: Any, note: str = "") -> None:
        await self.pool.execute("INSERT INTO as15_journal (appeal_id, field, before, after, note) "
                                "VALUES ($1, $2, $3, $4, $5)", appeal_id, what,
                                None if before is None else str(before), None if after is None else str(after),
                                note or None)
        await self.mod.debug.journal(appeal_id, what, before, after, note)

    async def open(self, tg_id: int, account_id: int, first: str = "GREET", *, debug: bool = False,
                   fields: dict[str, Any] | None = None, origin: str = "pool") -> int:
        appeal_id: int = await self.pool.fetchval(
            "INSERT INTO as15_appeals (tg_id, account_id, stage, debug, fields, origin) "
            "VALUES ($1, $2, $3, $4, $5::jsonb, $6) RETURNING id", tg_id, account_id, first, debug,
            json.dumps(fields or {}, ensure_ascii=False), origin)
        await self.journal(appeal_id, "status", None, "open")
        await self.notify(appeal_id, "открыто", logcard.INFO)
        return appeal_id

    async def take(self, appeal_id: int, msg_id: int, at: datetime, text: str, media: str | None,
                   file_name: str | None) -> None:
        """A message of the player in the appeal: kept; a waiting stage reads it after his silence."""
        await self.pool.execute(AS_api.TAKE, appeal_id, msg_id, at, text, media, file_name)
        row = await self.appeal(appeal_id)
        if row is None:
            return
        stage = self.mod.directory.stages.get(row["stage"])
        first = stage is not None and stage.step == 1  # GREET, RETURN: the player says what the question is
        wait = self.mod.cfg().open_wait_s if first else self.mod.cfg().reply_wait_s
        due = datetime.now(UTC) + timedelta(seconds=self.mod.debug.reply_wait(row, wait))
        if row["status"] == "open" and stage is not None and stage.expect is not None:
            await self.pool.execute("UPDATE as15_appeals SET reply_at = $2, last_msg_at = $3, updated_at = now() "
                                    "WHERE id = $1", appeal_id, due, at)
        else:
            await self.pool.execute("UPDATE as15_appeals SET last_msg_at = $2, updated_at = now() WHERE id = $1",
                                    appeal_id, at)

    async def due(self) -> list[int]:
        return [int(r["id"]) for r in await self.pool.fetch(
            "SELECT id FROM as15_appeals WHERE status = 'open' AND (reply_at <= now() OR timer_at <= now() "
            "OR timeout_at <= now()) ORDER BY id")]

    async def tick(self, appeal_id: int) -> None:
        """The waiting of the stage ended: a reply (after the silence), the timer or the timeout."""
        row = await self.appeal(appeal_id)
        if row is None or row["status"] != "open":
            return
        now = datetime.now(UTC)
        stage = self.mod.directory.stages[row["stage"]]
        retry = fields_of(row).get("retry")
        if retry and row["timer_at"] is not None and row["timer_at"] <= now:
            await self.pool.execute("UPDATE as15_appeals SET fields = fields - 'retry', timer_at = NULL, "
                                    "reply_at = CASE WHEN $2 THEN now() END, updated_at = now() WHERE id = $1",
                                    appeal_id, retry == "read")
            if retry != "read":
                await self.resume(appeal_id, "повтор после ошибки")
            return
        if row["reply_at"] is not None and row["reply_at"] <= now:
            try:
                result = await self.read_reply(row, stage)
            except Exception as exc:
                await self.failed(appeal_id, exc, "read")
                return
        elif row["timer_at"] is not None and row["timer_at"] <= now:
            result = "timer"
        else:
            result = "timeout"
            waited = (now - row["stage_at"]).total_seconds()
            await self.notify(appeal_id, f"таймаут ожидания ({_span(waited)} без ответа игрока)", logcard.INFO)
        if stage.action == HOLD and result in ("reply", "timer"):
            try:
                await self.hold_event(row, stage, result)
            except Exception as exc:
                await self.failed(appeal_id, exc, "enter")
            return
        await self.pool.execute("UPDATE as15_appeals SET reply_at = NULL, timer_at = NULL, timeout_at = NULL "
                                "WHERE id = $1", appeal_id)
        try:
            await self.result(appeal_id, result)
        except Exception as exc:
            await self.failed(appeal_id, exc, "enter")
            return
        await self.pool.execute("UPDATE as15_appeals SET fields = fields - 'err_stage' - 'err_n' - 'stuck_n' "
                                "WHERE id = $1 AND fields ?| array['err_stage', 'stuck_n']", appeal_id)

    async def resume(self, appeal_id: int, note: str) -> None:
        """Enter the current stage again (after an error or a hang) and go on by its result."""
        row = await self.appeal(appeal_id)
        try:
            nxt = await self.enter(appeal_id, row["stage"], note=note)
            if nxt is not None:
                await self.result(appeal_id, nxt)
        except Exception as exc:
            await self.failed(appeal_id, exc, "enter")

    async def failed(self, appeal_id: int, exc: BaseException, phase: str) -> None:
        if isinstance(exc, Restricted):  # nothing to try again: the account cannot write (D-AS-51)
            await self.pool.execute("UPDATE as15_appeals SET fields = fields || '{\"stale\": true}' WHERE id = $1",
                                    appeal_id)
            await self.enter(appeal_id, "HANDOVER", note="аккаунт ограничен на отправку (PEER_FLOOD)")
            return
        await self._failed(appeal_id, exc, phase)

    async def _failed(self, appeal_id: int, exc: BaseException, phase: str) -> None:
        """A stage failed: a card in logs; the stage is tried again in RETRY_S (the reading of the reply - read
        again, else the stage entered again); after RETRIES failures in a row - the operator. Never left hanging."""
        log.exception("AS1.5: appeal #%s, %s", appeal_id, phase, exc_info=exc)
        row = await self.appeal(appeal_id)
        if row is None or row["status"] != "open":
            return
        f = fields_of(row)
        n = int(f.get("err_n", 0)) + 1 if f.get("err_stage") == row["stage"] else 1
        await self.pool.execute(
            "UPDATE as15_appeals SET fields = fields || jsonb_build_object('err_stage', $2::text, 'err_n', $3::int, "
            "'retry', $4::text), reply_at = NULL, timer_at = now() + make_interval(secs => $5::float8), "
            "updated_at = now() WHERE id = $1", appeal_id, row["stage"], n, phase, self._retry_s(row))
        last = n >= RETRIES
        await self.notify(appeal_id, f"обработка упала, попытка {n} из {RETRIES}", logcard.ERROR,
                          reason=f"{type(exc).__name__}: {exc}"[:300]
                          + (" — передаю оператору" if last else f" — повтор через {_span(self._retry_s(row))}"))
        if last:
            await self.pool.execute("UPDATE as15_appeals SET fields = fields - 'retry', timer_at = NULL WHERE id = $1",
                                    appeal_id)
            try:
                await self.enter(appeal_id, "HANDOVER", note=f"ошибка стадии {row['stage']} {RETRIES} раза подряд")
            except Exception:
                log.exception("AS1.5: appeal #%s is not handed to the operator", appeal_id)

    def _retry_s(self, row: Any) -> float:
        return self.mod.debug.timer(row, RETRY_S, AS_debug.FAST_WAIT_S) or RETRY_S

    @asynccontextmanager
    async def locked(self, appeal_id: int) -> AsyncIterator[Any]:
        """The appeal read again under the lock of its dialog, at most `tick_timeout_s` (TZ-06): the watchers run
        without a lock of the module. None: the appeal is gone."""
        row = await self.appeal(appeal_id)
        if row is None:
            yield None
            return
        async with self.mod.locks.row(row), asyncio.timeout(self.mod.cfg().tick_timeout_s):
            yield await self.appeal(appeal_id)

    async def watch(self) -> None:
        """DOP<30 is watched (D-AS-31): when 30 min from the receipt are over, the order is checked again. Credited -
        the watching ends; not credited, refused or cancelled - «требуется помощь оператора» in logs and an appeal
        still led by Autosup goes to the operator. Watched while the appeal is open or closed less than 24 h ago."""
        for row in await self.pool.fetch(
                "SELECT * FROM as15_appeals WHERE fields ? 'watch_at' AND NOT fields ? 'watch_done' "
                "AND (fields->>'watch_at')::timestamptz <= now() "
                "AND (status <> 'closed' OR closed_at > now() - interval '24 hours') ORDER BY id"):
            try:
                async with self.locked(int(row["id"])) as fresh:
                    if fresh is None or "watch_done" in fields_of(fresh):
                        continue
                    row = fresh
                    appeal_id = int(row["id"])
                    f = fields_of(row)
                    if f.get("ww_chat") is not None:
                        await self._watch_withdrawal(row, f)
                        continue
                    deposit = f.get("deposit_id")
                    d = await self.deposit_by_id(row, int(deposit)) if deposit is not None else None
                    state = "gone" if d is None else "success" if d.status == "success" else d.status
                    await self.pool.execute("UPDATE as15_appeals SET fields = fields "
                                            "|| jsonb_build_object('watch_done', $2::text) WHERE id = $1",
                                            appeal_id, state)
                    await self.journal(appeal_id, "watch", None, state)
                    if state in ("success", "gone"):
                        continue
                    if state not in ("rejected", "cancelled"):
                        await self.to_dop30plus(row)  # 30 min from the receipt, no ✅: the case DOP>30 (D-AS-32)
                        continue
                    why = {"rejected": "заявка отклонена кассой (❌)", "cancelled": "заявка отменена"}[state]
                    if row["status"] == "open":
                        await self.enter(appeal_id, "HANDOVER", note=f"слежение DOP<30: {why}")
                    else:
                        await self.notify(appeal_id, "требуется помощь оператора", logcard.IMPORTANT,
                                          reason=f"слежение DOP<30: {why}")
            except TimeoutError:
                log.warning("AS1.5: appeal #%s watch timeout", row["id"])
        await self.watch_holds()

    async def watch_holds(self) -> None:
        """The hold of DOP>30: ✅ of the deposit -> the result success (DOP>30-DONE); ❌ / cancel -> rejected /
        cancelled (the operator)."""
        holds = [code for code, st in self.mod.directory.stages.items() if st.action == HOLD]
        for row in await self.pool.fetch("SELECT * FROM as15_appeals WHERE status = 'open' AND stage = ANY($1)",
                                         holds):
            try:
                async with self.locked(int(row["id"])) as fresh:
                    if fresh is None or fresh["status"] != "open" or fresh["stage"] != row["stage"]:
                        continue
                    row = fresh
                    f = fields_of(row)
                    if f.get("ww_chat") is not None:
                        state, _ = await self.withdrawal_state(f)
                        result = {"paid": "success", "rejected": "rejected", "gone": "cancelled"}.get(state)
                    else:
                        deposit = f.get("deposit_id")
                        d = await self.deposit_by_id(row, int(deposit)) if deposit is not None else None
                        done = d is not None and d.status in ("success", "rejected", "cancelled")
                        result = d.status if done and d is not None else None
                    if result is None:
                        continue
                    appeal_id = int(row["id"])
                    await self.pool.execute("UPDATE as15_appeals SET reply_at = NULL, timer_at = NULL, "
                                            "timeout_at = NULL, fields = fields - 'hold_pending' WHERE id = $1",
                                            appeal_id)
                    try:
                        await self.result(appeal_id, result)
                    except Exception as exc:
                        await self.failed(appeal_id, exc, "enter")
            except TimeoutError:
                log.warning("AS1.5: appeal #%s watch_holds timeout", row["id"])

    async def _watch_withdrawal(self, row: Any, f: dict[str, Any]) -> None:
        """WW<48 at the end of its 48 h from ✅: paid - the watching ends; else the case WW>48 (D-AS-35)."""
        appeal_id = int(row["id"])
        state, _ = await self.withdrawal_state(f)
        await self.pool.execute("UPDATE as15_appeals SET fields = fields || jsonb_build_object('watch_done', "
                                "$2::text) WHERE id = $1", appeal_id, state)
        await self.journal(appeal_id, "watch", None, state)
        if state in ("paid", "gone"):
            return
        await self.to_hold(row, "WW>48-START", "WW", "WW>48", "слежение WW<48: 48 ч от ✅ истекли, выплаты нет")

    async def to_dop30plus(self, row: Any) -> None:
        await self.to_hold(row, "DOP>30-START", "DOP", "DOP>30", "слежение DOP<30: регламент 30 мин от чека истёк, "
                                                                 "✅ нет")

    async def to_hold(self, row: Any, start: str, category: str, case_type: str, why: str) -> None:
        """The order of the appeal is still not done at the end of its regulation: the hold case. An appeal led by
        Autosup goes on there; a closed one - a new appeal about the same order (when the pair has none open); an
        appeal with the operator - a card only."""
        appeal_id = int(row["id"])
        if row["status"] == "open":
            await self.jump(appeal_id, start, category, case_type, why)
            return
        busy = await self.pool.fetchval(AS_api.IS_OPEN, row["tg_id"], row["account_id"])
        if row["status"] == "operator" or busy is not None:
            other = f"; у игрока открыто обращение #{busy}" if busy and busy != appeal_id else ""
            await self.notify(appeal_id, "требуется помощь оператора", logcard.IMPORTANT, reason=f"{why}{other}")
            return
        f = fields_of(row)
        keep: dict[str, Any] = {k: f[k] for k in ("deposit_id", "found_by", "ww_chat", "ww_msg", "ww_code") if k in f}
        new_id = await self.open(int(row["tg_id"]), int(row["account_id"]), debug=bool(row["debug"]),
                                 fields={**keep, "return_of": appeal_id}, origin=row["origin"])
        await self.order_mark(await self.appeal(new_id), on=True)
        await self.jump(new_id, start, category, case_type, f"{why} (по обращению #{appeal_id})")

    async def jump(self, appeal_id: int, code: str, category: str, case_type: str, note: str) -> None:
        """Move the appeal into a stage from outside its transitions (a watcher): the category and the case type set,
        the waiting cleared, the stage entered and its result followed."""
        row = await self.appeal(appeal_id)
        await self.pool.execute("UPDATE as15_appeals SET category = $2, case_type = $3, reply_at = NULL, "
                                "timer_at = NULL, timeout_at = NULL WHERE id = $1", appeal_id, category, case_type)
        if row["category"] != category:
            await self.journal(appeal_id, "category", row["category"], category, note)
        if row["case_type"] != case_type:
            await self.journal(appeal_id, "case_type", row["case_type"], case_type, note)
            await self.notify(appeal_id, f"тип кейса — {self.mod.directory.case_types[case_type][2]}", logcard.INFO)
        try:
            nxt = await self.enter(appeal_id, code, note=note)
            if nxt is not None:
                await self.result(appeal_id, nxt)
        except Exception as exc:
            await self.failed(appeal_id, exc, "enter")

    # ---- the hold (РО) of DOP>30 -----------------------------------------------------------------------------------
    async def hold_event(self, row: Any, stage: Stage, kind: str) -> None:
        """A message of the player in the hold (`reply`): the next phrase of the pool is due `gaps_min[n]` after the
        last message of Autosup (the start, then each phrase); several messages before it - one phrase. The due
        moment (`timer`): the phrase, one more push to the kassa; the `hung_after`-th phrase - «обращение повисло»."""
        appeal_id = int(row["id"])
        f = fields_of(row)
        n = int(f.get("hold_n", 0))
        now = datetime.now(UTC)
        if kind == "reply":
            if f.get("hold_pending"):
                await self.pool.execute("UPDATE as15_appeals SET reply_at = NULL WHERE id = $1", appeal_id)
                return
            gaps = [float(g) for g in stage.params.get("gaps_min", [15, 30, 60])]
            gap = self.mod.debug.timer(row, gaps[min(n, len(gaps) - 1)] * 60, AS_debug.FAST_WAIT_S) or 0.0
            last = datetime.fromisoformat(f["hold_last"]) if f.get("hold_last") else row["stage_at"]
            due = max(now, last + timedelta(seconds=gap))
            await self.pool.execute("UPDATE as15_appeals SET reply_at = NULL, timer_at = $2, fields = fields || "
                                    "'{\"hold_pending\": true}' WHERE id = $1", appeal_id, due)
            await self.journal(appeal_id, "hold", None, "ждёт", f"фраза {n + 1} в {due.isoformat()}")
            return
        await self.pool.execute("UPDATE as15_appeals SET timer_at = NULL WHERE id = $1", appeal_id)
        if not f.get("hold_pending"):
            return
        used = list(f.get("hold_used", []))
        pool = self.mod.directory.phrases.get(str(stage.params.get("pool", "RO")), [])
        # Not twice in one appeal, nor again for this player while there are unseen ones (D-AS-43).
        phrase = await AS_variants.pick(self.pool, int(row["tg_id"]), str(stage.params.get("pool", "RO")),
                                        [p for p in pool if p not in used] or pool)
        n += 1
        await self.pool.execute(
            "UPDATE as15_appeals SET fields = (fields - 'hold_pending') || jsonb_build_object('hold_n', $2::int, "
            "'hold_last', $3::text, 'hold_used', $4::jsonb) WHERE id = $1",
            appeal_id, n, now.isoformat(), json.dumps([*used, phrase]))
        if phrase:
            await self.say(row, stage, phrase)
        await self.journal(appeal_id, "hold", n - 1, n, phrase)
        kassa = self.mod.directory.stages.get(str(stage.params.get("kassa_stage", "")))
        if kassa is not None:
            await self.kassa_push(row, kassa, n + 1)
        if n == int(stage.params.get("hung_after", 3)):
            await self.notify(appeal_id, "обращение повисло", logcard.NOTICE,
                              reason=f"{n} фразы ожидания игроку, ✅ по заявке нет")

    async def order_card(self, row: Any) -> dict[str, Any] | None:
        """The card of the order of the appeal for the pushes: chat, msg, kassa, number, MelID; None - no order.
        A withdrawal (fields ww_chat / ww_msg / ww_code) - its card in the WW group; a deposit - its receipt card."""
        f = fields_of(row)
        if f.get("ww_chat") is not None:
            w = await self.pool.fetchrow(
                "SELECT w.mel_id, k.kassa FROM orders_v_withdrawals w "
                "LEFT JOIN orders_v_kassas k ON k.chat_id = w.chat_id "
                "WHERE w.chat_id = $1 AND w.msg_id = $2", int(f["ww_chat"]), int(f["ww_msg"]))
            return {"chat": int(f["ww_chat"]), "msg": int(f["ww_msg"]), "kassa": w["kassa"] if w else None,
                    "number": f.get("ww_code"), "mel": (w["mel_id"] if w else None) or await self._mel(row),
                    "what": f"вывод {f.get('ww_code')}"}
        deposit = f.get("deposit_id")
        d = await self.deposit_by_id(row, int(deposit)) if deposit is not None else None
        if d is None:
            return None
        mel = await self.pool.fetchval("SELECT mel_id FROM orders_v_deposits WHERE deposit_id = $1", d.deposit_id)
        return {"chat": d.chat_id, "msg": d.msg_id, "kassa": d.kassa, "number": d.deposit_id,
                "mel": mel or await self._mel(row), "what": f"заявка {d.deposit_id}"}

    async def _mel(self, row: Any) -> str:
        mel = await self.pool.fetchval("SELECT mel_id FROM players_v_links WHERE tg_id = $1 AND state = 'active' "
                                       "ORDER BY mel_id LIMIT 1", row["tg_id"])
        return str(mel or "")

    async def kassa_push(self, row: Any, stage: Stage, k: int) -> None:
        """Push k to the kassa: an answer to the card of the order (the receipt card of a deposit, the card of a
        withdrawal) with the cashiers tagged; the text - `params.kassa[k-1]` (the last for every further push);
        {deposit} / {code} - the number of the order, {mel} - the MelID."""
        appeal_id = int(row["id"])
        texts = list(stage.params.get("kassa", []))
        card = await self.order_card(row)
        if not texts or card is None:
            return
        if card["chat"] is None or card["msg"] is None:
            await self.notify(appeal_id, "кассе не написали", logcard.NOTICE,
                              reason=f"{card['what']}: нет карточки в группе кассы")
            return
        if row["debug"] and self.mod.svc.runtime().group_role(int(card["chat"])) != AS_debug.GROUP_ROLE:
            # The debug mode never writes to a real kassa: only to a card of a group asdebug (D-AS-33).
            await self.mod.debug.say(int(row["tg_id"]), int(row["account_id"]),
                                     f"{AS_debug.MARK} пуш {k} кассе не отправлен: {card['what']} не из группы "
                                     "asdebug (отладка не пишет в настоящие кассы)", key=f"kassa:{appeal_id}:{k}")
            await self.journal(appeal_id, "kassa", None, k, "debug: не отправлен")
            return
        if int(card["chat"]) not in self.mod.svc.chats():
            await self.notify(appeal_id, "кассе не написали", logcard.NOTICE,
                              reason=f"ни один аккаунт не состоит в группе {card['chat']}")
            return
        text = texts[min(k, len(texts)) - 1].format(deposit=card["number"], code=card["number"], mel=card["mel"])
        tags = " ".join(f"@{u}" for u in await orders_contract.cashiers(self.pool, card["kassa"]))
        await self.mod.outbox(OutboundDraft(
            chat_id=int(card["chat"]), text=f"{tags}\n{text}" if tags else text, rule="as15.kassa", kind="notify",
            reply_to=int(card["msg"]), dedup_key=f"as15:{appeal_id}:kassa:{k}", priority=10 if row["debug"] else 5))
        await self.journal(appeal_id, "kassa", None, k, text.replace("\n", " "))

    # ---- withdrawals -------------------------------------------------------------------------------------------------
    async def withdrawal_state(self, f: dict[str, Any]) -> tuple[str, datetime | None]:
        """The state of the withdrawal of the appeal: paid (orders_v_paid: the requisites were paid in full) / success
        (✅, with the moment of ✅) / rejected (❌) / open (no result yet) / gone. A debug withdrawal (a card of
        asdebug, D-BOT-6) - from its cards."""
        if f.get("ww_debug"):
            return await self.mod.debug.withdrawal_state(f)
        w = await self.pool.fetchrow(
            "SELECT result, coalesce(edit_date, message_date) AS at, "
            "EXISTS (SELECT 1 FROM orders_v_paid p WHERE p.chat_id = w.chat_id AND p.msg_id = w.msg_id) AS paid "
            "FROM orders_v_withdrawals w WHERE chat_id = $1 AND msg_id = $2", int(f["ww_chat"]), int(f["ww_msg"]))
        if w is None:
            return "gone", None
        if w["paid"]:
            return "paid", w["at"]
        if w["result"] in ("success", "bare_ok"):
            return "success", w["at"]
        if w["result"] in ("fail", "bare_fail"):
            return "rejected", w["at"]
        return "open", None

    async def returning(self, tg_id: int, account_id: int, *, debug: bool) -> dict[str, Any] | None:
        """The fields of a RETURN appeal when the last appeal of the pair was closed by the silence of the player
        less than RETURN_HOURS ago and has an order; None - an ordinary appeal."""
        row = await self.pool.fetchrow(AS_api.OF_CHANNEL + " AND a.debug = $3 ORDER BY a.id DESC LIMIT 1",
                                       tg_id, account_id, debug)
        if row is None or row["status"] != "closed" or row["closed_at"] is None:
            return None
        f = fields_of(row)
        if not f.get("silent") or (f.get("deposit_id") is None and f.get("ww_code") is None):
            return None
        if datetime.now(UTC) - row["closed_at"] > timedelta(hours=RETURN_HOURS):
            return None
        return {"return_of": int(row["id"]),
                "return_order": str(f["deposit_id"] if f.get("deposit_id") is not None else f["ww_code"])}

    async def stale(self) -> None:
        """A reply of Autosup the Outbox could not send within `reply_ttl_s` (the account restricted, FloodWait)
        expired unsent (D-AS-39): the appeal goes to the operator - a late answer is worse than none."""
        for row in await self.pool.fetch(
                "SELECT DISTINCT a.id, t.rule FROM as15_appeals a JOIN outbound_tasks t ON t.chat_id = a.tg_id "
                "AND t.dialog_account_id = a.account_id AND t.module = 'autosup_1_5' AND t.status = 'expired' "
                "AND t.created_at >= a.opened_at AND t.rule LIKE 'as15.%' "
                "WHERE a.status = 'open' AND NOT a.debug AND NOT (a.fields ? 'stale')"):
            try:
                async with self.locked(int(row["id"])) as fresh:
                    if fresh is None or fresh["status"] != "open" or "stale" in fields_of(fresh):
                        continue
                    row = {**dict(fresh), "rule": row["rule"]}
                    appeal_id = int(row["id"])
                    await self.pool.execute(
                        "UPDATE as15_appeals SET fields = fields || '{\"stale\": true}' WHERE id = $1", appeal_id)
                    ttl = _span(self.mod.cfg().reply_ttl_s)
                    await self.enter(appeal_id, "HANDOVER", note=f"ответ {row['rule']} не ушёл за {ttl} — устарел")
            except TimeoutError:
                log.warning("AS1.5: appeal #%s stale timeout", row["id"])

    async def stuck(self) -> None:
        """An open appeal waiting for nothing (no reply, timer or timeout ahead) longer than STUCK_S hangs: a card
        in logs and the work goes on - a stage that reads replies reads them again, any other is entered again;
        the RETRIES-th hang in a row - the operator."""
        for row in await self.pool.fetch(
                "SELECT * FROM as15_appeals WHERE status = 'open' AND reply_at IS NULL AND timer_at IS NULL "
                "AND timeout_at IS NULL AND updated_at < now() - make_interval(secs => $1::float8)", STUCK_S):
            try:
                async with self.locked(int(row["id"])) as fresh:
                    if fresh is None or fresh["status"] != "open" or any(
                            fresh[k] is not None for k in ("reply_at", "timer_at", "timeout_at")):
                        continue
                    row = fresh
                    appeal_id = int(row["id"])
                    stage = self.mod.directory.stages.get(row["stage"])
                    if stage is not None and stage.action == HOLD:
                        continue  # the hold waits for the kassa, not for a timer
                    n = int(fields_of(row).get("stuck_n", 0)) + 1
                    await self.pool.execute("UPDATE as15_appeals SET fields = fields "
                                            "|| jsonb_build_object('stuck_n', $2::int), updated_at = now() "
                                            "WHERE id = $1", appeal_id, n)
                    idle = (datetime.now(UTC) - row["updated_at"]).total_seconds()
                    last = n >= RETRIES or stage is None
                    await self.notify(appeal_id, f"обработка зависла, {n} из {RETRIES}", logcard.NOTICE,
                                      reason=f"{_span(idle)} без ожидания и без действия — "
                                      + ("передаю оператору" if last else "продолжаю"))
                    if last:
                        await self.enter(appeal_id, "HANDOVER", note=f"зависла стадия {row['stage']}")
                    elif stage is not None and stage.expect is not None:
                        await self.pool.execute("UPDATE as15_appeals SET reply_at = now() WHERE id = $1", appeal_id)
                    else:
                        await self.resume(appeal_id, "повтор после зависания")
            except TimeoutError:
                log.warning("AS1.5: appeal #%s stuck timeout", row["id"])

    def recheck(self, row: Any, texts: list[str]) -> str | None:
        """The player says the money of the order of the appeal has not come: recheck_dop / recheck_ww, else None."""
        f = fields_of(row)
        if not any(NOT_CAME.search(t.lower()) for t in texts):
            return None
        if f.get("deposit_id") is not None:
            return "recheck_dop"
        return "recheck_ww" if f.get("ww_code") else None

    async def read_reply(self, row: Any, stage: Stage) -> str:
        msgs = await self.pool.fetch(
            "SELECT text, media_type FROM as15_messages WHERE appeal_id = $1 AND taken_at >= $2 ORDER BY msg_date, "
            "msg_id", row["id"], row["stage_at"])
        if stage.expect == "topic":
            got = self.mod.directory.topic([(m["text"] or "", m["media_type"]) for m in msgs])
            if got == "mixed" and stage.step == 1 and fields_of(row).get("forced"):
                return "none"  # started by «Добрый день» (D-AS-41): «Какой у вас вопрос?», not the operator
            return got
        recheck = self.recheck(row, [m["text"] or "" for m in msgs])
        if recheck is not None and stage.expect in ("more", "done"):
            return recheck  # «не пришло» after the answer about its term: the same order again (D-AS-43)
        if stage.expect == "more":
            # The extra question (D-AS-33): «не выходит / не получается» - the question is back; «нет, спасибо» -
            # nothing more; «да» - he has a question: both go to the operator. Anything else - a new question.
            # Strict (D-AS-44): «да» only as the whole answer; «да, …» with more words is that question (a new
            # appeal); «нет / пока нет …» without a question in the rest is «nothing more».
            texts = [m["text"] for m in msgs if m["text"]]
            d = self.mod.directory
            meant = {d.meaning(t) for t in texts}
            if "TROUBLE" in meant:
                return "trouble"
            if texts and all(d.is_done(t) or d.is_no(t) for t in texts):
                return "done"
            return "yes" if texts and all(d.is_yes(t) for t in texts) else "reply"
        if stage.expect == "done":
            texts = [m["text"] for m in msgs if m["text"]]
            return "done" if texts and all(self.mod.directory.is_done(t) for t in texts) else "reply"
        if stage.expect == "yes":
            meant = {self.mod.directory.meaning(m["text"]) for m in msgs if m["text"]}
            return "yes" if "YES" in meant and "NO" not in meant else "reply"
        return "reply"

    async def press(self, appeal_id: int, stage: str, result: str) -> bool:
        """A ready answer of the player (a button of the bot, BS): the result of the stage `stage`, as if read from
        his reply. False - the appeal is not open or is in another stage (an old button)."""
        row = await self.appeal(appeal_id)
        if row is None or row["status"] != "open" or row["stage"] != stage:
            return False
        await self.pool.execute("UPDATE as15_appeals SET reply_at = NULL, timer_at = NULL, timeout_at = NULL, "
                                "updated_at = now() WHERE id = $1", appeal_id)
        await self.journal(appeal_id, "press", stage, result)
        try:
            await self.result(appeal_id, result)
        except Exception as exc:
            await self.failed(appeal_id, exc, "enter")
        return True

    # ---- transitions ----------------------------------------------------------------------------------------------
    async def result(self, appeal_id: int, result: str) -> None:
        d = self.mod.directory
        for _ in range(MAX_HOPS):
            row = await self.appeal(appeal_id)
            if row is None:
                await self.merged(appeal_id)
                return
            await self.journal(appeal_id, "result", row["stage"], result)
            move = d.transition(row["stage"], result, row["origin"])
            if move is None:
                await self.enter(appeal_id, "HANDOVER", note=f"нет перехода {row['stage']} → {result}")
                return
            if move.set_category is not None and move.set_category != row["category"]:
                await self.pool.execute("UPDATE as15_appeals SET category = $2 WHERE id = $1", appeal_id,
                                        move.set_category)
                await self.journal(appeal_id, "category", row["category"], move.set_category)
            if move.set_case_type is not None and move.set_case_type != row["case_type"]:
                await self.pool.execute("UPDATE as15_appeals SET case_type = $2 WHERE id = $1", appeal_id,
                                        move.set_case_type)
                await self.journal(appeal_id, "case_type", row["case_type"], move.set_case_type)
                await self.notify(appeal_id, f"тип кейса — {d.case_types[move.set_case_type][2]}", logcard.INFO)
                if move.next_stage != "HANDOVER":
                    await self.eyes(row, move.set_category or row["category"], move.set_case_type)
            if move.close is not None:
                await self.close(appeal_id, move.close, silent=result == "timeout")
                return
            assert move.next_stage is not None
            nxt = await self.enter(appeal_id, move.next_stage)
            if nxt is None:
                return
            result = nxt
        await self.enter(appeal_id, "HANDOVER", note="петля переходов")

    async def enter(self, appeal_id: int, code: str, note: str = "") -> str | None:
        """Enter a stage and run its action; a result given at once is returned (None: the stage waits)."""
        stage = self.mod.directory.stages[code]
        row = await self.appeal(appeal_id)
        if row is None:
            await self.merged(appeal_id)
            return None
        now = datetime.now(UTC)
        wait_s = self.mod.debug.timer(row, stage.wait_s, AS_debug.FAST_WAIT_S)
        timeout_s = self.mod.debug.timer(row, stage.timeout_s, AS_debug.FAST_TIMEOUT_S)
        await self.pool.execute(
            "UPDATE as15_appeals SET stage = $2, stage_at = clock_timestamp(), reply_at = NULL, timer_at = $3, "
            "timeout_at = $4, updated_at = now() WHERE id = $1", appeal_id, code,
            now + timedelta(seconds=wait_s) if wait_s else None,
            now + timedelta(seconds=timeout_s) if timeout_s else None)
        await self.journal(appeal_id, "stage", row["stage"], code, note)
        action = ACTIONS.get(stage.action)
        if action is None:
            raise ValueError(f"AS1.5: unknown action {stage.action!r} of the stage {code}")
        result: str | None = await action(self, row, stage)
        return result

    async def close(self, appeal_id: int, how: str, *, silent: bool = False) -> None:
        """Close the appeal. `silent`: closed by the silence of the player - his return within RETURN_HOURS asks
        about its order (RETURN-ASK). The auto mark of its order is taken off (the flag in orders, D-TS-16)."""
        row = await self.appeal(appeal_id)
        reason = how
        status = "closed"
        await self.pool.execute(
            "UPDATE as15_appeals SET status = $2, close_reason = $3, closed_at = now(), reply_at = NULL, "
            "timer_at = NULL, timeout_at = NULL, updated_at = now(), "
            "fields = fields - 'retry' || jsonb_build_object('silent', $4::boolean) WHERE id = $1",
            appeal_id, status, reason, silent)
        await self.order_mark(row, on=False)
        await self.journal(appeal_id, "status", row["status"], status, reason)
        kind = logcard.SUCCESS if how in ("done", "new_question") else logcard.INFO
        await self.notify(appeal_id, f"закрыто ({_CLOSE_RU.get(how, how)})", kind)
        channel = AS_api.channel(row)
        if channel is not None and row["status"] == "open":  # closed by Autosup itself, not by the operator
            await channel.closed(await self.appeal(appeal_id), how)
        if how == "new_question":
            # The reply to the extra question is a new question: a new appeal begins with it.
            new_id = await self.open(int(row["tg_id"]), int(row["account_id"]), debug=bool(row["debug"]),
                                     origin=row["origin"])
            await self.pool.execute(
                "INSERT INTO as15_messages (appeal_id, msg_id, msg_date, text, media_type, file_name) "
                "SELECT $2, msg_id, msg_date, text, media_type, file_name FROM as15_messages "
                "WHERE appeal_id = $1 AND taken_at >= $3", appeal_id, new_id, row["stage_at"])
            await self.pool.execute("UPDATE as15_appeals SET reply_at = now() WHERE id = $1", new_id)

    # ---- deposits: of the player, or of the debug mode (the groups asdebug, /asd15 as) ---------------------------
    async def deposits(self, row: Any, days: float) -> list[AS_search.Deposit]:
        if row["debug"]:
            return await self.mod.debug.deposits(row, days)
        return await AS_search.deposits(self.pool, int(row["tg_id"]), days=days)

    async def deposit_by_id(self, row: Any, number: int) -> AS_search.Deposit | None:
        if row["debug"]:
            return await self.mod.debug.deposit_by_id(row, number)
        return await AS_search.deposit_by_id(self.pool, number)

    # ---- writing ------------------------------------------------------------------------------------------------
    async def eyes(self, row: Any, category: str | None, case: str) -> None:
        """👀 on the message of the player where the case was found (else his first one): Autosup took the appeal
        (D-AS-41). Once per appeal; not in debug."""
        if row["debug"] or fields_of(row).get("eyes"):
            return
        d = self.mod.directory
        msgs = await self.pool.fetch("SELECT msg_id, text, media_type FROM as15_messages WHERE appeal_id = $1 "
                                     "ORDER BY msg_date, msg_id", row["id"])
        if not msgs:
            return
        hit = next((m for m in msgs if any(t.case_type == case and t.hit(m["text"] or "", m["media_type"])
                                           for t in d.triggers)), None)
        hit = hit or next((m for m in msgs if category in d.categories_of(m["text"] or "", m["media_type"])),
                          msgs[0])
        await self.pool.execute("UPDATE as15_appeals SET fields = fields || '{\"eyes\": true}'::jsonb WHERE id = $1",
                                row["id"])
        await self.mod.outbox(OutboundDraft(
            chat_id=int(row["tg_id"]), text=self.mod.cfg().taken_reaction, rule="as15.eyes", kind="notify",
            action="react", target_msg_id=int(hit["msg_id"]), via_account=int(row["account_id"]),
            dedup_key=f"as15:{row['id']}:eyes"))

    async def say(self, row: Any, stage: Stage, text: str) -> None:
        """A message to the player; the first of the day (or after the idle hours) starts with a greeting. An appeal
        of another channel (the bot, BS) is written by that channel: its buttons, no greeting."""
        channel = AS_api.channel(row)
        if channel is not None:
            await channel.say(row, stage, text)
            return
        cfg = self.mod.cfg()
        tg_id, account_id = int(row["tg_id"]), int(row["account_id"])
        if not row["debug"] and self.mod.svc.account_state(account_id) == "restricted":
            raise Restricted(account_id)
        key = f"as15:{row['id']}:{stage.code}:{int(datetime.now(UTC).timestamp() * 1000)}"
        last = await AS_greet.last_out(self.pool, tg_id, account_id)
        if AS_greet.needed(last, datetime.now(UTC), cfg.greeting_idle_hours):
            text = f"{AS_greet.pick(datetime.now(UTC), cfg.greetings)}\n{text}"
        await self.mod.outbox(OutboundDraft(chat_id=tg_id, text=text, rule=f"as15.{stage.code}", kind="client_reply",
                                            via_account=account_id, read_after=True, dedup_key=key,
                                            ttl_s=None if row["debug"] else cfg.reply_ttl_s))

    async def order_mark(self, row: Any, *, on: bool) -> None:
        """The order of the appeal is the target of its ticket (on) or no more (off): the flag «appeal» of the order
        in orders, kept by Ticket System (D-TS-16). Debug appeals mark nothing."""
        f = fields_of(row) if row is not None else {}
        if f.get("ww_chat") is not None:
            key = TS_contract.withdrawal_key(int(f["ww_chat"]), int(f["ww_msg"]))
        elif f.get("deposit_id") is not None:
            key = TS_contract.deposit_key(int(f["deposit_id"]))
        else:
            return
        if row["debug"]:
            return
        try:
            await TS_contract.mark(self.pool, key, TS_contract.AUTO, f"as15:{row['id']}", on=on)
        except Exception:
            log.exception("AS1.5: the flag of the order %s is not set", key)

    async def kpi(self, row: Any) -> None:
        """The appeal went to the operator: «игроку … нужна помощь в обращении … с кейсом …» into every group with
        the role kpi (D-AS-33). No such group - nothing."""
        cfg = self.mod.cfg()
        rt = self.mod.svc.runtime()
        groups = [c for c in sorted(self.mod.svc.chats()) if c < 0 and rt.group_role(c) in cfg.kpi_roles]
        if not groups:
            return
        tg = int(row["tg_id"])
        name = await self.pool.fetchval("SELECT username FROM rm_v_users WHERE tg_id = $1", tg)
        case = row["case_type"]
        known = case not in (None, "N/A")
        text = (cfg.kpi_text if known else cfg.kpi_unknown_text).format(
            user=f"@{name}" if name else "без username", tg=tg, appeal=row["id"],
            case=self.mod.directory.case_types.get(case, (None, None, case))[2] if known else "")
        for chat in groups:
            await self.mod.outbox(OutboundDraft(chat_id=chat, text=text, rule="as15.kpi", kind="notify",
                                                dedup_key=f"as15:kpi:{row['id']}:{chat}"))

    async def notify(self, appeal_id: int, what: str, kind: str, *, reason: str | None = None,
                     tags: list[str] | None = None) -> None:
        row = await self.appeal(appeal_id)
        if row is None:
            return
        d = self.mod.directory
        mark = f"{AS_debug.MARK} debug · " if row["debug"] else ""
        c = logcard.card(PREFIX, f"{mark}Обращение #{appeal_id} — {what}", kind)
        c.row("игрок", logcard.User(int(row["tg_id"])), " · аккаунт ", logcard.User(int(row["account_id"])))
        c.row("категория", d.categories.get(row["category"], row["category"]))
        c.row("тип кейса", d.case_types.get(row["case_type"], (None, None, row["case_type"]))[2])
        stage = d.stages.get(row["stage"])
        c.row("стадия", logcard.Code(row["stage"]), f" — {stage.title}" if stage else "")
        if reason:
            c.row("причина", reason)
        if tags:
            c.row("позвать", " ".join(f"@{t.lstrip('@')}" for t in tags))
        self.mod.svc.notify(c, dedup_key=f"as15:log:{appeal_id}:{what}:{row['stage']}")


# «не пришло / не поступило / денег нет / так и нет» (D-AS-43)
NOT_CAME = re.compile(r"(?<![а-яё])(не|ни)\s*(приш|прих|поступ|зачисл|получ|упал)|нет\s+(денег|средств|зачисл)"
                      r"|(деньг\w*|денег|средств\w*)\s+(так\s+и\s+)?нет|так\s+и\s+нет|до\s+сих\s+пор\s+нет"
                      r"|(48|30)\s*(час|мин)\w*\s+(уже\s+)?(прошл|прош[её]л|истек)|(прошл|прош[её]л)\w*\s+(уже\s+)?(48|30)")

_CLOSE_RU = {"card": "игрок прислал карточку заявки — автосап заново",
             "done": "решено", "operator_start": "«Добрый день» — автосап заново",
             "ignored": "игрок не ответил", "new_question": "новый вопрос — новое обращение",
             "back": "игрок нажал «Назад»", "menu": "игрок выбрал другой пункт меню"}


# ---- actions --------------------------------------------------------------------------------------------------------
async def _wait(e: Engine, row: Any, stage: Stage) -> str | None:
    return None


def _render(text: str, row: Any) -> str:
    """{order} - the order the appeal returns to (RETURN-ASK) or the one offered to the player (the bot: «по заявке
    …?»); {mel} - the MelID asked; {deposit} / {code} - the deposit / the withdrawal of the appeal."""
    f = fields_of(row)
    return (text.replace("{order}", str(f.get("return_order") or f.get("cand_text", "")))
            .replace("{mel}", str(f.get("mel_ask", ""))).replace("{deposit}", str(f.get("deposit_id", "")))
            .replace("{code}", str(f.get("ww_code", ""))))


async def _text(e: Engine, row: Any, stage: Stage) -> str:
    """The text of the stage for the player: its own (`params.text` / `params.texts`) and its variants
    (as15_variants), one the player has not seen yet (AS_variants, D-AS-43); placeholders filled."""
    own = stage.params.get("texts") or [stage.params["text"]]
    text = await AS_variants.pick(e.pool, int(row["tg_id"]), stage.code,
                                  [*map(str, own), *e.mod.directory.variants.get(stage.code, [])])
    return _render(text, await e.appeal(int(row["id"])))


async def _ask(e: Engine, row: Any, stage: Stage) -> str | None:
    await e.say(row, stage, await _text(e, row, stage))
    return None


async def _send(e: Engine, row: Any, stage: Stage) -> str | None:
    await e.say(row, stage, await _text(e, row, stage))
    return None if stage.wait_s or stage.expect else "sent"


async def _farewell(e: Engine, row: Any, stage: Stage) -> str | None:
    await e.say(row, stage, await _text(e, row, stage))
    return "sent"


async def _handover(e: Engine, row: Any, stage: Stage) -> str | None:
    await e.pool.execute("UPDATE as15_appeals SET status = 'operator', timer_at = NULL, timeout_at = NULL "
                         "WHERE id = $1", row["id"])
    await e.journal(int(row["id"]), "status", row["status"], "operator")
    why = await e.pool.fetchrow("SELECT before, note FROM as15_journal WHERE appeal_id = $1 AND field = 'stage' "
                                "ORDER BY id DESC LIMIT 1", row["id"])
    reason = (why["note"] or f"нет сценария после стадии {why['before']}") if why is not None else None
    await e.notify(int(row["id"]), "требуется помощь оператора", logcard.IMPORTANT, reason=reason,
                   tags=e.mod.cfg().operator_tags)
    channel = AS_api.channel(row)
    if row["debug"]:
        if channel is None:  # the bot tells the tester itself (its debug cards go to asdebug)
            await e.mod.debug.handover(row)
    else:
        await e.kpi(await e.appeal(int(row["id"])))
    if channel is not None:  # the bot (BS): the card to botincome, «передал оператору» to the player
        await channel.handover(await e.appeal(int(row["id"])))
    return None


async def _find_deposit(e: Engine, row: Any, stage: Stage) -> str | None:
    """The deposit of the appeal, no question about the amount or the time (the chain of Autosup 0.5, D-AS-26):
    1. the number of an order in a message of the player; 2. the name of his PDF is the receipt of exactly one of his
    deposits; 3. the text of the PDF (PDFR) names one of the candidates, else the time window of the receipt, else the
    only candidate. Results: found / no_receipt (no PDF in the appeal) / not_found."""
    cfg = e.mod.cfg()
    appeal_id = int(row["id"])
    msgs = await e.pool.fetch("SELECT msg_id, msg_date, text, media_type, file_name FROM as15_messages "
                              "WHERE appeal_id = $1 ORDER BY msg_date, msg_id", appeal_id)
    last = msgs[-1]["msg_id"] if msgs else None
    for m in reversed(msgs):
        for number in AS_receipt.order_numbers(m["text"] or "", bare=m["msg_id"] == last
                                               and stage.code == "DOP-FIND-NUMBER"):
            d = await e.deposit_by_id(row, number)
            if d is not None:
                return await _found(e, appeal_id, d, "number")
    pdfs = [m for m in msgs if m["media_type"] == PDF]
    if not pdfs:
        return "no_receipt"
    pdf = pdfs[-1]
    if pdf["file_name"]:
        named = [d for d in await e.deposits(row, cfg.candidate_days) if d.receipt_file == pdf["file_name"]]
        if len(named) == 1:
            return await _found(e, appeal_id, named[0], "file_name")
    now = datetime.now(UTC)
    cands = [d for d in await e.deposits(row, cfg.candidate_days) if AS_search.is_candidate(d, now, cfg.success_hours)]
    if not cands:
        return "not_found"
    # The text of the PDF is read in the background, outside the lock of the dialog (TZ-06): not read yet - the stage
    # is entered again in PDF_WAIT_S, nothing else changes.
    text = e.mod.pdf.get(int(row["account_id"]), int(row["tg_id"]), int(pdf["msg_id"]))
    if text is AS_locks.PENDING:
        await e.pool.execute("UPDATE as15_appeals SET fields = fields || '{\"retry\": \"enter\"}', "
                             "timer_at = now() + make_interval(secs => $2::float8), updated_at = now() WHERE id = $1",
                             appeal_id, PDF_WAIT_S)
        return None
    facts = AS_receipt.facts(text) if text else None
    hits = AS_receipt.match(facts, cands) if facts is not None and not facts.empty() else []
    if len(hits) == 1:
        return await _found(e, appeal_id, hits[0], "pdf_text")
    among = hits or cands
    at = pdf["msg_date"]
    window = timedelta(hours=cfg.receipt_window_hours)
    near = [d for d in among if d.receipt_at is not None and at - window <= d.receipt_at <= at + timedelta(minutes=5)]
    pick = near[0] if len(near) == 1 else among[0] if len(among) == 1 else None
    if pick is not None:
        return await _found(e, appeal_id, pick, "candidate")
    return "not_found"


async def _found(e: Engine, appeal_id: int, d: AS_search.Deposit, by: str) -> str:
    await e.pool.execute("UPDATE as15_appeals SET fields = fields || jsonb_build_object('deposit_id', $2::bigint, "
                         "'found_by', $3::text) WHERE id = $1", appeal_id, d.deposit_id, by)
    await e.journal(appeal_id, "deposit", None, d.deposit_id, by)
    await e.order_mark(await e.appeal(appeal_id), on=True)
    return "found"


async def _deposit_status(e: Engine, row: Any, stage: Stage) -> str | None:
    """The state of the found deposit: lt30 - not accepted and not refused, less than `minutes` from its receipt;
    gt30 - the same, longer; success / rejected / cancelled; no_receipt_card - no card with the receipt yet."""
    fields = await e.pool.fetchval("SELECT fields->>'deposit_id' FROM as15_appeals WHERE id = $1", row["id"])
    d = await e.deposit_by_id(row, int(fields)) if fields else None
    if d is None:
        return "not_found"
    if d.status in ("success", "rejected", "cancelled"):
        return d.status
    if d.receipt_at is None:
        return "no_receipt_card"
    # The regulation; the debug mode with fast timers shortens it (AS_debug.FAST_DOP_S, D-BOT-6).
    limit = timedelta(seconds=e.mod.debug.timer(row, float(stage.params.get("minutes", 30)) * 60,
                                                AS_debug.FAST_DOP_S) or 1800)
    if datetime.now(UTC) - d.receipt_at >= limit:
        return "gt30"
    if stage.params.get("watch"):  # the regulation is watched: at its end the order is checked again (Engine.watch)
        await e.pool.execute("UPDATE as15_appeals SET fields = fields - 'watch_done' || jsonb_build_object("
                             "'watch_at', $2::timestamptz) WHERE id = $1", row["id"], d.receipt_at + limit)
    return "lt30"


async def _find_withdrawal(e: Engine, row: Any, stage: Stage) -> str | None:
    """The withdrawal of the appeal by a 4-sign code in the messages of the player (TS_codes: his TGID, his MelIDs,
    his PlayerID - D-TS-5): found / no_code / not_found. Debug: the player of /asd15 as, else the tester."""
    msgs = await e.pool.fetch("SELECT text FROM as15_messages WHERE appeal_id = $1 ORDER BY msg_date DESC, msg_id DESC",
                              row["id"])
    codes = [c for m in msgs for c in code_candidates(m["text"] or "")]
    if not codes:
        return "no_code"
    st = e.mod.debug.of(row)
    if row["debug"]:
        dbg = await e.mod.debug.find_withdrawal(codes)
        if dbg is not None:
            return await _take_withdrawal(e, row, dbg)
    tg = st.as_tg if st is not None and st.as_tg is not None else int(row["tg_id"])
    w = await TS_contract.find(e.pool, tg, codes)
    if w is None:
        await e.journal(int(row["id"]), "withdrawal", None, None, f"коды {', '.join(codes)}: не найден")
        return "not_found"
    await e.pool.execute("UPDATE as15_appeals SET fields = fields || jsonb_build_object('ww_chat', $2::bigint, "
                         "'ww_msg', $3::bigint, 'ww_code', $4::text, 'found_by', $5::text) WHERE id = $1",
                         row["id"], w.chat_id, w.msg_id, w.code, w.by)
    await e.journal(int(row["id"]), "withdrawal", None, w.code, f"{w.describe()}, по {w.by}")
    await e.order_mark(await e.appeal(int(row["id"])), on=True)
    return "found"


async def _withdrawal_status(e: Engine, row: Any, stage: Stage) -> str | None:
    """The state of the found withdrawal: paid / lt48 (✅ less than `hours` ago) / gt48 / rejected / open / gone.
    lt48 with `params.watch`: at the end of the hours it is checked again (Engine.watch)."""
    f = fields_of(await e.appeal(int(row["id"])))
    state, at = await e.withdrawal_state(f)
    if state != "success" or at is None:
        return state
    limit = timedelta(seconds=e.mod.debug.timer(row, float(stage.params.get("hours", 48)) * 3600,
                                                AS_debug.FAST_WW_S) or 172800)
    if datetime.now(UTC) - at >= limit:
        return "gt48"
    if stage.params.get("watch"):
        await e.pool.execute("UPDATE as15_appeals SET fields = fields - 'watch_done' || jsonb_build_object("
                             "'watch_at', $2::timestamptz) WHERE id = $1", row["id"], at + limit)
    return "lt48"


async def _escalate(e: Engine, row: Any, stage: Stage) -> str | None:
    """DOP>30-START: «на ускорение» to the player and push 1 to the kassa; the hold counts from here."""
    await e.pool.execute("UPDATE as15_appeals SET fields = (fields - 'hold_pending' - 'hold_used') || "
                         "jsonb_build_object('hold_n', 0, 'hold_last', $2::text) WHERE id = $1",
                         row["id"], datetime.now(UTC).isoformat())
    await e.say(row, stage, await _text(e, row, stage))
    await e.kassa_push(await e.appeal(int(row["id"])), stage, 1)
    return "sent"


async def _hold(e: Engine, row: Any, stage: Stage) -> str | None:
    """The hold (РО): waits for ✅ (Engine.watch_holds) and for the player (Engine.hold_event). A phrase that was due
    when the stage was entered again (after an error) is due at once."""
    if fields_of(row).get("hold_pending") and row["stage"] == stage.code:
        await e.pool.execute("UPDATE as15_appeals SET timer_at = now() WHERE id = $1", row["id"])
    return None


async def _send_open(e: Engine, row: Any, stage: Stage) -> str | None:
    """`params.text` in the working hours of the account; out of them - at their start (the result timer, the stage
    is entered again then)."""
    # The debug mode does not wait for the morning, the bot works round the clock (BS).
    nxt = None if row["debug"] or AS_api.channel(row) is not None else e.mod.opens_at(int(row["account_id"]),
                                                                                      datetime.now(UTC))
    if nxt is None:
        await e.say(row, stage, await _text(e, row, stage))
        return "sent"
    # One dialog in `open_gap_s`, not all of the night at once: a burst of answers is a PEER_FLOOD (D-AS-51).
    gap = e.mod.cfg().open_gap_s
    last = await e.pool.fetchval(
        "SELECT max(timer_at) FROM as15_appeals WHERE account_id = $1 AND id <> $2 AND status = 'open' AND NOT debug "
        "AND stage = ANY($3::text[]) AND timer_at >= $4", row["account_id"], row["id"],
        [s.code for s in e.mod.directory.stages.values() if s.action == stage.action], nxt)
    if last is not None:
        nxt = last + timedelta(seconds=gap)
    await e.pool.execute("UPDATE as15_appeals SET timer_at = $2 WHERE id = $1", row["id"], nxt)
    await e.journal(int(row["id"]), "deferred", None, nxt.isoformat(), "вне рабочего времени аккаунта")
    return None


async def _restore(e: Engine, row: Any, stage: Stage) -> str | None:
    """RETURN-WORK: the appeal the player returns to goes on here - its category, case type and order come back,
    as if he answered its extra question «да, остались вопросы». The result is the category (DOP -> its order is
    checked again); an appeal without one - N/A."""
    appeal_id = int(row["id"])
    old = await e.appeal(int(fields_of(row).get("return_of", 0)))
    if old is None:
        return "N/A"
    of = fields_of(old)
    await e.pool.execute(
        "UPDATE as15_appeals SET category = $2, case_type = $3, fields = fields || $4::jsonb WHERE id = $1",
        appeal_id, old["category"], old["case_type"],
        json.dumps({k: of[k] for k in ("deposit_id", "found_by", "ww_chat", "ww_msg", "ww_code") if k in of}))
    await e.journal(appeal_id, "category", row["category"], old["category"], f"возврат к #{old['id']}")
    await e.journal(appeal_id, "case_type", row["case_type"], old["case_type"], f"возврат к #{old['id']}")
    await e.order_mark(await e.appeal(appeal_id), on=True)
    return str(old["category"])


async def _classify(e: Engine, row: Any, stage: Stage) -> str | None:
    """SORT: the category (or the exact case) by every message of the appeal (those before the last question too)."""
    msgs = await e.pool.fetch("SELECT text, media_type FROM as15_messages WHERE appeal_id = $1", row["id"])
    return e.mod.directory.topic([(m["text"] or "", m["media_type"]) for m in msgs])


# ---- the bot (botsup, D-BOT-6): the MelID, the order offered to the player ------------------------------------------
_MEL = re.compile(r"(?<!\d)\d{6,12}(?!\d)")


async def _mels(e: Engine, row: Any) -> list[str]:
    st = e.mod.debug.of(row)
    if st is not None and st.as_mel:
        return [re.sub(r"\D", "", st.as_mel)]
    return [str(r["mel_id"]) for r in await e.pool.fetch(
        "SELECT mel_id FROM players_v_links WHERE tg_id = $1 AND state = 'active' ORDER BY last_seen DESC",
        row["tg_id"])]


async def _bs_mel(e: Engine, row: Any, stage: Stage) -> str | None:
    """known - the player has a MelID (players, the newest): «Ваш ID — …?»; unknown - it is asked."""
    mels = await _mels(e, row)
    if not mels:
        return "unknown"
    await e.pool.execute("UPDATE as15_appeals SET fields = fields || jsonb_build_object('mel_ask', $2::text) "
                         "WHERE id = $1", row["id"], mels[0])
    return "known"


async def _bs_mel_ok(e: Engine, row: Any, stage: Stage) -> str | None:
    """The player said «да»: his MelID is the one asked. The result - the category (where the flow goes on)."""
    f = fields_of(row)
    await e.pool.execute("UPDATE as15_appeals SET fields = fields || jsonb_build_object('mel', $2::text) "
                         "WHERE id = $1", row["id"], str(f.get("mel_ask", "")))
    await e.journal(int(row["id"]), "mel", None, f.get("mel_ask"), "подтверждён игроком")
    return str(row["category"])


async def _bs_mel_save(e: Engine, row: Any, stage: Stage) -> str | None:
    """The MelID from the reply of the player (6-12 digits) - into players (a debug appeal: only into the appeal);
    bad - no such number in the reply (it is asked again)."""
    msgs = await e.pool.fetch("SELECT text FROM as15_messages WHERE appeal_id = $1 AND taken_at >= $2 "
                              "ORDER BY msg_date DESC, msg_id DESC", row["id"], row["stage_at"])
    mel = next((m.group(0) for r in msgs for m in [_MEL.search(r["text"] or "")] if m), None)
    if mel is None:
        return "bad"
    await e.pool.execute("UPDATE as15_appeals SET fields = fields || jsonb_build_object('mel', $2::text) "
                         "WHERE id = $1", row["id"], mel)
    note = "debug: в players не записан"
    if not row["debug"]:
        from autocash.modules.players import players_contract

        try:
            await players_contract.add_link(e.pool, int(row["tg_id"]), mel, source="botsup", ref=f"as15:{row['id']}")
            note = "записан в players"
        except Exception:
            log.exception("AS1.5: the MelID %s of %s is not linked", mel, row["tg_id"])
            note = "в players не записан: ошибка"
    await e.journal(int(row["id"]), "mel", None, mel, note)
    return str(row["category"])


def _money(x: Any) -> str:
    if x is None:
        return ""
    value = float(x)
    return f" на {int(value):,} ₽".replace(",", " ") if value == int(value) else f" на {value:.2f} ₽"


def _when(at: datetime | None) -> str:
    return f" от {(at.astimezone(UTC) + timedelta(hours=3)).strftime('%d.%m %H:%M')}" if at else ""


async def _bs_dop_candidate(e: Engine, row: Any, stage: Stage) -> str | None:
    """The deposit the player most likely asks about (the newest he may complain about, AS_search.is_candidate, of
    the last `hours`): offered «Обращаетесь по заявке …?»; none - the receipt is asked as in AS 1.5."""
    cfg = e.mod.cfg()
    now = datetime.now(UTC)
    hours = float(stage.params.get("hours", 24))
    cands = [d for d in await e.deposits(row, hours / 24) if AS_search.is_candidate(d, now, cfg.success_hours)]
    if not cands:
        return "none"
    d = cands[0]
    text = f"#{d.deposit_id}{_money(d.amount)}{_when(d.receipt_at or d.created_at)}"
    await e.pool.execute("UPDATE as15_appeals SET fields = fields || jsonb_build_object('cand_dep', $2::bigint, "
                         "'cand_text', $3::text) WHERE id = $1", row["id"], d.deposit_id, text)
    return "found"


async def _bs_ww_candidate(e: Engine, row: Any, stage: Stage) -> str | None:
    """The newest withdrawal of the player of the last `days` (by his TGIDs and MelIDs; debug - the cards of
    asdebug): offered «Обращаетесь по выводу …?»; none - the code is asked as in AS 1.5."""
    days = float(stage.params.get("days", 7))
    if row["debug"]:
        w = await e.mod.debug.newest_withdrawal(days)
        if w is None:
            return "none"
        cand = {"chat": w["chat"], "msg": w["msg"], "code": w["code"], "debug": True}
        text = f"{w['code']}{_money(w['amount'])}{_when(w['created'])}"
    else:
        tgs, mels = await AS_search.player_ids(e.pool, int(row["tg_id"]))
        f = fields_of(row)
        if f.get("mel") and f["mel"] not in mels:
            mels.append(str(f["mel"]))
        r = await e.pool.fetchrow(
            "SELECT chat_id, msg_id, code, amount, message_date FROM orders_v_withdrawals "
            "WHERE (tg_id = ANY($1::bigint[]) OR mel_id = ANY($2::text[])) AND code IS NOT NULL "
            "AND message_date > now() - make_interval(days => $3::int) ORDER BY message_date DESC LIMIT 1",
            tgs, mels, int(days))
        if r is None:
            return "none"
        cand = {"chat": int(r["chat_id"]), "msg": int(r["msg_id"]), "code": r["code"], "debug": False}
        text = f"{r['code']}{_money(r['amount'])}{_when(r['message_date'])}"
    await e.pool.execute("UPDATE as15_appeals SET fields = fields || jsonb_build_object('cand_ww', $2::jsonb, "
                         "'cand_text', $3::text) WHERE id = $1", row["id"], json.dumps(cand), text)
    return "found"


async def _bs_take(e: Engine, row: Any, stage: Stage) -> str | None:
    """«Да, по этой заявке»: the offered order is the order of the appeal (found)."""
    f = fields_of(row)
    appeal_id = int(row["id"])
    if f.get("cand_ww"):
        c = f["cand_ww"]
        return await _take_withdrawal(e, row, {"chat": c["chat"], "msg": c["msg"], "code": c["code"],
                                               "debug": c.get("debug", False), "by": "candidate"})
    if f.get("cand_dep") is not None:
        d = await e.deposit_by_id(row, int(f["cand_dep"]))
        if d is not None:
            return await _found(e, appeal_id, d, "candidate")
    return "none"


async def _take_withdrawal(e: Engine, row: Any, w: dict[str, Any]) -> str:
    await e.pool.execute(
        "UPDATE as15_appeals SET fields = fields || jsonb_build_object('ww_chat', $2::bigint, 'ww_msg', $3::bigint, "
        "'ww_code', $4::text, 'found_by', $5::text, 'ww_debug', $6::boolean) WHERE id = $1",
        row["id"], int(w["chat"]), int(w["msg"]), str(w["code"]), str(w.get("by", "code")), bool(w.get("debug")))
    await e.journal(int(row["id"]), "withdrawal", None, w["code"], f"по {w.get('by', 'code')}")
    await e.order_mark(await e.appeal(int(row["id"])), on=True)
    return "found"


ACTIONS = {"wait": _wait, "ask": _ask, "send": _send, "farewell": _farewell, "handover": _handover,
           "find_deposit": _find_deposit, "deposit_status": _deposit_status, "restore": _restore,
           "classify": _classify, "escalate": _escalate, HOLD: _hold, "send_open": _send_open,
           "find_withdrawal": _find_withdrawal, "withdrawal_status": _withdrawal_status,
           "bs_mel": _bs_mel, "bs_mel_ok": _bs_mel_ok, "bs_mel_save": _bs_mel_save,
           "bs_dop_candidate": _bs_dop_candidate, "bs_ww_candidate": _bs_ww_candidate, "bs_take": _bs_take}
