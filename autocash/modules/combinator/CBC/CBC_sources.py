"""CBC: the addresses of Content added in the bot («Добавить источник», D-BOT-10, 2026-12-16).

An address is registered as it was typed (`cbc.content_targets`, status check, title «⚠️ …») and cannot be chosen for a
mailing until it is found. Looked for in this order, bots first, then channels, then groups (customer):

1. the base: the bots Role Manager knows (`rm_v_users`) and the pool's own; the chats of the pool (`sources` - the
   kind, `Services.chats()` - the title); no call to Telegram;
2. Telegram, a @username only: every active account of the pool reads it once (`Services.resolve`, the limiter of the
   account), quietly; the accounts that did are kept in `scanned`.

An address of the site (D-CBC-28) goes on by steps of its own (`advance`, the statuses of
`content_targets`): found - an account of the pool joins by an invite link (`invite` -> `join` -> `request`), the
rights are waited for (`rights`), a bot gets /start (`start`) - then `ok`. Every step is read back from the base and the
tasks of the Outbox, so a restart goes on from it. The names of all addresses are read anew once an hour
(`refresh_names`).

The first look of one of the bot is 10 seconds, in the dialog of the bot (`CBC_contract.add_source`); what is not found
is looked for by the periodic of CBC. The card of the address in cbcdb is edited when it is found (CBC_module
`_source_cards`).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any

import asyncpg

from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.telegram.api import ChatInfo, FloodWait, InviteInfo, TelegramError, invite_hash
from autocash.modules.combinator.CBC import CBC_publish as publish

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
        return self.name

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


def address(row: Any) -> str:
    """The address shown under the name: @username; a group and a channel without one - the id (D-CBC-28)."""
    if row.get("what") != GROUP and row.get("username"):
        return f"@{row['username']}"
    ref = str(row["chat_ref"] or "")
    return ref if ref.startswith("@") else str(row.get("tg_id") or ref)


def card_text(row: dict[str, Any]) -> str:
    """The card of an address in cbcdb: as typed while it is looked for, then what it is."""
    if row["status"] == "ok" and row["what"]:
        return f"✅ Источник: {row['title']}\nАдрес: {address(row)}\nТип: {row['what']}"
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
    numbers = candidates(int(raw)) if address_of(raw) and not raw.startswith("@") else []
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
    """The address is found: it can be chosen."""
    result = await pool.execute(
        "UPDATE cbc.content_targets SET status = 'ok', what = $2, tg_id = $3, title = $4, kind = $5, chat_ref = $6, "
        "link = $7, username = $8, checked_at = now() WHERE code = $1 AND status = 'check'",
        code, found.what, found.tg_id, found.title, found.kind, found.chat_ref, found.link, found.username)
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
        "SELECT code, raw FROM cbc.content_targets WHERE status = 'check' AND active AND NOT site AND "
        "created_at < now() - make_interval(secs => $1) AND (checked_at IS NULL OR "
        "checked_at < now() - make_interval(secs => $2)) ORDER BY created_at", FIRST_LOOK_S, RECHECK_S)
    for row in rows:
        try:
            await scan(pool, svc, row["code"], row["raw"])
        except Exception:
            log.exception("CBC: the address %s is not looked for", row["raw"])

# ---- an address of the site (D-CBC-28) -------------------------------------------------------------------------------
SWITCH = "cbcaddr"
LINK_RAW = "По ссылке"  # `raw` of an address known only by an invite link: the link itself is a secret
WORK = {"check": 5.0, "invite": 5.0, "join": 1.0, "request": 60.0, "rights": 10.0, "start": 1.0}  # looked at each, s
DAY_S = 86400.0  # the rights (the answer to a request) are waited for this long
NAMES_S, NAMES_AGAIN_S = 3600.0, 600.0  # the names are read anew; a read that failed is tried again
START_TRIES = 30  # /start of one account to one bot, with every «Повторить»
INFO_S = 15.0  # one read of Telegram
OWN_MODULE = "cbc"
_BY_NAME = re.compile(r"^(?:https?://)?(?:www\.)?(?:t|telegram)\.me/([A-Za-z][A-Za-z0-9_]{3,31})/?$", re.IGNORECASE)
_LINK_GONE = frozenset({"INVITE_HASH_EXPIRED", "INVITE_HASH_INVALID", "INVITE_HASH_EMPTY"})
_NO_SUCH = frozenset({"USERNAME_NOT_OCCUPIED", "USERNAME_INVALID", "USER_NOT_ADDRESS"})
WORDS = {
    **dict.fromkeys(_LINK_GONE, "Ссылка недействительна или истекла"),
    "CHANNELS_TOO_MUCH": "Аккаунт состоит в слишком многих каналах",
    "USERS_TOO_MUCH": "В чате нет места",
    "USER_BANNED_IN_CHANNEL": "Аккаунт заблокирован в этом чате",
    "USER_KICKED": "Аккаунт заблокирован в этом чате",
    "USERNAME_NOT_OCCUPIED": "Такого @username в Telegram нет",
    "USERNAME_INVALID": "Такого @username в Telegram нет",
    "USER_NOT_ADDRESS": "Это человек, а не бот, канал или группа",
}


class AddressError(ValueError):
    """An address can not be taken: the text is the answer."""


def parse_address(text: str) -> tuple[str, str]:
    """What was typed on the site: («address», «@name» or the digits of a TGID) or («link», an invite link)."""
    text = str(text or "").strip()
    code = invite_hash(text)
    if code is not None:
        return "link", f"https://t.me/+{code}"
    named = _BY_NAME.match(text)
    raw = address_of(f"@{named.group(1)}" if named is not None else text)
    if raw is None or len(raw) > 33:
        raise AddressError("Это не адрес: нужен @имя, t.me/имя, айди или пригласительная ссылка")
    return "address", raw


async def add(con: Any, author: int, text: str) -> str:
    """An address typed on the site: its code; one that is there already is not made twice."""
    kind, value = parse_address(text)
    if kind == "address":
        reg = await register(con, author, value)
        await con.execute("UPDATE cbc.content_targets SET site = true, next_at = NULL WHERE code = $1 "
                          "AND status = 'check' AND NOT site", reg.code)
        if not reg.exists:
            await con.execute("UPDATE cbc.content_targets SET title = $2 WHERE code = $1", reg.code, value)
        return reg.code
    code = await con.fetchval("SELECT code FROM cbc.content_targets WHERE active AND invite = $1 LIMIT 1", value)
    if code is not None:
        return str(code)
    async with con.transaction():
        await con.execute("SELECT pg_advisory_xact_lock(hashtext('cbc.content_targets'))")
        n = await con.fetchval("SELECT coalesce(max(substring(code from 4)::int), 0) + 1 "
                               "FROM cbc.content_targets WHERE code ~ '^src[0-9]+$'")
        await con.execute(
            "INSERT INTO cbc.content_targets (code, title, kind, chat_ref, sort, status, raw, author, site, invite) "
            "VALUES ($1, $2, 'channel', '', $3, 'check', $2, $4, true, $5)",
            f"src{n}", LINK_RAW, 100 + n, author, value)
    return f"src{n}"


async def set_invite(con: Any, code: str, text: str) -> None:
    """The link an account joins by, given for an address that waits for it."""
    kind, value = parse_address(text)
    if kind == "address" and not value.startswith("@"):
        raise AddressError("Нужна пригласительная ссылка: t.me/+… или t.me/имя канала")
    done = await con.fetchval(
        "UPDATE cbc.content_targets SET invite = $2, status = 'join', attempt = attempt + 1, step_at = now(), "
        "next_at = NULL, error = NULL WHERE code = $1 AND active AND site AND status = 'invite' RETURNING code",
        code, value)
    if done is None:
        raise AddressError("Ссылка уже не нужна: обновите страницу")


async def retry(con: Any, code: str) -> None:
    """«Повторить» after a failure: from the start; what is done already is found done."""
    done = await con.fetchval(
        "UPDATE cbc.content_targets SET status = CASE WHEN raw = $2 AND tg_id IS NULL AND invite IS NULL THEN 'invite' "
        "ELSE 'check' END, attempt = attempt + 1, step_at = now(), next_at = NULL, error = NULL, need = NULL "
        "WHERE code = $1 AND active AND site AND status = 'failed' RETURNING code", code, LINK_RAW)
    if done is None:
        raise AddressError("Повторять нечего: обновите страницу")


async def _to(pool: Any, row: dict[str, Any], status: str, **values: Any) -> bool:
    """The next status, unless the address was changed meanwhile (a new link, deleted)."""
    values = {"error": None, "need": None, **values}
    sets = ", ".join(f"{name} = ${i}" for i, name in enumerate(values, start=5))
    done = await pool.fetchval(
        f"UPDATE cbc.content_targets SET status = $2, step_at = now(), next_at = NULL, checked_at = now(), {sets} "
        "WHERE code = $1 AND status = $3 AND attempt = $4 RETURNING code",
        row["code"], status, row["status"], row["attempt"], *values.values())
    if done is not None:
        log.info("CBC: the address %s: %s -> %s", row["code"], row["status"], status)
    return done is not None


async def _failed(pool: Any, row: dict[str, Any], why: str, **values: Any) -> bool:
    return await _to(pool, row, "failed", error=why, **values)


def _words(code: str | None) -> str:
    return WORDS.get(code or "", f"Telegram отказал: {code}")


async def _kinds(pool: Any) -> dict[int, str]:
    """Every account of the pool that is not lost, paused ones too: account -> kind."""
    return {int(r["account_id"]): r["kind"] for r in await pool.fetch(
        "SELECT account_id, kind FROM accounts WHERE state NOT IN ('lost', 'removed')")}


async def _inside(pool: Any, svc: Any, chat: int) -> list[int]:
    """The user accounts of the pool in the chat."""
    kinds = await _kinds(pool)
    return [a for a in svc.chats().get(chat, ([], None))[0] if kinds.get(a) == "user"]


def _users(svc: Any) -> list[int]:
    return sorted(a for a, kind in svc.accounts().items() if kind == "user")


async def _info(svc: Any, accounts: list[int], ref: int | str) -> ChatInfo | None:
    """What the address is, by the first account that can tell; None - to be asked again (FloodWait, no accounts).
    AddressError - there is no such one."""
    refused, waits = None, not accounts
    for account in accounts:
        try:
            info: ChatInfo = await asyncio.wait_for(svc.chat_info(account, ref), INFO_S)
            return info
        except (FloodWait, TimeoutError, OSError):
            waits = True
        except TelegramError as exc:
            if exc.code in _NO_SUCH:
                raise AddressError(_words(exc.code)) from exc
            refused = exc.code
    if waits or refused is None:
        return None
    raise AddressError(_words(refused))


async def _invite_info(svc: Any, account: int, link: str) -> InviteInfo | None:
    """Where the link leads; None - asked again later. TelegramError - the link is no good."""
    try:
        info: InviteInfo = await asyncio.wait_for(svc.check_invite(account, link), INFO_S)
        return info
    except (FloodWait, TimeoutError, OSError):
        return None


def _expected(row: dict[str, Any]) -> list[int] | None:
    """The ids the address may have; None - not known (@username not read yet, only a link)."""
    if row["tg_id"] is not None:
        return [int(row["tg_id"])]
    raw = row["raw"] or ""
    return candidates(int(raw)) if raw and address_of(raw) and not raw.startswith("@") else None


async def _known(pool: Any, row: dict[str, Any], info: ChatInfo, told: bool = True) -> bool:
    """What the address is: kept (`told` - by Telegram, not from the base, where a name may be old).
    False - there is such an address already: this one failed."""
    twin = await pool.fetchrow(
        "SELECT title FROM cbc.content_targets WHERE active AND code <> $1 AND (tg_id = $2 OR chat_ref = $3 "
        "OR lower(chat_ref) = $4) LIMIT 1", row["code"], info.id, str(info.id), f"@{info.username or ''}".lower())
    if twin is not None:
        await _failed(pool, row, f"Такой адрес уже есть: «{twin['title']}»", invite=None)
        return False
    found = Found(info.id, info.what, info.title or info.username or str(info.id), info.username)
    row.update(tg_id=info.id, what=info.what, title=found.name, username=info.username)
    return bool(await pool.fetchval(
        "UPDATE cbc.content_targets SET tg_id = $2, what = $3, title = $4, username = $5, kind = $6, chat_ref = $7, "
        "link = $8, named_at = CASE WHEN $11 THEN now() END "
        "WHERE code = $1 AND status = $9 AND attempt = $10 RETURNING true",
        row["code"], info.id, info.what, found.name, info.username, found.kind, found.chat_ref, found.link,
        row["status"], row["attempt"], told))


async def _entered(pool: Any, svc: Any, row: dict[str, Any], account: int, chat: int) -> bool:
    """The account is in the chat: is it the one that was named, and what are its rights there."""
    wanted = _expected(row)
    info = await _info(svc, [account], chat)
    if info is None:
        return False
    if wanted is not None and chat not in wanted:
        return await _failed(pool, row, f"Ссылка привела в другой чат: «{info.title}» ({chat}). Аккаунт в него вошёл, "
                                        "выйдите из него сами", invite=None)
    return await _known(pool, row, info) and await _to(pool, row, "rights", joiner=account)


async def _step_check(pool: Any, svc: Any, row: dict[str, Any]) -> bool:
    raw, users, told = row["raw"], _users(svc), True
    if raw == LINK_RAW and row["tg_id"] is None:
        if row["invite"] is None:
            return await _to(pool, row, "invite")
        for account in users:  # one of them may be there already: then nobody joins
            try:
                there = await _invite_info(svc, account, row["invite"])
            except TelegramError as exc:
                if exc.code in _LINK_GONE:
                    return await _failed(pool, row, _words(exc.code), invite=None)
                continue
            if there is None:
                return False
            if there.member and there.id is not None:
                return await _entered(pool, svc, row, account, there.id)
        return bool(users) and await _to(pool, row, "join")
    if raw.startswith("@"):
        info = await _info(svc, users, raw)
        if info is None:
            return False
    else:
        found = await look_in_base(pool, svc, raw) if row["tg_id"] is None else None
        chat = row["tg_id"] or (found.tg_id if found is not None else None)
        if chat is None:  # not in the pool: a link tells more
            return await _to(pool, row, "join" if row["invite"] else "invite")
        inside = [a for a in await _inside(pool, svc, chat) if a in users]
        asked: int | str = f"@{found.username}" if found is not None and found.username else int(chat)
        info = None
        try:
            info = await _info(svc, users if isinstance(asked, str) else inside, asked)
        except AddressError as exc:
            log.info("CBC: the address %s is not read: %s", row["code"], exc)
        if info is None and found is None:
            return await _to(pool, row, "join" if row["invite"] else "invite") if not inside else False
        if info is None and found is not None:  # as the base knows it
            info, told = ChatInfo(found.tg_id, found.name, found.username, found.what), False
    assert info is not None
    if not await _known(pool, row, info, told):
        return False
    if info.what == BOT:
        return await _to(pool, row, "start")
    if await _inside(pool, svc, info.id):
        return await _to(pool, row, "rights")
    return await _to(pool, row, "join" if row["invite"] else "invite")


async def _step_invite(pool: Any, svc: Any, row: dict[str, Any]) -> bool:
    """A link is waited for; an account may be let in by hand meanwhile."""
    for chat in _expected(row) or []:
        there = await _inside(pool, svc, chat) if chat < 0 else []
        if there:
            return await _entered(pool, svc, row, there[0], chat)
    return False


async def _joiners(pool: Any, svc: Any) -> list[int]:
    """Who may join: active, «Outbox» on; first the one that is in most of the other channels of Content."""
    chats = svc.chats()
    others = [int(r["chat_ref"]) for r in await pool.fetch(
        "SELECT chat_ref FROM cbc.content_targets WHERE active AND status = 'ok' AND chat_ref ~ '^-[0-9]+$'")]
    able = [a for a in _users(svc) if svc.write_wait(a, 0) is not None]
    return sorted(able, key=lambda a: (-sum(a in chats.get(c, ([], None))[0] for c in others), a))


def _own(row: dict[str, Any]) -> str:
    return f"{row['code']}:{int(row['created_at'].timestamp())}"


async def _step_join(pool: Any, svc: Any, row: dict[str, Any]) -> bool:
    ref = row["invite"]
    if ref is None:
        return await _to(pool, row, "invite")
    if row["tg_id"] is not None and await _inside(pool, svc, int(row["tg_id"])):
        return await _to(pool, row, "rights")
    keys = {f"cbc:join:{_own(row)}:{row['attempt']}:{a}": a for a in await _kinds(pool)}
    tasks = await pool.fetch("SELECT dedup_key, status, reason_code, finished_at, result_chat_id FROM outbound_tasks "
                             "WHERE dedup_key = ANY($1::text[]) ORDER BY id", list(keys))
    code = None
    if tasks:
        last, account = tasks[-1], keys[tasks[-1]["dedup_key"]]
        if last["finished_at"] is None:
            return False
        if last["status"] == "delivered":
            return await _entered(pool, svc, row, account, int(last["result_chat_id"]))
        code = last["reason_code"]
        if code == "INVITE_REQUEST_SENT":
            return await _to(pool, row, "request", joiner=account)
        if code in _LINK_GONE or code in _NO_SUCH:
            return await _failed(pool, row, _words(code), invite=None)
    tried = {keys[t["dedup_key"]] for t in tasks}
    left = [a for a in await _joiners(pool, svc) if a not in tried]
    if not left:
        if tried:
            return await _failed(pool, row, _words(code))
        await pool.execute("UPDATE cbc.content_targets SET error = $2 WHERE code = $1 AND status = 'join'",
                           row["code"], "Сейчас войти некому: аккаунты на паузе или у них выключен Outbox")
        return False
    joiner = left[0]
    foreign = None
    if invite_hash(ref):
        try:
            there = await _invite_info(svc, joiner, ref)
        except TelegramError as exc:
            return await _failed(pool, row, _words(exc.code), invite=None if exc.code in _LINK_GONE else ref)
        if there is None:
            return False
        wanted = _expected(row)
        if there.id is not None and wanted is not None:
            foreign = there.title if there.id not in wanted else None
        elif row["named_at"] is not None and (there.title, there.what) != (row["title"], row["what"]):
            # Telegram does not name the id of a chat to those outside: its name tells, as it is at this moment
            seen = await _info(svc, [joiner], f"@{row['username']}") if row["username"] else None
            if seen is None or (there.title, there.what) != (seen.title, seen.what):
                foreign = there.title
        if foreign is None and there.member and there.id is not None:
            return await _entered(pool, svc, row, joiner, there.id)
        if foreign is None and row["named_at"] is None:
            await pool.execute("UPDATE cbc.content_targets SET title = $2, what = $3 WHERE code = $1 "
                               "AND named_at IS NULL", row["code"], there.title or row["title"], there.what)
    else:
        try:
            info = await _info(svc, [joiner], ref)
        except AddressError as exc:
            return await _to(pool, row, "invite", error=str(exc), invite=None)
        if info is None:
            return False
        wanted = _expected(row)
        if info.what == BOT or (wanted is not None and info.id not in wanted):
            foreign = info.title
    if foreign is not None:
        return await _to(pool, row, "invite", invite=None,
                         error=f"Эта ссылка ведёт в другой чат: «{foreign}». Пришлите ссылку на нужный")
    await svc.outbox(OutboundDraft(
        chat_id=joiner, text=ref, rule="cbc.address.join", kind="notify", action="join", via_account=joiner,
        sender="user", priority=2, dedup_key=f"cbc:join:{_own(row)}:{row['attempt']}:{joiner}"), OWN_MODULE)
    return False


def _late(row: dict[str, Any]) -> bool:
    return bool(time.time() - row["step_at"].timestamp() > DAY_S)


async def _step_request(pool: Any, svc: Any, row: dict[str, Any]) -> bool:
    joiner, ref = int(row["joiner"]), row["invite"]
    if joiner in svc.accounts():
        if ref and invite_hash(ref):
            try:
                there = await _invite_info(svc, joiner, ref)
            except TelegramError as exc:  # the link may be used up by now: the id, if known, is asked below
                log.info("CBC: the address %s, the request: %s", row["code"], exc.code)
                there = None
            if there is not None and there.member and there.id is not None:
                return await _entered(pool, svc, row, joiner, there.id)
        if row["tg_id"] is not None and await publish.rights(svc, joiner, int(row["tg_id"]), fresh=True):
            return await _to(pool, row, "rights")
    if _late(row):
        return await _failed(pool, row, "Заявку не приняли за сутки")
    return False


async def _label(pool: Any, svc: Any, account: int) -> dict[str, Any]:
    name = await pool.fetchval("SELECT name FROM accounts WHERE account_id = $1", account)
    username = svc.usernames().get(account)
    return {"name": name or str(account), "username": f"@{username}" if username else ""}


async def _step_rights(pool: Any, svc: Any, row: dict[str, Any]) -> bool:
    """The rights are read anew every 10 s: what is missing is shown; enough - the address is ready."""
    chat, group = int(row["tg_id"]), row["what"] == GROUP
    there = svc.chats().get(chat, ([], None))[0]
    # those the membership map does not have there yet: a bot just added, an account just let in
    asked = [a for a, kind in svc.accounts().items() if a not in there and (
        a == row["joiner"] or (kind == "bot" and not group))]
    await asyncio.gather(*(publish.rights(svc, a, chat, fresh=True) for a in asked))
    users = await _inside(pool, svc, chat)
    if not users:
        return await _to(pool, row, "invite", invite=None, error="Аккаунта в чате больше нет")
    need: list[dict[str, Any]] = []
    first = [row["joiner"]] if row["joiner"] in users else users
    if group:
        if not await publish.writers(svc, chat, fresh=True):
            need = [{**await _label(pool, svc, a), "kind": "user", "right": "Отправка сообщений"} for a in first]
    else:
        who = await publish.admins(svc, chat, fresh=True)
        bots = sorted(a for a, kind in svc.accounts().items() if kind == "bot")
        if not who.posters:
            need += [{**await _label(pool, svc, a), "kind": "bot", "right": "Публикация сообщений"} for a in bots]
        if not who.editors:
            need += [{**await _label(pool, svc, a), "kind": "user", "right": "Редактирование сообщений"} for a in first]
        if not who.posters and not bots:
            need.append({"name": "Бот пула", "username": "", "kind": "bot", "right": "сейчас не подключён"})
    if not need:
        return await _to(pool, row, "ok", invite=None)
    if _late(row):
        return await _failed(pool, row, "За сутки права не выдали")
    await pool.execute("UPDATE cbc.content_targets SET need = $2::jsonb WHERE code = $1 AND status = 'rights'",
                       row["code"], json.dumps(need, ensure_ascii=False))
    return False


async def _step_start(pool: Any, svc: Any, row: dict[str, Any]) -> bool:
    """/start to the bot from every active user account: any of them may send a mailing. The key is of the bot and the
    account: one that did it never does it again, even for the address made anew."""
    bot, waits, done = int(row["tg_id"]), False, False
    users = [a for a in _users(svc) if svc.write_wait(a, 0) is not None]
    keys = {f"cbc:start:{bot}:{a}{mark}": a for a in await _kinds(pool)
            for mark in ("", *(f":r{n}" for n in range(1, START_TRIES)))}
    tasks: dict[int, list[Any]] = {}
    for task in await pool.fetch("SELECT dedup_key, status, reason_code, finished_at, created_at FROM outbound_tasks "
                                 "WHERE dedup_key = ANY($1::text[]) ORDER BY id", list(keys)):
        tasks.setdefault(keys[task["dedup_key"]], []).append(task)
        done = done or task["status"] == "delivered"
        waits = waits or task["finished_at"] is None
    code = None
    for account in users:
        own = tasks.get(account, [])
        if any(t["status"] == "delivered" or t["finished_at"] is None for t in own) or len(own) >= START_TRIES:
            continue
        if any(t["created_at"] >= row["step_at"] for t in own):  # refused in this very try
            code = own[-1]["reason_code"]
            continue
        if row["username"]:
            try:  # it gives the account the access to the bot
                await asyncio.wait_for(svc.resolve(account, f"@{row['username']}"), INFO_S)
            except (FloodWait, TimeoutError, OSError):
                waits = True
                continue
            except TelegramError as exc:
                code = exc.code
                continue
        await svc.outbox(OutboundDraft(
            chat_id=bot, text="/start", rule="cbc.address.start", kind="notify", via_account=account, sender="user",
            priority=2, dedup_key=f"cbc:start:{bot}:{account}{f':r{len(own)}' if own else ''}"), OWN_MODULE)
        waits = True
    if done:
        return await _to(pool, row, "ok")
    if waits or not users:
        return False
    return await _failed(pool, row, f"Бот не принял /start: {code}" if code else "Бот не принял /start")


_STEPS = {"check": _step_check, "invite": _step_invite, "join": _step_join, "request": _step_request,
          "rights": _step_rights, "start": _step_start}


async def advance(pool: Any, svc: Any, code: str) -> None:
    """An address of the site goes on as far as it can now."""
    for _ in range(8):
        found = await pool.fetchrow("SELECT * FROM cbc.content_targets WHERE code = $1 AND active AND site "
                                    "AND status = ANY($2::text[])", code, list(WORK))
        if found is None:
            return
        row = dict(found)
        try:
            moved = await _STEPS[row["status"]](pool, svc, row)
        except AddressError as exc:
            moved = await _failed(pool, row, str(exc))
        if not moved:
            await pool.execute(
                "UPDATE cbc.content_targets SET next_at = now() + make_interval(secs => $4) WHERE code = $1 "
                "AND status = $2 AND attempt = $3", code, row["status"], row["attempt"], WORK[row["status"]])
            return


async def work(pool: Any, svc: Any) -> None:
    """The addresses of the site that are due."""
    for row in await pool.fetch("SELECT code FROM cbc.content_targets WHERE active AND site "
                                "AND status = ANY($1::text[]) AND (next_at IS NULL OR next_at <= now()) "
                                "ORDER BY created_at", list(WORK)):
        try:
            await advance(pool, svc, row["code"])
        except Exception:
            log.exception("CBC: the address %s does not go on", row["code"])
            await pool.execute("UPDATE cbc.content_targets SET next_at = now() + interval '10 seconds' WHERE code = $1",
                               row["code"])


async def refresh_names(pool: Any, svc: Any) -> None:
    """The name, the @username and the kind of the addresses in use, as Telegram has them now: once an hour, at once for
    a new one. What the mailings refer to (`code`, `kind`, `chat_ref`) never changes here."""
    if svc.chat_info is None:
        return
    for row in await pool.fetch("SELECT * FROM cbc.content_targets WHERE active AND status = 'ok' "
                                "AND (next_at IS NULL OR next_at <= now()) ORDER BY next_at NULLS FIRST LIMIT 5"):
        ref: int | str = row["chat_ref"] if row["chat_ref"].startswith("@") else int(row["chat_ref"])
        kinds = svc.accounts()
        able = sorted(kinds, key=lambda a: (kinds[a] != "user", a))
        if isinstance(ref, int) and ref < 0:
            there = svc.chats().get(ref, ([], None))[0]
            able = [a for a in able if a in there]
        else:
            able = [a for a in able if kinds[a] == "user"]
        info = None
        try:
            info = await _info(svc, able, ref)
        except AddressError as exc:
            log.info("CBC: the name of the address %s is not read: %s", row["code"], exc)
        if info is None or (info.what == BOT) != (row["kind"] == "bot"):
            await pool.execute("UPDATE cbc.content_targets SET next_at = now() + make_interval(secs => $2) "
                               "WHERE code = $1 AND status = 'ok'", row["code"], NAMES_AGAIN_S)
            continue
        await pool.execute(
            "UPDATE cbc.content_targets SET title = coalesce(nullif($2, ''), title), username = $3, what = $4, "
            "tg_id = $5, link = $6, named_at = now(), next_at = now() + make_interval(secs => $7) "
            "WHERE code = $1 AND status = 'ok'", row["code"], info.title, info.username, info.what, info.id,
            f"https://t.me/{info.username}" if info.username else None, NAMES_S)
