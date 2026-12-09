"""OBX fuse: a FloodWait lowers the limits of the account for a while, in steps (D-OBX-14, replaces D-OBX-7's
"halved once, back only by hand").

Any FloodWait on an account, whatever the method: both limits of that account (writes and reads per minute)
are halved for `outbox.fuse_window_s` (15 min). When the window ends:
  * there was a FloodWait in it -> halved again, for one more window, down to `outbox.fuse_floor` (1/8);
  * there was none -> the full limits are back.
Every FloodWait also pauses the account for the time Telegram asked (the limiter of the pool). The state is
stored in `obx_account_limits`: it survives a restart. `/obx reset <account | all>` gives the full limits back
at once. A change of the limits is told to the group `logs`. Limits are per account; the rule is the same for
every module.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from autocash.core import logcard
from autocash.core.storage.pg import Database

log = logging.getLogger(__name__)

FIRST = 0.5
WINDOW_S = 900.0  # used when no settings are given (tests of the antiflood alone)
FLOOR = 0.125
_SHOWN = {1.0: "полные", 0.5: "×½", 0.25: "×¼", 0.125: "×⅛"}


def shown(factor: float) -> str:
    return _SHOWN.get(factor, f"×{factor:g}")


@dataclass(slots=True)
class _State:
    factor: float = 1.0
    until: float = 0.0  # the end of the window, epoch seconds
    flooded: bool = False  # a FloodWait came within the window


class Fuse:
    def __init__(self, db: Database, notify: Callable[..., None],
                 settings: Callable[[], tuple[float, float]] | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self._db = db
        self._notify = notify
        self._settings = settings or (lambda: (WINDOW_S, FLOOR))
        self._clock = clock
        self._states: dict[int, _State] = {}
        self._bg: set[asyncio.Task[None]] = set()

    @property
    def factors(self) -> dict[int, float]:
        return {a: self.factor(a) for a in list(self._states)}

    def factor(self, account_id: int) -> float:
        """The share of the full limits now (1, 1/2, 1/4, 1/8); a window that ended is closed first."""
        state = self._states.get(account_id)
        if state is None:
            return 1.0
        if state.factor < 1.0 and self._clock() >= state.until:
            self._close_window(account_id, state)
        return state.factor

    async def load(self) -> None:
        rows = await self._db.pool.fetch(
            "SELECT account_id, factor, extract(epoch FROM window_until) AS until, flooded FROM obx_account_limits")
        now = self._clock()
        for r in rows:
            factor = float(r["factor"])
            # A row of the old fuse has no window: its window is over, the next check gives the limits back.
            self._states[int(r["account_id"])] = _State(factor, float(r["until"] or now), bool(r["flooded"]))
        lowered = [a for a, s in self._states.items() if s.factor < 1.0]
        if lowered:
            log.warning("OBX fuse: lowered limits of accounts %s hold until their windows end", lowered)

    def trip(self, account_id: int, method: str, seconds: float) -> None:
        """A FloodWait: full limits -> halved for a window; within a window -> marked, lowered again at its end."""
        log.warning("FloodWait %.0f s on %s of account %s", seconds, method, account_id)
        window, floor = self._settings()
        state = self._states.setdefault(account_id, _State())
        if self.factor(account_id) < 1.0:
            if not state.flooded:
                state.flooded = True
                self._store(account_id, state, method, seconds)
            return
        state.factor, state.until, state.flooded = max(FIRST, floor), self._clock() + window, False
        self._tell(account_id, f"FloodWait {seconds:.0f} с — лимиты аккаунта {shown(state.factor)} на "
                               f"{window / 60:.0f} мин", logcard.NOTICE, method)
        self._store(account_id, state, method, seconds)

    def _close_window(self, account_id: int, state: _State) -> None:
        window, floor = self._settings()
        if state.flooded:
            lower = max(floor, state.factor / 2)
            if lower < state.factor:
                self._tell(account_id, f"Снова FloodWait — лимиты аккаунта {shown(lower)} на {window / 60:.0f} мин",
                           logcard.NOTICE)
            state.factor, state.until, state.flooded = lower, self._clock() + window, False
        else:
            state.factor, state.until, state.flooded = 1.0, 0.0, False
            self._tell(account_id, f"{window / 60:.0f} мин без FloodWait — лимиты аккаунта восстановлены",
                       logcard.SUCCESS)
        self._store(account_id, state)

    def _tell(self, account_id: int, title: str, kind: str, method: str | None = None) -> None:
        card = logcard.card("Outbox", title, kind).row("аккаунт", logcard.User(account_id))
        if method is not None:
            card = card.row("метод", logcard.Code(method))
        self._notify(card.row("вернуть сразу", logcard.Code(f"/obx reset {account_id}")))

    def _store(self, account_id: int, state: _State, method: str | None = None, seconds: float | None = None) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # no loop (a unit test of the antiflood): the state lives in memory only
        task = loop.create_task(self._write(account_id, _State(state.factor, state.until, state.flooded),
                                            method, seconds))
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    async def _write(self, account_id: int, state: _State, method: str | None, seconds: float | None) -> None:
        try:
            await self._db.pool.execute(
                "INSERT INTO obx_account_limits (account_id, factor, window_until, flooded, tripped_at, "
                "tripped_method, tripped_wait_s) VALUES ($1, $2, CASE WHEN $3 > 0 THEN to_timestamp($3) END, $4, "
                "CASE WHEN $5::text IS NULL THEN NULL ELSE now() END, $5, $6) "
                "ON CONFLICT (account_id) DO UPDATE SET factor = EXCLUDED.factor, "
                "window_until = EXCLUDED.window_until, flooded = EXCLUDED.flooded, "
                "tripped_at = coalesce(EXCLUDED.tripped_at, obx_account_limits.tripped_at), "
                "tripped_method = coalesce(EXCLUDED.tripped_method, obx_account_limits.tripped_method), "
                "tripped_wait_s = coalesce(EXCLUDED.tripped_wait_s, obx_account_limits.tripped_wait_s)",
                account_id, state.factor, state.until, state.flooded, method, seconds)
        except Exception:
            log.exception("OBX fuse: the limits of %s are not stored (they hold until a restart)", account_id)

    async def reset(self, account_id: int | None, author: int) -> list[int]:
        """Back to the full limits at once: one account, or every account (None). Returns the accounts reset."""
        accounts = [a for a in list(self._states) if self.factor(a) < 1.0 and (account_id is None or a == account_id)]
        if accounts:
            await self._db.pool.execute(
                "UPDATE obx_account_limits SET factor = 1, window_until = NULL, flooded = false, reset_at = now(), "
                "reset_by = $2 WHERE account_id = ANY($1::bigint[])", accounts, author)
            for a in accounts:
                self._states[a] = _State()
        return accounts
