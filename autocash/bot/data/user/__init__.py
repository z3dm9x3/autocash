"""The flow of the role `user` (D-BOT-2, D-BOT-5).

Without an open appeal: any message → the main menu (BOT_menu: buttons under the message, `menu` of the config;
visibility by `when`). Buttons:
- `action: menu` - its submenu (with «« Назад» / «Позвать оператора» at the bottom);
- `action: flow` - botsup (botsup/BS_flow.py): an appeal led by the engine of AS 1.0 with the buttons of the bot;
- `action: appeal` («Позвать оператора», «Почему меня заблокировали?» - scamer only) → an appeal of AS 1.0 to the
  operator (origin bot), «Опишите ваш вопрос» (+ the note out of the operator hours) with the reply keyboard
  «Закрыть обращение», the card to the groups `botincome`;
- `action: none` - nothing yet.
An appeal of botsup: the messages go to the engine. An appeal at the operator: the messages are kept in it and its
card is edited; «Закрыть обращение» closes it.
"""

from __future__ import annotations

from typing import Any

from autocash.bot import BOT_card, BOT_menu
from autocash.bot.BOT_router import BotMessage
from autocash.bot.botsup import BS_flow
from autocash.modules.autosup_1_0 import AS_api


async def handle(msg: BotMessage) -> None:
    appeal = await AS_api.active_bot(msg.pool, msg.user.tg_id, msg.bot_id)
    if msg.data is not None:
        await press(msg, appeal)
        return
    if appeal is not None and appeal["status"] == "open":
        await BS_flow.take(msg, appeal)
        return
    if appeal is not None:
        if msg.text.strip() == msg.texts.close_button:
            await close(msg, appeal)
            return
        await AS_api.take_bot(msg.pool, int(appeal["id"]), msg.msg_id, msg.at, msg.text, msg.media_type,
                              msg.file_name)
        await BOT_card.refresh(msg, int(appeal["id"]), f"msg{msg.msg_id}")
        return
    await BOT_menu.show(msg)


async def press(msg: BotMessage, appeal: Any) -> None:
    data = msg.data or ""
    if await BS_flow.press(msg):
        return
    if data.startswith(BOT_menu.BACK):
        await BOT_menu.show(msg, data[len(BOT_menu.BACK):])
        return
    if not data.startswith(BOT_menu.PRESS):
        return
    button, parent = msg.cfg.button(data[len(BOT_menu.PRESS):])
    if button is None or not BOT_menu.visible(button, await BOT_menu.facts_of(msg)):
        return  # a hidden one is not taken from an old menu
    if button.action == "menu":
        await BOT_menu.show(msg, button.code)
        return
    if button.action == "flow":
        await BS_flow.start(msg, button, parent)
        return
    if button.action != "appeal":
        return  # the other buttons do nothing yet
    if appeal is not None and appeal["status"] == "open":
        if button.code == msg.cfg.operator_code:
            await BS_flow.operator(msg, appeal)  # the appeal of botsup goes to the operator as it is
            return
        await BS_flow.drop(msg, appeal)
        appeal = None
    if appeal is not None:
        await msg.send(msg.texts.appeal_exists, rule="bot.appeal.exists")
        return
    try:
        appeal_id = await AS_api.open_bot(msg.pool, msg.user.tg_id, msg.bot_id, category=button.category,
                                          case_type=button.case_type, reason=button.title)
    except AS_api.AppealOpen:
        await msg.send(msg.texts.appeal_exists, rule="bot.appeal.exists")
        return
    await msg.send(await BS_flow.with_hours(msg, msg.texts.appeal_open),
                   markup={"keyboard": [[msg.texts.close_button]]},
                   rule="bot.appeal.open")
    await BOT_card.send(msg, appeal_id)


async def close(msg: BotMessage, appeal: Any) -> None:
    appeal_id = int(appeal["id"])
    if not await AS_api.close_bot(msg.pool, appeal_id, "player"):
        return
    await msg.send(msg.texts.appeal_closed, markup={"remove": True}, rule="bot.appeal.closed")
    await BOT_card.refresh(msg, appeal_id, "closed")
