"""ORS: the text of the card of a kassa (ORS_readme.md, D-ORDERS-18).

With `global` a value of the kassa gets the value of the whole project in [brackets]: the sums and counts - the share
of the kassa in them (turnover 50 000 [23.1%] is 23.1% of the turnover of the project), the rates and the medians -
the same rate or median of the project, to compare with.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from autocash.modules.orders.ORS.ORS_stat import Stats

__all__ = ["card"]


def money(x: float | None) -> str:
    if x is None:
        return "—"
    text = f"{x:,.0f}" if x == int(x) else f"{x:,.2f}"
    return text.replace(",", " ")


def pct(part: float | None, whole: float | None) -> str:
    if part is None or not whole:
        return "—"
    return f"{part / whole * 100:.1f}%"


def duration(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    s = round(seconds)
    if s < 60:
        return f"{s} с"
    if s < 3600:
        return f"{s // 60} мин {s % 60} с"
    return f"{s // 3600} ч {s % 3600 // 60} мин"


def _day(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def when(start: date | None, end: date | None) -> str:
    if start is None or end is None:
        return "за всё время"
    return _day(start) if start == end else f"{_day(start)} – {_day(end)}"


def _line(label: str, value: str, ref: str | None) -> str:
    return f"{label}: {value}" + (f" [{ref}]" if ref is not None else "")


def card(kassa: str | None, start: date | None, end: date | None, s: Stats, world: Stats | None, note: str = "") -> str:
    head = f"📊 {kassa or 'Все кассы'} · {when(start, end)}"
    if s.total == 0:
        return head + "\nЗаявок за период нет." + (f"\n{note}" if note else "")

    def ref(text: str) -> str | None:
        return text if world is not None else None

    w = world
    lines = [
        head,
        _line("Оборот", money(s.turnover), ref(pct(s.turnover, w.turnover if w else None))),
        _line("Заявок", str(s.total), ref(pct(s.total, w.total if w else None))),
        _line("Конверсия", f"{s.with_check} из {s.total} ({pct(s.with_check, s.total)})",
              ref(pct(w.with_check, w.total) if w else "")),
        _line("Успешных", f"{s.ok} ({pct(s.ok, s.total)})", ref(pct(w.ok, w.total) if w else "")),
        _line("Не успешных", f"{s.bad} ({pct(s.bad, s.total)})", ref(pct(w.bad, w.total) if w else "")),
        _line("Не оплаченных", f"{s.unpaid} ({pct(s.unpaid, s.total)})", ref(pct(w.unpaid, w.total) if w else "")),
        _line("Средний лимит", money(s.median_limit), ref(money(w.median_limit) if w else "")),
        _line("<2000", f"{s.lt2000} ({pct(s.lt2000, s.ok)})", ref(pct(w.lt2000, w.ok) if w else "")),
        _line("<1000", f"{s.lt1000} ({pct(s.lt1000, s.ok)})", ref(pct(w.lt1000, w.ok) if w else "")),
        _line("Обращений", "—" if s.appeals is None else f"{s.appeals} ({pct(s.appeals, s.total)})",
              ref("—" if w is None or w.appeals is None else pct(w.appeals, w.total))),
        _line("Среднее время чека", duration(s.median_check_s), ref(duration(w.median_check_s) if w else "")),
    ]
    if note:
        lines.append(note)
    return "\n".join(lines)
