"""CBC: Content 3.0 in a channel (D-BOT-12, 2026-12-17) - the post by a bot, the text by an admin with Premium.

A bot posts (only a bot puts the button «Участвовать» under a post), but a bot can not post custom emoji: they go out
of its text (the emoji itself stays as the usual one). Right after, with priority 2, a user account of the pool that
is an admin of the channel with the right to edit the posts of others edits the text to the one of the mailing - kept
as it was forwarded to cbcdb, with its custom emoji. An edit of a user keeps the buttons of the bot. 30 seconds and 10
tries for that; else the post is deleted from the channel and the group cbc gets an important warning (pinned).

Before every post (D-CBC-27) `check` reads the rights in Telegram anew and looks at the FloodWait of the accounts: with
no bot to post or no account to edit nothing is posted. What it read is kept for RIGHTS_TTL_S, so the edit right after
the post waits for no read.
"""

from __future__ import annotations

import asyncio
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
READ_S = 10.0  # the rights of one account are read within this
MAX_WAIT_S = 5.0  # an account that may write only later than this (FloodWait, antiflood) is not taken for a post
EDIT_STUCK_S = 5.0  # an edit that has not gone in this time is given to the next account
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


class NotReady(Exception):
    """A post can not go now: the text is the reason. No numbers that change: the group cbc is told of a reason once."""


async def rights(svc: Any, account: int, chat: int, *, fresh: bool = False) -> dict[str, bool] | None:
    """The rights of an account in a chat (kept RIGHTS_TTL_S, `fresh` - read anew); None - not known (not read, not a
    member)."""
    now = time.monotonic()
    kept = _rights.get((account, chat))
    if kept is not None and not fresh and now - kept[0] < RIGHTS_TTL_S:
        return kept[1]
    if svc.rights is None:
        return None
    try:
        found: dict[str, bool] | None = await asyncio.wait_for(svc.rights(account, chat), READ_S)
    except (FloodWait, TimeoutError):
        return kept[1] if kept is not None and not fresh else None
    except TelegramError as exc:
        log.info("CBC: the rights of %s in %s are not read: %s", account, chat, exc.code)
        found = None
    _rights[(account, chat)] = (now, found)
    return found


async def admins(svc: Any, chat: int, *, fresh: bool = False) -> Admins:
    """Who of the pool publishes and who edits in the channel."""
    accounts = svc.accounts()
    members = [a for a in svc.chats().get(chat, ([], None))[0] if a in accounts]
    posters, editors = [], []
    found = await asyncio.gather(*(rights(svc, a, chat, fresh=fresh) for a in sorted(members)))
    for account, got in zip(sorted(members), found, strict=True):
        if not got:
            continue
        if accounts[account] == "bot" and got.get("post"):
            posters.append(account)
        if accounts[account] == "user" and got.get("edit"):
            editors.append(account)
    return Admins(posters, editors)


async def writers(svc: Any, chat: int, *, fresh: bool = False) -> list[int]:
    """The user accounts of the pool that may write to the group (D-CBC-28)."""
    accounts = svc.accounts()
    users = sorted(a for a in svc.chats().get(chat, ([], None))[0] if accounts.get(a) == "user")
    found = await asyncio.gather(*(rights(svc, a, chat, fresh=fresh) for a in users))
    return [a for a, got in zip(users, found, strict=True) if got and got.get("send")]


def soonest(svc: Any, accounts: list[int], chat: int) -> list[int]:
    """The accounts that may write there within MAX_WAIT_S, the soonest first."""
    waits = [(wait, a) for a in accounts if (wait := svc.write_wait(a, chat)) is not None and wait <= MAX_WAIT_S]
    return [a for _, a in sorted(waits)]


async def check(svc: Any, chat: int, title: str, *, media_chat: int | None, button: bool, near: bool,
                avoid: frozenset[int] = frozenset()) -> Admins:
    """The check before a post (D-CBC-27): who posts and who edits, by the rights read in Telegram now; `near` - the
    post goes in seconds, so FloodWait and the antiflood count too. NotReady: nothing may be posted."""
    chats, accounts = svc.chats(), svc.accounts()
    members = chats.get(chat, ([], None))[0]
    if not [a for a in members if a in accounts]:
        raise NotReady(f"в «{title}» нет ни одного работающего аккаунта пула")
    # an account in FloodWait or not connected is not asked: it may be the one that has the right
    away = " (часть аккаунтов канала на паузе или отключена)" if any(a not in accounts for a in members) else ""
    who = await admins(svc, chat, fresh=True)
    posters = list(who.posters)
    if not button:  # no button: a person may post as well, after the bots
        posters += [a for a in who.editors if (_rights[(a, chat)][1] or {}).get("post")]
    if not posters:
        raise NotReady(f"в «{title}» нет бота пула с правом публиковать{away}")
    if media_chat is not None:
        posters = [a for a in posters if a in chats.get(media_chat, ([], None))[0]]
        if not posters:
            raise NotReady(f"тот, кто публикует в «{title}», не состоит в cbc db: пикчу не взять")
    posters = [a for a in posters if a not in avoid]
    if not posters:
        raise NotReady(f"в «{title}» больше некому опубликовать пост")
    if not who.editors:
        raise NotReady(f"в «{title}» ни у одного аккаунта пула нет права редактировать посты{away}")
    if not near:
        return Admins(posters, who.editors)
    can_post, can_edit = soonest(svc, posters, chat), soonest(svc, who.editors, chat)
    if not can_post:
        raise NotReady("публиковать некому: бот на паузе (FloodWait, лимит или выключен Outbox)")
    if not can_edit:
        raise NotReady("редактировать пост некому: аккаунты на паузе (FloodWait, лимит или выключен Outbox)")
    # bots first, as before; of the same kind - the soonest
    can_post.sort(key=lambda a: accounts.get(a) != "bot")
    return Admins(can_post, can_edit)


async def check_group(svc: Any, chat: int, title: str, *, media_chat: int | None, near: bool,
                      avoid: frozenset[int] = frozenset()) -> Admins:
    """The check before a post to a group (D-CBC-28): a user account writes it whole. There an admin can not edit what
    others wrote, so nobody edits after it."""
    chats, accounts = svc.chats(), svc.accounts()
    members = chats.get(chat, ([], None))[0]
    if not [a for a in members if a in accounts]:
        raise NotReady(f"в «{title}» нет ни одного работающего аккаунта пула")
    away = " (часть аккаунтов группы на паузе или отключена)" if any(a not in accounts for a in members) else ""
    who = await writers(svc, chat, fresh=True)
    if not who:
        raise NotReady(f"в «{title}» ни одному пользовательскому аккаунту пула не разрешено писать{away}")
    if media_chat is not None:
        who = [a for a in who if a in chats.get(media_chat, ([], None))[0]]
        if not who:
            raise NotReady(f"тот, кто пишет в «{title}», не состоит в cbc db: пикчу не взять")
    who = [a for a in who if a not in avoid]
    if not who:
        raise NotReady(f"в «{title}» больше некому отправить пост")
    if near:
        who = soonest(svc, who, chat)
        if not who:
            raise NotReady("отправить некому: аккаунты на паузе (FloodWait, лимит или выключен Outbox)")
    return Admins(who, [])


def forget(chat: int | None = None) -> None:
    """The kept rights go (a test; or a channel whose rights changed)."""
    for key in [k for k in _rights if chat is None or k[1] == chat]:
        _rights.pop(key, None)
