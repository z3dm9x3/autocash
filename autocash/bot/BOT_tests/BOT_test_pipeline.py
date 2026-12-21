"""Bot (D-BOT-2) end to end: the bot is an account of the pool (kind bot) on the fake Telegram; a message of a player
→ the menu with buttons through the Outbox; a press → an appeal of AS 1.0, «Опишите ваш вопрос» with the reply
keyboard, the card in the group botincome; «Закрыть обращение» → closed, the card edited. Away is silent in the bot."""

from __future__ import annotations

from typing import Any

from autocash.bot.BOT_config import BotTexts
from autocash.bot.BOT_module import BotModule
from autocash.core.app import App
from autocash.modules.autosup_1_0.AS_module import Autosup10Module
from autocash.modules.autosup_1_0.AW.AW_module import AwayModule
from autocash.modules.players.players_module import PlayersModule
from autocash.modules.role_manager.RM_ids import bare
from autocash.modules.role_manager.RM_module import RoleManagerModule
from tests.conftest import ACCOUNT, LOGS, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import started, wait_for

BOT = 8800
PLAYER = 8801
INCOME = -1001000000880
T = BotTexts()


def bot_sent(fake: FakeTelegram, chat_id: int) -> list[tuple[str, int]]:
    """What the bot wrote in the chat, without the message that takes away the keyboard of the old bot (D-BOT-9)."""
    return [(text, msg_id) for account, chat, text, msg_id in fake.sent
            if account == BOT and chat == chat_id and text != BotTexts().keyboard_cleared]


async def bot_app(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any], tmp_path: Any,
                  pg_dsn: str, testers: list[int] | None = None) -> App:
    env = tmp_path / "bot.env"
    env.write_text("BOT_TOKEN=1:x\nOWNER_ID=1\n", encoding="utf-8")
    config["modules"] = {"role_manager": {}, "players": {}, "autosup_1_0": {"config": {"accounts": []}},
                         "away": {"config": {"accounts_dir": str(tmp_path),
                                             "templates_file": str(tmp_path / "away.json")}},
                         "bot": {"config": {"env_file": str(env), "testers": testers or [],
                                                 # the operators always work: the texts do not depend on the hour
                                                 "botsup": {"operator_hours": "00:00-24:00"}}}}
    fake.client(BOT, "bot")
    fake.add_chat(PLAYER, "private", f"user {PLAYER}", members=(BOT,))
    fake.add_chat(INCOME, "supergroup", "bot income", members=(BOT,))
    fake.chats[LOGS].members.add(BOT)
    app = await started(app_factory(cfg=config, accounts=(ACCOUNT, BOT), modules=[
        RoleManagerModule(), PlayersModule(), Autosup10Module(), AwayModule(), BotModule()]))
    app.store.directory.set_group(bare(INCOME), "botincome")
    return app


async def test_menu_appeal_card_close(app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any],
                                      tmp_path: Any, pg_dsn: str) -> None:
    app = await bot_app(app_factory, fake, config, tmp_path, pg_dsn)
    fake.post(PLAYER, PLAYER, "здравствуйте")
    await wait_for(lambda: bot_sent(fake, PLAYER), what="the menu")
    (text, menu_id), = bot_sent(fake, PLAYER)
    assert text == T.menu
    markup = fake.markups[(BOT, PLAYER, menu_id)]
    assert [row[0]["text"] for row in markup["inline"]][-1] == "Позвать оператора"

    fake.press(BOT, PLAYER, menu_id, PLAYER, "m:operator")
    await wait_for(lambda: len(bot_sent(fake, PLAYER)) == 2, what="«Опишите ваш вопрос»")
    text, open_id = bot_sent(fake, PLAYER)[1]
    assert text == T.appeal_open and fake.markups[(BOT, PLAYER, open_id)] == {"keyboard": [[T.close_button]]}
    await wait_for(lambda: bot_sent(fake, INCOME), what="the card")
    card, _ = bot_sent(fake, INCOME)[0]
    assert "Обращение #" in card and "— открыто" in card and "кнопка: Позвать оператора" in card
    pool = app.db.pool
    assert await pool.fetchval("SELECT origin FROM as1_appeals WHERE tg_id = $1", PLAYER) == "bot"

    fake.post(PLAYER, PLAYER, "не приходит депозит")
    await wait_for(lambda: pool.fetchval("SELECT count(*) FROM as1_messages"), what="the message kept")
    await wait_for(lambda: any(c == INCOME and t.endswith("текст: не приходит депозит") for a, c, _, t in fake.edits),
                   what="the text of the player in the card")
    fake.post(PLAYER, PLAYER, T.close_button)
    await wait_for(lambda: len(bot_sent(fake, PLAYER)) == 3, what="closed")
    text, closed_id = bot_sent(fake, PLAYER)[2]
    assert text == T.appeal_closed and fake.markups[(BOT, PLAYER, closed_id)] == {"remove": True}
    await wait_for(lambda: any(c == INCOME and "— закрыто" in t for a, c, _, t in fake.edits), what="the card edited")
    assert await pool.fetchval("SELECT status FROM as1_appeals WHERE tg_id = $1", PLAYER) == "closed"
    # never an away reply in the dialog of the bot, and the user account sends no buttons
    assert [t for t, _ in bot_sent(fake, PLAYER)] == [T.menu, T.appeal_open, T.appeal_closed]
    assert all(account == BOT for account, chat, _, _ in fake.sent if chat == PLAYER)


async def test_a_tester_of_the_pool_gets_the_menu_others_not(app_factory: AppFactory, fake: FakeTelegram,
                                                              config: dict[str, Any], tmp_path: Any,
                                                              pg_dsn: str) -> None:
    """An account of the pool is not a player: the bot answers it only when it is in `testers` (the test drive)."""
    await bot_app(app_factory, fake, config, tmp_path, pg_dsn, testers=[ACCOUNT])
    fake.add_chat(ACCOUNT, "private", "acc", members=(BOT,))
    fake.post(ACCOUNT, ACCOUNT, "/start")
    await wait_for(lambda: bot_sent(fake, ACCOUNT), what="the menu to the tester")
    assert bot_sent(fake, ACCOUNT)[0][0] == T.menu


async def test_an_account_of_the_pool_typed_by_hand_gets_the_menu(app_factory: AppFactory, fake: FakeTelegram,
                                                                   config: dict[str, Any], tmp_path: Any,
                                                                   pg_dsn: str) -> None:
    """Dmitry writes to the bot by hand (origin human): answered without `testers`."""
    await bot_app(app_factory, fake, config, tmp_path, pg_dsn)
    fake.add_chat(ACCOUNT, "private", "acc", members=(BOT,))
    fake.post(ACCOUNT, ACCOUNT, "/start")
    await wait_for(lambda: bot_sent(fake, ACCOUNT), what="the menu")
    assert bot_sent(fake, ACCOUNT)[0][0] == T.menu
