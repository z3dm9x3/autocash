"""AS 1.5: the case DOP>30 (D-AS-32) - the start (the player and push 1 to the kassa), the hold РО (phrases of the
pool after the pauses, never twice, one more push each), ✅ -> «успешно зачислен» in the working hours and the extra
question, DOP<30 turning into DOP>30 at the end of its 30 min. Fake Telegram, real PostgreSQL."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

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

PLAYER = 9622
KASSA = -1009622001  # the DOP group of the kassa with the receipt card
CARD = 501
START = "Направляю вашу заявку на ускорение, ожидайте зачисления"
DONE = "Ваш депозит успешно зачислен, спасибо за ожидание"
FACT = "Стандартное время обработки от 1 до 30 минут"
MORE = "Могу ещё чем-нибудь помочь?"
MSK = ZoneInfo("Europe/Moscow")


def hours(folder: Path, work: str) -> str:
    acc = folder / f"acc_{ACCOUNT} test"
    acc.mkdir(parents=True, exist_ok=True)
    (acc / "account.yaml").write_text(f'work_hours: "{work}"\n', encoding="utf-8")
    return str(folder)


@pytest.fixture
def cfg(config: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {}, "ticket_system": {},
                         "autosup_1_5": {"config": {"accounts": [ACCOUNT], "open_wait_s": 0.3, "reply_wait_s": 0.3,
                                                    "greetings": ["Здравствуйте!"],
                                                    "accounts_dir": hours(tmp_path, "00:00-24:00")}}}
    return config


async def as15_app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> tuple[App, Autosup15Module]:
    fake.add_chat(PLAYER, "private", f"user {PLAYER}", members=(ACCOUNT,))
    fake.add_chat(KASSA, "supergroup", "DOP kassa", members=(ACCOUNT,))
    mod = Autosup15Module()
    app = await started(app_factory(cfg=cfg, modules=[RoleManagerModule({PLAYER: "user"}), PlayersModule(),
                                                      OrdersModule(), TicketSystemModule(), mod]))
    await app.switches.set("as15", True, None)  # /as15 on: off by default (D-AS-54)
    return app, mod


async def deposit(app: App, dep: int, *, minutes: float, file: str) -> None:
    """A deposit of PLAYER with its receipt card in KASSA, the receipt `minutes` ago."""
    await app.db.pool.execute(
        "INSERT INTO orders_deposits (deposit_id, tg_id, mel_id, amount, status, created_at, receipt_at, receipt_file) "
        "VALUES ($1, $2, '5550009622', 1000, 'receipt', now() - make_interval(mins => $3::int + 5), "
        "now() - make_interval(mins => $3::int), $4)", dep, PLAYER, int(minutes), file)
    await app.db.pool.execute(
        "INSERT INTO orders_deposit_messages (chat_id, msg_id, deposit_id, kind, message_date, fields, source) "
        "VALUES ($1, $2, $3, 'receipt', now() - make_interval(mins => $4::int), '{}', 'live')",
        KASSA, CARD, dep, int(minutes))


async def credited(app: App, dep: int) -> None:
    await app.db.pool.execute("UPDATE orders_deposits SET status = 'success', final_at = now() WHERE deposit_id = $1",
                              dep)


async def gaps(app: App, mod: Autosup15Module, seconds: float) -> None:
    await app.db.pool.execute(
        "UPDATE as15_stages SET params = params || jsonb_build_object('gaps_min', jsonb_build_array($1::float8, "
        "$1::float8, $1::float8)) WHERE code = 'DOP>30-HOLD'", seconds / 60)
    await mod.reload()


def to(fake: FakeTelegram, chat: int = PLAYER) -> list[str]:
    return [text for _, c, text, _ in fake.sent if c == chat]


def said(fake: FakeTelegram, text: str, chat: int = PLAYER) -> bool:
    return any(text in t for t in to(fake, chat))


async def last(app: App) -> Any:
    return await app.db.pool.fetchrow("SELECT * FROM as15_appeals WHERE tg_id = $1 ORDER BY id DESC LIMIT 1", PLAYER)


async def stage_is(app: App, stage: str) -> bool:
    row = await last(app)
    return row is not None and row["stage"] == stage


async def into_hold(app: App, fake: FakeTelegram, dep: int) -> None:
    await deposit(app, dep, minutes=45, file=f"{dep}.pdf")
    fake.post(PLAYER, PLAYER, "депозит не пришёл")
    fake.post(PLAYER, PLAYER, "", media_type="pdf", file_name=f"{dep}.pdf")
    await wait_for(lambda: said(fake, START), timeout=30, what="«на ускорение»")
    await wait_for(lambda: stage_is(app, "DOP>30-HOLD"), timeout=30, what="the hold")


async def test_dop30plus_start_pushes_the_kassa_and_holds(app_factory: AppFactory, fake: FakeTelegram,
                                                          cfg: dict[str, Any]) -> None:
    app, _ = await as15_app(app_factory, fake, cfg)
    await into_hold(app, fake, 1539100)
    row = await last(app)
    assert (row["category"], row["case_type"], row["status"]) == ("DOP", "DOP>30", "open")
    await wait_for(lambda: said(fake, "Проверьте заявку 1539100", KASSA), timeout=30, what="push 1")
    assert "5550009622" in to(fake, KASSA)[0]
    assert await app.db.pool.fetchval("SELECT appeal_flag FROM orders_deposits WHERE deposit_id = 1539100") == "auto"


async def test_the_hold_answers_with_the_pool_and_pushes_again(app_factory: AppFactory, fake: FakeTelegram,
                                                               cfg: dict[str, Any]) -> None:
    app, mod = await as15_app(app_factory, fake, cfg)
    await gaps(app, mod, 0.5)
    await into_hold(app, fake, 1539200)
    pool = set(mod.directory.phrases["RO"])
    for n in (1, 2, 3):
        fake.post(PLAYER, PLAYER, "ну что там?")
        fake.post(PLAYER, PLAYER, "алло")  # two messages before the phrase is due: one phrase
        await wait_for(lambda n=n: len([t for t in to(fake) if t.split("\n")[-1] in pool]) == n, timeout=30,
                       what=f"hold phrase {n}")
        await wait_for(lambda n=n: len(to(fake, KASSA)) == n + 1, timeout=30, what=f"push {n + 1}")
    phrases = [t.split("\n")[-1] for t in to(fake) if t.split("\n")[-1] in pool]
    assert len(set(phrases)) == 3  # never twice in one appeal
    pushes = to(fake, KASSA)
    assert "Проверьте заявку 1539200" in pushes[0]
    assert "Нужно что-то запросить у игрока?" in pushes[1]
    assert "Игрок повторно обращается по заявке 1539200, проверьте" in pushes[2]
    assert "Игрок повторно обращается по заявке 1539200, проверьте" in pushes[3]
    assert (await last(app))["stage"] == "DOP>30-HOLD"

    await credited(app, 1539200)
    await wait_for(lambda: said(fake, DONE), timeout=30, what="«успешно зачислен»")
    await wait_for(lambda: said(fake, MORE), timeout=30, what="the extra question")


async def test_credited_out_of_hours_waits_for_the_morning(app_factory: AppFactory, fake: FakeTelegram,
                                                           cfg: dict[str, Any], tmp_path: Path) -> None:
    h = datetime.now(UTC).astimezone(MSK).hour
    start, end = (h + 2) % 24, (h + 3) % 24
    if end <= start:
        start, end = (h + 2) % 24, 23 if (h + 2) % 24 < 23 else 24
    cfg["modules"]["autosup_1_5"]["config"]["accounts_dir"] = hours(tmp_path / "night",
                                                                    f"{start:02d}:00-{end:02d}:00")
    app, _ = await as15_app(app_factory, fake, cfg)
    await into_hold(app, fake, 1539300)
    await credited(app, 1539300)
    await wait_for(lambda: _deferred(app), timeout=30, what="the final stage deferred to the working hours")
    row = await last(app)
    assert row["stage"] == "DOP>30-DONE" and row["timer_at"] > datetime.now(UTC)
    assert not said(fake, DONE)


async def test_dop30_turns_into_dop30plus(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app, _ = await as15_app(app_factory, fake, cfg)
    await deposit(app, 1539400, minutes=3, file="t.pdf")
    fake.post(PLAYER, PLAYER, "депозит не пришёл")
    fake.post(PLAYER, PLAYER, "", media_type="pdf", file_name="t.pdf")
    await wait_for(lambda: said(fake, FACT), timeout=30, what="the factage of DOP<30")
    fake.post(PLAYER, PLAYER, "жду")  # «жду» ends the question: the appeal closes, the order is still watched
    await wait_for(lambda: _closed(app), timeout=30, what="closed")
    first = await last(app)
    await app.db.pool.execute("UPDATE as15_appeals SET fields = fields || '{\"watch_at\": \"2000-01-01T00:00:00Z\"}' "
                              "WHERE id = $1", first["id"])
    await wait_for(lambda: said(fake, START), timeout=30, what="DOP>30 after the 30 min")
    # START is said first
    await wait_for(lambda: _stage(app, "DOP>30-HOLD"), timeout=15, what="the hold after the start")
    row = await last(app)
    assert row["id"] != first["id"] and (row["case_type"], row["stage"]) == ("DOP>30", "DOP>30-HOLD")
    assert '"deposit_id": 1539400' in row["fields"]


async def _stage(app: App, stage: str) -> bool:
    row = await last(app)
    return row is not None and row["stage"] == stage


async def _closed(app: App) -> bool:
    row = await last(app)
    return row is not None and row["status"] == "closed"


async def _deferred(app: App) -> bool:
    row = await last(app)
    return row is not None and row["stage"] == "DOP>30-DONE" and row["timer_at"] is not None


async def test_a_restricted_account_hands_over_and_the_appeal_is_not_closed_as_ignored(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    """D-AS-51: nothing is queued on a PEER_FLOOD account; the appeal stays with the operator until he answers."""
    cfg["modules"]["autosup_1_5"]["config"]["operator_idle_hours"] = 0.0
    app, _ = await as15_app(app_factory, fake, cfg)
    app.pool.set_restricted(ACCOUNT, True, "PEER_FLOOD")
    fake.post(PLAYER, PLAYER, "депозит не пришёл")
    await wait_for(lambda: _status(app, "operator"), timeout=30, what="handed to the operator")
    assert '"stale": true' in (await last(app))["fields"]
    assert await app.db.pool.fetchval("SELECT count(*) FROM outbound_tasks WHERE chat_id = $1 AND action = 'send'",
                                      PLAYER) == 0
    await asyncio.sleep(3)  # the ticks of the module: idle, but not the player's silence
    assert (await last(app))["status"] == "operator"
    fake.post(PLAYER, ACCOUNT, "Здравствуйте, сейчас проверю")  # the operator answers
    await wait_for(lambda: _closed(app), timeout=30, what="closed by the silence of the player")


async def test_answers_of_the_night_are_spread_over_the_morning(app_factory: AppFactory, fake: FakeTelegram,
                                                                cfg: dict[str, Any], tmp_path: Path) -> None:
    _, mod = await as15_app(app_factory, fake, cfg)
    opens = datetime.now(UTC) + timedelta(hours=2)
    mod.opens_at = lambda account_id, at: opens  # type: ignore[method-assign]
    ids = []
    for player in (PLAYER, PLAYER + 1, PLAYER + 2):
        ids.append(int(await mod.engine.open(player, ACCOUNT, "GREET", debug=False)))
        await mod.engine.enter(ids[-1], "DOP>30-DONE")
    due = [(await mod.engine.appeal(i))["timer_at"] for i in ids]
    assert [round((d - opens).total_seconds()) for d in due] == [0, 90, 180]


async def _status(app: App, status: str) -> bool:
    row = await last(app)
    return row is not None and row["status"] == status
