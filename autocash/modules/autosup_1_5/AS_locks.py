"""AS 1.5: a lock per dialog instead of one lock of the module (TZ-06, D-AS-47).

A dialog is (TGID of the player, account of the pool / bot). The messages of one dialog are handled one after another;
different dialogs - in parallel. A lock is made when first needed and dropped by `prune` when nobody holds or waits
for it, so the memory does not grow with the number of players.

The PDF of a receipt is read outside any lock (`PdfCache`): the step that needs its text takes it from the cache, or
starts the reading in the background and comes back to the step a moment later.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

log = logging.getLogger(__name__)

Key = tuple[int, int]
PDF_TTL_S = 3600.0
PENDING = object()  # the text is being read


class DialogLocks:
    def __init__(self) -> None:
        self._locks: dict[Key, asyncio.Lock] = {}

    def of(self, tg_id: int, account_id: int) -> asyncio.Lock:
        key = (int(tg_id), int(account_id))
        lock = self._locks.get(key)
        if lock is None:
            lock = self._locks[key] = asyncio.Lock()
        return lock

    def row(self, row: Any) -> asyncio.Lock:
        """The lock of the dialog of an appeal (a row of as15_appeals)."""
        return self.of(int(row["tg_id"]), int(row["account_id"]))

    def prune(self) -> int:
        """Drop the locks nobody holds or waits for; returns how many."""
        idle = [k for k, lock in self._locks.items() if not lock.locked() and not getattr(lock, "_waiters", None)]
        for key in idle:
            self._locks.pop(key, None)
        return len(idle)

    def __len__(self) -> int:
        return len(self._locks)


class PdfCache:
    """(player, message) -> the text of the PDF (None: not read). Filled in the background, outside the locks."""

    def __init__(self, read: Callable[[int, int, int], Awaitable[str | None]]) -> None:
        self._read = read  # (account, player, message) -> text
        self._texts: dict[Key, tuple[float, str | None]] = {}
        self._tasks: dict[Key, asyncio.Task[None]] = {}

    def get(self, account_id: int, tg_id: int, msg_id: int) -> Any:
        """The text (or None), or PENDING after the reading was started."""
        self._purge()
        key = (int(tg_id), int(msg_id))
        hit = self._texts.get(key)
        if hit is not None:
            return hit[1]
        self.start(account_id, tg_id, msg_id)
        return PENDING

    def start(self, account_id: int, tg_id: int, msg_id: int) -> None:
        key = (int(tg_id), int(msg_id))
        if key in self._texts or key in self._tasks:
            return
        task = asyncio.create_task(self._fill(key, int(account_id)), name=f"as15-pdf-{tg_id}-{msg_id}")
        self._tasks[key] = task

    async def _fill(self, key: Key, account_id: int) -> None:
        try:
            text = await self._read(account_id, key[0], key[1])
        except Exception as exc:  # a receipt that can not be read only means: no text
            log.info("AS1.5: the PDF %s of %s is not read: %r", key[1], key[0], exc)
            text = None
        finally:
            self._tasks.pop(key, None)
        self._texts[key] = (time.monotonic(), text)

    def _purge(self) -> None:
        now = time.monotonic()
        for key in [k for k, (at, _) in self._texts.items() if now - at > PDF_TTL_S]:
            self._texts.pop(key, None)

    async def wait(self) -> None:
        """Tests: until every reading started is done."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks.values()), return_exceptions=True)
