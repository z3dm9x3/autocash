"""orders: cards -> users and players (settle_cards), /dev in logs, the delete of the reply with a fallback account.

The cards are written by orders_apply, as Silent Seeker writes them from Telegram; they follow the real formats
of tests/fixtures/messages/orders_cards.jsonl. Nothing is read from any other database (D-INDEP-1).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from autocash.core.app import App
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.orders.orders_settle import settle_cards
from autocash.modules.players import players_store
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, LOGS, PLAYER, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import ACC2, join_all, sent_by, started, wait_for

DEV = 8002
BOT = 7185799444
KASSA_CHAT = -1001000000101
WW_CHAT = -1001000000102
P1, P2, P3 = 9001, 9002, 9003
CASHIER, CASHIER2, WRITER = 6100, 6200, 6300
NOW = datetime.now(UTC).replace(microsecond=0)


def request(dep: int, tg: int, mel: int, *, user_type: str = "USER", tail: str = "") -> str:
    return (f"[ДЕПОЗИТ ТРЕУГОЛЬНИК]\nDeposit ID: {dep}\nПользователь: @p{tg} ID: {tg}\nТип пользователя: {user_type}\n"
            f"Успешных депозитов: 🟢 0 (всего: 3)\nНомер счёта: {mel}\nСумма пополнения: 5000.00\n"
            f"Метод оплаты: [СБП] [Карты] BLADE [PDF] 3 000 - 500 000\nОператор, выдайте реквизиты!{tail}")


def receipt(dep: int, tg: int, mel: int, tail: str = "") -> str:
    return (f"[ДЕПОЗИТ]\nDeposit ID: {dep}\nПользователь: @p{tg} ID: {tg}\nТип пользователя: USER\n"
            f"Успешных депозитов: 🟢 1\nНомер счёта: {mel}\nСумма пополнения: 5 000.61\n"
            f"Метод оплаты: [СБП] [Карты] BLADE [PDF] 3 000 - 500 000{tail}")


def withdrawal(tg: int, mel: int) -> str:
    return (f"[ВЫВОД]\nПользователь: @p{tg} ID: {tg}\n\nПлатформа: 58\nНомер счёта: {mel}\nКод: Ab1c\n"
            "Сумма вывода: 7 000\nМетод оплаты: СБП Kamelot 💫 1 000 - 3 000 000\nРеквизиты: 79000000000\n"
            "Банк: Т банк\n\n✅ Успех: Операция выполнена успешно")


OK = "\n\n✅ Успех: Операция прошла успешно"
CANCELLED = "\n\n❌ Заявка #{dep} отменена\nИнициатор: пользователь · Причина: Отменена пользователем"

# (chat, text, media)
CARDS: list[tuple[int, str, str | None]] = [
    (KASSA_CHAT, request(101, P1, 111), None),
    (KASSA_CHAT, receipt(101, P1, 111, OK), "MessageMediaDocument"),
    (KASSA_CHAT, request(102, P1, 222, tail=CANCELLED.format(dep=102)), None),
    (KASSA_CHAT, request(103, P2, 222), None),
    (KASSA_CHAT, receipt(103, P2, 222), "MessageMediaDocument"),
    (KASSA_CHAT, request(104, CASHIER, 333), None),  # the cashier made a deposit for a player
    # «Тип пользователя: CASHIER» is a status of the platform: nothing to Autocash (D-ORDERS-10).
    (KASSA_CHAT, request(105, CASHIER2, 444, user_type="CASHIER"), None),
    (WW_CHAT, withdrawal(P1, 111), None),
]


async def write_cards(app: App) -> None:
    """The cards and the kassas as a scan of Telegram leaves them; CASHIER issued a requisite in the kassa group,
    WRITER only wrote there."""
    pool = app.db.pool
    async with pool.acquire() as conn, conn.transaction():
        for i, (chat, text, media) in enumerate(CARDS, 1):
            f = await conn.fetchval("SELECT orders_apply($1, $2, $3, NULL, $4, NULL, $5, $6, 'ss', NULL)",
                                    chat, 100 + i, BOT, NOW - timedelta(hours=1) + timedelta(minutes=i), media, text)
            assert f is not None, text
        await conn.execute("SELECT orders_deposit_recompute(d) FROM unnest($1::bigint[]) d", [101, 102, 103, 104, 105])
        await conn.execute("INSERT INTO orders_kassas (chat_id, title, cards) VALUES ($1, 'Blade Dop', 7), "
                           "($2, 'Kamelot WW', 1)", KASSA_CHAT, WW_CHAT)
        await conn.execute("INSERT INTO orders_kassa_senders (chat_id, tg_id, messages) VALUES ($1, $2, 3), "
                           "($1, $3, 5)", KASSA_CHAT, CASHIER, WRITER)
        issue = [{"msg": 200, "cashier": CASHIER, "cashier_msg": 199, "player": P1, "date": NOW.isoformat()}]
        assert await conn.fetchval("SELECT orders_add_requisites($1, $2::jsonb, 'ss')", KASSA_CHAT,
                                   json.dumps(issue)) == 1
        # The same answer again (a page read twice, a live copy): nothing new.
        assert await conn.fetchval("SELECT orders_add_requisites($1, $2::jsonb, 'live')", KASSA_CHAT,
                                   json.dumps(issue)) == 0


def modules_cfg(config: dict[str, Any]) -> dict[str, Any]:
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {"config": {"delete_after_s": 1}}}
    return config


async def orders_app(app_factory: AppFactory, cfg: dict[str, Any], **kw: Any) -> App:
    modules = [RoleManagerModule({DEV: "dev"}), PlayersModule(), OrdersModule()]
    return await started(app_factory(cfg=cfg, modules=modules, **kw))


async def status(app: App, deposit_id: int) -> str | None:
    value: str | None = await app.db.pool.fetchval("SELECT status FROM orders_deposits WHERE deposit_id = $1",
                                                   deposit_id)
    return value


async def answer(fake: FakeTelegram, text: str, sender: int = DEV, expect: str = "") -> tuple[int, str]:
    """Post a command in logs; the reply (msg id of the command, text of the reply)."""
    before = len(sent_by(fake, LOGS))
    msg = fake.post(LOGS, sender, text)
    await wait_for(lambda: any(expect in t for _, t in sent_by(fake, LOGS)[before:]), what=f"answer to {text}")
    return msg.id_for(ACCOUNT), next(t for _, t in sent_by(fake, LOGS)[before:] if expect in t)


async def test_cards_give_orders_users_and_players(app_factory: AppFactory, fake: FakeTelegram,
                                                   config: dict[str, Any]) -> None:
    app = await orders_app(app_factory, modules_cfg(config))
    pool = app.db.pool
    await write_cards(app)
    assert await status(app, 101) == "success"
    assert await status(app, 102) == "cancelled"
    assert await status(app, 103) == "receipt"
    w = await pool.fetchrow("SELECT * FROM orders_withdrawals")
    assert (w["tg_id"], w["mel_id"], w["result"], w["amount"]) == (P1, "111", "success", 7000)

    svc = next(m for m in app.modules if isinstance(m, OrdersModule)).svc
    res = await settle_cards(svc, "ss", [BOT], author="test")
    # The people of the cards are users (a player is no role, D-RM-18); the cashier issued a requisite.
    roles = {r["tg_id"]: (r["role"], r["source"]) for r in await pool.fetch("SELECT tg_id, role, source FROM rm_users")
             if r["tg_id"] != DEV}
    assert roles == {P1: ("user", "cards"), P2: ("user", "cards"), CASHIER2: ("user", "cards"),
                     CASHIER: ("casher", "requisites")}  # WRITER only wrote in the group: nobody
    assert app.store.directory.user_role(P2) == "user" and app.store.directory.user_role(CASHIER) == "casher"
    assert res["joined"] >= 1 and res["cashiers"] == 1 and res["users"] == 3 and res["cashiers_skipped"] == 0
    cashiers = await pool.fetch("SELECT chat_id, tg_id, issued FROM orders_kassa_cashiers")
    assert [tuple(r) for r in cashiers] == [(KASSA_CHAT, CASHIER, 1)]

    # Players: P1 and P2 share MelID 222; the pair of the cashier joins nothing.
    pid = await players_store.player_of(pool, "tg", P1)
    assert pid is not None and pid == await players_store.player_of(pool, "tg", P2)
    assert await players_store.idents(pool, pid) == {"tg": [str(P1), str(P2)], "mel": ["111", "222"]}
    staff = {(r["tg_id"], r["mel_id"]) for r in await pool.fetch("SELECT * FROM players_links WHERE state = 'staff'")}
    assert staff == {(CASHIER, "333")}
    assert await players_store.player_of(pool, "tg", CASHIER2) is not None
    # A second settle takes only what changed since: nothing.
    again = await settle_cards(svc, "ss", [BOT], author="test")
    assert again["links"] == 0 and not again["roles"]

    # A user with a PlayerID who issues a requisite stays a user: staff only by hand (D-RM-18).
    issue = [{"msg": 300, "cashier": P1, "cashier_msg": 299, "player": P2, "date": NOW.isoformat()}]
    await pool.execute("SELECT orders_add_requisites($1, $2::jsonb, 'ss')", KASSA_CHAT, json.dumps(issue))
    third = await settle_cards(svc, "ss", [BOT], author="test")
    assert third["cashiers_skipped"] == 1 and not third["roles"]
    assert app.store.directory.user_role(P1) == "user"

    # By hand P2 becomes support: his links turn staff, the player keeps its number without him.
    await pool.execute("UPDATE rm_users SET role = 'support' WHERE tg_id = $1", P2)
    app.store.directory.set_user(P2, "support")
    players_mod = next(m for m in app.modules if isinstance(m, PlayersModule))
    await players_mod.periodic()
    assert await players_store.player_of(pool, "tg", P2) is None
    assert await players_store.player_of(pool, "tg", P1) == pid
    assert {r["state"] for r in await pool.fetch("SELECT state FROM players_links WHERE tg_id = $1", P2)} == {"staff"}
    assert await pool.fetchval("SELECT count(*) FROM players WHERE player_id = $1", pid) == 1

    # /dev in logs: the deposits of the whole player, then the command and the reply are deleted.
    fake.chats[LOGS].admins.add(ACCOUNT)
    command_id, text = await answer(fake, "/dev dep player 9001", expect="Депозиты игрока")
    assert "#101" in text and "#102" in text and "#103" in text and "Blade Dop" in text
    reply_id = next(m for a, c, t, m in fake.sent if c == LOGS and t == text)
    await wait_for(lambda: {command_id, reply_id} <= {m for _, c, m in fake.deletes if c == LOGS}, timeout=20,
                   what="the command and the reply deleted")
    _, ww = await answer(fake, "/dev ww mel 111", expect="Выводы MelID 111")
    assert "Kamelot WW" in ww and "7 000" in ww


async def test_a_delete_falls_back_to_another_account_and_fails_only_when_all_failed(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    join_all(fake, ACC2)
    app = await orders_app(app_factory, modules_cfg(config), accounts=(ACCOUNT, ACC2))
    fake.chats[LOGS].admins.add(ACC2)  # only the second account may delete messages of people
    command_id, _ = await answer(fake, "/dev", expect="Команды")
    await wait_for(lambda: (ACC2, LOGS, command_id) in fake.deletes, timeout=20, what="the command deleted by ACC2")

    fake.chats[LOGS].admins.clear()  # nobody may: every account tries once, then the task ends
    command_id, _ = await answer(fake, "/dev", expect="Команды")

    async def failed() -> Any:
        return await app.db.pool.fetchrow(
            "SELECT status, reason_code FROM outbound_tasks WHERE action = 'delete' AND target_msg_id = $1 "
            "AND finished_at IS NOT NULL", command_id)

    await wait_for(failed, timeout=20, what="the delete given up")
    row = await failed()
    assert (row["status"], row["reason_code"]) == ("not_delivered", "DELETE_FAILED")
    tried = await app.db.pool.fetch(
        "SELECT a.account_id FROM outbound_attempts a JOIN outbound_tasks t ON t.id = a.task_id "
        "WHERE t.action = 'delete' AND t.target_msg_id = $1 AND a.result = 'not_deleted'", command_id)
    assert sorted(r["account_id"] for r in tried) == [ACCOUNT, ACC2]
    await wait_for(lambda: any("не удалено" in t for _, t in sent_by(fake, LOGS)), what="the failure in logs")
    assert (ACCOUNT, LOGS, command_id) not in fake.deletes and (ACC2, LOGS, command_id) not in fake.deletes


async def test_dev_needs_rights_and_nothing_else_of_logs_is_read(app_factory: AppFactory, fake: FakeTelegram,
                                                                 config: dict[str, Any]) -> None:
    app = await orders_app(app_factory, modules_cfg(config))
    before = len(sent_by(fake, LOGS))
    fake.post(LOGS, PLAYER, "/dev dep mel 111")  # a user without rights: no answer in the chat
    fake.post(LOGS, DEV, "просто текст в logs")
    await answer(fake, "/dev", expect="Команды:")
    replies = [t for _, t in sent_by(fake, LOGS)[before:] if "Депозит" in t]
    assert replies == []
    assert await app.db.pool.fetchval("SELECT count(*) FROM messages WHERE chat_id = $1 AND msg_type NOT LIKE "
                                      "'command.%'", LOGS) == 0
    assert await app.db.pool.fetchval("SELECT to_regclass('orders_history')") is None  # no reader of an archive
