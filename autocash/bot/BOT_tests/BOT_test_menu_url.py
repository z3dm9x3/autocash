"""A link button of the menu (action url, 2026-12-15): a url button, not a press; Telethon gets KeyboardButtonUrl."""

from telethon.tl import types

from autocash.bot.BOT_config import BotButton
from autocash.bot.BOT_menu import PRESS, item
from autocash.core.telegram.telethon_client import reply_markup_of


def test_a_url_button_is_a_link() -> None:
    link = BotButton(code="topup", title="Пополнить", action="url", url="https://t.me/mbkassa_rucash_bot")
    assert item(link) == {"text": "Пополнить", "url": "https://t.me/mbkassa_rucash_bot"}
    assert item(BotButton(code="promo", title="Промо")) == {"text": "Промо", "data": PRESS + "promo"}
    rows = reply_markup_of({"inline": [[item(link)], [item(BotButton(code="x", title="X"))]]}).rows
    assert isinstance(rows[0].buttons[0], types.KeyboardButtonUrl)
    assert isinstance(rows[1].buttons[0], types.KeyboardButtonCallback)
