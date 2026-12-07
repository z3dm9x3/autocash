"""SS: /ss scan reads the whole history of the DOP / WW groups into orders, quietly (SS_readme.md, D-SS-1..6).

The cards follow the real formats of tests/fixtures/messages/orders_cards.jsonl (as the tests of orders).
"""

from __future__ import annotations

import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

from autocash.core.app import App
from autocash.core.telegram.api import FloodWait, RawEvent
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from autocash.modules.silent_seeker import SS_memory
from autocash.modules.silent_seeker.SS_check import check_due
from autocash.modules.silent_seeker.SS_module import SilentSeekerModule, SSConfig
from autocash.modules.silent_seeker.SS_scanner import Scanner, classify, is_card
from tests.conftest import ACCOUNT, LOGS, PLAYER, AppFactory
from tests.fake_telegram.server import FakeMessage, FakeTelegram
from tests.helpers import sent_by, started, wait_for

DEV = 8002
BOT = 7185799444
DOP = -1001000000201  # a supergroup: "Blade Dop"
WW = -4000000202  # a basic group: "Kamelot WW" (message ids of its own per account)
OTHER = -1001000000203  # neither DOP nor WW: never read
P1, P2 = 9001, 9002
ACC2 = 222  # a second account of the pool
OLD = -4000000301  # a basic group (the ids of its messages are the account's own): "Old Dop"
OLDS = -1001000000302  # a supergroup: "Old Dop SG"
MSK = ZoneInfo("Europe/Moscow")
CASHIER = 6100
T0 = datetime.now(UTC).replace(microsecond=0) - timedelta(days=30)


def request(dep: int, tg: int, mel: int, tail: str = "") -> str:
    return (f"[ДЕПОЗИТ ТРЕУГОЛЬНИК]\nDeposit ID: {dep}\nПользователь: @p{tg} ID: {tg}\nТип пользователя: USER\n"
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


def history(fake: FakeTelegram) -> None:
    """The chats and their past: written before the app starts, so only a scan of the history can see it."""
    fake.add_chat(DOP, "supergroup", "Blade Dop", members=(ACCOUNT,))
    fake.add_chat(WW, "group", "Kamelot WW", members=(ACCOUNT,))
    fake.add_chat(OTHER, "supergroup", "Народный чат", members=(ACCOUNT,))
    n = iter(range(1000))

    def at() -> datetime:
        return T0 + timedelta(minutes=next(n))

    fake.post(DOP, BOT, request(201, P1, 111), date=at())
    req = fake.post(DOP, CASHIER, "+79000000000\nСбер\nИванов И И", date=at())
    # The bot answers the requisite: its sender is the cashier of the kassa (D-ORDERS-10).
    fake.post(DOP, BOT, f"Реквизиты успешно отправлены пользователю ID {P1}", date=at(),
              reply_to=req.id_for(ACCOUNT))
    fake.post(DOP, BOT, receipt(201, P1, 111, OK), date=at(), media_type="pdf", file_name="receipt_20.11.2026.pdf")
    fake.post(DOP, BOT, request(202, P2, 222, tail=CANCELLED.format(dep=202)), date=at())
    fake.post(DOP, BOT, request(203, P2, 333), date=at(), forwarded=True)  # a forwarded copy: not a card here
    fake.post(DOP, PLAYER, "[ДЕПОЗИТ ТРЕУГОЛЬНИК] — так выглядит заявка?", date=at())  # not the bot
    for i in range(5):
        fake.post(DOP, CASHIER, f"принято {i}", date=at())
    fake.post(WW, BOT, withdrawal(P1, 111), date=at())
    fake.post(WW, CASHIER, receipt(201, P1, 111, OK), date=at(), forwarded=True)  # a check of a payout
    fake.post(OTHER, BOT, request(299, P1, 111), date=at())


def ss_cfg(config: dict[str, Any], **ss: Any) -> dict[str, Any]:
    # The tests run without the read budget of the Outbox: the tempo of SS is then its floor `min_interval_s`.
    config["outbox"]["antiflood"]["user"]["reads_per_minute"] = 0
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {"config": {"history": {"enabled": False}}},
                         "silent_seeker": {"config": {"page": 2, "min_interval_s": 0.01, "bots": [BOT],
                                                      "error_pause_s": 0.2, "check_enabled": False,
                                                      "memory_dir": tempfile.mkdtemp(prefix="ss_memory_"), **ss}}}
    return config


async def ss_app(app_factory: AppFactory, cfg: dict[str, Any]) -> App:
    modules = [RoleManagerModule({DEV: "dev"}), PlayersModule(), OrdersModule(), SilentSeekerModule()]
    return await started(app_factory(cfg=cfg, modules=modules))


async def ask(fake: FakeTelegram, text: str, expect: str, sender: int = DEV) -> str:
    before = len(sent_by(fake, LOGS))
    fake.post(LOGS, sender, text)
    await wait_for(lambda: any(expect in t for _, t in sent_by(fake, LOGS)[before:]), timeout=30,
                   what=f"answer to {text}")
    return next(t for _, t in sent_by(fake, LOGS)[before:] if expect in t)


async def run_state(app: App) -> str | None:
    value: str | None = await app.db.pool.fetchval("SELECT state FROM ss_runs ORDER BY run_id DESC LIMIT 1")
    return value


async def status(app: App, deposit_id: int) -> str | None:
    value: str | None = await app.db.pool.fetchval("SELECT status FROM orders_deposits WHERE deposit_id = $1",
                                                   deposit_id)
    return value


async def test_scan_reads_the_whole_history_of_dop_and_ww_into_orders(app_factory: AppFactory, fake: FakeTelegram,
                                                                      config: dict[str, Any]) -> None:
    history(fake)
    app = await ss_app(app_factory, ss_cfg(config))
    pool = app.db.pool

    fake.post(LOGS, PLAYER, "/ss scan")  # a user without rights: nothing in the chat, nothing starts
    text = await ask(fake, "/ss scan", "начато")
    assert "чатов 2 (DOP 1, WW 1)" in text

    async def done() -> bool:
        return await run_state(app) == "done"

    await wait_for(done, timeout=60, what="the scan")
    assert await status(app, 201) == "success"
    assert await status(app, 202) == "cancelled"
    assert await status(app, 203) is None  # the forwarded copy
    assert await status(app, 299) is None  # the other chat is not read
    w = await pool.fetchrow("SELECT * FROM orders_withdrawals")
    assert (w["chat_id"], w["tg_id"], w["mel_id"], w["result"], w["amount"]) == (WW, P1, "111", "success", 7000)
    assert await pool.fetchval("SELECT count(*) FROM orders_deposit_messages WHERE chat_id = $1", WW) == 0
    assert {r["source"] for r in await pool.fetch("SELECT source FROM orders_deposit_messages")} == {"ss"}
    chats = {r["chat_id"]: r for r in await pool.fetch("SELECT * FROM ss_chats")}
    assert set(chats) == {DOP, WW} and {c["state"] for c in chats.values()} == {"done"}
    assert chats[DOP]["messages"] == 12 and chats[DOP]["cards"] == 3
    # The coverage: the dates of the oldest and the newest message read (D-SS-10), whichever account read them.
    assert chats[DOP]["covered_from"] == T0 and chats[DOP]["covered_to"] == T0 + timedelta(minutes=11)
    kassa = await pool.fetchrow("SELECT title, kassa, role FROM orders_kassas WHERE chat_id = $1", DOP)
    assert tuple(kassa) == ("Blade Dop", "Blade", "dop")
    assert await pool.fetchval("SELECT kassa FROM orders_kassas WHERE chat_id = $1", WW) == "Kamelot"
    # The file of the receipt is kept with its card and with the deposit; a request has no attachment.
    files = {r["kind"]: (r["media"], r["file_name"]) for r in await pool.fetch(
        "SELECT kind, media, file_name FROM orders_deposit_messages WHERE deposit_id = 201")}
    assert files == {"request": (None, None), "receipt": ("MessageMediaDocument", "receipt_20.11.2026.pdf")}
    dep = await pool.fetchrow("SELECT receipt_media, receipt_file FROM orders_deposits WHERE deposit_id = 201")
    assert tuple(dep) == ("MessageMediaDocument", "receipt_20.11.2026.pdf")

    # Roles and pairs as orders gives them; the end is told to logs; the kassa groups get nothing.
    await wait_for(lambda: any("Сканирование #1 завершено" in t for _, t in sent_by(fake, LOGS)),
                   what="the summary in logs")
    assert app.store.directory.user_role(P1) == "user"  # a person of the cards: a user (D-RM-18)
    assert await app.db.pool.fetchval("SELECT source FROM rm_users WHERE tg_id = $1", P1) == "cards"
    # The cashier issued a requisite (the bot answered it): casher of the kassa. Writing alone makes no one staff.
    assert app.store.directory.user_role(CASHIER) == "casher"
    assert app.store.directory.user_role(PLAYER) != "casher"
    cashiers = await pool.fetch("SELECT kassa, chat_id, tg_id, issued FROM orders_kassa_cashiers")
    assert [tuple(r) for r in cashiers] == [("Blade", DOP, CASHIER, 1)]
    assert await pool.fetchval("SELECT player_tg FROM orders_requisites") == P1
    assert await pool.fetchval("SELECT messages FROM orders_kassa_senders WHERE chat_id = $1 AND tg_id = $2",
                               DOP, CASHIER) == 6

    assert sent_by(fake, DOP) == [] and sent_by(fake, WW) == []
    assert "завершено" in await ask(fake, "/ss", "SS: сканирование #1")

    # A second /ss scan goes on from where the first stopped: only what is new (and open cards) is read.
    fake.post(DOP, BOT, request(204, P2, 444))
    await ask(fake, "/ss scan", "начато")
    await wait_for(done, timeout=60, what="the second scan")
    assert await status(app, 204) == "open"
    second = await pool.fetchrow("SELECT * FROM ss_runs WHERE run_id = 2")
    assert second["messages"] == 1  # the new request only: the cards of 30 days ago are closed or too old


async def test_flood_wait_rests_the_account_and_stop_keeps_the_progress(app_factory: AppFactory, fake: FakeTelegram,
                                                                       config: dict[str, Any]) -> None:
    history(fake)
    app = await ss_app(app_factory, ss_cfg(config, page=1, min_interval_s=0.15, flood_extra=1.0))
    pool = app.db.pool
    module = next(m for m in app.modules if isinstance(m, SilentSeekerModule))
    fake.fail_next(ACCOUNT, FloodWait(0.3), method="getHistory")
    await ask(fake, "/ss scan", "начато")
    assert "уже идёт" in await ask(fake, "/ss scan", "уже идёт")

    async def some() -> bool:
        return bool(await pool.fetchval("SELECT max(last_msg_id) > 2 FROM ss_chats"))

    await wait_for(some, timeout=30, what="a few pages")
    assert module.scanner.slow.get(ACCOUNT, 1.0) == 2.0  # the tempo of SS on the account was halved
    assert "остановлено" in await ask(fake, "/ss stop", "остановлено")
    assert await run_state(app) == "stopped"
    kept = await pool.fetchval("SELECT sum(last_msg_id) FROM ss_chats")
    assert kept > 0

    await ask(fake, "/ss scan", "начато")  # goes on from the stored progress

    async def done() -> bool:
        return await run_state(app) == "done"

    await wait_for(done, timeout=60, what="the continued scan")
    assert await status(app, 201) == "success" and await status(app, 202) == "cancelled"
    floods = await pool.fetchval("SELECT sum(floods) FROM ss_runs")
    assert floods == 1
    assert await pool.fetchval("SELECT count(*) FROM orders_deposit_messages") == 3


async def test_the_memory_survives_a_restart_and_the_answer_after_it_gets_its_cashier(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    """D-SS-8: the cashier's message is on the last page before the restart, the bot's answer on the first one
    after it; the memory is read back from its file, so the requisite still gets its cashier."""
    history(fake)
    cfg = ss_cfg(config, min_interval_s=1.0)  # page 1 of DOP: the request and the cashier; page 2: the answer
    app = await ss_app(app_factory, cfg)
    pool = app.db.pool
    module = next(m for m in app.modules if isinstance(m, SilentSeekerModule))
    base = Path(cfg["modules"]["silent_seeker"]["config"]["memory_dir"])
    await module.run(["scan"], DEV)

    async def first_page() -> bool:
        return bool(await pool.fetchval("SELECT last_msg_id >= 2 FROM ss_chats WHERE chat_id = $1", DOP))

    await wait_for(first_page, timeout=30, what="the first page of DOP")
    await module.scanner.stop()
    assert await pool.fetchval("SELECT last_msg_id FROM ss_chats WHERE chat_id = $1", DOP) == 2
    assert (base / f"SS_memory_{DOP}.json").is_file()
    module.scanner = Scanner(module)  # a new process: nothing in memory
    await module.run(["scan"], DEV)

    async def done() -> bool:
        return await run_state(app) == "done"

    await wait_for(done, timeout=60, what="the scan after the restart")
    assert await pool.fetchval("SELECT cashier_tg FROM orders_requisites") == CASHIER
    assert not (base / f"SS_memory_{DOP}.json").exists()  # read to the end: the file is removed


def test_the_memory_file_of_a_chat(tmp_path: Path) -> None:
    recent = {5: (6100, None), 7: (9001, 5)}
    SS_memory.save(tmp_path, DOP, ACCOUNT, 7, recent)
    assert SS_memory.load(tmp_path, DOP, None, basic=False) == recent  # a supergroup: any account
    SS_memory.save(tmp_path, WW, ACCOUNT, 7, recent)
    assert SS_memory.load(tmp_path, WW, ACCOUNT, basic=True) == recent
    assert SS_memory.load(tmp_path, WW, 999, basic=True) == {}  # a basic group: ids of another account
    (tmp_path / f"SS_memory_{DOP}.json").write_text("{broken", encoding="utf-8")
    assert SS_memory.load(tmp_path, DOP, None, basic=False) == {}
    SS_memory.drop(tmp_path)
    assert list(tmp_path.glob("SS_memory_*")) == []


async def test_a_queued_run_starts_without_a_command(app_factory: AppFactory, fake: FakeTelegram,
                                                     config: dict[str, Any]) -> None:
    """SS_cli scan queues a run in the database; the running app starts it as /ss scan would."""
    history(fake)
    app = await ss_app(app_factory, ss_cfg(config))
    pool = app.db.pool
    module = next(m for m in app.modules if isinstance(m, SilentSeekerModule))
    module.scanner.queue_at = float("-inf")
    await pool.execute("INSERT INTO ss_runs (state, mode) VALUES ('queued', 'resume')")

    async def done() -> bool:
        return await run_state(app) == "done"

    await wait_for(done, timeout=60, what="the queued scan")
    assert await status(app, 201) == "success"
    assert await pool.fetchval("SELECT chats FROM ss_runs WHERE run_id = 1") == 2
    assert sent_by(fake, DOP) == [] and sent_by(fake, WW) == []


async def test_kassa_names_from_the_titles_of_their_groups(app_factory: AppFactory, fake: FakeTelegram,
                                                           config: dict[str, Any]) -> None:
    app = await ss_app(app_factory, ss_cfg(config))
    names = {t: await app.db.pool.fetchval("SELECT orders_kassa_name($1)", t) for t in (
        "RedWine Cash DOP", "RedWine Cash WW", "Wolf CASH (DOP)", "Выводы Pulpy", "Premier Withdraw",
        "Trust Pay DOP #1", "❌Kamelot WW", "Blade Dop", "BlackSea DOP ПОЛИГОН", "Народный чат")}
    assert names == {"RedWine Cash DOP": "RedWine Cash", "RedWine Cash WW": "RedWine Cash",
                     "Wolf CASH (DOP)": "Wolf CASH", "Выводы Pulpy": "Pulpy", "Premier Withdraw": "Premier",
                     "Trust Pay DOP #1": "Trust Pay #1", "❌Kamelot WW": "Kamelot", "Blade Dop": "Blade",
                     "BlackSea DOP ПОЛИГОН": "BlackSea ПОЛИГОН", "Народный чат": "Народный чат"}


def test_what_is_scanned_and_what_is_a_card() -> None:
    cfg = SSConfig()
    assert classify("Blade Dop", None, cfg) == "dop"
    assert classify("Kamelot WW", None, cfg) == "ww"
    assert classify("Premier Withdraw", None, cfg) == "ww"
    assert classify("Выводы Monetra", None, cfg) == "ww"
    assert classify("Народный чат", None, cfg) is None
    assert classify("Что угодно", "ww", cfg) == "ww"  # the role of Role Manager wins over the title
    assert classify("Blade Dop", "tech", cfg) is None
    bots = {BOT}
    card = RawEvent(kind="new", account_id=1, msg_id=1, chat_id=DOP, sender_id=BOT,
                    text="**[ВЫВОД]**\nПользователь: @p ID: 1", plain="[ВЫВОД]\nПользователь: @p ID: 1")
    assert is_card(card, bots)  # the plain text counts, not the markdown
    assert not is_card(RawEvent(kind="new", account_id=1, msg_id=2, chat_id=DOP, sender_id=BOT, text="[ВЫВОД]",
                                forwarded=True), bots)
    assert not is_card(RawEvent(kind="new", account_id=1, msg_id=3, chat_id=DOP, sender_id=PLAYER, text="[ВЫВОД]"),
                       bots)


def test_the_tempo_is_30_percent_of_the_standard_read_limit() -> None:
    def scanner(rate: float, reads: int) -> Scanner:
        conf = SimpleNamespace(pool=SimpleNamespace(api_rate_per_s={"user": rate}),
                               outbox=SimpleNamespace(antiflood={"user": SimpleNamespace(reads_per_minute=reads)}))
        module = SimpleNamespace(svc=SimpleNamespace(runtime=lambda: SimpleNamespace(config=conf)))
        return Scanner(module)  # type: ignore[arg-type]

    cfg = SSConfig()
    assert abs(scanner(1.0, 20).base_interval(cfg) - 10.0) < 1e-9  # 30 % of 20 reads a minute: one in 10 s
    assert abs(scanner(0.5, 0).base_interval(cfg) - 1 / 0.15) < 1e-9  # only the API tempo is set
    assert scanner(0, 0).base_interval(cfg) == cfg.min_interval_s
    s = scanner(1.0, 20)
    s.slow[1], s.flood_at[1] = 4.0, time.monotonic()
    assert abs(s.interval(1, cfg) - 40.0) < 1e-9


async def test_scan_by_roles_reads_only_the_groups_of_those_roles(app_factory: AppFactory, fake: FakeTelegram,
                                                                  config: dict[str, Any]) -> None:
    history(fake)
    app = await ss_app(app_factory, ss_cfg(config))
    pool = app.db.pool
    assert "неизвестно: foo" in await ask(fake, "/ss scan foo", "Формат")

    async def done() -> bool:
        return await run_state(app) == "done"

    assert "чатов 1 (DOP 1)" in await ask(fake, "/ss scan dop", "начато")
    await wait_for(done, timeout=60, what="the scan of DOP")
    assert {r["chat_id"] for r in await pool.fetch("SELECT chat_id FROM ss_chats")} == {DOP}
    assert await pool.fetchval("SELECT count(*) FROM orders_withdrawals") == 0  # the WW group was not read
    assert await pool.fetchval("SELECT roles FROM ss_runs WHERE run_id = 1") == ["dop"]
    assert "чатов 1 (WW 1)" in await ask(fake, "/ss scan ww", "начато")
    await wait_for(lambda: _both(app), timeout=60, what="the scan of WW")
    assert await pool.fetchval("SELECT count(*) FROM orders_withdrawals") == 1


async def _both(app: App) -> bool:
    return await run_state(app) == "done" and await app.db.pool.fetchval("SELECT count(*) FROM ss_chats") == 2


async def _second_account(app: App, fake: FakeTelegram, module: SilentSeekerModule) -> None:
    await app.pool.add(fake.client(ACC2), "second", announce=True)
    await wait_for(lambda: ACC2 in module.svc.chats().get(OLD, ([], None))[0] and ACC2 in module.svc.accounts(),
                   what="the second account in the chat")


async def test_the_check_finds_older_messages_and_they_are_read_back(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    """D-SS-10: the border is a date. Messages older than the covered stretch appear (an account that sees an older
    history, history that was hidden): the check finds them with one request per chat, the reading back reads them up
    to the old border; a second check is quiet."""
    fake.add_chat(OLDS, "supergroup", "Old Dop SG", members=(ACCOUNT,))
    fake.chats[OLDS].next_id = 2  # the id 1 is left for the old message
    fake.post(OLDS, BOT, request(702, P2, 222), date=T0)
    app = await ss_app(app_factory, ss_cfg(config, check_per_minute=6000, back_night_until="23:59"))
    pool = app.db.pool
    module = next(m for m in app.modules if isinstance(m, SilentSeekerModule))

    async def done() -> bool:
        return await run_state(app) == "done"

    await ask(fake, "/ss scan", "начато")
    await wait_for(done, timeout=60, what="the first scan")
    border = await pool.fetchrow("SELECT covered_from, older_from FROM ss_chats WHERE chat_id = $1", OLDS)
    assert border["covered_from"] == T0 and border["older_from"] is None
    old_at = T0 - timedelta(days=10)
    fake.chats[OLDS].messages.append(FakeMessage(OLDS, BOT, request(701, P1, 111), old_at, {0: 1}))  # shows up now
    before = fake.calls["getHistory"]
    res = await module.checker.run(module.cfg())
    assert fake.calls["getHistory"] - before == 1 and res["probes"] == 1  # one request per account and chat
    assert next(iter(res["found"].values())).startswith("Old Dop SG")
    await wait_for(lambda: _told(fake, "Дочитывание назад #2 начато — чатов 1"), what="the start of the reading back")
    texts = [t for _, t in sent_by(fake, LOGS)]
    assert any("Проверка границ начата — чатов 1, аккаунтов 1" in t for t in texts)
    assert any("Проверка границ завершена" in t and "найдены в 1 чатах (Old Dop SG" in t for t in texts)
    marked = await pool.fetchrow("SELECT older_from, older_account FROM ss_chats WHERE chat_id = $1", OLDS)
    assert marked["older_from"] == old_at and marked["older_account"] == ACCOUNT

    await wait_for(done, timeout=60, what="the reading back")
    assert await pool.fetchval("SELECT kind FROM ss_runs WHERE run_id = 2") == "back"
    assert await status(app, 701) == "open"  # the older request is in
    border = await pool.fetchrow("SELECT covered_from, older_from, back_msg_id, state FROM ss_chats WHERE chat_id = $1",
                                 OLDS)
    assert (border["covered_from"], border["older_from"], border["back_msg_id"], border["state"]) == (
        old_at, None, 0, "done")
    await wait_for(lambda: _told(fake, "Дочитывание назад (старше прежней границы) #2 завершено"),
                   what="the end in logs")

    again = await module.checker.run(module.cfg())  # nothing new: quiet, no run
    assert again["found"] == {} and await pool.fetchval("SELECT count(*) FROM ss_runs") == 2
    assert await pool.fetchval("SELECT count(*) FROM ss_checks WHERE state = 'done'") == 2


async def test_the_check_sees_past_the_service_messages_of_a_group(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    """A group begins with service messages (created, joined) which the history drops: the one request of the check
    still finds the first ordinary message and sets the border of a chat that had none (found on 2026-12-01: with
    one message asked, 142 of 189 chats got no border)."""
    fake.add_chat(OLDS, "supergroup", "Service Dop SG", members=(ACCOUNT,))
    for i in range(3):  # the group was created, two users joined
        fake.chats[OLDS].messages.append(FakeMessage(OLDS, None, "", T0 - timedelta(days=30 - i), {0: i + 1},
                                                     service=True))
    fake.chats[OLDS].next_id = 4
    fake.post(OLDS, BOT, request(703, P1, 111), date=T0)
    app = await ss_app(app_factory, ss_cfg(config, check_per_minute=6000))
    pool = app.db.pool
    module = next(m for m in app.modules if isinstance(m, SilentSeekerModule))
    await ask(fake, "/ss scan", "начато")
    await wait_for(lambda: _done(app), timeout=60, what="the scan")
    await pool.execute("UPDATE ss_chats SET covered_from = NULL WHERE chat_id = $1", OLDS)  # read before 006
    before = fake.calls["getHistory"]
    res = await module.checker.run(module.cfg())
    assert fake.calls["getHistory"] - before == 1 and res["calibrated"] == 1 and res["found"] == {}
    assert await pool.fetchval("SELECT covered_from FROM ss_chats WHERE chat_id = $1", OLDS) == T0


async def _done(app: Any) -> bool:
    return await run_state(app) == "done"


async def test_a_basic_group_is_not_read_back_by_another_account(app_factory: AppFactory, fake: FakeTelegram,
                                                                config: dict[str, Any]) -> None:
    """The ids of a basic group are the account's own: what another account sees older stays marked, it is not
    written next to the cards of the first one (the same id could be another message)."""
    fake.add_chat(OLD, "group", "Old Dop", members=(ACCOUNT, ACC2))
    fake._acct_seq[ACC2] = 100
    old_at = T0 - timedelta(days=10)
    fake.chats[OLD].messages.append(FakeMessage(OLD, BOT, request(701, P1, 111), old_at, {ACC2: 1}))
    fake.post(OLD, BOT, request(702, P2, 222), date=T0)
    app = await ss_app(app_factory, ss_cfg(config, check_per_minute=6000))
    pool = app.db.pool
    module = next(m for m in app.modules if isinstance(m, SilentSeekerModule))
    await ask(fake, "/ss scan", "начато")
    await wait_for(lambda: _both1(app), timeout=60, what="the first scan")
    await _second_account(app, fake, module)
    res = await module.checker.run(module.cfg())
    assert len(res["found"]) == 1  # ACC2 sees older messages: marked
    await wait_for(lambda: _told(fake, "дочитывать небезопасно"), what="the line about the basic group")
    assert await pool.fetchval("SELECT count(*) FROM ss_runs") == 1  # no reading back
    assert await pool.fetchval("SELECT older_from FROM ss_chats WHERE chat_id = $1", OLD) == old_at
    assert await status(app, 701) is None


async def _both1(app: App) -> bool:
    return await run_state(app) == "done"


def _told(fake: FakeTelegram, text: str) -> bool:
    return any(text in t for _, t in sent_by(fake, LOGS))


async def test_the_check_of_the_day_waits_for_a_scan_then_skips_the_day(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    history(fake)
    app = await ss_app(app_factory, ss_cfg(config, page=1, min_interval_s=30.0))  # a slow scan: it is running
    pool = app.db.pool
    module = next(m for m in app.modules if isinstance(m, SilentSeekerModule))
    await ask(fake, "/ss scan", "начато")
    midnight = datetime.combine(datetime.now(MSK).date(), datetime.min.time(), MSK) + timedelta(minutes=5)
    cfg = module.cfg().model_copy(update={"check_enabled": True})
    await module.checker.tick(cfg, now=midnight)
    assert await pool.fetchval("SELECT count(*) FROM ss_checks") == 0  # it waits for the scan
    await module.checker.tick(cfg, now=midnight + timedelta(hours=7))
    assert await pool.fetchval("SELECT state FROM ss_checks") == "skipped"
    await wait_for(lambda: _told(fake, "Проверка границ пропущена"), what="the line in logs")


async def test_the_check_of_the_day_runs_once_and_spends_a_request_per_chat(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    history(fake)
    app = await ss_app(app_factory, ss_cfg(config, check_per_minute=6000))
    pool = app.db.pool
    module = next(m for m in app.modules if isinstance(m, SilentSeekerModule))

    async def done() -> bool:
        return await run_state(app) == "done"

    await ask(fake, "/ss scan", "начато")
    await wait_for(done, timeout=60, what="the scan")
    midnight = datetime.combine(datetime.now(MSK).date(), datetime.min.time(), MSK) + timedelta(minutes=5)
    before = fake.calls["getHistory"]
    cfg = module.cfg().model_copy(update={"check_enabled": True})
    await module.checker.tick(cfg, now=midnight)
    assert module.checker.task is not None
    await module.checker.task
    assert fake.calls["getHistory"] - before == 2  # DOP and WW, one account: two requests, no page read
    row = await pool.fetchrow("SELECT state, chats, accounts, probes, found FROM ss_checks")
    assert tuple(row) == ("done", 2, 1, 2, 0)
    await wait_for(lambda: _told(fake, "старше границы ничего нет"), what="the end in logs")
    assert _told(fake, "Проверка границ начата — чатов 2, аккаунтов 1") and _told(fake, "Проверка границ завершена")
    await module.checker.tick(cfg, now=midnight + timedelta(hours=1))  # the same day: nothing more
    assert await pool.fetchval("SELECT count(*) FROM ss_checks") == 1


def test_when_the_check_is_due_and_the_tempo_of_the_reading_back() -> None:
    at = lambda d, h, m: datetime(2026, 12, d, h, m, tzinfo=MSK)  # noqa: E731
    assert check_due(at(2, 0, 10), None, "00:00")
    assert not check_due(at(2, 0, 10), at(2, 0, 5), "00:00")  # started today already
    assert check_due(at(2, 0, 10), at(1, 0, 20), "00:00")  # yesterday's was the last
    assert not check_due(at(1, 23, 50), at(1, 0, 20), "00:00")
    assert not check_due(at(2, 2, 0), None, "03:00")  # the time has not come
    assert check_due(at(2, 14, 0), None, "00:00")  # a day missed (the machine was off) is made up for
    cfg = SSConfig()
    scanner = Scanner(SimpleNamespace())  # type: ignore[arg-type]
    assert scanner.share(cfg, at(2, 3, 0)) == cfg.share  # a scan: always the standard
    scanner.kind = "back"
    assert scanner.share(cfg, at(2, 3, 0)) == cfg.share and scanner.share(cfg, at(2, 6, 59)) == cfg.share
    assert scanner.share(cfg, at(2, 7, 0)) == 0.10 and scanner.share(cfg, at(2, 15, 0)) == 0.10
