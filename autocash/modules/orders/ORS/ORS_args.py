"""ORS: the arguments of /ors and /stat - kassa name, period, `global` (ORS_readme.md, D-ORDERS-18).

    /stat pulpy 20.12 - 25.12        a kassa, a period
    /stat pulpy 20.12                a kassa, one day
    /stat 20.12.2025 - 15.03.2026    all kassas, a period with years
    /stat pulpy global               the values of the kassa compared with the whole project
    /stat                            all kassas, all time

The year is the current one; a period whose start is later than its end (`20.12 - 15.03`) starts in the previous year.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

__all__ = ["Query", "parse"]

FORMAT = "Формат: /stat [касса] [ДД.ММ [- ДД.ММ]] [global]"
_DATE = re.compile(r"(?<![\w.])(\d{1,2})\.(\d{1,2})(?:\.(\d{4}|\d{2}))?(?!\w)")
_DASHES = " -–—"


@dataclass(frozen=True, slots=True)
class Query:
    kassa: str | None  # the name as the person wrote it; None: all kassas
    start: date | None  # the first day (MSK); None: from the beginning
    end: date | None  # the last day, inclusive; None: up to now
    world: bool  # `global`: compare with the whole project


def _year(y: str) -> int:
    return int(y) if len(y) == 4 else 2000 + int(y)


def _day(d: str, m: str, y: str | None, default_year: int) -> date | None:
    year = default_year if y is None else _year(y)
    try:
        return date(year, int(m), int(d))
    except ValueError:
        return None


def parse(args: list[str], today: date) -> Query:
    words = [str(a) for a in args]
    world = bool(words) and words[-1].lower() == "global"
    if world:
        words = words[:-1]
    text = " ".join(words)

    # A date is only what is a real date: «Trust Pay 2.0» stays a name.
    found = [m for m in _DATE.finditer(text) if _day(m[1], m[2], m[3], today.year) is not None]
    if len(found) > 2:
        raise ValueError(f"Дат не больше двух. {FORMAT}")
    ranged = False
    if len(found) == 2:
        between = text[found[0].end():found[1].start()]
        ranged = bool(between.strip()) and not between.strip(_DASHES)
        if not ranged:
            raise ValueError(f"Две даты пишутся через дефис: 20.12 - 25.12. {FORMAT}")

    start = end = None
    if len(found) == 1:
        m = found[0]
        start = end = _day(m[1], m[2], m[3], today.year)
    elif ranged:
        a, b = found
        end_year = _year(a[3]) if a[3] else today.year
        end = _day(b[1], b[2], b[3], end_year)
        assert end is not None
        start = _day(a[1], a[2], a[3], end.year)
        assert start is not None
        if start > end and a[3] is None:
            start = _day(a[1], a[2], str(end.year - 1), end.year)  # 20.12 - 15.03: the previous year
        assert start is not None
        if start > end:
            raise ValueError("Начало периода позже конца.")

    cut = [(m.start(), m.end()) for m in found]
    if ranged:
        cut = [(found[0].start(), found[1].end())]
    name = text
    for s, e in reversed(cut):
        name = name[:s] + " " + name[e:]
    name = " ".join(name.split()).strip(_DASHES)
    return Query(kassa=name or None, start=start, end=end, world=world)

