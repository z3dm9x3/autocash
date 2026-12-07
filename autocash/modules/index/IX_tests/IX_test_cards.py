"""IX: the cards u / p / g in the group index, the rights, the mark scamer of RM (IX_readme.md, D-IX-1, D-RM-21);
fake Telegram and a real PostgreSQL. Data are written straight into the tables of the modules."""

from __future__ import annotations

from typing import Any

import pytest

from autocash.core.app import App
from autocash.core.config.loader import bare_group_id
from autocash.modules.index.IX_module import IndexModule
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players import players_store
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from autocash.modules.ticket_system.TS_module import TicketSystemModule
from tests.conftest import ACCOUNT, LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import sent_by, started, wait_for

INDEX = -1001000000700
TS_GROUP = -1001000000701
WW = -1001000000702
MANAGER = 7001
SUPPORT = 7002
ADMIN = 7003  # /urole: admin and dev only
VASYA, PETYA, CASHIER = 7101, 7102, 7103


@pytest.fixture
def cfg(config: dict[str, Any]) -> dict[str, Any]:
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {}, "ticket_system": {}, "index": {}}
    return config


async def ix_app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> App:
    fake.add_chat(INDEX, "supergroup", "Index", members=(ACCOUNT,))
    fake.chats[LOGS].members.add(ACCOUNT)
    users = {MANAGER: "manager", ADMIN: "admin", SUPPORT: "support", VASYA: "user_vip", PETYA: "user",
             CASHIER: "casher"}
    app = await started(app_factory(cfg=cfg, modules=[RoleManagerModule(users), PlayersModule(), OrdersModule(),
                                                      TicketSystemModule(), IndexModule()]))
    app.store.directory.set_group(bare_group_id(INDEX), "index")
    await seed(app)
    return app


async def seed(app: App) -> None:
    pool = app.db.pool
    await pool.execute("UPDATE rm_users SET username = 'vasya' WHERE tg_id = $1", VASYA)
    # Vasya: MelID 55 and 67; Petya: 44 and 55 -> one player. The cashier showed MelID 44 too (a staff link).
    for tg, mel in ((VASYA, "55"), (VASYA, "67"), (PETYA, "44"), (PETYA, "55")):
        await players_store.add_link(pool, tg, mel, source="test")
    await pool.execute("INSERT INTO players_links (tg_id, mel_id, state, source) VALUES ($1, '44', 'staff', 'test')",
                       CASHIER)
    for i, (tg, mel, status) in enumerate([(VASYA, "55", "success"), (VASYA, "55", "success"),
                                           (VASYA, "67", "success"), (PETYA, "44", "open")]):
        await pool.execute("INSERT INTO orders_deposits (deposit_id, tg_id, mel_id, status, created_at) "
                           "VALUES ($1, $2, $3, $4, now())", 900 + i, tg, mel, status)
    await pool.execute(
        "INSERT INTO orders_withdrawals (chat_id, msg_id, tg_id, mel_id, result, message_date, fields, source) "
        "VALUES ($1, 1, $2, '55', 'success', now(), '{}', 'test')", WW, VASYA)
    await pool.execute("INSERT INTO orders_kassas (chat_id, title, kassa) VALUES ($1, 'Blade WW', 'Blade')", WW)
    await pool.execute("INSERT INTO orders_requisites (chat_id, msg_id, cashier_tg, cashier_msg, issued_at, source) "
                       "VALUES ($1, 5, $2, 4, now(), 'test')", WW, CASHIER)
    appeal = await pool.fetchval(
        "INSERT INTO ts_appeals (tg_id, account_id, first_msg_id, opened_at, decide_by, last_msg_at) "
        "VALUES ($1, $2, 1, now(), now(), now()) RETURNING id", VASYA, ACCOUNT)
    for n in range(5):
        tid = await pool.fetchval(
            "INSERT INTO ts_tickets (code, appeal_id, tg_id, mel_id, account_id, post_chat, created_at) "
            "VALUES ($1, $2, $3, '55', $4, $5, now() + make_interval(secs => $6)) RETURNING id",
            f"0112-1100{n}-SW", appeal if n == 0 else await pool.fetchval(
                "INSERT INTO ts_appeals (tg_id, account_id, first_msg_id, opened_at, decide_by, last_msg_at, status) "
                "VALUES ($1, $2, 1, now(), now(), now(), 'done') RETURNING id", VASYA, ACCOUNT),
            VASYA, ACCOUNT, TS_GROUP, n)
        if n == 4:  # the newest one was published: a link
            await pool.execute(
                "INSERT INTO outbound_tasks (trace_id, random_id, dedup_key, module, rule, kind, chat_id, text, "
                "status, delivered_msg_id, finished_at, queued_at, expires_at) VALUES (gen_random_uuid(), 1, $1, "
                "'autosup', 'wwticket_post', 'notify', $2, '', "
                "'delivered', 77, now(), now(), now())", f"autosup:wwticket:{tid}:post", TS_GROUP)


async def ask(fake: FakeTelegram, text: str, sender: int = MANAGER) -> str:
    before = len(sent_by(fake, INDEX))
    fake.post(INDEX, sender, text)
    await wait_for(lambda: len(sent_by(fake, INDEX)) > before, what=f"the card {text}")
    return sent_by(fake, INDEX)[-1][1]


async def test_u_by_mel_then_by_tg(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    await ix_app(app_factory, fake, cfg)
    card = (await ask(fake, "u 55")).splitlines()
    pid = card[-1].removeprefix("Мультиаккаунт: ")
    assert card[:6] == ["55", f"@vasya {VASYA}",
                        "Успешных депозитов: 2", "Успешных выводов: 1",
                        "Тикетов: 0112-11004-SW, 0112-11003-SW, 0112-11002-SW и ещё 2", "VIP"]
    assert pid.isdigit()
    msg = [m for m in fake.chats[INDEX].messages if m.text.startswith("55")][-1]
    assert msg.entities and msg.entities[0]["url"] == "https://t.me/c/1000000701/77"
    card = (await ask(fake, f"u {PETYA}")).splitlines()
    assert card[:3] == ["55", str(PETYA), "Успешных депозитов: 2"]  # his MelID with the most deposits
    assert (await ask(fake, "u 999999")).startswith("Не найдено")
    card = (await ask(fake, f"u {CASHIER}")).splitlines()
    assert "Casher Blade" in card


async def test_p_card_scamer_and_its_removal_from_the_whole_player(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ix_app(app_factory, fake, cfg)
    pid = await players_store.player_of(app.db.pool, "mel", "55")
    for arg in (str(pid), "67", str(PETYA)):  # PlayerID, MelID, TGID: the same player
        card = (await ask(fake, f"p {arg}")).splitlines()
        assert card[0] == f"PlayerID {pid}" and card[1] == "Основа: 55"
        assert card[2] == "Использует так же: 67, 44"  # by deposits
        assert card[3] == f"Известен под: @vasya ({VASYA})" and card[4] == f"Так же известен: ({PETYA})"
        assert card[5:] == ["VIP", "Casher Blade"]
    fake.post(INDEX, ADMIN, "/urole 7102 scamer")
    await wait_for(lambda: any("scamer" in t for _, t in sent_by(fake, INDEX)), what="the mark")
    assert "SCAMER!" in await ask(fake, f"p {pid}")
    assert "SCAMER!" not in await ask(fake, "u 55")  # Vasya himself is not marked
    fake.post(INDEX, ADMIN, f"/urole {VASYA} -scamer")  # off on Vasya: off on the whole player
    await wait_for(lambda: any("снята" in t for _, t in sent_by(fake, INDEX)), what="the mark off")
    assert not await app.db.pool.fetchval("SELECT bool_or(scamer) FROM rm_users")
    assert "SCAMER!" not in await ask(fake, f"p {pid}")


async def test_g_card_and_rights(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await ix_app(app_factory, fake, cfg)
    fake.add_chat(WW, "supergroup", "Blade WW", members=(ACCOUNT,))
    app.store.directory.set_group(bare_group_id(WW), "ww")
    await app.db.pool.execute("INSERT INTO rm_groups (group_tg_id, title, role) VALUES (1000000702, 'Blade WW', 'ww')")
    assert (await ask(fake, "g -1001000000702")).splitlines() == ["Blade WW", "1000000702", "Role ww", "Cassa Blade"]
    before = len(sent_by(fake, INDEX))
    fake.post(INDEX, SUPPORT, "u 55")  # support is staff, but below manager: nothing in the chat
    await wait_for(lambda: any("Отказ в правах" in t for _, t in sent_by(fake, LOGS)), what="the refusal")
    assert len(sent_by(fake, INDEX)) == before
