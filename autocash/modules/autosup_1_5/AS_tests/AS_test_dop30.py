"""AS 1.5: the case DOP<30 by the manifest (AS_manifest.md, D-AS-28) on the fake Telegram and a real PostgreSQL.

The appeal: category N/A -> DOP, case type N/A -> DOP-GEN -> DOP<30; the stages GREET -> DOP-FIND -> DOP-STATUS ->
DOP<30-FACT -> MORE -> BYE (or the close by the silence).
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

PLAYER = 9602
STRANGER = 9603  # writes to an account Autosup 1.5 does not work on (not in `accounts`)
FACT = "Стандартное время обработки от 1 до 30 минут"
MORE = "Могу ещё чем-нибудь помочь?"
TOPIC = "Какой у вас вопрос?"
RECEIPT = "Пришлите чек об оплате в формате PDF"
FAREWELLS = ("Всегда рад помочь", "Если будут вопросы — обращайтесь, всегда рад помочь",
             "Обращайтесь при необходимости, на связи")


@pytest.fixture
def cfg(config: dict[str, Any]) -> dict[str, Any]:
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {},
                         "autosup_1_5": {"config": {"accounts": [ACCOUNT], "open_wait_s": 0.3, "reply_wait_s": 0.3,
                                                    "greetings": ["Здравствуйте!"]}}}
    return config


async def as15_app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> tuple[App, Autosup15Module]:
    for user in (PLAYER, STRANGER):
        fake.add_chat(user, "private", f"user {user}", members=(ACCOUNT,))
    mod = Autosup15Module()
    app = await started(app_factory(cfg=cfg, modules=[RoleManagerModule({PLAYER: "user"}), PlayersModule(),
                                                      OrdersModule(), mod]))
    await app.switches.set("as15", True, None)  # /as15 on: off by default (D-AS-54)
    return app, mod


async def fast(app: App, mod: Autosup15Module, **stages: tuple[float | None, float | None]) -> None:
    """The waiting of stages for tests: code -> (wait_s, timeout_s)."""
    for code, (wait_s, timeout_s) in stages.items():
        await app.db.pool.execute("UPDATE as15_stages SET wait_s = $2, timeout_s = $3 WHERE code = $1",
                                  code.replace("_", "-").replace("DOP-30", "DOP<30"), wait_s, timeout_s)
    await mod.reload()


async def deposit(app: App, dep: int, *, minutes: float, status: str = "receipt", file: str | None = None) -> None:
    """A deposit of PLAYER in orders: its receipt came `minutes` ago."""
    await app.db.pool.execute(
        "INSERT INTO orders_deposits (deposit_id, tg_id, mel_id, amount, status, created_at, receipt_at, receipt_file) "
        "VALUES ($1, $2, '5550001234', 1000, $3, now() - make_interval(mins => $4::int + 5), "
        "now() - make_interval(mins => $4::int), $5)", dep, PLAYER, status, int(minutes), file)


def to(fake: FakeTelegram, user: int) -> list[str]:
    return [text for _, chat, text, _ in fake.sent if chat == user]


def said(fake: FakeTelegram, user: int, text: str) -> bool:
    return any(text in t for t in to(fake, user))


async def appeals(app: App) -> list[Any]:
    return list(await app.db.pool.fetch("SELECT * FROM as15_appeals WHERE tg_id = $1 ORDER BY id", PLAYER))


async def last(app: App) -> Any:
    rows = await appeals(app)
    return rows[-1] if rows else None


async def is_(app: App, **want: Any) -> bool:
    row = await last(app)
    return row is not None and all(row[k] == v for k, v in want.items())


async def test_dop30_from_the_first_message_to_the_farewell(app_factory: AppFactory, fake: FakeTelegram,
                                                            cfg: dict[str, Any]) -> None:
    app, _ = await as15_app(app_factory, fake, cfg)
    await deposit(app, 1537100, minutes=5, file="check_1.pdf")
    fake.post(PLAYER, PLAYER, "Здравствуйте, депозит не пришёл")
    fake.post(PLAYER, PLAYER, "", media_type="pdf", file_name="check_1.pdf")
    await wait_for(lambda: said(fake, PLAYER, FACT), timeout=30, what="the factage of DOP<30")
    assert to(fake, PLAYER)[0].startswith("Здравствуйте!\n")  # the first message of the day greets
    row = await last(app)
    assert (row["category"], row["case_type"], row["stage"], row["status"]) == ("DOP", "DOP<30", "DOP<30-FACT", "open")
    assert '"deposit_id": 1537100' in row["fields"] and '"found_by": "file_name"' in row["fields"]
    types = [r["after"] for r in await app.db.pool.fetch(
        "SELECT after FROM as15_journal WHERE appeal_id = $1 AND field = 'case_type' ORDER BY id", row["id"])]
    assert types == ["DOP-GEN", "DOP<30"]  # N/A -> the general type -> the exact one

    fake.post(PLAYER, PLAYER, "Спасибо!")
    await wait_for(lambda: is_(app, status="closed"), timeout=30, what="the appeal closed")
    assert any(t.endswith(FAREWELLS) for t in to(fake, PLAYER))
    assert (await last(app))["close_reason"] == "done"


async def test_no_receipt_asks_it_then_the_timer_asks_more_and_the_silence_closes(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app, mod = await as15_app(app_factory, fake, cfg)
    await fast(app, mod, **{"DOP<30-FACT": (0.5, None), "MORE": (None, 1.0)})
    await deposit(app, 1537200, minutes=3, file="receipt.pdf")
    fake.post(PLAYER, PLAYER, "пополнение не дошло")
    await wait_for(lambda: said(fake, PLAYER, RECEIPT), timeout=30, what="the receipt asked")
    assert await is_(app, stage="DOP-ASK-RECEIPT", case_type="DOP-GEN")
    fake.post(PLAYER, PLAYER, "", media_type="pdf", file_name="receipt.pdf")
    await wait_for(lambda: said(fake, PLAYER, FACT), timeout=30, what="the factage")
    await wait_for(lambda: said(fake, PLAYER, MORE), timeout=30, what="the extra question after the timer")
    await wait_for(lambda: is_(app, status="closed", close_reason="done"), timeout=30, what="closed by the silence")
    assert not any(t.endswith(FAREWELLS) for t in to(fake, PLAYER))  # the silence: no farewell


async def test_no_topic_asks_the_question_and_a_late_deposit_is_dop30plus(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app, _ = await as15_app(app_factory, fake, cfg)
    await deposit(app, 1537300, minutes=45, file="late.pdf")
    fake.post(PLAYER, PLAYER, "Здравствуйте")
    await wait_for(lambda: said(fake, PLAYER, TOPIC), timeout=30, what="«Какой у вас вопрос?»")
    assert await is_(app, category="N/A", case_type="N/A", stage="ASK-TOPIC")
    fake.post(PLAYER, PLAYER, "вопрос по пополнению")
    fake.post(PLAYER, PLAYER, "", media_type="pdf", file_name="late.pdf")
    await wait_for(lambda: is_(app, stage="DOP>30-HOLD"), timeout=30, what="the hold of DOP>30")
    row = await last(app)
    assert (row["category"], row["case_type"], row["status"]) == ("DOP", "DOP>30", "open")  # 45 min: DOP>30
    assert not said(fake, PLAYER, FACT)


async def test_other_categories_get_their_general_type_and_go_to_the_operator(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app, _ = await as15_app(app_factory, fake, cfg)
    fake.post(PLAYER, PLAYER, "у меня вопрос по бонусу")
    await wait_for(lambda: is_(app, status="operator"), timeout=30, what="handed to the operator")
    assert await is_(app, category="PROMO", case_type="PROMO-GEN")
    assert to(fake, PLAYER) == []  # the operator answers


async def test_a_new_question_after_the_extra_question_opens_a_new_appeal(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app, mod = await as15_app(app_factory, fake, cfg)
    await fast(app, mod, **{"DOP<30-FACT": (0.3, None)})
    await deposit(app, 1537400, minutes=2, file="a.pdf")
    fake.post(PLAYER, PLAYER, "депозит", )
    fake.post(PLAYER, PLAYER, "", media_type="pdf", file_name="a.pdf")
    await wait_for(lambda: said(fake, PLAYER, MORE), timeout=30, what="the extra question")
    fake.post(PLAYER, PLAYER, "а где мой вывод?")
    await wait_for(lambda: appeals(app), what="appeals")
    await wait_for(lambda: _two(app), timeout=30, what="the new appeal")
    first, second = await appeals(app)
    assert (first["status"], first["close_reason"]) == ("closed", "new_question")
    assert (second["category"], second["stage"]) == ("WW", "WW-ASK-CODE")


async def _two(app: App) -> bool:
    rows = await appeals(app)
    return len(rows) == 2 and rows[1]["stage"] == "WW-ASK-CODE"


async def test_only_players_on_the_accounts_of_the_config(app_factory: AppFactory, fake: FakeTelegram,
                                                          cfg: dict[str, Any]) -> None:
    cfg["modules"]["autosup_1_5"]["config"]["accounts"] = []
    app, _ = await as15_app(app_factory, fake, cfg)
    fake.post(PLAYER, PLAYER, "депозит не пришёл")
    await app.idle()
    assert await appeals(app) == [] and to(fake, PLAYER) == []


async def test_the_directory_is_whole(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    """Every stage that gives a result has a way out; every type of a category but «Общие» has its general type."""
    _, mod = await as15_app(app_factory, fake, cfg)
    d = mod.directory
    for code, stage in d.stages.items():
        if stage.action != "handover":
            assert any(s == code for s, _ in d.transitions) or any(s == code for s, _, _ in d.own), (
                f"no transition out of {code}")
    general = {cat for cat, level, _ in d.case_types.values() if level == "general"}
    assert general == {"DOP", "WW", "PROMO", "BLOCK"}
    assert set(d.categories) == {"N/A", "DOP", "WW", "PROMO", "BLOCK", "OTHER", "MONEY", "NONTARGET"}


CREDITED = "Депозит по заявке 1537300 зачислен"


async def test_not_came_after_the_term_rechecks_the_same_order(app_factory: AppFactory, fake: FakeTelegram,
                                                               cfg: dict[str, Any]) -> None:
    """D-AS-43 (#197/#198): «денег так и не поступило» after the answer about the term - the same order again, no
    new appeal; credited - «зачислен»."""
    app, mod = await as15_app(app_factory, fake, cfg)
    await fast(app, mod, DOP_30_FACT=(0.5, None))
    await deposit(app, 1537300, minutes=5, file="check_3.pdf")
    fake.post(PLAYER, PLAYER, "депозит не пришёл")
    fake.post(PLAYER, PLAYER, "", media_type="pdf", file_name="check_3.pdf")
    await wait_for(lambda: said(fake, PLAYER, MORE), timeout=30, what="the extra question")
    first = (await last(app))["id"]
    await app.db.pool.execute("UPDATE orders_deposits SET status = 'success' WHERE deposit_id = 1537300")
    fake.post(PLAYER, PLAYER, "Но денег так и не поступило")
    await wait_for(lambda: said(fake, PLAYER, CREDITED), timeout=30, what="«зачислен»")
    assert (await last(app))["id"] == first


async def test_the_card_of_the_order_takes_the_appeal_back_from_the_operator(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    """D-AS-43: the player sends the card «Заявка #… создана» while the appeal is at the silent operator."""
    app, _ = await as15_app(app_factory, fake, cfg)
    await deposit(app, 1537400, minutes=5)
    fake.post(PLAYER, PLAYER, "здравствуйте, пополнить или вывести?? и бонус")
    await wait_for(lambda: is_(app, status="operator"), timeout=30, what="mixed -> the operator")
    first = (await last(app))["id"]
    fake.post(PLAYER, PLAYER, "Заявка #1\xa0537\xa0400 создана.\nID: 5550001234\nОжидайте выдачи реквизитов")
    await wait_for(lambda: said(fake, PLAYER, FACT), timeout=30, what="the factage by the card")
    rows = await appeals(app)
    assert rows[0]["id"] == first and rows[0]["close_reason"] == "card" and rows[-1]["case_type"] == "DOP<30"


async def test_outbox_failed_message_of_an_appeal_goes_to_the_operator(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    """TZ-09: a message of the appeal the Outbox could not send at all (outbox.failed) - the operator takes it."""
    app, mod = await as15_app(app_factory, fake, cfg)
    fake.post(PLAYER, PLAYER, "Здравствуйте, депозит не пришёл")
    await wait_for(lambda: app.db.pool.fetchval("SELECT 1 FROM as15_appeals WHERE tg_id = $1", PLAYER), timeout=30,
                   what="the appeal")
    appeal = await app.db.pool.fetchval("SELECT id FROM as15_appeals WHERE tg_id = $1", PLAYER)
    data = {"dedup_key": f"as15:{appeal}:GREET:1", "reason": "INTERNAL_ERROR", "rule": "as15.GREET"}
    await mod.on_protocol("outbox.failed", 777, data)
    assert await app.db.pool.fetchval("SELECT status FROM as15_appeals WHERE id = $1", appeal) == "operator"
    journal = await app.db.pool.fetchval("SELECT count(*) FROM as15_journal WHERE appeal_id = $1 AND field = 'outbox'",
                                         appeal)
    await mod.on_protocol("outbox.failed", 777, data)  # again: the appeal is with the operator already
    assert await app.db.pool.fetchval("SELECT count(*) FROM as15_journal WHERE appeal_id = $1 AND field = 'outbox'",
                                      appeal) == journal == 1
    await mod.on_protocol("outbox.failed", 778, {"dedup_key": "cashcard:x"})  # not an appeal: nothing
