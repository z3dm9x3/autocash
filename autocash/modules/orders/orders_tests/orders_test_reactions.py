"""orders: the reactions on the messages of the requests, the reaction book of the Outbox (D-ORDERS-23, D-OBX-17)."""

from __future__ import annotations

import json
from typing import Any

from autocash.modules.orders import orders_reactions
from autocash.modules.orders.orders_tests.orders_test_banks import BOT, WW, card, orders_app
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import wait_for


async def test_a_reaction_event_and_a_checked_task_fill_the_reactions_of_the_request(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    app = await orders_app(app_factory, fake, config)
    pool = app.db.pool
    msg = fake.post(WW, BOT, card("Сбербанк"))
    mid = msg.id_for(ACCOUNT)
    await wait_for(lambda: pool.fetchval("SELECT count(*) FROM orders_withdrawals WHERE chat_id = $1", WW),
                   timeout=30, what="the withdrawal")
    fake.set_reactions(msg, 2, {ACCOUNT: ("👀",)}, emoji={"👀": 2})

    async def field() -> dict[str, Any]:
        raw = await pool.fetchval("SELECT reactions FROM orders_withdrawals WHERE chat_id = $1 AND msg_id = $2",
                                  WW, mid)
        return json.loads(raw) if isinstance(raw, str) else dict(raw or {})

    async def seen() -> bool:
        return (await field()).get(str(ACCOUNT)) == ["👀"]

    await wait_for(seen, timeout=30, what="the event in the field")
    assert (await field())["all"] == {"👀": 2}
    book = orders_reactions.ReactionBook(pool)
    assert await book.of(WW, mid) == {ACCOUNT: ("👀",)}
    await book.done(WW, mid, 222, ("💯",), (("👀", 2), ("💯", 1)))
    assert await book.of(WW, mid) == {ACCOUNT: ("👀",), 222: ("💯",)}
    assert (await field())["all"] == {"👀": 2, "💯": 1}
    assert await book.of(WW, 999999) is None
