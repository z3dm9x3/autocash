"""kassa_site: a command of Autocash typed in the search (D-WEB-10). The site writes it to `web_commands` and reads the
answer there; the module `web_site` checks and runs it (WEB_commands.py)."""

from __future__ import annotations

import re
import time
from collections import deque
from datetime import UTC, datetime
from typing import Any

import asyncpg

MAX_TEXT = 500
PER_MINUTE = 10
SILENT_S = 60  # the module has not taken it for so long: Autocash is not running
NOT_YET = "Команды заработают после перезапуска Autocash"
_TOKEN = re.compile(r"[\w-]{8,64}")


class CommandError(ValueError):
    """The request is wrong: the text is the answer."""


class CommandData:
    def __init__(self, pool: Any) -> None:
        self.pool = pool
        self.times: deque[float] = deque()

    async def add(self, body: dict[str, Any], login: str, tg_id: int | None = None) -> dict[str, Any]:
        token, text = str(body.get("token") or ""), str(body.get("text") or "").strip()
        if not _TOKEN.fullmatch(token):
            raise CommandError("Обновите страницу")
        if not text.startswith("/") or len(text) < 2 or not text.isprintable():
            raise CommandError("Команды начинаются с /")
        if len(text) > MAX_TEXT:
            raise CommandError(f"Команда длиннее {MAX_TEXT} символов")
        now = time.monotonic()
        while self.times and now - self.times[0] > 60:
            self.times.popleft()
        if len(self.times) >= PER_MINUTE:
            raise CommandError("Слишком часто: не больше 10 команд в минуту")
        self.times.append(now)
        try:
            async with self.pool.acquire() as con, con.transaction():
                await con.execute("SET TRANSACTION READ WRITE")
                await con.execute("INSERT INTO web_commands (token, text, login, tg_id) VALUES ($1, $2, $3, $4) "
                                  "ON CONFLICT (token) DO NOTHING", token, text, login, tg_id)
        except (asyncpg.UndefinedTableError, asyncpg.UndefinedColumnError) as exc:
            raise CommandError(NOT_YET) from exc
        return {"state": "new"}

    async def state(self, token: str) -> dict[str, Any]:
        row = await self.pool.fetchrow("SELECT state, answer, created_at FROM web_commands WHERE token = $1", token)
        if row is None:
            raise CommandError("Такой команды нет")
        if row["state"] == "new" and (datetime.now(UTC) - row["created_at"]).total_seconds() > SILENT_S:
            return {"state": "refused", "answer": "Autocash не ответил, команда не выполнена"}
        return {"state": row["state"], "answer": row["answer"] or ""}
