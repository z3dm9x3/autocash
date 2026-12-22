"""D-OBX-17: the shares of the accounts in the router, a reaction added next to the own ones (not replacing them),
the account that has a reaction on the message already passes the task on, the check by a read."""

from __future__ import annotations

import asyncio
import time
from typing import Any, ClassVar

from autocash.core.app import App
from autocash.core.outbox.OBX_antiflood import Antiflood
from autocash.core.outbox.OBX_router import choose
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.modules.api import Context, Event, Module
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for

OTHER = 222
CHAT = -1001000000777


def test_shares_bots_first_then_people_under_their_share_never_a_refusal() -> None:
    af = Antiflood()
    now = time.monotonic()
    for account, writes in ((1, 10), (2, 5), (3, 2)):
        for i in range(writes):
            af.wrote(None, account, -100, at=now - 20 - i)
    share = {1: 0.85, 2: 0.30, 3: 0.50}.get
    rank = {1: 0, 2: 1, 3: 1}.get
    # The bot (1) is at 10/20 = 50% < 85%: it takes the task though it wrote the most.
    found = choose([1, 2, 3], af, lambda a: 0, share=lambda a: share(a) or 0.5, limit=lambda a: 20,
                   rank=lambda a: rank(a) or 0)
    assert found is not None and found.account_id == 1
    # Without the bot: 2 is at 25% < 30%, 3 at 10% < 50% - the least loaded of those under: 3.
    found = choose([2, 3], af, lambda a: 0, share=lambda a: share(a) or 0.5, limit=lambda a: 20)
    assert found is not None and found.account_id == 3
    # 3 has a reaction on the message: 2 takes it (25% < 30%).
    found = choose([2, 3], af, lambda a: 0, share=lambda a: share(a) or 0.5, limit=lambda a: 20, skip={3})
    assert found is not None and found.account_id == 2
    # Everybody over the share: the least loaded against its share, not a refusal.
    found = choose([2], af, lambda a: 0, share=lambda a: 0.1, limit=lambda a: 20)
    assert found is not None and found.account_id == 2


class Book:
    def __init__(self) -> None:
        self.own: dict[int, tuple[str, ...]] = {}
        self.checked: list[tuple[int, tuple[str, ...], tuple[tuple[str, int], ...]]] = []

    async def of(self, chat_id: int, msg_id: int) -> dict[int, tuple[str, ...]] | None:
        return dict(self.own)

    async def done(self, chat_id: int, msg_id: int, account: int, own: tuple[str, ...],
                   counts: tuple[tuple[str, int], ...]) -> None:
        self.own[account] = own
        self.checked.append((account, own, counts))


class Reacter(Module):
    name: ClassVar[str] = "reacter"

    def __init__(self) -> None:
        self.book = Book()

    async def start(self) -> None:
        assert self.services is not None
        self.services.set_reaction_book(self.book)

    async def handle(self, event: Event, ctx: Context) -> None:
        return None


async def _react(app: App, msg: int, emoji: str, key: str) -> None:
    create = app.modules[0].services.outbox  # type: ignore[union-attr]
    assert create is not None
    await create(OutboundDraft(chat_id=CHAT, text=emoji, rule="t", kind="notify", action="react",
                               target_msg_id=msg, dedup_key=key), "reacter")


async def test_a_reaction_goes_to_the_account_without_one_and_is_added_next_to_the_own(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    config["outbox"] = {**config["outbox"], "react_check_after_s": 0.1, "react_recheck_after_s": 0.1}
    fake.add_chat(CHAT, "supergroup", "Kassa", members=(ACCOUNT, OTHER))
    mod = Reacter()
    app = await started(app_factory(cfg=config, modules=[mod], accounts=(ACCOUNT, OTHER)))
    msg = fake.post(CHAT, 999, "[ВЫВОД] Код: Ab12")
    mid = msg.id_for(ACCOUNT)
    fake.set_reactions(msg, 1, {ACCOUNT: ("👀",)})
    mod.book.own = {ACCOUNT: ("👀",)}

    await _react(app, mid, "💯", "r1")  # ACCOUNT has 👀 there: OTHER puts the 💯
    await wait_for(lambda: any(d[0] == OTHER and "💯" in d[1] for d in mod.book.checked), timeout=30, what="checked")
    assert fake.reactions == [(OTHER, CHAT, mid, "💯")]
    assert msg.mine == {ACCOUNT: ("👀",), OTHER: ("💯",)}

    await _react(app, mid, "👍", "r2")  # both have one: added next to the own, the check confirms it
    await wait_for(lambda: len(mod.book.checked) == 2, timeout=30, what="the second check")
    account, own, _ = mod.book.checked[-1]
    assert set(own) == set(msg.mine[account]) and "👍" in own and len(own) == 2

    fake.react_limit = 1  # no premium: the own reaction is replaced - the check sees it, an error in the journal
    await _react(app, mid, "🔥", "r3")

    async def journal() -> int:
        await app.writer.flush()
        return int(await app.db.pool.fetchval("SELECT count(*) FROM errors WHERE kind = 'outbox_reaction'"))

    for _ in range(100):
        if await journal():
            break
        await asyncio.sleep(0.2)
    assert await journal() == 1


async def test_a_lost_reaction_is_put_again_once_unless_a_newer_one_was_asked_for(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    """D-OBX-19."""
    config["outbox"] = {**config["outbox"], "react_check_after_s": 0.3, "react_recheck_after_s": 0.5}
    fake.add_chat(CHAT, "supergroup", "Kassa", members=(ACCOUNT,))
    mod = Reacter()
    app = await started(app_factory(cfg=config, modules=[mod]))
    msg = fake.post(CHAT, 999, "one")
    mid = msg.id_for(ACCOUNT)
    await _react(app, mid, "👍", "l1")
    await wait_for(lambda: len(fake.reactions) == 1, what="the reaction")
    msg.mine, msg.emoji = {}, ()  # Telegram lost it
    await wait_for(lambda: len(fake.reactions) == 2 and "👍" in mod.book.own.get(ACCOUNT, ()), what="put again")
    await app.writer.flush()
    assert await app.db.pool.fetchval("SELECT count(*) FROM errors WHERE kind = 'outbox_reaction'") == 0

    other = fake.post(CHAT, 999, "two")
    oid = other.id_for(ACCOUNT)
    await _react(app, oid, "👍", "l2")
    await wait_for(lambda: len(fake.reactions) == 3, what="the reaction on the second")
    other.mine, other.emoji = {}, ()
    mod.book.own = {}
    await _react(app, oid, "👎", "l3")
    await wait_for(lambda: len(fake.reactions) == 4, what="the newer reaction")
    await asyncio.sleep(2)
    assert [r[3] for r in fake.reactions if r[2] == oid] == ["👍", "👎"]


async def test_a_message_deleted_before_is_a_done_delete(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    """D-OBX-20."""
    fake.add_chat(CHAT, "supergroup", "Kassa", members=(ACCOUNT, OTHER))
    app = await started(app_factory(cfg=config, modules=[Reacter()], accounts=(ACCOUNT, OTHER)))
    msg = fake.post(CHAT, 999, "gone")
    fake.delete(msg)
    create = app.modules[0].services.outbox  # type: ignore[union-attr]
    assert create is not None
    await create(OutboundDraft(chat_id=CHAT, text="", rule="t", kind="notify", action="delete",
                               target_msg_id=msg.id_for(ACCOUNT), dedup_key="d1"), "reacter")
    await wait_for(lambda: app.db.pool.fetchval("SELECT status = 'delivered' FROM outbound_tasks "
                                                "WHERE dedup_key = 'd1'"), what="the delete done")
    assert await app.db.pool.fetchval("SELECT string_agg(result, ',') FROM outbound_attempts") == "already_gone"
