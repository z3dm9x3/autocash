"""CK: the buttons of a failcheck and its outcome (D-CK-24) on the fake Telegram and a real PostgreSQL."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from autocash.core.app import App
from autocash.modules.cashcard import CK_buttons as B
from autocash.modules.cashcard import CK_fail as F
from autocash.modules.cashcard.CK_module import CashcardModule
from autocash.modules.cashcard.CK_tests.CK_test_cashcard import (
    DEV,
    FAILCHECK,
    MANAGER,
    SUP,
    SUPPORT,
    TS,
    ck_cfg,
    deleted,
    request,
)
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for

BOT = 8900


def test_every_step() -> None:
    new = F.Fail()
    fb = F.step(new, F.FREEBET)
    assert fb == F.Fail(F.CHOSEN, F.FREEBET)
    assert F.step(fb, F.FREESPIN) == F.Fail(F.CHOSEN, F.FREESPIN) and F.step(fb, F.FREEBET) == fb
    done = F.step(fb, F.DONE)
    assert done == F.Fail(F.DONE, F.FREEBET) and F.step(done, "back") == fb
    for before in (new, fb, done):  # «Вернуть» brings back what was before the refusal
        refused = F.step(before, "refuse")
        assert refused.state == F.REFUSED and refused.kind == before.kind
        assert F.step(refused, "refuse") == refused and F.step(refused, "back") == before
    assert F.step(F.Fail(F.DONE), "back") == new  # an old one, without a reward
    assert F.step(fb, "none") == new and F.step(done, F.NEW) == new
    for now, action in ((new, F.DONE), (new, F.CHOSEN), (F.step(new, "refuse"), F.FREEBET), (done, "none"), (new, "x")):
        with pytest.raises(F.FailError):
            F.step(now, action)


def test_the_buttons_of_a_state() -> None:
    def names(state: str, kind: str | None = None, url: str = "https://s") -> list[list[tuple[str, str | None]]]:
        return [[(b["text"], b.get("style")) for b in row] for row in B.markup(7, state, kind, url)["inline"]]

    assert names(F.NEW) == [[("Фрибет", "success"), ("Фриспин", "primary"), ("Отмена", "danger")]]
    assert names(F.CHOSEN, F.FREEBET) == [[("Зачислено", "success"), ("Сменить", "primary"), ("Отмена", "danger")],
                                          [("Открыть на сайте", None)]]
    assert names(F.DONE, F.FREEBET) == names(F.REFUSED) == [[("Вернуть", "primary")]]
    chosen = B.markup(7, F.CHOSEN, F.FREESPIN, "https://s/")["inline"]
    assert chosen[0][1]["data"] == "fc:freebet:7" and chosen[1][0]["url"] == "https://s/autocash/web/support/failcheck/7"
    assert "youtrack" not in json.dumps(chosen).lower()
    assert B.parse("fc:done:7") == ("done", 7) and B.parse("fc:x:7") is None and B.parse("t:done:7") is None


async def fail_app(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any], on: bool = True,
                   bot_in: bool = True) -> App:
    for chat, title in ((SUP, "Sup"), (FAILCHECK, "Monitor Failcheck"), (TS, "Tickets")):
        who = (ACCOUNT, BOT) if bot_in or chat != FAILCHECK else (ACCOUNT,)
        fake.add_chat(chat, "supergroup", title, members=who).admins.update(who)
    fake.client(BOT, "bot")
    modules = [RoleManagerModule({DEV: "dev", MANAGER: "manager", SUPPORT: "support", ACCOUNT: "admin"}),
               PlayersModule(), OrdersModule(), CashcardModule()]
    app = await started(app_factory(cfg=ck_cfg(config), accounts=(ACCOUNT, BOT), modules=modules))
    fake.post(FAILCHECK, DEV, f"/grole {str(FAILCHECK)[4:]} failcheck")
    await wait_for(lambda: app.store.current.group_role(FAILCHECK) == "failcheck", timeout=30, what="the role")
    if on:
        await app.switches.set(F.SWITCH, True, DEV)
    return app


async def row_when(pool: Any, query: str, *args: Any) -> Any:
    """The row, once there is one."""
    for _ in range(300):
        row = await pool.fetchrow(query, *args)
        if row is not None:
            return row
        await asyncio.sleep(0.1)
    raise AssertionError(f"no row: {query}")


def bot_card(fake: FakeTelegram, dep: int | str) -> tuple[int, int] | None:
    """(the sender, the message) of the newest card of the deposit."""
    found = [(a, m) for a, c, t, m in fake.sent if c == FAILCHECK and f"Заявка: {dep}" in t]
    return found[-1] if found else None


def shown(fake: FakeTelegram, msg: int) -> str:
    return next(m.text for m in fake.chats[FAILCHECK].messages if m.id_for(BOT) == msg)


def names(fake: FakeTelegram, msg: int) -> list[str]:
    return [b["text"] for row in fake.markups.get((BOT, FAILCHECK, msg), {}).get("inline", []) for b in row]


async def test_the_buttons_move_a_failcheck(app_factory: AppFactory, fake: FakeTelegram,
                                            config: dict[str, Any]) -> None:
    app = await fail_app(app_factory, fake, config)
    pool = app.db.pool
    fake.post(FAILCHECK, SUPPORT, request(71), forwarded=True)
    await wait_for(lambda: bot_card(fake, 71) is not None, timeout=30, what="the card")
    sender, msg = bot_card(fake, 71) or (0, 0)
    assert sender == BOT and names(fake, msg) == ["Фрибет", "Фриспин", "Отмена"]
    assert shown(fake, msg).endswith("Причина: Укажите причину\nСтатус: 🕐 Не выбрано")
    card = await pool.fetchval("SELECT id FROM ck_cards WHERE deposit_id = 71")

    async def state() -> tuple[str, str | None]:
        row = await pool.fetchrow("SELECT fc_state, fc_kind FROM ck_cards WHERE id = $1", card)
        return row["fc_state"], row["fc_kind"]

    fake.press(BOT, FAILCHECK, msg, MANAGER, f"fc:freebet:{card}")  # a manager may not, a stranger neither
    fake.press(BOT, FAILCHECK, msg, 4242, f"fc:freebet:{card}")
    fake.press(BOT, FAILCHECK, msg, SUPPORT, f"fc:done:{card}")  # no such button now
    fake.press(BOT, FAILCHECK, msg + 500, SUPPORT, f"fc:freebet:{card}")  # another message
    await app.idle()
    assert await state() == ("new", None)

    fake.press(BOT, FAILCHECK, msg, SUPPORT, f"fc:freebet:{card}")
    fake.press(BOT, FAILCHECK, msg, SUPPORT, f"fc:freebet:{card}")  # twice: one change
    await wait_for(lambda: names(fake, msg) == ["Зачислено", "Сменить", "Отмена", "Открыть на сайте"], timeout=30,
                   what="the second step")
    assert shown(fake, msg).endswith("Статус: 🕊 Фрибет") and await state() == ("chosen", "freebet")
    assert await pool.fetchval("SELECT count(*) FROM ck_fail_log WHERE card_id = $1", card) == 1

    def board() -> str:
        msgs = [m for _, c, t, m in fake.sent if c == FAILCHECK and t.startswith("Файлчеки на")]
        return shown(fake, msgs[-1]) if msgs else ""

    await wait_for(lambda: board().endswith(" 🕊"), timeout=30, what="🕊 on the board")
    fake.press(BOT, FAILCHECK, msg, DEV, f"fc:freespin:{card}")  # «Сменить»
    await wait_for(lambda: shown(fake, msg).endswith("Статус: 🕊 Фриспин"), timeout=30, what="the other reward")
    fake.press(BOT, FAILCHECK, msg, SUPPORT, f"fc:done:{card}")
    await wait_for(lambda: names(fake, msg) == ["Вернуть"], timeout=30, what="credited")
    assert shown(fake, msg).endswith("Статус: ✅ Зачислено · Фриспин")
    row = await pool.fetchrow("SELECT final_by, final_at, closed_at, chosen_by FROM ck_cards WHERE id = $1", card)
    assert (row["final_by"], row["chosen_by"]) == (SUPPORT, DEV) and row["final_at"] and row["closed_at"]
    await wait_for(lambda: "нет\nБольше 1000 (0):\nнет" in board(), timeout=30, what="gone from the board")
    fake.press(BOT, FAILCHECK, msg, SUPPORT, f"fc:back:{card}")
    await wait_for(lambda: shown(fake, msg).endswith("Статус: 🕊 Фриспин"), timeout=30, what="back")
    fake.press(BOT, FAILCHECK, msg, SUPPORT, f"fc:refuse:{card}")
    await wait_for(lambda: shown(fake, msg).endswith("Статус: ❌ Отказано · Фриспин"), timeout=30, what="refused")
    assert names(fake, msg) == ["Вернуть"]
    fake.press(BOT, FAILCHECK, msg, SUPPORT, f"fc:back:{card}")
    await wait_for(lambda: shown(fake, msg).endswith("Статус: 🕊 Фриспин"), timeout=30, what="back again")

    # a change made on the site shows in Telegram; the state the page saw must be the one now
    async with pool.acquire() as con, con.transaction():
        with pytest.raises(F.FailStale):
            await F.act(con, card, "refuse", DEV, "site", expect=("new", None))
        assert await F.act(con, card, F.DONE, DEV, "site", expect=("chosen", "freespin"))
    await wait_for(lambda: names(fake, msg) == ["Вернуть"], timeout=30, what="the change of the site")

    # 🕊 and «+» mean nothing now; a reason by an answer works and keeps the buttons
    note = next(m for m in fake.chats[FAILCHECK].messages if m.id_for(BOT) == msg)
    fake.set_reactions(note, 0, {ACCOUNT: ()}, emoji={})
    fake.post(FAILCHECK, DEV, "+", reply_to=msg)
    fake.post(FAILCHECK, SUPPORT, "Не тот чек", reply_to=msg)
    await wait_for(lambda: "Причина: Не тот чек\nСтатус: ✅" in shown(fake, msg), timeout=30, what="the reason")
    assert await state() == ("done", "freespin") and names(fake, msg) == ["Вернуть"]
    steps = await F.history(pool, card)
    assert steps[0]["event"] == "created" and steps[-1]["event"] == "reason"
    assert [s["via"] for s in steps if s["event"] == "move"] == ["bot"] * 6 + ["site"]


async def test_off_nothing_changes_and_a_dove_goes_as_credited(app_factory: AppFactory, fake: FakeTelegram,
                                                                config: dict[str, Any]) -> None:
    app = await fail_app(app_factory, fake, config, on=False)
    pool = app.db.pool
    assert await pool.fetchval("SELECT command FROM switches WHERE name = $1", F.SWITCH) == ""
    fake.post(FAILCHECK, SUPPORT, request(72), forwarded=True)
    await wait_for(lambda: bot_card(fake, 72) is not None, timeout=30, what="the card")
    _, msg = bot_card(fake, 72) or (0, 0)
    text = next(m for m in fake.chats[FAILCHECK].messages if "Заявка: 72" in m.text and m.id_for(ACCOUNT) == msg)
    assert "Статус" not in text.text and not names(fake, msg)
    await row_when(pool, "SELECT 1 FROM ck_cards WHERE deposit_id = 72 AND card_msg_id IS NOT NULL")
    fake.set_reactions(text, 1, {ACCOUNT: ()}, emoji={"🕊": 1})
    row = await row_when(pool, "SELECT final_at, dove_at FROM ck_cards WHERE deposit_id = 72 AND fc_state = 'done'")
    assert row["final_at"] and row["dove_at"]
    fake.set_reactions(text, 0, {ACCOUNT: ()}, emoji={})
    await row_when(pool, "SELECT 1 FROM ck_cards WHERE deposit_id = 72 AND closed_at IS NULL AND fc_state = 'new'")


async def test_the_test_card(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app = await fail_app(app_factory, fake, config)
    pool = app.db.pool

    async def drive(action: str, card: int | None = None, data: str | None = None) -> Any:
        number = await pool.fetchval("INSERT INTO ck_drive (action, card_id, data, account_id) VALUES ($1, $2, $3, $4) "
                                     "RETURNING id", action, card, data, ACCOUNT)
        return await row_when(pool, "SELECT * FROM ck_drive WHERE id = $1 AND done_at IS NOT NULL", number)

    card = (await drive("create"))["card_id"]
    await wait_for(lambda: bot_card(fake, "ТЕСТ-1") is not None, timeout=30, what="the test card")
    _, msg = bot_card(fake, "ТЕСТ-1") or (0, 0)
    assert shown(fake, msg).endswith("🧪 Тестовая карточка")
    assert (await drive("press", card, f"fc:done:{card}"))["error"]  # there is no such button now
    await pool.execute("UPDATE ck_cards SET card_msg_id = $2 WHERE id = $1 AND card_msg_id IS NULL", card, msg)
    assert (await drive("press", card, f"fc:freespin:{card}"))["error"] is None
    await wait_for(lambda: "🕊 Фриспин" in shown(fake, msg), timeout=30, what="pressed by the account")
    fake.post(FAILCHECK, SUPPORT, request(73), forwarded=True)  # a real one is not touched
    await wait_for(lambda: bot_card(fake, 73) is not None, timeout=30, what="the real card")
    real = await pool.fetchval("SELECT id FROM ck_cards WHERE deposit_id = 73")
    assert (await drive("press", real, f"fc:refuse:{real}"))["error"] and (await drive("remove", real))["error"]
    board = [m for _, c, t, m in fake.sent if c == FAILCHECK and t.startswith("Файлчеки на")][-1]
    await wait_for(lambda: "2003.00" in shown(fake, board), timeout=30, what="the board")
    assert "Тестовая касса" not in shown(fake, board)
    assert (await drive("remove", card))["error"] is None
    await wait_for(lambda: deleted(fake, FAILCHECK, msg), timeout=30, what="the test card deleted")


async def test_no_bot_in_the_chat_the_card_goes_as_before(app_factory: AppFactory, fake: FakeTelegram,
                                                          config: dict[str, Any]) -> None:
    """The buttons are on, but the bot may not write to failcheck (D-CK-25): the card comes from an account of the
    pool without buttons, and 🕊 and «+» work for it as before the buttons."""
    app = await fail_app(app_factory, fake, config, bot_in=False)
    pool = app.db.pool
    fake.post(FAILCHECK, SUPPORT, request(74), forwarded=True)
    await wait_for(lambda: bot_card(fake, 74) is not None, timeout=30, what="the card")
    sender, msg = bot_card(fake, 74) or (0, 0)
    assert sender == ACCOUNT and not names(fake, msg)
    text = next(m for m in fake.chats[FAILCHECK].messages if "Заявка: 74" in m.text and m.id_for(ACCOUNT) == msg)
    assert "Статус" not in text.text
    row = await row_when(pool, "SELECT id, buttons FROM ck_cards WHERE deposit_id = 74 AND card_msg_id IS NOT NULL")
    assert row["buttons"] is False
    assert await pool.fetchval("SELECT count(*) FROM ck_journal WHERE card_id = $1 AND event = 'no_buttons'",
                               row["id"]) == 1
    fake.set_reactions(text, 1, {ACCOUNT: ()}, emoji={"🕊": 1})
    await row_when(pool, "SELECT 1 FROM ck_cards WHERE deposit_id = 74 AND fc_state = 'done' AND dove_at IS NOT NULL")
    fake.set_reactions(text, 0, {ACCOUNT: ()}, emoji={})
    await row_when(pool, "SELECT 1 FROM ck_cards WHERE deposit_id = 74 AND closed_at IS NULL AND fc_state = 'new'")
    fake.post(FAILCHECK, MANAGER, "+", reply_to=msg)
    await row_when(pool, "SELECT 1 FROM ck_cards WHERE deposit_id = 74 AND closed_at IS NOT NULL AND closed_by = $1",
                   MANAGER)
