"""TS: what other modules call - the ticket system takes facts in and hands results on (TS_readme.md, D-TS-1, D-TS-11).

Terms (D-TS-10): an appeal is the player's messages, his dialog with the support (ts_appeals); its category is
deposit / withdrawal / promo / blocking (unknown: none found); its class consultation / problem; its stage the
current step of the work (directory ts_stages); its status the state of the question - the only state there is: an
appeal is open while its status is an open one (OPEN). A ticket is the record of a case by its template (TS_ticket):
one for every appeal about a deposit or a withdrawal, made when the category is defined.

TS writes nothing to Telegram. A module that talks to players (Autosup) passes each private message of a player
here with `receive`. While the appeal has no category (the first `burst_s` from its first message), the definition
of the case (C) checks every message: a code of a withdrawal of this player (TS_codes) -> withdrawal; else the
triggers (deposit only -> deposit, withdrawal only -> withdrawal, both -> unknown, «mixed»); nothing by then ->
unknown, «none» (TS_module, in the background). The triggers of the problems give the class `problem`; the
triggers of a consultation do not exist yet. The category is written with the protocol appeal.<category> in the
same transaction; those protocols are how TS hands its results to the other modules. Every change of an appeal or
a ticket is written to ts_journal.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import asyncpg
from pydantic import BaseModel, Field

from autocash.core.protocols import emit
from autocash.modules.ticket_system import TS_codes, TS_ticket
from autocash.modules.ticket_system.TS_rules import (
    DEFAULT_CODE_EXCLUSIONS,
    DEFAULT_RULES,
    WW,
    CompiledRule,
    D,
    Hit,
    RuleCfg,
    code_candidates,
    compile_rules,
    decide,
    hits,
)

log = logging.getLogger(__name__)

NAME = "ticket_system"
# Categories of an appeal (D-TS-10); promo and blocking are not recognized yet.
DEPOSIT, WITHDRAWAL, PROMO, BLOCKING = "deposit", "withdrawal", "promo", "blocking"
UNKNOWN = "unknown"  # the case was defined, no category found
CATEGORIES = (DEPOSIT, WITHDRAWAL, PROMO, BLOCKING, UNKNOWN)
TEMPLATES = (DEPOSIT, WITHDRAWAL)  # the categories with a ticket and a flow
CATEGORY_OF = {D: DEPOSIT, WW: WITHDRAWAL}  # the kind of a rule (TS_rules) -> the category; Q -> unknown
PROTOCOLS = tuple(f"appeal.{c}" for c in (DEPOSIT, WITHDRAWAL, UNKNOWN))
CONSULTATION, PROBLEM = "consultation", "problem"
# The status (D-TS-11): open ones, then closed ones. multi - several orders in one appeal; unknown_ticket - the
# order has no ✅ (or has ❌): the flow stops.
OPEN = ("new", "in_progress", "waiting_casher", "waiting_player", "multi", "unknown_ticket")
# ignored (D-TS-14): closed by the silence of the player, opened again by his message within `reopen_hours`.
CLOSED = ("done", "cancelled", "double", "reject", "ignored")
STATUSES = OPEN + CLOSED

# The stages (directory ts_stages, migration 009): code -> (category, title, waits for the player).
STAGES: dict[str, tuple[str | None, str, bool]] = {
    "C": (None, "определение категории", False),
    "Q": (None, "передано оператору", False),
    "CQ-actual": (None, "спросили «Вопрос актуален?» (CA)", True),
    "CE-timeout": (None, "нет ответа, актуален ли вопрос (CA)", False),
    "CA-closed": (None, "вопрос не актуален: обращение закрыто (CA)", False),
    "ID": (None, "ждём MelID", True),
    "W-code": (WITHDRAWAL, "ждём код вывода", True),
    "W-date": (WITHDRAWAL, "вывод не найден: ждём дату заявки", True),
    "W-order": (WITHDRAWAL, "заявка переслана: «Эта заявка?»", True),
    "W-check": (WITHDRAWAL, "заявка подтверждена: проверка статуса", False),
    "W-ticket": (WITHDRAWAL, "оператор проверяет заявку («проверяю заявку»)", False),
    "WE-permission": (WITHDRAWAL, "заявка найдена, у аккаунта нет доступа к группе", False),
    "D-receipt": (DEPOSIT, "ждём чек", True),
    "D-amount": (DEPOSIT, "ждём сумму заявки", True),
    "D-date": (DEPOSIT, "депозит не найден: ждём дату заявки", True),
    "D-order": (DEPOSIT, "заявка переслана: «Эта заявка?»", True),
    "D-check": (DEPOSIT, "заявка подтверждена: проверка статуса", False),
    "DE-permission": (DEPOSIT, "заявка найдена, у аккаунта нет доступа к группе", False),
    "W-solved": (WITHDRAWAL, "вывод оплачен: чеки игроку, «Успешно зачислено…»", False),
    "W-wait": (WITHDRAWAL, "вывод не оплачен полностью, меньше 48 ч от ✅: срок 30 мин – 48 ч", False),
    "W-hold": (WITHDRAWAL, "вывод не оплачен, 48 ч от ✅ прошло: холд, работа с кассой", False),
    "F-more": (None, "доп. вопрос «Могу ещё чем-нибудь помочь?»", True),
    "F-bye": (None, "прощание: обращение решено", False),
    # The consultations (D-TS-13, migration 011): the decisions of Autosup and the stages of the operator's phrases.
    "D-wait": (DEPOSIT, "депозит без ✅, от чека меньше 30 мин: фактаж и инструкция", False),
    "D-solved": (DEPOSIT, "депозит в успехе: фактаж", False),
    "W-how": (WITHDRAWAL, "как вывести: фактаж и инструкция", False),
    "O-work": (None, "оператор взял в работу", False),
    "O-hold": (None, "оператор ждёт кассу (холд)", False),
    "O-solved": (None, "оператор дал решение", False),
    # D-TS-14 (migration 012).
    "R-open": (None, "игрок вернулся после игнора: заявка обращения снова", False),
    "C-ask": (None, "тип не определён: «Какой у вас вопрос?»", True),  # D-AS-22, migration 014
    "D-stuck": (DEPOSIT, "депозит завис (25+ мин от чека): «Ускорим ваше зачисление», кассиру — проверить", False),
    "D-number": (DEPOSIT, "заявка не найдена: ждём номер заявки из бота", True),  # D-AS-26, migration 015
}
# The map of the handling of a ticket (D-TS-12): the general step of every exact stage (ts_stages.step).
MAP = {1: "приветствие", 2: "уточняющие вопросы", 3: "работа по обращению", 4: "холд", 5: "решение",
       6: "доп. вопрос", 7: "прощание"}
STEP = {"CQ-actual": 1, "C": 2, "ID": 2, "W-code": 2, "W-date": 2, "W-order": 2, "D-receipt": 2, "D-amount": 2,
        "D-date": 2, "D-order": 2, "Q": 3, "W-check": 3, "W-ticket": 3, "WE-permission": 3, "D-check": 3,
        "DE-permission": 3, "W-hold": 4, "W-solved": 5, "W-wait": 5, "F-more": 6, "F-bye": 7, "CA-closed": 7,
        "CE-timeout": 7, "D-wait": 5, "D-solved": 5, "W-how": 5, "O-work": 3, "O-hold": 4, "O-solved": 5,
        "R-open": 2, "D-stuck": 4, "C-ask": 2, "D-number": 2}
PROBLEM_TYPES = ("Сбойчек", "Завис", "Отказ кассы", "Фейкчек", "Вывод48", "Деповывод", "Транзит", "Депозит 30+")
# The consultations (D-TS-13): their own types until the single list of cases comes.
CONSULT_TYPES = ("Депозит до 30 мин", "Депозит успех", "Вывод до 48 ч", "Как вывести", "Вывод финал")
CASE_TYPES = PROBLEM_TYPES + CONSULT_TYPES


class TSConfig(BaseModel):
    burst_s: float = 15.0  # the definition of the case looks for a trigger in the messages of the first seconds
    rules: list[RuleCfg] = Field(default_factory=lambda: [RuleCfg.model_validate(r) for r in DEFAULT_RULES])
    code_exclusions: list[str] = Field(default_factory=lambda: list(DEFAULT_CODE_EXCLUSIONS))  # never codes
    search_days: float = 7.0  # how far back the orders of a player are looked for (customer 2026-12-03: 7 days)
    # A message in the non-working hours closes an open appeal (ca_new) only when it is quiet this long; a livelier
    # one takes the message (D-TS-13: the evening «Вы тут?» closed a withdrawal the operator was working on).
    ca_stale_hours: float = 12.0
    reopen_hours: float = 24.0  # an appeal closed by the silence (ignored) opens again within this (D-TS-14)


@dataclass(frozen=True, slots=True)
class PlayerMessage:
    tg_id: int
    account_id: int
    msg_id: int
    msg_date: datetime
    text: str
    media_type: str | None
    # Written in the non-working hours of the account (CA, D-TS-9): the start of that non-working period. A new
    # appeal is held then (no category until the player says the question is actual); an open appeal quiet since
    # before this moment is closed (ca_new) and a new held appeal is opened.
    hold_since: datetime | None = None
    # Taken by the operator's start of Autosup (D-AS-21): written before TS started is no reason to drop it.
    force: bool = False


_compiled: dict[str, list[CompiledRule]] = {}

# Nothing after the fact (D-TS-4): only messages written after TS started make appeals. Set by
# TicketSystemModule.start(); None (TS not started) -> nothing is taken.
_accept_from: datetime | None = None


def accept_from(moment: datetime | None) -> None:
    global _accept_from
    _accept_from = moment


def config(runtime: Any) -> TSConfig | None:
    """The configuration of TS, or None when TS is not configured or switched off (then it takes nothing)."""
    mod = runtime.config.modules.get(NAME)
    if mod is None or not mod.enabled:
        return None
    return TSConfig.model_validate(mod.config)


def rules(cfg: TSConfig) -> list[CompiledRule]:
    key = repr([r.model_dump() for r in cfg.rules])
    if key not in _compiled:
        _compiled.clear()
        _compiled[key] = compile_rules(cfg.rules)
    return _compiled[key]


async def journal(db: Any, appeal_id: int, field: str, before: Any, after: Any, *, entity: str = "appeal",
                  actor: str = "TS", msg_id: int | None = None, note: str | None = None) -> None:
    """One change of an appeal (or a ticket: entity='ticket', appeal_id is then the ticket's id)."""
    await db.execute(
        "INSERT INTO ts_journal (entity, entity_id, field, before, after, actor, msg_id, note) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8)", entity, appeal_id, field,
        None if before is None else str(before), None if after is None else str(after), actor, msg_id, note)


async def receive(pool: asyncpg.Pool, runtime: Any, msg: PlayerMessage) -> bool:
    """A private message of a player into their open appeal (a new one if there is none).

    Returns True when a protocol was written (the caller wakes the protocols). A repeat of the same message
    changes nothing.
    """
    cfg = config(runtime)
    if cfg is None or _accept_from is None or (msg.msg_date < _accept_from and not msg.force):
        return False  # TS off, not started, or a message written before it started (history, catch-up)
    hold = msg.hold_since is not None
    async with pool.acquire() as conn, conn.transaction():
        if hold:
            # A new appeal in the night: the old one went quiet before this night -> closed (D-TS-9).
            for old in await conn.fetch(
                    "UPDATE ts_appeals SET status = 'cancelled', closed_at = now(), close_reason = 'ca_new', "
                    "updated_at = now() WHERE tg_id = $1 AND account_id = $5 AND is_open AND NOT held "
                    "AND last_msg_at < $2 AND last_msg_at < $3::timestamptz - make_interval(secs => $4::float8) "
                    "RETURNING id", msg.tg_id, msg.hold_since, msg.msg_date, cfg.ca_stale_hours * 3600,
                    msg.account_id):
                await journal(conn, int(old["id"]), "status", None, "cancelled", note="ca_new")
        # An appeal is the dialog of the player with ONE account of the pool (D-TS-15): every account leads its own.
        if not await conn.fetchval("SELECT 1 FROM ts_appeals WHERE tg_id = $1 AND account_id = $2 AND is_open",
                                   msg.tg_id, msg.account_id):
            await _reopen(conn, cfg, msg)  # an appeal «закрыто игнором» opens again (D-TS-14)
        await conn.execute(
            "INSERT INTO ts_appeals (tg_id, account_id, first_msg_id, opened_at, decide_by, last_msg_at, held, stage) "
            "VALUES ($1, $2, $3, $4, $4::timestamptz + CASE WHEN $6 THEN interval '100 years' "
            "ELSE make_interval(secs => $5::float8) END, $4, $6, 'C') "
            "ON CONFLICT (tg_id, account_id) WHERE is_open DO NOTHING",
            msg.tg_id, msg.account_id, msg.msg_id, msg.msg_date, cfg.burst_s, hold)
        row = await conn.fetchrow("SELECT id, classified_at, decide_by, held, category FROM ts_appeals "
                                  "WHERE tg_id = $1 AND account_id = $2 AND is_open FOR UPDATE", msg.tg_id,
                                  msg.account_id)
        appeal_id = int(row["id"])
        held = bool(row["held"])
        # The case is defined with every message (D-TS-13): while it is not defined, and again while it is unknown -
        # a later message («по депозиту», a PDF) gives the category. A held appeal (CA) collects the triggers of every
        # message; the category is set when it is released.
        searching = row["classified_at"] is None or row["category"] == UNKNOWN
        # Code candidates and the triggers are kept for every message: the flow looks at the whole appeal.
        codes = code_candidates(msg.text, cfg.code_exclusions)
        found = hits(msg.text, msg.media_type, rules(cfg))
        added = await conn.fetchval(
            "INSERT INTO ts_appeal_messages (account_id, msg_id, appeal_id, msg_date, media_type, d_rules, w_rules, "
            "codes) VALUES ($1, $2, $3, $4, $5, $6, $7, $8) ON CONFLICT DO NOTHING RETURNING appeal_id",
            msg.account_id, msg.msg_id, appeal_id, msg.msg_date, msg.media_type,
            sorted({h.rule for h in found if h.kind == D}), sorted({h.rule for h in found if h.kind == WW}), codes)
        if added is None:
            return False  # this message is in already (a repeat after a crash)
        # Not defined yet: «nothing found» waits `burst_s` from the LAST message (the player may go on writing).
        await conn.execute("UPDATE ts_appeals SET messages = messages + 1, last_msg_at = greatest(last_msg_at, $2), "
                           "decide_by = CASE WHEN classified_at IS NULL AND NOT held THEN greatest(decide_by, "
                           "$2::timestamptz + make_interval(secs => $3::float8)) ELSE decide_by END, "
                           "updated_at = now() WHERE id = $1", appeal_id, msg.msg_date, cfg.burst_s)
        if not searching or held:
            return False
        # 1. A code the player sent: a withdrawal of this player with it -> withdrawal at once (D-TS-5).
        known = await TS_codes.find(conn, msg.tg_id, codes) if codes else None
        if known is not None:
            return await set_category(conn, appeal_id, WW, "code", [Hit("w.code", WW, known.code)], msg.msg_id)
        # 2. The triggers: deposit only, withdrawal only, both -> unknown (mixed); nothing -> wait.
        decided = decide(found)
        if decided is None or (row["category"] == UNKNOWN and decided[0] not in CATEGORY_OF):
            return False  # an unknown appeal changes only to a deposit or a withdrawal
        return await set_category(conn, appeal_id, decided[0], decided[1], found, msg.msg_id)


async def _reopen(conn: asyncpg.Connection, cfg: TSConfig, msg: PlayerMessage) -> None:
    """The player writes again after «закрыто игнором» (D-TS-14): within `reopen_hours` the same appeal opens again -
    unless the message is about the other category (then that appeal is closed for good and a new one is made).
    An appeal with an order forwarded goes to R-open (Autosup offers the order again); one without an order goes on
    at its stage (the ID, the code, the receipt ...); a decided one without an order (как вывести) is not opened."""
    row = await conn.fetchrow(
        "SELECT id, category, stage FROM ts_appeals WHERE tg_id = $1 AND account_id = $3 AND status = 'ignored' "
        "AND greatest(last_msg_at, stage_asked_at) > now() - make_interval(secs => $2::float8) "
        "ORDER BY closed_at DESC LIMIT 1 FOR UPDATE", msg.tg_id, cfg.reopen_hours * 3600, msg.account_id)
    if row is None:
        return
    appeal_id = int(row["id"])
    kinds = {h.kind for h in hits(msg.text, msg.media_type, rules(cfg))}
    other = {CATEGORY_OF[k] for k in kinds if k in CATEGORY_OF} - {row["category"]}
    order = (await fields(conn, appeal_id)).get("order_chat") is not None
    if (other and len(kinds) == 1) or (row["stage"] == "F-more" and not order):
        await finalize(conn, appeal_id, "new_appeal")
        return
    stage = "R-open" if order else row["stage"]
    status = "waiting_player" if STAGES.get(stage, (None, "", False))[2] else "in_progress"
    await conn.execute(
        "UPDATE ts_appeals SET status = $2, stage = $3, stage_at = now(), stage_deadline = NULL, closed_at = NULL, "
        "close_reason = NULL, reopens = reopens + 1, updated_at = now() WHERE id = $1", appeal_id, status, stage)
    await journal(conn, appeal_id, "status", "ignored", status, msg_id=msg.msg_id, note="игрок вернулся")
    if stage != row["stage"]:
        await journal(conn, appeal_id, "stage", row["stage"], stage, msg_id=msg.msg_id)
    await set_ticket_status(conn, appeal_id, status)
    log.info("TS: appeal %s of %s opened again after the silence (%s)", appeal_id, msg.tg_id, stage)


async def finalize(db: Any, appeal_id: int, note: str) -> None:
    """«Закрыто игнором» -> closed for good: done when the case was decided (the extra question), else cancelled."""
    row = await db.fetchrow(
        "UPDATE ts_appeals SET status = CASE WHEN stage IN ('F-more', 'F-bye') THEN 'done' ELSE 'cancelled' END, "
        "updated_at = now() WHERE id = $1 AND status = 'ignored' RETURNING status", appeal_id)
    if row is not None:
        await journal(db, appeal_id, "status", "ignored", row["status"], note=note)
        await set_ticket_status(db, appeal_id, row["status"])


async def finalize_ignored(pool: asyncpg.Pool, hours: float) -> int:
    """The appeals «закрыто игнором» longer than `hours` (24 h of silence) are closed for good."""
    rows = await pool.fetch("SELECT id FROM ts_appeals WHERE status = 'ignored' "
                            "AND greatest(last_msg_at, stage_asked_at) <= now() - make_interval(secs => $1::float8) "
                            "LIMIT 100", hours * 3600)
    for r in rows:
        await finalize(pool, int(r["id"]), f"{hours:g} ч без ответа")
    return len(rows)


async def set_category(conn: asyncpg.Connection, appeal_id: int, kind: str, reason: str, found: list[Hit],
                       msg_id: int | None) -> bool:
    """Write the category (`kind` of the rules: D, WW, or Q - unknown), the class (the triggers of a deposit or a
    withdrawal are the triggers of a problem), the ticket of the category and the protocol appeal.<category> in one
    transaction (D-RM-12)."""
    category = CATEGORY_OF.get(kind, UNKNOWN)
    klass = PROBLEM if category in TEMPLATES else None
    fragments = list(dict.fromkeys(h.fragment for h in found))
    row = await conn.fetchrow(
        "UPDATE ts_appeals SET category = $2, category_reason = $3, trigger_rules = $4, trigger_text = $5, "
        "trigger_msg_id = $6, class = $7, classified_at = now(), updated_at = now() WHERE id = $1 "
        "RETURNING tg_id, account_id",
        appeal_id, category, reason, sorted({h.rule for h in found}), ", ".join(fragments) or None, msg_id, klass)
    await journal(conn, appeal_id, "category", None, category, msg_id=msg_id,
                  note=f"{reason}: {', '.join(fragments)}" if fragments else reason)
    if klass is not None:
        await journal(conn, appeal_id, "class", None, klass)
        ticket = await TS_ticket.create(conn, appeal_id, category, int(row["tg_id"]), int(row["account_id"]))
        await journal(conn, ticket.id, "code", None, ticket.code, entity="ticket", note=f"обращение #{appeal_id}")
    log.info("TS: the case of appeal %s of %s: %s (%s: %s)", appeal_id, row["tg_id"], category, reason,
             fragments)
    return await emit(conn, f"appeal.{category}", appeal_id, {
        "appeal_id": appeal_id, "tg_id": int(row["tg_id"]), "account_id": int(row["account_id"]),
        "category": category, "reason": reason, "rules": sorted({h.rule for h in found}), "trigger": fragments,
        "msg_id": msg_id})


# ---- the appeal --------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Appeal:
    id: int
    tg_id: int
    account_id: int
    category: str | None  # deposit / withdrawal / promo / blocking / unknown; None: not defined yet
    decided: bool  # the definition of the case is over
    stage: str | None
    stage_asked_at: datetime | None
    stage_deadline: datetime | None
    status: str = "new"
    klass: str | None = None
    case_type: str | None = None
    reopens: int = 0  # how many times it was opened again after «закрыто игнором» (D-TS-14)


_SELECT = ("SELECT id, tg_id, account_id, category, classified_at IS NOT NULL AS decided, stage, stage_asked_at, "
           "stage_deadline, status, class, case_type, reopens FROM ts_appeals WHERE {where}")


def _appeal(row: Any) -> Appeal | None:
    return None if row is None else Appeal(
        id=int(row["id"]), tg_id=int(row["tg_id"]), account_id=int(row["account_id"]), category=row["category"],
        decided=bool(row["decided"]), stage=row["stage"], stage_asked_at=row["stage_asked_at"],
        stage_deadline=row["stage_deadline"], status=row["status"], klass=row["class"], case_type=row["case_type"],
        reopens=int(row["reopens"]))


async def open_appeal(db: Any, tg_id: int, account_id: int) -> Appeal | None:
    """The open appeal of a player with this account of the pool (D-TS-15: one per player and account), or None."""
    return _appeal(await db.fetchrow(_SELECT.format(where="tg_id = $1 AND account_id = $2 AND is_open"), tg_id,
                                     account_id))


async def appeal(db: Any, appeal_id: int) -> Appeal | None:
    return _appeal(await db.fetchrow(_SELECT.format(where="id = $1"), appeal_id))


async def set_stage(db: Any, appeal_id: int, stage: str, *, expect: tuple[str | None, ...],
                    deadline: datetime | None = None, asked: bool = False, status: str | None = None,
                    msg_id: int | None = None, note: str | None = None, **fields: Any) -> bool:
    """Move the open appeal to `stage` if it is now at one of `expect` (None: no stage yet).

    Returns False when the stage moved meanwhile (another task took it): the caller does nothing then.
    `deadline`: the wait of a request ends then (NULL for the other stages); `asked`: the request was queued now.
    `status`: the new status; by default waiting_player for a stage that waits for the player, else in_progress.
    `fields`: fields of the ticket of the appeal written with the stage (code, order_chat ...).
    """
    if stage not in STAGES:
        raise ValueError(f"unknown stage {stage!r}")
    status = status or ("waiting_player" if STAGES[stage][2] else "in_progress")
    if status not in OPEN:
        raise ValueError(f"set_stage: {status!r} is not an open status (close() closes)")
    stages = [s for s in expect if s is not None]
    async with _tx(db) as conn:  # the stage, its journal and the fields of the ticket are seen together
        row = await conn.fetchrow(
            "WITH old AS (SELECT stage, status FROM ts_appeals WHERE id = $1) "
            "UPDATE ts_appeals a SET stage = $2, status = $6, stage_at = now(), stage_deadline = $4, "
            "stage_asked_at = CASE WHEN $5 THEN now() ELSE stage_asked_at END, updated_at = now() FROM old "
            "WHERE a.id = $1 AND a.is_open AND (a.stage = ANY($3::text[]) OR ($7 AND a.stage IS NULL)) "
            "RETURNING old.stage AS before, old.status AS was",
            appeal_id, stage, stages, deadline, asked, status, None in expect)
        if row is None:
            return False
        await journal(conn, appeal_id, "stage", row["before"], stage, msg_id=msg_id, note=note)
        if row["was"] != status:
            await journal(conn, appeal_id, "status", row["was"], status)
        if fields:
            await set_fields(conn, appeal_id, **fields)
    log.info("TS: appeal %s -> %s (%s)%s", appeal_id, stage, status, f" ({note})" if note else "")
    return True


@asynccontextmanager
async def _tx(db: Any) -> AsyncIterator[Any]:
    """A transaction on `db`: a pool gives a connection of its own; a connection is used as it is."""
    if isinstance(db, asyncpg.Pool) or hasattr(db, "acquire"):  # a pool, also the limited pool of a module (TZ-10)
        async with db.acquire() as conn, conn.transaction():
            yield conn
    else:
        async with db.transaction():
            yield db


async def set_status(db: Any, appeal_id: int, status: str, note: str | None = None) -> None:
    """The status of the question (D-TS-10, D-TS-11); a closed status closes the appeal (close)."""
    if status not in STATUSES:
        raise ValueError(f"unknown status {status!r}")
    if status in CLOSED:
        await close(db, appeal_id, note or status, status)
        return
    before = await db.fetchval("SELECT status FROM ts_appeals WHERE id = $1", appeal_id)
    if before == status:
        return
    await db.execute("UPDATE ts_appeals SET status = $2, updated_at = now() WHERE id = $1", appeal_id, status)
    await journal(db, appeal_id, "status", before, status, note=note)


async def set_class(db: Any, appeal_id: int, klass: str, note: str | None = None) -> None:
    """The class of the appeal: consultation / problem (D-TS-13: the decision tells which it is)."""
    before = await db.fetchval("SELECT class FROM ts_appeals WHERE id = $1", appeal_id)
    if before == klass:
        return
    await db.execute("UPDATE ts_appeals SET class = $2, updated_at = now() WHERE id = $1", appeal_id, klass)
    await journal(db, appeal_id, "class", before, klass, note=note)


async def set_case_type(db: Any, appeal_id: int, case_type: str | None, note: str | None = None) -> None:
    if case_type is not None and case_type not in CASE_TYPES:
        raise ValueError(f"unknown case type {case_type!r}")
    before = await db.fetchval("SELECT case_type FROM ts_appeals WHERE id = $1", appeal_id)
    if before == case_type:
        return
    await db.execute("UPDATE ts_appeals SET case_type = $2, updated_at = now() WHERE id = $1", appeal_id, case_type)
    await journal(db, appeal_id, "case_type", before, case_type, note=note)


# ---- the fields of the ticket of an appeal -----------------------------------------------------------------------
async def fields(db: Any, appeal_id: int) -> dict[str, Any]:
    """The fields of the ticket of the appeal ({} when it has none)."""
    raw = await db.fetchval("SELECT fields FROM ts_tickets WHERE appeal_id = $1", appeal_id)
    if raw is None:
        return {}
    return dict(json.loads(raw) if isinstance(raw, str) else raw)


async def set_fields(db: Any, appeal_id: int, **values: Any) -> None:
    """Write fields of the ticket of the appeal (None deletes a field); each change is journaled."""
    row = await db.fetchrow("SELECT id, fields FROM ts_tickets WHERE appeal_id = $1", appeal_id)
    if row is None:
        return
    old = dict(json.loads(row["fields"]) if isinstance(row["fields"], str) else row["fields"])
    new = dict(old)
    for k, v in values.items():
        if v is None:
            new.pop(k, None)
        else:
            new[k] = v
    if new == old:
        return
    await db.execute("UPDATE ts_tickets SET fields = $2::jsonb, updated_at = now() WHERE id = $1", row["id"],
                     json.dumps(new, ensure_ascii=False, default=str))
    for k in values:
        if old.get(k) != new.get(k):
            await journal(db, int(row["id"]), f"fields.{k}", old.get(k), new.get(k), entity="ticket")


async def set_ticket_status(db: Any, appeal_id: int, status: str) -> None:
    row = await db.fetchrow("SELECT id, status FROM ts_tickets WHERE appeal_id = $1", appeal_id)
    if row is None or row["status"] == status:
        return
    await db.execute("UPDATE ts_tickets SET status = $2, updated_at = now() WHERE id = $1", row["id"], status)
    await journal(db, int(row["id"]), "status", row["status"], status, entity="ticket")


# ---- the life of an appeal ---------------------------------------------------------------------------------------
async def release(pool: asyncpg.Pool, runtime: Any, appeal_id: int, at: datetime) -> bool:
    """A held appeal (CA) goes on (D-TS-9): its messages, the night ones and the answer, are checked in order as the
    definition of the case checks them (a code of the player -> withdrawal; the triggers of one message -> deposit /
    withdrawal / unknown); nothing -> the usual wait of `burst_s` from `at`. True: a protocol was written."""
    cfg = config(runtime)
    burst = cfg.burst_s if cfg is not None else 15.0
    async with pool.acquire() as conn, conn.transaction():
        row = await conn.fetchrow("SELECT tg_id, classified_at, held FROM ts_appeals WHERE id = $1 AND is_open "
                                  "FOR UPDATE", appeal_id)
        if row is None or not row["held"]:
            return False
        await conn.execute("UPDATE ts_appeals SET held = false, decide_by = $2::timestamptz + "
                           "make_interval(secs => $3::float8), updated_at = now() WHERE id = $1", appeal_id, at, burst)
        if row["classified_at"] is not None:
            return False
        tg_id = int(row["tg_id"])
        for m in await conn.fetch("SELECT msg_id, d_rules, w_rules, codes FROM ts_appeal_messages "
                                  "WHERE appeal_id = $1 ORDER BY msg_date, msg_id", appeal_id):
            known = await TS_codes.find(conn, tg_id, list(m["codes"])) if m["codes"] else None
            if known is not None:
                return await set_category(conn, appeal_id, WW, "code", [Hit("w.code", WW, known.code)],
                                          int(m["msg_id"]))
            found = [Hit(r, D, r) for r in m["d_rules"]] + [Hit(r, WW, r) for r in m["w_rules"]]
            decided = decide(found)
            if decided is not None:
                return await set_category(conn, appeal_id, decided[0], decided[1], found, int(m["msg_id"]))
    return False


async def close(db: Any, appeal_id: int, reason: str, status: str = "cancelled") -> bool:
    """Close an open appeal with a closed status (CA, silence ...); its ticket gets the same status."""
    if status not in CLOSED:
        raise ValueError(f"close: {status!r} is not a closed status")
    row = await db.fetchrow("WITH old AS (SELECT status FROM ts_appeals WHERE id = $1) "
                            "UPDATE ts_appeals a SET status = $3, closed_at = now(), close_reason = $2, "
                            "updated_at = now() FROM old WHERE a.id = $1 AND a.is_open RETURNING old.status AS was",
                            appeal_id, reason, status)
    if row is None:
        return False
    await journal(db, appeal_id, "status", row["was"], status, note=reason)
    await set_ticket_status(db, appeal_id, status)
    log.info("TS: appeal %s closed (%s, %s)", appeal_id, reason, status)
    return True


async def held(db: Any, appeal_id: int) -> bool:
    return bool(await db.fetchval("SELECT held FROM ts_appeals WHERE id = $1", appeal_id))


async def first_msg(db: Any, appeal_id: int) -> tuple[int, datetime] | None:
    """(the first message, its date) of an appeal."""
    row = await db.fetchrow("SELECT first_msg_id, opened_at FROM ts_appeals WHERE id = $1", appeal_id)
    return None if row is None else (int(row["first_msg_id"]), row["opened_at"])


async def code_messages(db: Any, appeal_id: int, only_msg: int | None = None) -> list[tuple[int, list[str]]]:
    """Messages of the appeal with code candidates (all, or the one `only_msg`), newest first: (msg_id, codes)."""
    rows = await db.fetch(
        "SELECT msg_id, codes FROM ts_appeal_messages WHERE appeal_id = $1 AND codes <> '{}' "
        "AND ($2::bigint IS NULL OR msg_id = $2) ORDER BY msg_date DESC, msg_id DESC", appeal_id, only_msg)
    return [(int(r["msg_id"]), list(r["codes"])) for r in rows]


async def media_messages(db: Any, appeal_id: int, kinds: tuple[str, ...]) -> list[tuple[int, datetime, str]]:
    """Messages of the appeal with a file of `kinds` (pdf, photo), oldest first: (msg_id, date, media_type)."""
    rows = await db.fetch(
        "SELECT msg_id, msg_date, media_type FROM ts_appeal_messages WHERE appeal_id = $1 "
        "AND media_type = ANY($2::text[]) ORDER BY msg_date, msg_id", appeal_id, list(kinds))
    return [(int(r["msg_id"]), r["msg_date"], str(r["media_type"])) for r in rows]


async def texts(db: Any, appeal_id: int) -> list[tuple[int, str]]:
    """The texts of the player's messages of the appeal, oldest first: (msg_id, text) - the last version."""
    rows = await db.fetch(
        "SELECT am.msg_id, (SELECT m.text FROM messages m WHERE m.chat_id = a.tg_id AND m.account_id = am.account_id "
        "  AND m.msg_id = am.msg_id ORDER BY m.version DESC LIMIT 1) AS text "
        "FROM ts_appeal_messages am JOIN ts_appeals a ON a.id = am.appeal_id WHERE am.appeal_id = $1 "
        "ORDER BY am.msg_date, am.msg_id", appeal_id)
    return [(int(r["msg_id"]), str(r["text"])) for r in rows if r["text"]]


async def last_msg(db: Any, appeal_id: int) -> int | None:
    """The newest message of the player in the appeal."""
    value = await db.fetchval("SELECT msg_id FROM ts_appeal_messages WHERE appeal_id = $1 "
                              "ORDER BY msg_date DESC, msg_id DESC LIMIT 1", appeal_id)
    return int(value) if value is not None else None
