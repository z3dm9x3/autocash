"""SS: /history <TGID> (D-SS-13) - the dialog of the account with a person, as a text file."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from autocash.core.telegram.api import FloodWait
from autocash.modules.orders.orders_module import OrdersModule
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_module import RoleManagerModule
from autocash.modules.silent_seeker.SS_history import parse, render
from autocash.modules.silent_seeker.SS_module import SilentSeekerModule
from autocash.modules.silent_seeker.SS_tests.SS_test_scan import DEV, ask, ss_app, ss_cfg
from tests.conftest import ACCOUNT, LOGS, PLAYER, AppFactory
from tests.fake_telegram.server import FakeMessage, FakeTelegram
from tests.helpers import sent_by, started, wait_for

T1 = datetime.now(UTC).replace(microsecond=0) - timedelta(days=2)


def dialog(fake: FakeTelegram, count: int, with_media: bool = False) -> None:
    """The private dialog of ACCOUNT with PLAYER: the player writes, the account answers."""
    fake.add_chat(PLAYER, "private", "player", members=(ACCOUNT,))
    for i in range(count):
        sender = PLAYER if i % 2 == 0 else ACCOUNT
        fake.post(PLAYER, sender, f"сообщение {i}", date=T1 + timedelta(minutes=i))
    if with_media:
        fake.post(PLAYER, PLAYER, "чек", date=T1 + timedelta(hours=1), media_type="document", file_name="check.pdf")


def files(fake: FakeTelegram, chat: int = LOGS) -> list[FakeMessage]:
    return [m for m in fake.chats[chat].messages if m.file_name is not None]


async def file_arrived(fake: FakeTelegram, chat: int = LOGS) -> FakeMessage:
    await wait_for(lambda: bool(files(fake, chat)), timeout=30, what="the file with the dialog")
    return files(fake, chat)[-1]


async def test_history_sends_the_dialog_as_a_file(app_factory: AppFactory, fake: FakeTelegram,
                                                  config: dict[str, Any]) -> None:
    dialog(fake, 230, with_media=True)  # three pages of the account
    await ss_app(app_factory, ss_cfg(config, history_per_minute=6000.0))
    before = fake.calls["getHistory"]
    answer = await ask(fake, f"/history {PLAYER}", "читаю")
    assert f"с {PLAYER}" in answer and "до 2000 сообщений" in answer
    sent = await file_arrived(fake)
    assert sent.file_name == f"history_{ACCOUNT}_{PLAYER}.txt" and sent.media_type == "document"
    assert sent.text == f"Диалог аккаунта {ACCOUNT} с {PLAYER}: сообщений 231."
    content = sent.file_text or ""
    assert content.splitlines()[0].startswith(f"Диалог аккаунта {ACCOUNT} с {PLAYER} — сообщений 231")
    assert "Игрок:" in content and "Аккаунт:" in content and "сообщение 229" in content
    assert "(document check.pdf):" in content or "document check.pdf" in content
    assert content.index("сообщение 0") < content.index("сообщение 1") < content.index("сообщение 229")
    assert fake.calls["getHistory"] - before == 4  # three pages and the empty one that ends it


async def test_history_n_limits_the_messages(app_factory: AppFactory, fake: FakeTelegram,
                                             config: dict[str, Any]) -> None:
    dialog(fake, 30)
    await ss_app(app_factory, ss_cfg(config, history_per_minute=6000.0))
    await ask(fake, f"/history {PLAYER} 5", "читаю")
    sent = await file_arrived(fake)
    assert "сообщений 5" in sent.text and "Прочитаны первые сообщения" in sent.text
    body = sent.file_text or ""
    assert "сообщение 4" in body and "сообщение 5" not in body


async def test_history_without_a_dialog_says_so(app_factory: AppFactory, fake: FakeTelegram,
                                               config: dict[str, Any]) -> None:
    dialog(fake, 3)
    fake.add_chat(7002, "private", "empty", members=(ACCOUNT,))  # a dialog with nothing in it
    await ss_app(app_factory, ss_cfg(config, history_per_minute=6000.0))
    for tgid in (9999, 7002):  # unknown to the account / empty
        text = await ask(fake, f"/history {tgid}", "Истории с этим игроком у аккаунта нет.")
        assert text == "Истории с этим игроком у аккаунта нет."
    assert files(fake) == []


async def test_history_formats_and_rights(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    dialog(fake, 3)
    await ss_app(app_factory, ss_cfg(config, history_per_minute=6000.0))
    assert "Формат" in await ask(fake, "/history", "Формат")
    assert "Формат" in await ask(fake, "/history abc", "Формат")
    assert "от 1 до 2000" in await ask(fake, "/history 7001 0", "от 1 до")
    before = len(sent_by(fake, LOGS))
    fake.post(LOGS, PLAYER, f"/history {PLAYER}")  # not admin / dev: nothing in the chat
    await ask(fake, f"/history {PLAYER}", "читаю")
    sent = await file_arrived(fake)
    assert sum("читаю" in t for _, t in sent_by(fake, LOGS)[before:]) == 1 and sent is files(fake)[0]
    assert len(files(fake)) == 1  # the player got no file


async def test_history_one_reading_per_account(app_factory: AppFactory, fake: FakeTelegram,
                                               config: dict[str, Any]) -> None:
    dialog(fake, 250)
    await ss_app(app_factory, ss_cfg(config, history_per_minute=1.0))  # slow: the first reading is still going
    await ask(fake, f"/history {PLAYER}", "читаю")
    again = await ask(fake, f"/history {PLAYER}", "уже читает")
    assert f"Аккаунт {ACCOUNT} уже читает диалог с {PLAYER}" in again


async def test_history_of_the_account_itself_in_a_player_dialog_goes_to_logs(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    """The operator writes from the account in the dialog of a player: the file must not reach that player."""
    dialog(fake, 4)
    modules = [RoleManagerModule({DEV: "dev", ACCOUNT: "dev"}), PlayersModule(), OrdersModule(), SilentSeekerModule()]
    await started(app_factory(cfg=ss_cfg(config, history_per_minute=6000.0), modules=modules))
    fake.post(PLAYER, ACCOUNT, f"/history {PLAYER}")
    sent = await file_arrived(fake)  # in logs
    assert sent.chat_id == LOGS and files(fake, PLAYER) == []
    assert not any("читаю" in t for _, t in sent_by(fake, PLAYER))


async def test_history_waits_out_a_floodwait(app_factory: AppFactory, fake: FakeTelegram,
                                             config: dict[str, Any]) -> None:
    dialog(fake, 5)
    await ss_app(app_factory, ss_cfg(config, history_per_minute=6000.0, flood_extra=1.0))
    fake.fail_next(ACCOUNT, FloodWait(0.2), method="getHistory")
    await ask(fake, f"/history {PLAYER}", "читаю")
    sent = await file_arrived(fake)
    assert "сообщений 5" in sent.text


def test_parse_and_render() -> None:
    assert parse(["7001"], 2000) == (7001, 2000) and parse(["7001", "50"], 2000) == (7001, 50)
    for bad in ([], ["x"], ["0"], ["1", "2", "3"], ["1", "5000"], ["-5"]):
        try:
            parse(bad, 2000)
        except ValueError:
            continue
        raise AssertionError(f"{bad} must be refused")
    assert render(1, 2, [], datetime(2026, 12, 4, tzinfo=UTC)).startswith("Диалог аккаунта 1 с 2 — сообщений 0")
