"""CK: pure functions - the request, the card, the board slots, the board and the report (CK_readme.md, D-CK-1..5)."""

from __future__ import annotations

import re
import statistics
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

Entities = list[dict[str, Any]]
TEXT_URL = "MessageEntityTextUrl"
REQUEST_HEAD = "[ДЕПОЗИТ"  # every deposit header of the platform: ТРЕУГОЛЬНИК, ПРЕДУСТАНОВЛЕННАЯ СУММА, [ДЕПОЗИТ] (чек)
_OK = re.compile(r"^Успешных депозитов:\s*\S*?\s*(\d+)", re.M)
PLUS = "+"


def units(text: str) -> int:
    """Length in UTF-16 code units: Telegram counts entity offsets so."""
    return len(text.encode("utf-16-le")) // 2


def is_request(text: str) -> bool:
    return text.lstrip().startswith(REQUEST_HEAD)


def deposits_ok(text: str) -> int | None:
    """«Успешных депозитов: 🟢 3 (всего: 4)» -> 3."""
    m = _OK.search(text)
    return int(m.group(1)) if m else None


def money(amount: Any) -> str:
    """2003 -> 2003.00 (as the cards of the platform write it)."""
    if amount is None:
        return "—"
    return f"{Decimal(str(amount)):.2f}"


@dataclass(slots=True)
class Card:
    role: str  # failcheck / sup
    deposit_id: int | None
    mel_id: str | None
    tg_id: int | None
    tg_name: str | None
    deposits_ok: int | None
    kassa: str | None
    amount: Any
    reason: str | None


def card(c: Card, placeholder: str = "Укажите причину") -> str:
    """The card (the format of the group Monitor Failcheck, «Кассир» -> «Касса»):

    failcheck: MelID, TGID, Успешных депозитов, Касса, Заявка, Сумма, «Причина: …» (placeholder until answered);
    sup: without «Успешных депозитов» (the Заявка is the deposit) and without the word «Причина»: the reason is the
    last line as the operator wrote it, nothing until then (customer, 2026-12-02)."""
    name = (c.tg_name or "").strip()
    tg = f"TGID: {c.tg_id if c.tg_id is not None else '—'}" + (f" @{name.lstrip('@')}" if name else "")
    lines = [f"MelID: {c.mel_id or '—'}", tg]
    if c.role == "failcheck":
        lines.append(f"Успешных депозитов: {c.deposits_ok if c.deposits_ok is not None else '—'}")
    lines += [f"Касса: {c.kassa or '—'}", f"Заявка: {c.deposit_id or '—'}", f"Сумма: {money(c.amount)}"]
    if c.role == "failcheck":
        lines.append(f"Причина: {c.reason or placeholder}")
    elif c.reason:
        lines.append(c.reason)
    return "\n".join(lines)


# ---- the schedule ----------------------------------------------------------------------------------------
def hhmm(text: str) -> time:
    """"07:00" -> 07:00; "24:00" -> midnight (time.max stands for the end of the day)."""
    if text.strip() == "24:00":
        return time.max
    hours, minutes = text.split(":")
    return time(int(hours), int(minutes))


def slots(start: str, end: str, every_h: float) -> list[time]:
    """The board times of a day: from `start` every `every_h` hours while before `end` (07, 12, 17, 22)."""
    first, last = hhmm(start), hhmm(end)
    out: list[time] = []
    at = datetime.combine(date(2000, 1, 1), first)
    stop = datetime.combine(date(2000, 1, 1), last) if last != time.max else datetime(2000, 1, 2)
    while at < stop:
        out.append(at.time())
        at += timedelta(hours=every_h)
    return out


def slot_now(now: datetime, start: str, end: str, every_h: float, zone: ZoneInfo) -> tuple[date, int] | None:
    """(day, number) of the board of this moment; None outside the working hours (no board, no edits)."""
    local = now.astimezone(zone)
    times = slots(start, end, every_h)
    last = hhmm(end)
    if not times or local.time() < times[0] or (last != time.max and local.time() >= last):
        return None
    number = max(i for i, t in enumerate(times) if local.time() >= t)
    return local.date(), number


def working(now: datetime, start: str, end: str, zone: ZoneInfo) -> bool:
    local = now.astimezone(zone).time()
    last = hhmm(end)
    return local >= hhmm(start) and (last == time.max or local < last)


def duration(seconds: float) -> str:
    """3 д 4 ч · 2 ч 5 мин · 12 мин · <1 мин."""
    s = int(seconds)
    days, rest = divmod(s, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return f"{days} д {hours} ч"
    if hours:
        return f"{hours} ч {minutes} мин"
    return f"{minutes} мин" if minutes else "<1 мин"


# ---- the board -------------------------------------------------------------------------------------------
@dataclass(slots=True)
class Line:
    kassa: str | None
    deposit_id: int | None
    amount: Any
    created_at: datetime
    link: str | None


def board(lines: list[Line], now: datetime, zone: ZoneInfo, title: str = "Висящие тикеты") -> tuple[str, Entities]:
    """«Висящие тикеты (N) на 02.12 12:00:» and one line per open card, each a link to its card."""
    head = f"{title} ({len(lines)}) на {now.astimezone(zone):%d.%m %H:%M}:"
    parts = [head]
    entities: Entities = []
    offset = units(head) + 1
    if not lines:
        parts.append("нет")
    for n, ln in enumerate(lines, 1):
        text = (f"{n}. {ln.kassa or '—'} · Заявка {ln.deposit_id or '—'} · {money(ln.amount)} — "
                f"{duration((now - ln.created_at).total_seconds())}")
        if ln.link:
            entities.append({"_": TEXT_URL, "offset": offset, "length": units(text), "url": ln.link})
        parts.append(text)
        offset += units(text) + 1
    return "\n".join(parts), entities


def link(chat_id: int, msg_id: int | None) -> str | None:
    """t.me/c/<id>/<message>: only a supergroup has links to messages."""
    if msg_id is None or chat_id > -1_000_000_000_000:
        return None
    return f"https://t.me/c/{-chat_id - 1_000_000_000_000}/{msg_id}"


# ---- the report ------------------------------------------------------------------------------------------
def median(values: list[float]) -> str:
    return duration(statistics.median(values)) if values else "—"


def report(day: date, created: dict[str, int], solved: int, unsolved: int, open_ages: list[float],
           solve_times: list[float]) -> str:
    """ОТЧЕТ of a day (customer, 2026-12-02): created per kassa, solved that day, open now, the median age of the open
    cards and the median time from a card to its "+" (both over all time)."""
    lines = [f"ОТЧЕТ {day:%d.%m.%Y}"]
    if created:
        lines += [f"Создано на {k}: {n}" for k, n in sorted(created.items(), key=lambda kv: (-kv[1], kv[0]))]
    else:
        lines.append("Создано: 0")
    lines += [f"Решено: {solved}", f"Нерешено: {unsolved}", f"Среднее время тикета: {median(open_ages)}",
              f"Среднее время решения: {median(solve_times)}"]
    return "\n".join(lines)
