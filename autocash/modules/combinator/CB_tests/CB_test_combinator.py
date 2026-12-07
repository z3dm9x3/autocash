"""CB: /cb end to end on the fake Telegram and a real PostgreSQL (CB_readme.md, D-CB-1..5)."""

from __future__ import annotations

from typing import Any

import pytest

from autocash.core.app import App
from autocash.modules.combinator.CB_module import CombinatorModule
from tests.conftest import ACCOUNT, KASSA2, LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import sent_by, started, wait_for

ADMIN = 8001
CASHER = 8002
PLAYER = 9401
BOT = 5101  # the bot that receives the forward and the text
TECH = KASSA2
CMD = "/cb to:@mbkassa_rucash_bot fwd reply:/mailing"


@pytest.fixture
def cfg(config: dict[str, Any]) -> dict[str, Any]:
    config["modules"] = {"combinator": {"config": {"status_ttl_s": 0.5, "next_wait_s": 3}}}
    config["users"] = {ADMIN: ["admin"], CASHER: ["casher"]}
    return config


async def cb_app(app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> App:
    fake.add_chat(BOT, "private", "mbkassa bot", members=(ACCOUNT,))
    fake.usernames["mbkassa_rucash_bot"] = BOT
    return await started(app_factory(cfg=cfg, modules=[CombinatorModule()]))


def bot_messages(fake: FakeTelegram) -> list[Any]:
    return fake.chats[BOT].messages


def status_texts(fake: FakeTelegram) -> list[str]:
    return [text for _, text in sent_by(fake, TECH) if text.startswith("CB")]


async def runs(app: App) -> list[Any]:
    return list(await app.db.pool.fetch("SELECT * FROM cb_runs ORDER BY id"))


async def test_forward_the_answered_message_then_answer_it_with_a_text(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await cb_app(app_factory, fake, cfg)
    promo = fake.post(TECH, PLAYER, "Акция недели: бонус 10%")
    command = fake.post(TECH, ADMIN, CMD, reply_to=promo.id_for(ACCOUNT))
    await wait_for(lambda: len(bot_messages(fake)) == 2, what="the forward and the text in the bot dialog")
    forwarded, mailing = bot_messages(fake)
    assert forwarded.forwarded and forwarded.text == "Акция недели: бонус 10%"
    assert fake.forwards == [(ACCOUNT, BOT, TECH, promo.id_for(ACCOUNT), forwarded.id_for(ACCOUNT))]
    assert mailing.text == "/mailing" and mailing.reply_to == forwarded.id_for(ACCOUNT)  # an answer to the copy
    # The status answers the command, goes to its final text by an edit, then is deleted.
    await wait_for(lambda: any("✅ выполнено" in e[3] for e in fake.edits), what="the final status")
    status = next(m for m in fake.chats[TECH].messages if m.sender_id == ACCOUNT)
    assert status.reply_to == command.id_for(ACCOUNT)
    assert status_texts(fake)[0].startswith("CB #1 ⏳ поставлено: fwd → reply «/mailing» · @mbkassa_rucash_bot")
    await wait_for(lambda: status.deleted, what="the status deleted")
    [run] = await runs(app)
    assert (run["state"], run["target"], run["account_id"], run["steps"], run["closed"]) == (
        "done", BOT, ACCOUNT, 2, True)
    rows = await app.db.pool.fetch(
        "SELECT rule, action, status, binding FROM outbound_tasks WHERE module = 'combinator' ORDER BY id")
    assert [(r["rule"], r["action"], r["status"]) for r in rows][:3] == [
        ("cb.fwd", "forward", "delivered"), ("cb.status", "send", "delivered"), ("cb.reply", "send", "delivered")]


async def test_a_link_and_the_next_forwarded_message_are_sources(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    await cb_app(app_factory, fake, cfg)
    promo = fake.post(TECH, PLAYER, "по ссылке")
    fake.post(TECH, CASHER, f"/cb to:{BOT} fwd:https://t.me/c/{str(TECH)[4:]}/{promo.id_for(ACCOUNT)} send:ok")
    await wait_for(lambda: [m.text for m in bot_messages(fake)] == ["по ссылке", "ok"], what="link source")
    assert bot_messages(fake)[1].reply_to is None  # send: not an answer
    fake.post(TECH, ADMIN, "/cb to:@mbkassa_rucash_bot fwd:next reply:/mailing")
    await wait_for(lambda: any("жду пересланное" in t for t in status_texts(fake)), what="waiting for the forward")
    fake.post(TECH, PLAYER, "чужое пересланное", forwarded=True)  # not the author's: skipped
    fake.post(TECH, ADMIN, "пересланное админом", forwarded=True)
    await wait_for(lambda: [m.text for m in bot_messages(fake)][2:] == ["пересланное админом", "/mailing"],
                   what="the next forwarded message")


async def test_failures_are_shown_in_the_status_and_stop_the_chain(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app = await cb_app(app_factory, fake, cfg)
    promo = fake.post(TECH, PLAYER, "x")
    fake.post(TECH, ADMIN, "/cb to:@nobody_bot fwd reply:/mailing", reply_to=promo.id_for(ACCOUNT))
    await wait_for(lambda: any("USERNAME_NOT_OCCUPIED" in t for t in status_texts(fake)), what="unknown receiver")
    fake.chats[BOT].readonly.add(ACCOUNT)  # the bot dialog refuses the forward: /mailing must never go
    fake.post(TECH, ADMIN, CMD, reply_to=promo.id_for(ACCOUNT))
    await wait_for(lambda: any("❌ шаг 1 (fwd): CHAT_WRITE_FORBIDDEN" in e[3] for e in fake.edits),
                   what="the failed step")
    await app.idle()
    assert bot_messages(fake) == [] and [r["state"] for r in await runs(app)] == ["failed", "failed"]


async def test_mistakes_rights_and_the_db_stub(app_factory: AppFactory, fake: FakeTelegram,
                                               cfg: dict[str, Any]) -> None:
    app = await cb_app(app_factory, fake, cfg)
    fake.post(TECH, ADMIN, "/cb to:@mbkassa_rucash_bot fwd reply:/mailing")  # not an answer to a message
    fake.post(TECH, ADMIN, "/cb to:@mbkassa_rucash_bot !answer send:/mailing")
    fake.post(TECH, ADMIN, "/cb to:@mbkassa_rucash_bot fwd:db:42 reply:/mailing")
    await wait_for(lambda: len(status_texts(fake)) == 3, what="three answers")
    first, second, third = status_texts(fake)
    assert first.startswith("CB: fwd без ссылки") and "«!answer»" in second
    assert third == "CB: fwd:db:42 — источник «база данных» пока не подключён"
    fake.post(TECH, PLAYER, CMD)  # not staff: nothing in the chat, the refusal goes to logs
    await wait_for(lambda: any("команда: /cb" in t for _, t in sent_by(fake, LOGS)), what="the refusal in logs")
    await app.idle()
    assert len(status_texts(fake)) == 3 and await runs(app) == [] and bot_messages(fake) == []
    await wait_for(lambda: sum(m.deleted for m in fake.chats[TECH].messages if m.sender_id == ACCOUNT) == 3,
                   what="the answers deleted")
