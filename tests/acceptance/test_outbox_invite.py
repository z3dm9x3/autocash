"""Outbox: the action invite (D-OBX-11) - an account of the pool adds a user to a group; a member already is done."""

from __future__ import annotations

from autocash.core.outbox.OBX_tasks import OutboundDraft
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import ACC2, started, wait_for

GROUP = -1001000000801  # only account 1 is here
BOTH = -1001000000802  # both accounts are here


async def test_an_account_adds_another_one_to_its_groups(app_factory: AppFactory, fake: FakeTelegram) -> None:
    fake.add_chat(GROUP, "supergroup", "Kamelot DOP", members=(ACCOUNT,))
    fake.add_chat(BOTH, "supergroup", "Hermes WW", members=(ACCOUNT, ACC2))
    app = await started(app_factory(accounts=(ACCOUNT, ACC2)))
    create = app.modules[0].services.outbox  # type: ignore[union-attr]
    assert create is not None
    for chat in (GROUP, BOTH):
        await create(OutboundDraft(chat_id=chat, text="", rule="test", kind="notify", action="invite",
                                   target_msg_id=ACC2, via_account=ACCOUNT, dedup_key=f"test:invite:{chat}"), "test")
    await wait_for(lambda: app.db.pool.fetchval(
        "SELECT count(*) = 2 FROM outbound_tasks WHERE rule = 'test' AND status = 'delivered'"), what="both done")
    assert fake.invites == [(ACCOUNT, GROUP, ACC2)]  # the other one was a member already: done, nobody added
    assert ACC2 in fake.chats[GROUP].members


async def test_a_reply_with_read_after_marks_the_dialog_read_up_to_itself(app_factory: AppFactory,
                                                                         fake: FakeTelegram) -> None:
    """D-OBX-12: the dialog is read up to the account's own message, by a task of its own of the lowest priority."""
    player = 7801
    fake.add_chat(player, "private", "player", members=(ACCOUNT,))
    app = await started(app_factory())
    create = app.modules[0].services.outbox  # type: ignore[union-attr]
    assert create is not None
    await create(OutboundDraft(chat_id=player, text="Пришлите ваш ID", rule="test", kind="client_reply",
                               via_account=ACCOUNT, read_after=True, dedup_key="test:read"), "test")
    await wait_for(lambda: fake.reads, what="the dialog read")
    sent = await app.db.pool.fetchval("SELECT delivered_msg_id FROM outbound_tasks WHERE dedup_key = 'test:read'")
    assert fake.reads == [(ACCOUNT, player, sent)]
    assert await app.db.pool.fetchval("SELECT priority FROM outbound_tasks WHERE action = 'read'") == 10
