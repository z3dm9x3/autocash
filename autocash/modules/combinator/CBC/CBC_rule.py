"""CBC: the regularity of a mailing of Content 4.0 (D-CBC-18) - pure: words -> a spec -> a rule -> its moments.

    parse_every(text)               «3 раза в неделю», «каждые 20 дней», «Пн, сб, вт» -> a spec (any case of the words)
    parse_clocks(text)              «15, 16, 1», «15:35, 24:00» -> ("01:00", "15:00", "16:00")
    check(spec, clocks)             the regularity and the times fit each other (else RuleError: the text is the answer)
    build(spec, clocks, now, tz)    the rule: the spec with its start; kept in cbc.runs.rule (jsonb)
    next_moment(rule, clocks, after, tz)   the first moment later than `after` (UTC); there is always one
    describe(rule, clocks)          the words of the schedule

Kinds of a spec (`k`):
    cycle   `days` - its length; `on` - the days of it (0..); `n` instead of `on` - that many days spread evenly, or,
            when n is more than the days, that many sends in all, spread evenly over the days and times; `week` - the
            cycle starts on Monday, else on the first day of the mailing (`start`)
    month   `m` - every m months on the day of `start` (a short month: its last day); or `n` - as in a cycle, of a month
    hours   `step` seconds from `at`; a step up to an hour goes by the clock (:00, :20, :40) and asks for no time
"""

from __future__ import annotations

import calendar
import re
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

Rule = dict[str, Any]
HOUR = 3600
MIN_STEP_S = 300  # not oftener than once in 5 minutes
LIMITS = {"hour": 24 * 366, "day": 36500, "week": 5200, "month": 1200}
DAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]

BAD_EVERY = "Не понял регулярность. Примеры: 3 раза в неделю, каждые 20 дней, Пн, Ср, Сб. Все форматы: /cbc_time_help"
BAD_CLOCK = "Нет такого времени: {token}. Пример: 15, 16, 1 или 15:35, 17:38, 24:00"

TIME_HELP = """Как указать регулярность рассылки

Число раз за период (час, день, неделя, месяц):
• 3 раза в день
• 3 раза в неделю
• 25 раз в неделю
• 2 раза в месяц
• 3 раза в 12 часов

Через равные промежутки:
• каждый день
• каждые 72 часа
• каждые 20 дней
• каждые 2 недели
• каждые 307 месяцев

По дням недели:
• Пн, Сб, Вт
• каждую среду
• Пн-Пт
• все выходные, будни"""


class RuleError(ValueError):
    """The words or the times are wrong: the text is the answer."""


# ---- Russian words, any case ----------------------------------------------------------------------------------------
_PERIODS = (
    ("hour", re.compile(r"^(?:ч|час(?:а|ов|у|ы|ам|е|ом|ами|ах)?)$")),
    ("day", re.compile(r"^(?:д|дн|день|дн(?:я|ей|ю|и|е|ем|ям|ями|ях)|сут(?:ки|ок|кам|ками|ках))$")),
    ("week", re.compile(r"^(?:нед|недел(?:я|ю|и|ь|е|ей|ям|ями|ях))$")),
    ("month", re.compile(r"^(?:мес|месяц(?:а|ев|у|ы|е|ем|ам|ами|ах)?)$")),
)
_WEEKDAYS = tuple(re.compile(p) for p in (
    r"^(?:пн|пон|понедельник(?:а|у|и|ов|ам|ом|е)?)$", r"^(?:вт|втор|вторник(?:а|у|и|ов|ам|ом|е)?)$",
    r"^(?:ср|сред(?:а|у|ы|е|ой|ам)?)$", r"^(?:чт|чет|четв|четверг(?:а|у|и|ов|ам|ом|е)?)$",
    r"^(?:пт|пят|пятниц(?:а|у|ы|е|ей|ам)?)$", r"^(?:сб|суб|суббот(?:а|у|ы|е|ой|ам)?)$",
    r"^(?:вс|вск|воскресень(?:е|я|ю|ям|ем)|воскресений)$"))
_WEEKEND = re.compile(r"^выходн(?:ой|ые|ых|ым|ого|ому|ыми)$")
_WORKDAY = re.compile(r"^будн(?:и|ям|ий|ие|их|ей|им|ями|ях)$")
_EVERY = re.compile(r"^кажд(?:ый|ая|ое|ые|ую|ого|ой|ых|ым|ому)$")
_ALL = re.compile(r"^(?:все|всех|всем)$")
_TIMES = re.compile(r"^раз(?:а|ов)?$")
_ADVERBS = {"ежечасно": "hour", "ежедневно": "day", "еженедельно": "week", "ежемесячно": "month"}
_NUMBERS = {
    1: "один одна одну одно одного одной", 2: "два две двух двум", 3: "три трех трем", 4: "четыре четырех четырем",
    5: "пять пяти", 6: "шесть шести", 7: "семь семи", 8: "восемь восьми", 9: "девять девяти", 10: "десять десяти",
    11: "одиннадцать", 12: "двенадцать двенадцати"}
_NUMBER = {word: n for n, words in _NUMBERS.items() for word in words.split()}
_ADVERB_TIMES = {"однажды": 1, "дважды": 2, "трижды": 3, "четырежды": 4}


def _period(word: str) -> str | None:
    return next((name for name, rx in _PERIODS if rx.match(word)), None)


def _number(word: str) -> int | None:
    return int(word) if word.isascii() and word.isdigit() and len(word) <= 9 else _NUMBER.get(word)


def _weekday(word: str) -> int | None:
    return next((i for i, rx in enumerate(_WEEKDAYS) if rx.match(word)), None)


def plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many


# ---- words -> a spec ------------------------------------------------------------------------------------------------
def parse_every(text: str) -> Rule:
    line = (text or "").lower().replace("ё", "е")
    line = re.sub(r"\s*[-–—]\s*", "-", line)
    line = re.sub(r"\(а\)|[.!?;,«»\"]", " ", line)  # «3 раз(а)», «Пн, Вт.»
    words = line.split()
    if not words:
        raise RuleError(BAD_EVERY)
    days = _days_of(words)
    if days is not None:
        return {"k": "cycle", "days": 7, "on": days, "week": True}
    if len(words) == 1 and words[0] in _ADVERBS:
        return _each(1, _ADVERBS[words[0]])
    if _EVERY.match(words[0]) and len(words) in (2, 3):  # каждые 20 дней, каждую неделю
        m = _number(words[1]) if len(words) == 3 else 1
        period = _period(words[-1])
        if m is not None and period is not None:
            return _each(m, period)
        raise RuleError(BAD_EVERY)
    n: int | None = 1  # раз в неделю
    if words[0] in _ADVERB_TIMES:
        n, words = _ADVERB_TIMES[words[0]], words[1:]
    else:
        if not _TIMES.match(words[0]):
            n, words = _number(words[0]), words[1:]
        if n is None or not words or not _TIMES.match(words[0]):
            raise RuleError(BAD_EVERY)
        words = words[1:]
    if not words or words[0] not in ("в", "во", "за") or len(words) not in (2, 3):
        raise RuleError(BAD_EVERY)
    m = _number(words[1]) if len(words) == 3 else 1
    period = _period(words[-1])
    if m is None or period is None:
        raise RuleError(BAD_EVERY)
    return _times(n, m, period)


def _days_of(words: list[str]) -> list[int] | None:
    """«пн сб вт», «каждую среду», «по выходным», «пн-пт»; None - it is not about the days of the week."""
    found: set[int] = set()
    for word in words:
        if word in ("и", "по", "в", "во") or _EVERY.match(word) or _ALL.match(word):
            continue
        if _WEEKEND.match(word):
            found |= {5, 6}
        elif _WORKDAY.match(word):
            found |= {0, 1, 2, 3, 4}
        elif (day := _weekday(word)) is not None:
            found.add(day)
        elif word.count("-") == 1:
            first, last = (_weekday(part) for part in word.split("-"))
            if first is None or last is None:
                return None
            found |= {(first + i) % 7 for i in range((last - first) % 7 + 1)}
        else:
            return None
    return sorted(found) or None


def _bound(n: int, period: str) -> None:
    if n < 1:
        raise RuleError("Число должно быть больше нуля. Все форматы: /cbc_time_help")
    if n > LIMITS[period]:
        raise RuleError("Слишком большой промежуток. Все форматы: /cbc_time_help")


def _each(m: int, period: str) -> Rule:
    _bound(m, period)
    if period == "hour":
        return {"k": "hours", "step": m * HOUR, "n": 1, "m": m}
    if period == "month":
        return {"k": "month", "m": m}
    return {"k": "cycle", "days": m * (7 if period == "week" else 1), "on": [0], "unit": period, "m": m}


def _times(n: int, m: int, period: str) -> Rule:
    _bound(n, "hour")
    _bound(m, period)
    if n == 1:  # раз в 3 дня = каждые 3 дня
        return _each(m, period)
    if period == "hour":
        step = m * HOUR // n
        if step < MIN_STEP_S:
            raise RuleError(f"Слишком часто: не чаще раза в {MIN_STEP_S // 60} минут")
        return {"k": "hours", "step": step, "n": n, "m": m}
    if period == "month":
        if m != 1:
            raise RuleError("За несколько месяцев число раз не задать. Пример: 5 раз в месяц, каждые 2 месяца")
        most = 28 * 24
        spec: Rule = {"k": "month", "n": n}
    else:
        days = m * (7 if period == "week" else 1)
        most = days * 24
        spec = {"k": "cycle", "days": days, "n": n, "unit": period, "m": m}
        if period == "week" and m == 1:
            spec["week"] = True
    if n > most:
        raise RuleError(f"Слишком часто: не больше {most} {plural(most, 'раза', 'раз', 'раз')} за этот период")
    return spec


# ---- the times ------------------------------------------------------------------------------------------------------
_CLOCK = re.compile(r"^(\d{1,2})(?::(\d{2}))?$")


def parse_clocks(text: str) -> tuple[str, ...]:
    """«15, 16, 1» -> 01:00, 15:00, 16:00; «24:00» is midnight, 00:00."""
    out = set()
    for token in (t for t in re.split(r"[,;\s]+", text.strip()) if t):
        m = _CLOCK.match(token)
        hour, minute = (int(m.group(1)), int(m.group(2) or 0)) if m is not None else (99, 0)
        if hour > 24 or minute > 59 or (hour == 24 and minute):
            raise RuleError(BAD_CLOCK.format(token=token[:20]))
        out.add(f"{hour % 24:02d}:{minute:02d}")
    if not out:
        raise RuleError(BAD_CLOCK.format(token="—"))
    return tuple(sorted(out))


def needs_clock(spec: Rule) -> bool:
    """False: it goes by the clock (3 раза в час), no time is asked for."""
    return not (spec["k"] == "hours" and spec["step"] <= HOUR)


def _shortest(spec: Rule) -> int:
    return int(spec["days"]) if spec["k"] == "cycle" else 28


def fits(spec: Rule, times: int) -> bool:
    """That many times a day fit the regularity (the buttons of the step are chosen by it)."""
    if spec["k"] == "hours":
        return times == 1 if needs_clock(spec) else times == 0
    n = spec.get("n")
    if n is None:
        return times >= 1
    days = _shortest(spec)
    if days == 1:
        return times == n
    return times >= 1 and (n <= days or times * days >= n)


def check(spec: Rule, clocks: tuple[str, ...]) -> None:
    if fits(spec, len(clocks)):
        return
    if spec["k"] == "hours":
        raise RuleError("Нужно одно время — первой отправки. Пример: 15:30")
    n, days = int(spec["n"]), _shortest(spec)
    if days == 1:
        raise RuleError(f"Рассылка {n} {plural(n, 'раз', 'раза', 'раз')} в день: нужно столько же разных времён, "
                        f"а указано {len(clocks)}")
    need = -(-n // days)
    raise RuleError(f"{n} {plural(n, 'раз', 'раза', 'раз')} за период не помещается: нужно не меньше {need} "
                    f"{plural(need, 'времени', 'времён', 'времён')} в день, а указано {len(clocks)}")


# ---- a spec -> the rule ---------------------------------------------------------------------------------------------
def _at(d: date, clock: str, zone: ZoneInfo) -> datetime:
    return datetime.combine(d, time(int(clock[:2]), int(clock[3:])), zone)


def build(spec: Rule, clocks: tuple[str, ...], now: datetime, tz: str) -> Rule:
    """The rule: the spec from its first day - today while a time of today is still to come, else tomorrow."""
    check(spec, clocks)
    zone = ZoneInfo(tz)
    local = now.astimezone(zone)
    rule = dict(spec)
    if spec["k"] == "hours" and not clocks:
        rule["at"] = datetime(2026, 1, 1, tzinfo=zone).isoformat()  # a fixed hour: the sends stand on the clock
        return rule
    start = local.date()
    if all(_at(start, c, zone) <= local for c in clocks):
        start += timedelta(days=1)
    if spec["k"] == "hours":
        rule["at"] = _at(start, clocks[0], zone).isoformat()
    elif spec.get("week"):
        rule["start"] = (local.date() - timedelta(days=local.weekday())).isoformat()
    else:
        rule["start"] = start.isoformat()
    return rule


def _slots(n: int | None, on: list[int], days: int, clocks: tuple[str, ...]) -> list[tuple[int, str]]:
    """(the day of the period, the time) of every send of one period, in order."""
    times = sorted(clocks)
    if n is None:
        return [(d, c) for d in sorted(on) for c in times]
    if n <= days and days > 1:
        return [(i * days // n, c) for i in range(n) for c in times]
    every = [(d, c) for d in range(days) for c in times]
    return [every[i * len(every) // n] for i in range(min(n, len(every)))]


def next_moment(rule: Rule, clocks: tuple[str, ...], after: datetime, tz: str) -> datetime | None:
    """The first moment later than `after`, UTC; None only for a rule without its times."""
    if rule["k"] == "hours":
        at = datetime.fromisoformat(rule["at"]).astimezone(UTC)
        if at > after:
            return at
        step = int(rule["step"])
        return at + timedelta(seconds=(int((after - at).total_seconds()) // step + 1) * step)
    if not clocks:
        return None
    zone = ZoneInfo(tz)
    today, start = after.astimezone(zone).date(), date.fromisoformat(rule["start"])
    if rule["k"] == "cycle":
        days = int(rule["days"])
        slots = _slots(rule.get("n"), rule.get("on") or [], days, clocks)
        first = max(0, (today - start).days // days)
        for cycle in range(first, first + 3):
            for day, clock in slots:
                at = _at(start + timedelta(days=cycle * days + day), clock, zone)
                if at > after:
                    return at.astimezone(UTC)
        return None
    step = int(rule.get("m") or 1)
    first = max(0, ((today.year - start.year) * 12 + today.month - start.month) // step)
    for cycle in range(first, first + 3):
        months = start.month - 1 + cycle * step
        year, month = start.year + months // 12, months % 12 + 1
        length = calendar.monthrange(year, month)[1]
        slots = _slots(rule.get("n"), [min(start.day, length) - 1], length, clocks)
        for day, clock in slots:
            d = date(year, month, day + 1)
            at = _at(d, clock, zone)
            if at > after and d >= start:
                return at.astimezone(UTC)
    return None


# ---- the words ------------------------------------------------------------------------------------------------------
_UNIT = {"hour": ("Каждый", "Каждый час", "час", "часа", "часов"),
         "day": ("Каждый", "Каждый день", "день", "дня", "дней"),
         "week": ("Каждую", "Каждую неделю", "неделю", "недели", "недель"),
         "month": ("Каждый", "Каждый месяц", "месяц", "месяца", "месяцев")}


def _each_words(m: int, unit: str) -> str:
    head, one, *forms = _UNIT[unit]
    if m == 1:
        return one
    word = plural(m, *forms)
    return f"{head if word == forms[0] else 'Каждые'} {m} {word}"


def _times_words(n: int, m: int, unit: str) -> str:
    forms = _UNIT[unit][2:]
    period = forms[0] if m == 1 else f"{m} {plural(m, *forms)}"
    return f"{n} {plural(n, 'раз', 'раза', 'раз')} в {period}"


def describe(rule: Rule, clocks: tuple[str, ...]) -> str:
    """«3 раза в неделю (Пн, Ср, Пт), в 15:30», «Каждые 20 дней, в 10:00», «3 раза в час»."""
    times = ", ".join(clocks)
    n, m = rule.get("n"), int(rule.get("m") or 1)
    if rule["k"] == "hours":
        words = _each_words(m, "hour") if n == 1 else _times_words(int(n or 1), m, "hour")
        return words + (f", первая в {times}" if times else "")
    if rule["k"] == "month":
        if n is not None:
            return f"{_times_words(int(n), 1, 'month')}, в {times}"
        day = date.fromisoformat(rule["start"]).day
        return f"{_each_words(m, 'month')}, {day} числа, в {times}"
    if n is not None:
        words = _times_words(int(n), m, rule["unit"])
        if rule.get("week") and n <= 7:
            words += f" ({', '.join(DAYS[i * 7 // n] for i in range(n))})"
        return f"{words}, в {times}"
    if rule.get("week"):
        on = sorted(rule["on"])
        named = {(5, 6): "Все выходные", (0, 1, 2, 3, 4): "По будням"}.get(tuple(on))
        return f"{named or 'Каждую неделю: ' + ', '.join(DAYS[d] for d in on)}, в {times}"
    words = _each_words(m, rule["unit"])
    if rule["unit"] == "week":
        words += f" ({DAYS[date.fromisoformat(rule['start']).weekday()]})"
    return f"{words}, в {times}"
