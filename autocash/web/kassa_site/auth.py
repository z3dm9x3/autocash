"""kassa_site: the login - one login and password, a ban of an address after 5 wrong attempts, sessions in memory.

The login and the password are in `world_time_login.txt` in the folder Send of the account Dmitry
(data/accounts/8201927395 .../Send; the module Drop sends that folder to the Saved Messages of the account, customer
2026-12-15). Only the scrypt hash of the password stays in memory.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # the project root (autocash/web/kassa_site -> ...)
DROP_ACCOUNT = 8201927395  # the account whose folder Send keeps the login and the password
CREDENTIALS_FILE = "world_time_login.txt"
MAX_ATTEMPTS = 5  # wrong passwords in a row from one address ...
BAN_SECONDS = 180  # ... and the address is banned for 3 minutes
FORGET_SECONDS = 600  # wrong attempts are forgotten after this long without a new one
SESSION_SECONDS = 12 * 3600


def hash_password(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)


class Guard:
    """Counts wrong attempts per address, bans, and keeps the sessions."""

    def __init__(self, login: str, salt: bytes, digest: bytes,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.login, self.salt, self.digest = login, salt, digest
        self.clock = clock
        self.lock = threading.Lock()
        self.fails: dict[str, tuple[int, float]] = {}  # address -> (wrong attempts, time of the last)
        self.banned: dict[str, float] = {}  # address -> the end of the ban
        self.sessions: dict[str, float] = {}  # token -> expiry

    def banned_for(self, who: str) -> int:
        """Seconds of the ban left, 0 when the address is free."""
        with self.lock:
            until = self.banned.get(who)
            if until is None:
                return 0
            left = until - self.clock()
            if left <= 0:
                del self.banned[who]
                self.fails.pop(who, None)
                return 0
            return int(left) + 1

    def check(self, who: str, login: str, password: str) -> str | None:
        """A session token for the right login and password, else None (and the attempt is counted)."""
        ok_login = hmac.compare_digest(login.encode("utf-8"), self.login.encode("utf-8"))
        ok_pass = hmac.compare_digest(hash_password(password, self.salt), self.digest)  # always computed
        now = self.clock()
        with self.lock:
            if ok_login and ok_pass:
                self.fails.pop(who, None)
                token = secrets.token_urlsafe(32)
                self.sessions[token] = now + SESSION_SECONDS
                for old in [t for t, exp in self.sessions.items() if exp < now]:
                    del self.sessions[old]
                return token
            count, last = self.fails.get(who, (0, 0.0))
            count = 1 if now - last > FORGET_SECONDS else count + 1
            self.fails[who] = (count, now)
            if count >= MAX_ATTEMPTS:
                self.banned[who] = now + BAN_SECONDS
            return None

    def valid(self, token: str | None) -> bool:
        if not token:
            return False
        with self.lock:
            expiry = self.sessions.get(token)
            if expiry is None or expiry < self.clock():
                self.sessions.pop(token, None)
                return False
            return True

    def logout(self, token: str | None) -> None:
        with self.lock:
            self.sessions.pop(token or "", None)


def drop_dir(root: Path = ROOT) -> Path:
    """data/accounts/<TGID> <name>/Send of the account Dmitry: the folder of the module Drop (DRP)."""
    for folder in sorted((root / "data" / "accounts").glob(f"{DROP_ACCOUNT}*")):
        if folder.is_dir():
            return folder / "Send"
    raise FileNotFoundError(f"no folder data/accounts/{DROP_ACCOUNT}* in {root}")


def load_guard(path: Path | None = None) -> Guard:
    """The login and the password from the lines `login: ...` and `password: ...`."""
    fields: dict[str, str] = {}
    for line in (path or drop_dir() / CREDENTIALS_FILE).read_text("utf-8").splitlines():
        name, sep, value = line.partition(":")
        if sep:
            fields[name.strip().lower()] = value.strip()
    salt = secrets.token_bytes(16)
    return Guard(fields["login"], salt, hash_password(fields["password"], salt))
