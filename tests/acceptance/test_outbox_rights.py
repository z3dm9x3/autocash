"""The Outbox and rights that changed after the connection (D-OBX-24): a map that says «may not write» is checked with
Telegram, the task goes without a restart; a real ban stays a ban and is not asked about all the time."""

from __future__ import annotations

import asyncio

from autocash.core.telegram.api import DialogInfo
from tests.acceptance.test_pool_failures import BOT, KASSA, KASSA2, Relay, sent_by, started
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import wait_for


async def test_a_right_given_later_is_seen_without_a_restart(app_factory: AppFactory, fake: FakeTelegram) -> None:
    app = await started(app_factory(modules=[Relay()]))
    app.pool.membership.set(KASSA2, ACCOUNT, False)  # as it was at the connection; in Telegram it may write already
    fake.post(KASSA, BOT, "note one")
    await wait_for(lambda: sent_by(fake, KASSA2) == [(ACCOUNT, "relay: note one")], what="delivered", timeout=10)
    assert app.pool.membership.members(KASSA2)[ACCOUNT] is True


async def test_a_real_ban_is_asked_about_once_a_minute(app_factory: AppFactory, fake: FakeTelegram) -> None:
    app = await started(app_factory(modules=[Relay()]))
    fake.chats[KASSA2].readonly.add(ACCOUNT)
    app.pool.membership.set(KASSA2, ACCOUNT, False)
    reads = 0
    client = app.pool.accounts[ACCOUNT].client
    real = client.get_rights

    async def counted(chat_id: int) -> dict[str, bool]:
        nonlocal reads
        reads += 1
        return await real(chat_id)

    client.get_rights = counted  # type: ignore[method-assign]
    fake.post(KASSA, BOT, "note one")
    fake.post(KASSA, BOT, "note two")
    await wait_for(lambda: reads, what="Telegram asked")
    await asyncio.sleep(1)
    assert reads == 1 and sent_by(fake, KASSA2) == []
    assert await app.db.pool.fetchval("SELECT count(*) FROM outbound_tasks WHERE reason_code = 'NO_ACCOUNT_IN_CHAT' "
                                      "AND status = 'waiting' AND wait_until < expires_at") == 2


async def test_the_dialog_list_takes_an_old_ban_off_in_a_channel(app_factory: AppFactory, fake: FakeTelegram) -> None:
    """A stored «may not write» outlived a restart (2026-12-25, @mbkassarucash)."""
    app = await started(app_factory(modules=[Relay()]))
    channel, group, ms = -1002435298802, -1001111111111, app.pool.membership
    for chat in (channel, group):
        ms.set(chat, ACCOUNT, False)
    ms.replace(ACCOUNT, [DialogInfo(channel, "channel", "c", None, True),
                         DialogInfo(group, "supergroup", "g", None, True)])
    assert ms.members(channel)[ACCOUNT] is True
    assert ms.members(group)[ACCOUNT] is False  # the list does not show a ban in a group: Telegram is asked (above)
