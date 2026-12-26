"""CK: the outcome of a failcheck (D-CK-24): the reward chosen, credited or refused.

One state machine for both places that change it - the buttons of the card (CK_buttons) and the tab Failcheck of the
kassa site (through CK_contract):

    new (🕐) - freebet / freespin -> chosen (🕊) - done -> done (✅);  refuse from any -> refused (❌);  back - one step.

The database is the truth: the module builds the card and the board from it, so a change made on the site shows in
Telegram at the next tick and the other way round. Every change is a row of `ck_fail_log`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

ROLES = frozenset({"support", "admin", "dev"})  # who may change it (customer 2026-12-25): no managers
SWITCH = "ckbuttons"
SWITCH_TITLE = "Кнопки сбойчеков"

NEW, CHOSEN, DONE, REFUSED = "new", "chosen", "done", "refused"
FREEBET, FREESPIN = "freebet", "freespin"
EMOJI = {NEW: "🕐", CHOSEN: "🕊", DONE: "✅", REFUSED: "❌"}
KIND_WORD = {FREEBET: "Фрибет", FREESPIN: "Фриспин"}
ACTIONS = (FREEBET, FREESPIN, "none", NEW, CHOSEN, DONE, "refuse", "back")


class FailError(ValueError):
    """The change is not made; the text is for the person."""


class FailStale(FailError):
    """Somebody changed it meanwhile."""


@dataclass(frozen=True, slots=True)
class Fail:
    state: str = NEW
    kind: str | None = None
    prev: str | None = None  # the state before the refusal


def step(now: Fail, action: str) -> Fail:
    """The state after the action; the same - nothing to do."""
    if action in (FREEBET, FREESPIN):
        if now.state == REFUSED:
            raise FailError("Сбойчек отменён: сначала верните его")
        return Fail(DONE if now.state == DONE else CHOSEN, action, now.prev)
    if action == "none":  # «не выбрано» of the site
        if now.state in (DONE, REFUSED):
            raise FailError("Сначала верните сбойчек в работу")
        return Fail()
    if action == NEW:
        return Fail()
    if action in (CHOSEN, DONE):
        if now.kind is None:
            raise FailError("Сначала выберите фрибет или фриспин")
        return Fail(action, now.kind)
    if action == "refuse":
        return now if now.state == REFUSED else Fail(REFUSED, now.kind, now.state)
    if action == "back":
        if now.state == REFUSED:
            prev = now.prev or (CHOSEN if now.kind else NEW)
            return Fail(prev, now.kind)
        if now.state == DONE:
            return Fail(CHOSEN, now.kind) if now.kind else Fail()
        return now
    raise FailError("Неизвестное действие")


async def act(con: Any, card_id: int, action: str, who: int | None, via: str, *,
              expect: tuple[str, str | None] | None = None, chat_id: int | None = None,
              msg_id: int | None = None) -> bool:
    """One change of a failcheck, in the transaction of the caller; True - something changed. `expect` - the (state,
    kind) the person saw; `chat_id`, `msg_id` - the message with the button: it must be the card as it is now."""
    row = await con.fetchrow("SELECT fc_state, fc_kind, fc_prev, chat_id, card_msg_id FROM ck_cards WHERE id = $1 "
                             "AND role = 'failcheck' AND removed_at IS NULL FOR UPDATE", card_id)
    if row is None:
        raise FailError("Сбойчек не найден или удалён")
    if chat_id is not None and (row["chat_id"], row["card_msg_id"]) != (chat_id, msg_id):
        raise FailStale("Это старая карточка")
    now = Fail(row["fc_state"], row["fc_kind"], row["fc_prev"])
    if expect is not None and expect != (now.state, now.kind):
        raise FailStale("Сбойчек уже изменили: показываю, как сейчас")
    to = step(now, action)
    if to == now:
        return False
    await con.execute(
        "UPDATE ck_cards SET fc_state = $2, fc_kind = $3, fc_prev = $4, "
        "chosen_at = CASE WHEN $3::text IS NULL THEN NULL WHEN fc_kind IS DISTINCT FROM $3 THEN now() "
        "ELSE chosen_at END, "
        "chosen_by = CASE WHEN $3::text IS NULL THEN NULL WHEN fc_kind IS DISTINCT FROM $3 THEN $5 ELSE chosen_by END, "
        # a refusal keeps the moment of the credit: «Вернуть» brings it back
        "final_at = CASE WHEN $2 = 'refused' THEN final_at WHEN $2 = 'done' THEN coalesce(final_at, now()) END, "
        "final_by = CASE WHEN $2 = 'refused' THEN final_by WHEN $2 = 'done' AND final_at IS NOT NULL THEN final_by "
        "WHEN $2 = 'done' THEN $5 END, "
        "closed_at = CASE WHEN $2 NOT IN ('done', 'refused') THEN NULL WHEN $2 = fc_state THEN closed_at "
        "ELSE now() END, "
        "closed_by = CASE WHEN $2 NOT IN ('done', 'refused') THEN NULL WHEN $2 = fc_state THEN closed_by ELSE $5 END, "
        "dove_at = CASE WHEN $2 = 'done' THEN dove_at END WHERE id = $1",
        card_id, to.state, to.kind, to.prev, who)
    await con.execute(
        "INSERT INTO ck_fail_log (card_id, actor, via, state_from, state_to, kind_from, kind_to) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7)", card_id, who, via, now.state, to.state, now.kind, to.kind)
    return True


# ---- reads for the site ------------------------------------------------------------------------------------------
_ROWS = (
    "SELECT c.id, c.chat_id, c.card_msg_id, c.card_account, c.deposit_id, c.mel_id, c.tg_id, c.tg_name, "
    "c.deposits_ok, coalesce(k.kassa, c.kassa) AS kassa, round(c.amount::numeric, 2) AS amount, c.reason, "
    "c.created_at, c.author, c.src_chat, c.src_msg, c.fc_state AS state, c.fc_kind AS kind, c.chosen_at, c.chosen_by, "
    "c.final_at, c.final_by, c.closed_at, c.closed_by, c.buttons, c.test, d.status AS order_status, "
    "d.created_at AS order_at, d.receipt_at, d.final_at AS order_final_at, d.method, d.cancel_reason "
    "FROM ck_cards c LEFT JOIN orders_v_deposits d ON d.deposit_id = c.deposit_id "
    "LEFT JOIN orders_v_kassas k ON k.chat_id = d.chat_id WHERE c.role = 'failcheck' AND c.removed_at IS NULL ")


async def rows(con: Any, start: datetime, end: datetime) -> list[dict[str, Any]]:
    """The failchecks created in [start, end), the newest first."""
    return [dict(r) for r in await con.fetch(
        _ROWS + "AND c.created_at >= $1 AND c.created_at < $2 ORDER BY c.created_at DESC, c.id DESC", start, end)]


async def one(con: Any, card_id: int) -> dict[str, Any] | None:
    row = await con.fetchrow(_ROWS + "AND c.id = $1", card_id)
    return dict(row) if row is not None else None


async def others(con: Any, card: dict[str, Any], limit: int = 50) -> list[dict[str, Any]]:
    """The other failchecks of the same player, by MelID or TGID."""
    return [dict(r) for r in await con.fetch(
        _ROWS + "AND c.id <> $1 AND c.test = $5 AND (c.mel_id = $2 OR c.tg_id = $3) "
        "ORDER BY c.created_at DESC LIMIT $4",
        card["id"], card["mel_id"], card["tg_id"], limit, card["test"])]


async def history(con: Any, card_id: int) -> list[dict[str, Any]]:
    """What happened to a failcheck, the oldest first: at, actor, via, event, and for a change - from / to."""
    return [dict(r) for r in await con.fetch(
        "SELECT at, actor, via, 'move' AS event, NULL AS note, state_from, state_to, kind_from, kind_to, id AS n "
        "FROM ck_fail_log WHERE card_id = $1 UNION ALL "
        "SELECT at, NULL, NULL, event, note, NULL, NULL, NULL, NULL, id FROM ck_journal WHERE card_id = $1 "
        "AND event IN ('created', 'reason', 'dove', 'dove_off', 'heart_on', 'heart_off', 'closed') ORDER BY 1, n",
        card_id)]


async def first_at(con: Any) -> datetime | None:
    found: datetime | None = await con.fetchval(
        "SELECT min(created_at) FROM ck_cards WHERE role = 'failcheck' AND removed_at IS NULL")
    return found
