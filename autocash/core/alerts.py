"""Notifications to the service groups `logs` and `debug`, and alarms.

Normally a notification is an outbound task. While PostgreSQL is unavailable (or for an
alarm) it is sent directly through the Gateway account - the emergency channel (NFT-18).
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections import deque

import asyncpg

from autocash.core import logcard
from autocash.core.config.loader import ConfigStore
from autocash.core.logcard import Card
from autocash.core.outbox.OBX_outbox import Outbox
from autocash.core.outbox.OBX_tasks import OutboundDraft, insert_outbound
from autocash.core.storage.pg import Database
from autocash.core.storage.writer import BatchWriter

log = logging.getLogger(__name__)


# A text «PREFIX: …» of a module -> the module of its card (D-LOG-1); a text without a prefix is of the core.
_PREFIXES = {"AS": "AS", "AW": "AW", "TS": "TS", "RM": "RM", "SS": "SS", "orders": "Orders", "Orders": "Orders",
             "players": "Players", "Players": "Players", "Outbox": "Outbox", "OBX": "Outbox", "CBC": "CBC", "CB": "CB",
             "FC": "FC", "QK": "QK", "QK2": "QK2", "CK": "CK", "IX": "IX", "PDFR": "PDFR", "EW": "EW"}


def as_card(text: str | Card, kind: str = logcard.INFO) -> Card:
    """A card of a plain text: «SS: проверка границ начата — …» -> [SS] проверка границ начата — …"""
    if isinstance(text, Card):
        return text
    head, sep, rest = text.partition(": ")
    module = _PREFIXES.get(head.strip()) if sep and " " not in head.strip() else None
    body = rest if module else text
    first, _, more = body.partition("\n")
    c = Card(module or "Ядро", logcard.auto(first[:1].upper() + first[1:]), kind)
    for line in more.splitlines():
        c.row("", *logcard.auto(line))
    return c


async def usernames(conn: asyncpg.Connection, ids: set[int]) -> dict[int, str | None]:
    """The usernames of the user directory (Role Manager, rm_users) - none when the table is not there."""
    if not ids or not await conn.fetchval("SELECT to_regclass('rm_users') IS NOT NULL"):
        return {}
    rows = await conn.fetch("SELECT tg_id, username FROM rm_users WHERE tg_id = ANY($1::bigint[])", list(ids))
    return {int(r["tg_id"]): r["username"] for r in rows}


ALERT_PRIORITY = 8  # the Outbox sorts by priority, the lower number goes first: players 5, alerts 8, reads 10


class Alerts:
    def __init__(self, store: ConfigStore, db: Database, writer: BatchWriter, output: Outbox) -> None:
        self._store = store
        self._db = db
        self._writer = writer
        self._output = output
        self.history: deque[tuple[float, str, str]] = deque(maxlen=200)
        self._tasks: set[asyncio.Task[bool]] = set()

    def logs(self, text: str | Card, *, dedup_key: str | None = None, pin: bool = False) -> None:
        """A card to `logs` (a plain text becomes a card, D-LOG-1); `dedup_key` - once per key; `pin` - pinned
        after it is sent (D-OBX-14: the FloodWait of an account)."""
        self._send("logs", as_card(text), emergency=False, dedup_key=dedup_key, pin=pin)

    def debug(self, text: str | Card) -> None:
        self._send("debug", as_card(text), emergency=False)

    def alarm(self, text: str | Card, exclude: int | None = None) -> None:
        """An alarm goes out at once, without PostgreSQL; `exclude` is the account it is about."""
        self._send("logs", as_card(text, logcard.IMPORTANT), emergency=True, exclude=exclude)

    def _send(self, channel: str, c: Card, *, emergency: bool, exclude: int | None = None,
              dedup_key: str | None = None, pin: bool = False) -> None:
        plain = c.plain()
        self.history.append((time.time(), channel, plain))
        log.warning("[%s] %s", channel, plain.replace("\n", " | "))
        rt = self._store.current
        chat_id = getattr(rt.config.service_chats, channel)
        if chat_id is None:
            return
        if emergency or not self._db.available:
            task = asyncio.create_task(self._output.direct_send(chat_id, plain, exclude))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            return
        key = dedup_key or f"alert:{uuid.uuid4()}"

        async def write(conn: asyncpg.Connection) -> int | None:
            return await self.insert(conn, c, channel=channel, dedup_key=key, pin=pin)

        self._writer.submit(write, after=lambda task_id: self._output.enqueue([task_id]) if task_id else None)

    async def insert(self, conn: asyncpg.Connection, c: Card, *, channel: str = "logs", dedup_key: str,
                     pin: bool = False, priority: int = ALERT_PRIORITY) -> int | None:
        """The card as an outbound task in the transaction of the caller (e.g. the daily report, TZ-00); the caller
        hands the returned task to the Outbox after the commit. None: no such service chat, or the key was used."""
        rt = self._store.current
        chat_id = getattr(rt.config.service_chats, channel)
        if chat_id is None:
            return None
        text, entities = c.with_names(await usernames(conn, c.users())).render()
        # Below the answers to players (priority 5): a flood of cards in `logs` must not hold them up (D-OBX-13).
        draft = OutboundDraft(chat_id=chat_id, text=text, rule=f"alert.{channel}", kind="notify",
                              dedup_key=dedup_key, entities=entities or None, priority=priority, pin_after_send=pin)
        return await insert_outbound(conn, draft, parent_trace_id=None, module=None,
                                     ttl_s=rt.config.outbox.ttl_s.get("notify", 3600.0), config_version=rt.version)
