"""IX: the cards u / p / g (IX_readme.md, D-IX-1..3). Reads only: rm_*, players_*, orders_*, ts_*, outbound_tasks.

Every function takes the pool (or a connection) and returns plain text with Telegram entities (links of tickets).
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, cast

from autocash.core.directory import MANAGERS, USER_VIP

Entities = list[dict[str, Any]]
TEXT_URL = "MessageEntityTextUrl"
SHOWN_TICKETS = 3  # «Тикетов: a, b, c и ещё N»
SHOWN_IDS = 20  # MelIDs / TGIDs of a player: the rest is «и ещё N»
STAFF_SHOWN = frozenset({"support"}) | MANAGERS  # «Staff»: the personnel above a cashier


def units(text: str) -> int:
    """The length in UTF-16 units: Telegram counts offsets of entities in them."""
    return len(text.encode("utf-16-le")) // 2


def bare(chat_id: int) -> int:
    """-1003845234572634 -> 3845234572634 (RM_ids, D-RM-3)."""
    s = str(abs(chat_id))
    return int(s[3:]) if chat_id < 0 and s.startswith("100") and len(s) > 12 else int(s)


def link(chat_id: int, msg_id: int) -> str:
    return f"https://t.me/c/{bare(chat_id)}/{msg_id}"


def more(items: list[str], shown: int) -> str:
    head = ", ".join(items[:shown])
    return head + (f" и ещё {len(items) - shown}" if len(items) > shown else "")


@dataclass(slots=True)
class Card:
    """Lines of text; a line may carry entities (offsets inside the line)."""

    lines: list[tuple[str, Entities]] = field(default_factory=list)

    def add(self, line: str, entities: Entities | None = None) -> None:
        self.lines.append((line, entities or []))

    def render(self) -> tuple[str, Entities]:
        text, out = "", cast(Entities, [])
        for i, (line, ents) in enumerate(self.lines):
            if i:
                text += "\n"
            base = units(text)
            out.extend({**e, "offset": e["offset"] + base} for e in ents)
            text += line
        return text, out


# ---- reads ----------------------------------------------------------------------------------------------------------
async def _exists(pool: Any, sql: str, *args: Any) -> bool:
    return bool(await pool.fetchval(sql, *args))


async def mel_known(pool: Any, mel: str) -> bool:
    return (await _exists(pool, "SELECT EXISTS (SELECT 1 FROM players_v_links WHERE mel_id = $1)", mel)
            or await _exists(pool, "SELECT EXISTS (SELECT 1 FROM orders_v_deposits WHERE mel_id = $1)", mel))


async def tg_known(pool: Any, tg: int) -> bool:
    return (await _exists(pool, "SELECT EXISTS (SELECT 1 FROM rm_v_users WHERE tg_id = $1)", tg)
            or await _exists(pool, "SELECT EXISTS (SELECT 1 FROM players_v_links WHERE tg_id = $1)", tg))


async def player_known(pool: Any, pid: int) -> int | None:
    """The current PlayerID of a number (an old one joined into another points at it); None: no such player."""
    row = await pool.fetchrow("SELECT player_id, merged_into FROM players_v_players WHERE player_id = $1", pid)
    if row is None:
        return None
    return int(row["merged_into"]) if row["merged_into"] is not None else int(row["player_id"])


async def player_of(pool: Any, kind: str, value: str | int) -> int | None:
    pid = await pool.fetchval("SELECT player_id FROM players_v_nodes WHERE kind = $1 AND value = $2", kind, str(value))
    return None if pid is None else int(pid)


async def idents(pool: Any, pid: int) -> tuple[list[str], list[int]]:
    rows = await pool.fetch("SELECT kind, value FROM players_v_nodes WHERE player_id = $1", pid)
    mels = sorted(r["value"] for r in rows if r["kind"] == "mel")
    tgs = sorted(int(r["value"]) for r in rows if r["kind"] == "tg")
    return mels, tgs


async def deposits_by_mel(pool: Any, mels: list[str]) -> dict[str, int]:
    rows = await pool.fetch("SELECT mel_id, count(*) AS n FROM orders_v_deposits WHERE mel_id = ANY($1::text[]) "
                            "AND status = 'success' GROUP BY mel_id", mels)
    return {r["mel_id"]: int(r["n"]) for r in rows}


async def deposits_by_tg(pool: Any, tgs: list[int]) -> dict[int, int]:
    rows = await pool.fetch("SELECT tg_id, count(*) AS n FROM orders_v_deposits WHERE tg_id = ANY($1::bigint[]) "
                            "AND status = 'success' GROUP BY tg_id", tgs)
    return {int(r["tg_id"]): int(r["n"]) for r in rows}


async def withdrawals(pool: Any, mel: str) -> int:
    return int(await pool.fetchval(
        "SELECT count(*) FROM orders_v_withdrawals WHERE mel_id = $1 AND result = 'success'", mel))


async def tickets(pool: Any, mels: list[str], tgs: list[int]) -> list[tuple[str, str | None]]:
    """(TicketID, link to its post in the group ts or None), newest first. For now only tickets of withdrawals
    (ts_tickets, D-TS-8); the post is the last delivered send/edit of Autosup (AS_check.publish)."""
    rows = await pool.fetch(
        "SELECT t.code, t.post_chat, (SELECT o.delivered_msg_id FROM outbound_tasks o "
        "  WHERE (o.dedup_key = 'autosup:wwticket:' || t.id || ':post' "
        "      OR o.dedup_key LIKE 'autosup:wwticket:' || t.id || ':post:edit:%') "
        "    AND o.status = 'delivered' AND o.delivered_msg_id IS NOT NULL "
        "  ORDER BY o.finished_at DESC, o.id DESC LIMIT 1) AS msg "
        "FROM ts_v_tickets t WHERE t.mel_id = ANY($1::text[]) OR t.tg_id = ANY($2::bigint[]) "
        "ORDER BY t.created_at DESC, t.id DESC", mels, tgs)
    return [(str(r["code"]), link(int(r["post_chat"]), int(r["msg"]))
             if r["post_chat"] is not None and r["msg"] is not None else None) for r in rows]


async def users(pool: Any, tgs: Iterable[int]) -> dict[int, Any]:
    """tg -> {role, scamer, username}; the username from rm_v_users, else the last one seen (players_v_names)."""
    rows = await pool.fetch(
        "SELECT x.tg AS tg_id, u.role, coalesce(u.scamer, false) AS scamer, coalesce(nullif(u.username, ''), "
        "  (SELECT n.username FROM players_v_names n WHERE n.tg_id = x.tg AND n.username <> '' "
        "   ORDER BY n.seen_at DESC LIMIT 1)) AS username "
        "FROM unnest($1::bigint[]) x(tg) LEFT JOIN rm_v_users u ON u.tg_id = x.tg", list(tgs))
    return {int(r["tg_id"]): r for r in rows}


async def kassas(pool: Any, tgs: Iterable[int]) -> list[str]:
    rows = await pool.fetch(
        "SELECT DISTINCT coalesce(c.kassa, k.title, c.chat_id::text) AS kassa FROM orders_v_kassa_cashiers c "
        "LEFT JOIN orders_v_kassas k ON k.chat_id = c.chat_id WHERE c.tg_id = ANY($1::bigint[]) ORDER BY 1",
        list(tgs))
    return [str(r["kassa"]) for r in rows]


def at(name: str | None, tg: int) -> str:
    return f"@{name.lstrip('@')} {tg}" if name else str(tg)


def tickets_line(found: list[tuple[str, str | None]]) -> tuple[str, Entities]:
    head, ents = "Тикетов: ", []
    text = head
    for i, (code, url) in enumerate(found[:SHOWN_TICKETS]):
        if i:
            text += ", "
        if url:
            ents.append({"_": TEXT_URL, "offset": units(text), "length": units(code), "url": url})
        text += code
    if len(found) > SHOWN_TICKETS:
        text += f" и ещё {len(found) - SHOWN_TICKETS}"
    return text, ents


async def casher_line(pool: Any, tgs: Iterable[int], roles: dict[int, Any]) -> str | None:
    cash = [tg for tg in tgs if roles.get(tg) is not None and roles[tg]["role"] in ("casher", "casher_polygon")]
    if not cash:
        return None
    names = await kassas(pool, cash)
    return "Casher " + (", ".join(names) if names else "(касса не известна)")


# ---- u: a user (MelID first, then TGID) -----------------------------------------------------------------------------
async def user_card(pool: Any, arg: str) -> tuple[str, Entities]:
    arg = arg.strip()
    mel: str | None = None
    tg: int | None = None
    if await mel_known(pool, arg):
        mel = arg
        tg = await pool.fetchval(
            "SELECT l.tg_id FROM players_v_links l WHERE l.mel_id = $1 ORDER BY (l.state = 'active') DESC, "
            "(SELECT count(*) FROM orders_v_deposits d WHERE d.tg_id = l.tg_id AND d.mel_id = $1 "
            "AND d.status = 'success') DESC, l.last_seen DESC LIMIT 1", mel)
        if tg is None:
            tg = await pool.fetchval("SELECT tg_id FROM orders_v_deposits WHERE mel_id = $1 AND tg_id IS NOT NULL "
                                     "ORDER BY created_at DESC NULLS LAST LIMIT 1", mel)
    elif arg.isdigit() and await tg_known(pool, int(arg)):
        tg = int(arg)
        mels = [r["mel_id"] for r in await pool.fetch(
            "SELECT mel_id FROM players_v_links WHERE tg_id = $1 ORDER BY (state = 'active') DESC, last_seen DESC", tg)]
        if mels:
            counts = await deposits_by_mel(pool, mels)
            mel = max(mels, key=lambda m: counts.get(m, 0))  # the main account: the most deposits
    else:
        return f"Не найдено: {arg} — нет ни MelID, ни TGID.", []
    card = Card()
    card.add(mel or "MelID не известен")
    roles = await users(pool, [tg]) if tg is not None else {}
    if tg is not None:
        card.add(at(roles[tg]["username"], tg))
    if mel is not None:
        dep = (await deposits_by_mel(pool, [mel])).get(mel, 0)
        if dep:
            card.add(f"Успешных депозитов: {dep}")
        ww = await withdrawals(pool, mel)
        if ww:
            card.add(f"Успешных выводов: {ww}")
    found = await tickets(pool, [mel] if mel else [], [tg] if tg is not None else [])
    if found:
        card.add(*tickets_line(found))
    if tg is not None:
        cash = await casher_line(pool, [tg], roles)
        if cash:
            card.add(cash)
        role = roles[tg]["role"]
        if role in STAFF_SHOWN:
            card.add("Staff")
        if role == USER_VIP:
            card.add("VIP")
        if roles[tg]["scamer"]:
            card.add("SCAMER!")
    pid = await player_of(pool, "mel", mel) if mel else None
    if pid is None and tg is not None:
        pid = await player_of(pool, "tg", tg)
    if pid is not None and len((await idents(pool, pid))[0]) > 1:
        card.add(f"Мультиаккаунт: {pid}")
    return card.render()


# ---- p: a player (PlayerID, MelID, TGID - looked up at once, taken in this order) ------------------------------------
async def find_player(pool: Any, arg: str) -> int | None:
    arg = arg.strip().lstrip("#")
    by_pid = player_known(pool, int(arg)) if arg.isdigit() else asyncio.sleep(0, None)
    by_mel = player_of(pool, "mel", arg)
    by_tg = player_of(pool, "tg", int(arg)) if arg.isdigit() else asyncio.sleep(0, None)
    found = await asyncio.gather(by_pid, by_mel, by_tg)
    return next((int(p) for p in found if p is not None), None)


async def player_card(pool: Any, arg: str) -> tuple[str, Entities]:
    pid = await find_player(pool, arg)
    if pid is None:
        return f"Не найдено: {arg.strip()} — нет ни PlayerID, ни MelID, ни TGID.", []
    mels, tgs = await idents(pool, pid)
    card = Card()
    card.add(f"PlayerID {pid}")
    if mels:
        counts = await deposits_by_mel(pool, mels)
        order = sorted(mels, key=lambda m: (-counts.get(m, 0), m))
        card.add(f"Основа: {order[0]}")
        if len(order) > 1:
            card.add(f"Использует так же: {more(order[1:], SHOWN_IDS)}")
    # The cashiers behind the MelIDs of the player: their links are staff, so they are not in players_nodes.
    staff_tgs = [int(r["tg_id"]) for r in await pool.fetch(
        "SELECT DISTINCT tg_id FROM players_v_links WHERE mel_id = ANY($1::text[]) AND state = 'staff'", mels)]
    roles = await users(pool, set(tgs) | set(staff_tgs))
    if tgs:
        per_tg = await deposits_by_tg(pool, tgs)
        order_tg = sorted(tgs, key=lambda t: (-per_tg.get(t, 0), t))
        name = roles[order_tg[0]]["username"]
        card.add(f"Известен под: {'@' + name.lstrip('@') + ' ' if name else ''}({order_tg[0]})")
        rest = [f"{'@' + roles[t]['username'].lstrip('@') + ' ' if roles[t]['username'] else ''}({t})"
                for t in order_tg[1:]]
        if rest:
            card.add(f"Так же известен: {more(rest, SHOWN_IDS)}")
    if any(roles[t]["role"] == USER_VIP for t in tgs):
        card.add("VIP")
    if any(roles[t]["scamer"] for t in tgs):
        card.add("SCAMER!")
    cash = await casher_line(pool, set(tgs) | set(staff_tgs), roles)
    if cash:
        card.add(cash)
    return card.render()


# ---- g: a group ------------------------------------------------------------------------------------------------------
async def group_card(pool: Any, arg: str, titles: dict[int, str | None]) -> tuple[str, Entities]:
    """`titles`: marked chat id -> the title the pool sees (Services.chats)."""
    raw = arg.strip()
    if not raw.lstrip("-").isdigit():
        return f"Не найдено: {raw} — ID группы — число.", []
    group = bare(int(raw)) if raw.startswith("-") else bare(-int(raw)) if raw.startswith("100") else int(raw)
    marked = [-group, int(f"-100{group}")]
    row = await pool.fetchrow("SELECT title, role FROM rm_v_groups WHERE group_tg_id = $1", group)
    kassa = await pool.fetchrow(
        "SELECT coalesce(kassa, title) AS kassa, title FROM orders_v_kassas WHERE chat_id = ANY($1::bigint[]) "
        "ORDER BY chat_id LIMIT 1", marked)
    title = next((titles[c] for c in marked if titles.get(c)), None)
    title = title or (row["title"] if row is not None else None) or (kassa["title"] if kassa is not None else None)
    if row is None and kassa is None and title is None:
        return f"Не найдено: группы {group} нет.", []
    card = Card()
    card.add(title or "(название не известно)")
    card.add(str(group))
    card.add(f"Role {row['role'] if row is not None else 'other'}")
    if kassa is not None and kassa["kassa"]:
        card.add(f"Cassa {kassa['kassa']}")
    return card.render()
