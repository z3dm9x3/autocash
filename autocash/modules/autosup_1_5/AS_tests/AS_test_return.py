"""AS 1.5 (D-AS-31): the return to an order within 24 h (RETURN-ASK), the flag «appeal» of the order (TS, D-TS-16),
the watching of DOP<30, a failed stage tried again, a hanging appeal moved on. Fake Telegram, real PostgreSQL."""

from __future__ import annotations

from typing import Any

import pytest

from autocash.core.app import App
from autocash.modules.autosup_1_5 import AS_engine
from autocash.modules.autosup_1_5.AS_module import Autosup15Module
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from autocash.modules.ticket_system import TS_flags
from autocash.modules.ticket_system.TS_module import TicketSystemModule
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for

PLAYER = 9612
FACT = "Стандартное время обработки от 1 до 30 минут"
MORE = "Могу ещё чем-нибудь помочь?"
RECEIPT = "Пришлите чек об оплате в формате PDF"
ASK_BACK = "Подскажите, обращаетесь по заявке"


@pytest.fixture
def cfg(config: dict[str, Any]) -> dict[str, Any]:
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {}, "ticket_system": {},
                         "autosup_1_5": {"config": {"accounts": [ACCOUNT], "open_wait_s": 0.3, "reply_wait_s": 0.3,
                                                    "greetings": ["Здравствуйте!"]}}}
    return config


async def as15_app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> tuple[App, Autosup15Module]:
    fake.add_chat(PLAYER, "private", f"user {PLAYER}", members=(ACCOUNT,))
    mod = Autosup15Module()
    app = await started(app_factory(cfg=cfg, modules=[RoleManagerModule({PLAYER: "user"}), PlayersModule(),
                                                      OrdersModule(), TicketSystemModule(), mod]))
    await app.switches.set("as15", True, None)  # /as15 on: off by default (D-AS-54)
    return app, mod


async def stages(app: App, mod: Autosup15Module, **timers: tuple[float | None, float | None]) -> None:
    for code, (wait_s, timeout_s) in timers.items():
        await app.db.pool.execute("UPDATE as15_stages SET wait_s = $2, timeout_s = $3 WHERE code = $1",
                                  code.replace("_", "-"), wait_s, timeout_s)
    await mod.reload()


async def deposit(app: App, dep: int, *, minutes: float, file: str) -> None:
    await app.db.pool.execute(
        "INSERT INTO orders_deposits (deposit_id, tg_id, mel_id, amount, status, created_at, receipt_at, receipt_file) "
        "VALUES ($1, $2, '5550001234', 1000, 'receipt', now() - make_interval(mins => $3::int + 5), "
        "now() - make_interval(mins => $3::int), $4)", dep, PLAYER, int(minutes), file)


def to(fake: FakeTelegram) -> list[str]:
    return [text for _, chat, text, _ in fake.sent if chat == PLAYER]


def said(fake: FakeTelegram, text: str) -> bool:
    return any(text in t for t in to(fake))


def count(fake: FakeTelegram, text: str) -> int:
    return sum(text in t for t in to(fake))


async def appeals(app: App) -> list[Any]:
    return list(await app.db.pool.fetch("SELECT * FROM as15_appeals WHERE tg_id = $1 ORDER BY id", PLAYER))


async def flag(app: App, dep: int) -> str | None:
    value: str | None = await app.db.pool.fetchval("SELECT appeal_flag FROM orders_deposits WHERE deposit_id = $1",
                                                   dep)
    return value


async def closed_by_silence(app: App, mod: Autosup15Module, fake: FakeTelegram, dep: int) -> None:
    """DOP<30 found, the factage, the extra question, then the silence of the player closes the appeal."""
    await stages(app, mod, **{"DOP<30-FACT": (0.3, None), "MORE": (None, 0.8)})
    await deposit(app, dep, minutes=3, file=f"{dep}.pdf")
    fake.post(PLAYER, PLAYER, "депозит не пришёл")
    fake.post(PLAYER, PLAYER, "", media_type="pdf", file_name=f"{dep}.pdf")
    await wait_for(lambda: said(fake, FACT), timeout=30, what="the factage")
    assert await flag(app, dep) == "auto"  # the order is the target of an appeal of Autosup
    await wait_for(lambda: _closed(app), timeout=30, what="closed by the silence")
    await wait_for(lambda: _flag_is(app, dep, "solved"), timeout=10, what="the flag solved")


async def _flag_is(app: App, dep: int, value: str) -> bool:
    return await flag(app, dep) == value


async def _closed(app: App) -> bool:
    rows = await appeals(app)
    return bool(rows) and rows[-1]["status"] == "closed"


async def test_return_yes_goes_on_with_the_old_order(app_factory: AppFactory, fake: FakeTelegram,
                                                     cfg: dict[str, Any]) -> None:
    app, mod = await as15_app(app_factory, fake, cfg)
    await closed_by_silence(app, mod, fake, 1538100)
    fake.post(PLAYER, PLAYER, "так и не пришло")
    await wait_for(lambda: said(fake, f"{ASK_BACK} 1538100?"), timeout=30, what="«по заявке 1538100?»")
    assert (await appeals(app))[-1]["stage"] == "RETURN-ASK"
    fake.post(PLAYER, PLAYER, "Да, по ней")
    await wait_for(lambda: count(fake, FACT) == 2, timeout=30, what="the order checked again")
    second = (await appeals(app))[-1]
    assert (second["category"], second["case_type"], second["stage"]) == ("DOP", "DOP<30", "DOP<30-FACT")
    assert '"deposit_id": 1538100' in second["fields"]
    assert await flag(app, 1538100) == "auto"


async def test_return_no_sorts_by_every_message(app_factory: AppFactory, fake: FakeTelegram,
                                                cfg: dict[str, Any]) -> None:
    app, mod = await as15_app(app_factory, fake, cfg)
    await closed_by_silence(app, mod, fake, 1538200)
    fake.post(PLAYER, PLAYER, "вопрос по депозиту")
    await wait_for(lambda: said(fake, ASK_BACK), timeout=30, what="the question about the old order")
    fake.post(PLAYER, PLAYER, "нет")
    await wait_for(lambda: said(fake, RECEIPT), timeout=30, what="the usual flow DOP-GEN")
    row = (await appeals(app))[-1]
    assert (row["category"], row["case_type"], row["stage"]) == ("DOP", "DOP-GEN", "DOP-ASK-RECEIPT")
    assert "deposit_id" not in row["fields"]


async def test_no_return_question_after_a_solved_appeal(app_factory: AppFactory, fake: FakeTelegram,
                                                        cfg: dict[str, Any]) -> None:
    app, _ = await as15_app(app_factory, fake, cfg)
    await deposit(app, 1538300, minutes=3, file="x.pdf")
    fake.post(PLAYER, PLAYER, "депозит не пришёл")
    fake.post(PLAYER, PLAYER, "", media_type="pdf", file_name="x.pdf")
    await wait_for(lambda: said(fake, FACT), timeout=30, what="the factage")
    fake.post(PLAYER, PLAYER, "спасибо")
    await wait_for(lambda: _closed(app), timeout=30, what="closed with thanks")
    fake.post(PLAYER, PLAYER, "Здравствуйте")
    await wait_for(lambda: _stage_of_last(app, "ASK-TOPIC"), timeout=30, what="an ordinary appeal")
    assert not said(fake, ASK_BACK)


async def _stage_of_last(app: App, stage: str) -> bool:
    rows = await appeals(app)
    return len(rows) == 2 and rows[-1]["stage"] == stage


async def test_dop30_is_watched_and_turns_into_dop30plus(app_factory: AppFactory, fake: FakeTelegram,
                                                         cfg: dict[str, Any]) -> None:
    app, _ = await as15_app(app_factory, fake, cfg)
    await deposit(app, 1538400, minutes=3, file="w.pdf")
    fake.post(PLAYER, PLAYER, "депозит не пришёл")
    fake.post(PLAYER, PLAYER, "", media_type="pdf", file_name="w.pdf")
    await wait_for(lambda: said(fake, FACT), timeout=30, what="the factage")
    row = (await appeals(app))[-1]
    assert '"watch_at"' in row["fields"]
    await app.db.pool.execute("UPDATE as15_appeals SET fields = fields || '{\"watch_at\": \"2000-01-01T00:00:00Z\"}' "
                              "WHERE id = $1", row["id"])
    await wait_for(lambda: _stage(app, "DOP>30-HOLD"), timeout=30, what="DOP>30")
    after = (await appeals(app))[-1]
    assert (after["id"], after["case_type"]) == (row["id"], "DOP>30")  # the same appeal goes on
    note = await app.db.pool.fetchval("SELECT note FROM as15_journal WHERE appeal_id = $1 AND field = 'stage' "
                                      "AND after = 'DOP>30-START'", row["id"])
    assert "регламент 30 мин" in note


async def _stage(app: App, stage: str) -> bool:
    rows = await appeals(app)
    return bool(rows) and rows[-1]["stage"] == stage


async def _status(app: App, status: str) -> bool:
    rows = await appeals(app)
    return bool(rows) and rows[-1]["status"] == status


async def test_a_failed_stage_is_tried_again(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any],
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(AS_engine, "RETRY_S", 0.3)
    real = AS_engine.ACTIONS["find_deposit"]
    calls = {"n": 0}

    async def flaky(e: Any, row: Any, stage: Any) -> str | None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("the PDF is not downloaded")
        return await real(e, row, stage)

    monkeypatch.setitem(AS_engine.ACTIONS, "find_deposit", flaky)
    app, _ = await as15_app(app_factory, fake, cfg)
    await deposit(app, 1538500, minutes=3, file="f.pdf")
    fake.post(PLAYER, PLAYER, "депозит не пришёл")
    fake.post(PLAYER, PLAYER, "", media_type="pdf", file_name="f.pdf")
    await wait_for(lambda: said(fake, FACT), timeout=30, what="the factage after the retry")
    assert calls["n"] == 2


async def test_a_stage_failing_three_times_goes_to_the_operator(app_factory: AppFactory, fake: FakeTelegram,
                                                                cfg: dict[str, Any],
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(AS_engine, "RETRY_S", 0.2)

    async def broken(e: Any, row: Any, stage: Any) -> str | None:
        raise RuntimeError("broken")

    monkeypatch.setitem(AS_engine.ACTIONS, "find_deposit", broken)
    app, _ = await as15_app(app_factory, fake, cfg)
    fake.post(PLAYER, PLAYER, "депозит не пришёл")
    await wait_for(lambda: _status(app, "operator"), timeout=30, what="handed to the operator")
    assert (await appeals(app))[-1]["stage"] == "HANDOVER"


async def test_a_hanging_appeal_goes_on(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any],
                                        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(AS_engine, "STUCK_S", 0.5)
    app, mod = await as15_app(app_factory, fake, cfg)
    await deposit(app, 1538600, minutes=3, file="h.pdf")
    appeal_id = await mod.engine.open(PLAYER, ACCOUNT, "DOP-FIND")
    await app.db.pool.execute("INSERT INTO as15_messages (appeal_id, msg_id, msg_date, media_type, file_name) "
                              "VALUES ($1, 1, now(), 'pdf', 'h.pdf')", appeal_id)
    await app.db.pool.execute("UPDATE as15_appeals SET category = 'DOP', case_type = 'DOP-GEN', "
                              "updated_at = now() - interval '1 hour' WHERE id = $1", appeal_id)
    await wait_for(lambda: said(fake, FACT), timeout=30, what="the hanging stage entered again")


async def test_the_flag_of_an_order(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    """auto is above manual; auto goes off with its appeal; manual only with the 👀; then solved."""
    app, _ = await as15_app(app_factory, fake, cfg)
    pool = app.db.pool
    await deposit(app, 1538700, minutes=3, file="z.pdf")
    key = TS_flags.deposit_key(1538700)
    assert await flag(app, 1538700) is None
    assert await TS_flags.mark(pool, key, TS_flags.MANUAL, "eyes", on=True) == "manual"
    assert await TS_flags.mark(pool, key, TS_flags.AUTO, "as15:1", on=True) == "auto"
    assert await TS_flags.mark(pool, key, TS_flags.AUTO, "as15:1", on=False) == "manual"  # the 👀 is still there
    assert await TS_flags.mark(pool, key, TS_flags.MANUAL, "eyes", on=False) == "solved"
    assert await TS_flags.mark(pool, key, TS_flags.MANUAL, "eyes", on=True) == "manual"  # solved -> an appeal again
    assert await flag(app, 1538700) == "manual"
