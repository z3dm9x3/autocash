"""Outbox: a forward through the group bufferbox (D-OBX-10, OBX_bufferbox.py).

Account 1 must forward a message of a group it is not in: account 2 forwards it to bufferbox, account 1 reacts 🕊 on
the copy, forwards the copy to the player, the copy is deleted (the lowest priority). A regular forward never
goes through bufferbox.
"""

from __future__ import annotations

from typing import Any

from autocash.core.app import App
from autocash.core.config.loader import bare_group_id
from autocash.core.outbox.OBX_tasks import OutboundDraft
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import ACC2, started, wait_for

SRC = -1001000000701  # only account 2 is here
BUFFER = -1001000000702  # bufferbox: both accounts
PLAYER = 7701


async def buffer_app(app_factory: AppFactory, fake: FakeTelegram, *, buffer: bool = True) -> App:
    fake.add_chat(SRC, "supergroup", "Kamelot DOP", members=(ACC2,))
    fake.add_chat(BUFFER, "supergroup", "bufferbox", members=(ACCOUNT, ACC2))
    fake.add_chat(PLAYER, "private", "player", members=(ACCOUNT,))
    app = await started(app_factory(accounts=(ACCOUNT, ACC2)))
    if buffer:
        app.store.directory.set_group(bare_group_id(BUFFER), "bufferbox")
    return app


async def forward(app: App, src: int, msg: int, key: str) -> None:
    create = app.modules[0].services.outbox  # type: ignore[union-attr]
    assert create is not None
    await create(OutboundDraft(chat_id=PLAYER, text="", rule="test", kind="client_reply", via_account=ACCOUNT,
                               action="forward", fwd_chat_id=src, fwd_msg_id=msg, dedup_key=key), "test")


async def test_a_forward_from_a_group_the_account_is_not_in_goes_through_bufferbox(
        app_factory: AppFactory, fake: FakeTelegram) -> None:
    app = await buffer_app(app_factory, fake)
    receipt = fake.post(SRC, 5001, "чек", media_type="photo")
    await forward(app, SRC, receipt.id_for(0), "test:relay")
    await wait_for(lambda: any(chat == PLAYER for _, chat, *_ in fake.forwards), what="the forward to the player")
    relay = next(f for f in fake.forwards if f[1] == BUFFER)
    assert relay[0] == ACC2 and relay[2:4] == (SRC, receipt.id_for(0))
    copy = relay[4]
    assert (ACCOUNT, BUFFER, copy, "🕊") in fake.reactions
    final = next(f for f in fake.forwards if f[1] == PLAYER)
    assert final[0] == ACCOUNT and final[2:4] == (BUFFER, copy)
    await wait_for(lambda: any(chat == BUFFER and m == copy for _, chat, m in fake.deletes),
                   what="the copy deleted from bufferbox")
    await app.idle()  # the end of the task is written after the deletion itself
    row = await app.db.pool.fetchrow("SELECT priority, status FROM outbound_tasks WHERE rule = 'obx.bufferbox.delete'")
    assert row["priority"] == 10 and row["status"] == "delivered"
    task: Any = await app.db.pool.fetchrow("SELECT status, relay_src_chat, relay_reacted FROM outbound_tasks "
                                           "WHERE dedup_key = 'test:relay'")
    assert task["status"] == "delivered" and task["relay_src_chat"] == SRC and task["relay_reacted"]


async def test_a_regular_forward_never_goes_through_bufferbox(app_factory: AppFactory, fake: FakeTelegram) -> None:
    app = await buffer_app(app_factory, fake)
    fake.join(ACCOUNT, SRC)
    await wait_for(lambda: ACCOUNT in app.pool.membership.members(SRC), what="the account in the group")
    msg = fake.post(SRC, 5001, "карточка")
    await forward(app, SRC, msg.id_for(0), "test:direct")
    await wait_for(lambda: any(chat == PLAYER for _, chat, *_ in fake.forwards), what="the forward")
    assert [f[1] for f in fake.forwards] == [PLAYER] and fake.reactions == []


async def test_without_bufferbox_the_forward_is_not_relayed(app_factory: AppFactory, fake: FakeTelegram) -> None:
    app = await buffer_app(app_factory, fake, buffer=False)
    msg = fake.post(SRC, 5001, "карточка")
    await forward(app, SRC, msg.id_for(0), "test:none")
    await wait_for(lambda: app.db.pool.fetchval("SELECT finished_at IS NOT NULL FROM outbound_tasks "
                                                "WHERE dedup_key = 'test:none'"), what="the final status")
    assert fake.forwards == []
    assert await app.db.pool.fetchval("SELECT count(*) FROM outbound_tasks WHERE rule = 'obx.bufferbox'") == 0
