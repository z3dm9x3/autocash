"""CK on the fake Telegram: request -> card, reason, "+", the board of sup and the report into ts (D-CK-1..5)."""

from __future__ import annotations

from typing import Any

from autocash.core.app import App
from autocash.modules.cashcard.CK_module import CashcardModule
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import sent_by, started, wait_for

DEV, MANAGER, SUPPORT = 8002, 8003, 8004
SUP = -1001000000501
FAILCHECK = -1001000000502
TS = -1001000000503


def request(dep: int, tg: int = 8955323130, ok: int = 3) -> str:
    return (f"[ДЕПОЗИТ ТРЕУГОЛЬНИК]\nDeposit ID: {dep}\nПользователь: @khazanov_v TG: {tg}\nТип пользователя: USER\n"
            f"Успешных депозитов: 🟢 {ok} (всего: 4)\nID: 1881400183\nСумма пополнения: 2003.00\n"
            "Метод оплаты: [СБП] [Без SberKids] Pulpy 2 000 - 500 000\nОператор, выдайте реквизиты!")


def ck_cfg(config: dict[str, Any], **ck: Any) -> dict[str, Any]:
    config.setdefault("templates", {})["cashcard"] = {"rules": [
        {"id": "cashcard_message", "type": "cashcard.message", "when": {"source_role": ["sup", "failcheck"],
                                                                  "text_regex": r"^\s*(?:[^/\s]|$)"}}]}
    config.setdefault("defaults", {})["template_by_role"] = {"sup": "cashcard", "failcheck": "cashcard"}
    # The whole day is working time here: one board slot, whatever the hour of the test run.
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {"config": {"history": {"enabled": False}}},
                         "cashcard": {"config": {"work_from": "00:00", "work_to": "24:00", "board_every_h": 24,
                                                 "edit_every_s": 0, "default_on": {"sup": True, "failcheck": True},
                                                 **ck}}}
    return config


async def ck_app(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> App:
    for chat, title in ((SUP, "Sup"), (FAILCHECK, "Monitor Failcheck"), (TS, "Tickets")):
        fake.add_chat(chat, "supergroup", title, members=(ACCOUNT,)).admins.add(ACCOUNT)
    modules = [RoleManagerModule({DEV: "dev", MANAGER: "manager", SUPPORT: "support"}), PlayersModule(),
               OrdersModule(), CashcardModule()]
    app = await started(app_factory(cfg=ck_cfg(config), modules=modules))
    for chat, role in ((SUP, "sup"), (FAILCHECK, "failcheck"), (TS, "ts")):
        fake.post(chat, DEV, f"/grole {str(chat)[4:]} {role}")
        await wait_for(lambda c=chat, r=role: app.store.current.group_role(c) == r, timeout=30, what=f"role {role}")
    return app


def card_of(fake: FakeTelegram, chat: int, dep: int) -> tuple[int, str] | None:
    """(message id, text) of the card of the deposit `dep` sent to `chat`."""
    for _, c, text, msg_id in fake.sent:
        if c == chat and f"Заявка: {dep}" in text:
            return msg_id, text
    return None


def current(fake: FakeTelegram, chat: int, msg_id: int) -> str:
    return next(m.text for m in fake.chats[chat].messages if m.id_for(ACCOUNT) == msg_id)


def deleted(fake: FakeTelegram, chat: int, msg_id: int) -> bool:
    return any(c == chat and m == msg_id for _, c, m in fake.deletes)


async def test_failcheck_card_reason_and_plus(app_factory: AppFactory, fake: FakeTelegram,
                                              config: dict[str, Any]) -> None:
    app = await ck_app(app_factory, fake, config)
    req = fake.post(FAILCHECK, SUPPORT, request(1508714), forwarded=True)
    await wait_for(lambda: card_of(fake, FAILCHECK, 1508714) is not None, timeout=30, what="the card")
    card_msg, text = card_of(fake, FAILCHECK, 1508714) or (0, "")
    assert text == ("MelID: 1881400183\nTGID: 8955323130 @khazanov_v\nУспешных депозитов: 3\nКасса: [СБП] [Без "
                    "SberKids] Pulpy\nЗаявка: 1508714\nСумма: 2003.00\nПричина: Укажите причину")
    await wait_for(lambda: deleted(fake, FAILCHECK, req.id_for(ACCOUNT)), timeout=30, what="the request deleted")

    answer = fake.post(FAILCHECK, SUPPORT, "Прислал не тот чек", reply_to=card_msg)
    await wait_for(lambda: current(fake, FAILCHECK, card_msg).endswith("Причина: Прислал не тот чек"), timeout=30,
                   what="the reason in the card")
    await wait_for(lambda: deleted(fake, FAILCHECK, answer.id_for(ACCOUNT)), timeout=30, what="the reason deleted")

    plus = fake.post(FAILCHECK, SUPPORT, "+", reply_to=card_msg)  # support: not allowed to close
    plus2 = fake.post(FAILCHECK, MANAGER, "+", reply_to=card_msg)
    await wait_for(lambda: deleted(fake, FAILCHECK, plus2.id_for(ACCOUNT)), timeout=30, what="the + deleted")

    async def closed() -> bool:
        return bool(await app.db.pool.fetchval("SELECT closed_by = $1 FROM ck_cards WHERE deposit_id = 1508714",
                                               MANAGER))

    await wait_for(closed, timeout=30, what="the card closed by the manager")
    assert not deleted(fake, FAILCHECK, plus.id_for(ACCOUNT))  # the "+" of support stays: nothing was done
    assert current(fake, FAILCHECK, card_msg).endswith("Причина: Прислал не тот чек")  # "+" is never a reason


async def test_sup_board_is_pinned_edited_and_report_goes_to_ts(app_factory: AppFactory, fake: FakeTelegram,
                                                                 config: dict[str, Any]) -> None:
    app = await ck_app(app_factory, fake, config)
    fake.post(SUP, SUPPORT, request(1), forwarded=True)
    await wait_for(lambda: card_of(fake, SUP, 1) is not None, timeout=30, what="the card")
    card_msg, text = card_of(fake, SUP, 1) or (0, "")
    assert "Успешных депозитов" not in text and "Причина" not in text

    def board() -> list[tuple[int, str]]:
        return [(m, t) for _, c, t, m in fake.sent if c == SUP and t.startswith("Висящие тикеты")]

    await wait_for(lambda: bool(board()), timeout=30, what="the board")
    board_msg = board()[0][0]
    await wait_for(lambda: any(c == SUP and m == board_msg for _, c, m in fake.pins), timeout=30, what="pinned")

    fake.post(SUP, SUPPORT, "оплата на другой банк", reply_to=card_msg)
    await wait_for(lambda: current(fake, SUP, card_msg).endswith("Сумма: 2003.00\nоплата на другой банк"),
                   timeout=30, what="the reason without the word")

    fake.post(SUP, SUPPORT, request(2), forwarded=True)
    await wait_for(lambda: "Заявка 2" in current(fake, SUP, board_msg), timeout=30, what="the board edited")
    fake.post(SUP, DEV, "+", reply_to=card_msg)
    await wait_for(lambda: "Заявка 1 " not in current(fake, SUP, board_msg), timeout=30, what="closed off the board")

    fake.post(SUP, MANAGER, "/ck report")
    await wait_for(lambda: any(t.startswith("ОТЧЕТ") for _, t in sent_by(fake, TS)), timeout=30, what="the report")
    report = next(t for _, t in sent_by(fake, TS) if t.startswith("ОТЧЕТ"))
    assert "Создано на [СБП] [Без SberKids] Pulpy: 2" in report
    assert "Решено: 1" in report and "Нерешено: 1" in report
    assert await app.db.pool.fetchval("SELECT count(*) FROM ck_cards WHERE chat_id = $1", SUP) == 2


async def test_off_group_makes_no_cards(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app = await ck_app(app_factory, fake, config)
    fake.post(FAILCHECK, MANAGER, "/ck off")
    await wait_for(lambda: any("выключены" in t for _, t in sent_by(fake, FAILCHECK)), timeout=30, what="/ck off")
    fake.post(FAILCHECK, SUPPORT, request(7), forwarded=True)
    fake.post(SUP, SUPPORT, request(8), forwarded=True)  # sup stays on
    await wait_for(lambda: card_of(fake, SUP, 8) is not None, timeout=30, what="the sup card")
    assert card_of(fake, FAILCHECK, 7) is None
    assert await app.db.pool.fetchval("SELECT count(*) FROM ck_cards WHERE chat_id = $1", FAILCHECK) == 0
