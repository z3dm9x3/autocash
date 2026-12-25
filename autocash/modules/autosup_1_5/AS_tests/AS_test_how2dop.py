"""AS 1.5: the case HOW2DOP «как пополнить» (D-AS-33) - the instruction at once, no search of an order, then the
extra question: «нет, спасибо» closes; «не получается» / «да» - «Сейчас помогу разобраться», the operator, the ❗ card
in `logs`; the line in the group focus only when `kpi_roles` names it (D-FC-10). Fake Telegram, real PostgreSQL."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from autocash.core.app import App
from autocash.modules.autosup_1_5.AS_module import Autosup15Module
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for

PLAYER = 9632
DEV = 9633
KPI = -1001000009632
INSTR = "Затем нажмите кнопку ПОПОЛНЕНИЕ."
MORE = "Могу ещё чем-нибудь помочь?"
HELP = "Сейчас помогу разобраться"
RECEIPT = "Пришлите чек об оплате в формате PDF"
FAREWELLS = ("Всегда рад помочь", "Если будут вопросы — обращайтесь, всегда рад помочь",
             "Обращайтесь при необходимости, на связи")


@pytest.fixture
def cfg(config: dict[str, Any]) -> dict[str, Any]:
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {},
                         "autosup_1_5": {"config": {"accounts": [ACCOUNT], "open_wait_s": 0.3, "reply_wait_s": 0.3,
                                                    "greetings": ["Здравствуйте!"]}}}
    return config


async def as15_app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any], *,
                  kpi: bool = False, focus: bool = False) -> tuple[App, Autosup15Module]:
    """kpi: the group KPI has the role focus and `kpi_roles: ["focus"]`; focus: the role alone (the default config)."""
    fake.add_chat(PLAYER, "private", f"user {PLAYER}", members=(ACCOUNT,))
    fake.add_chat(KPI, "supergroup", "KPI", members=(ACCOUNT,))
    if kpi:
        cfg["modules"]["autosup_1_5"]["config"]["kpi_roles"] = ["focus"]
    mod = Autosup15Module()
    app = await started(app_factory(cfg=cfg, modules=[RoleManagerModule({PLAYER: "user", DEV: "dev"}),
                                                      PlayersModule(), OrdersModule(), mod]))
    await app.switches.set("as15", True, None)  # /as15 on: off by default (D-AS-54)
    if kpi or focus:
        fake.post(KPI, DEV, f"/grole {str(KPI)[4:]} focus")
        await wait_for(lambda: app.store.current.group_role(KPI) == "focus", timeout=30, what="the role kpi")
    return app, mod


def to(fake: FakeTelegram, chat: int = PLAYER) -> list[str]:
    return [text for _, c, text, _ in fake.sent if c == chat]


def said(fake: FakeTelegram, text: str, chat: int = PLAYER) -> bool:
    return any(text in t for t in to(fake, chat))


async def last(app: App) -> Any:
    return await app.db.pool.fetchrow("SELECT * FROM as15_appeals WHERE tg_id = $1 ORDER BY id DESC LIMIT 1", PLAYER)


async def status_is(app: App, status: str) -> bool:
    row = await last(app)
    return row is not None and row["status"] == status


@pytest.mark.parametrize("question", ["Здравствуйте, как пополнить?", "Можно через вас пополнить депозит",
                                      "хочу сделать депозит", "Расскажите как мне пополнять"])
async def test_how2dop_gives_the_instruction_then_the_extra_question(app_factory: AppFactory, fake: FakeTelegram,
                                                                     cfg: dict[str, Any], question: str) -> None:
    app, _ = await as15_app(app_factory, fake, cfg)
    fake.post(PLAYER, PLAYER, question)
    await wait_for(lambda: said(fake, MORE), timeout=30, what="the extra question after the instruction")
    assert said(fake, INSTR) and not said(fake, RECEIPT)  # no search of an order
    row = await last(app)
    assert (row["category"], row["case_type"], row["stage"]) == ("DOP", "HOW2DOP", "MORE")
    fake.post(PLAYER, PLAYER, "нет, спасибо")
    await wait_for(lambda: status_is(app, "closed"), timeout=30, what="closed")
    assert (await last(app))["close_reason"] == "done"
    assert any(t.endswith(FAREWELLS) for t in to(fake))


@pytest.mark.parametrize("answer", ["не получается", "Не выходит(", "да"])
async def test_trouble_or_yes_on_the_extra_question_goes_to_the_operator(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any], answer: str) -> None:
    app, _ = await as15_app(app_factory, fake, cfg, kpi=True)
    await app.db.pool.execute("UPDATE rm_users SET username = 'player9632' WHERE tg_id = $1", PLAYER)
    fake.post(PLAYER, PLAYER, "как пополнить?")
    await wait_for(lambda: said(fake, MORE), timeout=30, what="the extra question")
    fake.post(PLAYER, PLAYER, answer)
    await wait_for(lambda: said(fake, HELP), timeout=30, what="«Сейчас помогу разобраться»")
    await wait_for(lambda: status_is(app, "operator"), timeout=30, what="the operator")
    row = await last(app)
    await wait_for(lambda: said(fake, f"нужна помощь в обращении #{row['id']} с кейсом Как пополнить", KPI),
                   timeout=30, what="the line in kpi")
    assert said(fake, f"игроку @player9632 ({PLAYER})", KPI)
    title = f"Обращение #{row['id']} — требуется помощь оператора"
    await wait_for(lambda: said(fake, title, LOGS), timeout=30, what="the card in logs")
    card = next(t for t in to(fake, LOGS) if title in t)
    assert str(PLAYER) in card and "Как пополнить" in card  # the player, the appeal, the case type


async def test_by_default_the_handover_goes_to_logs_only_not_to_focus(app_factory: AppFactory, fake: FakeTelegram,
                                                                      cfg: dict[str, Any]) -> None:
    app, _ = await as15_app(app_factory, fake, cfg, focus=True)
    fake.post(PLAYER, PLAYER, "как пополнить?")
    await wait_for(lambda: said(fake, MORE), timeout=30, what="the extra question")
    fake.post(PLAYER, PLAYER, "не получается")
    await wait_for(lambda: status_is(app, "operator"), timeout=30, what="the operator")
    row = await last(app)
    await wait_for(lambda: said(fake, f"Обращение #{row['id']} — требуется помощь оператора", LOGS), timeout=30,
                   what="the card in logs")
    await asyncio.sleep(1.0)
    assert not said(fake, "нужна помощь в обращении", KPI)


async def test_a_deposit_problem_is_not_how2dop(app_factory: AppFactory, fake: FakeTelegram,
                                                cfg: dict[str, Any]) -> None:
    app, _ = await as15_app(app_factory, fake, cfg)
    fake.post(PLAYER, PLAYER, "Как долго пополнение? Депозит не пришёл")
    await wait_for(lambda: said(fake, RECEIPT), timeout=30, what="the usual deposit flow")
    assert not said(fake, INSTR)
    assert (await last(app))["case_type"] == "DOP-GEN"


async def test_the_unknown_case_goes_to_kpi_as_unknown(app_factory: AppFactory, fake: FakeTelegram,
                                                       cfg: dict[str, Any]) -> None:
    app, _ = await as15_app(app_factory, fake, cfg, kpi=True)
    fake.post(PLAYER, PLAYER, "здравствуйте, пополнить или вывести?? и бонус")
    await wait_for(lambda: status_is(app, "operator"), timeout=30, what="mixed -> the operator")
    await wait_for(lambda: said(fake, "с неизвестным кейсом", KPI), timeout=30, what="unknown case in kpi")
    assert said(fake, "без username", KPI)


async def test_thanks_alone_after_the_close_is_closed_silently(app_factory: AppFactory, fake: FakeTelegram,
                                                                cfg: dict[str, Any]) -> None:
    app, _ = await as15_app(app_factory, fake, cfg)
    fake.post(PLAYER, PLAYER, "ок спасибо")
    await wait_for(lambda: status_is(app, "closed"), timeout=30, what="closed at once")
    assert (await last(app))["close_reason"] == "done" and to(fake) == []


async def test_good_day_of_the_operator_starts_autosup(app_factory: AppFactory, fake: FakeTelegram,
                                                      cfg: dict[str, Any]) -> None:
    """D-AS-38: «Добрый день» of the operator closes the appeal at the operator and takes the player's messages
    after the last message of the account; no second greeting."""
    app, _ = await as15_app(app_factory, fake, cfg)
    fake.post(PLAYER, PLAYER, "здравствуйте, пополнить или вывести?? и бонус")
    await wait_for(lambda: status_is(app, "operator"), timeout=30, what="mixed -> the operator")
    first = (await last(app))["id"]
    fake.post(PLAYER, ACCOUNT, "минуту")
    fake.post(PLAYER, PLAYER, "как пополнить?")
    await wait_for(lambda: app.db.pool.fetchval("SELECT count(*) FROM messages WHERE chat_id = $1 AND text = $2",
                                                PLAYER, "как пополнить?"), timeout=30, what="stored")
    fake.post(PLAYER, ACCOUNT, "Добрый день")
    await wait_for(lambda: said(fake, MORE), timeout=30, what="the instruction after «Добрый день»")
    row = await last(app)
    assert row["id"] != first and row["case_type"] == "HOW2DOP"
    old = await app.db.pool.fetchrow("SELECT status, close_reason FROM as15_appeals WHERE id = $1", first)
    assert (old["status"], old["close_reason"]) == ("closed", "operator_start")
    assert not any(t.startswith("Здравствуйте!") for t in to(fake) if INSTR in t)


DOPWW = "Подскажите, речь о депозите или о выводе?"
CODE = "Пришлите ваш четырехзначный код вывода"


async def test_money_not_came_asks_deposit_or_withdrawal(app_factory: AppFactory, fake: FakeTelegram,
                                                         cfg: dict[str, Any]) -> None:
    """D-AS-39: «средства не поступили» with no deposit or withdrawal named - «депозит или вывод?»."""
    app, _ = await as15_app(app_factory, fake, cfg)
    fake.post(PLAYER, PLAYER, "Здравствуйте! Результата ноль, средства так и не поступили")
    await wait_for(lambda: said(fake, DOPWW), timeout=30, what="«депозит или вывод?»")
    fake.post(PLAYER, PLAYER, "вывод")
    await wait_for(lambda: said(fake, CODE), timeout=30, what="the withdrawal flow")
    assert (await last(app))["category"] == "WW"


async def test_money_with_the_withdrawal_named_is_the_withdrawal(app_factory: AppFactory, fake: FakeTelegram,
                                                                 cfg: dict[str, Any]) -> None:
    await as15_app(app_factory, fake, cfg)
    fake.post(PLAYER, PLAYER, "одобрили вывод, но деньги до сих пор так и не пришли")
    await wait_for(lambda: said(fake, CODE), timeout=30, what="the withdrawal flow at once")
    assert not said(fake, DOPWW)


async def test_earlier_unanswered_messages_go_into_the_new_appeal(app_factory: AppFactory, fake: FakeTelegram,
                                                                  cfg: dict[str, Any]) -> None:
    """D-AS-39: the question written before the appeal opened (here: before Autosup was on) is read too."""
    cfg["modules"]["autosup_1_5"]["config"]["accounts"] = []
    app, _ = await as15_app(app_factory, fake, cfg)
    fake.post(PLAYER, PLAYER, "3-е сутки как одобрили вывод")
    await wait_for(lambda: app.db.pool.fetchval("SELECT count(*) FROM messages WHERE chat_id = $1", PLAYER),
                   timeout=30, what="stored")
    app.store.current.config.modules["autosup_1_5"].config["accounts"] = [ACCOUNT]
    fake.post(PLAYER, PLAYER, "Где деньги")
    await wait_for(lambda: said(fake, CODE), timeout=30, what="the withdrawal by the earlier message")


async def test_no_appeal_while_the_operator_leads_the_dialog(app_factory: AppFactory, fake: FakeTelegram,
                                                             cfg: dict[str, Any]) -> None:
    """D-AS-40: the operator wrote to the player by hand within 30 min - Autosup does not cut in; «Добрый день»
    still hands the dialog to it."""
    app, _ = await as15_app(app_factory, fake, cfg)
    fake.post(PLAYER, ACCOUNT, "сейчас проверю")
    await wait_for(lambda: app.db.pool.fetchval("SELECT count(*) FROM messages WHERE chat_id = $1", PLAYER),
                   timeout=30, what="stored")
    fake.post(PLAYER, PLAYER, "как пополнить?")
    await wait_for(lambda: app.db.pool.fetchval("SELECT count(*) FROM messages WHERE chat_id = $1 AND text = $2",
                                                PLAYER, "как пополнить?"), timeout=30, what="stored")
    await asyncio.sleep(1.5)
    assert await last(app) is None and to(fake) == []
    fake.post(PLAYER, ACCOUNT, "Добрый день")
    await wait_for(lambda: said(fake, MORE), timeout=30, what="the instruction after «Добрый день»")


async def test_eyes_on_the_message_with_the_case(app_factory: AppFactory, fake: FakeTelegram,
                                                 cfg: dict[str, Any]) -> None:
    """D-AS-41: 👀 on the player's message where the case was found, once."""
    _app, _ = await as15_app(app_factory, fake, cfg)
    fake.post(PLAYER, PLAYER, "Здравствуйте")
    msg = fake.post(PLAYER, PLAYER, "как пополнить?")
    await wait_for(lambda: said(fake, MORE), timeout=30, what="the instruction")
    await wait_for(lambda: any(r[1] == PLAYER and r[3] == "👀" for r in fake.reactions), timeout=30, what="👀")
    eyes = [r for r in fake.reactions if r[1] == PLAYER and r[3] == "👀"]
    assert len(eyes) == 1 and eyes[0][2] == msg.id_for(ACCOUNT)


async def test_deposit_and_withdrawal_together_asks_which(app_factory: AppFactory, fake: FakeTelegram,
                                                           cfg: dict[str, Any]) -> None:
    """D-AS-41: «не приходит ни деп, ни вывод» - «депозит или вывод?», not the operator."""
    await as15_app(app_factory, fake, cfg)
    fake.post(PLAYER, PLAYER, "проблемы с пополнением и выводом не приходит не Деп не вывод")
    await wait_for(lambda: said(fake, DOPWW), timeout=30, what="«депозит или вывод?»")
    fake.post(PLAYER, PLAYER, "вывод")
    await wait_for(lambda: said(fake, CODE), timeout=30, what="the withdrawal")


async def test_good_day_on_a_mixed_question_asks_the_topic(app_factory: AppFactory, fake: FakeTelegram,
                                                          cfg: dict[str, Any]) -> None:
    """D-AS-41: started by «Добрый день», a mixed question is asked («Какой у вас вопрос?»), not handed over."""
    app, _ = await as15_app(app_factory, fake, cfg)
    fake.post(PLAYER, PLAYER, "здравствуйте, пополнить или вывести?? и бонус")
    await wait_for(lambda: status_is(app, "operator"), timeout=30, what="mixed -> the operator")
    fake.post(PLAYER, ACCOUNT, "Добрый день")
    await wait_for(lambda: status_is(app, "open"), timeout=30, what="taken by Autosup")
    await wait_for(lambda: app.db.pool.fetchval(
        "SELECT stage = 'ASK-TOPIC' FROM as15_appeals WHERE tg_id = $1 ORDER BY id DESC LIMIT 1", PLAYER),
        timeout=30, what="«Какой у вас вопрос?»")


async def test_no_with_waiting_on_the_extra_question_is_nothing_more(app_factory: AppFactory, fake: FakeTelegram,
                                                                     cfg: dict[str, Any]) -> None:
    """D-AS-44 (11.12, 8620647717): «Пока нет, ожидаю зачисления» - nothing more, the farewell, no new appeal."""
    app, _ = await as15_app(app_factory, fake, cfg)
    fake.post(PLAYER, PLAYER, "как пополнить?")
    await wait_for(lambda: said(fake, MORE), timeout=30, what="the extra question")
    first = (await last(app))["id"]
    fake.post(PLAYER, PLAYER, "Пока нет, ожидаю зачисления")
    await wait_for(lambda: status_is(app, "closed"), timeout=30, what="closed")
    row = await last(app)
    assert (row["id"], row["close_reason"]) == (first, "done")
    assert any(t.endswith(FAREWELLS) for t in to(fake))


async def test_yes_with_a_question_on_the_extra_question_is_a_new_appeal(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    """D-AS-44 (11.12, 8075122861): «Да. Насчет другого пополнения на 2000» - that question, not the operator."""
    app, _ = await as15_app(app_factory, fake, cfg)
    fake.post(PLAYER, PLAYER, "как пополнить?")
    await wait_for(lambda: said(fake, MORE), timeout=30, what="the extra question")
    first = (await last(app))["id"]
    fake.post(PLAYER, PLAYER, "Да. Насчет другого пополнения на 2000, не пришло")
    await wait_for(lambda: said(fake, RECEIPT), timeout=30, what="the deposit flow of the new question")
    old = await app.db.pool.fetchrow("SELECT close_reason FROM as15_appeals WHERE id = $1", first)
    assert old["close_reason"] == "new_question" and not said(fake, HELP)
