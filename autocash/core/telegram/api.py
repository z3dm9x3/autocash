"""Telegram client abstraction. Core code depends on this module, never on Telethon directly."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol, TypeVar

ChatKind = Literal["supergroup", "channel", "group", "private", "unknown"]
# "joined" / "left": the account itself entered or left the chat (left also covers a deleted chat).
# "draft": the cloud draft of a private dialog of the account changed (text: the draft, msg_id 0); only
# the draft hooks of the Gateway see it, it is never stored (D-QK2-1).
# "reaction": the reactions of a message changed (msg_id, `reactions` - how many there are now); only the
# reaction hooks of the Gateway see it, it is never stored (D-FC-2).
# "callback": a press of a button under a message of a bot account (D-BOT-2): msg_id - that message, sender_id - who
# pressed, text - the data of the button; Telegram is answered by the client at once; only the callback hooks of the
# Gateway see it, it is never stored.
# The text of an outbound "react" that takes back every reaction of the account on the message (D-CK-18).
CLEAR_REACTION = "-"

EventKind = Literal["new", "edit", "delete", "joined", "left", "draft", "reaction", "callback"]
T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class RawEvent:
    kind: EventKind
    account_id: int
    msg_id: int
    chat_id: int | None = None  # None: deletion in a private chat / basic group
    chat_kind: ChatKind = "unknown"
    sender_id: int | None = None
    date: datetime | None = None
    edit_date: datetime | None = None
    text: str = ""  # may contain Telegram markdown
    reply_to: int | None = None
    media_type: str | None = None
    media_ref: str | None = None
    forwarded: bool = False
    anonymous: bool = False  # anonymous admin / posted on behalf of the chat
    chat_title: str | None = None
    source: str = "live"
    pts: int | None = None  # channel/supergroup update counter, when the update carries it
    # The text exactly as Telegram has it, without markdown (None: the same as `text`). Modules that parse
    # fixed text formats need it: a bold header comes as `**[HEADER]**` in `text` (D-SS-3).
    plain: str | None = None
    file_name: str | None = None  # the name of an attached document, as the sender's client gave it
    # The formatting of `plain` exactly as Telegram has it (custom emoji, links, ...): Telethon entities as
    # dicts, `{"_": "MessageEntityBold", "offset": 0, "length": 4}`, offsets in UTF-16 units. None: no
    # formatting or not given. Only modules that must resend a text unchanged need it (D-CBC-3).
    entities: tuple[dict[str, Any], ...] | None = None
    # A forward of a channel post: the marked id of the channel and the number of the post (D-CBC-4).
    fwd_chat_id: int | None = None
    fwd_msg_id: int | None = None
    # kind "reaction" (D-FC-2): the number of reactions the message has now (0: all were taken back).
    reactions: int | None = None
    # kind "reaction" (D-CK-6): the emoji the receiving account itself has on the message now (() - none); None -
    # Telegram did not say (a "min" update).
    my_reactions: tuple[str, ...] | None = None
    # kind "reaction" (D-CK-7): every emoji on the message now with its count, whoever put it (() - none); None -
    # not given. Telegram gives the counts in every update, "min" ones too.
    emoji: tuple[tuple[str, int], ...] | None = None
    # The sender is a bot (Telegram's flag of the user, when the update carries the user): sender_role "bot" (D-AS-12).
    sender_bot: bool = False


@dataclass(frozen=True, slots=True)
class DialogInfo:
    chat_id: int
    kind: ChatKind
    title: str | None = None
    pts: int | None = None  # channels and supergroups only
    can_send: bool = True


EventHandler = Callable[[RawEvent], Awaitable[None]]
Difference = tuple[list[RawEvent], int, bool, float]  # events, new pts, final, timeout (seconds)


class TelegramError(Exception):
    """Any Telegram API error; `code` is stored as is when it is not in the dictionary."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


class FloodWait(TelegramError):
    def __init__(self, seconds: float, method: str = "") -> None:
        super().__init__("FLOOD_WAIT", f"FLOOD_WAIT_{int(seconds)}")
        self.seconds = seconds
        self.method = method


class RandomIdDuplicate(TelegramError):
    def __init__(self) -> None:
        super().__init__("RANDOM_ID_DUPLICATE")


class DifferenceTooLong(TelegramError):
    """The gap is too big for getChannelDifference; `pts` is the current counter if known (FT-2.7)."""

    def __init__(self, pts: int | None = None) -> None:
        super().__init__("DIFFERENCE_TOO_LONG")
        self.pts = pts


@dataclass(frozen=True, slots=True)
class CustomEmoji:
    """A custom emoji (D-CBC-23): `picture` - the file of a still one, the still frame of one that moves."""

    id: int  # document_id
    alt: str  # the usual emoji under it
    mono: bool  # of one colour: it takes the colour of the text
    picture: bytes


@dataclass(frozen=True, slots=True)
class EmojiSet:
    id: int
    access_hash: int
    hash: int  # changes with the set
    title: str


# An invite link: t.me/+hash, t.me/joinchat/hash, tg://join?invite=hash; t.me/+digits is a phone number, not a chat.
_INVITE = re.compile(r"^(?:(?:https?://)?(?:www\.)?(?:t|telegram)\.me/(?:\+|joinchat/)|tg://join\?invite=)"
                     r"(?!\d{5,15}/?$)([\w-]{8,64})/?$", re.IGNORECASE)


def invite_hash(ref: str) -> str | None:
    """The hash of an invite link; None - it is not one (a @username, for example)."""
    found = _INVITE.match(ref.strip())
    return found.group(1) if found is not None else None


@dataclass(frozen=True, slots=True)
class ChatInfo:
    """What an address is (D-CBC-28)."""

    id: int  # marked; a bot - its user id
    title: str
    username: str | None  # no @
    what: str  # бот | канал | группа (a supergroup too)


@dataclass(frozen=True, slots=True)
class InviteInfo:
    """Where an invite link leads. Telegram names the id only to those who are in the chat (or may look into it)."""

    title: str
    what: str  # канал | группа
    id: int | None  # marked; None - not told
    member: bool  # the account that asked is there already


class TelegramClient(Protocol):
    account_id: int  # known after start() at the latest
    kind: str  # "user" | "bot"

    async def start(self, handler: EventHandler) -> None: ...

    async def stop(self) -> None: ...

    async def wait_disconnected(self) -> None:
        """Returns (or raises TelegramError) when the connection is gone."""
        ...

    async def send_message(self, chat_id: int, text: str, *, random_id: int, reply_to: int | None = None,
                           clear_draft: bool = False, entities: list[dict[str, Any]] | None = None,
                           media_from: tuple[int, int] | None = None,
                           file: tuple[str, str] | None = None, markup: dict[str, Any] | None = None,
                           path: str | None = None, as_photo: bool = False) -> int:
        """`clear_draft`: Telegram also empties the cloud draft of the chat (QuickCast2, D-QK2-2).
        `entities` (D-CBC-3): `text` is plain and goes with this formatting as is (no markdown).
        `media_from` (chat, message): the picture / file of that message goes with `text` as its caption.
        `file` (name, UTF-8 text): a text document with this name goes with `text` as its caption (D-SS-13).
        `markup` (D-BOT-2, bot accounts only): buttons, see OutboundDraft.markup.
        `path` (D-SVS-1): the file at this path of the machine goes as a document with its name, `text` - caption.
        `as_photo` (D-OBX-21): the media of `media_from` is a picture sent as a file, it goes as a photo."""
        ...

    async def pin_message(self, chat_id: int, msg_id: int) -> None:
        """Pin silently, for both sides of a private dialog (Outbox action "pin", D-OBX-5)."""
        ...

    async def delete_messages(self, chat_id: int, msg_ids: list[int]) -> int:
        """Delete for everyone (Outbox action "delete", D-OBX-8); returns how many were deleted (0: none,
        e.g. not ours and no admin right, or already gone). A refusal of Telegram raises TelegramError."""
        ...

    async def forward_message(self, chat_id: int, from_chat_id: int, msg_id: int, *, random_id: int,
                              reply_to: int | None = None) -> int:
        """Forward one message of `from_chat_id` to `chat_id` (Outbox action "forward", D-CB-2); returns the
        id of the copy in `chat_id`. `reply_to`: the copy answers that message of `chat_id` (D-AS-9)."""
        ...

    async def press_button(self, chat_id: int, msg_id: int, data: str) -> None:
        """Press the inline button with `data` under the message of a bot (Outbox action "click", D-BOT-6)."""
        ...

    async def send_reaction(self, chat_id: int, msg_id: int, emoji: str, keep: tuple[str, ...] = ()) -> None:
        """Put the reaction `emoji` on a message (Outbox action "react", D-OBX-9) next to the own reactions `keep`
        (Telegram takes the whole list of the account: what is not in it is taken back, D-OBX-17);
        `CLEAR_REACTION` - every own reaction taken back."""
        ...

    async def download_media(self, chat_id: int, msg_id: int, path: str) -> str | None:
        """Save the file of a message to `path` (a read; SS get, D-SS-12); the saved path, None: no file."""
        ...

    async def custom_emoji(self, ids: list[int]) -> list[CustomEmoji]:
        """The custom emoji with these numbers (a read); one that is gone or has no picture is skipped."""
        ...

    async def emoji_sets(self) -> list[EmojiSet]:
        """The sets of custom emoji added to this account (user accounts only; a read)."""
        ...

    async def emoji_sets_of(self, ids: list[int]) -> dict[int, EmojiSet]:
        """The set of each of these custom emoji, added to the account or not (D-CBC-24); one with no set is skipped."""
        ...

    async def emoji_set(self, one: EmojiSet) -> list[int]:
        """The numbers of the emoji of a set, in its order (a read)."""
        ...

    async def read_history(self, chat_id: int, max_id: int) -> None:
        """Mark the private dialog `chat_id` read up to the message `max_id` (Outbox action "read", D-OBX-12)."""
        ...

    async def add_member(self, chat_id: int, user_id: int) -> None:
        """Add the user `user_id` to the group `chat_id` (Outbox action "invite", D-OBX-11). A member already:
        TelegramError USER_ALREADY_PARTICIPANT (the Outbox counts it done)."""
        ...

    async def edit_message(self, chat_id: int, msg_id: int, text: str, *,
                           entities: list[dict[str, Any]] | None = None,
                           markup: dict[str, Any] | None = None) -> None:
        """Replace the text of an own message (Outbox action "edit", D-CB-2). The same text: Telegram
        answers MESSAGE_NOT_MODIFIED (TelegramError). `entities` (D-FC-4): `text` is plain and goes with this
        formatting as is, as in send_message. `markup` (D-BOT-8, bots only): the buttons of the message after the
        edit; None - a message of a bot loses its inline buttons."""
        ...

    async def resolve_username(self, username: str) -> int:
        """The marked id of a public @username (user, bot, group or channel); a read, one request (D-CB-3).
        The access hash stays in the cache of this account, so it can write there afterwards."""
        ...

    async def user_names(self, ids: list[int]) -> dict[int, str]:
        """id -> the @username (no @) of these people now (a read, D-WEB-11); one this account has never met or
        without a username is skipped."""
        ...

    async def chat_info(self, ref: int | str) -> ChatInfo:
        """A bot, a channel or a group by its @username or marked id (a read, D-CBC-28). A person is not an address:
        TelegramError USER_NOT_ADDRESS."""
        ...

    async def check_invite(self, link: str) -> InviteInfo:
        """Where an invite link leads, without joining (a read, D-CBC-28). The link is never in an error."""
        ...

    async def join(self, ref: str) -> int:
        """Join a group or a channel by an invite link or a public @username (Outbox action "join", D-OBX-25);
        returns its marked id, for a member already too. INVITE_REQUEST_SENT - an admin has to let the account in."""
        ...

    async def get_rights(self, chat_id: int) -> dict[str, bool]:
        """The rights of this account in a group or a channel (a read): `admin`, `send` (may write there: in a
        channel - an admin; in a group - not muted, by itself or with everyone), `post` (publish in a channel),
        `edit` (edit the messages of others), `delete` (delete them). Content 3.0 (D-BOT-12)."""
        ...

    async def get_dialogs(self) -> list[DialogInfo]: ...

    async def get_channel_difference(self, chat_id: int, pts: int, limit: int = 100) -> Difference: ...

    async def get_history(self, chat_id: int, after_id: int, since: datetime, limit: int) -> list[RawEvent]:
        """History FORWARD in time: messages with id > `after_id` (0: from `since` on), oldest first,
        marked source="backfill". Forward, so that the stages of one key arrive in their order."""
        ...

    async def get_messages(self, chat_id: int, ids: list[int]) -> list[RawEvent]:
        """Current state of the messages (a reconciliation re-read, FT-З.10); missing ones are skipped."""
        ...


class Limiter(Protocol):
    """All active API calls of one account go through its limiter (FT-10.1)."""

    async def call(self, priority: int, method: str, fn: Callable[[], Awaitable[T]]) -> T: ...
