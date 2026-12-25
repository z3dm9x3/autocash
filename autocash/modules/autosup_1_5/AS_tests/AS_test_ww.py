"""AS 1.5: the withdrawal cases (D-AS-35) - HOW2WW, the search by the code, WW<48, WW>48 (the hold, the pushes to
the WW card, paid -> «Успешно зачислено»), an unknown code -> the operator. Fake Telegram, real PostgreSQL."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from autocash.core.app import App
from autocash.modules.autosup_1_5.AS_module import Autosup15Module
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from autocash.modules.ticket_system.TS_module import TicketSystemModule
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for

PLAYER = 9652
WWG = -1001000009652  # the WW group of the kassa
CARD = 701
HOW = "В боте @mbkassa_rucash_bot нажмите кнопку «Вывести»"
CODE_Q = "Пришлите ваш четырехзначный код вывода"
WAIT = "Время ожидания зачисления - до 48 часов"
HOLD = "Информацию в кассу уже передали"
PAID = "Успешно зачислено вам на карту, проверьте"
MORE = "Могу ещё чем-нибудь помочь?"


@pytest.fixture
def cfg(config: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    acc = tmp_path / f"acc_{ACCOUNT} test"
    acc.mkdir()
    (acc / "account.yaml").write_text('work_hours: "00:00-24:00"\n', encoding="utf-8")
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {}, "ticket_system": {},
                         "autosup_1_5": {"config": {"accounts": [ACCOUNT], "open_wait_s": 0.3, "reply_wait_s": 0.3,
                                                    "greetings": ["Здравствуйте!"], "accounts_dir": str(tmp_path)}}}
    return config


async def as15_app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> tuple[App, Autosup15Module]:
    fake.add_chat(PLAYER, "private", f"user {PLAYER}", members=(ACCOUNT,))
    fake.add_chat(WWG, "supergroup", "WW kassa", members=(ACCOUNT,))
    mod = Autosup15Module()
    app = await started(app_factory(cfg=cfg, modules=[RoleManagerModule({PLAYER: "user"}), PlayersModule(),
                                                      OrdersModule(), TicketSystemModule(), mod]))
    await app.switches.set("as15", True, None)  # /as15 on: off by default (D-AS-54)
    return app, mod


async def withdrawal(app: App, code: str, *, hours_from_ok: float, result: str = "success") -> None:
    await app.db.pool.execute(
        "INSERT INTO orders_withdrawals (chat_id, msg_id, tg_id, mel_id, code, amount, result, message_date, "
        "edit_date, fields, source) VALUES ($1, $2, $3, '5550009652', $4, 5000, $5, "
        "now() - make_interval(hours => $6::int + 1), now() - make_interval(hours => $6::int), '{}', 'live')",
        WWG, CARD, PLAYER, code, result, int(hours_from_ok))


def to(fake: FakeTelegram, chat: int = PLAYER) -> list[str]:
    return [text for _, c, text, _ in fake.sent if c == chat]


def said(fake: FakeTelegram, text: str, chat: int = PLAYER) -> bool:
    return any(text in t for t in to(fake, chat))


async def last(app: App) -> Any:
    return await app.db.pool.fetchrow("SELECT * FROM as15_appeals WHERE tg_id = $1 ORDER BY id DESC LIMIT 1", PLAYER)


async def stage_is(app: App, stage: str) -> bool:
    row = await last(app)
    return row is not None and row["stage"] == stage


async def test_how2ww_gives_the_instruction(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app, _ = await as15_app(app_factory, fake, cfg)
    fake.post(PLAYER, PLAYER, "Здравствуйте, а как теперь вывести выигрыш?")
    await wait_for(lambda: said(fake, MORE), timeout=30, what="the extra question after the instruction")
    assert said(fake, HOW) and not said(fake, CODE_Q)
    row = await last(app)
    assert (row["category"], row["case_type"]) == ("WW", "HOW2WW")


async def test_ww_less_than_48_offers_the_withdrawal_and_gives_the_term(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    """D-AS-42: no code in the message - «Обращаетесь по выводу …?» of his newest withdrawal; «да» - WW<48."""
    app, _ = await as15_app(app_factory, fake, cfg)
    await withdrawal(app, "bUYf", hours_from_ok=5)
    fake.post(PLAYER, PLAYER, "где мой вывод?")
    await wait_for(lambda: said(fake, "Обращаетесь по выводу bUYf"), timeout=30, what="the withdrawal offered")
    assert not said(fake, CODE_Q)
    fake.post(PLAYER, PLAYER, "да")
    await wait_for(lambda: said(fake, WAIT), timeout=30, what="the term of 48 h")
    row = await last(app)
    assert (row["case_type"], row["stage"]) == ("WW<48", "WW<48-FACT")
    assert '"watch_at"' in row["fields"] and '"ww_code": "bUYf"' in row["fields"]
    flag = await app.db.pool.fetchval("SELECT appeal_flag FROM orders_withdrawals WHERE chat_id = $1 AND msg_id = $2",
                                      WWG, CARD)
    assert flag == "auto"


async def test_ww_with_no_ok_yet_is_less_than_48(app_factory: AppFactory, fake: FakeTelegram,
                                                 cfg: dict[str, Any]) -> None:
    """D-AS-42 (appeal #191): a withdrawal with no ✅ yet - WW<48, the term, not the operator."""
    app, _ = await as15_app(app_factory, fake, cfg)
    await withdrawal(app, "4yDw", hours_from_ok=1, result="none")
    fake.post(PLAYER, PLAYER, "Не пришел вывод 4yDw")
    await wait_for(lambda: said(fake, WAIT), timeout=30, what="the term of 48 h")
    row = await last(app)
    assert (row["case_type"], row["stage"], row["status"]) == ("WW<48", "WW<48-FACT", "open")


async def test_ww_more_than_48_holds_pushes_and_ends_when_paid(app_factory: AppFactory, fake: FakeTelegram,
                                                               cfg: dict[str, Any]) -> None:
    app, mod = await as15_app(app_factory, fake, cfg)
    await app.db.pool.execute("UPDATE as15_stages SET params = params || '{\"gaps_min\": [0.01]}' "
                              "WHERE code = 'WW>48-HOLD'")
    await mod.reload()
    await withdrawal(app, "2zRw", hours_from_ok=56)
    fake.post(PLAYER, PLAYER, "2zRw что с этим выводом? прошло 56 часов")
    await wait_for(lambda: said(fake, HOLD), timeout=30, what="the hold of WW>48")
    await wait_for(lambda: said(fake, "Проверьте заявку 2zRw", WWG), timeout=30, what="push 1 to the WW card")
    await wait_for(lambda: stage_is(app, "WW>48-HOLD"), timeout=30, what="the hold")
    fake.post(PLAYER, PLAYER, "ну что?")
    await wait_for(lambda: said(fake, "Были ли выплаты по заявке 2zRw?", WWG), timeout=30, what="push 2")
    await app.db.pool.execute("INSERT INTO orders_paid (chat_id, msg_id, amount, paid) VALUES ($1, $2, 5000, 5000)",
                              WWG, CARD)
    await wait_for(lambda: said(fake, PAID), timeout=30, what="«Успешно зачислено»")
    await wait_for(lambda: said(fake, MORE), timeout=30, what="the extra question")


async def test_an_unknown_code_goes_to_the_operator(app_factory: AppFactory, fake: FakeTelegram,
                                                    cfg: dict[str, Any]) -> None:
    app, _ = await as15_app(app_factory, fake, cfg)
    fake.post(PLAYER, PLAYER, "вывод Zq9x не пришёл")
    await wait_for(lambda: _status(app, "operator"), timeout=30, what="the operator")
    assert (await last(app))["case_type"] == "WW-GEN"


async def _status(app: App, status: str) -> bool:
    row = await last(app)
    return row is not None and row["status"] == status
