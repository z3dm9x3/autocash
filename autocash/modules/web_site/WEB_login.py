"""WEB: the login of the site by Telegram (D-WEB-11) - the side of Autocash.

  * a code: the site leaves a row in `web_logins`; the person is found by the username, the code goes to the private
    dialog from Dmitry's account, the message is read back, and only then the site asks for the code;
  * a login for one time: `login <username>` written to Dmitry in private; the person is known by the Telegram id, the
    username must be the own one;
  * `logout` in private ends all the sessions of the person.

The usernames of the staff are mostly not in the base, so they are asked from Telegram by the ids of those who may enter
(at most once a minute). A name typed on the site is never looked up in Telegram: strangers could use up the limits of
the account. A refusal is never told to the site: it shows the same error to everyone after 60 seconds.
The codes are in no log: the text of the task of the Outbox is erased when it is finished.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import re
import secrets
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from autocash.core import logcard
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.telegram.api import RawEvent, TelegramError
from autocash.modules.web_site import WEB_access as access

log = logging.getLogger(__name__)

ACCOUNT = 8201927395  # Dmitry
KEY_FILE = "web_login.key"
SEND_S = 60  # the site waits this long for a code to be sent
CODE_S, ONCE_S = 180, 600  # how long a code and a login for one time work
GAP_S, WINDOW_S, IN_WINDOW = 60, 600, 3  # codes to one person: one a minute, three in ten minutes
COMMANDS_S, COMMANDS = 180, 3  # `login` of one person
NAMES_S = 60  # the usernames are asked again after this long
DENY_S = 600  # a refusal of one person goes to logs once in this long
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L
ONCE = re.compile(f"[{ALPHABET}]{{8}}")
USERNAME = re.compile(r"[a-z0-9_]{3,32}")
ERASED = "Вход на сайт (код скрыт)"
_LOGIN = re.compile(r"/?login(?:\s+@?(\S+))?\s*", re.IGNORECASE)
_LOGOUT = re.compile(r"/?logout\s*", re.IGNORECASE)


def key(data_dir: Path) -> bytes:
    """The key of the codes: made once, never in the base - a code of 6 digits is found by its plain hash at once."""
    path = data_dir / KEY_FILE
    try:
        with open(path, "xb") as f:
            f.write(secrets.token_bytes(32))
    except FileExistsError:
        pass
    value = path.read_bytes()
    if len(value) != 32:
        raise RuntimeError(f"{KEY_FILE} is broken")
    return value


def seal(secret_key: bytes, kind: str, code: str) -> str:
    return hmac.new(secret_key, f"{kind}:{code.upper()}".encode(), hashlib.sha256).hexdigest()


def key_of(row_id: int) -> str:
    return f"web:login:{row_id}"


class Logins:
    def __init__(self, svc: Any, data_dir: Path, hurry: Callable[[], None] = lambda: None) -> None:
        self.svc, self.dir, self.hurry = svc, data_dir, hurry
        self.names: dict[int, str] = {}  # the staff: id -> username, lower case
        self.names_at = float("-inf")
        self.asked: dict[int, deque[float]] = {}
        self.denied: dict[int, float] = {}
        self.tasks: set[asyncio.Task[None]] = set()

    def on(self) -> bool:
        return bool(self.svc.switches.is_on(access.SWITCH))

    # ---- the private messages to Dmitry ----------------------------------------------------------------------
    def message(self, ev: RawEvent) -> None:
        """The hook of the live messages: only `login` and `logout` a person writes to Dmitry."""
        if (ev.account_id != ACCOUNT or ev.chat_kind != "private" or ev.sender_id is None or ev.sender_id == ACCOUNT
                or ev.sender_id != ev.chat_id or not self.on()):
            return
        text = (ev.text or "").strip()
        found = _LOGIN.fullmatch(text)
        if found is None and _LOGOUT.fullmatch(text) is None:
            return
        work = self.once(ev.sender_id, (found.group(1) or "").lower()) if found else self.logout(ev.sender_id)
        task = asyncio.create_task(self._safe(work), name="web-login")
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _safe(self, work: Any) -> None:
        try:
            await work
        except Exception as exc:
            log.warning("WEB: login in private: %s", type(exc).__name__)
            self.svc.error("web.login", exc=exc)

    def _often(self, tg_id: int) -> bool:
        now, times = time.monotonic(), self.asked.setdefault(tg_id, deque())
        while times and now - times[0] > COMMANDS_S:
            times.popleft()
        if len(times) >= COMMANDS:
            return True
        times.append(now)
        return False

    def _deny(self, tg_id: int, why: str) -> None:
        now = time.monotonic()
        if now - self.denied.get(tg_id, float("-inf")) < DENY_S:
            return
        self.denied[tg_id] = now
        self.svc.notify(logcard.card("WEB", "Отказ во входе на сайт", logcard.NOTICE)
                        .row("кто", logcard.User(tg_id)).row("причина", why))

    async def once(self, tg_id: int, username: str) -> None:
        if tg_id not in await access.staff(self.svc.db.pool, self.dir):
            if username:  # «login» alone from a player is a word, not a try
                self._deny(tg_id, "нет доступа к сайту")
            return
        if self._often(tg_id):
            return
        own = (await self._ask([tg_id])).get(tg_id)
        if not username or own != username:
            self._deny(tg_id, "нет username в Telegram" if own is None else "в команде не свой username")
            return
        code = "".join(secrets.choice(ALPHABET) for _ in range(8))
        pool = self.svc.db.pool
        async with pool.acquire() as con, con.transaction():
            await con.execute("UPDATE web_logins SET state = 'cancelled' WHERE tg_id = $1 AND kind = 'once' "
                              "AND state = 'sent'", tg_id)
            row = await con.fetchval(
                "INSERT INTO web_logins (kind, username, tg_id, state, secret, made_at, expires_at) "
                "VALUES ('once', $1, $2, 'sent', $3, now(), now() + make_interval(secs => $4)) RETURNING id",
                username, tg_id, seal(key(self.dir), "once", code), float(ONCE_S))
        await self._send(row, tg_id, f"Ваш одноразовый логин: `{code}`\nВведите его на сайте в поле логина, код "
                                     f"запрашивать не нужно. Действует {ONCE_S // 60} минут.")

    async def logout(self, tg_id: int) -> None:
        done = await self.svc.db.pool.fetch("DELETE FROM web_login_sessions WHERE tg_id = $1 RETURNING key", tg_id)
        if done:  # nobody else is answered: a stranger learns nothing
            await self.svc.outbox(OutboundDraft(chat_id=tg_id, text="Вы вышли с сайта на всех устройствах.",
                                                rule="web.logout", kind="notify", via_account=ACCOUNT, priority=2,
                                                ttl_s=300), "web_site")

    async def _send(self, row: int, tg_id: int, text: str) -> None:
        await self.svc.outbox(OutboundDraft(chat_id=tg_id, text=text, rule="web.login", kind="notify",
                                            via_account=ACCOUNT, priority=1, ttl_s=SEND_S - 10,
                                            dedup_key=key_of(row)), "web_site")

    # ---- the usernames ---------------------------------------------------------------------------------------
    async def _ask(self, ids: list[int]) -> dict[int, str]:
        """id -> username now, from Telegram; one the account has never met is not there."""
        if self.svc.user_names is None or not ids:
            return {}
        return {i: n.lower() for i, n in (await self.svc.user_names(ACCOUNT, ids)).items() if n}

    async def find(self, username: str) -> int | None:
        """The one person of the staff with this username; None - nobody, or several."""
        known = await access.staff(self.svc.db.pool, self.dir)
        if time.monotonic() - self.names_at >= NAMES_S:
            self.names_at = time.monotonic()
            try:
                self.names = await self._ask(sorted(known))
            except (TelegramError, OSError, TimeoutError) as exc:  # those of before, or of the base
                log.warning("WEB: the usernames are not read: %r", exc)
        found = [i for i, base in known.items() if (self.names.get(i) or (base or "").lower()) == username]
        return found[0] if len(found) == 1 else None

    # ---- the codes the site asks for ---------------------------------------------------------------------------
    async def run(self) -> None:
        pool = self.svc.db.pool
        for row in await pool.fetch("SELECT * FROM web_logins WHERE state IN ('new', 'sending') ORDER BY id LIMIT 20"):
            await (self._make(row) if row["state"] == "new" else self._check(row))
        await self._erase()
        await self._tell()

    async def _state(self, row_id: int, state: str) -> None:
        await self.svc.db.pool.execute("UPDATE web_logins SET state = $2, hidden = hidden OR made_at IS NULL "
                                       "WHERE id = $1 AND state IN ('new', 'sending')", row_id, state)

    async def _make(self, row: Any) -> None:
        pool = self.svc.db.pool
        if not self.on() or datetime.now(UTC) - row["created_at"] > timedelta(seconds=SEND_S / 2):
            await self._state(row["id"], "failed")
            return
        tg_id = await self.find(row["username"])
        if tg_id is None:
            await self._state(row["id"], "refused")
            return
        times = [r["made_at"] for r in await pool.fetch(
            "SELECT made_at FROM web_logins WHERE kind = 'code' AND tg_id = $1 AND made_at > now() - "
            "make_interval(secs => $2)", tg_id, float(WINDOW_S))]
        if len(times) >= IN_WINDOW or (times and datetime.now(UTC) - max(times) < timedelta(seconds=GAP_S)):
            await self._state(row["id"], "refused")
            return
        code = f"{secrets.randbelow(1_000_000):06d}"
        async with pool.acquire() as con, con.transaction():
            await con.execute("UPDATE web_logins SET state = 'cancelled' WHERE tg_id = $1 AND kind = 'code' "
                              "AND state IN ('sending', 'sent')", tg_id)
            # the mark first: a failure after it loses the code, but never sends two
            await con.execute("UPDATE web_logins SET state = 'sending', tg_id = $2, secret = $3, made_at = now() "
                              "WHERE id = $1", row["id"], tg_id, seal(key(self.dir), "code", code))
        await self._send(row["id"], tg_id, f"Код для входа на сайт: `{code}`\nДействует {CODE_S // 60} минуты. Никому "
                                           "его не сообщайте. Если вы не входите на сайт, ничего не делайте.")
        self.hurry()

    async def _check(self, row: Any) -> None:
        """Delivered and seen in the dialog - the site may ask for the code."""
        pool = self.svc.db.pool
        task = await pool.fetchrow("SELECT status, reason_code, finished_at, delivered_msg_id FROM outbound_tasks "
                                   "WHERE dedup_key = $1", key_of(row["id"]))
        why = ""
        if task is not None and task["status"] == "delivered" and task["delivered_msg_id"] is not None:
            try:
                seen = await self.svc.read_messages(ACCOUNT, row["tg_id"], [int(task["delivered_msg_id"])])
                codes = re.findall(r"(?<!\d)\d{6}(?!\d)", " ".join(m.text or "" for m in seen))
                if any(hmac.compare_digest(seal(key(self.dir), "code", c), row["secret"]) for c in codes):
                    await pool.execute(
                        "UPDATE web_logins SET state = 'sent', expires_at = now() + make_interval(secs => $2) "
                        "WHERE id = $1 AND state = 'sending' AND created_at > now() - make_interval(secs => $3)",
                        row["id"], float(CODE_S), float(SEND_S))
                    return
                why = "сообщения нет в чате"
            except (TelegramError, OSError, TimeoutError) as exc:
                why = f"сообщение не прочитано: {type(exc).__name__}"
        elif task is not None and task["finished_at"] is not None:
            why = str(task["reason_code"] or task["status"])
        late = datetime.now(UTC) - row["created_at"] > timedelta(seconds=SEND_S)
        if (task is not None and task["finished_at"] is not None and task["status"] != "delivered") or late:
            await self._state(row["id"], "failed")
            self.svc.notify(logcard.card("WEB", "Код входа не отправлен", logcard.NOTICE)
                            .row("кому", logcard.User(int(row["tg_id"]))).row("причина", why or "не ушёл за минуту"))
        else:
            self.hurry()

    async def _erase(self) -> None:
        """The codes leave the tasks of the Outbox as soon as these are finished."""
        await self.svc.db.pool.execute(
            "WITH done AS (UPDATE outbound_tasks t SET text = $1 FROM web_logins l WHERE NOT l.hidden "
            "AND l.made_at IS NOT NULL AND t.dedup_key = 'web:login:' || l.id AND t.finished_at IS NOT NULL "
            "RETURNING l.id) UPDATE web_logins SET hidden = true WHERE id IN (SELECT id FROM done)", ERASED)

    async def _tell(self) -> None:
        pool = self.svc.db.pool
        rows = await pool.fetch("UPDATE web_login_events SET told = true WHERE NOT told RETURNING *")
        for r in sorted(rows, key=lambda x: int(x["id"])):
            title, kind = {"login": ("Вход на сайт", logcard.SUCCESS), "ban": ("Бан на входе сайта", logcard.NOTICE),
                           "access": ("Доступ к разделам изменён", logcard.SUCCESS)}[r["kind"]]
            card = logcard.card("WEB", title, kind)
            if r["tg_id"] is not None:
                role = self.svc.runtime().directory.user_role(int(r["tg_id"]))
                card = card.row("кто", logcard.User(int(r["tg_id"])), f" ({role})")
            self.svc.notify(card.row("что", r["text"]).row("IP", logcard.Code(r["ip"]) if r["ip"] else ""))

    async def close_all(self) -> None:
        """/web tg on: everybody signs in anew."""
        await self.svc.db.pool.execute("DELETE FROM web_login_sessions")


def set_flag(data_dir: Path, on: bool) -> None:
    path = data_dir / access.FLAG
    if on:
        key(data_dir)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text("on", "utf-8")
        os.replace(tmp, path)
    else:
        path.unlink(missing_ok=True)
