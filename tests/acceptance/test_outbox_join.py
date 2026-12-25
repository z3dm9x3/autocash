"""Outbox: the action join (D-OBX-25) - an account of the pool enters a chat by an invite link or a @username, one time;
the link is a secret."""

from __future__ import annotations

import logging
from typing import Any

import pytest

from autocash.core.app import App
from autocash.core.outbox.OBX_tasks import OutboundDraft, insert_outbound
from autocash.core.telegram.api import FloodWait, TelegramError, invite_hash
from tests.conftest import ACCOUNT, LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import ACC2, started, wait_for

CHANNEL = -1001000000901
SECRET = "AbCdEf_Secret-01"
LINK = f"https://t.me/+{SECRET}"


def draft(ref: str = LINK, key: str = "test:join") -> OutboundDraft:
    return OutboundDraft(chat_id=ACCOUNT, text=ref, rule="test", action="join", via_account=ACCOUNT, sender="user",
                         priority=2, dedup_key=key)


async def join(app: App, ref: str = LINK, key: str = "test:join") -> Any:
    create = app.modules[0].services.outbox  # type: ignore[union-attr]
    assert create is not None
    await create(draft(ref, key), "test")
    return await over(app, key)


async def over(app: App, key: str = "test:join") -> Any:
    async def row() -> Any:
        return await app.db.pool.fetchrow(
            "SELECT * FROM outbound_tasks WHERE dedup_key = $1 AND finished_at IS NOT NULL", key)

    await wait_for(row, what="the join is over")
    return await row()


@pytest.fixture
async def app(app_factory: AppFactory, fake: FakeTelegram) -> App:
    fake.add_chat(CHANNEL, "channel", "Promo 9", members=(ACC2,))
    fake.links[SECRET] = CHANNEL
    return await started(app_factory(accounts=(ACCOUNT, ACC2)))


def test_what_is_an_invite_link() -> None:
    for ref in (LINK, f"t.me/joinchat/{SECRET}", f"tg://join?invite={SECRET}", f"http://telegram.me/+{SECRET}/"):
        assert invite_hash(ref) == SECRET
    for ref in ("@promo", "t.me/promo", "https://t.me/+79991234567", "https://example.com/+AbCdEf_Secret"):
        assert invite_hash(ref) is None


async def test_an_account_joins(app: App, fake: FakeTelegram) -> None:
    row = await join(app)
    assert (row["status"], row["result_chat_id"], row["account_id"]) == ("delivered", CHANNEL, ACCOUNT)
    assert fake.joins == [(ACCOUNT, CHANNEL)]
    assert ACCOUNT in app.pool.membership.members(CHANNEL)  # at once, no update of Telegram came
    # a member already, and by the @username: done, nobody enters again
    fake.usernames["promo9"] = CHANNEL
    for ref, key in ((LINK, "again"), ("@promo9", "name")):
        row = await join(app, ref, key)
        assert (row["status"], row["result_chat_id"]) == ("delivered", CHANNEL)
    assert len(fake.joins) == 1


async def test_the_answers_that_end_a_join(app: App, fake: FakeTelegram) -> None:
    fake.by_request.add(CHANNEL)
    row = await join(app, key="request")
    assert (row["status"], row["reason_code"], row["attempts"]) == ("not_delivered", "INVITE_REQUEST_SENT", 1)
    row = await join(app, "https://t.me/+GoneGoneGone", "expired")
    assert (row["reason_code"], row["attempts"]) == ("INVITE_HASH_EXPIRED", 1)
    fake.fail_next(ACCOUNT, TelegramError("CHANNELS_TOO_MUCH"), method="join")
    row = await join(app, key="many")
    assert (row["reason_code"], row["attempts"]) == ("CHANNELS_TOO_MUCH", 1)
    assert fake.joins == []


async def test_a_flood_wait_and_a_lost_answer(app: App, fake: FakeTelegram) -> None:
    fake.fail_next(ACCOUNT, FloodWait(0.3), method="join")
    fake.fail_next(ACCOUNT, OSError("lost"), method="join")
    row = await join(app)
    assert row["status"] == "delivered" and fake.joins == [(ACCOUNT, CHANNEL)]
    results = await app.db.pool.fetch("SELECT result FROM outbound_attempts WHERE task_id = $1 ORDER BY id", row["id"])
    assert [r["result"] for r in results] == ["flood_wait", "error", "joined"]


async def test_a_restart_in_the_middle_joins_once(app: App, app_factory: AppFactory, fake: FakeTelegram) -> None:
    """The account entered, Autocash went down before it was written: the same task ends with the same chat."""
    async with app.db.pool.acquire() as con:
        task = await insert_outbound(con, draft(), parent_trace_id=None, module="test", ttl_s=600, config_version="1")
        await con.execute("UPDATE outbound_tasks SET stage = 'sending', status = 'in_progress', account_id = $2, "
                          "attempts = 1 WHERE id = $1", task, ACCOUNT)
    await fake.client(ACCOUNT).join(LINK)
    await app.stop()
    again = await started(app_factory(accounts=(ACCOUNT, ACC2)))
    row = await over(again)
    assert (row["status"], row["result_chat_id"]) == ("delivered", CHANNEL)
    assert fake.joins == [(ACCOUNT, CHANNEL)]


async def test_the_link_is_a_secret(app: App, fake: FakeTelegram, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        await join(app)
        await join(app, "https://t.me/+SecretButGone01", "gone")
        fake.fail_next(ACCOUNT, RuntimeError("our own error"), times=9, method="join")
        await join(app, "https://t.me/+SecretAndBroken", "broken")
        await wait_for(lambda: any(chat == LOGS for _, chat, _, _ in fake.sent), what="the card in logs")
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("autocash"))
    errors = "\n".join(str(dict(r)) for r in await app.db.pool.fetch("SELECT * FROM errors"))
    cards = "\n".join(text for _, chat, text, _ in fake.sent if chat == LOGS)
    for said in (ours, errors, cards):
        assert "Secret" not in said


@pytest.mark.parametrize("bad", [{"text": ""}, {"via_account": None}, {"chat_id": CHANNEL}])
async def test_a_wrong_draft(app: App, bad: dict[str, Any]) -> None:
    one = draft()
    for name, value in bad.items():
        setattr(one, name, value)
    async with app.db.pool.acquire() as con:
        with pytest.raises(ValueError, match="join"):
            await insert_outbound(con, one, parent_trace_id=None, module="test", ttl_s=60, config_version="1")
