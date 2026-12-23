"""CK on the fake Telegram: request -> card, reason, "+", the board of sup and the report into ts (D-CK-1..5)."""

from __future__ import annotations

from typing import Any

from autocash.core.app import App
from autocash.core.telegram.api import RawEvent
from autocash.modules.cashcard import CK_eyes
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
SUP2 = -1001000000504
DOP2 = -1001000000612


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


async def ck_app(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any], **ck: Any) -> App:
    for chat, title in ((SUP, "Sup"), (FAILCHECK, "Monitor Failcheck"), (TS, "Tickets")):
        fake.add_chat(chat, "supergroup", title, members=(ACCOUNT,)).admins.add(ACCOUNT)
    modules = [RoleManagerModule({DEV: "dev", MANAGER: "manager", SUPPORT: "support"}), PlayersModule(),
               OrdersModule(), CashcardModule()]
    app = await started(app_factory(cfg=ck_cfg(config, **ck), modules=modules))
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


DOP = -1001000000611
BOT = 7185799444


async def eyes_card(app: App, fake: FakeTelegram, dep: int, chat: int = DOP, method: str = "Pulpy") -> Any:
    """A deposit card of the kassa DOP known to orders; 👀 on it (by anyone) brings it into sup (D-CK-7)."""
    if chat not in fake.chats:
        fake.add_chat(chat, "supergroup", f"Kassa {chat}", members=(ACCOUNT,))
    msg = fake.post(chat, BOT, f"[ДЕПОЗИТ ТРЕУГОЛЬНИК] {dep}")
    await app.db.pool.execute(
        "INSERT INTO orders_deposits (deposit_id, chat_id, status, amount, mel_id, tg_id, method) "
        "VALUES ($1, $2, 'receipt', 2003, '1881400183', 8955323130, $3)", dep, chat, method)
    await app.db.pool.execute(
        "INSERT INTO orders_deposit_messages (chat_id, msg_id, deposit_id, kind, message_date, fields, source) "
        "VALUES ($1, $2, $3, 'request', now(), '{}', 'test')", chat, msg.id_for(ACCOUNT), dep)
    fake.set_reactions(msg, 1, {ACCOUNT: ()}, emoji={"👀": 1})
    return msg


async def test_sup_board_is_pinned_edited_and_report_goes_to_ts(app_factory: AppFactory, fake: FakeTelegram,
                                                                 config: dict[str, Any]) -> None:
    app = await ck_app(app_factory, fake, config)
    fake.post(SUP, SUPPORT, request(5), forwarded=True)  # a forward makes no card in sup any more (D-CK-7)
    await eyes_card(app, fake, 1)
    await wait_for(lambda: card_of(fake, SUP, 1) is not None, timeout=30, what="the card")
    card_msg, text = card_of(fake, SUP, 1) or (0, "")
    assert text == ("MelID: 1881400183\nTGID: 8955323130\nДепозит\nКасса: Pulpy\nЗаявка: 1\nСумма: 2003.00")
    assert card_of(fake, SUP, 5) is None

    def board() -> list[tuple[int, str]]:
        return [(m, t) for _, c, t, m in fake.sent if c == SUP and t.startswith("Висящие тикеты")]

    await wait_for(lambda: bool(board()), timeout=30, what="the board")
    board_msg = board()[0][0]
    await wait_for(lambda: any(c == SUP and m == board_msg for _, c, m in fake.pins), timeout=30, what="pinned")

    answer = fake.post(SUP, SUPPORT, "оплата на другой банк", reply_to=card_msg)  # sup has no reason
    await eyes_card(app, fake, 2)
    await wait_for(lambda: "Заявка 2" in current(fake, SUP, board_msg), timeout=30, what="the board edited")
    assert current(fake, SUP, card_msg).endswith("Сумма: 2003.00") and not deleted(fake, SUP, answer.id_for(ACCOUNT))
    fake.post(SUP, DEV, "+", reply_to=card_msg)
    await wait_for(lambda: "Заявка 1 " not in current(fake, SUP, board_msg), timeout=30, what="closed off the board")

    fake.post(SUP, MANAGER, "/ck report")
    await wait_for(lambda: any(t.startswith("ОТЧЕТ") for _, t in sent_by(fake, TS)), timeout=30, what="the report")
    report = next(t for _, t in sent_by(fake, TS) if t.startswith("ОТЧЕТ"))
    assert "Создано на Pulpy: 2" in report
    assert "Решено: 1" in report and "Нерешено: 1" in report
    assert await app.db.pool.fetchval("SELECT count(*) FROM ck_cards WHERE chat_id = $1", SUP) == 2


async def test_off_group_makes_no_cards(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app = await ck_app(app_factory, fake, config)
    fake.post(FAILCHECK, MANAGER, "/ck off")
    await wait_for(lambda: any("выключены" in t for _, t in sent_by(fake, FAILCHECK)), timeout=30, what="/ck off")
    fake.post(FAILCHECK, SUPPORT, request(7), forwarded=True)
    await eyes_card(app, fake, 8)  # sup stays on
    await wait_for(lambda: card_of(fake, SUP, 8) is not None, timeout=30, what="the sup card")
    assert card_of(fake, FAILCHECK, 7) is None
    assert await app.db.pool.fetchval("SELECT count(*) FROM ck_cards WHERE chat_id = $1", FAILCHECK) == 0


async def test_failcheck_auto_reason_board_dove_and_reissue(app_factory: AppFactory, fake: FakeTelegram,
                                                             config: dict[str, Any]) -> None:
    app = await ck_app(app_factory, fake, config)
    pool = app.db.pool
    fake.post(FAILCHECK, SUPPORT, request(31) + "\nВремя ожидания оплаты истекло (15 минут)", forwarded=True)
    fake.post(FAILCHECK, SUPPORT, request(32).replace("2003.00", "5000.00"), forwarded=True)
    await wait_for(lambda: card_of(fake, FAILCHECK, 31) is not None and card_of(fake, FAILCHECK, 32) is not None,
                   timeout=30, what="the cards")
    card_msg, text = card_of(fake, FAILCHECK, 31) or (0, "")
    assert text.endswith("Причина: Не прикрепил чек в течение 15 минут")

    def board() -> list[tuple[int, str]]:
        return [(m, t) for _, c, t, m in fake.sent if c == FAILCHECK and t.startswith("Файлчеки на")]

    await wait_for(lambda: bool(board()) and "Больше 1000 (2)" in current(fake, FAILCHECK, board()[0][0]),
                   timeout=30, what="the failcheck board")
    board_msg = board()[0][0]
    await wait_for(lambda: any(c == FAILCHECK and m == board_msg for _, c, m in fake.pins), timeout=30, what="pinned")

    # 🕊 on the card: inactive, struck on the board (the count of the group drops)
    msg = next(m for m in fake.chats[FAILCHECK].messages if m.id_for(ACCOUNT) == card_msg)
    fake.set_reactions(msg, 1, {ACCOUNT: ()}, emoji={"🕊": 1})
    await wait_for(lambda: "Больше 1000 (1)" in current(fake, FAILCHECK, board_msg)
                   , timeout=30, what="struck")
    assert await pool.fetchval("SELECT dove_at IS NOT NULL AND closed_at IS NOT NULL FROM ck_cards "
                               "WHERE deposit_id = 31")

    # Too old to edit (48 h): the answer goes into a new card, the old one is deleted (D-CK-8).
    await pool.execute("UPDATE ck_cards SET posted_at = now() - interval '47 hours 30 minutes' WHERE deposit_id = 31")
    fake.post(FAILCHECK, SUPPORT, "Чек другого банка", reply_to=card_msg)
    await wait_for(lambda: sum(1 for _, c, t, _ in fake.sent if c == FAILCHECK and "Заявка: 31" in t) == 2,
                   timeout=30, what="the card sent anew")
    await wait_for(lambda: deleted(fake, FAILCHECK, card_msg), timeout=30, what="the old card deleted")
    new_msg = max(m for _, c, t, m in fake.sent if c == FAILCHECK and "Заявка: 31" in t)
    assert current(fake, FAILCHECK, new_msg).endswith("Причина: Чек другого банка")


async def test_sup_of_a_kassa_gets_its_requests_and_the_common_sup_shows_all(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    """`/grole <ID> sup <КАССА>` (D-RM-29, D-CK-11): the requests of the kassa go into its sup, the rest into the
    common sup; the board of the kassa shows its cards, the common board - every card; a total at the end."""
    fake.add_chat(SUP2, "supergroup", "Sup Favorit", members=(ACCOUNT,)).admins.add(ACCOUNT)
    app = await ck_app(app_factory, fake, config)
    pool = app.db.pool
    await pool.execute("INSERT INTO orders_kassas (chat_id, title, kassa, role) VALUES ($1, 'Favorit DOP', "
                       "'Favorit Cash', 'dop')", DOP)
    fake.post(SUP, DEV, f"/grole {str(SUP2)[4:]} sup favorit cash")
    await wait_for(lambda: any("касса Favorit Cash" in t for _, t in sent_by(fake, SUP)), timeout=30,
                   what="the answer")
    await wait_for(lambda: app.store.current.group_role(SUP2) == "sup", timeout=30, what="role sup")
    assert "/grole" not in str(await pool.fetchval("SELECT string_agg(code, ',') FROM rm_roles"))

    await eyes_card(app, fake, 51)  # Favorit Cash
    await eyes_card(app, fake, 52, chat=DOP2, method="Other pay")  # no sup of its own
    await wait_for(lambda: card_of(fake, SUP2, 51) is not None and card_of(fake, SUP, 52) is not None,
                   timeout=30, what="the cards")
    assert card_of(fake, SUP, 51) is None and card_of(fake, SUP2, 52) is None

    def board(chat: int) -> str:
        msgs = [m for _, c, t, m in fake.sent if c == chat and t.startswith("Висящие тикеты")]
        return current(fake, chat, msgs[0]) if msgs else ""

    await wait_for(lambda: "Заявка 51" in board(SUP) and "Заявка 52" in board(SUP), timeout=30, what="common board")
    await wait_for(lambda: "Заявка 51" in board(SUP2), timeout=30, what="the board of the kassa")
    assert "Заявка 52" not in board(SUP2)
    assert "Итого: 2 · 4006.00 · депозитов 2\nАктуально на " in board(SUP)
    assert board(SUP2).startswith("Висящие тикеты (1) на Favorit Cash\n")
    assert "Итого: 1 · 2003.00 · депозитов 1\nАктуально на " in board(SUP2)
    assert await pool.fetchval("SELECT count(*) FROM ck_cards WHERE role = 'sup' AND kassa = 'Favorit Cash'") == 1


async def test_one_sup_of_several_kassas(app_factory: AppFactory, fake: FakeTelegram,
                                         config: dict[str, Any]) -> None:
    """`/grole <ID> sup favorit cash mongi` (D-RM-34, D-CK-23): the requests of both kassas go into the group, its board
    is one message with a block per kassa; a kassa of another sup is refused."""
    fake.add_chat(SUP2, "supergroup", "Sup two", members=(ACCOUNT,)).admins.add(ACCOUNT)
    app = await ck_app(app_factory, fake, config)
    pool = app.db.pool
    await pool.execute("INSERT INTO orders_kassas (chat_id, title, kassa, role) VALUES ($1, 'Favorit DOP', "
                       "'Favorit Cash', 'dop'), ($2, 'Mongi DOP', 'MONGI', 'dop')", DOP, DOP2)
    fake.post(SUP, DEV, f"/grole {str(SUP2)[4:]} sup favorit cash mongi")
    await wait_for(lambda: any("кассы Favorit Cash, MONGI" in t for _, t in sent_by(fake, SUP)), timeout=30,
                   what="the answer")
    assert [r["kassa"] for r in await pool.fetch("SELECT kassa FROM rm_v_sup_kassas ORDER BY pos")] == [
        "Favorit Cash", "MONGI"]
    await wait_for(lambda: app.store.current.group_role(SUP2) == "sup", timeout=30, what="role sup")
    fake.post(SUP, DEV, "/grole sup mongi")
    await wait_for(lambda: any("у кассы MONGI уже есть sup" in t for _, t in sent_by(fake, SUP)), timeout=30,
                   what="the refusal")

    await eyes_card(app, fake, 51)
    await eyes_card(app, fake, 52, chat=DOP2)
    await wait_for(lambda: card_of(fake, SUP2, 51) is not None and card_of(fake, SUP2, 52) is not None,
                   timeout=30, what="the cards")

    def boards() -> list[int]:
        return [m for _, c, t, m in fake.sent if c == SUP2 and t.startswith("Висящие тикеты")]

    def text() -> str:
        return current(fake, SUP2, boards()[0]) if boards() else ""

    await wait_for(lambda: "Заявка 51" in text() and "Заявка 52" in text(), timeout=30, what="the board")
    assert len(boards()) == 1
    assert text().index("(1) на Favorit Cash") < text().index("Заявка 51") < text().index("(1) на MONGI") \
        < text().index("Заявка 52")


async def test_broken_heart_on_a_deposit_makes_one_failcheck_card(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    """💔 on the triangle or the receipt card (anyone's): one failcheck card a deposit, the kassa by orders, the
    reason by the 15 minutes or by an answer; all 💔 off - the card is deleted; a forward makes no second (D-CK-15)."""
    fake.add_chat(DOP, "supergroup", "Favorit DOP", members=(ACCOUNT,))
    app = await ck_app(app_factory, fake, config)
    pool = app.db.pool
    fake.post(SUP, DEV, f"/grole {str(DOP)[4:]} dop")  # the group of the kassa is read: its texts are kept
    await wait_for(lambda: app.store.current.group_role(DOP) == "dop", timeout=30, what="role dop")
    await pool.execute("INSERT INTO orders_kassas (chat_id, title, kassa, role) VALUES ($1, 'Favorit DOP', "
                       "'Favorit Cash', 'dop') ON CONFLICT (chat_id) DO UPDATE SET kassa = 'Favorit Cash'", DOP)
    triangle = fake.post(DOP, BOT, request(61) + "\nВремя ожидания оплаты истекло (15 минут)")
    receipt = fake.post(DOP, BOT, "[ДЕПОЗИТ] 61 чек")
    await app.idle()
    await pool.execute("INSERT INTO orders_deposits (deposit_id, chat_id, status, amount, mel_id, tg_id, method) "
                       "VALUES (61, $1, 'receipt', 950, '1881400183', 8955323130, '[PDF] метод') "
                       "ON CONFLICT (deposit_id) DO UPDATE SET amount = 950, receipt_amount = NULL", DOP)
    for msg, kind in ((triangle, "request"), (receipt, "receipt")):
        await pool.execute(
            "INSERT INTO orders_deposit_messages (chat_id, msg_id, deposit_id, kind, message_date, fields, source) "
            "VALUES ($1, $2, 61, $3, now(), '{}', 'test') ON CONFLICT DO NOTHING", DOP, msg.id_for(ACCOUNT), kind)
    fake.set_reactions(receipt, 1, {ACCOUNT: ()}, emoji={"💔": 1})
    fake.set_reactions(triangle, 1, {ACCOUNT: ()}, emoji={"💔": 2})
    await wait_for(lambda: card_of(fake, FAILCHECK, 61) is not None, timeout=30, what="the failcheck card")
    await app.idle()
    card_msg, text = card_of(fake, FAILCHECK, 61) or (0, "")
    # A late update of another account, without the 💔 yet: it takes off only its own mark (1561416, D-CK-17).
    mod = next(m for m in app.modules if isinstance(m, CashcardModule))
    await CK_eyes.on_reaction(mod, RawEvent(kind="reaction", account_id=ACCOUNT + 1, msg_id=triangle.id_for(ACCOUNT),
                                            chat_id=DOP, chat_kind="supergroup", reactions=0, emoji=()))
    await app.idle()
    assert not deleted(fake, FAILCHECK, card_msg)
    assert "Касса: Favorit Cash" in text and text.endswith("Причина: Не прикрепил чек в течение 15 минут")
    assert sum(1 for _, c, t, _ in fake.sent if c == FAILCHECK and "Заявка: 61" in t) == 1
    assert card_of(fake, SUP, 61) is None  # 💔 is not 👀

    def fboard() -> str:
        msgs = [m for _, c, t, m in fake.sent if c == FAILCHECK and t.startswith("Файлчеки на")]
        return current(fake, FAILCHECK, msgs[0]) if msgs else ""

    await wait_for(lambda: "950.00 Favorit Cash" in fboard(), timeout=30, what="the kassa on the board")
    fake.post(FAILCHECK, SUPPORT, request(61), forwarded=True)  # the same deposit forwarded: no second card
    await app.idle()
    assert await pool.fetchval("SELECT count(*) FROM ck_cards WHERE chat_id = $1 AND deposit_id = 61", FAILCHECK) == 1

    fake.set_reactions(receipt, 0, {ACCOUNT: ()}, emoji={})
    await app.idle()
    assert not deleted(fake, FAILCHECK, card_msg)  # the triangle still has 💔
    fake.set_reactions(triangle, 0, {ACCOUNT: ()}, emoji={})
    await wait_for(lambda: deleted(fake, FAILCHECK, card_msg), timeout=30, what="the card deleted")

    # Without the 15 minutes: «Укажите причину», set by an answer.
    plain = fake.post(DOP, BOT, request(62))
    await app.idle()
    await pool.execute("INSERT INTO orders_deposits (deposit_id, chat_id, status, amount, mel_id, tg_id, method) "
                       "VALUES (62, $1, 'receipt', 3000, '1881400184', 8955323131, 'x') ON CONFLICT DO NOTHING", DOP)
    await pool.execute(
        "INSERT INTO orders_deposit_messages (chat_id, msg_id, deposit_id, kind, message_date, fields, source) "
        "VALUES ($1, $2, 62, 'request', now(), '{}', 'test') ON CONFLICT DO NOTHING", DOP, plain.id_for(ACCOUNT))
    fake.set_reactions(plain, 1, {ACCOUNT: ()}, emoji={"💔": 1})
    await wait_for(lambda: card_of(fake, FAILCHECK, 62) is not None, timeout=30, what="the second card")
    msg62, text62 = card_of(fake, FAILCHECK, 62) or (0, "")
    assert text62.endswith("Причина: Укажите причину")
    fake.post(FAILCHECK, SUPPORT, "Чек другого банка", reply_to=msg62)
    await wait_for(lambda: current(fake, FAILCHECK, msg62).endswith("Причина: Чек другого банка"), timeout=30,
                   what="the reason by an answer")


async def test_refail_puts_hearts_on_the_failchecks_of_the_history_without_a_dove(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    """/ck refail [go] (D-CK-16): the history of failcheck read with its reactions; a deposit with 🕊 drops out, the
    rest gets 💔 by the account of `refail_account` on its card in the kassa (only with go)."""
    fake.add_chat(DOP, "supergroup", "Kassa DOP", members=(ACCOUNT,))
    app = await ck_app(app_factory, fake, config, refail_account=ACCOUNT)
    pool = app.db.pool
    old = fake.post(FAILCHECK, 999, "MelID: 1\nЗаявка: 7101\nПричина: x")  # a card of the bot before, with 🕊
    fake.set_reactions(old, 1, {ACCOUNT: ()}, emoji={"🕊": 1})
    fake.post(FAILCHECK, 999, "MelID: 2\nЗаявка: 7102\nПричина: y")
    fake.post(FAILCHECK, 999, "просто текст")
    cards = {}
    for dep in (7101, 7102):
        cards[dep] = fake.post(DOP, BOT, f"[ДЕПОЗИТ ТРЕУГОЛЬНИК] {dep}")
        await pool.execute(
            "INSERT INTO orders_deposit_messages (chat_id, msg_id, deposit_id, kind, message_date, fields, source) "
            "VALUES ($1, $2, $3, 'request', now(), '{}', 'test')", DOP, cards[dep].id_for(ACCOUNT), dep)
    fake.post(FAILCHECK, DEV, "/ck refail")
    await wait_for(lambda: any(t.startswith("CK refail (проверка") for _, t in sent_by(fake, FAILCHECK)), timeout=30,
                   what="the dry run")
    dry = next(t for _, t in sent_by(fake, FAILCHECK) if t.startswith("CK refail (проверка"))
    assert "файлчеков (депозитов): 2" in dry and "С 🕊 — выпадают: 1" in dry and "будет поставлено: 1" in dry
    assert not fake.reactions
    fake.post(FAILCHECK, DEV, "/ck refail go")
    await wait_for(lambda: bool(fake.reactions), timeout=30, what="the heart")
    assert fake.reactions == [(ACCOUNT, DOP, cards[7102].id_for(ACCOUNT), "💔")]


async def test_outbox_failed_card_is_reissued_board_republished(app_factory: AppFactory, fake: FakeTelegram,
                                                                config: dict[str, Any]) -> None:
    """TZ-09: a card / board the Outbox could not send (outbox.failed) is «not published» and goes again."""
    app = await ck_app(app_factory, fake, config)
    ck = next(m for m in app.modules if isinstance(m, CashcardModule))
    pool = app.db.pool
    card = await pool.fetchval(
        "INSERT INTO ck_cards (chat_id, role, src_msg_id, card_task, plain) VALUES ($1, 'sup', 1, 9001, 'x') "
        "RETURNING id", SUP)
    board = await pool.fetchval("INSERT INTO ck_boards (chat_id, day, slot, task_id, plain) "
                                "VALUES ($1, current_date - 30, 0, 9002, 'x') RETURNING id", SUP)
    data = {"reason": "INTERNAL_ERROR", "rule": "ck.card"}
    await ck.on_protocol("outbox.failed", 9001, data)
    await ck.on_protocol("outbox.failed", 9002, data)
    row = await pool.fetchrow("SELECT card_task, plain, edits FROM ck_cards WHERE id = $1", card)
    assert (row["card_task"], row["plain"], row["edits"]) == (None, None, 1)
    row = await pool.fetchrow("SELECT task_id, plain, attempt FROM ck_boards WHERE id = $1", board)
    assert (row["task_id"], row["plain"], row["attempt"]) == (None, None, 1)
    events = await pool.fetch("SELECT card_id, board_id FROM ck_journal WHERE event = 'not_published' ORDER BY id")
    assert [(r["card_id"], r["board_id"]) for r in events] == [(card, None), (None, board)]
    # The same protocol again: the card waits for another task now, nothing changes.
    await ck.on_protocol("outbox.failed", 9001, data)
    assert await pool.fetchval("SELECT edits FROM ck_cards WHERE id = $1", card) == 1
