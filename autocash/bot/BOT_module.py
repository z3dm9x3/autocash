"""The Telegram bot of Autosup (D-BOT-1, D-BOT-2): module `bot`.

The bot is an account of the pool of the kind `bot` (an encrypted session file like any account): its private dialogs
come through the pipeline (Gateway → … → this module, `private_dialogs`), the presses of its buttons through the
callback hook of the Gateway; everything it writes goes through the Outbox from the bot (`via_account`), buttons
included (`OutboundDraft.markup`). Users and roles - Role Manager, the common database (D-BOT-3).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel

from autocash.bot import BOT_board, BOT_content, BOT_tasks
from autocash.bot import BOT_users as users
from autocash.bot.BOT_config import BotConfig
from autocash.bot.BOT_router import BotMessage, Router, media_of
from autocash.bot.botsup import BS_flow
from autocash.core import logcard
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.telegram.api import RawEvent
from autocash.modules.api import Context, Event, Module, Services
from autocash.modules.autosup_1_0 import AS_contract as AS_api

log = logging.getLogger(__name__)
NAME = "bot"


class BotModule(Module):
    name: ClassVar[str] = NAME
    private_dialogs: ClassVar[bool] = True
    callback_path: ClassVar[bool] = True
    express_path: ClassVar[bool] = True  # the raw text of a message to the bot: a mailing of Content (D-BOT-10)
    config_model: ClassVar[type[BaseModel] | None] = BotConfig
    migrations: ClassVar[Path | None] = Path(__file__).parent / "BOT_migrations"
    # The draft of «ℹ️ Informator ℹ️» (D-IF-1) lives in the tables of IF: they exist even when IF is not connected.
    migrate_after: ClassVar[dict[str, Path]] = {
        "informator": Path(__file__).parents[1] / "modules" / "informator" / "IF_migrations"}
    periodic_s: ClassVar[float | None] = 15.0  # the boards of the task groups (D-BOT-8)

    def __init__(self) -> None:
        self.router: Router | None = None
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    def cfg(self) -> BotConfig:
        mod = self.svc.runtime().config.modules.get(NAME)
        return BotConfig.model_validate(mod.config if mod is not None else {})

    async def start(self) -> None:
        self.router = Router(self.svc.db.pool, self.cfg, self.svc.notify, self.svc)
        # Botsup (D-BOT-5): the engine of AS 1.0 writes to the players of the appeals of the bot through it.
        self.channel = BS_flow.BotChannel(self.message)
        AS_api.CHANNELS[BS_flow.ORIGIN] = self.channel

    async def message(self, bot_id: int, tg_id: int) -> BotMessage:
        """A BotMessage to write to the player from the bot outside his message (the engine of AS 1.0)."""
        return BotMessage(await users.load(self.svc.db.pool, tg_id), "", 0, datetime.now(UTC),
                          self._sender(bot_id, tg_id, f"bot:as1:{uuid.uuid4()}"), self.svc.db.pool, self.cfg(),
                          bot_id, self.svc)

    async def stop(self) -> None:
        if AS_api.CHANNELS.get(BS_flow.ORIGIN) is getattr(self, "channel", None):
            AS_api.CHANNELS.pop(BS_flow.ORIGIN, None)
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def is_bot(self, account_id: int) -> bool:
        wanted = self.cfg().bot_account
        if wanted is not None:
            return account_id == wanted
        return self.svc.accounts().get(account_id) == "bot"

    # ---- a message to the bot ------------------------------------------------------------------------------------
    async def handle(self, event: Event, ctx: Context) -> None:
        rec = event.record
        # A person: anyone outside the pool, or an account of the pool typed by hand (an operator); a message the
        # Autocash itself sent from an account of the pool (system) - only from `testers` (the test drive).
        person = rec.origin in ("external", "human") or (rec.origin == "system" and rec.sender_id in self.cfg().testers)
        if (rec.chat_id <= 0 or rec.event != "new" or rec.source == "backfill" or not person
                or rec.sender_id != rec.chat_id or not self.is_bot(rec.account_id)
                or rec.sender_role == "bot" or self.router is None):
            return
        send = self._sender(rec.account_id, rec.chat_id, f"bot:{rec.trace_id}")
        if await self.svc.db.pool.fetchval(
                "INSERT INTO bot_keyboard_cleared (tg_id) VALUES ($1) ON CONFLICT (tg_id) DO NOTHING RETURNING tg_id",
                rec.chat_id):
            # D-BOT-9: the keyboard of the old bot goes (one message carries one kind of buttons: a message of its
            # own, before the answer).
            await send(self.cfg().texts.keyboard_cleared, markup={"remove": True}, rule="bot.keyboard.remove",
                       dedup_key=f"bot:keyboard:{rec.chat_id}", priority=4)
        # The record has no media: the PDF of a receipt is read from `messages` (as AS 1.0 does).
        media = await self.svc.db.pool.fetchrow(
            "SELECT media_type, file_name FROM messages WHERE chat_id = $1 AND msg_id = $2 AND account_id = $3 "
            "ORDER BY version DESC LIMIT 1", rec.chat_id, rec.msg_id, rec.account_id)
        await self.router.on_message(rec.account_id, rec.chat_id, rec.text, rec.msg_id,
                                     datetime.fromtimestamp(rec.msg_date, UTC), send,
                                     media_type=media["media_type"] if media else None,
                                     file_name=media["file_name"] if media else None)

    def bot_id(self) -> int | None:
        wanted = self.cfg().bot_account
        if wanted is not None:
            return wanted
        return next((a for a, kind in sorted(self.svc.accounts().items()) if kind == "bot"), None)

    def express(self, event: RawEvent, origin: str, received: float) -> None:
        """A message to the bot, raw (the text with its formatting): «⭐ Content» takes it (D-BOT-10). Content 3.0
        (D-BOT-12): a message of a person in the work group cbc, as the user account that reads the group sees it."""
        if event.kind != "new" or event.chat_id is None:
            return
        if event.chat_id < 0:
            # a person, or an account of the pool typed by hand (an operator); what Autocash sent itself - no
            if self._reader(event.chat_id) == event.account_id and (
                    event.sender_id not in self.svc.accounts() or origin == "human"):
                self._spawn(self._group_message(event), "bot-group")
            return
        if event.sender_id != event.chat_id or not self.is_bot(event.account_id):
            return
        self._spawn(BOT_content.store_raw(self.svc.db.pool, event), "bot-raw")

    def _spawn(self, coro: Any, name: str) -> None:
        task = asyncio.create_task(coro, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _reader(self, chat: int) -> int | None:
        """The group cbc of Content 3.0 and the user account of the pool that reads it (the first by number)."""
        if self.svc.runtime().group_role(chat) != self.cfg().content.group_role:
            return None
        accounts = self.svc.accounts()
        users = sorted(a for a in self.svc.chats().get(chat, ([], None))[0] if accounts.get(a) == "user")
        return users[0] if users else None

    async def _group_message(self, event: RawEvent) -> None:
        """Content 3.0 in the group cbc: /start and the answers of the steps, no check of the role."""
        assert event.chat_id is not None and event.sender_id is not None
        bot = self.bot_id()
        if bot is None:
            return
        try:
            await BOT_content.store_raw(self.svc.db.pool, event)
            await self._group_content(event, bot, event.text or "", None, event.msg_id, event.account_id,
                                      event.media_type)
        except Exception as exc:
            log.exception("bot: content in the group %s", event.chat_id)
            self.svc.error("bot.content.group", exc=exc, chat_id=event.chat_id, msg_id=event.msg_id)

    async def _group_content(self, event: RawEvent, bot: int, text: str, data: str | None, msg_id: int,
                             reader: int | None, media_type: str | None) -> None:
        from autocash.bot.data import manager  # the flow of Content

        assert event.chat_id is not None and event.sender_id is not None
        if data is None and text.lstrip().lower().startswith("/cbc"):
            return  # a command of CBC, not an answer of a step: the draft stays (D-BOT-16)
        if data is None and not (text.strip() and (text.split()[0].split("@")[0].lower() == "/start"
                                                     or BOT_content.CANCEL.match(text.strip()))):
            draft = await self.svc.db.pool.fetchval(
                "SELECT 1 FROM bot_content_drafts WHERE tg_id = $1 AND chat_id = $2", event.sender_id, event.chat_id)
            if not draft:
                return  # the talk of the group: no step waits for it
        msg = BotMessage(await users.load(self.svc.db.pool, event.sender_id), text, msg_id,
                         event.date or datetime.now(UTC),
                         self._sender(bot, event.chat_id, f"bot:group:{event.chat_id}:{msg_id}:{uuid.uuid4()}"),
                         self.svc.db.pool, self.cfg(), bot, self.svc, data, media_of(media_type), None,
                         group=event.chat_id, reader=reader)
        await manager.group_handle(msg)

    # ---- a press of a button ---------------------------------------------------------------------------------------
    async def periodic(self) -> None:
        if self.svc.outbox is None:
            return
        outbox = self.svc.outbox

        async def send(draft: OutboundDraft) -> int | None:
            return await outbox(draft, NAME)

        try:
            await BOT_board.tick(self.svc, self.cfg(), send)
        except Exception as exc:
            log.exception("bot: the boards of the task groups")
            self.svc.error("bot.board", exc=exc)
        try:
            await BOT_content.tick(self.svc, self.cfg(), send, self.bot_id())
        except Exception as exc:
            log.exception("bot: the list of Content")
            self.svc.error("bot.content", exc=exc)

    def callback(self, event: RawEvent, received: float) -> None:
        if event.chat_id is None or event.sender_id is None or not self.is_bot(event.account_id):
            return
        if event.chat_id < 0:  # a button of a task card in a task group (D-BOT-8)
            if ((event.text or "").startswith("ct:")
                    and self.svc.runtime().group_role(event.chat_id) == self.cfg().content.group_role):
                self._spawn(self._group_press(event, content=True), "bot-content-press")
                return
            if (event.text or "").startswith(BOT_tasks.PRESS):
                task = asyncio.create_task(self._group_press(event), name="bot-task-press")
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
            return
        task = asyncio.create_task(self._press(event, received), name="bot-press")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _press(self, event: RawEvent, received: float) -> None:
        assert event.chat_id is not None and event.sender_id is not None
        log.info("bot: press %r of %s on message %s", event.text, event.sender_id, event.msg_id)
        if self.router is None:
            return
        try:
            send = self._sender(event.account_id, event.chat_id, f"bot:press:{uuid.uuid4()}")
            await self.router.on_message(event.account_id, event.sender_id, "", event.msg_id,
                                         datetime.fromtimestamp(received, UTC), send, data=event.text)
        except Exception as exc:
            log.exception("bot: press of %s", event.sender_id)
            self.svc.notify(logcard.card("Бот", "Ошибка обработки нажатия", logcard.ERROR)
                            .row("от", logcard.User(event.sender_id), logcard.Code(str(event.sender_id)))
                            .row("ошибка", repr(exc)[:300]), dedup_key=f"bot:err:{type(exc).__name__}")

    async def _group_press(self, event: RawEvent, content: bool = False) -> None:
        assert event.chat_id is not None and event.sender_id is not None
        if content:  # Content 3.0 in the group cbc (D-BOT-12)
            try:
                await self._group_content(event, event.account_id, "", event.text, event.msg_id,
                                          self._reader(event.chat_id), None)
            except Exception as exc:
                log.exception("bot: a press of Content in %s", event.chat_id)
                self.svc.error("bot.content.press", exc=exc, chat_id=event.chat_id, msg_id=event.msg_id)
            return
        log.info("bot: press %r of %s in %s on message %s", event.text, event.sender_id, event.chat_id, event.msg_id)
        try:
            send = self._sender(event.account_id, event.chat_id, f"bot:press:{uuid.uuid4()}")
            await BOT_tasks.press(self.svc.db.pool, self.cfg(), send, event.chat_id, event.msg_id, event.sender_id,
                                  event.text or "", self.svc.notify)
        except Exception as exc:
            log.exception("bot: press of %s in %s", event.sender_id, event.chat_id)
            self.svc.error("bot.task.press", exc=exc, chat_id=event.chat_id, msg_id=event.msg_id)

    # ---- the Outbox ------------------------------------------------------------------------------------------------
    def _sender(self, bot_id: int, user_chat: int, base: str) -> Any:
        """send(text, ...) for one message or press: tasks of the Outbox from the bot, dedup keys from `base`."""
        counter = iter(range(1, 1_000_000))

        async def send(text: str, *, markup: dict[str, Any] | None = None, rule: str = "bot.reply",
                       chat_id: int | None = None, dedup_key: str | None = None, edit: int | None = None,
                       entities: list[dict[str, Any]] | None = None, priority: int | None = None) -> int | None:
            chat = chat_id if chat_id is not None else user_chat
            # A new message in a group - any bot of the pool there (D-OBX-16); the dialog and an edit - this bot.
            draft = OutboundDraft(
                chat_id=chat, text=text, rule=rule, kind="client_reply" if chat > 0 else "notify",
                via_account=bot_id if chat > 0 or edit is not None else None, sender="bot",
                markup=markup, action="edit" if edit is not None else "send",
                target_msg_id=edit, entities=entities, dedup_key=dedup_key or f"{base}:{next(counter)}")
            if priority is not None:
                draft.priority = priority
            assert self.svc.outbox is not None
            return await self.svc.outbox(draft, NAME)

        return send
