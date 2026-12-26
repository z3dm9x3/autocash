"""CK: pure functions - the request, the card, the board slots, the board and the report (CK_readme.md, D-CK-1..5)."""

from __future__ import annotations

import re
import statistics
from collections.abc import Sequence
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
NL = "\n"
DOVE = "🕊"  # failcheck: the card is inactive (D-CK-9)
LIMIT = 4096  # the text of one message, UTF-16 units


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
    kind: str = "deposit"  # deposit / withdrawal
    code: str | None = None  # a withdrawal: «Код»
    link: str | None = None  # the request card in the kassa
    status: str | None = None  # a failcheck with buttons: its last line (D-CK-24)


KIND_WORD = {"deposit": "Депозит", "withdrawal": "Вывод"}


def card(c: Card, placeholder: str = "Укажите причину") -> tuple[str, Entities]:
    """The card (customer, 2026-12-08, D-CK-7) and its entities (the link of «Заявка» to the request):

    failcheck: MelID, TGID, Успешных депозитов, Касса, Заявка, Сумма, «Причина: …» (placeholder until answered);
    sup: MelID, TGID, Депозит / Вывод, Касса, Заявка, Сумма - no reason."""
    name = (c.tg_name or "").strip()
    tg = f"TGID: {c.tg_id if c.tg_id is not None else '—'}" + (f" @{name.lstrip('@')}" if name else "")
    lines = [f"MelID: {c.mel_id or '—'}", tg]
    if c.role == "failcheck":
        lines.append(f"Успешных депозитов: {c.deposits_ok if c.deposits_ok is not None else '—'}")
    else:
        lines.append(KIND_WORD.get(c.kind, c.kind))
    lines.append(f"Касса: {c.kassa or '—'}")
    order = str(c.deposit_id or c.code or "—")
    entities: Entities = []
    if c.link:
        head = "\n".join(lines) + "\nЗаявка: "
        entities.append({"_": TEXT_URL, "offset": units(head), "length": units(order), "url": c.link})
    lines += [f"Заявка: {order}", f"Сумма: {money(c.amount)}"]
    if c.role == "failcheck":
        lines.append(f"Причина: {c.reason or placeholder}")
        if c.status:
            lines.append(c.status)
    return NL.join(lines), entities


def auto_reason(text: str, rules: dict[str, str]) -> str | None:
    """The reason a request gives by itself: the first phrase of `rules` in its text (case and spaces ignored)."""
    flat = " ".join(text.lower().split())
    for phrase, reason in rules.items():
        if " ".join(phrase.lower().split()) in flat:
            return reason
    return None


def is_dove(emoji: str) -> bool:
    return emoji.replace("️", "") == DOVE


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
    code: str | None = None  # a withdrawal: its code instead of the deposit
    mel_id: str | None = None  # the board of a kassa: the player instead of the kassa (customer 2026-12-09)


def total(lines: list[Line]) -> str | None:
    """«Итого: 12500.00 · депозитов 3 · выводов 1»; a count that is 0 is left out (customer 2026-12-08)."""
    if not lines:
        return None
    amount = sum((Decimal(str(ln.amount)) for ln in lines if ln.amount is not None), Decimal(0))
    deposits = sum(1 for ln in lines if ln.code is None)
    withdrawals = len(lines) - deposits
    parts = [f"Итого: {len(lines)}", money(amount)]
    if deposits:
        parts.append(f"депозитов {deposits}")
    if withdrawals:
        parts.append(f"выводов {withdrawals}")
    return " · ".join(parts)


def _block(lines: list[Line], now: datetime, title: str, kassa: str | None, shown: int, offset: int
           ) -> tuple[list[str], Entities]:
    """The head, the first `shown` cards and the total (of all the cards) of one kassa; `offset` - where it starts."""
    parts = [f"{title} ({len(lines)})" + (f" на {kassa}" if kassa else "")]
    entities: Entities = []
    offset += units(parts[0]) + 1
    if not lines:
        parts.append("нет")
    for n, ln in enumerate(lines[:shown], 1):
        who = (ln.mel_id or '—') if kassa else (ln.kassa or '—')
        text = (f"{n}. {who} · Заявка {ln.code or ln.deposit_id or '—'} · {money(ln.amount)} — "
                f"{duration((now - ln.created_at).total_seconds())}")
        if ln.link:
            entities.append({"_": TEXT_URL, "offset": offset, "length": units(text), "url": ln.link})
        parts.append(text)
        offset += units(text) + 1
    if shown < len(lines):
        parts.append(f"… ещё {len(lines) - shown}")
    end = total(lines)
    if end:
        parts.append(end)
    return parts, entities


def board(lines: list[Line], now: datetime, zone: ZoneInfo, title: str = "Висящие тикеты",
          kassas: Sequence[str] = ()) -> tuple[str, Entities]:
    """«Висящие тикеты (N) на Favorit Cash» (the sup of a kassa) / «Висящие тикеты (N)», a line per open card (a link to
    the request), «Итого: …», «Актуально на 09.12 14:05» (D-CK-15). Several kassas - a block of each, one under
    another, in one message (D-CK-23). Over the limit of a message the longest block is cut: «… ещё N»."""
    groups: list[tuple[str | None, list[Line]]] = [
        (k, [ln for ln in lines if (ln.kassa or "").lower() == k.lower()]) for k in kassas] or [(None, lines)]
    shown = [len(own) for _, own in groups]
    while True:
        parts: list[str] = []
        entities: Entities = []
        for (kassa, own), n in zip(groups, shown, strict=True):
            if parts:
                parts.append("")
            offset = sum(units(p) + 1 for p in parts)
            block, links = _block(own, now, title, kassa, n, offset)
            parts += block
            entities += links
        if len(groups) > 1:
            parts.append("")
        parts.append(f"Актуально на {now.astimezone(zone):%d.%m %H:%M}")
        text = "\n".join(parts)
        if units(text) <= LIMIT or not any(shown):
            return text, entities
        shown[shown.index(max(shown))] -= 1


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


# ---- the board of failcheck (D-CK-9) ------------------------------------------------------------------------
@dataclass(slots=True)
class FLine:
    day: str  # ДД.ММ of the card
    mel_id: str | None
    amount: Any
    kassa: str | None
    deposits_ok: int | None
    struck: bool  # 🕊
    link: str | None  # the card
    mark: str | None = None  # 🕐 / 🕊: its state, while the buttons are on (D-CK-24)


STRIKE = "MessageEntityStrike"
SMALL, BIG = "До 1000", "Больше 1000"


def _group(title: str, lines: list[FLine], offset: int) -> tuple[list[str], Entities]:
    parts = [f"{title} ({sum(1 for ln in lines if not ln.struck)}):"]
    entities: Entities = []
    at = offset + units(parts[0]) + 1
    if not lines:
        parts.append("нет")
        at += units("нет") + 1
    for ln in lines:
        text = (f"{ln.day} {ln.mel_id or '—'} {money(ln.amount)} {ln.kassa or '—'} "
                f"{ln.deposits_ok if ln.deposits_ok is not None else '—'}") + (f" {ln.mark}" if ln.mark else "")
        if ln.link:
            entities.append({"_": TEXT_URL, "offset": at, "length": units(text), "url": ln.link})
        if ln.struck:
            entities.append({"_": STRIKE, "offset": at, "length": units(text)})
        parts.append(text)
        at += units(text) + 1
    return parts, entities


def _fit(parts: list[str], entities: Entities) -> tuple[str, Entities]:
    """Not over one message: the tail lines go, «… ещё N» instead."""
    text = NL.join(parts)
    cut = 0
    while units(text) > LIMIT and len(parts) > 2:
        parts = parts[:-1]
        cut += 1
        text = NL.join([*parts, f"… ещё {cut}"])
    end = units(NL.join(parts))
    return text, [e for e in entities if e["offset"] + e["length"] <= end]


def fboard(lines: list[FLine], day: date, title: str = "Файлчеки", split: bool = False
           ) -> list[tuple[str, Entities]]:
    """«Файлчеки на 08.12»: «До 1000 (N):» and «Больше 1000 (N):», a line «MelID Сумма Касса Депозиты» each, 🕊 struck.
    One message while it fits (or `split` is off and it fits), else two: ≤1000 and >1000 (D-CK-9)."""
    small = [ln for ln in lines if ln.amount is None or Decimal(str(ln.amount)) <= 1000]
    big = [ln for ln in lines if ln.amount is not None and Decimal(str(ln.amount)) > 1000]
    head = f"{title} на {day:%d.%m}"
    if not split:
        p1, e1 = _group(SMALL, small, units(head) + 1)
        off = units(NL.join([head, *p1])) + 1
        p2, e2 = _group(BIG, big, off)
        one = NL.join([head, *p1, *p2])
        if units(one) <= LIMIT:
            return [(one, e1 + e2)]
    p1, e1 = _group(SMALL, small, units(head) + 1)
    p2, e2 = _group(BIG, big, 0)
    return [_fit([head, *p1], e1), _fit(p2, e2)]
