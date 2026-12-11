"""TEMP: a temporary module (to be deleted). In the group -5207929468 every new message of the kassa bot
7185799444 is answered (a reply) with a fixed template. Once per message: edits are not answered again.
"""

from __future__ import annotations

from typing import ClassVar

from autocash.core.record import MessageRecord
from autocash.modules.api import Context, EntityDecl, Event, Module

# The playground group (role temp_playground_bot): the basic group and the supergroup it became (2026-12-10).
CHAT_IDS = frozenset({-5207929468, -1005681351033})
BOT_ID = 7185799444  # the kassa platform bot
SENDER_ID = 8826131190  # the bot of Autocash (a pool account, kind bot)
TEMPLATE ="00000000000\nХХХХХХХ"
ENTITY = "temp.replied"


class TempModule(Module):
    name: ClassVar[str] = "temp"
    # The group has no template: its messages are untyped, and "unknown" reaches only a module that names it
    # (a mask "*" does not match it); `wants` then picks the kassa bot in the playground group.
    subscriptions: ClassVar[list[str]] = ["unknown"]
    entities: ClassVar[list[EntityDecl]] = [EntityDecl(ENTITY)]

    def wants(self, record: MessageRecord) -> bool:
        return record.chat_id in CHAT_IDS and record.sender_id == BOT_ID

    async def handle(self, event: Event, ctx: Context) -> None:
        rec = event.record
        if rec.chat_id not in CHAT_IDS or rec.sender_id != BOT_ID:
            return
        key = f"{rec.chat_id}:{rec.msg_id}"
        if await ctx.fetchrow("SELECT 1 FROM entities WHERE entity_type = $1 AND entity_key = $2", ENTITY, key):
            return  # already answered (an edit or a repeat)
        ctx.upsert_entity(ENTITY, key, state="replied")
        # The bot of Autocash writes, without a reply (customer 2026-12-10): a basic group numbers messages per
        # account, and a bot does not see other bots, so it cannot reply to the kassa bot's message.
        ctx.send(rec.chat_id, TEMPLATE, rule="temp.template", kind="notify", via_account=SENDER_ID)
