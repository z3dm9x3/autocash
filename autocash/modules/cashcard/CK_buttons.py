"""CK: the buttons under a failcheck card in Telegram (D-CK-24) and the test card of CK_cli.

    🕐  [Фрибет] [Фриспин] [Отмена]
    🕊  [Зачислено] [Сменить] [Отмена] / [Открыть на сайте]
    ✅ ❌  [Вернуть]

«Сменить» carries the other reward itself: two presses at once give one change. The link leads to the kassa site only:
no address of YouTrack goes to Telegram (customer 2026-12-25: Telegram is outside). A press by a person without the
right - nothing in the chat, a card in `logs`.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from autocash.core.commands.rights import deny
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.telegram.api import RawEvent
from autocash.modules.cashcard import CK_fail as F

if TYPE_CHECKING:
    from autocash.modules.cashcard.CK_module import CashcardModule

log = logging.getLogger(__name__)

PRESS = "fc:"
GREEN, BLUE, RED = "success", "primary", "danger"
# What may be pressed in a state: anything else is a button of an old text.
ALLOWED = {F.NEW: (F.FREEBET, F.FREESPIN, "refuse"), F.CHOSEN: (F.FREEBET, F.FREESPIN, F.DONE, "refuse"),
           F.DONE: ("back",), F.REFUSED: ("back",)}


def markup(card_id: int, state: str, kind: str | None, url: str) -> dict[str, Any]:
    def button(text: str, action: str, style: str) -> dict[str, str]:
        return {"text": text, "data": f"{PRESS}{action}:{card_id}", "style": style}

    if state == F.NEW:
        return {"inline": [[button("Фрибет", F.FREEBET, GREEN), button("Фриспин", F.FREESPIN, BLUE),
                            button("Отмена", "refuse", RED)]]}
    if state == F.CHOSEN:
        other = F.FREESPIN if kind == F.FREEBET else F.FREEBET
        rows: list[list[dict[str, str]]] = [[button("Зачислено", F.DONE, GREEN), button("Сменить", other, BLUE),
                                            button("Отмена", "refuse", RED)]]
        if url:
            page = f"{url.rstrip('/')}/autocash/web/support/failcheck/{card_id}"
            rows.append([{"text": "Открыть на сайте", "url": page}])
        return {"inline": rows}
    return {"inline": [[button("Вернуть", "back", BLUE)]]}


def status(state: str, kind: str | None, test: bool = False) -> str:
    """The last line of the card: «Статус: 🕊 Фрибет»."""
    word = {F.NEW: "Не выбрано", F.CHOSEN: "", F.DONE: "Зачислено", F.REFUSED: "Отказано"}[state]
    reward = F.KIND_WORD.get(kind or "", "")
    text = f"{F.EMOJI[state]} " + (f"{word} · {reward}" if word and reward else word or reward)
    return f"Статус: {text}" + ("\n🧪 Тестовая карточка" if test else "")


def parse(data: str) -> tuple[str, int] | None:
    if not data.startswith(PRESS):
        return None
    action, _, raw = data[len(PRESS):].partition(":")
    return (action, int(raw)) if action in F.ACTIONS and raw.isdecimal() and len(raw) < 18 else None


async def press(mod: CashcardModule, ev: RawEvent) -> None:
    """A button under a card in the group failcheck."""
    found = parse(ev.text or "")
    if found is None or ev.chat_id is None or ev.sender_id is None:
        return
    action, card_id = found
    rt = mod.svc.runtime()
    log.info("CK: press %s of %s on card %s", action, ev.sender_id, card_id)
    if not mod.svc.switches.is_on(F.SWITCH):
        return
    if rt.directory.user_role(ev.sender_id) not in F.ROLES:
        deny(mod.svc.notify, rt, ev.sender_id, ev.chat_id, "кнопка сбойчека")
        return
    async with mod._lock:
        await mod._locate()  # the card may be delivered a moment ago
        try:
            async with mod.svc.db.pool.acquire() as con, con.transaction():
                state = await con.fetchval("SELECT fc_state FROM ck_cards WHERE id = $1 FOR UPDATE", card_id)
                if action not in ALLOWED.get(state or "", ()):
                    return
                await F.act(con, card_id, action, ev.sender_id, "bot", chat_id=ev.chat_id, msg_id=ev.msg_id)
        except F.FailError as exc:
            log.info("CK: the press on card %s is not taken: %s", card_id, exc)
            return
        await mod._sync()


# ---- the test card (CK_cli) --------------------------------------------------------------------------------------
class Refused(Exception):
    """The row of ck_drive is not done; the text goes to `error`."""


async def drive(mod: CashcardModule) -> None:
    """The rows of `ck_drive`, in order. Everything here is about cards with `test` only."""
    pool = mod.svc.db.pool
    for row in await pool.fetch("SELECT * FROM ck_drive WHERE done_at IS NULL ORDER BY id LIMIT 20"):
        task = card = error = None
        try:
            if row["action"] == "create":
                card = await _create(mod, int(row["id"]))
            elif row["action"] == "press":
                task = await _press(mod, row)
            else:
                await _remove(mod, int(row["card_id"] or 0))
        except Refused as exc:
            error = str(exc)
        await pool.execute("UPDATE ck_drive SET done_at = now(), task_id = $2, error = $3, "
                           "card_id = coalesce(card_id, $4) WHERE id = $1", row["id"], task, error, card)


async def _create(mod: CashcardModule, number: int) -> int:
    if not mod.svc.switches.is_on(F.SWITCH):
        raise Refused(f"переключатель «{F.SWITCH_TITLE}» выключен")
    groups = [c for c in mod._groups("failcheck") if await mod.enabled(c, "failcheck")]
    if not groups:
        raise Refused("нет группы failcheck с включёнными карточками")
    card_id: int = await mod.svc.db.pool.fetchval(
        "INSERT INTO ck_cards (chat_id, role, src_msg_id, src_account, code, mel_id, tg_name, deposits_ok, kassa, "
        "amount, reason, buttons, test) VALUES ($1, 'failcheck', $2, 0, $3, '1000000001', 'test', 1, 'Тестовая касса', "
        "2003, 'Тестовый сбойчек, не обрабатывать', true, true) RETURNING id",
        groups[0], -(10 ** 15 + number), f"ТЕСТ-{number}")
    await mod._journal(card_id, None, "created", "test")
    return card_id


async def _test_card(mod: CashcardModule, card_id: int) -> Any:
    row = await mod.svc.db.pool.fetchrow("SELECT * FROM ck_cards WHERE id = $1 AND test AND removed_at IS NULL",
                                         card_id)
    if row is None:
        raise Refused(f"карточка {card_id} не тестовая или уже убрана")
    return row


async def _press(mod: CashcardModule, row: Any) -> int | None:
    card = await _test_card(mod, int(row["card_id"] or 0))
    account = int(row["account_id"] or 0)
    if mod.svc.accounts().get(account) != "user":
        raise Refused(f"аккаунт {account} не из пула")
    if card["card_msg_id"] is None:
        raise Refused("карточка ещё не доставлена")
    shown = markup(int(card["id"]), card["fc_state"], card["fc_kind"], "")["inline"]
    if row["data"] not in [b.get("data") for line in shown for b in line]:
        raise Refused(f"под карточкой сейчас нет кнопки {row['data']}")
    return await mod._outbox(OutboundDraft(
        chat_id=int(card["chat_id"]), text=str(row["data"]), rule="ck.drive.click", action="click",
        target_msg_id=int(card["card_msg_id"]), via_account=account, dedup_key=f"cashcard:drive:{row['id']}"))


async def _remove(mod: CashcardModule, card_id: int) -> None:
    card = await _test_card(mod, card_id)
    await mod.svc.db.pool.execute("UPDATE ck_cards SET removed_at = now(), closed_at = coalesce(closed_at, now()) "
                                  "WHERE id = $1", card_id)
    if card["card_msg_id"] is not None:
        await mod._trash(int(card["chat_id"]), int(card["card_msg_id"]), card["card_account"], "test", card_id)
