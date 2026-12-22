"""kassa_site: the tab Support - the report of /endwork (/ew) now, as a card (customer, 2026-12-21).

The same counts as the command (EW_module.report_text: the appeals of the Moscow day up to now against the day before
up to the same time), read through the read-only pool of the site; at most once in TTL_S for every open page.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from typing import Any

from autocash.core.pool import hours
from autocash.modules.autosup_1_0.EW import EW_module

TTL_S = 30.0


class SupportData:
    def __init__(self, pool: Any, accounts: Any) -> None:
        self.pool = pool
        self.accounts = accounts  # AccountsData: the folder of account.yaml, the hours set on the site
        self.lock = asyncio.Lock()
        self.cached: tuple[float, dict[str, Any]] | None = None

    def _schedule(self, account_id: int) -> hours.Schedule:
        try:
            return hours.load(self.accounts._accounts_dir(), account_id, self.accounts.switches_path)[0]
        except hours.ScheduleError:
            return hours.DEFAULT

    async def report(self) -> dict[str, Any]:
        async with self.lock:
            now = time.monotonic()
            if self.cached is None or now - self.cached[0] >= TTL_S:
                at = datetime.now(UTC)
                text = await EW_module.report_text(self.pool, self._schedule, at)
                self.cached = (now, {"title": "Итоги дня", "command": "/endwork",
                                     "at": at.astimezone(EW_module.MSK).strftime("%d.%m.%Y %H:%M"),
                                     "lines": text.splitlines()})
            return self.cached[1]
