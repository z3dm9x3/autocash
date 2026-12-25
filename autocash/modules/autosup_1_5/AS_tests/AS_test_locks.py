"""AS 1.5: a lock per dialog (TZ-06, D-AS-47) - different players in parallel, one player in order, no timeouts."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from autocash.core.app import App
from autocash.modules.autosup_1_5 import AS_locks
from autocash.modules.autosup_1_5.AS_module import Autosup15Module
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for

PLAYERS = list(range(9701, 9721))  # 20 players


@pytest.fixture
def cfg(config: dict[str, Any]) -> dict[str, Any]:
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {},
                         "autosup_1_5": {"config": {"accounts": [ACCOUNT], "open_wait_s": 0.3, "reply_wait_s": 0.3,
                                                    "greetings": ["Здравствуйте!"], "tick_timeout_s": 1.0}}}
    return config


async def _app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> tuple[App, Autosup15Module]:
    for user in PLAYERS:
        fake.add_chat(user, "private", f"user {user}", members=(ACCOUNT,))
    mod = Autosup15Module()
    app = await started(app_factory(cfg=cfg, modules=[RoleManagerModule({p: "user" for p in PLAYERS}),
                                                      PlayersModule(), OrdersModule(), mod]))
    await app.switches.set("as15", True, None)  # /as15 on: off by default (D-AS-54)
    return app, mod


async def test_twenty_players_at_once_with_a_slow_pdf_no_timeouts_and_order_kept(
    app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]
) -> None:
    app, mod = await _app(app_factory, fake, cfg)

    async def slow(account_id: int, tg_id: int, msg_id: int) -> str | None:
        await asyncio.sleep(10)  # the download and the reading of a PDF that takes long
        return None

    mod.pdf._read = slow
    for user in PLAYERS:
        fake.post(user, user, "Здравствуйте, депозит не пришёл")
        fake.post(user, user, "", media_type="pdf", file_name=f"check_{user}.pdf")
        fake.post(user, user, "очень жду")

    async def all_taken() -> bool:
        return bool(await app.db.pool.fetchval("SELECT count(*) FROM as15_messages") == 3 * len(PLAYERS))

    await wait_for(all_taken, 60, "every message taken")
    timeouts = await app.db.pool.fetchval(
        "SELECT count(*) FROM trace_module WHERE module = 'autosup_1_5' AND reason_code = 'MODULE_TIMEOUT'")
    assert timeouts == 0
    rows = await app.db.pool.fetch(
        "SELECT a.tg_id, m.msg_id FROM as15_messages m JOIN as15_appeals a ON a.id = m.appeal_id "
        "ORDER BY a.tg_id, m.taken_at")
    by_player: dict[int, list[int]] = {}
    for r in rows:
        by_player.setdefault(int(r["tg_id"]), []).append(int(r["msg_id"]))
    assert all(ids == sorted(ids) for ids in by_player.values())  # one player: in the order of his messages
    assert len(by_player) == len(PLAYERS)


async def test_a_hung_tick_times_out_and_others_go_on(app_factory: AppFactory, fake: FakeTelegram,
                                                     cfg: dict[str, Any]) -> None:
    app, mod = await _app(app_factory, fake, cfg)
    slow_player, fast_player = PLAYERS[0], PLAYERS[1]
    fake.post(slow_player, slow_player, "Здравствуйте, депозит не пришёл")
    await wait_for(lambda: app.db.pool.fetchval("SELECT 1 FROM as15_appeals WHERE tg_id = $1", slow_player), 30,
                   "the appeal of the slow player")
    slow_id = await app.db.pool.fetchval("SELECT id FROM as15_appeals WHERE tg_id = $1", slow_player)
    real = mod.engine.tick
    hung: list[int] = []

    async def tick(appeal_id: int) -> None:
        if appeal_id == slow_id:
            hung.append(appeal_id)
            await asyncio.sleep(3600)
        await real(appeal_id)

    mod.engine.tick = tick  # type: ignore[method-assign]
    await app.db.pool.execute("UPDATE as15_appeals SET timer_at = now() WHERE id = $1", slow_id)
    await wait_for(lambda: hung, 15, "the hung tick")
    started_at = time.monotonic()
    fake.post(fast_player, fast_player, "Здравствуйте, депозит не пришёл")
    await wait_for(lambda: app.db.pool.fetchval("SELECT 1 FROM as15_messages m JOIN as15_appeals a "
                                                "ON a.id = m.appeal_id WHERE a.tg_id = $1", fast_player), 15,
                   "the other player handled")
    assert time.monotonic() - started_at < 5
    await wait_for(lambda: len(hung) >= 2, 15, "the next round after the timeout")  # the hung tick did not stop it


async def test_the_bot_and_the_pool_do_not_wait_for_each_other(app_factory: AppFactory, fake: FakeTelegram,
                                                              cfg: dict[str, Any]) -> None:
    app, mod = await _app(app_factory, fake, cfg)
    bot_player, pool_player, bot_id = PLAYERS[2], PLAYERS[3], 5999
    async with mod.session(bot_player, bot_id):  # the bot leads its dialog (held long)
        fake.post(pool_player, pool_player, "Здравствуйте, депозит не пришёл")
        await wait_for(lambda: app.db.pool.fetchval("SELECT 1 FROM as15_messages m JOIN as15_appeals a "
                                                    "ON a.id = m.appeal_id WHERE a.tg_id = $1", pool_player), 15,
                       "the pool player handled while the bot holds its dialog")


async def test_locks_are_pruned_and_pdf_cache_reads_once() -> None:
    locks = AS_locks.DialogLocks()
    held = locks.of(1, 2)
    await held.acquire()
    locks.of(3, 4)
    assert locks.prune() == 1 and len(locks) == 1
    held.release()
    calls: list[int] = []

    async def read(account: int, tg: int, msg: int) -> str | None:
        calls.append(msg)
        return "текст чека"

    cache = AS_locks.PdfCache(read)
    assert cache.get(1, 10, 100) is AS_locks.PENDING
    assert cache.get(1, 10, 100) is AS_locks.PENDING
    await cache.wait()
    assert cache.get(1, 10, 100) == "текст чека" and calls == [100]
