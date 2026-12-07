"""AS: «проверяю заявку» - the ticket of a withdrawal, the receipts to the player, «Нужны чеки», the proofs (D-AS-11,
D-TS-8) - Autosup, TS, orders and players on the fake Telegram and a real PostgreSQL.

The withdrawal and the deposits are written to orders directly (their intake is tested by orders); their messages
exist in the fake groups, so the forwards can be checked.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from autocash.core.app import App
from autocash.core.config.loader import bare_group_id
from autocash.modules.autosup.AS_module import ASConfig, AutosupModule
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players import players_store
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from autocash.modules.ticket_system import TS_ticket
from autocash.modules.ticket_system.TS_module import TicketSystemModule
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for

BOT = 7185799444
WWG = -1001000000802
DOPG = -1001000000801
TSG = -1001000000803
PLAYER = 9802
MEL = "5550001234"
CASHER = 9803
CONFIRM = ASConfig().ww_confirm_text
REQ = "+7 (900) 000-00-01"


@pytest.fixture
def cfg(config: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    folder = tmp_path / "accounts" / f"acc_{ACCOUNT} test"
    folder.mkdir(parents=True)
    (folder / "account.yaml").write_text('work_hours: "00:00-24:00"\n', encoding="utf-8")
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {},
                         "autosup": {"config": {"default_enabled": True, "ask_amount_date": True, "reply_wait_s": 0.3,
                                                "grace_s": 1.0, "greetings": ["Здравствуйте!"], "open_wait_s": 0.3,
                                                "accounts_dir": str(tmp_path / "accounts")}},
                         "ticket_system": {"config": {"burst_s": 3.0}}}
    return config


async def check_app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> App:
    fake.add_chat(PLAYER, "private", "player", members=(ACCOUNT,))
    fake.add_chat(CASHER, "private", "casher", members=(ACCOUNT,))
    fake.add_chat(WWG, "supergroup", "Hermes Cash WW", members=(ACCOUNT,))
    fake.add_chat(DOPG, "supergroup", "Hermes Cash DOP", members=(ACCOUNT,))
    fake.add_chat(TSG, "supergroup", "tickets", members=(ACCOUNT,))
    rm = RoleManagerModule({PLAYER: "user", CASHER: "casher"})
    app = await started(app_factory(cfg=cfg, modules=[rm, PlayersModule(), OrdersModule(), AutosupModule(),
                                                      TicketSystemModule()]))
    pool = app.db.pool
    await players_store.add_link(pool, PLAYER, MEL, source="test")
    for chat, title, role in ((WWG, "Hermes Cash WW", "ww"), (DOPG, "Hermes Cash DOP", "dop")):
        await pool.execute("INSERT INTO orders_kassas (chat_id, title, kassa, role) VALUES ($1, $2, "
                           "orders_kassa_name($2), $3)", chat, title, role)
    app.store.directory.set_group(bare_group_id(TSG), "ts")
    await pool.execute("UPDATE rm_users SET username = 'cash1' WHERE tg_id = $1", CASHER)
    await pool.execute("INSERT INTO orders_requisites (chat_id, msg_id, cashier_tg, cashier_msg, issued_at, source) "
                       "VALUES ($1, 1, $2, 1, now(), 'test')", DOPG, CASHER)
    return app


async def card(app: App, fake: FakeTelegram, code: str) -> int:
    """A withdrawal with «✅ Успех» made after the update, to the requisite REQ."""
    msg = fake.post(WWG, BOT, f"[ВЫВОД]\nКод: {code}\nРеквизиты: {REQ}")
    await app.db.pool.execute(
        "INSERT INTO orders_withdrawals (chat_id, msg_id, tg_id, mel_id, code, amount, requisites, bank, result, "
        "message_date, fields, source) VALUES ($1, $2, $3, $4, $5, 3000, $6, 'Т банк', 'success', now(), '{}', "
        "'test')", WWG, msg.id_for(0), PLAYER, MEL, code, REQ)
    return msg.id_for(0)


async def paid_deposit(app: App, fake: FakeTelegram, dep: int, amount: int) -> int:
    """A deposit of the same kassa given the requisite after the withdrawal, paid, with a photo receipt."""
    msg = fake.post(DOPG, BOT, f"[ДЕПОЗИТ]\nDeposit ID: {dep}", media_type="photo")
    pool = app.db.pool
    at = datetime.now(UTC) + timedelta(seconds=1)
    await pool.execute(
        "INSERT INTO orders_deposits (deposit_id, chat_id, status, receipt_amount, requisite, requisite_at, "
        "requisite_kind) VALUES ($1, $2, 'success', $3, '89000000001', $4, 'cashier')", dep, DOPG, amount, at)
    await pool.execute(
        "INSERT INTO orders_deposit_messages (chat_id, msg_id, deposit_id, kind, message_date, fields, source, media) "
        "VALUES ($1, $2, $3, 'receipt', $4, '{}', 'test', 'MessageMediaPhoto')", DOPG, msg.id_for(0), dep, at)
    return msg.id_for(0)


async def to_ww2(app: App, fake: FakeTelegram, code: str) -> None:
    fake.post(PLAYER, PLAYER, f"вывод {code} {MEL}")
    await wait_for(lambda: CONFIRM in [t for _, c, t, _ in fake.sent if c == PLAYER], what="W-order: the question")
    fake.post(PLAYER, PLAYER, "да")


def posts(fake: FakeTelegram) -> list[str]:
    return [t for _, c, t, _ in fake.sent if c == TSG]


async def test_paid_deposits_go_to_the_ticket_and_their_receipts_to_the_player(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await check_app(app_factory, fake, cfg)
    await card(app, fake, "Ab1c")
    receipt = await paid_deposit(app, fake, 501, 3000)
    await to_ww2(app, fake, "Ab1c")
    fake.post(PLAYER, ACCOUNT, "Проверяю заявку")  # the operator, through the account
    await wait_for(lambda: posts(fake), what="the ticket in the group ts")
    text = posts(fake)[0]
    for line in (f"MelID: {MEL}", "Amount: 3 000", "Withdraw: Ab1c", "Cassa: Hermes Cash", "Req: 79000000001",
                 "Paid: +", "Match: +", "Match deposit id: 501"):
        assert line in text, (line, text)
    await wait_for(lambda: any(f[1] == PLAYER and f[2:4] == (DOPG, receipt) for f in fake.forwards),
                   what="the receipt to the player")
    ww = await app.db.pool.fetchrow("SELECT * FROM ts_tickets WHERE tg_id = $1", PLAYER)
    assert ww["source"] == "L1 Chat" and ww["vip"] is False and ww["account_id"] == ACCOUNT and not ww["closed"]
    assert TS_ticket.CODE_RX.fullmatch(ww["code"])
    assert await app.db.pool.fetchval("SELECT stage FROM ts_appeals WHERE tg_id = $1", PLAYER) == "W-ticket"
    assert not any(c == WWG for _, c, _, _ in fake.sent)  # no «Нужны чеки»

    # A proof: somebody answers a photo in the group ts with the TicketID.
    photo = fake.post(TSG, 5005, "", media_type="photo")
    fake.post(TSG, 5005, f"это по {ww['code']}", reply_to=photo.id_for(0))
    await wait_for(lambda: any("Proof_check: https://t.me/c/" in t for *_, t in fake.edits), what="the proof shown")
    assert await app.db.pool.fetchval("SELECT kind FROM ts_ticket_proofs") == "proof_check"


async def test_no_deposit_given_the_requisite_asks_the_kassa_for_receipts(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await check_app(app_factory, fake, cfg)
    card_id = await card(app, fake, "Zz9q")
    await to_ww2(app, fake, "Zz9q")
    fake.post(PLAYER, ACCOUNT, "проверяю заявку")
    await wait_for(lambda: any(c == WWG for _, c, _, _ in fake.sent), what="«Нужны чеки»")
    _, _, text, msg_id = next(s for s in fake.sent if s[1] == WWG)
    assert text == f"Нужны чеки Zz9q\n{MEL}\n@cash1"
    reply = next(m for m in fake.chats[WWG].messages if m.ids.get(0) == msg_id)
    assert reply.reply_to == card_id
    await wait_for(lambda: posts(fake), what="the ticket")
    assert "Match: \n" in posts(fake)[0] and "Paid: 0" in posts(fake)[0]
    assert not any(f[1] == PLAYER and f[2] == DOPG for f in fake.forwards)


async def test_the_command_outside_a_ww_ticket_only_tells_logs(app_factory: AppFactory, fake: FakeTelegram,
                                                               cfg: dict[str, Any]) -> None:
    app = await check_app(app_factory, fake, cfg)
    fake.post(PLAYER, ACCOUNT, "проверяю заявку")
    await wait_for(lambda: app.db.pool.fetchval(
        "SELECT count(*) FROM outbound_tasks WHERE text LIKE '[AS]%проверяю заявку%'"), what="the record in logs")
    assert posts(fake) == [] and await app.db.pool.fetchval("SELECT count(*) FROM ts_tickets") == 0


def test_the_ticket_id_follows_the_customers_form() -> None:
    msk = TS_ticket.MSK
    assert TS_ticket.ticket_code(datetime(2026, 12, 1, 12, 49, 25, tzinfo=msk)) == "5112-61249-5W"
    assert TS_ticket.ticket_code(datetime(2026, 5, 27, 9, 59, 22, tzinfo=msk)) == "2705-60959-2W"
    at = datetime(2027, 12, 9, 12, 49, 28, tzinfo=msk)
    assert [TS_ticket.ticket_code(at, n) for n in range(5)] == [
        "5912-71249-8W", "5912-71249-78W", "5912-71249-88W", "5912-71249-98W", "5912-71249-18W"]
    assert TS_ticket.ticket_code(datetime(2026, 12, 1, 9, 0, 3, tzinfo=UTC)) == "5112-61200-3W"  # MSK = UTC+3
