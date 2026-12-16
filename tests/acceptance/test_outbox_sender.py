"""Outbox: who of the pool writes (D-OBX-16) - user / bot / any; the module's word, outbox.sender, the natural rule."""

from __future__ import annotations

from typing import Any

import pytest

from autocash.core.outbox.OBX_tasks import OutboundDraft, natural_sender
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for

BOT = 8960
GROUP = -1001000000961  # the account and the bot
USERS = -1001000000962  # the account only
BUTTONS = {"inline": [[{"text": "Взять", "data": "t:1:take"}]]}


def test_the_natural_rule() -> None:
    assert natural_sender("send", True) == "bot"
    assert natural_sender("react", False) == "any"  # a bot of the group first (D-OBX-17)
    assert natural_sender("click", False) == "user"
    assert natural_sender("send", False) == "any"
    assert natural_sender("pin", False) == "any"


async def _app(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> Any:
    fake.client(BOT, "bot")
    fake.add_chat(GROUP, "supergroup", "tasks", members=(ACCOUNT, BOT))
    fake.add_chat(USERS, "supergroup", "users", members=(ACCOUNT,))
    app = await started(app_factory(cfg=config, accounts=(ACCOUNT, BOT)))
    create = app.modules[0].services.outbox
    assert create is not None
    return app, create


async def _done(app: Any, key: str) -> Any:
    await wait_for(lambda: app.db.pool.fetchval(
        "SELECT finished_at IS NOT NULL FROM outbound_tasks WHERE dedup_key = $1", key), what=key)
    return await app.db.pool.fetchrow("SELECT * FROM outbound_tasks WHERE dedup_key = $1", key)


async def test_buttons_go_from_a_bot_and_reactions_too(app_factory: AppFactory, fake: FakeTelegram,
                                                              config: dict[str, Any]) -> None:
    app, create = await _app(app_factory, fake, config)
    for n in range(3):  # not by luck: every one of them
        await create(OutboundDraft(chat_id=GROUP, text=f"карточка {n}", rule="card", markup=BUTTONS,
                                   dedup_key=f"t:card:{n}"), "test")
    for n in range(3):
        row = await _done(app, f"t:card:{n}")
        assert (row["status"], row["account_id"]) == ("delivered", BOT)
    msg = fake.post(GROUP, 555, "заявка")
    for n in range(3):
        await create(OutboundDraft(chat_id=GROUP, text="👍", rule="react", action="react",
                                   target_msg_id=msg.ids.get(0) or msg.ids[ACCOUNT], dedup_key=f"t:react:{n}"),
                     "test")
    for n in range(3):
        row = await _done(app, f"t:react:{n}")
        assert row["account_id"] == BOT  # a reaction is «any»: the bot of the group takes it first (D-OBX-17)
    assert {a for a, *_ in fake.reactions} == {BOT}


async def test_the_config_and_the_module_name_the_sender(app_factory: AppFactory, fake: FakeTelegram,
                                                        config: dict[str, Any]) -> None:
    config.setdefault("outbox", {})["sender"] = {"test.board": "bot", "test": "user"}
    app, create = await _app(app_factory, fake, config)
    for n in range(3):
        await create(OutboundDraft(chat_id=GROUP, text="табло", rule="board", dedup_key=f"t:board:{n}"), "test")
        await create(OutboundDraft(chat_id=GROUP, text="лог", rule="log", dedup_key=f"t:log:{n}"), "test")
        await create(OutboundDraft(chat_id=GROUP, text="явно", rule="board", sender="user",
                                   dedup_key=f"t:own:{n}"), "test")
    for n in range(3):
        assert (await _done(app, f"t:board:{n}"))["account_id"] == BOT  # the rule wins over the module
        assert (await _done(app, f"t:log:{n}"))["account_id"] == ACCOUNT
        assert (await _done(app, f"t:own:{n}"))["account_id"] == ACCOUNT  # the module's word wins over the config


async def test_no_sender_of_the_kind_waits_and_a_wrong_binding_fails(app_factory: AppFactory, fake: FakeTelegram,
                                                                    config: dict[str, Any]) -> None:
    app, create = await _app(app_factory, fake, config)
    await create(OutboundDraft(chat_id=USERS, text="кнопки", rule="card", markup=BUTTONS, dedup_key="t:nobot"),
                 "test")
    await create(OutboundDraft(chat_id=GROUP, text="не тот", rule="x", via_account=BOT, sender="user",
                               dedup_key="t:wrong"), "test")
    row = await _done(app, "t:wrong")
    assert (row["status"], row["reason_code"]) == ("not_delivered", "SENDER_KIND")
    await wait_for(lambda: app.db.pool.fetchval(
        "SELECT status = 'waiting' FROM outbound_tasks WHERE dedup_key = 't:nobot'"), what="waits for a bot")
    assert not [s for s in fake.sent if s[1] == USERS]


async def test_buttons_of_an_account_or_in_a_dialog_unbound_are_refused() -> None:
    from autocash.core.outbox.OBX_tasks import insert_outbound

    for draft in (OutboundDraft(chat_id=GROUP, text="x", rule="x", markup=BUTTONS, sender="user"),
                  OutboundDraft(chat_id=555, text="x", rule="x", markup=BUTTONS),
                  OutboundDraft(chat_id=GROUP, text="x", rule="x", sender="robot")):
        with pytest.raises(ValueError):
            await insert_outbound(None, draft, parent_trace_id=None, module="t", ttl_s=1, config_version="")  # type: ignore[arg-type]


async def test_a_pin_without_admin_right_does_not_take_the_right_to_write(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    """D-OBX-18: CHAT_ADMIN_REQUIRED of a pin is not a ban on writing: the bot stays a sender of the chat."""
    from autocash.core.telegram.api import TelegramError

    app, create = await _app(app_factory, fake, config)
    fake.fail_next(BOT, TelegramError("CHAT_ADMIN_REQUIRED"), times=3, method="pin")
    await create(OutboundDraft(chat_id=GROUP, text="табло", rule="board", markup=BUTTONS, dedup_key="t:b1"), "test")
    row = await _done(app, "t:b1")
    msg = row["delivered_msg_id"]
    await create(OutboundDraft(chat_id=GROUP, text="", rule="pin", action="pin", pin_msg_id=msg, via_account=BOT,
                               dedup_key="t:pin"), "test")
    await _done(app, "t:pin")
    assert app.pool.membership.members(GROUP)[BOT] is True  # the pin did not take the right to write
