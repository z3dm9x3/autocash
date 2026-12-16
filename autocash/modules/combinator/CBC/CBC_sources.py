"""CBC: the addresses of Content added in the bot («Добавить источник», D-BOT-10, 2026-12-16).

An address is registered as it was typed (`cbc.content_targets`, status check, title «⚠️ …») and cannot be chosen for a
mailing until it is found. Looked for in this order, bots first, then channels, then groups (customer):

1. the base: the bots Role Manager knows (`rm_v_users`) and the pool's own; the chats of the pool (`sources` - the
   kind, `Services.chats()` - the title); no call to Telegram;
2. Telegram, a @username only: every active account of the pool reads it once (`Services.resolve`, the limiter of the
   account), quietly; the accounts that did are kept in `scanned`.

The first look is 10 seconds, in the dialog of the bot (`CBC_contract.add_source`); what is not found is looked for by
the periodic of CBC. The card of the address in cbcdb is edited when it is found (CBC_module `_source_cards`).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

import asyncpg

from autocash.core.telegram.api import FloodWait, TelegramError

log = logging.getLogger(__name__)
BOT, CHANNEL, GROUP = "бот", "канал", "группа"
_NUMBER = re.compile(r"^-?[\d\s]+$")  # digits and spaces: a TGID (customer 2026-12-16)
_USERNAME = re.compile(r"^@([A-Za-z][A-Za-z0-9_]{3,31})$")
CHANNEL_BASE = 10**12  # a marked id of a channel or a supergroup: -(10**12 + the number)
RECHECK_S = 30  # the base is looked at again for an address not found, as often as this
FIRST_LOOK_S = 10  # the first look belongs to the dialog of the bot; CBC takes an address after it


@dataclass(frozen=True, slots=True)
class Found:
    tg_id: int  # the marked id (a bot: its user id)
    what: str  # бот | канал | группа
    name: str  # the name shown: the title, or @username
    username: str | None

    @property
    def title(self) -> str:
        return f"{self.name} ({self.tg_id})"

    @property
    def kind(self) -> str:  # cbc.content_targets.kind: a group is written to as a channel is
        return "bot" if self.what == BOT else "channel"

    @property
    def chat_ref(self) -> str:
        return f"@{self.username}" if self.what == BOT and self.username else str(self.tg_id)

    @property
    def link(self) -> str | None:
        return f"https://t.me/{self.username}" if self.username else None


def address_of(text: str) -> str | None:
    """What the user typed as an address: «@name» (a bot) or digits and spaces (a TGID, «-100…» too); else None."""
    text = text.strip()
    if _NUMBER.match(text) and any(ch.isdigit() for ch in text):
        return "".join(text.split())
    if _USERNAME.match(text):
        return text
    return None


def candidates(number: int) -> list[int]:
    """A TGID as it can be marked: a user or a bot, a channel or a supergroup (-100…), an ordinary group."""
    if number < 0:
        return [number]
    return [number, -(CHANNEL_BASE + number), -number]


def card_text(row: dict[str, Any]) -> str:
    """The card of an address in cbcdb: as typed while it is looked for, then what it is."""
    if row["status"] == "ok" and row["what"]:
        return f"✅ Источник: {row['title']}\nТип: {row['what']}"
    return f"⚠️ Источник на проверке\n{row['raw']}"


# ---- registration ------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Registered:
    code: str
    title: str
    exists: bool
    what: str | None
    ready: bool


async def register(pool: Any, author: int, raw: str) -> Registered:
    """The address as typed; one registered already (the number in any form, the @username) is not made twice."""
    low = raw.lower()
    numbers = candidates(int(raw)) if not raw.startswith("@") else []
    row = await pool.fetchrow(
        "SELECT * FROM cbc.content_targets WHERE active AND (lower(coalesce(raw, '')) = $1 OR lower(chat_ref) = $1 "
        "OR tg_id = ANY($2::bigint[]) OR chat_ref = ANY($3::text[])) ORDER BY sort LIMIT 1",
        low, numbers, [str(n) for n in numbers])
    if row is not None:
        return Registered(row["code"], row["title"], True, row["what"], row["status"] == "ok")
    for attempt in range(5):
        try:
            n = await pool.fetchval("SELECT coalesce(max(substring(code from 4)::int), 0) + 1 "
                                    "FROM cbc.content_targets WHERE code ~ '^src[0-9]+$'")
            code, title = f"src{n}", f"⚠️ {raw}"
            await pool.execute(
                "INSERT INTO cbc.content_targets (code, title, kind, chat_ref, sort, status, raw, author) "
                "VALUES ($1, $2, 'channel', $3, $4, 'check', $5, $6)", code, title, raw, 100 + n, raw, author)
            return Registered(code, title, False, None, False)
        except asyncpg.UniqueViolationError:
            if attempt == 4:
                raise
    raise AssertionError("unreachable")


async def apply(pool: Any, code: str, found: Found) -> bool:
    """The address is found: it can be chosen, its title is the name and the TGID."""
    result = await pool.execute(
        "UPDATE cbc.content_targets SET status = 'ok', what = $2, tg_id = $3, title = $4, kind = $5, chat_ref = $6, "
        "link = $7, checked_at = now() WHERE code = $1 AND status = 'check'",
        code, found.what, found.tg_id, found.title, found.kind, found.chat_ref, found.link)
    return result.endswith("1")


# ---- the look ----------------------------------------------------------------------------------------------------
async def _rm_bot(pool: Any, number: int | None, username: str | None) -> str | None:
    """A bot Role Manager knows (the view of its contract): its @username ('' if it has none); None - not a bot."""
    if not await pool.fetchval("SELECT to_regclass('rm_v_users')"):
        return None
    row = await pool.fetchrow(
        "SELECT username FROM rm_v_users WHERE is_bot AND (tg_id = $1 OR lower(username) = $2) LIMIT 1",
        number, username)
    return None if row is None else (row["username"] or "")


async def _bot(pool: Any, svc: Any, number: int | None, username: str | None) -> Found | None:
    if number is not None and number < 0:
        return None
    name = await _rm_bot(pool, number, username)
    if name is None:  # a bot of the pool itself
        for account, own in svc.usernames().items():
            if svc.accounts().get(account) == "bot" and (account == number or (username and own == username)):
                number, name = account, own
                break
    if name is None:
        return None
    if number is None:
        number = await pool.fetchval("SELECT tg_id FROM rm_v_users WHERE lower(username) = $1", username)
    if number is None:
        return None
    name = name or username or ""
    return Found(int(number), BOT, f"@{name}" if name else "бот", name or None)


async def _chat(pool: Any, svc: Any, ids: list[int], username: str | None = None) -> Found | None:
    """A channel, then a group, among the chats the pool has (the kind - `sources`, the title - the dialogs)."""
    kinds = {r["chat_id"]: (r["kind"], r["title"]) for r in await pool.fetch(
        "SELECT chat_id, kind, title FROM sources WHERE chat_id = ANY($1::bigint[])", ids)}
    chats = svc.chats()
    known = [i for i in ids if i < 0 and (i in kinds or i in chats)]
    if not known:
        return None

    def what(chat: int) -> str:
        kind = kinds.get(chat, (None, None))[0]
        return CHANNEL if kind == "channel" or (kind is None and chat < -CHANNEL_BASE) else GROUP

    known.sort(key=lambda c: what(c) != CHANNEL)  # channels first
    chat = known[0]
    title = chats.get(chat, ([], None))[1] or kinds.get(chat, (None, None))[1]
    return Found(chat, what(chat), title or (f"@{username}" if username else "без названия"), username)


async def look_in_base(pool: Any, svc: Any, raw: str) -> Found | None:
    """Bots, then channels, then groups; the base only."""
    username = raw[1:].lower() if raw.startswith("@") else None
    number = None if username else int(raw)
    found = await _bot(pool, svc, number, username)
    if found is not None or number is None:
        return found
    return await _chat(pool, svc, candidates(number))


async def look_in_telegram(pool: Any, svc: Any, code: str, raw: str) -> Found | None:
    """A @username: each active account of the pool reads it once (the user accounts first); a read that waits for
    the account (FloodWait) is left for the next look."""
    if not raw.startswith("@") or svc.resolve is None:
        return None
    for account, _kind in sorted(svc.accounts().items(), key=lambda a: (a[1] != "user", a[0])):
        done = await pool.fetchval("SELECT $1 = ANY(scanned) FROM cbc.content_targets WHERE code = $2", account, code)
        if done is not False:
            continue  # looked already (or the address is gone)
        try:
            marked = await svc.resolve(account, raw)
        except FloodWait:
            continue
        except TelegramError as exc:
            log.info("CBC: %s is not found by account %s: %s", raw, account, exc.code)
            await _scanned(pool, code, account)
            continue
        await _scanned(pool, code, account)
        username = raw[1:].lower()
        if marked > 0:
            return Found(marked, BOT, raw, username)
        found = await _chat(pool, svc, [marked], username)
        return found or Found(marked, CHANNEL if marked < -CHANNEL_BASE else GROUP, raw, username)
    return None


async def _scanned(pool: Any, code: str, account: int) -> None:
    await pool.execute("UPDATE cbc.content_targets SET scanned = array_append(scanned, $2) "
                       "WHERE code = $1 AND NOT $2 = ANY(scanned)", code, account)


async def scan(pool: Any, svc: Any, code: str, raw: str) -> Found | None:
    """One look at an address: the base, then Telegram; found - it is applied and can be chosen."""
    await pool.execute("UPDATE cbc.content_targets SET checked_at = now() WHERE code = $1", code)
    found = await look_in_base(pool, svc, raw) or await look_in_telegram(pool, svc, code, raw)
    if found is not None and not await apply(pool, code, found):
        return None  # another look was first
    return found


async def scan_pending(pool: Any, svc: Any) -> None:
    """The addresses not found yet, the first look (10 s) gone: the base again every RECHECK_S, Telegram once per
    account."""
    rows = await pool.fetch(
        "SELECT code, raw FROM cbc.content_targets WHERE status = 'check' AND active AND "
        "created_at < now() - make_interval(secs => $1) AND (checked_at IS NULL OR "
        "checked_at < now() - make_interval(secs => $2)) ORDER BY created_at", FIRST_LOOK_S, RECHECK_S)
    for row in rows:
        try:
            await scan(pool, svc, row["code"], row["raw"])
        except Exception:
            log.exception("CBC: the address %s is not looked for", row["raw"])
