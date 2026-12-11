"""IX - Index: the cards of users, players and groups in the group with the role `index` (IX_readme.md, D-IX-1).

`u <MelID|TGID>`, `p <PlayerID|MelID|TGID>`, `g <ID группы>` - without a slash, so they are taken by the express hook
of the Gateway (the core reads only «/» commands, and the group `index` is not read: policy presence). Only staff of
the level manager and higher; another sender gets nothing, the refusal goes to `logs` (D-RM-8). The answer is a reply
to the command, in the same group, through the Outbox.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections import OrderedDict
from pathlib import Path
from typing import Any, ClassVar

from autocash.core.commands.rights import deny
from autocash.core.directory import COMMAND_ROLE, MANAGERS
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.telegram.api import RawEvent
from autocash.modules.api import Context, Event, Module, Services
from autocash.modules.index import IX_cards as C

log = logging.getLogger(__name__)

NAME = "index"
ROLE = "index"  # the group role (RM_migrations/011_rm_vip_scamer_index.sql)
COMMAND = re.compile(r"^\s*([upgUPG])\s+(\S+)\s*$")
SEEN_MAX = 2000  # commands already answered (every account of the pool in the group sees the message)


class IndexModule(Module):
    name: ClassVar[str] = NAME
    retry_safe: ClassVar[bool] = True  # handle() writes nothing (commands go by the express hook), TZ-04
    express_path: ClassVar[bool] = True
    migrations: ClassVar[Path | None] = None

    def __init__(self) -> None:
        self._bg: set[asyncio.Task[Any]] = set()
        self._seen: OrderedDict[str, None] = OrderedDict()

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    async def handle(self, event: Event, ctx: Context) -> None:
        """Nothing comes through the queue: the commands are taken by the express hook."""

    def express(self, event: RawEvent, origin: str, received: float) -> None:
        chat = event.chat_id
        if chat is None or chat >= 0 or origin == "system" or event.forwarded or event.sender_id is None:
            return
        rt = self.svc.runtime()
        if rt.group_role(chat) not in (ROLE, COMMAND_ROLE):
            return
        m = COMMAND.match(event.plain if event.plain is not None else event.text)
        if m is None:
            return
        shared = event.chat_kind in ("supergroup", "channel")
        stamp = int(event.date.timestamp()) if event.date is not None else event.msg_id
        key = f"{chat}:{event.msg_id}" if shared else f"{chat}:{event.sender_id}:{stamp}"
        if key in self._seen:
            return  # another account of the pool saw the same message
        self._seen[key] = None
        while len(self._seen) > SEEN_MAX:
            self._seen.popitem(last=False)
        cmd = m.group(1).lower()
        if rt.directory.user_role(event.sender_id) not in MANAGERS:
            deny(self.svc.notify, rt, event.sender_id, chat, f"{NAME} {cmd}")  # the chat gets nothing
            return
        task = asyncio.create_task(self._answer(event, cmd, m.group(2), key))
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    async def _answer(self, event: RawEvent, cmd: str, arg: str, key: str) -> None:
        assert event.chat_id is not None and self.svc.outbox is not None
        pool = self.svc.db.pool
        try:
            if cmd == "u":
                text, entities = await C.user_card(pool, arg)
            elif cmd == "p":
                text, entities = await C.player_card(pool, arg)
            else:
                titles = {c: t for c, (_, t) in self.svc.chats().items()}
                text, entities = await C.group_card(pool, arg, titles)
        except Exception:
            log.exception("IX: %s %s in %s failed", cmd, arg, event.chat_id)
            text, entities = f"Ошибка: {cmd} {arg} — не выполнено, подробности в журнале.", []
        await self.svc.outbox(OutboundDraft(
            chat_id=event.chat_id, text=text, entities=entities or None, rule=f"ix.{cmd}", kind="command_reply",
            reply_to=event.msg_id, via_account=event.account_id, dedup_key=f"{NAME}:{key}"), NAME)
