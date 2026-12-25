"""«⭐ Content» 4.0 (D-BOT-16, D-CBC-18) on the fake Telegram: /cbc 4.0 → «Рассылка» with a name and a free regularity,
/cbc_time_help in the middle of it, the list, /cbc_stop, /cbc_start, /cbc_del; «Один раз»; the morning message."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from autocash.bot.BOT_tests.BOT_test_content import BOT, DB, GROUP, MANAGER, TZ, answer, bot_sent, buttons, content_app
from autocash.bot.BOT_tests.BOT_test_content import T as TEXTS
from autocash.bot.BOT_tests.BOT_test_content import press as press_private
from autocash.bot.BOT_tests.BOT_test_content3 import WRITER, group_answer, group_sent, press
from autocash.modules.combinator.CBC import CBC_mailings, CBC_module
from autocash.modules.combinator.CBC import CBC_publish as publish
from autocash.modules.combinator.CBC.CBC_rule import TIME_HELP
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import wait_for


def in_group(fake: FakeTelegram, text: str) -> bool:
    return any(m.text == text for m in fake.chats[GROUP].messages)


async def say(fake: FakeTelegram, text: str, wanted: str, who: int = MANAGER) -> None:
    """A command in the group cbc and its answer (by any account of the pool)."""
    fake.post(GROUP, who, text)
    await wait_for(lambda: in_group(fake, wanted), what=wanted)


async def test_a_named_mailing(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                               tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    publish.forget()
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    app.store.directory.users[MANAGER] = "manager"  # /cbc is for the staff
    assert not app.switches.is_on("cbc4")  # a new flow ships off: 3.0
    await say(fake, "/cbc 4.0", "CBC ✅ включён флоу рассылок 4.0")

    fake.post(GROUP, WRITER, "/start")
    menu = await group_answer(fake, TEXTS.menu, 0)
    press(fake, menu, "n")
    await group_answer(fake, TEXTS.create, 0)
    assert buttons(fake, GROUP, menu) == ["ct:km", "ct:ko", "ct:c"]
    press(fake, menu, "km")
    await group_answer(fake, f"{TEXTS.board4_title} (0)\n{TEXTS.board_empty}", 0)
    assert buttons(fake, GROUP, menu) == ["ct:ka", "ct:n"]
    press(fake, menu, "ka")
    await group_answer(fake, TEXTS.ask_name, 0)
    n = len(group_sent(fake))
    fake.post(GROUP, WRITER, "Бонус дня")
    target = await group_answer(fake, TEXTS.ask_target, n)
    press(fake, target, "tm:promo5")
    await group_answer(fake, TEXTS.ask_text, n)
    fake.post(GROUP, WRITER, "Забирай бонус", media_type="webpage")  # the preview of a link is no picture
    pic = await group_answer(fake, TEXTS.ask_pic, n)
    assert buttons(fake, GROUP, pic) == ["ct:np", "ct:x"]
    fake.post(GROUP, WRITER, "", media_type="photo")
    await group_answer(fake, TEXTS.ask_link, n)
    fake.post(GROUP, WRITER, "-")
    every = await group_answer(fake, TEXTS.ask_every, n)
    assert buttons(fake, GROUP, every) == ["ct:e:day", "ct:e:week", "ct:e:weekend", "ct:e:month", "ct:x"]
    await say(fake, "/cbc_time_help", TIME_HELP, WRITER)  # anyone in the dialog, and the step goes on
    assert await pool.fetchval("SELECT step FROM bot_content_drafts WHERE tg_id = $1", WRITER) == "every"
    n = len(group_sent(fake))
    fake.post(GROUP, WRITER, "иногда")
    await wait_for(lambda: any(t.startswith("Не понял регулярность") for t, _ in group_sent(fake)[n:]), what="a hint")
    fake.post(GROUP, WRITER, "3 раза в неделю")
    times = await group_answer(fake, TEXTS.ask_times, n)
    assert buttons(fake, GROUP, times) == ["ct:cl:1", "ct:cl:2", "ct:cl:3", "ct:cl:4", "ct:cc", "ct:x"]
    press(fake, times, "cc")
    await group_answer(fake, TEXTS.ask_own_time, n)
    fake.post(GROUP, WRITER, "25")
    await wait_for(lambda: any(t.startswith("Нет такого времени: 25") for t, _ in group_sent(fake)), what="an error")
    fake.post(GROUP, WRITER, "15:35, 21")
    head = "Рассылка «Бонус дня»\n3 раза в неделю (Пн, Ср, Пт), в 15:35, 21:00\nБлижайшие отправки: "
    await wait_for(lambda: any(t.startswith(head) for t, _ in group_sent(fake)), what="the approval")
    confirm = next(m for t, m in group_sent(fake) if t.startswith(head))
    assert buttons(fake, GROUP, confirm) == ["ct:ok", "ct:no"]
    await wait_for(lambda: pool.fetchval("SELECT 1 FROM outbound_tasks WHERE rule = 'bot.content.forward' "
                                         "AND status = 'delivered'"), what="the forward")
    press(fake, confirm, "ok")
    await group_answer(fake, f"{TEXTS.approved}\n№1 «Бонус дня»", n)
    run = await pool.fetchrow("SELECT * FROM cbc.runs WHERE how = 'content'")
    assert (run["name"], run["sched"], run["state"]) == ("Бонус дня", "rule", "queued")
    assert run["clock"] == ["15:35", "21:00"]
    assert await pool.fetchval("SELECT title FROM cbc.texts") == "Бонус дня: текст"
    assert await pool.fetchval("SELECT title FROM cbc.pics WHERE id = $1", run["pic_id"]) == "Бонус дня пикча"
    await wait_for(lambda: pool.fetchval("SELECT card_msg FROM cbc.pics"), what="the card of the picture", timeout=30)
    assert any("«Бонус дня пикча»" in m.text for m in fake.chats[DB].messages)

    # stop: the send already with the Outbox is taken back; start: the same moment is sent, though its key was cancelled
    monkeypatch.setattr(CBC_module, "CHECK_S", 7200.0)  # given to the Outbox long before its time
    soon = datetime.now(UTC) + timedelta(hours=1)
    await pool.execute("UPDATE cbc.runs SET run_at = $1 WHERE id = 1", soon)
    await wait_for(lambda: pool.fetchval("SELECT 1 FROM outbound_tasks WHERE rule = 'cbc.content'"), what="queued")
    await say(fake, "/cbc_stop бонус дня", "Рассылка №1 «Бонус дня» остановлена ⏸")
    await wait_for(lambda: pool.fetchval("SELECT state = 'paused' FROM cbc.runs"), what="paused")
    assert await pool.fetchval("SELECT status FROM outbound_tasks WHERE rule = 'cbc.content'") == "cancelled"
    await say(fake, "/cbc_stop 1", "Рассылка №1 «Бонус дня» уже остановлена")
    await say(fake, "/cbc_start 1", "Рассылка №1 «Бонус дня» запущена ▶️")
    await wait_for(lambda: pool.fetchval("SELECT state = 'queued' AND gen = 1 FROM cbc.runs"), what="started")
    await pool.execute("UPDATE cbc.runs SET run_at = $1 WHERE id = 1", soon)
    await wait_for(lambda: pool.fetchval("SELECT 1 FROM outbound_tasks WHERE rule = 'cbc.content' "
                                         "AND finished_at IS NULL"), what="queued again")

    # the morning message: the mailings of today
    noon = datetime.now(TZ).replace(hour=9, minute=0, second=0, microsecond=0)
    await pool.execute("UPDATE cbc.runs SET run_at = $1 WHERE id = 1", noon + timedelta(hours=3))
    text = await CBC_mailings.digest_text(pool, noon, "Europe/Moscow")
    assert text is not None and "1. Бонус дня (№1) — 12:00" in text
    assert await CBC_mailings.digest_text(pool, noon - timedelta(days=30), "Europe/Moscow") is None

    await say(fake, "/cbc_del Бонус дня", "Рассылка №1 «Бонус дня» удалена ♻️")
    await wait_for(lambda: pool.fetchval("SELECT state = 'cancelled' FROM cbc.runs"), what="deleted")
    await say(fake, "/cbc_start Бонус дня", "Рассылки «Бонус дня» нет")
    fake.post(GROUP, WRITER, "/cbc_del 1")  # no role: the chat gets nothing
    await asyncio.sleep(1)
    assert not in_group(fake, "Рассылки «1» нет")


async def test_once_and_the_dialog_with_the_bot(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                                tmp_path: Any) -> None:
    publish.forget()
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    await app.switches.set("cbc4", True, MANAGER)
    fake.post(MANAGER, MANAGER, "/start")
    menu = await answer(fake, TEXTS.manager_menu, 0)
    await press_private(fake, menu, "n")
    await answer(fake, TEXTS.create, 0)
    await press_private(fake, menu, "ko")
    await answer(fake, TEXTS.ask_target, 0)
    await press_private(fake, menu, "to:rucash_bot")
    await answer(fake, TEXTS.ask_pic, 0)
    await press_private(fake, menu, "np")
    await answer(fake, TEXTS.ask_text, 0)
    n = len(bot_sent(fake, MANAGER))
    fake.post(MANAGER, MANAGER, "Раздача")
    link = await answer(fake, TEXTS.ask_link, n)
    await press_private(fake, link, "nl")
    await answer(fake, TEXTS.ask_date, n)  # no «Как часто», no days of the week
    n = len(bot_sent(fake, MANAGER))
    fake.post(MANAGER, MANAGER, "/cbc_time_help")
    await answer(fake, TIME_HELP, n)
    await press_private(fake, link, "dt:1")
    await answer(fake, TEXTS.ask_time, n)
    fake.post(MANAGER, MANAGER, "15")
    await wait_for(lambda: any(t.startswith("Однократно, ") for t, _ in bot_sent(fake, MANAGER)), what="the schedule")
    confirm = next(m for t, m in bot_sent(fake, MANAGER) if t.startswith("Однократно, "))
    await press_private(fake, confirm, "ok")
    await answer(fake, f"{TEXTS.approved}\n№1", n)
    run = await pool.fetchrow("SELECT * FROM cbc.runs WHERE how = 'content'")
    assert (run["sched"], run["name"], run["clock"]) == ("once", None, ["15:00"])
    fake.post(MANAGER, MANAGER, "/cbc_stop 1")
    await answer(fake, "Рассылка №1 — однократная, её можно только удалить: /cbc_del 1", n)
    assert [m.sender_id for m in fake.chats[MANAGER].messages if m.text == TIME_HELP] == [BOT]  # one answer, not two
    assert ACCOUNT != BOT


async def test_a_mailing_in_private_and_the_morning_message(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any], tmp_path: Any, monkeypatch: Any) -> None:
    publish.forget()
    due = [False]
    monkeypatch.setattr(CBC_mailings, "digest_due", lambda now, at: due[0])
    app = await content_app(app_factory, fake, config, tmp_path)
    pool = app.db.pool
    await app.switches.set("cbc4", True, MANAGER)
    fake.post(MANAGER, MANAGER, "/start")
    menu = await answer(fake, TEXTS.manager_menu, 0)
    await press_private(fake, menu, "ka")
    await answer(fake, TEXTS.ask_name, 0)
    n = len(bot_sent(fake, MANAGER))
    fake.post(MANAGER, MANAGER, "15")  # a number would be taken for the number of a mailing
    await wait_for(lambda: any(t.startswith("Название не может быть числом") for t, _ in bot_sent(fake, MANAGER)[n:]),
                   what="another name is asked")
    fake.post(MANAGER, MANAGER, "Касса")
    target = await answer(fake, TEXTS.ask_target, n)
    await press_private(fake, target, "tm:rucash_bot")
    await answer(fake, TEXTS.ask_text, n)
    fake.post(MANAGER, MANAGER, "Заходи в кассу", media_type="webpage")
    pic = await answer(fake, TEXTS.ask_pic, n)
    await press_private(fake, pic, "np")
    link = await answer(fake, TEXTS.ask_link, n)
    await press_private(fake, link, "nl")
    every = await answer(fake, TEXTS.ask_every, n)
    await press_private(fake, every, "e:day")
    times = await answer(fake, TEXTS.ask_times, n)
    await press_private(fake, times, "cl:2")
    head = "Рассылка «Касса»\nКаждый день, в 10:00, 19:00\n"
    await wait_for(lambda: any(t.startswith(head) for t, _ in bot_sent(fake, MANAGER)), what="the approval")
    await press_private(fake, next(m for t, m in bot_sent(fake, MANAGER) if t.startswith(head)), "ok")
    await answer(fake, f"{TEXTS.approved}\n№1 «Касса»", n)
    assert await pool.fetchval("SELECT title FROM cbc.texts") == "Касса: текст"

    midnight = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    # a stopped mailing is not in the list of today, so there is no message at all
    await pool.execute("UPDATE cbc.runs SET state = 'paused', run_at = $1", midnight + timedelta(hours=23, minutes=59))
    assert await CBC_mailings.digest_text(pool, datetime.now(TZ), "Europe/Moscow") is None
    await pool.execute("UPDATE cbc.runs SET state = 'queued'")
    due[0] = True

    def morning() -> list[str]:
        return [m.text for m in fake.chats[GROUP].messages if "1. Касса (№1) — " in m.text]

    await wait_for(morning, what="the morning message")
    await asyncio.sleep(1.5)
    assert len(morning()) == 1  # once a day
