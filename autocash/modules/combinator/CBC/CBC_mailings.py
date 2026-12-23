"""CBC: the mailings of Content 4.0 (D-CBC-18) - found by a name or a number, stopped, started, deleted; the
morning list.

A mailing is a run of CBC (`how = 'content'`): its number is the number of the run, its name - `cbc.runs.name`. The
commands only ask (`mail_req`, `cancel_req`); the worker of CBC does it at its next tick (CBC_module._mail_request), so
a send on its way is never cut in two. Used by CBC (the group cbc) and by the bot (the dialog, through CBC_contract).
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from autocash.modules.combinator.CBC import CBC_digest, CBC_rule
from autocash.modules.combinator.CBC.CBC_text import ONCE, When, first_line, next_moment

SWITCH = "cbc4"  # the switch of the registry: on - the flow 4.0, off - 3.0
TIME_HELP, START, STOP, DEL = "cbc_time_help", "cbc_start", "cbc_stop", "cbc_del"
COMMANDS = (TIME_HELP, START, STOP, DEL)
AHEAD_S = 86400.0  # a send of a rule goes to the Outbox this long before its time
DIGEST_WINDOW = timedelta(hours=1)  # Autocash was down at 9:00: «Доброе утро» still goes within this time
NAME_MAX = 50
MAX_SENDS = 400  # the sends of one mailing counted for one day (not oftener than every 5 minutes: 288)
_COMMAND = re.compile(r"^\s*/(cbc_[a-z_]+)(?:@\w+)?(?:\s+(.*))?$", re.IGNORECASE | re.DOTALL)
_LIVE = "how = 'content' AND state IN ('queued', 'paused') AND cancel_req IS NULL"


def split(text: str) -> tuple[str, str] | None:
    """(the command, its argument) of /cbc_start and the others; None - another text."""
    m = _COMMAND.match(text or "")
    if m is None or m.group(1).lower() not in COMMANDS:
        return None
    return m.group(1).lower(), " ".join((m.group(2) or "").split())


def name_of(text: str) -> tuple[str | None, str]:
    """(the name, '') or (None, why not)."""
    name = " ".join((text or "").split())
    if not name:
        return None, "Название — текстом, одним сообщением"
    if len(name) > NAME_MAX:
        return None, f"Слишком длинное название: до {NAME_MAX} символов"
    if name.startswith("/"):
        return None, "Название не может начинаться с «/»"
    if re.fullmatch(r"[№#]?\s*\d+", name):
        return None, "Название не может быть числом: по числу рассылка ищется как по номеру"
    return name, ""


async def named(pool: Any, name: str) -> list[int]:
    """The mailings with this name (any case) not finished: their numbers."""
    rows = await pool.fetch(f"SELECT id, name FROM cbc.runs WHERE {_LIVE} AND name IS NOT NULL ORDER BY id")
    return [int(r["id"]) for r in rows if r["name"].casefold() == name.casefold()]


def is_paused(row: Any) -> bool:
    """Stopped, or will be at the next tick."""
    return row["mail_req"] == "stop" or (row["state"] == "paused" and row["mail_req"] != "start")


async def command(pool: Any, text: str, author: int) -> str:
    """The answer to /cbc_start | /cbc_stop | /cbc_del <name | number> and /cbc_time_help."""
    parts = split(text)
    if parts is None:
        return "Не понял команду"
    kind, ref = parts
    if kind == TIME_HELP:
        return CBC_rule.TIME_HELP
    if not ref:
        return f"Формат: /{kind} имя или номер рассылки"
    number = re.fullmatch(r"[№#]?\s*(\d{1,18})", ref)
    ids = [int(number.group(1))] if number is not None else await named(pool, ref.strip("«»\""))
    if len(ids) > 1:
        return f"Рассылок с таким названием несколько, укажите номер: {', '.join(f'№{n}' for n in ids)}"
    row = await pool.fetchrow(f"SELECT id, name, sched, state, mail_req FROM cbc.runs WHERE {_LIVE} AND id = $1",
                              ids[0]) if ids else None
    if row is None:
        return f"Рассылки «{ref}» нет"
    what = f"Рассылка №{row['id']}" + (f" «{row['name']}»" if row["name"] else "")
    if kind == DEL:
        await pool.execute(f"UPDATE cbc.runs SET cancel_req = $2 WHERE id = $1 AND {_LIVE}", row["id"], author)
        return f"{what} удалена ♻️"
    if row["sched"] == ONCE:
        return f"{what} — однократная, её можно только удалить: /{DEL} {row['id']}"
    stop = kind == STOP
    if is_paused(row) == stop:
        return f"{what} уже {'остановлена' if stop else 'работает'}"
    await pool.execute(f"UPDATE cbc.runs SET mail_req = $2 WHERE id = $1 AND {_LIVE}", row["id"],
                       "stop" if stop else "start")
    return f"{what} остановлена ⏸" if stop else f"{what} запущена ▶️"


# ---- the morning list -----------------------------------------------------------------------------------------------
def digest_due(now: datetime, at: str) -> bool:
    """`now` - local time: within an hour from `at`."""
    start = datetime.combine(now.date(), time(int(at[:2]), int(at[3:])), now.tzinfo)
    return start <= now < start + DIGEST_WINDOW


async def digest_text(pool: Any, now: datetime, tz: str) -> str | None:
    """The mailings with a send today (those already sent this morning too), by the first time; None - none."""
    zone = ZoneInfo(tz)
    day = now.astimezone(zone).date()
    begin = datetime.combine(day, time(), zone).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), time(), zone).astimezone(UTC)
    found: dict[int, tuple[str, list[datetime]]] = {}
    for r in await pool.fetch(
            "SELECT s.at, r.id, r.name, r.plain FROM cbc.sends s JOIN cbc.runs r ON r.id = s.run_id "
            "WHERE s.ok AND s.at >= $1 AND s.at < $2 AND r.kind = 'post' ORDER BY s.at", begin, end):
        found.setdefault(int(r["id"]), (_title(r), []))[1].append(r["at"])
    for r in await pool.fetch(
            "SELECT r.*, coalesce(r.clock, t.clock) AS clocks FROM cbc.runs r LEFT JOIN cbc.times t ON t.n = r.std "
            "WHERE r.kind = 'post' AND r.state = 'queued' AND r.cancel_req IS NULL "
            "AND r.mail_req IS DISTINCT FROM 'stop' AND NOT r.missing AND r.run_at < $1 ORDER BY r.run_at", end):
        when = When(r["sched"] or ONCE, day=r["sday"], on=r["son"], rule=json.loads(r["rule"]) if r["rule"] else None)
        at: datetime | None = r["run_at"]
        for _ in range(MAX_SENDS):
            if at is None or at >= end:
                break
            if at >= begin:
                found.setdefault(int(r["id"]), (_title(r), []))[1].append(at)
            nxt = next_moment(when, tuple(r["clocks"] or ()), at, tz)
            at = nxt.at if nxt is not None and not nxt.missing else None
    if not found:
        return None
    items = sorted(((n, title, sorted(set(ats))) for n, (title, ats) in found.items()), key=lambda x: (x[2][0], x[0]))
    return CBC_digest.digest(day, [(n, title, [f"{a.astimezone(zone):%H:%M}" for a in ats]) for n, title, ats in items])


def _title(row: Any) -> str:
    return str(row["name"] or f"«{first_line(row['plain'] or '')}»")
