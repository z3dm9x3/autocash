"""Outbox: a send «as a person» (D-OBX-23) - origin human, the echo to its sender, one processing for the whole pool."""

from __future__ import annotations

from typing import Any, ClassVar

import pytest

from autocash.core.app import App
from autocash.core.extractor.normalize import text_hash
from autocash.core.gateway.gateway import OwnMessages
from autocash.core.outbox.OBX_tasks import OutboundDraft, chain_step
from autocash.core.telegram.api import RandomIdDuplicate, RawEvent
from autocash.modules.api import Context, Event, Module
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import ACC2, started, wait_for

GROUP = -5546  # a basic group: every account has its own numbers of messages


class Listener(Module):
    name = "listener"
    subscriptions: ClassVar[list[str]] = ["command.ping"]
    commands: ClassVar[list[str]] = ["ping"]
    commands_any_chat: ClassVar[list[str]] = ["ping"]  # the group is not read (presence), as cbc
    express_path = True

    def __init__(self) -> None:
        self.seen: list[tuple[int, str, str]] = []  # (the account that got it, the text, origin)
        self.handled: list[tuple[int | None, str]] = []

    def express(self, event: RawEvent, origin: str, received: float) -> None:
        if event.chat_id == GROUP:
            self.seen.append((event.account_id, event.text, origin))

    async def handle(self, event: Event, ctx: Context) -> None:
        self.handled.append((event.record.sender_id, event.record.origin))


async def _app(app_factory: AppFactory, fake: FakeTelegram) -> tuple[App, Listener, Any]:
    fake.echo = False  # as Telethon: no update about an own message
    fake._acct_seq[ACC2] = 500  # the numbers differ
    fake.add_chat(GROUP, "group", "cbc", members=(ACCOUNT, ACC2))
    module = Listener()
    app = await started(app_factory(accounts=(ACCOUNT, ACC2), modules=[module]))
    assert module.services is not None and module.services.outbox is not None
    return app, module, module.services.outbox


def _draft(account: int, text: str, key: str, **kw: Any) -> OutboundDraft:
    return OutboundDraft(chat_id=GROUP, text=text, rule="t", via_account=account, entities=[], as_human=True,
                         dedup_key=key, **kw)


async def _delivered(app: App, key: str) -> None:
    await wait_for(lambda: app.db.pool.fetchval(
        "SELECT status = 'delivered' FROM outbound_tasks WHERE dedup_key = $1", key), what=key)


async def test_a_command_of_each_account_runs_once_as_of_a_person(app_factory: AppFactory, fake: FakeTelegram) -> None:
    app, module, create = await _app(app_factory, fake)
    for account in (ACCOUNT, ACC2):
        module.seen.clear()
        module.handled.clear()
        await create(_draft(account, "/ping раз", f"t:{account}"), "test")
        await wait_for(lambda: len(module.seen) == 2, what="both accounts saw it")
        assert sorted(module.seen) == [(ACCOUNT, "/ping раз", "human"), (ACC2, "/ping раз", "human")]
        await wait_for(lambda: module.handled, what="handled")
        await fake.drain()
        await create(OutboundDraft(chat_id=GROUP, text="/ping", rule="t", via_account=account,
                                   dedup_key=f"t:mark:{account}"), "test")  # a mark: everything before is done
        await wait_for(lambda: len(module.handled) >= 2, what="the mark")
        assert module.handled == [(account, "human"), (account, "system")]  # once, though both accounts have it
    assert await app.db.pool.fetchval("SELECT count(*) FROM outbound_tasks WHERE as_human") == 2


async def test_a_usual_send_stays_system_and_does_not_mark_a_person(app_factory: AppFactory,
                                                                     fake: FakeTelegram) -> None:
    app, module, create = await _app(app_factory, fake)
    await create(OutboundDraft(chat_id=GROUP, text="текст", rule="t", via_account=ACCOUNT, dedup_key="t:sys"), "test")
    await _delivered(app, "t:sys")
    await wait_for(lambda: module.seen, what="the usual send")
    assert module.seen == [(ACC2, "текст", "system")]  # its sender gets no update and no echo
    await create(_draft(ACCOUNT, "текст", "t:hum"), "test")  # the same text a moment later, as a person
    await wait_for(lambda: len(module.seen) == 3, what="the human send and its echo")
    assert sorted(module.seen[1:]) == [(ACCOUNT, "текст", "human"), (ACC2, "текст", "human")]


async def test_a_failed_echo_is_an_error_and_never_a_second_send(app_factory: AppFactory, fake: FakeTelegram) -> None:
    app, module, create = await _app(app_factory, fake)
    fake.fail_next(ACCOUNT, ValueError("broken read"), method="getMessages")
    await create(_draft(ACCOUNT, "раз", "t:1"), "test")
    errors = "SELECT count(*) FROM errors WHERE kind = 'outbox_echo'"
    await wait_for(lambda: app.db.pool.fetchval(errors), what="the error of the echo")
    await _delivered(app, "t:1")
    # delivered by an earlier attempt: the number of the message is unknown
    fake.fail_next(ACCOUNT, RandomIdDuplicate(), method="send")
    await create(_draft(ACCOUNT, "два", "t:2"), "test")
    await _delivered(app, "t:2")
    await wait_for(lambda: app.db.pool.fetchval(f"SELECT ({errors}) = 2"), what="the second error")
    assert [t for _, _, t, _ in fake.sent] == ["раз"]
    assert [s for s in module.seen if s[0] == ACCOUNT] == []


async def test_what_may_not_go_as_a_person(app_factory: AppFactory, fake: FakeTelegram) -> None:
    app, _, create = await _app(app_factory, fake)
    step = [chain_step(OutboundDraft(chat_id=GROUP, text="x", rule="t"), reply_prev=False)]
    bad = [OutboundDraft(chat_id=GROUP, text="x", rule="t", as_human=True),  # no account
           _draft(ACCOUNT, "👍", "t:b1", action="react", target_msg_id=1),
           _draft(ACCOUNT, "x", "t:b2", chain=step),
           _draft(ACCOUNT, "x", "t:b3", markup={"inline": [[{"text": "a", "data": "b"}]]})]
    for draft in bad:
        with pytest.raises(ValueError):
            await create(draft, "test")
    with pytest.raises(ValueError):
        chain_step(_draft(ACCOUNT, "x", "t:b4"), reply_prev=False)
    with pytest.raises(ValueError):
        await app._express(ACCOUNT, [_draft(ACCOUNT, "x", "t:b5")], "test", 5.0)
    assert fake.sent == [] and not await app.db.pool.fetchval("SELECT count(*) FROM outbound_tasks")


def test_typed_forgets_the_same_text_of_the_system() -> None:
    own = OwnMessages()
    own.register(GROUP, "**текст**")
    assert own.is_own(GROUP, text_hash("текст"))
    own.typed(GROUP, "текст")
    assert not own.is_own(GROUP, text_hash("текст"))
