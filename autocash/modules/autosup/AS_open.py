"""AS: the opening of an appeal - before any flow (AS_readme.md, D-AS-10, D-AS-14, D-TS-11).

The first `open_wait_s` (15 s) from the first message of an appeal Autosup writes nothing: the player has the time to
say what the question is (the definition of the case in TS looks for the triggers at the same time); an ID he sends
is taken. Then the sorting: a deposit or a withdrawal -> the flow of the problem (AS_flow: the ID, the code or the
receipt …); no category, mixed triggers, promo, blocking, an ID alone -> Q (the operator), a record in `logs`.
The definition of the case still going at the end of the wait (state c) -> its protocol sorts.
Staff and bots get no openings (no appeals at all). The CA appeal (D-AS-13): written in the non-working hours, it
waits for the start of the working time, then «Вопрос актуален?».
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import asyncpg

from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.modules.autosup.AS_ids import FoundId
from autocash.modules.ticket_system import TS_api
from autocash.modules.ticket_system.TS_api import Appeal

if TYPE_CHECKING:
    from autocash.modules.autosup.AS_module import AutosupModule

log = logging.getLogger(__name__)

TYPED = (TS_api.DEPOSIT, TS_api.WITHDRAWAL)  # the categories with a flow


class Opening:
    def __init__(self, mod: AutosupModule) -> None:
        self.mod = mod
        # Tickets opened since this moment get an opening; older ones (from before the openings) go the old way.
        self.since = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=1)

    @property
    def pool(self) -> asyncpg.Pool:
        return self.mod.svc.db.pool

    def _on(self, account_id: int | None = None) -> bool:
        on = self.mod.enabled if account_id is None else self.mod.on(account_id)
        return on and TS_api.config(self.mod.svc.runtime()) is not None

    async def _row(self, appeal_id: int) -> Any:
        return await self.pool.fetchrow("SELECT * FROM as_openings WHERE appeal_id = $1", appeal_id)

    async def _ensure(self, t: Appeal) -> Any:
        """The opening of a ticket, made by whoever comes first: the first message or the protocol of the type
        (TS writes the type and the protocol before Autosup is back from handing the message over). None: the
        ticket was opened before the openings existed (the old way)."""
        row = await self._row(t.id)
        if row is not None:
            return row
        first = await TS_api.first_msg(self.pool, t.id)
        if first is None:  # (an appeal begun during a restart gets its opening too: the start is no border)
            return None
        cfg = self.mod.cfg()
        # The silence of the player counts from his LAST message (D-AS-16).
        last = await self.pool.fetchval("SELECT last_msg_at FROM ts_appeals WHERE id = $1", t.id) or first[1]
        state, check_at = "wait", max(first[1], last) + timedelta(seconds=max(cfg.open_wait_s, cfg.reply_wait_s))
        if await TS_api.held(self.pool, t.id):
            # A CA ticket (D-AS-13): nothing till the start of the working time, then «Вопрос актуален?».
            opens = self.mod.schedule(t.account_id).next_open(datetime.now(UTC))
            state, check_at = "ca", opens or datetime.now(UTC)
        await self.pool.execute(
            "INSERT INTO as_openings (appeal_id, tg_id, account_id, opened_at, check_at, state) "
            "VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT DO NOTHING",
            t.id, t.tg_id, t.account_id, first[1], check_at, state)
        return await self._row(t.id)

    async def _move(self, appeal_id: int, state: str, expect: tuple[str, ...]) -> bool:
        """The opening goes to `state` if it is in one of `expect` (one task wins a race)."""
        return bool(await self.pool.fetchval(
            "UPDATE as_openings SET state = $2, updated_at = now() WHERE appeal_id = $1 AND state = ANY($3::text[]) "
            "RETURNING 1", appeal_id, state, list(expect)))

    # ---- entries -----------------------------------------------------------------------------------
    async def on_message(self, tg_id: int, account_id: int, msg_id: int, text: str) -> None:
        """A private message of a player, already in his ticket (AS_module.handle, after TS)."""
        if not self._on(account_id):
            return
        t = await TS_api.open_appeal(self.pool, tg_id, account_id)
        if t is None:
            return
        row = await self._ensure(t)
        if row is not None and row["state"] == "ca_asked":
            await self._ca_answer(t, msg_id, text)
            return
        if row is not None and row["state"] == "flow":
            t = await TS_api.appeal(self.pool, t.id) or t
            await self.mod.flow.on_message(t, msg_id, text)
        elif row is not None and row["state"] == "done":
            t = await TS_api.appeal(self.pool, t.id) or t
            if t.stage == "C-ask":
                await self._type_answer(t, msg_id)  # a category of the answer has moved it to C already
    async def periodic(self) -> None:
        """The end of the first seconds of the openings that are due."""
        if not self._on():
            return
        await self._stuck_started()
        # Only the accounts with Autosup on: the openings of a switched-off account wait and must not take the
        # places of the others (04.12 #758: 59 due, the 50 oldest of Alex - off - kept it waiting forever).
        on = [a for a in {int(r["account_id"]) for r in await self.pool.fetch(
            "SELECT DISTINCT account_id FROM as_openings WHERE state IN ('wait', 'ca') AND check_at <= now()")}
              if self.mod.on(a)]
        due = await self.pool.fetch("SELECT appeal_id FROM as_openings WHERE state = 'wait' AND check_at <= now() "
                                    "AND account_id = ANY($1::bigint[]) ORDER BY check_at LIMIT 50", on)
        for row in due:
            await self._check(int(row["appeal_id"]))
        # CA tickets (D-AS-13): the working time began - «Вопрос актуален?»; no answer in time - CE-timeout.
        for row in await self.pool.fetch("SELECT appeal_id FROM as_openings WHERE state = 'ca' AND check_at <= now() "
                                         "AND account_id = ANY($1::bigint[]) ORDER BY check_at LIMIT 50", on):
            await self._ca_ask(int(row["appeal_id"]))
        for row in await self.pool.fetch(
                "SELECT id FROM ts_appeals WHERE is_open AND stage = 'CQ-actual' "
                "AND stage_deadline <= now() LIMIT 50"):
            if await TS_api.set_stage(self.pool, int(row["id"]), "CE-timeout", expect=("CQ-actual",),
                                     note="нет ответа на «Вопрос актуален?»"):
                t = await TS_api.appeal(self.pool, int(row["id"]))
                if t is not None and self._on(t.account_id):
                    cfg = self.mod.cfg()
                    await self.mod.flow._log(t, "ca_timeout", cfg.ca_timeout_text.format(
                        id=t.id, player=await self.mod.who(t.tg_id), hours=f"{cfg.ww_wait_hours:g}"))

    async def on_typed(self, appeal_id: int, category: str | None) -> bool:
        """The protocol appeal.deposit | appeal.withdrawal | appeal.unknown. Returns False when the appeal has no
        opening (an older appeal)."""
        t = await TS_api.appeal(self.pool, appeal_id)
        row = await self._ensure(t) if t is not None else None
        if row is None:
            return False
        if t is None or not self._on(t.account_id):
            return True
        if row["state"] == "done" and t.stage in ("Q", "C-ask") and category in TYPED:
            await self._retype(t, row)
            return True
        if row["state"] != "c":
            return True  # wait: the end of the first seconds decides
        await self._sort(t, expect=("c",))
        return True

    async def operator_start(self, t: Appeal) -> None:
        """«Добрый день» of the operator (D-AS-21): Autosup takes the appeal - a new one gets its opening (after the
        silence of the player), one at Q with a category starts the flow again; the operator's earlier words no longer
        keep Autosup away (operator_at is cleared)."""
        cfg = self.mod.cfg()
        wait = timedelta(seconds=max(cfg.open_wait_s, cfg.reply_wait_s))
        flow = self.mod.flow
        row = await self._row(t.id)
        if row is None:
            first = await TS_api.first_msg(self.pool, t.id)
            await self.pool.execute(
                "INSERT INTO as_openings (appeal_id, tg_id, account_id, opened_at, check_at, state, operator_start) "
                "VALUES ($1, $2, $3, $4, now() + $5::interval, 'wait', now()) ON CONFLICT DO NOTHING",
                t.id, t.tg_id, t.account_id, first[1] if first else datetime.now(UTC), wait)
            await flow._log(t, "start", "оператор запустил автосап («Добрый день») — обращение в работе")
            return
        await self.pool.execute("UPDATE as_openings SET operator_start = now(), operator_at = NULL, updated_at = now() "
                                "WHERE appeal_id = $1", t.id)
        if t.stage == "Q" and t.category in TYPED:
            if await TS_api.set_stage(self.pool, t.id, "C", expect=("Q",), note="запуск оператором («Добрый день»)"):
                await self.pool.execute("UPDATE as_openings SET state = 'wait', check_at = now() + $2::interval, "
                                        "updated_at = now() WHERE appeal_id = $1", t.id, wait)
                await flow._log(t, "start", "оператор запустил автосап («Добрый день») — флоу с начала")
        elif t.stage == "Q":
            await self._ask_type(t, ("Q",), "оператор запустил автосап («Добрый день»), тип обращения не определён")
        else:
            await flow._log(t, "start", f"оператор запустил автосап («Добрый день») — обращение уже в работе "
                                        f"(стадия {t.stage or '—'})")

    async def _stuck_started(self) -> None:
        """The appeals the operator started that do not move (C, R-open) `start_stuck_minutes` -> logs, once."""
        cfg = self.mod.cfg()
        for row in await self.pool.fetch(
                "SELECT a.id, a.stage, a.stage_at FROM as_openings o JOIN ts_appeals a ON a.id = o.appeal_id "
                "WHERE o.operator_start IS NOT NULL AND a.is_open AND a.stage IN ('C', 'R-open') "
                "AND a.stage_at <= now() - make_interval(secs => $1::float8) LIMIT 20", cfg.start_stuck_minutes * 60):
            t = await TS_api.appeal(self.pool, int(row["id"]))
            if t is not None:
                await self.mod.flow._log(
                    t, f"stuck:{row['stage']}:{int(row['stage_at'].timestamp())}",
                    f"запущено оператором, но стоит на стадии {row['stage']} больше {cfg.start_stuck_minutes:g} мин")

    async def _retype(self, t: Appeal, row: Any) -> None:
        """An unknown appeal got its category from a later message (D-TS-13): the flow starts from the beginning
        after the silence of the player - unless the operator has written in it (then only the record in logs)."""
        cat = {"deposit": "депозит", "withdrawal": "вывод"}.get(t.category or "", t.category)
        if row["operator_at"] is not None:
            await self.mod.flow._log(t, f"retype:{t.category}", f"категория определена позже: {cat}; оператор уже "
                                                               "ведёт диалог — автосап не вмешивается")
            return
        cfg = self.mod.cfg()
        if not await TS_api.set_stage(self.pool, t.id, "C", expect=("Q", "C-ask"),
                                      note=f"категория определена позже: {cat}"):
            return
        last = await self.pool.fetchval("SELECT last_msg_at FROM ts_appeals WHERE id = $1", t.id)
        await self.pool.execute(
            "UPDATE as_openings SET state = 'wait', check_at = $2::timestamptz + make_interval(secs => $3::float8), "
            "updated_at = now() WHERE appeal_id = $1 AND state = 'done'",
            t.id, last or datetime.now(UTC), max(cfg.open_wait_s, cfg.reply_wait_s))
        await self.mod.flow._log(t, f"retype:{t.category}", f"категория определена позже: {cat} — флоу с начала")

    async def after_register(self, tg_id: int, account_id: int, mel_id: str, msg_id: int) -> bool:
        """The ID of the player was taken (AS_module._register). False: no opening is waiting for it."""
        if not self._on():
            return False
        t = await TS_api.open_appeal(self.pool, tg_id, account_id)
        if t is None or not self._on(t.account_id):
            return False
        row = await self._row(t.id)
        if row is None:
            return False
        await self.pool.execute("UPDATE as_openings SET mel_id = $2, id_msg = $3, updated_at = now() "
                                "WHERE appeal_id = $1", t.id, mel_id, msg_id)
        if row["state"] == "flow":
            await self.mod.flow.after_id(t)
        return True

    def asked_id(self, state: str | None) -> bool:
        """The opening asks the ID itself (the flow): the first-contact protocol does not ask again."""
        return state in ("wait", "c", "flow")

    async def state_of(self, tg_id: int, account_id: int) -> str | None:
        if not self._on():
            return None
        t = await TS_api.open_appeal(self.pool, tg_id, account_id)
        if t is None or not self._on(t.account_id):
            return None
        value: str | None = await self.pool.fetchval("SELECT state FROM as_openings WHERE appeal_id = $1", t.id)
        return value

    # ---- the end of the first seconds --------------------------------------------------------------
    async def _check(self, appeal_id: int) -> None:
        row = await self._row(appeal_id)
        t = await TS_api.appeal(self.pool, appeal_id)
        if row is None or t is None or row["state"] != "wait" or not self._on(t.account_id):
            return
        if await self.pool.fetchval("SELECT 1 FROM as_pending WHERE tg_id = $1 LIMIT 1", t.tg_id):
            return  # the player is still writing (his messages wait for the silence): the next tick
        if row["mel_id"] is None:
            found = await self._id_in_messages(t, row["opened_at"])
            if found is not None:
                # Registered here (pin, players); after_register sees the state wait and only notes the ID.
                await self.mod._register(t.tg_id, t.account_id, "ticket", "reply", found[0], found[1])
        t = await TS_api.appeal(self.pool, appeal_id) or t
        if t.decided:
            await self._sort(t, expect=("wait",))
        else:
            await self._move(appeal_id, "c", ("wait",))  # the definition of the case ends a moment later

    async def _sort(self, t: Appeal, *, expect: tuple[str, ...]) -> None:
        """The case is defined: a deposit or a withdrawal -> the flow; anything else -> Q (the operator)."""
        t = await TS_api.appeal(self.pool, t.id) or t
        if t.category in TYPED:
            if await self._move(t.id, "flow", expect):
                await self.mod.flow.start(t)
            return
        if not await self._move(t.id, "done", expect):
            return
        reason = await self.pool.fetchval("SELECT category_reason FROM ts_appeals WHERE id = $1", t.id)
        what = {"mixed": "признаки депозита и вывода вместе", "none": "нет признаков депозита или вывода"}.get(
            reason or "", f"категория {t.category}")
        await self._ask_type(t, ("C",), what)

    async def _ask_type(self, t: Appeal, expect: tuple[str, ...], what: str) -> None:
        """No category (D-AS-22, customer 2026-12-03): «Какой у вас вопрос?» - C-ask; the answer gives the category
        (TS looks at every message) and the flow starts; still none -> Q (the operator)."""
        if await TS_api.set_stage(self.pool, t.id, "C-ask", expect=expect, asked=True, note=what):
            await self.mod.flow._ask(t, self.mod.cfg().type_ask_text, "ask_type")
            await self.mod.flow._log(t, "ask_type", f"{what} — спросили «{self.mod.cfg().type_ask_text}»")

    async def _type_answer(self, t: Appeal, msg_id: int) -> None:
        """The answer to «Какой у вас вопрос?» gave no category: the operator (Q)."""
        if await TS_api.set_stage(self.pool, t.id, "Q", expect=("C-ask",), msg_id=msg_id,
                                  note="ответ на «Какой у вас вопрос?» без признаков депозита или вывода"):
            await self.mod.flow._log(t, f"q:{msg_id}", "игрок ответил на «Какой у вас вопрос?», тип не определён · Q")

    async def _id_in_messages(self, t: Appeal, since: datetime) -> tuple[int, FoundId] | None:
        messages = await self.pool.fetch(
            "SELECT msg_id, text FROM messages WHERE chat_id = $1 AND sender_id = $1 AND account_id = $2 "
            "AND event = 'new' AND msg_date >= $3::timestamptz - interval '1 second' AND text IS NOT NULL "
            "ORDER BY msg_date, msg_id", t.tg_id, t.account_id, since)
        return self.mod._one_id([(int(m["msg_id"]), str(m["text"])) for m in messages], t.tg_id)

    # ---- the CA ticket (D-AS-13) ---------------------------------------------------------------------
    async def _ca_ask(self, appeal_id: int) -> None:
        """The working time began: «Здравствуйте!\nВопрос актуален?» (its own greeting, the text of the customer)."""
        t = await TS_api.appeal(self.pool, appeal_id)
        if t is None or not self._on(t.account_id) or not await self._move(appeal_id, "ca_asked", ("ca",)):
            return
        if not await TS_api.held(self.pool, appeal_id):
            await self._move(appeal_id, "wait", ("ca_asked",))  # released meanwhile: the usual opening
            return
        await TS_api.set_stage(self.pool, appeal_id, "CQ-actual", expect=("C",),
                              deadline=self.mod.flow._deadline(t, datetime.now(UTC)), asked=True,
                              note="обращение в нерабочее время")
        await self.mod.flow._to_player(t, OutboundDraft(
            chat_id=t.tg_id, text=self.mod.cfg().ca_ask_text, rule="ca_ask", kind="client_reply",
            via_account=t.account_id, dedup_key=f"{self.mod.name}:open:{t.id}:ca"), greet=False)

    async def _ca_answer(self, t: Appeal, msg_id: int, text: str) -> None:
        """The answer to «Вопрос актуален?»: not actual -> the ticket is closed; anything else -> a C-ticket from
        every message so far (TS_api.release), then the usual opening, without a greeting (it was just said)."""
        cfg = self.mod.cfg()
        if closing(text, cfg.ca_close_answers):
            if not await self._move(t.id, "closed", ("ca_asked",)):
                return
            await TS_api.set_stage(self.pool, t.id, "CA-closed", expect=("CQ-actual", "CE-timeout"),
                                  msg_id=msg_id, note=f"ответ «{text.strip()[:50]}»")
            await TS_api.close(self.pool, t.id, "ca_closed")
            await self.mod.flow._log(t, "ca_closed", cfg.ca_closed_text.format(
                id=t.id, player=await self.mod.who(t.tg_id), answer=text.strip()[:50]))
            return
        now = datetime.now(UTC)
        if not await self.pool.fetchval(
                "UPDATE as_openings SET state = 'wait', check_at = $2, updated_at = now() WHERE appeal_id = $1 "
                "AND state = 'ca_asked' RETURNING 1", t.id, now + timedelta(seconds=cfg.open_wait_s)):
            return
        await self.pool.execute("UPDATE ts_appeals SET stage = 'C', status = 'new', stage_deadline = NULL, "
                                "updated_at = now() "
                                "WHERE id = $1 AND stage IN ('CQ-actual', 'CE-timeout')", t.id)
        if await TS_api.release(self.pool, self.mod.svc.runtime(), t.id, now):
            self.mod.svc.wake_protocols()


_NOT_WORD = re.compile(r"[^0-9a-zа-я ]+")


def _normal(text: str) -> str:
    return " ".join(_NOT_WORD.sub(" ", text.lower().replace("ё", "е")).split())


_GREETING_WORDS = {"здравствуйте", "здравствуй", "привет", "приветствую"}


def closing(text: str, answers: list[str]) -> bool:
    """«нет», «спасибо», «нет, спасибо» …: the whole answer is one of `answers`, or two of them one after another."""
    known = {_normal(a) for a in answers}
    words = _normal(text).split()
    # A greeting before the answer («Здравствуйте, уже нет») does not count (03.12 #2322).
    while words:
        if words[:2] in (["добрый", "день"], ["добрый", "вечер"], ["доброе", "утро"], ["доброй", "ночи"]):
            words = words[2:]
        elif words[0] in _GREETING_WORDS:
            words = words[1:]
        else:
            break
    if not words:
        return False
    if " ".join(words) in known:
        return True
    return any(" ".join(words[:i]) in known and " ".join(words[i:]) in known for i in range(1, len(words)))
