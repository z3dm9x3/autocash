"""orders: requests to players (D-ORDERS-28) - the words, the capture by role, the watchdog (Autosup, the bot,
Informator), the 🕊 and the closing, 👌 of CK keeps the 🕊; the switch /rq on|off, only new orders, no bots
(D-ORDERS-29).

The capture goes the real way (the fake Telegram, the pipeline). The watchdog is driven by hand (`tick`) with the
Outbox of the test: its tasks are written into outbound_tasks and never sent, a delivery is set by the test - so the
waits of 5 minutes are a change of `try_at`, and a «restart» is a new pass over the same rows.
"""

from __future__ import annotations

import asyncio
import dataclasses
import itertools
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, ClassVar

from autocash.core.app import App
from autocash.core.config.loader import bare_group_id
from autocash.core.outbox.OBX_tasks import OutboundDraft, insert_outbound
from autocash.core.telegram.api import CLEAR_REACTION, RawEvent
from autocash.modules.api import Services
from autocash.modules.cashcard import CK_ok
from autocash.modules.orders import orders_requests as R
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.orders.orders_tests.orders_test_live import BOT, DEV, DOP, WW, live_cfg, request, withdrawal
from autocash.modules.players import players_contract
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import sent_by, started, wait_for

CASHIER = 6100
STRANGER = 6200  # no staff role
P1, P2 = 9001, 9002  # two TGIDs of one player
ACC2, ACC3, BOTACC = 112, 113, 114
INFO = -1001000000399
DEP = 1584001
WORDS = R.RequestsConfig().aliases
_ids = itertools.count(1000)


# ---- the words ---------------------------------------------------------------------------------------------------
def test_words_of_the_types() -> None:
    assert R.match("Нужно видео", WORDS) == ["video"]
    assert R.match("скиньте ВИДОС, пожалуйста", WORDS) == ["video"]
    assert R.match("видеозапись и выписка!", WORDS) == ["video", "statement"]
    assert R.match("Почта; реквизиты", WORDS) == ["mail", "requisites"]
    assert R.match("чек", WORDS) == ["receipt"]
    # «разделение чека» is one type, never «чек» as well; the longer alias wins
    assert R.match("нужно разделение чека", WORDS) == ["split_receipt"]
    assert R.match("разделить чек и видео", WORDS) == ["split_receipt", "video"]
    assert R.match("разделить чек, потом чек", WORDS) == ["split_receipt", "receipt"]
    # whole words only; ё is е
    assert R.match("чека нет", WORDS) == []
    assert R.match("видеочек", WORDS) == []
    assert R.match("", WORDS) == []
    assert R.match("ПОЧТЁ", {"mail": ["почте"]}) == ["mail"]
    assert R.match("видео видео", WORDS) == ["video"]


# ---- the app -----------------------------------------------------------------------------------------------------
class QuietOrders(OrdersModule):
    """No periodic: the watchdog is driven by the test."""

    periodic_s: ClassVar[float | None] = None


async def req_app(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> tuple[App, QuietOrders]:
    for chat, title in ((DOP, "Hermes Cash DOP"), (WW, "Hermes Cash WW")):
        fake.add_chat(chat, "supergroup", title, members=(ACCOUNT,))
    cfg = live_cfg(config)
    mod = QuietOrders()
    app = await started(app_factory(cfg=cfg, modules=[RoleManagerModule({DEV: "dev", CASHIER: "casher"}),
                                                      PlayersModule(), mod]))
    for chat, role, title in ((DOP, "dop", "Hermes Cash DOP"), (WW, "ww", "Hermes Cash WW")):
        await app.db.pool.execute("INSERT INTO rm_groups (group_tg_id, title, role) VALUES ($1, $2, $3)",
                                  bare_group_id(chat), title, role)
        app.store.directory.set_group(bare_group_id(chat), role)
    app.store.directory.set_group(bare_group_id(INFO), "info")
    return app, mod


def stub(app: App, mod: QuietOrders, accounts: dict[int, str]) -> tuple[Services, list[OutboundDraft]]:
    """The services of orders with an Outbox that only writes the tasks (the test delivers them)."""
    drafts: list[OutboundDraft] = []

    async def outbox(draft: OutboundDraft, module: str) -> int | None:
        drafts.append(draft)
        async with app.db.pool.acquire() as conn:
            return await insert_outbound(conn, draft, parent_trace_id=None, module=module, ttl_s=3600.0,
                                         config_version="test")

    users = [a for a, k in accounts.items() if k == "user"]
    chats: dict[int, tuple[list[int], str | None]] = {DOP: ([*accounts], "dop"), INFO: (users, "info")}
    return dataclasses.replace(mod.svc, outbox=outbox, accounts=lambda: accounts, chats=lambda: chats), drafts


async def deliver(app: App, key: str, msg_id: int = 500) -> None:
    done = await app.db.pool.fetchval(
        "UPDATE outbound_tasks SET status = 'delivered', finished_at = now(), delivered_msg_id = $2, "
        "account_id = coalesce(account_id, dialog_account_id) WHERE dedup_key = $1 RETURNING id", key, msg_id)
    assert done is not None, key


async def late(app: App, rid: int) -> None:
    await app.db.pool.execute("UPDATE orders_requests SET try_at = now() - interval '10 minutes' WHERE id = $1", rid)


async def dm(app: App, account: int, tg: int, minutes_ago: float) -> None:
    """A message of the player `tg` in its DM with `account`."""
    at = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    async with app.db.pool.acquire() as conn:
        await app.db.ensure_partitions(conn, [at.timestamp()])
        await conn.execute(
            "INSERT INTO messages (scope_id, chat_id, msg_id, version, msg_date, trace_id, account_id, event, policy, "
            "origin, sender_id, received_at, text) VALUES ($1, $2, $3, 1, $4, gen_random_uuid(), $1, 'new', 'full', "
            "'external', $2, now(), 'привет')", account, tg, next(_ids), at)


async def new_request(app: App, *, msg_id: int = 77, tg: int | None = P1, kind: str = "video") -> int:
    rid: int = await app.db.pool.fetchval(
        "INSERT INTO orders_requests (kind, order_id, type, requested_by, chat_id, msg_id, seen_by, tg_id) "
        "VALUES ('dep', $1, $2, $3, $4, $5, $6, $7) RETURNING id", str(DEP), kind, CASHIER, DOP, msg_id, ACCOUNT, tg)
    return rid


async def row(app: App, rid: int) -> dict[str, Any]:
    r = dict(await app.db.pool.fetchrow("SELECT * FROM orders_requests WHERE id = $1", rid))
    r["tried"] = json.loads(r["tried"]) if isinstance(r["tried"], str) else r["tried"]
    return r


async def task(app: App, key: str) -> Any:
    return await app.db.pool.fetchrow("SELECT * FROM outbound_tasks WHERE dedup_key = $1", key)


# ---- the capture -------------------------------------------------------------------------------------------------
async def test_staff_answers_make_requests_once_others_are_ignored(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app, _ = await req_app(app_factory, fake, config)
    pool = app.db.pool
    await app.switches.set("rq", True, DEV)
    card = fake.post(DOP, BOT, request(DEP, P1, 5551))
    await wait_for(lambda: pool.fetchval("SELECT count(*) FROM orders_deposit_messages WHERE deposit_id = $1", DEP),
                   timeout=30, what="the deposit")
    mid = card.id_for(ACCOUNT)
    fake.post(DOP, STRANGER, "почта", reply_to=mid)  # not staff: silently nothing
    fake.post(DOP, CASHIER, "Нужно видео и выписка, пожалуйста", reply_to=mid)
    fake.post(DOP, CASHIER, "видео без ответа")  # not an answer: nothing

    async def types() -> list[str]:
        return [r["type"] for r in await pool.fetch(
            "SELECT type FROM orders_requests WHERE kind = 'dep' AND order_id = $1 ORDER BY id", str(DEP))]

    await wait_for(lambda: _eq(types, ["video", "statement"]), timeout=30, what="two requests")
    fake.post(DOP, CASHIER, "видос и чек", reply_to=mid)  # the video is active: only the receipt is new
    await wait_for(lambda: _eq(types, ["video", "statement", "receipt"]), timeout=30, what="the receipt")
    await asyncio.sleep(1.5)
    assert await types() == ["video", "statement", "receipt"]
    rows = await pool.fetch("SELECT * FROM orders_requests ORDER BY id")
    assert {(r["status"], r["requested_by"], r["chat_id"], r["msg_id"], r["seen_by"], r["tg_id"]) for r in rows} \
        == {("requested", CASHIER, DOP, mid, ACCOUNT, P1)}
    await wait_for(lambda: any(t.startswith("[Orders] ⚠️ Реквест видео") for _, t in sent_by(fake, LOGS)),
                   timeout=30, what="the card of the request")
    assert not any("почта" in t for _, t in sent_by(fake, LOGS))

    # a withdrawal: the order is the main message of its group
    ww = fake.post(WW, BOT, withdrawal(P1, 5551))
    await wait_for(lambda: pool.fetchval("SELECT count(*) FROM orders_withdrawals"), timeout=30, what="the withdrawal")
    wid = ww.id_for(ACCOUNT)
    fake.post(WW, DEV, "почта", reply_to=wid)
    await wait_for(lambda: pool.fetchval("SELECT 1 FROM orders_requests WHERE kind = 'ww' AND type = 'mail'"),
                   timeout=30, what="the request of the withdrawal")
    assert await pool.fetchval("SELECT order_id FROM orders_requests WHERE kind = 'ww'") == f"{WW}:{wid}"
    # done / failed: the same type may be asked again
    await pool.execute("UPDATE orders_requests SET status = 'done' WHERE kind = 'ww'")
    fake.post(WW, DEV, "почта ещё раз", reply_to=wid)
    await wait_for(lambda: _eq(lambda: pool.fetchval("SELECT count(*) FROM orders_requests WHERE kind = 'ww'"), 2),
                   timeout=30, what="a new request after done")


async def _eq(get: Any, want: Any) -> bool:
    return bool(await get() == want)


# ---- the watchdog: Autosup -----------------------------------------------------------------------------------------
async def test_autosup_goes_by_the_last_dm_cancels_a_late_try_and_survives_a_restart(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app, mod = await req_app(app_factory, fake, config)
    accounts = {ACCOUNT: "user", ACC2: "user", ACC3: "user"}
    svc, drafts = stub(app, mod, accounts)
    cfg = R.RequestsConfig()
    await players_contract.add_link(app.db.pool, P1, "5551", source="test")
    await players_contract.add_link(app.db.pool, P2, "5551", source="test")
    await dm(app, ACCOUNT, P1, 30)
    await dm(app, ACC2, P1, 5)  # the latest dialog: first
    await dm(app, ACC3, P1, 25 * 60)  # older than 24 h: not a channel
    await dm(app, ACC3, P2, 10)  # the other TGID of the player: after every account of the author
    rid = await new_request(app)
    assert await R.targets(app.db.pool, P1) == [P1, P2]
    assert await R.accounts_of(svc, P1, 24) == [ACC2, ACCOUNT]

    await R.tick(svc, cfg)
    r = await row(app, rid)
    assert (r["status"], r["try_via"], r["try_key"], r["try_to"]) == ("sending", f"as:{ACC2}", f"orq:{rid}:{ACC2}", P1)
    first = drafts[-1]
    assert (first.chat_id, first.via_account, first.text, first.priority, first.dedup_key) == \
        (P1, ACC2, "реквест видео", 6, f"orq:{rid}:{ACC2}")
    assert r["bot"] is False  # no bot in the pool

    # a «restart» before the task was made: the same try goes on with the same key, nothing else is tried
    await app.db.pool.execute("DELETE FROM outbound_tasks WHERE dedup_key = $1", f"orq:{rid}:{ACC2}")
    await R.tick(svc, cfg)
    assert await task(app, f"orq:{rid}:{ACC2}") is not None
    assert (await row(app, rid))["tried"] == [f"as:{ACC2}:{P1}"]

    # in time: nothing changes
    await R.tick(svc, cfg)
    assert (await row(app, rid))["try_key"] == f"orq:{rid}:{ACC2}"

    # 5 minutes without delivery: that task is cancelled (never sent late), the next account
    await late(app, rid)
    await R.tick(svc, cfg)
    assert (await task(app, f"orq:{rid}:{ACC2}"))["status"] == "cancelled"
    r = await row(app, rid)
    assert (r["try_via"], r["try_key"]) == (f"as:{ACCOUNT}", f"orq:{rid}:{ACCOUNT}")

    # a failed task: the next TGID of the player at once
    await app.db.pool.execute("UPDATE outbound_tasks SET status = 'not_delivered', finished_at = now() "
                              "WHERE dedup_key = $1", f"orq:{rid}:{ACCOUNT}")
    await R.tick(svc, cfg)
    r = await row(app, rid)
    assert (r["try_via"], r["try_to"], r["try_key"]) == (f"as:{ACC3}", P2, f"orq:{rid}:{ACC3}:{P2}")

    # delivered: waiting, the 🕊 by the account that saw the answer, on that message
    await deliver(app, f"orq:{rid}:{ACC3}:{P2}")
    await R.tick(svc, cfg)
    r = await row(app, rid)
    assert (r["status"], r["sent_via"], r["sent_to"]) == ("waiting", f"as:{ACC3}", P2)
    assert r["sent_at"] is not None
    dove = drafts[-1]
    assert (dove.action, dove.text, dove.chat_id, dove.target_msg_id, dove.via_account) == \
        ("react", "🕊", DOP, 77, ACCOUNT)
    assert r["tried"] == [f"as:{ACC2}:{P1}", f"as:{ACCOUNT}:{P1}", f"as:{ACC3}:{P2}"]
    await wait_for(lambda: any(t.startswith("[Orders] ✅ Реквест отправлен") for _, t in sent_by(fake, LOGS)),
                   timeout=30, what="the card of the sent request")
    # the 🕊 delivered: from now its loss closes the request
    await deliver(app, f"orq:{rid}:dove")
    await R.tick(svc, cfg)
    assert (await row(app, rid))["dove_at"] is not None


# ---- the watchdog: Informator and the bot --------------------------------------------------------------------------
async def test_informator_when_no_account_fits_and_the_bot_besides(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app, mod = await req_app(app_factory, fake, config)
    svc, drafts = stub(app, mod, {ACCOUNT: "user", BOTACC: "bot"})
    cfg = R.RequestsConfig()
    await dm(app, BOTACC, P1, 60 * 24 * 40)  # wrote to the bot long ago: the bot sends too
    rid = await new_request(app, kind="split_receipt")

    await R.tick(svc, cfg)
    bot = next(d for d in drafts if d.dedup_key == f"orq:{rid}:bot")
    assert (bot.chat_id, bot.via_account, bot.sender, bot.text) == (P1, BOTACC, "bot", "реквест разделение чека")
    r = await row(app, rid)
    assert (r["try_via"], r["bot"]) == ("info", True)
    text = next(d for d in drafts if d.dedup_key == f"orq:{rid}:info:text")
    assert (text.chat_id, text.via_account, text.text, text.priority) == (INFO, ACCOUNT, "реквест разделение чека", 6)

    await deliver(app, f"orq:{rid}:info:text", 900)
    await R.tick(svc, cfg)
    cmd = next(d for d in drafts if d.dedup_key == f"orq:{rid}:info:cmd")
    assert (cmd.chat_id, cmd.text, cmd.reply_to, cmd.via_account) == (INFO, f"/send_to_user {P1}", 900, ACCOUNT)
    await deliver(app, f"orq:{rid}:info:cmd", 901)
    await R.tick(svc, cfg)
    r = await row(app, rid)
    assert (r["status"], r["sent_via"], r["sent_to"]) == ("waiting", "info", P1)
    # the bot was never delivered: it counted for nothing
    assert (await task(app, f"orq:{rid}:bot"))["finished_at"] is None
    assert any(d.action == "react" and d.dedup_key == f"orq:{rid}:dove" for d in drafts)
    assert not await app.db.pool.fetchval("SELECT count(*) FROM outbound_tasks WHERE rule LIKE 'if.report%'")


async def test_informator_not_delivered_in_time_fails_without_a_dove(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app, mod = await req_app(app_factory, fake, config)
    svc, drafts = stub(app, mod, {ACCOUNT: "user"})
    cfg = R.RequestsConfig()
    rid = await new_request(app)
    await R.tick(svc, cfg)
    assert (await row(app, rid))["try_via"] == "info"
    await late(app, rid)
    await R.tick(svc, cfg)
    r = await row(app, rid)
    assert r["status"] == "failed" and r["note"]
    assert (await task(app, f"orq:{rid}:info:text"))["status"] == "cancelled"
    assert not any(d.action == "react" for d in drafts)
    await wait_for(lambda: any(t.startswith("[Orders] ❌ Реквест не отправлен") for _, t in sent_by(fake, LOGS)),
                   timeout=30, what="the card of the failure")
    # nothing more is done for it
    await R.tick(svc, cfg)
    assert (await row(app, rid))["status"] == "failed"


# ---- the 🕊 and the closing ----------------------------------------------------------------------------------------
async def test_the_dove_taken_away_closes_the_request(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app, mod = await req_app(app_factory, fake, config)
    pool = app.db.pool
    card = fake.post(DOP, BOT, request(DEP, P1, 5551))
    await wait_for(lambda: pool.fetchval("SELECT count(*) FROM orders_deposit_messages WHERE deposit_id = $1", DEP),
                   timeout=30, what="the deposit")
    mid = card.id_for(ACCOUNT)
    rid = await new_request(app, msg_id=mid)
    await pool.execute("UPDATE orders_requests SET status = 'waiting', sent_at = now() WHERE id = $1", rid)
    cfg = R.RequestsConfig()
    # another reaction before the 🕊 is there: nothing to take away
    assert await R.on_reaction(mod.svc, RawEvent(kind="reaction", account_id=ACCOUNT, msg_id=mid, chat_id=DOP,
                                                 reactions=1, emoji=(("👀", 1),)), cfg) == 0
    assert (await row(app, rid))["status"] == "waiting"
    # the real way: the reaction events of the Gateway
    fake.set_reactions(card, 2, {ACCOUNT: ("🕊️",)}, emoji={"🕊️": 1, "👀": 1})
    await wait_for(lambda: pool.fetchval("SELECT dove_at IS NOT NULL FROM orders_requests WHERE id = $1", rid),
                   timeout=30, what="the dove seen")
    fake.set_reactions(card, 1, {ACCOUNT: ()}, emoji={"👀": 1})
    await wait_for(lambda: _eq(lambda: pool.fetchval("SELECT status FROM orders_requests WHERE id = $1", rid),
                               "done"), timeout=30, what="the request closed")
    assert (await row(app, rid))["closed_at"] is not None
    await wait_for(lambda: any(t.startswith("[Orders] ✅ Реквест закрыт") for _, t in sent_by(fake, LOGS)),
                   timeout=30, what="the card of the closing")


async def test_ok_of_cashcard_keeps_the_dove(app_factory: AppFactory, fake: FakeTelegram,
                                             config: dict[str, Any]) -> None:
    app, _ = await req_app(app_factory, fake, config)
    pool = app.db.pool
    card = fake.post(DOP, BOT, request(DEP, P1, 5551))
    await wait_for(lambda: pool.fetchval("SELECT count(*) FROM orders_deposit_messages WHERE deposit_id = $1", DEP),
                   timeout=30, what="the deposit")
    mid = card.id_for(ACCOUNT)
    rid = await new_request(app, msg_id=mid)
    await pool.execute("UPDATE orders_requests SET status = 'waiting' WHERE id = $1", rid)
    drafts: list[OutboundDraft] = []

    async def outbox(draft: OutboundDraft) -> int:
        drafts.append(draft)
        return len(drafts)

    ck = SimpleNamespace(svc=SimpleNamespace(db=app.db, chats=lambda: {DOP: ([ACCOUNT, ACC2], None)}), _ok={},
                         _outbox=outbox)
    taken = await CK_ok.on_ok(ck, RawEvent(kind="reaction", account_id=ACC2, msg_id=mid, chat_id=DOP,  # type: ignore[arg-type]
                                           reactions=1, my_reactions=("👌",), emoji=(("👌", 1),)))
    assert taken
    cleared = {(d.via_account, d.target_msg_id) for d in drafts if d.text == CLEAR_REACTION}
    assert (ACCOUNT, mid) not in cleared  # the 🕊 of the request stays
    assert cleared == set()  # ACC2 is the 👌 itself (last), ACCOUNT keeps the 🕊

    # the 👌 put by the account of the 🕊 itself: its own «take back» at the end is not made either
    drafts.clear()
    ck._ok.clear()
    await CK_ok.on_ok(ck, RawEvent(kind="reaction", account_id=ACCOUNT, msg_id=mid, chat_id=DOP,  # type: ignore[arg-type]
                                   reactions=1, my_reactions=("👌",), emoji=(("👌", 1),)))
    assert {(d.via_account, d.target_msg_id) for d in drafts if d.text == CLEAR_REACTION} == {(ACC2, mid)}
    assert await CK_ok._doves(pool, DOP, [mid]) == {(mid, ACCOUNT)}  # the sweep leaves the own 👌 of ACCOUNT too
    # a request done: 👌 takes every reaction again
    await pool.execute("UPDATE orders_requests SET status = 'done' WHERE id = $1", rid)
    assert await CK_ok._doves(pool, DOP, [mid]) == set()


# ---- /dev dep ----------------------------------------------------------------------------------------------------
async def test_dev_shows_the_requests_of_an_order(app_factory: AppFactory, fake: FakeTelegram,
                                                  config: dict[str, Any]) -> None:
    app, mod = await req_app(app_factory, fake, config)
    pool = app.db.pool
    fake.post(DOP, BOT, request(DEP, P1, 5551))
    await wait_for(lambda: pool.fetchval("SELECT count(*) FROM orders_deposits WHERE deposit_id = $1", DEP),
                   timeout=30, what="the deposit")
    rid = await new_request(app)
    await pool.execute("UPDATE orders_requests SET status = 'waiting', sent_at = now() WHERE id = $1", rid)
    text = await mod.run(["dep", "tg", str(P1)], mod.cfg())
    assert "↳ реквест видео · ожидание · " in text and "→ отправлен" in text


# ---- /rq on | off (D-ORDERS-29) -----------------------------------------------------------------------------------
async def ask_rq(fake: FakeTelegram, text: str, expect: str, sender: int = DEV) -> str:
    before = len(sent_by(fake, LOGS))
    fake.post(LOGS, sender, text)
    await wait_for(lambda: any(expect in t for _, t in sent_by(fake, LOGS)[before:]), timeout=30, what=text)
    return next(t for _, t in sent_by(fake, LOGS)[before:] if expect in t)


async def count_requests(app: App) -> int:
    return int(await app.db.pool.fetchval("SELECT count(*) FROM orders_requests"))


async def test_rq_is_off_by_default_and_takes_only_orders_seen_after_it_is_on(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app, mod = await req_app(app_factory, fake, config)
    pool = app.db.pool
    assert not app.switches.is_on("rq")
    assert (await ask_rq(fake, "/rq", "Реквесты игрокам")).startswith("Реквесты игрокам: выключены")
    old = fake.post(DOP, BOT, request(DEP, P1, 5551))
    await wait_for(lambda: pool.fetchval("SELECT count(*) FROM orders_deposit_messages WHERE deposit_id = $1", DEP),
                   timeout=30, what="the old deposit")
    fake.post(DOP, CASHIER, "видео", reply_to=old.id_for(ACCOUNT))  # off: nothing
    await asyncio.sleep(1.5)
    assert await count_requests(app) == 0

    fake.post(LOGS, CASHIER, "/rq on")  # no rights: nothing in the chat
    text = await ask_rq(fake, "/rq on", "Реквесты игрокам: включены")
    assert "МСК" in text and app.switches.is_on("rq")
    await wait_for(lambda: any(t.startswith("[Orders] ✅ Реквесты игрокам — включено") for _, t in sent_by(fake, LOGS)),
                   timeout=30, what="the card of /rq on")
    assert await pool.fetchval("SELECT changed_by FROM switches WHERE name = 'rq'") == str(DEV)
    fake.post(DOP, CASHIER, "видео", reply_to=old.id_for(ACCOUNT))  # an order of before /rq on: nothing
    new = fake.post(DOP, BOT, request(DEP + 1, P1, 5551))
    await wait_for(lambda: pool.fetchval("SELECT count(*) FROM orders_deposit_messages WHERE deposit_id = $1",
                                         DEP + 1), timeout=30, what="the new deposit")
    fake.post(DOP, CASHIER, "видео", reply_to=new.id_for(ACCOUNT))
    await wait_for(lambda: _eq(lambda: count_requests(app), 1), timeout=30, what="the request of the new order")
    assert await pool.fetchval("SELECT order_id FROM orders_requests") == str(DEP + 1)
    assert "уже включены" in await ask_rq(fake, "/rq on", "Реквесты игрокам")

    await ask_rq(fake, "/rq off", "Реквесты игрокам: выключены")
    await wait_for(lambda: any(t.startswith("[Orders] ⚠️ Реквесты игрокам — выключено") for _, t in sent_by(fake, LOGS)),
                   timeout=30, what="the card of /rq off")
    fake.post(DOP, CASHIER, "выписка", reply_to=new.id_for(ACCOUNT))  # off: nothing
    await asyncio.sleep(1.5)
    assert await count_requests(app) == 1
    # off: the watchdog sends nothing, the rows stay
    await mod.periodic()
    left = await pool.fetchrow("SELECT status, bot, try_key FROM orders_requests")
    assert (left["status"], left["bot"], left["try_key"]) == ("requested", None, None)  # not touched


async def test_rq_takes_no_request_from_a_bot_or_an_account_of_the_pool(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app, _ = await req_app(app_factory, fake, config)
    pool = app.db.pool
    await app.switches.set("rq", True, DEV)
    rm_bot = 6300
    app.store.directory.users[rm_bot] = "casher"  # a staff role, but the RM mark is_bot
    app.store.directory.bots.add(rm_bot)
    app.store.directory.users[BOT] = "casher"  # even with a staff role the platform bot is never a request
    card = fake.post(DOP, BOT, request(DEP, P1, 5551))
    await wait_for(lambda: pool.fetchval("SELECT count(*) FROM orders_deposit_messages WHERE deposit_id = $1", DEP),
                   timeout=30, what="the deposit")
    mid = card.id_for(ACCOUNT)
    fake.post(DOP, BOT, "Реквизиты успешно отправлены пользователю", reply_to=mid)
    fake.post(DOP, rm_bot, "чек", reply_to=mid)
    fake.post(DOP, 7777, "видео", reply_to=mid, sender_bot=True)
    fake.post(DOP, ACCOUNT, "почта", reply_to=mid)  # the pool itself
    await asyncio.sleep(2.0)
    assert await count_requests(app) == 0
    fake.post(DOP, CASHIER, "реквизиты", reply_to=mid)  # a human of the staff
    await wait_for(lambda: _eq(lambda: count_requests(app), 1), timeout=30, what="the request of the cashier")
    assert await pool.fetchval("SELECT requested_by FROM orders_requests") == CASHIER
