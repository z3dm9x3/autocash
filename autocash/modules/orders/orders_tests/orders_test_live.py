"""orders: the live intake of the groups dop and ww (D-ORDERS-11).

Cards and answers of the bot follow the real formats (tests/fixtures/messages/orders_cards.jsonl,
orders_requisites.jsonl). A group gets the card rules by its Role Manager role only; others are not read.
"""

from __future__ import annotations

from typing import Any

from autocash.core.app import App
from autocash.core.config.loader import bare_group_id
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players import players_store
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import sent_by, started, wait_for

DEV = 8002
BOT = 7185799444
DOP = -1001000000301
WW = -1001000000302
OTHER = -1001000000303  # no role: never read
P1, P2 = 9001, 9002
CASHIER = 6100

KASSA_CARDS = {"rules": [
    {"id": "orders_card", "type": "orders.card",
     "when": {"sender_role": ["kassa_bot"], "text_regex": r"^\s*(\[ДЕПОЗИТ|\[ВЫВОД\]|❌ Заявка #|✅ Депозит принят)"}},
    {"id": "orders_requisite", "type": "orders.requisite",
     "when": {"sender_role": ["kassa_bot"], "source_role": ["dop", "polygon"],
              "text_regex": r"^\s*(Реквизиты успешно отправлены|✅ Реквизиты выданы)"}},
]}


def request(dep: int, tg: int, mel: int) -> str:
    return (f"[ДЕПОЗИТ ТРЕУГОЛЬНИК]\nDeposit ID: {dep}\nПользователь: @p{tg} ID: {tg}\nТип пользователя: USER\n"
            f"Успешных депозитов: 🟢 0 (всего: 3)\nНомер счёта: {mel}\nСумма пополнения: 442.00\n"
            f"Метод оплаты: Hermes Cash СБП/Карты 442 - 442\nОператор, выдайте реквизиты!")


def receipt(dep: int, tg: int, mel: int, tail: str = "") -> str:
    return (f"[ДЕПОЗИТ]\nDeposit ID: {dep}\nПользователь: @p{tg} ID: {tg}\nТип пользователя: USER\n"
            f"Успешных депозитов: 🟢 1\nНомер счёта: {mel}\nСумма пополнения: 442.64\n"
            f"Метод оплаты: Hermes Cash СБП/Карты 442 - 442{tail}")


def sent(tg: int) -> str:
    return (f"Реквизиты успешно отправлены пользователю ID {tg}\n\nПереведите точную сумму\n442 рублей\n\n"
            "Нажмите, чтобы скопировать!\n💳 Реквизиты: +79000000009\n🏦 Банк: т банк\n"
            "📇 ФИО получателя: Не указан\n\n📋 Инструкции:\n• 442\n\nБонус: 0,64 руб\nИтоговая сумма: 442,64 руб")


def withdrawal(tg: int, mel: int) -> str:
    return (f"[ВЫВОД]\nПользователь: @p{tg} ID: {tg}\n\nПлатформа: 58\nНомер счёта: {mel}\nКод: Ab1c\n"
            "Сумма вывода: 7 000\nМетод оплаты: СБП Kamelot 💫 1 000 - 3 000 000\nРеквизиты: 79000000000\n"
            "Банк: Т банк")


def live_cfg(config: dict[str, Any]) -> dict[str, Any]:
    config["templates"]["kassa_cards"] = KASSA_CARDS
    config["defaults"] = {"template_by_role": {"dop": "kassa_cards", "polygon": "kassa_cards", "ww": "kassa_cards"},
                          "senders": {BOT: "kassa_bot"}}
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {"config": {"bots": [BOT]}}}
    return config


async def live_app(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> App:
    for chat, title in ((DOP, "Hermes Cash DOP"), (WW, "Hermes Cash WW"), (OTHER, "Hermes Cash Dop old")):
        fake.add_chat(chat, "supergroup", title, members=(ACCOUNT,))
    app = await started(app_factory(cfg=live_cfg(config),
                                    modules=[RoleManagerModule({DEV: "dev"}), PlayersModule(), OrdersModule()]))
    for chat, role, title in ((DOP, "dop", "Hermes Cash DOP"), (WW, "ww", "Hermes Cash WW")):
        await app.db.pool.execute("INSERT INTO rm_groups (group_tg_id, title, role) VALUES ($1, $2, $3)",
                                  bare_group_id(chat), title, role)
        app.store.directory.set_group(bare_group_id(chat), role)
    return app


async def deposit(app: App, dep: int) -> Any:
    return await app.db.pool.fetchrow("SELECT * FROM orders_deposits WHERE deposit_id = $1", dep)


async def test_the_new_form_of_the_ids_goes_to_the_right_columns(app_factory: AppFactory, fake: FakeTelegram,
                                                                config: dict[str, Any]) -> None:
    """D-ORDERS-12: «TG: <TGID>» and «ID: <MelID>» (2026-11-26): the user is the TGID, the pair is TGID - MelID, the
    requisite answer «пользователю TG <TGID>» finds its deposit."""
    app = await live_app(app_factory, fake, config)
    pool = app.db.pool
    new_request = (f"[ДЕПОЗИТ ТРЕУГОЛЬНИК]\nDeposit ID: 501\nПользователь: @p{P1} TG: {P1}\nТип пользователя: USER\n"
                   f"Успешных депозитов: 🟠 3 (всего: 5)\nID: 777777\nСумма пополнения: 442.00\n"
                   f"Метод оплаты: Hermes Cash СБП/Карты 442 - 442\nОператор, выдайте реквизиты!")
    new_withdrawal = (f"[ВЫВОД]\nПользователь: @p{P2} TG: {P2}\n\nПлатформа: 58\nID: 888888\nКод: Ab1c\n"
                      "Сумма вывода: 7 000\nМетод оплаты: СБП Kamelot 💫 1 000 - 3 000 000\nРеквизиты: 79000000000\n"
                      "Банк: Т банк")
    card = fake.post(DOP, BOT, new_request)
    fake.post(WW, BOT, new_withdrawal)
    answer = fake.post(DOP, CASHIER, "+79000000009\nт банк\n442", reply_to=card.id_for(ACCOUNT))
    fake.post(DOP, BOT, sent(P1).replace(f"ID {P1}", f"TG {P1}"), reply_to=answer.id_for(ACCOUNT))

    async def done() -> bool:
        d = await deposit(app, 501)
        return d is not None and d["requisites"] == 1 and bool(
            await pool.fetchval("SELECT count(*) FROM orders_withdrawals WHERE chat_id = $1", WW))

    await wait_for(done, what="the cards of the new form")
    d = await deposit(app, 501)
    assert (d["tg_id"], d["mel_id"]) == (P1, "777777")
    w = await pool.fetchrow("SELECT tg_id, mel_id, code FROM orders_withdrawals WHERE chat_id = $1", WW)
    assert tuple(w) == (P2, "888888", "Ab1c")
    assert await pool.fetchval("SELECT player_tg FROM orders_requisites") == P1
    # Users are the TGIDs (not the MelIDs); the pairs are in the players.
    assert {r["tg_id"] for r in await pool.fetch("SELECT tg_id FROM rm_users WHERE source = 'cards'")} == {P1, P2}
    assert await players_store.mels_of_tg(pool, P1) == ["777777"]
    assert await players_store.mels_of_tg(pool, P2) == ["888888"]


async def test_cards_and_requisites_go_to_orders_as_they_come(app_factory: AppFactory, fake: FakeTelegram,
                                                              config: dict[str, Any]) -> None:
    app = await live_app(app_factory, fake, config)
    pool = app.db.pool

    # A request, the cashier's requisite as a reply to it, the bot's answer to the cashier.
    card = fake.post(DOP, BOT, request(301, P1, 111))
    fake.post(OTHER, BOT, request(399, P1, 111))  # a group without a role: not read
    fake.post(DOP, BOT, request(398, P2, 222), forwarded=True)  # a copy: not a card
    answer = fake.post(DOP, CASHIER, "+79000000009\nт банк\n442", reply_to=card.id_for(ACCOUNT))
    fake.post(DOP, BOT, sent(P1), reply_to=answer.id_for(ACCOUNT))

    async def issued() -> bool:
        d = await deposit(app, 301)
        return d is not None and d["requisites"] == 1

    await wait_for(issued, what="the requisite of the deposit")
    d = await deposit(app, 301)
    assert (d["status"], d["tg_id"], d["mel_id"], d["amount"]) == ("open", P1, "111", 442)
    assert (d["requisite"], d["requisite_bank"], d["requisite_name"], d["requisite_kind"]) == (
        "+79000000009", "т банк", None, "cashier")
    assert (d["cashier_tg"], float(d["bonus"]), float(d["total_amount"])) == (CASHIER, 0.64, 442.64)
    assert await deposit(app, 399) is None and await deposit(app, 398) is None
    assert "user_type" not in dict(d)

    # The cashier: casher of the kassa (he has no PlayerID), told to logs; the person of the card: a user with a
    # PlayerID at once.
    # The role is given right after the requisite is written: wait for it, not assert at once.
    await wait_for(lambda: app.store.directory.user_role(CASHIER) == "casher", what="the role casher")
    await wait_for(lambda: any(f"ассир {CASHIER}" in t for _, t in sent_by(fake, LOGS)), what="the cashier in logs")
    row = await pool.fetchrow("SELECT role, source FROM rm_users WHERE tg_id = $1", P1)
    assert tuple(row) == ("user", "cards")
    assert await players_store.player_of(pool, "tg", P1) is not None
    cashiers = await pool.fetch("SELECT kassa, tg_id, issued FROM orders_kassa_cashiers")
    assert [tuple(r) for r in cashiers] == [("Hermes Cash", CASHIER, 1)]

    # The receipt with its file, then its final by an edit of the bot.
    check = fake.post(DOP, BOT, receipt(301, P1, 111), media_type="pdf", file_name="receipt_25.11.2026.pdf")

    async def status(want: str) -> bool:
        d = await deposit(app, 301)
        return d is not None and d["status"] == want

    await wait_for(lambda: status("receipt"), what="the receipt")
    fake.edit(check, receipt(301, P1, 111, "\n\n✅ Успех: Операция прошла успешно"))
    await wait_for(lambda: status("success"), what="the final by an edit")
    d = await deposit(app, 301)
    assert (d["receipt_file"], float(d["receipt_amount"]), d["requisite"]) == (
        "receipt_25.11.2026.pdf", 442.64, "+79000000009")

    # Top Pay: the bot answers the request card itself - a requisite without a cashier.
    top = fake.post(DOP, BOT, request(302, P2, 222))
    fake.post(DOP, BOT, f"✅ Реквизиты выданы\n💳 AlfaBank •••• 0471 / —\nTG: {P2}", reply_to=top.id_for(ACCOUNT))

    async def top_issued() -> bool:
        d = await deposit(app, 302)
        return d is not None and d["requisites"] == 1

    await wait_for(top_issued, what="the Top Pay requisite")
    d = await deposit(app, 302)
    assert (d["requisite"], d["requisite_bank"], d["requisite_kind"], d["cashier_tg"]) == (
        "•••• 0471", "AlfaBank", "integration", None)

    # A withdrawal in the WW group.
    fake.post(WW, BOT, withdrawal(P1, 111))

    async def ww() -> bool:
        return bool(await pool.fetchval("SELECT count(*) FROM orders_withdrawals WHERE chat_id = $1", WW))

    await wait_for(ww, what="the withdrawal")
    assert {r["source"] for r in await pool.fetch("SELECT source FROM orders_deposit_messages")} == {"live"}
    assert sent_by(fake, DOP) == [] and sent_by(fake, WW) == []  # the kassa groups get nothing


async def test_a_requisite_in_a_group_of_polygon_gives_casher_polygon_and_his_links_join(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    """D-RM-22: a person who is no personnel and gives a requisite in a group of Polygon becomes casher_polygon even
    with a PlayerID; his pairs stay active links of players (a casher's pairs are staff links)."""
    poly = -1001000000304
    app = await live_app(app_factory, fake, config)
    fake.add_chat(poly, "supergroup", "Полигон Blue DOP", members=(ACCOUNT,))
    await app.db.pool.execute("INSERT INTO rm_groups (group_tg_id, title, role) VALUES ($1, 'Полигон Blue DOP', "
                              "'polygon')", bare_group_id(poly))
    app.store.directory.set_group(bare_group_id(poly), "polygon")
    pool = app.db.pool
    # The cashier was a player first: a card of his own.
    fake.post(DOP, BOT, request(601, CASHIER, 555))
    await wait_for(lambda: players_store.player_of(pool, "tg", CASHIER), what="the cashier as a player")
    card = fake.post(poly, BOT, request(602, P1, 111))
    answer = fake.post(poly, CASHIER, "+79000000009\nт банк\n442", reply_to=card.id_for(ACCOUNT))
    fake.post(poly, BOT, sent(P1), reply_to=answer.id_for(ACCOUNT))
    await wait_for(lambda: app.store.directory.user_role(CASHIER) == "casher_polygon", what="casher_polygon")
    assert await pool.fetchval("SELECT state FROM players_links WHERE tg_id = $1", CASHIER) == "active"
    await app.modules[[m.name for m in app.modules].index("players")].periodic()
    assert await pool.fetchval("SELECT state FROM players_links WHERE tg_id = $1", CASHIER) == "active"
