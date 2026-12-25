"""AS 1.5: the debug mode /asd15 (D-AS-30) on the fake Telegram and a real PostgreSQL.

Autosup 1.5 works on no account (`accounts` empty); a tester turns the debug mode on in his private dialog and is led
there; his deposits are the cards of the group `asdebug`, whoever's they are.
"""

from __future__ import annotations

from typing import Any

import pytest

from autocash.core.app import App
from autocash.modules.autosup_1_5.AS_module import Autosup15Module
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for

TESTER = 9701  # support: may use /asd15
PLAYER = 9702  # a player: may not
DEV = 9703
OTHER = 665  # the TGID the card of the group asdebug names
ASDEBUG = -1001000000701
FACT = "Стандартное время обработки от 1 до 30 минут"
MORE = "Могу ещё чем-нибудь помочь?"


def receipt(dep: int, tg: int) -> str:
    return (f"[ДЕПОЗИТ]\nDeposit ID: {dep}\nПользователь: @p{tg} ID: {tg}\nТип пользователя: USER\n"
            f"Успешных депозитов: 🟢 1\nНомер счёта: 5550006650\nСумма пополнения: 1000.00\n"
            f"Метод оплаты: Hermes Cash СБП/Карты 1000 - 1000")


@pytest.fixture
def cfg(config: dict[str, Any]) -> dict[str, Any]:
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {},
                         "autosup_1_5": {"config": {"accounts": [], "open_wait_s": 0.3, "reply_wait_s": 0.3,
                                                    "greetings": ["Здравствуйте!"]}}}
    return config


async def debug_app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> tuple[App, Autosup15Module]:
    for user in (TESTER, PLAYER):
        fake.add_chat(user, "private", f"user {user}", members=(ACCOUNT,))
    fake.add_chat(ASDEBUG, "supergroup", "AS debug", members=(ACCOUNT,))
    mod = Autosup15Module()
    app = await started(app_factory(cfg=cfg, modules=[
        RoleManagerModule({TESTER: "support", PLAYER: "user", DEV: "dev"}), PlayersModule(), OrdersModule(), mod]))
    fake.post(ASDEBUG, DEV, f"/grole {str(ASDEBUG)[4:]} asdebug")
    await wait_for(lambda: app.store.current.group_role(ASDEBUG) == "asdebug", timeout=30, what="the role asdebug")
    return app, mod


def to(fake: FakeTelegram, user: int) -> list[str]:
    return [text for _, chat, text, _ in fake.sent if chat == user]


def said(fake: FakeTelegram, user: int, text: str) -> bool:
    return any(text in t for t in to(fake, user))


async def appeals(app: App, tg: int = TESTER) -> list[Any]:
    return list(await app.db.pool.fetch("SELECT * FROM as15_appeals WHERE tg_id = $1 ORDER BY id", tg))


async def test_debug_leads_the_tester_by_the_cards_of_asdebug_and_off_deletes_everything(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app, mod = await debug_app(app_factory, fake, cfg)
    fake.post(ASDEBUG, DEV, receipt(1538001, OTHER), media_type="document", file_name="dbg_check.pdf")
    fake.post(TESTER, TESTER, "депозит не пришёл")  # debug is off and 1.0 works on no account: nothing
    await app.idle()
    assert await appeals(app) == []

    fake.post(TESTER, TESTER, "/asd15")
    await wait_for(lambda: said(fake, TESTER, "Отладка AS 1.5 включена"), timeout=30, what="debug on")
    assert said(fake, TESTER, "из групп asdebug: 1")
    fake.post(TESTER, TESTER, "Здравствуйте, депозит не пришёл")
    fake.post(TESTER, TESTER, "", media_type="pdf", file_name="dbg_check.pdf")
    await wait_for(lambda: said(fake, TESTER, FACT), timeout=30, what="the factage of DOP<30")
    (row,) = await appeals(app)
    assert row["debug"] and (row["case_type"], row["stage"]) == ("DOP<30", "DOP<30-FACT")
    assert '"deposit_id": 1538001' in row["fields"]  # the card of 665 counts as the tester's

    fake.post(TESTER, TESTER, "/asd15 info")
    await wait_for(lambda: said(fake, TESTER, f"Обращение #{row['id']} — debug"), timeout=30, what="the info card")
    info = next(t for t in to(fake, TESTER) if "— debug" in t)
    assert "DOP<30-FACT" in info and "N/A → DOP-GEN → DOP<30" in info and "переходы" in info
    fake.post(TESTER, TESTER, "/asd15 ticket")
    await wait_for(lambda: said(fake, TESTER, f"Тикет DBG-{row['id']}"), timeout=30, what="the ticket card")
    ticket = next(t for t in to(fake, TESTER) if f"Тикет DBG-{row['id']}" in t)
    assert "1538001" in ticket and "консультация" in ticket and "Регламент" in ticket
    assert mod.debug.tickets[int(row["id"])]["Стадия"] == "DOP<30-FACT"  # kept in memory
    assert any("🧪 debug" in t for _, _, t, _ in fake.sent if "[AS1.5]" in t)  # the cards of logs carry the mark

    fake.post(TESTER, TESTER, "/asd15 off")
    await wait_for(lambda: said(fake, TESTER, "Отладка выключена, удалено обращений: 1"), timeout=30, what="off")
    assert await appeals(app) == [] and mod.debug.tickets == {}
    assert await app.db.pool.fetchval("SELECT count(*) FROM as15_debug") == 0


async def test_trace_and_fast_show_every_step_and_shorten_the_timers(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app, _ = await debug_app(app_factory, fake, cfg)
    fake.post(ASDEBUG, DEV, receipt(1538002, OTHER), media_type="document", file_name="fast.pdf")
    for cmd in ("/asd15", "/asd15 trace", "/asd15 fast"):
        fake.post(TESTER, TESTER, cmd)
    await wait_for(lambda: said(fake, TESTER, "fast: вкл"), timeout=30, what="fast on")
    fake.post(TESTER, TESTER, "пополнение")
    fake.post(TESTER, TESTER, "", media_type="pdf", file_name="fast.pdf")
    await wait_for(lambda: said(fake, TESTER, MORE), timeout=40, what="the extra question after 10 s, not 5 min")
    await wait_for(lambda: said(fake, TESTER, "▶ MORE"), timeout=30, what="the trace of the stage MORE")
    trace = "\n".join(t for t in to(fake, TESTER) if t.startswith("🧪 #"))
    for line in ("▶ DOP-FIND", "◆ тип кейса: N/A → DOP-GEN", "💳 заявка 1538002", "▶ DOP<30-FACT", "▶ MORE"):
        assert line in trace, line
    row = (await appeals(app))[-1]
    assert row["debug"]


async def test_a_player_may_not_and_restart_stage_set_manifest(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app, _ = await debug_app(app_factory, fake, cfg)
    fake.post(PLAYER, PLAYER, "/asd15")
    await app.idle()
    assert to(fake, PLAYER) == [] and await app.db.pool.fetchval("SELECT count(*) FROM as15_debug") == 0

    fake.post(TESTER, TESTER, "/asd15")
    fake.post(TESTER, TESTER, "вопрос по бонусу")
    await wait_for(lambda: said(fake, TESTER, "передано оператору"), timeout=30, what="the debug handover")
    (row,) = await appeals(app)
    assert (row["status"], row["case_type"]) == ("operator", "PROMO-GEN")

    fake.post(TESTER, TESTER, "/asd15 restart")
    await wait_for(lambda: said(fake, TESTER, f"обращение #{row['id']} удалено"), timeout=30, what="restart")
    assert await appeals(app) == []

    fake.post(TESTER, TESTER, "/asd15 stage ASK-TOPIC")
    await wait_for(lambda: said(fake, TESTER, "Какой у вас вопрос?"), timeout=30, what="the stage entered")
    fake.post(TESTER, TESTER, "/asd15 set type DOP-GEN")
    await wait_for(lambda: said(fake, TESTER, "case_type = DOP-GEN"), timeout=30, what="the type set")
    (row,) = await appeals(app)
    assert (row["stage"], row["case_type"]) == ("ASK-TOPIC", "DOP-GEN")

    fake.post(TESTER, TESTER, "/asd15 manifest")
    await wait_for(lambda: said(fake, TESTER, "Манифест AS 1.5"), timeout=30, what="the manifest")
    await wait_for(lambda: said(fake, TESTER, "ДЕЙСТВИЯ:"), timeout=30, what="the whole manifest")
    manifest = "\n".join(to(fake, TESTER))
    for word in ("DOP<30", "DOP-GEN", "ПЕРЕХОДЫ", "ТРИГГЕРЫ", "find_deposit", "7 Завершение", "СЛОВАРЬ",
                 "ПУЛЫ ФРАЗ"):
        assert word in manifest, word


async def test_the_account_itself_turns_debug_on_for_the_person_of_the_dialog(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    """/asd15 written by the account of the pool in a dialog: the person of the dialog (any role) is led in debug."""
    app, _ = await debug_app(app_factory, fake, cfg)
    fake.post(ASDEBUG, DEV, receipt(1538003, OTHER), media_type="document", file_name="own.pdf")
    fake.post(PLAYER, ACCOUNT, "/asd15")  # from the account
    await wait_for(lambda: said(fake, PLAYER, "Отладка AS 1.5 включена"), timeout=30, what="debug on by the account")
    assert await app.db.pool.fetchval("SELECT count(*) FROM as15_debug WHERE tg_id = $1", PLAYER) == 1
    fake.post(PLAYER, PLAYER, "депозит")
    fake.post(PLAYER, PLAYER, "", media_type="pdf", file_name="own.pdf")
    await wait_for(lambda: said(fake, PLAYER, FACT), timeout=30, what="the factage in debug")
    (row,) = await appeals(app, PLAYER)
    assert row["debug"] and row["case_type"] == "DOP<30"
