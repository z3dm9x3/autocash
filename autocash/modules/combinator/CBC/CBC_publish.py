"""CBC: Content 3.0 in a channel (D-BOT-12, 2026-12-17) - the post by a bot, the text by an admin with Premium.

A bot posts (only a bot puts the button «Участвовать» under a post), but a bot can not post custom emoji: they go out
of its text (the emoji itself stays as the usual one). Right after, with priority 2, a user account of the pool that
is an admin of the channel with the right to edit the posts of others edits the text to the one of the mailing - kept
as it was forwarded to cbcdb, with its custom emoji. An edit of a user keeps the buttons of the bot. 30 seconds and 10
tries for that; else the post is deleted from the channel and the group cbc gets an important warning (pinned).

The rights of the accounts are read through the pool (`Services.rights`) and kept for RIGHTS_TTL_S.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

from autocash.core.telegram.api import FloodWait, TelegramError

log = logging.getLogger(__name__)
CUSTOM_EMOJI = "MessageEntityCustomEmoji"
EDIT_WINDOW_S = 30.0  # the text is edited within this after the post (customer)
EDIT_TRIES = 10
EDIT_PRIORITY = 2
RIGHTS_TTL_S = 300.0
_rights: dict[tuple[int, int], tuple[float, dict[str, bool] | None]] = {}


def for_bot(entities: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The entities of a post of a bot: no custom emoji (the text keeps the usual emoji under them)."""
    return [e for e in entities if e.get("_") != CUSTOM_EMOJI]


@dataclass(frozen=True, slots=True)
class Admins:
    posters: list[int]  # bots of the pool that may publish in the channel
    editors: list[int]  # user accounts of the pool that may edit the posts of others there

    @property
    def ready(self) -> bool:
        return bool(self.posters) and bool(self.editors)


async def rights(svc: Any, account: int, chat: int) -> dict[str, bool] | None:
    """The rights of an account in a chat (kept RIGHTS_TTL_S); None - not known (not read, not a member)."""
    now = time.monotonic()
    kept = _rights.get((account, chat))
    if kept is not None and now - kept[0] < RIGHTS_TTL_S:
        return kept[1]
    if svc.rights is None:
        return None
    try:
        found: dict[str, bool] | None = await svc.rights(account, chat)
    except FloodWait:
        return kept[1] if kept is not None else None
    except TelegramError as exc:
        log.info("CBC: the rights of %s in %s are not read: %s", account, chat, exc.code)
        found = None
    _rights[(account, chat)] = (now, found)
    return found


async def admins(svc: Any, chat: int) -> Admins:
    """Who of the pool publishes and who edits in the channel."""
    accounts = svc.accounts()
    members = [a for a in svc.chats().get(chat, ([], None))[0] if a in accounts]
    posters, editors = [], []
    for account in sorted(members):
        got = await rights(svc, account, chat)
        if not got:
            continue
        if accounts[account] == "bot" and got.get("post"):
            posters.append(account)
        if accounts[account] == "user" and got.get("edit"):
            editors.append(account)
    return Admins(posters, editors)


def forget(chat: int | None = None) -> None:
    """The kept rights go (a test; or a channel whose rights changed)."""
    for key in [k for k in _rights if chat is None or k[1] == chat]:
        _rights.pop(key, None)
