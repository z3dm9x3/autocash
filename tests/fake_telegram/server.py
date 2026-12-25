"""In-memory fake Telegram for tests: push updates, getChannelDifference, error injection.

Real accounts are never used in automated tests (AGENTS.md, rule 2).
"""

from __future__ import annotations

import asyncio
import os
import time
from collections import defaultdict, deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from autocash.core.telegram.api import (
    ChatInfo,
    ChatKind,
    CustomEmoji,
    DialogInfo,
    Difference,
    DifferenceTooLong,
    EmojiSet,
    EventHandler,
    FloodWait,
    InviteInfo,
    RandomIdDuplicate,
    RawEvent,
    TelegramError,
    invite_hash,
)

SHARED = ("supergroup", "channel")


@dataclass
class FakeMessage:
    chat_id: int
    sender_id: int | None
    text: str
    date: datetime
    ids: dict[int, int]  # account_id -> message id (one shared id under key 0 for supergroups)
    edit_date: datetime | None = None
    reply_to: int | None = None
    deleted: bool = False
    anonymous: bool = False
    forwarded: bool = False
    media_type: str | None = None
    file_name: str | None = None
    entities: list[dict[str, Any]] | None = None  # Telethon entity dicts (custom emoji, links, ...)
    fwd_chat_id: int | None = None  # a forwarded channel post: the channel, the post (None: hidden)
    fwd_msg_id: int | None = None
    media_from: tuple[int, int] | None = None  # sent with the media of this (chat, message)
    emoji: tuple[tuple[str, int], ...] | None = None  # the reactions now (set_reactions): read with the history
    mine: dict[int, tuple[str, ...]] = field(default_factory=dict)  # account -> its own reactions (react)
    service: bool = False  # a service message (group created, user joined): the history drops it, as Telethon does
    file_text: str | None = None  # a text document sent by the Outbox (D-SS-13): its content
    sender_bot: bool = False  # the sender is a bot (Telegram's flag)

    def id_for(self, account_id: int) -> int:
        return self.ids.get(0) or self.ids[account_id]


@dataclass
class FakeChat:
    chat_id: int
    kind: ChatKind
    title: str
    members: set[int] = field(default_factory=set)
    readonly: set[int] = field(default_factory=set)
    admins: set[int] = field(default_factory=set)  # accounts that may delete messages of others
    next_id: int = 1
    pts: int = 0
    log: list[tuple[int, str, FakeMessage]] = field(default_factory=list)  # (pts, kind, message)
    messages: list[FakeMessage] = field(default_factory=list)


class FakeTelegram:
    def __init__(self, *, max_calls_per_s: float | None = None, difference_limit: int = 1000) -> None:
        self.chats: dict[int, FakeChat] = {}
        self.clients: dict[int, FakeClient] = {}
        self.sent: list[tuple[int, int, str, int]] = []  # (account_id, chat_id, text, msg_id)
        self.pins: list[tuple[int, int, int]] = []  # (account_id, chat_id, msg_id)
        self.deletes: list[tuple[int, int, int]] = []  # (account_id, chat_id, msg_id) actually deleted
        self.drafts: dict[tuple[int, int], str] = {}  # (account_id, chat_id) -> cloud draft
        # (account_id, to chat, from chat, source msg id, id of the copy)
        self.forwards: list[tuple[int, int, int, int, int]] = []
        self.edits: list[tuple[int, int, int, str]] = []  # (account_id, chat_id, msg_id, new text)
        self.reactions: list[tuple[int, int, int, str]] = []  # (account_id, chat_id, msg_id, emoji)
        self.react_limit = 0  # own reactions of an account on a message (0: any number, 1: no premium)
        self.clicks: list[tuple[int, int, int, str]] = []  # (account, bot, msg_id, data): Outbox "click"
        self.reads: list[tuple[int, int, int]] = []  # (account_id, chat_id, max_id) - the action read
        self.invites: list[tuple[int, int, int]] = []  # (account_id, chat_id, user_id) - the action invite
        self.forward_replies: dict[tuple[int, int, int], int | None] = {}  # (account, chat, copy) -> reply_to
        self.usernames: dict[str, int] = {}  # public @username (lower case, no @) -> marked id
        self.links: dict[str, int] = {}  # the hash of an invite link -> its chat; one not here is expired
        self.by_request: set[int] = set()  # chats where an admin lets the members in
        self.joins: list[tuple[int, int]] = []  # (account_id, chat_id) - the action join, each real entry
        self.names: dict[int, str] = {}  # the names of bots
        self.people: set[int] = set()  # @usernames of people, not of bots
        self.markups: dict[tuple[int, int, int], dict[str, Any]] = {}  # (bot, chat, msg_id) -> buttons (D-BOT-2)
        self.files: dict[str, bytes] = {}  # file name -> contents: download_media saves them (PDFR tests)
        self.random_ids: dict[tuple[int, int], int] = {}
        # account -> queued failures: (method or None for any call, exception)
        self.failures: dict[int, deque[tuple[str | None, Exception]]] = defaultdict(deque)
        self.banned: set[int] = set()
        self.restricted: set[int] = set()
        self.flood_waits = 0
        self.calls: dict[str, int] = defaultdict(int)  # method -> number of API calls
        self._max_calls = max_calls_per_s
        self._calls: dict[int, deque[float]] = defaultdict(deque)
        self._acct_seq: dict[int, int] = defaultdict(int)
        self._tasks: set[asyncio.Future[None]] = set()
        self._difference_limit = difference_limit
        # Telethon gives an account no update about what it did itself through the API. False: as in life (a send, a
        # forward, an edit of the account come to the others only); True: the echo most tests were written with.
        self.echo = True
        self.emoji: dict[int, CustomEmoji] = {}  # custom emoji by document_id
        self.emoji_sets: dict[int, tuple[EmojiSet, list[int]]] = {}  # the sets added to the accounts
        self.emoji_other_sets: dict[int, tuple[EmojiSet, list[int]]] = {}  # the sets no account has added
        self.emoji_reads: list[list[int]] = []  # the numbers of every request for custom emoji
        self._acting: int | None = None  # the account whose API call makes the update now

    # ---- setup -----------------------------------------------------------------------------
    def add_chat(
        self, chat_id: int, kind: ChatKind = "supergroup", title: str = "", members: tuple[int, ...] = ()
    ) -> FakeChat:
        chat = FakeChat(chat_id, kind, title or f"chat {chat_id}", set(members))
        self.chats[chat_id] = chat
        return chat

    def client(self, account_id: int, kind: str = "user") -> FakeClient:
        if account_id not in self.clients:
            self.clients[account_id] = FakeClient(self, account_id, kind)
        return self.clients[account_id]

    def fail_next(self, account_id: int, exc: Exception, times: int = 1, method: str | None = None) -> None:
        self.failures[account_id].extend([(method, exc)] * times)

    # ---- changes of the world -----------------------------------------------------------------
    def _notify_member(self, kind: str, account_id: int, chat: FakeChat) -> None:
        client = self.clients.get(account_id)
        if client is None or client.handler is None or not client.online:
            return
        event = RawEvent(kind=kind, account_id=account_id, msg_id=0, chat_id=chat.chat_id,  # type: ignore[arg-type]
                         chat_kind=chat.kind, chat_title=chat.title, pts=chat.pts if chat.kind in SHARED else None)
        self._track(client.handler(event))

    def join(self, account_id: int, chat_id: int) -> None:
        chat = self.chats[chat_id]
        chat.members.add(account_id)
        self._notify_member("joined", account_id, chat)

    def kick(self, account_id: int, chat_id: int) -> None:
        chat = self.chats[chat_id]
        chat.members.discard(account_id)
        self._notify_member("left", account_id, chat)

    def delete_chat(self, chat_id: int) -> None:
        chat = self.chats.pop(chat_id)
        for account_id in sorted(chat.members):
            self._notify_member("left", account_id, chat)

    def ban(self, account_id: int) -> None:
        """The account is banned: its connection ends and every later call fails."""
        self.banned.add(account_id)
        client = self.clients.get(account_id)
        if client is not None:
            client.drop(TelegramError("USER_DEACTIVATED_BAN"))

    # ---- producing updates ------------------------------------------------------------------------
    def _track(self, coro: Any) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _event(self, kind: str, msg: FakeMessage, chat: FakeChat, account_id: int, pts: int | None = None) -> RawEvent:
        shared = chat.kind in SHARED
        return RawEvent(
            kind=kind,  # type: ignore[arg-type]
            account_id=account_id, msg_id=msg.id_for(account_id),
            chat_id=chat.chat_id if (kind != "delete" or shared) else None,
            chat_kind=chat.kind, sender_id=msg.sender_id, date=msg.date, edit_date=msg.edit_date, text=msg.text,
            reply_to=msg.reply_to, media_type=msg.media_type, forwarded=msg.forwarded, anonymous=msg.anonymous,
            chat_title=chat.title, pts=pts if shared else None, file_name=msg.file_name,
            entities=tuple(msg.entities) if msg.entities else None, fwd_chat_id=msg.fwd_chat_id,
            fwd_msg_id=msg.fwd_msg_id, sender_bot=msg.sender_bot,
        )

    def _push(self, kind: str, msg: FakeMessage, chat: FakeChat) -> None:
        chat.pts += 1
        chat.log.append((chat.pts, kind, msg))
        for account_id in sorted(chat.members):
            client = self.clients.get(account_id)
            if client is None or client.handler is None or not client.online or client.deaf:
                continue
            if not self.echo and account_id == self._acting:
                continue
            self._track(client.handler(self._event(kind, msg, chat, account_id, chat.pts)))

    @contextmanager
    def _by(self, account_id: int) -> Iterator[None]:
        """The changes made inside are of an API call of this account (see `echo`)."""
        self._acting = account_id
        try:
            yield
        finally:
            self._acting = None

    def set_draft(self, account_id: int, chat_id: int, text: str, reply_to: int | None = None) -> None:
        """The account's client saved a cloud draft in a private dialog: the update reaches the account."""
        self.drafts[(account_id, chat_id)] = text
        client = self.clients.get(account_id)
        if client is None or client.handler is None or not client.online:
            return
        self._track(client.handler(RawEvent(kind="draft", account_id=account_id, msg_id=0, chat_id=chat_id,
                                            chat_kind="private", sender_id=account_id, date=datetime.now(UTC),
                                            text=text, reply_to=reply_to)))

    def press(self, bot_id: int, chat_id: int, msg_id: int, user_id: int, data: str) -> None:
        """A user pressed a button under the message `msg_id` of the bot (D-BOT-2): the update reaches the bot."""
        client = self.clients.get(bot_id)
        if client is None or client.handler is None or not client.online:
            return
        chat = self.chats.get(chat_id) if chat_id < 0 else None
        self._track(client.handler(RawEvent(kind="callback", account_id=bot_id, msg_id=msg_id, chat_id=chat_id,
                                            chat_kind=chat.kind if chat is not None else "private", sender_id=user_id,
                                            date=datetime.now(UTC), text=data)))

    def press_as(self, account_id: int, bot_id: int, msg_id: int, data: str) -> None:
        """An account of the pool pressed a button of the bot `bot_id` in their dialog (Outbox "click", D-BOT-6); a
        negative `bot_id` is a group: `msg_id` is the number the account has, the bot gets its own (D-AS-53)."""
        self._api_call(account_id, "click")
        if bot_id < 0:
            chat = self.chats.get(bot_id)
            if chat is None or account_id not in chat.members:
                raise TelegramError("CHANNEL_PRIVATE")
            msg = self._message(account_id, chat, msg_id)
            if msg is None or msg.sender_id is None:
                raise TelegramError("MESSAGE_ID_INVALID")
            bot, number = msg.sender_id, msg.id_for(msg.sender_id)
            rows = self.markups.get((bot, bot_id, number), {}).get("inline", [])
            if not any(b.get("data") == data for row in rows for b in row):
                raise TelegramError("DATA_INVALID")
            self.clicks.append((account_id, bot_id, msg_id, data))
            self.press(bot, bot_id, number, account_id, data)
            return
        self.clicks.append((account_id, bot_id, msg_id, data))
        self.press(bot_id, account_id, msg_id, account_id, data)

    def post(self, chat_id: int, sender_id: int | None, text: str, **kw: Any) -> FakeMessage:
        chat = self.chats[chat_id]
        if chat.kind in SHARED:
            ids = {0: chat.next_id}
            chat.next_id += 1
        else:
            ids = {}
            for account_id in chat.members:
                self._acct_seq[account_id] += 1
                ids[account_id] = self._acct_seq[account_id]
        msg = FakeMessage(chat_id, sender_id, text, kw.pop("date", None) or datetime.now(UTC), ids, **kw)
        chat.messages.append(msg)
        self._push("new", msg, chat)
        return msg

    def edit(self, msg: FakeMessage, text: str, edit_date: datetime | None = None) -> None:
        msg.text = text
        msg.edit_date = edit_date or datetime.now(UTC)
        self._push("edit", msg, self.chats[msg.chat_id])

    def delete(self, msg: FakeMessage) -> None:
        msg.deleted = True
        self._push("delete", msg, self.chats[msg.chat_id])

    async def drain(self) -> None:
        """Wait until every pushed update has been handled by the clients."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # ---- API surface used by clients ---------------------------------------------------------------
    def _api_call(self, account_id: int, method: str) -> None:
        self.calls[method] += 1
        if account_id in self.banned:
            raise TelegramError("USER_DEACTIVATED_BAN")
        queue = self.failures[account_id]
        for i, (wanted, exc) in enumerate(queue):
            if wanted is None or wanted == method:
                del queue[i]
                raise exc
        if self._max_calls is not None:
            now = time.monotonic()
            calls = self._calls[account_id]
            while calls and now - calls[0] > 1.0:
                calls.popleft()
            if len(calls) >= self._max_calls:
                self.flood_waits += 1
                raise FloodWait(1.0)
            calls.append(now)

    def send(self, account_id: int, chat_id: int, text: str, random_id: int, reply_to: int | None,
             entities: list[dict[str, Any]] | None = None, media_from: tuple[int, int] | None = None,
             file: tuple[str, str] | None = None, as_photo: bool = False) -> int:
        self._api_call(account_id, "send")
        if (account_id, random_id) in self.random_ids:
            raise RandomIdDuplicate()
        chat = self.chats.get(chat_id)
        if chat is None or account_id not in chat.members:
            raise TelegramError("CHANNEL_PRIVATE")
        if account_id in self.restricted:
            raise TelegramError("PEER_FLOOD")
        if account_id in chat.readonly:
            raise TelegramError("CHAT_WRITE_FORBIDDEN")
        media_type = None
        if file is not None:
            with self._by(account_id):
                msg = self.post(chat_id, account_id, text, reply_to=reply_to,
                                media_type="photo" if as_photo else "document", file_name=file[0], file_text=file[1])
            msg_id = msg.id_for(account_id)
            self.random_ids[(account_id, random_id)] = msg_id
            self.sent.append((account_id, chat_id, text, msg_id))
            return msg_id
        if media_from is not None:
            source = self.chats.get(media_from[0])
            seen = source is not None and account_id in source.members
            original = self._message(account_id, source, media_from[1]) if source is not None and seen else None
            if original is None or original.media_type is None:
                raise TelegramError("MEDIA_EMPTY")
            media_type = "photo" if as_photo else original.media_type
        with self._by(account_id):
            msg = self.post(chat_id, account_id, text, reply_to=reply_to, entities=entities, media_type=media_type,
                            media_from=media_from)
        msg_id = msg.id_for(account_id)
        self.random_ids[(account_id, random_id)] = msg_id
        self.sent.append((account_id, chat_id, text, msg_id))
        return msg_id

    def _message(self, account_id: int, chat: FakeChat, msg_id: int) -> FakeMessage | None:
        return next((m for m in chat.messages if not m.deleted and (0 in m.ids or account_id in m.ids)
                     and m.id_for(account_id) == msg_id), None)

    def read_history(self, account_id: int, chat_id: int, max_id: int) -> None:
        self._api_call(account_id, "read")
        self.reads.append((account_id, chat_id, max_id))

    def add_member(self, account_id: int, chat_id: int, user_id: int) -> None:
        self._api_call(account_id, "invite")
        chat = self.chats.get(chat_id)
        if chat is None or account_id not in chat.members:
            raise TelegramError("CHANNEL_PRIVATE")
        if user_id in chat.members:
            raise TelegramError("USER_ALREADY_PARTICIPANT")
        chat.members.add(user_id)
        self.invites.append((account_id, chat_id, user_id))

    def react(self, account_id: int, chat_id: int, msg_id: int, emoji: str, keep: tuple[str, ...] = ()) -> None:
        """The whole list of own reactions of the account is set (Telegram); `react_limit` - how many one account may
        have on a message (1: no premium)."""
        self._api_call(account_id, "react")
        chat = self.chats.get(chat_id)
        if chat is None or account_id not in chat.members:
            raise TelegramError("CHANNEL_PRIVATE")
        msg = self._message(account_id, chat, msg_id)
        if msg is None:
            raise TelegramError("MESSAGE_ID_INVALID")
        self.reactions.append((account_id, chat_id, msg_id, emoji))
        wanted = () if emoji == "-" else tuple(dict.fromkeys((*keep, emoji)))
        mine = wanted[-self.react_limit:] if self.react_limit and wanted else wanted
        counts = dict(msg.emoji or ())
        for e in msg.mine.get(account_id, ()):
            counts[e] = counts.get(e, 0) - 1
        for e in mine:
            counts[e] = counts.get(e, 0) + 1
        msg.mine[account_id] = mine
        msg.emoji = tuple((e, n) for e, n in counts.items() if n > 0)

    def forward(self, account_id: int, chat_id: int, from_chat_id: int, msg_id: int, random_id: int,
                reply_to: int | None = None) -> int:
        """A copy of a message the account sees, marked forwarded, in a chat the account may write to."""
        self._api_call(account_id, "forward")
        if (account_id, random_id) in self.random_ids:
            raise RandomIdDuplicate()
        source = self.chats.get(from_chat_id)
        if source is None or account_id not in source.members:
            raise TelegramError("CHANNEL_PRIVATE")
        original = self._message(account_id, source, msg_id)
        if original is None:
            raise TelegramError("MESSAGE_ID_INVALID")
        chat = self.chats.get(chat_id)
        if chat is None or account_id not in chat.members:
            raise TelegramError("CHANNEL_PRIVATE")
        if account_id in chat.readonly:
            raise TelegramError("CHAT_WRITE_FORBIDDEN")
        with self._by(account_id):
            msg = self.post(chat_id, account_id, original.text, forwarded=True, media_type=original.media_type,
                            reply_to=reply_to, entities=original.entities)  # a forward keeps the formatting as is
        new_id = msg.id_for(account_id)
        self.random_ids[(account_id, random_id)] = new_id
        self.forwards.append((account_id, chat_id, from_chat_id, msg_id, new_id))
        self.forward_replies[(account_id, chat_id, new_id)] = reply_to
        return new_id

    def set_reactions(self, msg: FakeMessage, count: int, mine: dict[int, tuple[str, ...]] | None = None,
                      emoji: dict[str, int] | None = None) -> None:
        """Someone put (or took back) reactions on a message: every member of the chat gets the update (D-FC-2),
        unless it is `deaf`; `mine` - the own emoji of the accounts (D-CK-6; others get ()). Telegram may not send
        it at all; tests of that simply do not call this."""
        chat = self.chats[msg.chat_id]
        if emoji is None:  # `emoji` - the counts of every emoji (D-CK-7); by default those of `mine`
            emoji = {}
            for own in (mine or {}).values():
                for e in own:
                    emoji[e] = emoji.get(e, 0) + 1
        counts = tuple((e, n) for e, n in emoji.items() if n > 0)
        msg.emoji = counts
        for acc, own in (mine or {}).items():
            msg.mine[acc] = tuple(own)
        for account_id in sorted(chat.members):
            client = self.clients.get(account_id)
            if client is None or client.handler is None or not client.online or client.deaf:
                continue
            self._track(client.handler(RawEvent(
                kind="reaction", account_id=account_id, msg_id=msg.id_for(account_id), chat_id=chat.chat_id,
                chat_kind=chat.kind, reactions=count, my_reactions=(mine or {}).get(account_id, ()), emoji=counts)))

    def edit_text(self, account_id: int, chat_id: int, msg_id: int, text: str,
                  entities: list[dict[str, Any]] | None = None, markup: dict[str, Any] | None = None) -> None:
        self._api_call(account_id, "edit")
        chat = self.chats.get(chat_id)
        if chat is None or account_id not in chat.members:
            raise TelegramError("CHANNEL_PRIVATE")
        msg = self._message(account_id, chat, msg_id)
        if msg is None:
            raise TelegramError("MESSAGE_ID_INVALID")
        if msg.sender_id != account_id and not (chat.kind == "channel" and account_id in chat.admins):
            raise TelegramError("MESSAGE_AUTHOR_REQUIRED")  # an admin of a channel edits any post
        key = (msg.sender_id or account_id, chat_id, msg_id)
        if msg.text == text and msg.entities == entities and self.markups.get(key) == markup:
            raise TelegramError("MESSAGE_NOT_MODIFIED")
        if markup:  # D-BOT-8: an edit of a bot sets its buttons; without them the inline buttons are gone
            self.markups[key] = markup
        elif self.clients[account_id].kind == "bot":
            self.markups.pop(key, None)  # a user can not set buttons: his edit keeps those of the bot (D-BOT-12)
        msg.entities = entities
        with self._by(account_id):
            self.edit(msg, text)
        self.edits.append((account_id, chat_id, msg_id, text))

    def resolve(self, account_id: int, username: str) -> int:
        self._api_call(account_id, "resolveUsername")
        found = self.usernames.get(username.lstrip("@").lower())
        if found is None:
            raise TelegramError("USERNAME_NOT_OCCUPIED")
        return found

    def pin(self, account_id: int, chat_id: int, msg_id: int) -> None:
        self._api_call(account_id, "pin")
        chat = self.chats.get(chat_id)
        if chat is None or account_id not in chat.members:
            raise TelegramError("CHANNEL_PRIVATE")
        if not any((m.ids.get(0) or m.ids.get(account_id)) == msg_id and not m.deleted for m in chat.messages):
            raise TelegramError("MESSAGE_ID_INVALID")
        self.pins.append((account_id, chat_id, msg_id))

    def delete_messages(self, account_id: int, chat_id: int, msg_ids: list[int]) -> int:
        """Own messages, or any message for an admin of the chat; a message of another without the right:
        MESSAGE_DELETE_FORBIDDEN; a message that is gone counts 0."""
        self._api_call(account_id, "delete")
        chat = self.chats.get(chat_id)
        if chat is None or account_id not in chat.members:
            raise TelegramError("CHANNEL_PRIVATE")
        count = 0
        for msg in chat.messages:
            if msg.deleted or msg.id_for(account_id) not in msg_ids:
                continue
            if msg.sender_id != account_id and account_id not in chat.admins:
                raise TelegramError("MESSAGE_DELETE_FORBIDDEN")
            self.delete(msg)
            self.deletes.append((account_id, chat_id, msg.id_for(account_id)))
            count += 1
        return count

    def messages(self, account_id: int, chat_id: int, ids: list[int]) -> list[RawEvent]:
        self._api_call(account_id, "getMessages")
        chat = self.chats.get(chat_id)
        if chat is None or account_id not in chat.members:
            raise TelegramError("CHANNEL_PRIVATE")
        wanted = set(ids)
        return [replace(self._event("edit" if m.edit_date else "new", m, chat, account_id), emoji=m.emoji or (),
                        my_reactions=m.mine.get(account_id, ())) for m in chat.messages
                if not m.deleted and m.id_for(account_id) in wanted]

    def history(self, account_id: int, chat_id: int, after_id: int, since: datetime, limit: int) -> list[RawEvent]:
        self._api_call(account_id, "getHistory")
        chat = self.chats.get(chat_id)
        if chat is None or account_id not in chat.members:
            raise TelegramError("CHANNEL_PRIVATE")
        newer = [m for m in chat.messages
                 if not m.deleted and (0 in m.ids or account_id in m.ids)
                 and (m.id_for(account_id) > after_id if after_id else m.date >= since)]
        newer.sort(key=lambda m: m.id_for(account_id))
        return [replace(self._event("edit" if m.edit_date else "new", m, chat, account_id), source="backfill",
                        emoji=m.emoji) for m in newer[:limit] if not m.service]

    def dialogs(self, account_id: int) -> list[DialogInfo]:
        self._api_call(account_id, "getDialogs")
        return [
            DialogInfo(chat.chat_id, chat.kind, chat.title, chat.pts if chat.kind in SHARED else None,
                       account_id not in chat.readonly)
            for chat in self.chats.values() if account_id in chat.members
        ]

    def get_channel_difference(self, account_id: int, chat_id: int, pts: int, limit: int = 100) -> Difference:
        """Returns (events, new_pts, final, timeout) like updates.getChannelDifference."""
        self._api_call(account_id, "getChannelDifference")
        chat = self.chats.get(chat_id)
        if chat is None or account_id not in chat.members:
            raise TelegramError("CHANNEL_PRIVATE")
        if chat.pts - pts > self._difference_limit:
            raise DifferenceTooLong(chat.pts)
        entries = [e for e in chat.log if e[0] > pts][:limit]
        events = [self._event(kind, msg, chat, account_id) for _, kind, msg in entries]
        new_pts = entries[-1][0] if entries else pts
        return events, new_pts, new_pts >= chat.pts, 1.0


class FakeClient:
    """Implements autocash.core.telegram.api.TelegramClient on top of FakeTelegram."""

    def __init__(self, server: FakeTelegram, account_id: int, kind: str = "user") -> None:
        self.server = server
        self.account_id = account_id
        self.kind = kind
        self.username: str | None = f"acc{account_id}"  # tags of the account are found by it (D-FC-1)
        self.handler: EventHandler | None = None
        self.online = False
        self.deaf = False  # connected, but Telegram delivers no push updates (FT-2.5)
        self.starts = 0
        self._gone: asyncio.Future[None] | None = None

    async def start(self, handler: EventHandler) -> None:
        if self.account_id in self.server.banned:
            raise TelegramError("USER_DEACTIVATED_BAN")
        self.handler = handler
        self.online = True
        self.starts += 1
        self._gone = asyncio.get_running_loop().create_future()

    async def stop(self) -> None:
        self.online = False
        if self._gone is not None and not self._gone.done():
            self._gone.set_result(None)

    def drop(self, error: Exception | None = None) -> None:
        """The connection is lost (network) or ended by Telegram (ban, revoked session)."""
        self.online = False
        if self._gone is not None and not self._gone.done():
            if error is None:
                self._gone.set_result(None)
            else:
                self._gone.set_exception(error)

    async def wait_disconnected(self) -> None:
        if self._gone is not None:
            await self._gone

    async def send_message(self, chat_id: int, text: str, *, random_id: int, reply_to: int | None = None,
                           clear_draft: bool = False, entities: list[dict[str, Any]] | None = None,
                           media_from: tuple[int, int] | None = None,
                           file: tuple[str, str] | None = None, markup: dict[str, Any] | None = None,
                           path: str | None = None, as_photo: bool = False) -> int:
        await asyncio.sleep(0)
        if markup is not None and self.kind != "bot":
            raise TelegramError("BOT_ONLY", "buttons are for bots")
        if path is not None:  # a file from the disk (D-SVS-1): a document with its name, the content as latin-1
            if not await asyncio.to_thread(os.path.isfile, path):
                raise TelegramError("FILE_GONE", f"no file {path}")
            content = await asyncio.to_thread(Path(path).read_bytes)
            file = (os.path.basename(path), content.decode("latin-1"))
        msg_id = self.server.send(self.account_id, chat_id, text, random_id, reply_to, entities, media_from, file,
                                  as_photo)
        if markup is not None:
            self.server.markups[(self.account_id, chat_id, msg_id)] = markup
        if clear_draft and self.server.drafts.get((self.account_id, chat_id)):
            self.server.set_draft(self.account_id, chat_id, "")  # Telegram empties it and says so
        return msg_id

    async def pin_message(self, chat_id: int, msg_id: int) -> None:
        await asyncio.sleep(0)
        self.server.pin(self.account_id, chat_id, msg_id)

    async def forward_message(self, chat_id: int, from_chat_id: int, msg_id: int, *, random_id: int,
                              reply_to: int | None = None) -> int:
        await asyncio.sleep(0)
        return self.server.forward(self.account_id, chat_id, from_chat_id, msg_id, random_id, reply_to)

    async def send_reaction(self, chat_id: int, msg_id: int, emoji: str, keep: tuple[str, ...] = ()) -> None:
        await asyncio.sleep(0)
        self.server.react(self.account_id, chat_id, msg_id, emoji, keep)

    async def press_button(self, chat_id: int, msg_id: int, data: str) -> None:
        await asyncio.sleep(0)
        self.server.press_as(self.account_id, chat_id, msg_id, data)

    async def download_media(self, chat_id: int, msg_id: int, path: str) -> str | None:
        await asyncio.sleep(0)
        chat = self.server.chats.get(chat_id)
        for msg in chat.messages if chat is not None else []:
            if ((self.account_id in msg.ids or 0 in msg.ids) and msg.id_for(self.account_id) == msg_id
                    and msg.file_name in self.server.files):
                await asyncio.to_thread(Path(path).write_bytes, self.server.files[msg.file_name])
                return path
        return None  # no contents of that file in `server.files`

    async def custom_emoji(self, ids: list[int]) -> list[CustomEmoji]:
        await asyncio.sleep(0)
        self.server.emoji_reads.append(list(ids))
        return [self.server.emoji[i] for i in ids if i in self.server.emoji]

    async def emoji_sets(self) -> list[EmojiSet]:
        await asyncio.sleep(0)
        return [one for one, _ in self.server.emoji_sets.values()]

    async def emoji_sets_of(self, ids: list[int]) -> dict[int, EmojiSet]:
        await asyncio.sleep(0)
        known = [*self.server.emoji_sets.values(), *self.server.emoji_other_sets.values()]
        return {i: one for i in ids for one, own in known if i in own}

    async def emoji_set(self, one: EmojiSet) -> list[int]:
        await asyncio.sleep(0)
        return list({**self.server.emoji_sets, **self.server.emoji_other_sets}[one.id][1])

    async def read_history(self, chat_id: int, max_id: int) -> None:
        await asyncio.sleep(0)
        self.server.read_history(self.account_id, chat_id, max_id)

    async def add_member(self, chat_id: int, user_id: int) -> None:
        await asyncio.sleep(0)
        self.server.add_member(self.account_id, chat_id, user_id)

    async def edit_message(self, chat_id: int, msg_id: int, text: str, *,
                           entities: list[dict[str, Any]] | None = None,
                           markup: dict[str, Any] | None = None) -> None:
        await asyncio.sleep(0)
        if markup is not None and self.kind != "bot":
            raise TelegramError("BOT_ONLY", "buttons are for bots")
        self.server.edit_text(self.account_id, chat_id, msg_id, text, entities, markup)

    async def resolve_username(self, username: str) -> int:
        await asyncio.sleep(0)
        return self.server.resolve(self.account_id, username)

    async def chat_info(self, ref: int | str) -> ChatInfo:
        await asyncio.sleep(0)
        server = self.server
        server._api_call(self.account_id, "chatInfo")
        names = {i: n for n, i in server.usernames.items()}
        chat_id = server.usernames.get(ref.lstrip("@").lower()) if isinstance(ref, str) else ref
        if chat_id is None:
            raise TelegramError("USERNAME_NOT_OCCUPIED")
        if chat_id in server.people:
            raise TelegramError("USER_NOT_ADDRESS")
        chat = server.chats.get(chat_id)
        if chat_id > 0:
            title = server.names.get(chat_id) or (chat.title if chat is not None else names.get(chat_id, ""))
            return ChatInfo(chat_id, title, names.get(chat_id), "бот")
        if chat is None or (isinstance(ref, int) and self.account_id not in chat.members):
            raise TelegramError("CHANNEL_PRIVATE")
        return ChatInfo(chat_id, chat.title, names.get(chat_id), "канал" if chat.kind == "channel" else "группа")

    async def check_invite(self, link: str) -> InviteInfo:
        """As in life: the id of the chat is told only to its member."""
        await asyncio.sleep(0)
        self.server._api_call(self.account_id, "checkInvite")
        chat = self.server.chats.get(self.server.links.get(invite_hash(link) or "", 0))
        if chat is None:
            raise TelegramError("INVITE_HASH_EXPIRED")
        member = self.account_id in chat.members
        return InviteInfo(chat.title, "канал" if chat.kind == "channel" else "группа",
                          chat.chat_id if member else None, member)

    async def join(self, ref: str) -> int:
        await asyncio.sleep(0)
        server, code = self.server, invite_hash(ref)
        server._api_call(self.account_id, "join")
        chat_id = server.links.get(code, 0) if code else server.usernames.get(ref.lstrip("@").lower(), 0)
        chat = server.chats.get(chat_id)
        if chat is None:
            raise TelegramError("INVITE_HASH_EXPIRED" if code else "USERNAME_NOT_OCCUPIED")
        if self.account_id in chat.members:
            return chat_id
        if chat_id in server.by_request:
            raise TelegramError("INVITE_REQUEST_SENT")
        chat.members.add(self.account_id)
        server.joins.append((self.account_id, chat_id))
        return chat_id

    async def user_names(self, ids: list[int]) -> dict[int, str]:
        await asyncio.sleep(0)
        return {i: name for name, i in self.server.usernames.items() if i in ids}

    async def get_rights(self, chat_id: int) -> dict[str, bool]:
        await asyncio.sleep(0)
        self.server._api_call(self.account_id, "getParticipant")
        chat = self.server.chats.get(chat_id)
        if chat is None or self.account_id not in chat.members:
            raise TelegramError("CHANNEL_PRIVATE")
        admin = self.account_id in chat.admins
        return {"admin": admin, "send": self.account_id not in chat.readonly, "post": admin, "edit": admin,
                "delete": admin}

    async def delete_messages(self, chat_id: int, msg_ids: list[int]) -> int:
        await asyncio.sleep(0)
        return self.server.delete_messages(self.account_id, chat_id, msg_ids)

    async def get_dialogs(self) -> list[DialogInfo]:
        await asyncio.sleep(0)
        return self.server.dialogs(self.account_id)

    async def get_channel_difference(self, chat_id: int, pts: int, limit: int = 100) -> Difference:
        await asyncio.sleep(0)
        return self.server.get_channel_difference(self.account_id, chat_id, pts, limit)

    async def get_messages(self, chat_id: int, ids: list[int]) -> list[RawEvent]:
        await asyncio.sleep(0)
        return self.server.messages(self.account_id, chat_id, ids)

    async def get_history(self, chat_id: int, after_id: int, since: datetime, limit: int) -> list[RawEvent]:
        await asyncio.sleep(0)
        return self.server.history(self.account_id, chat_id, after_id, since, limit)
