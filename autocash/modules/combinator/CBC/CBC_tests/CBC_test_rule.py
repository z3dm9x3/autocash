"""CBC_rule, CBC_digest, CBC_mailings: the pure parts of Content 4.0 (D-CBC-18)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from autocash.modules.combinator.CBC import CBC_digest, CBC_mailings
from autocash.modules.combinator.CBC import CBC_rule as R
from autocash.modules.combinator.CBC.CBC_text import CommandError, parse

TZ = "Europe/Moscow"
ZONE = ZoneInfo(TZ)
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=ZONE)  # Tuesday


def moments(text: str, clocks: tuple[str, ...], n: int, now: datetime = NOW) -> list[str]:
    rule = R.build(R.parse_every(text), clocks, now, TZ)
    at, out = now.astimezone(UTC), []
    for _ in range(n):
        found = R.next_moment(rule, clocks, at, TZ)
        assert found is not None and found > at
        at = found
        out.append(f"{at.astimezone(ZONE):%d.%m %H:%M}")
    return out


@pytest.mark.parametrize(("text", "want"), [
    ("3 раза в неделю", {"n": 3, "days": 7}), ("3 раз в неделя", {"n": 3, "days": 7}),
    ("Три раза в неделю.", {"n": 3, "days": 7}), ("трижды в неделю", {"n": 3, "days": 7}),
    ("3 раз(а) в день", {"n": 3, "days": 1}), ("25 раз в неделю", {"n": 25, "days": 7}),
    ("5 раз в месяц", {"k": "month", "n": 5}), ("раз в месяц", {"k": "month", "m": 1}),
    ("Каждые 307 месяцев", {"k": "month", "m": 307}), ("каждые 20 дней", {"days": 20, "on": [0]}),
    ("каждый 21 день", {"days": 21, "on": [0]}), ("Каждые 72 часа", {"k": "hours", "step": 72 * 3600}),
    ("каждые две недели", {"days": 14}), ("раз в 3 дня", {"days": 3, "on": [0]}),
    ("3 раза в час", {"k": "hours", "step": 1200}), ("3 раза в 12 часов", {"k": "hours", "step": 4 * 3600}),
    ("каждый день", {"days": 1}), ("ежедневно", {"days": 1}), ("каждую неделю", {"days": 7, "on": [0]}),
    ("Пн, сб, Вт, ср", {"on": [0, 1, 2, 5]}), ("понедельник и четвергам", {"on": [0, 3]}),
    ("каждую среду", {"on": [2]}), ("Пн - Пт", {"on": [0, 1, 2, 3, 4]}), ("сб-пн", {"on": [0, 5, 6]}),
    ("все выходные", {"on": [5, 6]}), ("по будням", {"on": [0, 1, 2, 3, 4]}), ("воскресенье", {"on": [6]}),
])
def test_the_words_of_the_regularity(text: str, want: dict[str, Any]) -> None:
    spec = R.parse_every(text)
    assert {k: spec.get(k) for k in want} == want


@pytest.mark.parametrize("text", ["", "привет", "3 раза", "3 в неделю", "0 раз в день", "каждые 0 дней", "раз в пн",
                                  "каждые 99999 лет", "каждые 5000 месяцев", "1000 раз в неделю", "60 раз в час",
                                  "3 раза в 2 месяца", "пн, привет", "каждые"])
def test_not_a_regularity(text: str) -> None:
    with pytest.raises(R.RuleError):
        R.parse_every(text)


def test_the_times() -> None:
    assert R.parse_clocks("15, 16, 1") == ("01:00", "15:00", "16:00")
    assert R.parse_clocks("15:35, 17:38, 24:00") == ("00:00", "15:35", "17:38")
    assert R.parse_clocks("21") == ("21:00",) and R.parse_clocks("12:01 12:01") == ("12:01",)
    for bad in ("65:93", "25", "24:30", "12:60", "12:1", "полдень", "", "15, 25"):
        with pytest.raises(R.RuleError):
            R.parse_clocks(bad)


def test_the_moments() -> None:
    assert moments("каждый день", ("10:00", "19:00"), 3) == ["22.12 19:00", "23.12 10:00", "23.12 19:00"]
    assert moments("3 раза в неделю", ("15:30",), 4) == ["23.12 15:30", "25.12 15:30", "28.12 15:30", "30.12 15:30"]
    assert moments("Пн, Сб, Вт", ("15:00",), 4) == ["22.12 15:00", "26.12 15:00", "28.12 15:00", "29.12 15:00"]
    assert moments("все выходные", ("10:00",), 3) == ["26.12 10:00", "27.12 10:00", "02.01 10:00"]
    assert moments("каждые 20 дней", ("10:00",), 2) == ["23.12 10:00", "12.01 10:00"]  # 10:00 of today is gone
    assert moments("каждую неделю", ("15:00",), 2) == ["22.12 15:00", "29.12 15:00"]
    assert moments("каждые 72 часа", ("15:00",), 2) == ["22.12 15:00", "25.12 15:00"]
    assert moments("3 раза в час", (), 3) == ["22.12 12:20", "22.12 12:40", "22.12 13:00"]
    # 25 sends a week at 4 times a day: 25 of the 28 places
    week = moments("25 раз в неделю", ("10:00", "13:00", "16:00", "19:00"), 200,
                   datetime(2026, 12, 21, 0, 0, tzinfo=ZONE))
    assert len([m for m in week if m[3:5] + "." + m[:2] >= "21.12" or m[3:5] == "12"]) >= 25
    assert week.index("28.12 10:00") == 25


def test_the_months() -> None:
    end = datetime(2027, 1, 31, 9, 0, tzinfo=ZONE)
    assert moments("раз в месяц", ("10:00",), 3, end) == ["31.01 10:00", "28.02 10:00", "31.03 10:00"]
    rule = R.build(R.parse_every("каждые 307 месяцев"), ("15:00",), NOW, TZ)
    first = R.next_moment(rule, ("15:00",), NOW.astimezone(UTC), TZ)
    assert first is not None
    second = R.next_moment(rule, ("15:00",), first, TZ)
    assert second is not None and (second.year, second.month, second.day) == (2052, 7, 22)
    assert moments("2 раза в месяц", ("10:00",), 3) == ["01.01 10:00", "16.01 10:00", "01.02 10:00"]


def test_the_times_fit_the_regularity() -> None:
    three, many = R.parse_every("3 раза в день"), R.parse_every("25 раз в неделю")
    assert [n for n in range(1, 5) if R.fits(three, n)] == [3]
    assert [n for n in range(1, 5) if R.fits(many, n)] == [4]
    assert [n for n in range(1, 5) if R.fits(R.parse_every("3 раза в неделю"), n)] == [1, 2, 3, 4]
    assert [n for n in range(1, 5) if R.fits(R.parse_every("каждые 72 часа"), n)] == [1]
    with pytest.raises(R.RuleError, match="не меньше 4 времён"):
        R.check(many, ("10:00",))
    assert not R.needs_clock(R.parse_every("каждый час"))


@pytest.mark.parametrize(("text", "clocks", "want"), [
    ("3 раза в неделю", ("15:30",), "3 раза в неделю (Пн, Ср, Пт), в 15:30"),
    ("каждые 20 дней", ("10:00",), "Каждые 20 дней, в 10:00"),
    ("каждые 21 день", ("10:00",), "Каждый 21 день, в 10:00"),
    ("каждую неделю", ("15:00",), "Каждую неделю (Вт), в 15:00"),
    ("пн сб", ("15:00",), "Каждую неделю: Пн, Сб, в 15:00"),
    ("все выходные", ("15:00",), "Все выходные, в 15:00"),
    ("раз в месяц", ("15:00",), "Каждый месяц, 22 числа, в 15:00"),
    ("каждые 72 часа", ("15:00",), "Каждые 72 часа, первая в 15:00"),
    ("3 раза в час", (), "3 раза в час"),
])
def test_the_words_of_the_schedule(text: str, clocks: tuple[str, ...], want: str) -> None:
    assert R.describe(R.build(R.parse_every(text), clocks, NOW, TZ), clocks) == want


def test_the_morning_message() -> None:
    assert len(CBC_digest.VARIANTS) == 64 == len(set(CBC_digest.VARIANTS))
    assert all(ord(max(part)) > 0x2000 for v in CBC_digest.VARIANTS for part in (v[0], v[2]))  # an emoji in each
    text = CBC_digest.digest(date(2026, 12, 22), [(12, "Бонус", ["10:00", "19:00"]), (15, "Час", ["09:00"] * 9)])
    assert "1. Бонус (№12) — 10:00, 19:00\n2. Час (№15) — 09:00…09:00, отправок: 9" in text
    many = CBC_digest.digest(date(2026, 12, 22), [(i, "Имя" * 16, ["10:00"]) for i in range(200)])
    assert "… и ещё" in many and len(many) < 4096
    assert CBC_mailings.digest_due(NOW.replace(hour=9), "09:00")
    assert not CBC_mailings.digest_due(NOW.replace(hour=8, minute=59), "09:00")
    assert not CBC_mailings.digest_due(NOW, "09:00")


def test_names_and_commands() -> None:
    assert CBC_mailings.name_of("  Бонус   дня ") == ("Бонус дня", "")
    assert all(CBC_mailings.name_of(bad)[0] is None for bad in ("", "15", "№ 15", "/cbc", "x" * 51))
    assert CBC_mailings.split("/cbc_stop@some_bot Бонус дня") == ("cbc_stop", "Бонус дня")
    assert CBC_mailings.split("/cbc_time_help") == ("cbc_time_help", "")
    assert CBC_mailings.split("/cbc list") is None and CBC_mailings.split("/cbc_other 1") is None


def test_the_switch_of_the_flow() -> None:
    now = NOW.astimezone(UTC)
    asked = {text: parse(text, now, TZ).topic for text in ("/cbc 3.0", "/cbc 4.0", "/cbc 4.0 on", "/cbc 4.0 off")}
    assert asked == {"/cbc 3.0": "3.0", "/cbc 4.0": "4.0", "/cbc 4.0 on": "4.0", "/cbc 4.0 off": "3.0"}
    with pytest.raises(CommandError):
        parse("/cbc 5.0", now, TZ)
