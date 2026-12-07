"""SS: /scan (D-SS-11) - groups of any role but `other`: a non-kassa group goes into `messages` as history."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from autocash.modules.silent_seeker.SS_module import SilentSeekerModule
from autocash.modules.silent_seeker.SS_tests.SS_test_scan import DEV, ask, history, run_state, ss_app, ss_cfg
from tests.conftest import ACCOUNT, LOGS, PLAYER, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import sent_by, started, wait_for

FAILCHECK = -1001000000401
OPERATOR = 6200


def failcheck_history(fake: FakeTelegram) -> None:
    fake.add_chat(FAILCHECK, "supergroup", "Monitor Failcheck", members=(ACCOUNT,))
    t0 = datetime.now(UTC).replace(microsecond=0) - timedelta(days=3)
    for i in range(5):
        fake.post(FAILCHECK, OPERATOR, f"карточка {i}", date=t0 + timedelta(minutes=i))


async def stored(app: Any, chat: int) -> list[str]:
    rows = await app.db.pool.fetch("SELECT DISTINCT msg_id, text FROM messages WHERE chat_id = $1 "
                                   "AND text LIKE 'карточка%' ORDER BY msg_id", chat)
    return [r["text"] for r in rows]


async def test_scan_role_reads_a_non_kassa_group_into_messages(app_factory: AppFactory, fake: FakeTelegram,
                                                               config: dict[str, Any]) -> None:
    history(fake)
    failcheck_history(fake)
    app = await ss_app(app_factory, ss_cfg(config))
    fake.post(FAILCHECK, DEV, f"/grole {str(FAILCHECK)[4:]} failcheck")
    bare = int(str(FAILCHECK)[4:])
    await wait_for(lambda: app.store.current.directory.group_role(bare) == "failcheck", timeout=30, what="the role")
    assert await stored(app, FAILCHECK) == []

    before = len(sent_by(fake, LOGS))
    fake.post(LOGS, PLAYER, "/scan failcheck")  # not admin / dev: nothing in the chat
    text = await ask(fake, "/scan failcheck", "начато")
    assert sum("начато" in t for _, t in sent_by(fake, LOGS)[before:]) == 1  # the player got no answer
    assert "чатов 1 (failcheck 1)" in text

    async def done() -> bool:
        return await run_state(app) == "done"

    await wait_for(done, timeout=60, what="the scan")

    async def all_stored() -> bool:
        return len(await stored(app, FAILCHECK)) == 5

    await wait_for(all_stored, timeout=30, what="the history in messages")
    assert await stored(app, FAILCHECK) == [f"карточка {i}" for i in range(5)]
    # Not a kassa: no row in orders_kassas.
    assert await app.db.pool.fetchval("SELECT count(*) FROM orders_kassas WHERE chat_id = $1", FAILCHECK) == 0


async def test_scan_formats_and_rights(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    history(fake)
    app = await ss_app(app_factory, ss_cfg(config))
    text = await ask(fake, "/scan", "без аргументов")  # in logs: a role or all is needed
    assert "all" in text
    text = await ask(fake, "/scan other", "неизвестно")
    assert "other" in text
    text = await ask(fake, "/scan all", "начато")  # the kassas DOP and WW; the group `other` is not read
    assert "чатов 2" in text
    assert DEV and await run_state(app) in ("running", "done")


async def test_scan_from_the_account_of_the_pool_itself_is_answered(app_factory: AppFactory, fake: FakeTelegram,
                                                                    config: dict[str, Any]) -> None:
    """The operator often writes from the account the pool runs on: the origin is `human`, not `external`."""
    history(fake)
    failcheck_history(fake)
    modules = [RoleManagerModule({ACCOUNT: "dev"}), PlayersModule(), OrdersModule(), SilentSeekerModule()]
    app = await started(app_factory(cfg=ss_cfg(config), modules=modules))
    fake.post(FAILCHECK, ACCOUNT, "/grole 1000000401 failcheck")
    await wait_for(lambda: app.store.current.directory.group_role(1000000401) == "failcheck", timeout=30,
                   what="the role")
    before = len(sent_by(fake, FAILCHECK))
    fake.post(FAILCHECK, ACCOUNT, "/scan full")
    await wait_for(lambda: any("начато" in t for _, t in sent_by(fake, FAILCHECK)[before:]), timeout=30,
                   what="the answer in the group")
    await wait_for(lambda: any(t.startswith("Сканирование завершено (") for _, t in sent_by(fake, FAILCHECK)[before:]),
                   timeout=60, what="the end answered to the command")
