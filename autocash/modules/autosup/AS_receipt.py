"""AS: the receipt of the player read as text (PDFR) and matched with his deposits (customer 2026-12-03, D-AS-26).

PDFR gives the text and does not think; here the text is read: the amounts (with ₽ / руб / RUB or after
«Сумма» / «Итого»), the times of the payment (dd.mm.yyyy hh:mm, yyyy-mm-dd hh:mm, «3 декабря 2026 16:28»), the
requisites of the receiver (a phone, a card number, a masked card «**** 1234»). A deposit matches:
  - the requisite given to the player is in the receipt (the strongest sign), or
  - the amount is in the receipt and the time of the payment falls between the requisite and the end of the order.
The best matches are returned; the caller takes one only when it is alone.
Also here: the number of an order the player gives («Заявка #1 537 287 создана», «Deposit ID: 1537485»).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from autocash.modules.ticket_system.TS_search import Deposit, same_requisite

MSK = ZoneInfo("Europe/Moscow")
_SP = r"[    ]"  # the spaces of the thousands (a no-break space in the bot's «#1 537 287»)

# ---- the number of an order ------------------------------------------------------------------------------------
_ORDER_NO = re.compile(
    rf"(?:заявк[аеиуой]{{0,2}}|deposit{_SP}*id|номер{_SP}+заявки)\s*(?:№|#|:)?{_SP}*(?:№|#)?{_SP}*"
    rf"(\d{{1,3}}(?:{_SP}?\d{{3}}){{1,2}})(?!\d)", re.IGNORECASE)
_BARE_NO = re.compile(r"(?<![\d+])(1\d{6})(?!\d)")  # a deposit id alone (7 digits now, 1 5xx xxx)


def order_numbers(text: str, *, bare: bool = False) -> list[int]:
    """The order numbers in a message, the first first; `bare` - also a 7-digit number alone (the answer to the
    request of the number)."""
    out = [int(re.sub(r"\D", "", m.group(1))) for m in _ORDER_NO.finditer(text or "")]
    if bare and not out:
        out = [int(m.group(1)) for m in _BARE_NO.finditer(text or "")]
    return [n for n in out if n >= 100_000]


# ---- the receipt -----------------------------------------------------------------------------------------------
@dataclass(slots=True)
class Facts:
    amounts: set[Decimal] = field(default_factory=set)
    times: list[datetime] = field(default_factory=list)
    phones: set[str] = field(default_factory=set)  # the last 10 digits
    cards: set[str] = field(default_factory=set)  # the full numbers
    last4: set[str] = field(default_factory=set)  # masked cards: the last four

    def empty(self) -> bool:
        return not (self.amounts or self.times or self.phones or self.cards or self.last4)


_MONEY = rf"(\d{{1,3}}(?:{_SP}\d{{3}})+|\d+)(?:[.,](\d{{1,2}}))?"
_AMOUNT_AFTER = re.compile(rf"{_MONEY}{_SP}*(?:₽|руб|rub|р\.)", re.IGNORECASE)
_AMOUNT_LABEL = re.compile(rf"(?:сумма|итого|amount|summa|списано)[^\d\n]{{0,30}}{_MONEY}", re.IGNORECASE)
_DT_DMY = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})[^\d\n]{0,6}(\d{1,2}):(\d{2})(?::(\d{2}))?")
_DT_YMD = re.compile(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{1,2}):(\d{2})(?::(\d{2}))?")
_MONTHS = ("январ", "феврал", "март", "апрел", "ма", "июн", "июл", "август", "сентябр", "октябр", "ноябр", "декабр")
_DT_WORD = re.compile(r"(\d{1,2})\s+(январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр)"
                      r"[а-я]*\s+(\d{4})[^\d\n]{0,6}(\d{1,2}):(\d{2})(?::(\d{2}))?", re.IGNORECASE)
_PHONE = re.compile(r"(?<!\d)(?:\+?7|8)[\s(\-]*(\d{3})[\s)\-]*(\d{3})[\s\-]*(\d{2})[\s\-]*(\d{2})(?!\d)")
_CARD = re.compile(r"(?<!\d)(\d{4}(?:[ \-]?\d{4}){3})(?!\d)")
_MASKED = re.compile(r"(?:[*•·xX]{2,}[  ]*){1,3}(\d{4})(?!\d)")


def _money(whole: str, frac: str | None) -> Decimal | None:
    try:
        value = Decimal(re.sub(r"\D", "", whole) + (f".{frac}" if frac else ""))
    except InvalidOperation:
        return None
    return value if 0 < value < 10_000_000 else None


def facts(text: str) -> Facts:
    out = Facts()
    for rx in (_AMOUNT_AFTER, _AMOUNT_LABEL):
        for m in rx.finditer(text):
            value = _money(m.group(1), m.group(2))
            if value is not None:
                out.amounts.add(value)
    for m in _DT_DMY.finditer(text):
        _add_time(out, int(m.group(3)), int(m.group(2)), int(m.group(1)), m.group(4), m.group(5), m.group(6))
    for m in _DT_YMD.finditer(text):
        _add_time(out, int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4), m.group(5), m.group(6))
    for m in _DT_WORD.finditer(text):
        month = next(i for i, p in enumerate(_MONTHS, 1) if m.group(2).lower().startswith(p))
        _add_time(out, int(m.group(3)), month, int(m.group(1)), m.group(4), m.group(5), m.group(6))
    for m in _PHONE.finditer(text):
        out.phones.add("".join(m.groups()))
    for m in _CARD.finditer(text):
        out.cards.add(re.sub(r"\D", "", m.group(1)))
    for m in _MASKED.finditer(text):
        out.last4.add(m.group(1))
    return out


def _add_time(out: Facts, y: int, mo: int, d: int, h: str, mi: str, s: str | None) -> None:
    try:
        out.times.append(datetime(y, mo, d, int(h), int(mi), int(s or 0), tzinfo=MSK))  # the banks write MSK
    except ValueError:
        pass


def _requisite_hit(f: Facts, requisite: str | None) -> bool:
    if not requisite:
        return False
    digits = re.sub(r"\D", "", requisite)
    if any(same_requisite(requisite, x) for x in (*f.cards, *f.phones)):
        return True
    if len(digits) >= 10 and digits[-10:] in f.phones:
        return True
    return len(digits) >= 4 and digits[-4:] in f.last4 and len(digits) >= 12  # a card, not a phone


def _amount_hit(f: Facts, d: Deposit) -> bool:
    return any(x is not None and abs(Decimal(x) - a) < 1 for a in f.amounts for x in (d.amount, d.receipt_amount))


def _time_hit(f: Facts, d: Deposit) -> bool:
    start = d.requisite_at or d.created_at
    if start is None:
        return False
    end = max(x for x in (d.final_at, d.receipt_at, start + timedelta(hours=3)) if x is not None)
    return any(start - timedelta(minutes=5) <= t <= end + timedelta(minutes=30) for t in f.times)


def score(f: Facts, d: Deposit) -> int:
    """4 - the requisite; 2 - the amount; 1 - the time. A match needs the requisite, or the amount and the time."""
    return 4 * _requisite_hit(f, d.requisite) + 2 * _amount_hit(f, d) + _time_hit(f, d)


def match(f: Facts, deposits: list[Deposit]) -> list[Deposit]:
    """The deposits with the best score of 3 and more (several when they tie)."""
    scored = [(score(f, d), d) for d in deposits]
    best = max((s for s, _ in scored), default=0)
    return [d for s, d in scored if s == best] if best >= 3 else []
