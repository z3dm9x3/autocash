"""Telethon implementation of `TelegramClient` (the only module of the core that imports Telethon).

Incoming updates are converted to `RawEvent` from the update itself and Telethon's entity
cache only - no API calls on the inbound path (A-8). `flood_sleep_threshold=0`: FloodWait is
never slept away inside the library, it reaches our limiter (invariant 6).

NOT verified against live Telegram: automated tests cover the pure conversions only.
"""

from __future__ import annotations

import asyncio
import io
import logging
import mimetypes
import os
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, TypeVar

from PIL import Image, ImageOps
from telethon import TelegramClient as _Telethon
from telethon import errors, events, functions, types, utils
from telethon.extensions import markdown
from telethon.sessions import StringSession

from autocash.core.telegram.api import (
    CLEAR_REACTION,
    ChatInfo,
    ChatKind,
    CustomEmoji,
    DialogInfo,
    Difference,
    DifferenceTooLong,
    EmojiSet,
    EventHandler,
    EventKind,
    FloodWait,
    InviteInfo,
    RandomIdDuplicate,
    RawEvent,
    TelegramError,
    invite_hash,
)

log = logging.getLogger(__name__)

PHOTO_MAX = 9_500_000  # bytes: Telegram takes a photo up to 10 MB (D-OBX-22)
PHOTO_SIDE = 2560  # pixels
T = TypeVar("T")
# Recent dialogs read when the access hash of a private peer is not cached (D-OBX-6): one request;
# a new private dialog is on top of the list.
PEER_DIALOGS = 20
# The list of dialogs is read by pages of this size with a pause between them, and a FloodWait in the middle does not
# start it over (D-POOL-1): Telethon asks all pages at once, an account with a long list was stopped by Telegram
# after the same number of pages every time and never got further than that.
DIALOGS_PAGE = 100
DIALOGS_PAUSE_S = 2.0
DIALOGS_RESUME_S = 600.0  # a half-read list older than this is read again from the start


@dataclass(slots=True)
class DialogsPaging:
    """Where the reading of the dialog list stopped (a FloodWait): what is read and where to go on."""

    out: dict[int, DialogInfo] = field(default_factory=dict)
    date: datetime | None = None
    msg_id: int = 0
    peer: Any = None
    at: float = field(default_factory=time.monotonic)

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
# Base classes of Telethon errors: their names say nothing, the server text is in `.message`.
_GENERIC = {"RPCError", "BadRequestError", "ForbiddenError", "FloodError", "UnauthorizedError", "NotFoundError",
            "ServerError", "InvalidDCError", "AuthKeyError", "TimedOutError"}


def error_code(exc: BaseException) -> str:
    """Telegram error code of a Telethon exception: PeerFloodError -> PEER_FLOOD.

    An unknown code is returned as the server sent it (FT-11.5).
    """
    name = type(exc).__name__
    if name in _GENERIC or not name.endswith("Error"):
        return str(getattr(exc, "message", None) or name)
    return _CAMEL.sub("_", name[: -len("Error")]).upper()


def username_of(entity: Any) -> str | None:
    """The @username (no @) of a user or a chat: its own, else the first active one of several."""
    name = getattr(entity, "username", None) or next(
        (u.username for u in getattr(entity, "usernames", None) or [] if u.active), None)
    return str(name) if name else None


def info_of(entity: Any) -> ChatInfo:
    """An entity of Telethon as an address (D-CBC-28)."""
    marked, username = int(utils.get_peer_id(entity)), username_of(entity)
    if isinstance(entity, types.User):
        if not entity.bot:
            raise TelegramError("USER_NOT_ADDRESS", "a person is not an address")
        title = " ".join(p for p in (entity.first_name, entity.last_name) if p)
        return ChatInfo(marked, title, username, "бот")
    return ChatInfo(marked, str(getattr(entity, "title", None) or ""), username,
                    "канал" if getattr(entity, "broadcast", False) else "группа")


def chat_kind(msg: Any) -> ChatKind:
    peer = msg.peer_id
    if isinstance(peer, types.PeerChannel):
        return "channel" if getattr(msg, "post", False) else "supergroup"
    if isinstance(peer, types.PeerChat):
        return "group"
    if isinstance(peer, types.PeerUser):
        return "private"
    return "unknown"


def _is_pdf(document: Any) -> bool:
    if str(getattr(document, "mime_type", "") or "").lower() == "application/pdf":
        return True
    return any(str(getattr(a, "file_name", "") or "").lower().endswith(".pdf")
               for a in getattr(document, "attributes", None) or [])


def media_info(msg: Any) -> tuple[str | None, str | None]:
    media = getattr(msg, "media", None)
    if media is None:
        return None, None
    kind = type(media).__name__.removeprefix("MessageMedia").lower() or "media"
    inner = getattr(media, "photo", None) or getattr(media, "document", None)
    if kind == "document" and inner is not None and _is_pdf(inner):
        kind = "pdf"  # a receipt in PDF is a fact modules use (D-AS-10); other documents stay "document"
    ref = f"{kind}:{inner.id}" if inner is not None and getattr(inner, "id", None) is not None else None
    return kind, ref


def smaller_photo(data: bytes) -> bytes:
    """A picture too heavy for a photo of Telegram as a JPEG: the long side up to PHOTO_SIDE (Telegram keeps no more),
    what is transparent becomes white (D-OBX-22). Slow: called in a thread."""
    with Image.open(io.BytesIO(data)) as source:
        image = ImageOps.exif_transpose(source).convert("RGBA")
    image.thumbnail((PHOTO_SIDE, PHOTO_SIDE), Image.Resampling.LANCZOS)
    flat = Image.new("RGB", image.size, "white")
    flat.paste(image, mask=image.getchannel("A"))
    out = b""
    for quality in (95, 90, 80):
        buffer = io.BytesIO()
        flat.save(buffer, "JPEG", quality=quality, subsampling=0, optimize=True)
        out = buffer.getvalue()
        if len(out) <= PHOTO_MAX:
            break
    return out


def file_name(msg: Any) -> str | None:
    """The file name of an attached document (photos have none)."""
    document = getattr(getattr(msg, "media", None), "document", None)
    for a in getattr(document, "attributes", None) or []:
        name = getattr(a, "file_name", None)
        if name:
            return str(name)
    return None


def message_text(msg: Any) -> str:
    """Text with Telegram markdown where Telethon can render it, the plain text otherwise."""
    try:
        text = msg.text
    except Exception:
        text = None
    return str(text if text is not None else (getattr(msg, "message", None) or ""))


def entities_of(msg: Any) -> tuple[dict[str, Any], ...] | None:
    """The formatting of a message as plain dicts (D-CBC-3): custom emoji, links, bold... exactly as sent."""
    found = getattr(msg, "entities", None)
    if not found:
        return None
    return tuple({k: v for k, v in e.to_dict().items() if v is not None} for e in found)


def entity_from_dict(data: dict[str, Any]) -> Any:
    """A Telethon entity back from `entities_of`; an unknown kind raises TelegramError."""
    cls = getattr(types, str(data.get("_", "")), None)
    if cls is None or not str(data["_"]).startswith("MessageEntity"):
        raise TelegramError("ENTITY_UNKNOWN", f"unknown message entity {data.get('_')!r}")
    return cls(**{k: v for k, v in data.items() if k != "_"})


def reaction_count(reactions: Any) -> int | None:
    """How many reactions a MessageReactions holds; None: the message carries no reactions at all."""
    if reactions is None:
        return None
    return sum(int(getattr(r, "count", 0) or 0) for r in (getattr(reactions, "results", None) or []))


def my_reactions(reactions: Any) -> tuple[str, ...] | None:
    """The emoji the receiving account itself chose (`chosen_order` is set on them, D-CK-6); None for a "min"
    update, where Telegram leaves the own choice out."""
    if reactions is None:
        return ()
    if getattr(reactions, "min", False):
        return None
    return tuple(str(r.reaction.emoticon) for r in (getattr(reactions, "results", None) or [])
                 if getattr(r, "chosen_order", None) is not None and isinstance(r.reaction, types.ReactionEmoji))


def emoji_counts(reactions: Any) -> tuple[tuple[str, int], ...]:
    """Every plain emoji of a MessageReactions with its count, whoever put it (D-CK-7); () - none."""
    if reactions is None:
        return ()
    return tuple((str(r.reaction.emoticon), int(getattr(r, "count", 0) or 0))
                 for r in (getattr(reactions, "results", None) or []) if isinstance(r.reaction, types.ReactionEmoji))


def reply_markup_of(markup: dict[str, Any] | None) -> Any:
    """OutboundDraft.markup (D-BOT-2) -> the Telegram reply markup: inline buttons, the reply keyboard, its removal."""
    if not markup:
        return None
    if markup.get("remove"):
        return types.ReplyKeyboardHide()
    if markup.get("inline"):
        return types.ReplyInlineMarkup(rows=[types.KeyboardButtonRow(buttons=[
            types.KeyboardButtonUrl(text=str(b["text"]), url=str(b["url"]), style=button_style(b.get("style")))
            if b.get("url") else
            types.KeyboardButtonCallback(text=str(b["text"]), data=str(b["data"]).encode("utf-8"),
                                         style=button_style(b.get("style"))) for b in row])
            for row in markup["inline"]])
    if markup.get("keyboard"):
        return types.ReplyKeyboardMarkup(rows=[types.KeyboardButtonRow(buttons=[
            types.KeyboardButton(text=str(text)) for text in row]) for row in markup["keyboard"]], resize=True)
    return None


BUTTON_STYLES = {"primary": "bg_primary", "success": "bg_success", "danger": "bg_danger"}


def button_style(name: Any) -> types.KeyboardButtonStyle | None:
    """The colour of an inline button (`style`: primary / success / danger); none or unknown - the usual button."""
    field = BUTTON_STYLES.get(str(name)) if name else None
    return types.KeyboardButtonStyle(**{field: True}) if field else None


def reaction_event(account_id: int, update: Any) -> RawEvent | None:
    """UpdateMessageReactions -> RawEvent "reaction" with the number of reactions now (D-FC-2) and the own ones of
    the account (D-CK-6); groups only."""
    peer = getattr(update, "peer", None)
    if peer is None or isinstance(peer, types.PeerUser):
        return None
    reactions = getattr(update, "reactions", None)
    count = reaction_count(reactions) or 0
    kind: ChatKind = "supergroup" if isinstance(peer, types.PeerChannel) else "group"
    return RawEvent(kind="reaction", account_id=account_id, msg_id=int(update.msg_id),
                    chat_id=int(utils.get_peer_id(peer)), chat_kind=kind, reactions=count,
                    my_reactions=my_reactions(reactions), emoji=emoji_counts(reactions))


def forward_origin(msg: Any) -> tuple[int | None, int | None]:
    """A forwarded channel post: (marked channel id, post number); (None, None) otherwise or when hidden."""
    fwd = getattr(msg, "fwd_from", None)
    peer = getattr(fwd, "from_id", None)
    if isinstance(peer, types.PeerChannel):
        post = getattr(fwd, "channel_post", None)
        return int(utils.get_peer_id(peer)), int(post) if post else None
    return None, None


def message_event(kind: EventKind, account_id: int, msg: Any, chat_title: str | None = None,
                  pts: int | None = None) -> RawEvent:
    """Build a RawEvent from a Telethon message. Pure: uses only the fields of the update."""
    ckind = chat_kind(msg)
    chat_id = utils.get_peer_id(msg.peer_id)
    from_id = getattr(msg, "from_id", None)
    # Anonymous admin / posted on behalf of the chat: there is no user to take a role from (FT-2.9).
    anonymous = ckind in ("supergroup", "group") and not isinstance(from_id, types.PeerUser)
    if ckind == "channel":
        sender_id = None
    elif isinstance(from_id, types.PeerUser):
        sender_id = from_id.user_id  # of a forwarded message: the one who forwarded it
    elif ckind == "private":
        sender_id = account_id if getattr(msg, "out", False) else chat_id
    else:
        sender_id = None
    reply = getattr(msg, "reply_to", None)
    media_type, media_ref = media_info(msg)
    fwd_chat_id, fwd_msg_id = forward_origin(msg)
    # A bot: the user entities the update brought (no request); in a private dialog the chat is the other side.
    sender = getattr(msg, "_sender", None)
    if sender is None and ckind == "private" and not getattr(msg, "out", False):
        sender = getattr(msg, "_chat", None)
    sender_bot = bool(getattr(sender, "bot", False)) if sender_id is not None else False
    return RawEvent(
        kind=kind, account_id=account_id, msg_id=msg.id, chat_id=chat_id, chat_kind=ckind, sender_id=sender_id,
        date=msg.date, edit_date=getattr(msg, "edit_date", None), text=message_text(msg),
        reply_to=getattr(reply, "reply_to_msg_id", None), media_type=media_type, media_ref=media_ref,
        forwarded=getattr(msg, "fwd_from", None) is not None, anonymous=anonymous, chat_title=chat_title,
        pts=pts if ckind in ("supergroup", "channel") else None,
        plain=getattr(msg, "message", None), file_name=file_name(msg), entities=entities_of(msg),
        fwd_chat_id=fwd_chat_id, fwd_msg_id=fwd_msg_id, sender_bot=sender_bot,
        reactions=reaction_count(getattr(msg, "reactions", None)),  # how many now (FC poll, D-FC-9)
    )


def draft_event(account_id: int, update: Any) -> RawEvent | None:
    """A RawEvent "draft" from UpdateDraftMessage: private dialogs only (not Saved Messages, not topics).
    An emptied draft comes with text "". Pure: uses only the fields of the update."""
    peer = getattr(update, "peer", None)
    if not isinstance(peer, types.PeerUser) or peer.user_id == account_id or getattr(update, "top_msg_id", None):
        return None
    draft = getattr(update, "draft", None)
    text = str(getattr(draft, "message", "") or "") if isinstance(draft, types.DraftMessage) else ""
    reply = getattr(draft, "reply_to", None)
    return RawEvent(kind="draft", account_id=account_id, msg_id=0, chat_id=int(peer.user_id), chat_kind="private",
                    sender_id=account_id, date=getattr(draft, "date", None), text=text,
                    reply_to=getattr(reply, "reply_to_msg_id", None),
                    media_type="draft_media" if getattr(draft, "media", None) is not None else None)


def sent_message_id(result: Any, random_id: int) -> int:
    if isinstance(result, types.UpdateShortSentMessage):
        return int(result.id)
    for update in getattr(result, "updates", []):
        if isinstance(update, types.UpdateMessageID) and update.random_id == random_id:
            return int(update.id)
    for update in getattr(result, "updates", []):
        message_id = getattr(getattr(update, "message", None), "id", None)
        if message_id is not None:
            return int(message_id)
    raise TelegramError("NO_MESSAGE_ID", "the send result carries no message id")


def dialog_info(dialog: Any) -> DialogInfo | None:
    """One entry of the dialog list -> DialogInfo; None for chats the account has left."""
    entity = dialog.entity
    if getattr(entity, "left", False) or getattr(entity, "deactivated", False):
        return None
    banned = getattr(entity, "default_banned_rights", None)
    admin = bool(getattr(entity, "creator", False) or getattr(entity, "admin_rights", None))
    members_may_write = not getattr(banned, "send_messages", False)
    if isinstance(entity, types.Channel):
        if entity.megagroup:
            kind: ChatKind = "supergroup"
            can_send = admin or members_may_write
        else:
            kind, can_send = "channel", admin
        pts = getattr(dialog.dialog, "pts", None)
    elif isinstance(entity, types.Chat):
        kind, can_send, pts = "group", admin or members_may_write, None
    elif isinstance(entity, types.User):
        kind, can_send, pts = "private", True, None
    else:
        return None
    return DialogInfo(int(dialog.id), kind, getattr(entity, "title", None), pts, can_send)


def difference_events(account_id: int, chat_id: int, result: Any) -> list[RawEvent]:
    """New messages, edits and deletions of a getChannelDifference answer, in their order."""
    out: list[RawEvent] = []
    for msg in getattr(result, "new_messages", []):
        if isinstance(msg, types.Message):
            out.append(message_event("new", account_id, msg))
    for update in getattr(result, "other_updates", []):
        if isinstance(update, types.UpdateEditChannelMessage) and isinstance(update.message, types.Message):
            out.append(message_event("edit", account_id, update.message))
        elif isinstance(update, types.UpdateDeleteChannelMessages):
            out.extend(RawEvent(kind="delete", account_id=account_id, msg_id=msg_id, chat_id=chat_id,
                                chat_kind="supergroup") for msg_id in update.messages)
    return out


class TelethonClient:
    def __init__(self, session: str | StringSession, api_id: int, api_hash: str, *,
                 bot_token: str | None = None) -> None:
        self._bot_token = bot_token
        self._client = _Telethon(session, api_id, api_hash, flood_sleep_threshold=0)
        self._handler: EventHandler | None = None
        self.account_id = 0  # known after start()
        # Set by the pool (D-OBX-7): a Telegram call the adapter makes by itself waits for the read budget.
        self.extra_call: Callable[[str], Awaitable[None]] | None = None
        self._dialogs_paging: DialogsPaging | None = None
        self.kind = "bot" if bot_token else "user"
        self.username: str | None = None  # known after start()

    @classmethod
    def from_string(cls, session: str, api_id: int, api_hash: str, bot_token: str = "") -> TelethonClient:
        """A client over a session string taken from an encrypted session file (FT-1.9)."""
        return cls(StringSession(session), api_id, api_hash, bot_token=bot_token or None)

    async def start(self, handler: EventHandler) -> None:
        self._handler = handler
        client = self._client
        try:
            await client.connect()
            if not await client.is_user_authorized():
                if not self._bot_token:
                    await client.disconnect()
                    raise TelegramError("AUTH_KEY_UNREGISTERED", "the session is not logged in")
                await client.start(bot_token=self._bot_token)
            me = await client.get_me()
        except errors.RPCError as exc:
            raise TelegramError(error_code(exc), str(exc)) from exc
        if me is None:
            await client.disconnect()
            raise TelegramError("AUTH_KEY_UNREGISTERED", "Telegram did not return the account of this session")
        self.account_id = int(me.id)
        self.username = getattr(me, "username", None)  # its tags are found by it (D-FC-1)
        self.kind = "bot" if getattr(me, "bot", False) else "user"
        if not client.list_event_handlers():
            client.add_event_handler(self._on_new, events.NewMessage())
            client.add_event_handler(self._on_edit, events.MessageEdited())
            client.add_event_handler(self._on_delete, events.MessageDeleted())
            client.add_event_handler(self._on_action, events.ChatAction())
            client.add_event_handler(self._on_draft, events.Raw(types.UpdateDraftMessage))
            client.add_event_handler(self._on_reactions, events.Raw(types.UpdateMessageReactions))
            if self.kind == "bot":
                client.add_event_handler(self._on_callback, events.CallbackQuery())

    async def stop(self) -> None:
        await self._client.disconnect()

    async def wait_disconnected(self) -> None:
        # Telethon reconnects by itself; this future ends only when it gave up or was stopped.
        try:
            await self._client.disconnected
        except errors.RPCError as exc:
            raise TelegramError(error_code(exc), str(exc)) from exc

    # ---- incoming ------------------------------------------------------------------------
    async def _emit(self, event: RawEvent) -> None:
        if self._handler is None:
            return
        try:
            await self._handler(event)
        except Exception:
            log.exception("update handler failed (chat %s, message %s)", event.chat_id, event.msg_id)

    @staticmethod
    def _title(event: Any) -> str | None:
        chat = event.chat  # entity cache only, never an API call
        return getattr(chat, "title", None) if chat is not None else None

    @staticmethod
    def _pts(event: Any) -> int | None:
        return getattr(getattr(event, "original_update", None), "pts", None)

    async def _on_new(self, event: Any) -> None:
        await self._emit(message_event("new", self.account_id, event.message, self._title(event), self._pts(event)))

    async def _on_edit(self, event: Any) -> None:
        await self._emit(message_event("edit", self.account_id, event.message, self._title(event), self._pts(event)))
        # In supergroups Telegram often tells about new reactions by an "edit" carrying them (D-FC-2).
        reactions = getattr(event.message, "reactions", None)
        count = reaction_count(reactions)
        if count is not None and event.chat_id is not None and event.chat_id < 0:
            await self._emit(RawEvent(kind="reaction", account_id=self.account_id, msg_id=int(event.message.id),
                                      chat_id=int(event.chat_id), chat_kind=chat_kind(event.message),
                                      reactions=count, my_reactions=my_reactions(reactions),
                                      emoji=emoji_counts(reactions)))  # the own ones too: 👌 (D-CK-18)

    async def _on_delete(self, event: Any) -> None:
        # Telegram reports the chat only for channels and supergroups.
        chat_id = event.chat_id
        for msg_id in event.deleted_ids:
            await self._emit(RawEvent(
                kind="delete", account_id=self.account_id, msg_id=msg_id, chat_id=chat_id,
                chat_kind="supergroup" if chat_id is not None else "unknown",
                pts=self._pts(event) if chat_id is not None else None,
            ))

    async def _on_action(self, event: Any) -> None:
        """The account itself joined or left a chat: the membership map follows (FT-1.4)."""
        if event.chat_id is None or self.account_id not in (event.user_ids or []):
            return
        if event.user_joined or event.user_added:
            kind: EventKind = "joined"
        elif event.user_left or event.user_kicked:
            kind = "left"
        else:
            return
        await self._emit(RawEvent(kind=kind, account_id=self.account_id, msg_id=0, chat_id=event.chat_id,
                                  chat_title=self._title(event)))

    async def _on_draft(self, update: Any) -> None:
        """The cloud draft of a private dialog changed (QuickCast2, D-QK2-1); other peers are skipped."""
        event = draft_event(self.account_id, update)
        if event is not None:
            await self._emit(event)

    async def _on_reactions(self, update: Any) -> None:
        """The reactions of a message changed (FC, D-FC-2): a group message gets a "reaction" event."""
        event = reaction_event(self.account_id, update)
        if event is not None:
            await self._emit(event)

    async def _on_callback(self, event: Any) -> None:
        """A press of a button under a message of the bot (D-BOT-2): Telegram is answered at once (the clock on the
        button stops), the press goes on as the event "callback" with the data of the button as its text."""
        try:
            await event.answer()
        except Exception as exc:
            log.warning("callback answer of %s failed: %r", self.account_id, exc)
        data = event.data or b""
        await self._emit(RawEvent(kind="callback", account_id=self.account_id, msg_id=int(event.message_id),
                                  chat_id=int(event.chat_id), chat_kind="private" if event.is_private else "unknown",
                                  sender_id=int(event.sender_id), date=datetime.now(UTC),
                                  text=data.decode("utf-8", "replace")))

    # ---- active calls --------------------------------------------------------------------
    async def _call(self, method: str, awaitable: Awaitable[T]) -> T:
        try:
            return await awaitable
        except errors.RandomIdDuplicateError as exc:
            raise RandomIdDuplicate() from exc
        except errors.FloodWaitError as exc:
            raise FloodWait(float(exc.seconds), method) from exc
        except errors.RPCError as exc:
            raise TelegramError(error_code(exc), str(exc)) from exc
        except ValueError as exc:
            # Telethon could not resolve the peer from its cache: the account does not know this chat.
            raise TelegramError("PEER_ID_INVALID", str(exc)) from exc

    async def _peer(self, chat_id: int) -> Any:
        """The input peer of a chat. Telethon keeps access hashes in memory only, and a new private
        dialog may arrive without the user's hash (a short update), and none survive a restart
        (D-OBX-6). Then the recent dialogs of the account are read once: they carry the hash. A group too
        (2026-12-16): a miss of the cache is not «the account left the chat» (that drops the membership)."""
        client = self._client
        if chat_id == self.account_id and self.kind != "bot":
            return types.InputPeerSelf()  # Saved Messages of the account (D-SVS-1)
        try:
            return await client.get_input_entity(chat_id)
        except ValueError:
            if self.kind == "bot":
                raise  # a bot has no dialogs to read
        log.info("peer %s is not in the cache of account %s: reading the recent dialogs", chat_id, self.account_id)
        if self.extra_call is not None:
            await self.extra_call("getDialogs")
        async for _ in client.iter_dialogs(limit=PEER_DIALOGS):
            pass
        return await client.get_input_entity(chat_id)

    async def send_message(self, chat_id: int, text: str, *, random_id: int, reply_to: int | None = None,
                           clear_draft: bool = False, entities: list[dict[str, Any]] | None = None,
                           media_from: tuple[int, int] | None = None,
                           file: tuple[str, str] | None = None, markup: dict[str, Any] | None = None,
                           path: str | None = None, as_photo: bool = False) -> int:
        method = "messages.sendMedia" if media_from or file or path else "messages.sendMessage"
        result = await self._call(method, self._send(chat_id, text, random_id, reply_to, clear_draft, entities,
                                                     media_from, file, markup, path, as_photo))
        return sent_message_id(result, random_id)

    async def _send(self, chat_id: int, text: str, random_id: int, reply_to: int | None, clear_draft: bool,
                    raw: list[dict[str, Any]] | None = None, media_from: tuple[int, int] | None = None,
                    file: tuple[str, str] | None = None, markup: dict[str, Any] | None = None,
                    path: str | None = None, as_photo: bool = False) -> Any:
        client = self._client
        peer = await self._peer(chat_id)
        reply_markup = reply_markup_of(markup)
        if path is not None:
            # A file from the disk (D-SVS-1), uploaded and sent as a document with its own name by the low-level
            # request: the random_id stays ours (invariant 3).
            if not await asyncio.to_thread(os.path.isfile, path):
                raise TelegramError("FILE_GONE", f"no file {path}")
            name = os.path.basename(path)
            uploaded = await client.upload_file(path, file_name=name)
            media = types.InputMediaUploadedPhoto(file=uploaded) if as_photo else types.InputMediaUploadedDocument(
                file=uploaded, mime_type=mimetypes.guess_type(name)[0] or "application/octet-stream",
                attributes=[types.DocumentAttributeFilename(file_name=name)], force_file=True)
            reply = types.InputReplyToMessage(reply_to_msg_id=reply_to) if reply_to else None
            return await client(functions.messages.SendMediaRequest(
                peer=peer, media=media, message=text, random_id=random_id, reply_to=reply,
                reply_markup=reply_markup))
        if file is not None:
            # A text document uploaded and sent by the low-level request: the random_id stays ours, so a repeat
            # after a failure is recognised by Telegram (invariant 3).
            name, content = file
            uploaded = await client.upload_file(content.encode("utf-8"), file_name=name)
            media = types.InputMediaUploadedDocument(
                file=uploaded, mime_type="text/plain", attributes=[types.DocumentAttributeFilename(file_name=name)])
            reply = types.InputReplyToMessage(reply_to_msg_id=reply_to) if reply_to else None
            return await client(functions.messages.SendMediaRequest(
                peer=peer, media=media, message=text, random_id=random_id, reply_to=reply,
                reply_markup=reply_markup))
        if raw is not None:
            plain, entities = text, [entity_from_dict(e) for e in raw]  # as is: custom emoji survive (D-CBC-3)
        else:
            plain, entities = markdown.parse(text)
        reply = types.InputReplyToMessage(reply_to_msg_id=reply_to) if reply_to else None
        if media_from is not None:
            # The media of a message the account sees, sent again by its file reference: a fresh read gives a
            # valid reference, nothing is downloaded and uploaded (D-CBC-5).
            source = await client.get_messages(await self._peer(media_from[0]), ids=media_from[1])
            if source is None or getattr(source, "media", None) is None:
                raise TelegramError("MEDIA_EMPTY", f"message {media_from} has no media")
            media = utils.get_input_media(source.media)
            if as_photo and isinstance(source.media, types.MessageMediaDocument):
                # A document has no file reference of a photo: the picture is read and uploaded again (D-OBX-21).
                data = await client.download_media(source, file=bytes)
                if not data:
                    raise TelegramError("MEDIA_EMPTY", f"the file of message {media_from} is not read")
                name = file_name(source) or "photo.jpg"
                if len(data) > PHOTO_MAX:
                    size = len(data)
                    try:
                        data = await asyncio.to_thread(smaller_photo, data)
                    except (OSError, ValueError, Image.DecompressionBombError) as exc:
                        raise TelegramError("PHOTO_INVALID", f"{name}: the picture is not read: {exc!r}") from exc
                    name = os.path.splitext(name)[0] + ".jpg"
                    log.info("%s: %s bytes made %s for a photo", name, size, len(data))
                media = types.InputMediaUploadedPhoto(file=await client.upload_file(data, file_name=name))
            return await client(functions.messages.SendMediaRequest(
                peer=peer, media=media, message=plain, entities=entities or None,
                random_id=random_id, reply_to=reply, clear_draft=clear_draft or None, reply_markup=reply_markup))
        return await client(functions.messages.SendMessageRequest(
            peer=peer, message=plain, entities=entities or None, random_id=random_id, no_webpage=True,
            reply_to=reply, clear_draft=clear_draft or None, reply_markup=reply_markup,
        ))

    async def forward_message(self, chat_id: int, from_chat_id: int, msg_id: int, *, random_id: int,
                              reply_to: int | None = None) -> int:
        result = await self._call("messages.forwardMessages",
                                  self._forward(chat_id, from_chat_id, msg_id, random_id, reply_to))
        return sent_message_id(result, random_id)

    async def _forward(self, chat_id: int, from_chat_id: int, msg_id: int, random_id: int,
                       reply_to: int | None) -> Any:
        return await self._client(functions.messages.ForwardMessagesRequest(
            from_peer=await self._peer(from_chat_id), id=[msg_id], random_id=[random_id],
            to_peer=await self._peer(chat_id),
            reply_to=types.InputReplyToMessage(reply_to_msg_id=reply_to) if reply_to else None))

    async def send_reaction(self, chat_id: int, msg_id: int, emoji: str, keep: tuple[str, ...] = ()) -> None:
        await self._call("messages.sendReaction", self._react(chat_id, msg_id, emoji, keep))

    async def press_button(self, chat_id: int, msg_id: int, data: str) -> None:
        await self._call("messages.getBotCallbackAnswer", self._press(chat_id, msg_id, data))

    async def _press(self, chat_id: int, msg_id: int, data: str) -> Any:
        try:
            return await self._client(functions.messages.GetBotCallbackAnswerRequest(
                peer=await self._peer(chat_id), msg_id=msg_id, data=data.encode("utf-8")))
        except errors.BotResponseTimeoutError:
            return None  # the bot got the press, it only did not answer in time

    async def _react(self, chat_id: int, msg_id: int, emoji: str, keep: tuple[str, ...] = ()) -> Any:
        wanted = [] if emoji == CLEAR_REACTION else list(dict.fromkeys((*keep, emoji)))
        return await self._client(functions.messages.SendReactionRequest(
            peer=await self._peer(chat_id), msg_id=msg_id,
            reaction=[types.ReactionEmoji(emoticon=e) for e in wanted]))

    async def download_media(self, chat_id: int, msg_id: int, path: str) -> str | None:
        return await self._call("upload.getFile", self._download(chat_id, msg_id, path))

    async def _download(self, chat_id: int, msg_id: int, path: str) -> str | None:
        message = await self._client.get_messages(await self._peer(chat_id), ids=msg_id)
        if message is None or message.media is None:
            return None
        saved = await self._client.download_media(message, file=path)
        return str(saved) if saved else None

    async def custom_emoji(self, ids: list[int]) -> list[CustomEmoji]:
        return await self._call("messages.getCustomEmojiDocuments", self._custom_emoji(ids))

    async def _custom_emoji(self, ids: list[int]) -> list[CustomEmoji]:
        out = []
        for doc in await self._client(functions.messages.GetCustomEmojiDocumentsRequest(document_id=ids)):
            if not isinstance(doc, types.Document):
                continue
            about = next((a for a in doc.attributes if isinstance(a, types.DocumentAttributeCustomEmoji)), None)
            still = doc.mime_type == "image/webp"  # the others move (TGS, WEBM): the frame Telegram keeps with them
            drawn = [t for t in doc.thumbs or [] if not isinstance(t, types.PhotoPathSize)]  # an outline is no frame
            if not still and not drawn:
                continue
            data = await self._client.download_media(doc, file=bytes, thumb=None if still else -1)
            if about is not None and isinstance(data, bytes) and data:
                out.append(CustomEmoji(int(doc.id), about.alt, bool(about.text_color), data))
        return out

    async def emoji_sets(self) -> list[EmojiSet]:
        found = await self._call("messages.getEmojiStickers",
                                 self._client(functions.messages.GetEmojiStickersRequest(hash=0)))
        return [EmojiSet(int(s.id), int(s.access_hash), int(s.hash), str(s.title))
                for s in getattr(found, "sets", [])]

    async def emoji_sets_of(self, ids: list[int]) -> dict[int, EmojiSet]:
        return await self._call("messages.getCustomEmojiDocuments", self._emoji_sets_of(ids))

    async def _emoji_sets_of(self, ids: list[int]) -> dict[int, EmojiSet]:
        sets: dict[int, EmojiSet | None] = {}
        out = {}
        for doc in await self._client(functions.messages.GetCustomEmojiDocumentsRequest(document_id=ids)):
            about = next((a for a in getattr(doc, "attributes", [])
                          if isinstance(a, types.DocumentAttributeCustomEmoji)), None)
            ref = getattr(about, "stickerset", None)
            if not isinstance(ref, types.InputStickerSetID):
                continue
            if ref.id not in sets:
                found = getattr(await self._client(functions.messages.GetStickerSetRequest(stickerset=ref, hash=0)),
                                "set", None)
                sets[ref.id] = None if found is None else EmojiSet(int(found.id), int(found.access_hash),
                                                                   int(found.hash), str(found.title))
            one = sets[ref.id]
            if one is not None:
                out[int(doc.id)] = one
        return out

    async def emoji_set(self, one: EmojiSet) -> list[int]:
        found = await self._call("messages.getStickerSet", self._client(functions.messages.GetStickerSetRequest(
            stickerset=types.InputStickerSetID(id=one.id, access_hash=one.access_hash), hash=0)))
        return [int(d.id) for d in getattr(found, "documents", [])]

    async def read_history(self, chat_id: int, max_id: int) -> None:
        await self._call("messages.readHistory", self._read(chat_id, max_id))

    async def _read(self, chat_id: int, max_id: int) -> Any:
        return await self._client(functions.messages.ReadHistoryRequest(peer=await self._peer(chat_id), max_id=max_id))

    async def add_member(self, chat_id: int, user_id: int) -> None:
        method = "channels.inviteToChannel" if str(chat_id).startswith("-100") else "messages.addChatUser"
        await self._call(method, self._add_member(chat_id, user_id))

    async def _add_member(self, chat_id: int, user_id: int) -> Any:
        user = await self._client.get_input_entity(user_id)
        if str(chat_id).startswith("-100"):
            return await self._client(functions.channels.InviteToChannelRequest(
                channel=await self._peer(chat_id), users=[user]))
        return await self._client(functions.messages.AddChatUserRequest(chat_id=-chat_id, user_id=user,
                                                                       fwd_limit=0))

    async def edit_message(self, chat_id: int, msg_id: int, text: str, *,
                           entities: list[dict[str, Any]] | None = None,
                           markup: dict[str, Any] | None = None) -> None:
        await self._call("messages.editMessage", self._edit(chat_id, msg_id, text, entities, markup))

    async def _edit(self, chat_id: int, msg_id: int, text: str, raw: list[dict[str, Any]] | None = None,
                    markup: dict[str, Any] | None = None) -> Any:
        if raw is not None:
            plain, entities = text, [entity_from_dict(e) for e in raw]  # as is (D-FC-4)
        else:
            plain, entities = markdown.parse(text)
        return await self._client(functions.messages.EditMessageRequest(
            peer=await self._peer(chat_id), id=msg_id, message=plain, entities=entities or None, no_webpage=True,
            reply_markup=reply_markup_of(markup)))

    async def resolve_username(self, username: str) -> int:
        return await self._call("contacts.resolveUsername", self._resolve(username))

    async def user_names(self, ids: list[int]) -> dict[int, str]:
        return await self._call("users.getUsers", self._user_names(ids))

    async def _user_names(self, ids: list[int]) -> dict[int, str]:
        known = []
        for one in ids:
            try:  # the access hash of the session; nothing is asked from Telegram for one that is not there
                known.append(utils.get_input_user(await self._client.get_input_entity(one)))
            except (ValueError, TypeError):
                continue
        out = {}
        for at in range(0, len(known), 200):
            for user in await self._client(functions.users.GetUsersRequest(id=known[at:at + 200])):
                name = username_of(user)
                if name:
                    out[int(user.id)] = name
        return out

    async def chat_info(self, ref: int | str) -> ChatInfo:
        method = "contacts.resolveUsername" if isinstance(ref, str) else "channels.getChannels"
        return await self._call(method, self._chat_info(ref))

    async def _named(self, username: str) -> Any:
        """The entity of a @username: one request, its access hash goes to the cache."""
        result = await self._client(functions.contacts.ResolveUsernameRequest(username=username.lstrip("@")))
        marked = utils.get_peer_id(result.peer)
        entity = next((e for e in (*result.users, *result.chats) if utils.get_peer_id(e) == marked), None)
        if entity is None:
            raise TelegramError("USERNAME_NOT_OCCUPIED")
        return entity

    async def _chat_info(self, ref: int | str) -> ChatInfo:
        if isinstance(ref, str):
            return info_of(await self._named(ref))
        return info_of(await self._client.get_entity(await self._peer(ref)))

    async def check_invite(self, link: str) -> InviteInfo:
        return await self._call("messages.checkChatInvite", self._check_invite(link))

    async def _check_invite(self, link: str) -> InviteInfo:
        found = await self._client(functions.messages.CheckChatInviteRequest(hash=invite_hash(link) or ""))
        chat = getattr(found, "chat", None)
        if chat is not None:  # ChatInviteAlready; ChatInvitePeek - may look into it, not a member
            info = info_of(chat)
            return InviteInfo(info.title, info.what, info.id, isinstance(found, types.ChatInviteAlready))
        return InviteInfo(str(found.title), "канал" if found.broadcast else "группа", None, False)

    async def join(self, ref: str) -> int:
        method = "messages.importChatInvite" if invite_hash(ref) else "channels.joinChannel"
        return await self._call(method, self._join(ref))

    async def _join(self, ref: str) -> int:
        code = invite_hash(ref)
        if code is None:
            entity = await self._named(ref)
            if not isinstance(entity, types.Channel):
                raise TelegramError("CHANNEL_INVALID", "not a channel or a group")
            await self._client(functions.channels.JoinChannelRequest(channel=utils.get_input_channel(entity)))
            return int(utils.get_peer_id(entity))
        try:
            updates = await self._client(functions.messages.ImportChatInviteRequest(hash=code))
        except errors.UserAlreadyParticipantError:
            info = await self._check_invite(ref)
            if info.id is None:
                raise
            return info.id
        return int(utils.get_peer_id(updates.chats[0]))

    async def get_rights(self, chat_id: int) -> dict[str, bool]:
        return await self._call("channels.getParticipant", self._rights(chat_id))

    async def _rights(self, chat_id: int) -> dict[str, bool]:
        peer = await self._peer(chat_id)
        perms = await self._client.get_permissions(peer, "me")
        creator = bool(getattr(perms, "is_creator", False))
        admin = creator or bool(getattr(perms, "is_admin", False))
        send = admin
        if not admin and not getattr(perms, "has_left", False):
            entity = await self._client.get_entity(peer)
            own = getattr(getattr(perms, "participant", None), "banned_rights", None)
            everyone = getattr(entity, "default_banned_rights", None)
            send = not (getattr(entity, "broadcast", False) or getattr(own, "send_messages", False)
                        or getattr(own, "view_messages", False) or getattr(everyone, "send_messages", False))
        return {"admin": admin, "send": send,
                "post": creator or bool(getattr(perms, "post_messages", False)),
                "edit": creator or bool(getattr(perms, "edit_messages", False)),
                "delete": creator or bool(getattr(perms, "delete_messages", False))}

    async def _resolve(self, username: str) -> int:
        # Telethon stores the users and chats of the answer in its cache: the access hash is known afterwards.
        result = await self._client(functions.contacts.ResolveUsernameRequest(username=username.lstrip("@")))
        return int(utils.get_peer_id(result.peer))

    async def pin_message(self, chat_id: int, msg_id: int) -> None:
        await self._call("messages.updatePinnedMessage", self._pin(chat_id, msg_id))

    async def _pin(self, chat_id: int, msg_id: int) -> Any:
        return await self._client.pin_message(await self._peer(chat_id), msg_id, notify=False, pm_oneside=False)

    async def delete_messages(self, chat_id: int, msg_ids: list[int]) -> int:
        result = await self._call("messages.deleteMessages", self._delete(chat_id, msg_ids))
        return sum(int(getattr(r, "pts_count", 0) or 0) for r in (result or []))

    async def _delete(self, chat_id: int, msg_ids: list[int]) -> Any:
        return await self._client.delete_messages(await self._peer(chat_id), msg_ids, revoke=True)

    async def get_dialogs(self) -> list[DialogInfo]:
        if self.kind == "bot":
            return []  # Telegram gives bots no dialog list
        return await self._call("messages.getDialogs", self._dialogs())

    async def _dialogs(self) -> list[DialogInfo]:
        """The dialog list, a page at a time, resumable: a FloodWait leaves what is read in `_dialogs_paging` and the
        next call goes on from there (D-POOL-1)."""
        paging = self._dialogs_paging
        if paging is None or time.monotonic() - paging.at > DIALOGS_RESUME_S:
            paging = self._dialogs_paging = DialogsPaging()
        client = self._client
        try:
            while True:
                batch = await client.get_dialogs(
                    limit=DIALOGS_PAGE, offset_date=paging.date, offset_id=paging.msg_id,
                    offset_peer=paging.peer if paging.peer is not None else types.InputPeerEmpty(),
                    ignore_pinned=paging.peer is not None)  # the pinned ones came with the first page
                for dialog in batch:
                    info = dialog_info(dialog)
                    if info is not None:
                        paging.out[info.chat_id] = info
                paging.at = time.monotonic()
                if len(batch) < DIALOGS_PAGE:
                    break
                last = next((d for d in reversed(batch) if getattr(d, "message", None) is not None), None)
                paging.date = last.message.date if last is not None else None
                paging.msg_id = last.message.id if last is not None else 0
                paging.peer = batch[-1].input_entity
                await asyncio.sleep(DIALOGS_PAUSE_S)
        except errors.FloodWaitError:
            raise  # `_dialogs_paging` stays: the next call goes on from this page
        except BaseException:
            self._dialogs_paging = None
            raise
        self._dialogs_paging = None
        return list(paging.out.values())

    async def get_history(self, chat_id: int, after_id: int, since: datetime, limit: int) -> list[RawEvent]:
        # reverse=True reads from old to new: from `since` at first, then after the last loaded id.
        kwargs: dict[str, Any] = {"min_id": after_id} if after_id else {"offset_date": since}
        msgs = await self._call("messages.getHistory", self._messages(chat_id, limit=limit, reverse=True, **kwargs))
        return [replace(message_event("edit" if getattr(m, "edit_date", None) else "new", self.account_id, m),
                        source="backfill")
                for m in msgs if m is not None and not isinstance(m, (types.MessageEmpty, types.MessageService))]

    async def get_messages(self, chat_id: int, ids: list[int]) -> list[RawEvent]:
        msgs = await self._call("channels.getMessages", self._messages(chat_id, ids=ids))
        # With the reactions now: every emoji with its count and the own ones (the check of a reaction, D-OBX-17).
        return [replace(message_event("edit" if getattr(m, "edit_date", None) else "new", self.account_id, m),
                        emoji=emoji_counts(getattr(m, "reactions", None)),
                        my_reactions=my_reactions(getattr(m, "reactions", None)))
                for m in msgs if m is not None and not isinstance(m, types.MessageEmpty)]

    async def _messages(self, chat_id: int, **kwargs: Any) -> Any:
        return await self._client.get_messages(await self._peer(chat_id), **kwargs)

    async def get_channel_difference(self, chat_id: int, pts: int, limit: int = 100) -> Difference:
        result = await self._call("updates.getChannelDifference", self._difference(chat_id, pts, limit))
        if isinstance(result, types.updates.ChannelDifferenceTooLong):
            raise DifferenceTooLong(getattr(result.dialog, "pts", None))
        timeout = float(getattr(result, "timeout", 0) or 0)
        return difference_events(self.account_id, chat_id, result), int(result.pts), bool(result.final), timeout

    async def _difference(self, chat_id: int, pts: int, limit: int) -> Any:
        client = self._client
        channel = await client.get_input_entity(chat_id)
        result = await client(functions.updates.GetChannelDifferenceRequest(
            channel=channel, filter=types.ChannelMessagesFilterEmpty(), pts=pts, limit=limit, force=True))
        for msg in getattr(result, "new_messages", []):
            finish = getattr(msg, "_finish_init", None)
            if finish is not None:
                try:
                    finish(client, {}, None)  # lets Telethon render markdown of the text
                except Exception:
                    log.debug("could not finish a message of the difference", exc_info=True)
        return result
