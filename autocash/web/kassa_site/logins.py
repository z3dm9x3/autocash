"""kassa_site: the login by Telegram (D-WEB-11) - the side of the site; the codes are made and sent by the module
`web_site` (WEB_login.py). Works while the flag `web_tg.on` is in the data folder; else the password of auth.py.

The site leaves a request in `web_logins` and waits up to 60 s; whatever went wrong, the page gets the same error at the
same time, so it does not tell who has access. A session is a row of `web_login_sessions` (SHA-256 of the cookie):
the role and the table of the sections are read again at every request.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import re
import secrets
import time
from pathlib import Path
from typing import Any

from autocash.modules.role_manager import RM_contract as rm
from autocash.modules.web_site import WEB_access as access
from autocash.modules.web_site import WEB_login as L
from autocash.web.kassa_site.auth import BAN_SECONDS, FORGET_SECONDS, SESSION_SECONDS

MAX_WRONG = 3  # wrong codes / logins: a ban of 3 minutes of the address and of the username
FAILED = "Не получилось отправить код. Напишите Дмитрию: login ваш_username"
WRONG = "Неверный или просроченный код"


class LoginError(ValueError):
    """The text is shown on the page of the login."""

    def __init__(self, text: str, status: int = 400) -> None:
        super().__init__(text)
        self.status = status


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Attempts:
    """Wrong attempts and bans in memory. A request that is not over counts too: guesses side by side are guesses."""

    def __init__(self, clock: Any = time.monotonic) -> None:
        self.clock = clock
        self.fails: dict[str, tuple[int, float]] = {}
        self.banned: dict[str, float] = {}
        self.open: dict[int, tuple[str, float]] = {}  # request -> (address, when)

    def left(self, who: str) -> int:
        self._close_old()
        left = self.banned.get(who, 0.0) - self.clock()
        if left <= 0:
            self.banned.pop(who, None)
            return 0
        return int(left) + 1

    def wrong(self, who: str) -> bool:
        """True - this one made it a ban."""
        now = self.clock()
        count, last = self.fails.get(who, (0, 0.0))
        count = 1 if now - last > FORGET_SECONDS else count + 1
        self.fails[who] = (count, now)
        if len(self.fails) > 10_000:  # a flood of addresses
            self.fails = {k: v for k, v in self.fails.items() if now - v[1] <= FORGET_SECONDS}
        if count < MAX_WRONG or who in self.banned:
            return False
        self.banned[who] = now + BAN_SECONDS
        del self.fails[who]
        return True

    def good(self, *who: str) -> None:
        for one in who:
            self.fails.pop(one, None)

    def crowded(self, who: str) -> bool:
        return sum(ip == who for ip, _ in self.open.values()) + self.fails.get(who, (0, 0.0))[0] >= MAX_WRONG

    def _close_old(self) -> None:
        now = self.clock()
        for row in [r for r, (_, at) in self.open.items() if now - at > L.SEND_S]:
            self.wrong(self.open.pop(row)[0])

    def over(self, row: int, good: bool) -> None:
        found = self.open.pop(row, None)
        if found is not None and not good:
            self.wrong(found[0])


class LoginData:
    def __init__(self, pool: Any, data_dir: Path) -> None:
        self.pool, self.dir = pool, data_dir
        self.attempts = Attempts()
        self.asking = 0  # numbers below zero: requests with no row yet

    def on(self) -> bool:
        return (self.dir / access.FLAG).exists()

    async def _write(self, sql: str, *args: Any) -> Any:
        async with self.pool.acquire() as con, con.transaction():
            await con.execute("SET TRANSACTION READ WRITE")
            return await con.fetchrow(sql, *args)

    async def _event(self, kind: str, tg_id: int | None, ip: str, text: str) -> None:
        await self._write("INSERT INTO web_login_events (kind, tg_id, ip, text) VALUES ($1, $2, $3, $4)",
                          kind, tg_id, ip, text)

    async def _wrong(self, who: str, ip: str) -> None:
        if self.attempts.wrong(who):
            await self._event("ban", None, ip, f"3 неверных ввода, бан {BAN_SECONDS // 60} мин")

    def _free(self, *who: str) -> None:
        left = max(self.attempts.left(w) for w in who)
        if left:
            raise LoginError(f"Слишком много попыток. Подождите {left} с.", 429)

    # ---- who is signed in ------------------------------------------------------------------------------------
    async def person(self, token: str | None) -> access.Person | None:
        """By the cookie; None - no session, it is over, or the role sees nothing any more."""
        if not token:
            return None
        row = await self.pool.fetchrow(
            "SELECT s.tg_id, s.username, u.role, u.manager_code, coalesce(u.content, false) AS content "
            "FROM web_login_sessions s JOIN rm_v_users u ON u.tg_id = s.tg_id "
            "WHERE s.key = $1 AND s.expires_at > now()",
            sha(token))
        return None if row is None else await self._seen(row)

    async def _seen(self, row: Any) -> access.Person | None:
        try:
            table = await asyncio.to_thread(access.load, self.dir)
        except access.AccessError:  # a broken file does not lock out those who can mend it
            if row["role"] not in access.BOSSES:
                return None
            table = {}
        found = access.sections(table, row["role"], row["content"], row["manager_code"])
        if not found:
            return None
        return access.Person(int(row["tg_id"]), str(row["username"]), str(row["role"]), found)

    async def _enter(self, tg_id: int, username: str, ip: str, how: str) -> str | None:
        row = await self.pool.fetchrow(
            "SELECT tg_id, $2::text AS username, role, manager_code, coalesce(content, false) AS content "
            "FROM rm_v_users WHERE tg_id = $1", tg_id, username)
        if row is None or await self._seen(row) is None:
            return None
        token = secrets.token_urlsafe(32)
        await self._write("WITH old AS (DELETE FROM web_login_sessions WHERE expires_at < now()) "
                          "INSERT INTO web_login_sessions (key, tg_id, username, expires_at) "
                          "VALUES ($1, $2, $3, now() + make_interval(secs => $4))",
                          sha(token), tg_id, username, float(SESSION_SECONDS))
        await self._event("login", tg_id, ip, how)
        self.attempts.good(ip, f"@{username}")
        return token

    async def logout(self, token: str | None) -> None:
        if token:
            await self._write("DELETE FROM web_login_sessions WHERE key = $1 RETURNING key", sha(token))

    # ---- the login -------------------------------------------------------------------------------------------
    async def start(self, typed: Any, browser: str, ip: str) -> dict[str, Any]:
        """A login for one time enters at once ({"token"}); a username asks for a code ({"state": "wait"})."""
        text = str(typed or "").strip().removeprefix("@")[:64]
        self._free(ip, f"@{text.lower()}")
        if self.attempts.crowded(ip):
            raise LoginError("Слишком много попыток. Подождите минуту.", 429)
        if L.ONCE.fullmatch(text.upper()):
            row = await self._write(
                "UPDATE web_logins SET state = 'used' WHERE kind = 'once' AND state = 'sent' AND secret = $1 "
                "AND expires_at > now() RETURNING tg_id, username", L.seal(L.key(self.dir), "once", text))
            if row is not None:
                token = await self._enter(int(row["tg_id"]), str(row["username"]), ip, "одноразовый логин")
                if token is not None:
                    return {"token": token}
        username = text.lower()
        if not L.USERNAME.fullmatch(username):
            await self._wrong(ip, ip)
            raise LoginError("Введите username из Telegram или одноразовый логин")
        self.asking -= 1
        waits = self.asking
        self.attempts.open[waits] = (ip, self.attempts.clock())  # counted while the base answers
        try:
            row = await self._write("INSERT INTO web_logins (kind, username, browser, ip) VALUES ('code', $1, $2, $3) "
                                    "RETURNING id", username, sha(browser), ip)
        finally:
            self.attempts.open.pop(waits, None)
        self.attempts.open[int(row["id"])] = (ip, self.attempts.clock())
        return {"state": "wait"}

    async def state(self, browser: str) -> dict[str, Any]:
        """wait -> code; failed only when the minute is over, whatever the reason."""
        row = await self.pool.fetchrow(
            "SELECT id, state, EXTRACT(EPOCH FROM now() - created_at)::float8 AS age, "
            "EXTRACT(EPOCH FROM expires_at - now())::float8 AS left FROM web_logins "
            "WHERE browser = $1 AND kind = 'code' ORDER BY id DESC LIMIT 1", sha(browser))
        if row is None:
            return {"state": "none"}
        if row["state"] == "sent":
            self.attempts.over(int(row["id"]), good=True)
            return {"state": "code", "left": int(row["left"])} if row["left"] > 0 else {"state": "none"}
        if row["state"] == "used":
            return {"state": "none"}
        if row["age"] <= L.SEND_S:
            return {"state": "wait"}
        # not after the error: a code that is late does not work any more
        await self._write("UPDATE web_logins SET state = 'failed' WHERE id = $1 AND state IN ('new', 'sending') "
                          "RETURNING id", row["id"])
        self.attempts.over(int(row["id"]), good=False)
        return {"state": "failed", "error": FAILED}

    async def code(self, typed: Any, browser: str, ip: str) -> str:
        """The token of the session for the right code of this browser."""
        code = re.sub(r"\s", "", str(typed or ""))[:16]
        self._free(ip)
        # the try is counted in the base first: many requests at once are still three
        row = await self._write(
            "UPDATE web_logins SET tries = tries + 1 WHERE id = (SELECT id FROM web_logins WHERE browser = $1 "
            "AND kind = 'code' ORDER BY id DESC LIMIT 1) AND state = 'sent' AND tries < $2 AND expires_at > now() "
            "RETURNING id, tg_id, username, secret", sha(browser), MAX_WRONG)
        if row is not None:
            self._free(f"@{row['username']}")
            if hmac.compare_digest(L.seal(L.key(self.dir), "code", code), str(row["secret"])):
                used = await self._write("UPDATE web_logins SET state = 'used' WHERE id = $1 AND state = 'sent' "
                                         "RETURNING id", row["id"])
                token = await self._enter(int(row["tg_id"]), str(row["username"]), ip, "код") if used else None
                if token is not None:
                    return token
            await self._wrong(f"@{row['username']}", ip)
        await self._wrong(ip, ip)
        self._free(ip)
        raise LoginError(WRONG, 401)

    # ---- the table of the sections ---------------------------------------------------------------------------
    async def table(self) -> dict[str, Any]:
        rows = []
        table = await asyncio.to_thread(access.load, self.dir)
        for r in await self.pool.fetch("SELECT code FROM rm_v_roles WHERE scope = 'user' ORDER BY sort DESC, code"):
            code = str(r["code"])
            names = [(code, code)] + ([(access.CONTENT, "manager content")] if code == rm.MANAGER else [])
            rows += [{"row": k, "title": t, "open": sorted(access.row_of(table, k)), "fixed": k in access.BOSSES}
                     for k, t in names]
        return {"sections": [{"code": k, "title": v} for k, v in access.SECTIONS.items()], "rows": rows,
                "on": self.on()}

    async def allow(self, body: dict[str, Any], who: access.Person, ip: str) -> dict[str, Any]:
        row, section, on = body.get("row"), body.get("section"), body.get("on")
        now = await self.table()
        title = next((r["title"] for r in now["rows"] if r["row"] == row), None)
        if title is None or not isinstance(section, str) or not isinstance(on, bool):
            raise access.AccessError("Обновите страницу")
        if access.save(self.dir, str(row), section, on):  # no await between the read and the write of the file
            await self._event("access", who.tg_id, ip, f"{title}: {access.SECTIONS[section]} — "
                                                       f"{'включено' if on else 'выключено'}")
        return await self.table()
