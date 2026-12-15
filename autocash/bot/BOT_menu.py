"""The menus of the role user (D-BOT-2, D-BOT-5): the main menu and its submenus (`action: menu`), buttons under the
message. A submenu ends with the row «« Назад» (to the menu above) and «Позвать оператора»; the visibility of a button
is `when` (now one rule: `scamer`).

Data of the buttons: `m:<code>` - a button of the menu tree; `b:<code>` - «Назад» to the menu `<code>` ("" - main).
"""

from __future__ import annotations

from typing import Any

from autocash.bot import BOT_users as users
from autocash.bot.BOT_config import BotButton
from autocash.bot.BOT_router import BotMessage

PRESS = "m:"
BACK = "b:"


def visible(button: BotButton, facts: dict[str, bool]) -> bool:
    return all(facts.get(name, False) == want for name, want in button.when.items())


async def facts_of(msg: BotMessage) -> dict[str, bool]:
    return {"scamer": await users.is_scamer(msg.pool, msg.user.tg_id)}


def operator_title(msg: BotMessage) -> str:
    button, _ = msg.cfg.button(msg.cfg.operator_code)
    return button.title if button is not None else "Позвать оператора"


def item(button: BotButton) -> dict[str, str]:
    """A button of a menu: a link (`action: url`) or a press `m:<code>`."""
    if button.action == "url" and button.url:
        return {"text": button.title, "url": button.url}
    return {"text": button.title, "data": PRESS + button.code}


def nav(msg: BotMessage, back_data: str, operator_data: str) -> list[dict[str, str]]:
    """The last row under every step: «« Назад», «Позвать оператора»."""
    return [{"text": msg.texts.back_button, "data": back_data},
            {"text": operator_title(msg), "data": operator_data}]


async def show(msg: BotMessage, code: str = "") -> None:
    """The menu `code` (a button with `action: menu`); "" or an unknown code - the main menu."""
    facts = await facts_of(msg)
    button, parent = msg.cfg.button(code) if code else (None, None)
    rows: list[list[dict[str, Any]]]
    if button is None or button.action != "menu":
        rows = [[item(b)] for b in msg.cfg.menu if visible(b, facts)]
        await msg.send(msg.texts.menu, markup={"inline": rows}, rule="bot.menu")
        return
    rows = [[item(b)] for b in button.items if visible(b, facts)]
    rows.append(nav(msg, BACK + (parent.code if parent is not None else ""), PRESS + msg.cfg.operator_code))
    await msg.send(button.text or button.title, markup={"inline": rows}, rule="bot.menu")
