"""A message or a button press in the bot → the user of Role Manager → /bot or the flow of the active role (D-BOT-3).

The flow of a role lives in `autocash/bot/data/<role>/` (a package with `async def handle(msg: BotMessage)`); a role
without a flow gets a stub: /start → `start_stub` («Вы - <роль>»), anything else → `role_stub`; presses - nothing.
Rights are checked by the real role, the flow is chosen by the active one. The answers go through the Outbox
(`BotMessage.send`, D-BOT-2).
"""

from __future__ import annotations

import importlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from autocash.bot import BOT_users as users
from autocash.bot.BOT_config import BotConfig, BotTexts
from autocash.bot.BOT_users import ROLES, BotUser

log = logging.getLogger(__name__)


class Send(Protocol):
    async def __call__(self, text: str, *, markup: dict[str, Any] | None = None, rule: str = "bot.reply",
                       chat_id: int | None = None, dedup_key: str | None = None, edit: int | None = None,
                       entities: list[dict[str, Any]] | None = None, priority: int | None = None) -> int | None: ...


RoleFlow = Callable[["BotMessage"], Awaitable[None]]


@dataclass(slots=True)
class BotMessage:
    """What a flow of a role gets: who wrote, what (a text or the data of a pressed button), how to answer."""
    user: BotUser
    text: str  # the text of the message; "" for a press
    msg_id: int  # the message; for a press - the message with the button
    at: datetime
    send: Send  # to the user (or to `chat_id`), through the Outbox from the bot
    pool: Any  # asyncpg pool of Autocash
    cfg: BotConfig
    bot_id: int
    services: Any = None  # Services of the module: notify, outbox, chats, runtime
    data: str | None = None  # a press: the data of the button
    media_type: str | None = None
    file_name: str | None = None
    group: int | None = None  # Content 3.0 (D-BOT-12): the dialog goes in this group cbc, not with the bot
    reader: int | None = None  # group: the user account of the pool whose numbers `msg_id` of a typed message is in

    @property
    def chat(self) -> int:
        """Where the dialog goes: the group cbc, or the dialog with the bot."""
        return self.group if self.group is not None else self.user.tg_id

    @property
    def texts(self) -> BotTexts:
        return self.cfg.texts


def media_of(media_type: str | None) -> str | None:
    """What the user attached; the preview of a link (webpage) is a part of a text, not a file (2026-12-23: a text with
    a link was taken for a text with a picture, the step of the picture was skipped)."""
    return None if media_type == "webpage" else media_type


def is_start(text: str) -> bool:
    words = text.split()
    return bool(words) and words[0].split("@")[0].lower() == "/start"


def stub(msg: BotMessage) -> str:
    """The answer of a role without its own flow: /start → «Вы - <роль>», anything else → `role_stub`."""
    template = msg.texts.start_stub if is_start(msg.text) else msg.texts.role_stub
    return template.format(role=msg.user.active_role)


def flow_of(role: str) -> RoleFlow | None:
    """`handle` of autocash/bot/data/<role>; None - the role has no flow yet (an empty folder)."""
    try:
        package = importlib.import_module(f"autocash.bot.data.{role}")
    except ImportError:
        return None
    handle = getattr(package, "handle", None)
    return handle if callable(handle) else None


class Router:
    def __init__(self, pool: Any, cfg: Callable[[], BotConfig], notify: Callable[..., None],
                 services: Any = None) -> None:
        self.pool = pool
        self.cfg = cfg
        self.notify = notify
        self.services = services

    async def on_message(self, bot_id: int, tg_id: int, text: str, msg_id: int, at: datetime, send: Send, *,
                         data: str | None = None, media_type: str | None = None,
                         file_name: str | None = None) -> None:
        user = await users.load(self.pool, tg_id)  # the role of Role Manager (D-BOT-3)
        cfg = self.cfg()
        words = text.split()
        if data is None and words and words[0].split("@")[0].lower() == "/bot":
            await self.command(user, words[1:], send, cfg.texts)
            return
        if data is None and words and words[0].split("@")[0].lower() == "/bsd":
            from autocash.bot.botsup import BS_debug  # the debug mode of botsup (D-BOT-6)

            await BS_debug.command(user, bot_id, words[1:], send)
            return
        msg = BotMessage(user, text, msg_id, at, send, self.pool, cfg, bot_id, self.services, data,
                         media_of(media_type), file_name)
        flow = flow_of(user.active_role)
        if flow is not None:
            await flow(msg)
        elif data is None:
            await send(stub(msg))

    # ---- /bot ----------------------------------------------------------------------------------------------------
    async def command(self, user: BotUser, args: list[str], send: Send, t: BotTexts) -> None:
        if not users.above_manager(user):
            await send(t.no_rights)
            return
        if not args or args[0].lower() != "role" or len(args) > 2:
            await send(t.bot_usage)
            return
        roles = ", ".join(ROLES)
        if len(args) == 1:
            await send(t.role_usage.format(role=user.role, view=user.active_role, roles=roles))
            return
        role = args[1].lower()
        if role not in ROLES:
            await send(t.role_unknown.format(role=role, roles=roles))
            return
        # The view of the bot for oneself; roles are given by Role Manager only (/urole).
        await users.set_view(self.pool, user.tg_id, None if role == user.role else role)
        await send(t.role_view_reset.format(role=role) if role == user.role
                   else t.role_view_set.format(role=role, own=user.role))
