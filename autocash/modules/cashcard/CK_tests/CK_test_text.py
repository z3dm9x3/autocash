"""CK: the pure functions - the card, the schedule, the board and the report (D-CK-1..5)."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from autocash.modules.cashcard import CK_text as T

MSK = ZoneInfo("Europe/Moscow")
TRIANGLE = ("[ДЕПОЗИТ ТРЕУГОЛЬНИК]\nDeposit ID: 1508714\nПользователь: @khazanov_v TG: 8955323130\n"
            "Тип пользователя: USER\nУспешных депозитов: 🟢 3 (всего: 4)\nID: 1881400183\nСумма пополнения: 2003.00\n"
            "Метод оплаты: [СБП] [Без SberKids] Pulpy 2 000 - 500 000\nОператор, выдайте реквизиты!")


def card(role: str, reason: str | None = None) -> T.Card:
    return T.Card(role, 1508714, "1881400183", 8955323130, "@khazanov_v", 3, "Pulpy", 2003, reason)


def test_request_and_deposits() -> None:
    assert T.is_request(TRIANGLE)
    assert T.is_request("[ДЕПОЗИТ]\nDeposit ID: 1")
    assert not T.is_request("Прикрепил в заявку не тот чек")
    assert T.deposits_ok(TRIANGLE) == 3
    assert T.deposits_ok("Успешных депозитов: 🟢 0") == 0
    assert T.deposits_ok("нет") is None


def test_card_failcheck_keeps_the_format_with_kassa() -> None:
    assert T.card(card("failcheck"))[0] == (
        "MelID: 1881400183\nTGID: 8955323130 @khazanov_v\nУспешных депозитов: 3\n"
        "Касса: Pulpy\nЗаявка: 1508714\nСумма: 2003.00\nПричина: Укажите причину")
    assert T.card(card("failcheck", "Прислал не тот чек"))[0].endswith("\nПричина: Прислал не тот чек")


def test_card_sup_has_the_kind_no_reason_and_links_the_request() -> None:
    c = card("sup", "оплата на другой банк")
    c.link = "https://t.me/c/4456246394/513"
    text, entities = T.card(c)
    assert text == ("MelID: 1881400183\nTGID: 8955323130 @khazanov_v\nДепозит\nКасса: Pulpy\nЗаявка: 1508714\n"
                    "Сумма: 2003.00")
    ent = entities[0]
    raw = text.encode("utf-16-le")
    assert raw[ent["offset"] * 2:(ent["offset"] + ent["length"]) * 2].decode("utf-16-le") == "1508714"
    w = T.Card("sup", None, "1", 2, None, None, "K", 500, None, kind="withdrawal", code="Aa11")
    assert T.card(w)[0] == "MelID: 1\nTGID: 2\nВывод\nКасса: K\nЗаявка: Aa11\nСумма: 500.00"


def test_auto_reason_and_dove() -> None:
    rules = {"время ожидания оплаты истекло (15 минут)": "Не прикрепил чек в течение 15 минут"}
    reason = T.auto_reason("[ДЕПОЗИТ]\nВремя ожидания  оплаты истекло (15 минут)", rules)
    assert reason == "Не прикрепил чек в течение 15 минут"
    assert T.auto_reason(TRIANGLE, rules) is None
    assert T.is_dove("🕊") and T.is_dove("🕊️") and not T.is_dove("👀")


def test_fboard_two_groups_strike_and_split() -> None:
    day = date(2026, 12, 8)
    lines = [T.FLine("08.12", "111", 1000, "Pulpy", 3, False, None),
             T.FLine("07.12", "222", 1500, "MONGI", 0, True, None)]
    [(text, entities)] = T.fboard(lines, day)
    assert text == ("Файлчеки на 08.12\nДо 1000 (1):\n08.12 111 1000.00 Pulpy 3\nБольше 1000 (0):\n"
                    "07.12 222 1500.00 MONGI 0")
    strike = next(e for e in entities if e["_"] == T.STRIKE)
    assert text[strike["offset"]:strike["offset"] + strike["length"]] == "07.12 222 1500.00 MONGI 0"
    many = [T.FLine("08.12", str(10**9 + i), 500 if i % 2 else 5000, "Kassa", i, False, None) for i in range(300)]
    parts = T.fboard(many, day)
    assert len(parts) == 2 and parts[0][0].startswith("Файлчеки на 08.12\nДо 1000 (150):")
    assert parts[1][0].startswith("Больше 1000 (150):") and all(T.units(p) <= T.LIMIT for p, _ in parts)
    assert len(T.fboard(lines, day, split=True)) == 2  # once split, the day stays split


def test_slots_of_the_working_hours() -> None:
    assert T.slots("07:00", "24:00", 5) == [time(7), time(12), time(17), time(22)]
    day = date(2026, 12, 2)

    def at(h: int, m: int = 0) -> datetime:
        return datetime(2026, 12, 2, h, m, tzinfo=MSK).astimezone(UTC)

    assert T.slot_now(at(6, 59), "07:00", "24:00", 5, MSK) is None
    assert T.slot_now(at(7), "07:00", "24:00", 5, MSK) == (day, 0)
    assert T.slot_now(at(16, 59), "07:00", "24:00", 5, MSK) == (day, 1)
    assert T.slot_now(at(23, 59), "07:00", "24:00", 5, MSK) == (day, 3)
    assert T.working(at(23, 59), "07:00", "24:00", MSK) and not T.working(at(0, 30), "07:00", "24:00", MSK)


def test_board_lines_link_to_the_cards() -> None:
    now = datetime(2026, 12, 2, 12, 0, tzinfo=MSK)
    text, entities = T.board([T.Line("MONGI", 1, 140, now - timedelta(hours=3, minutes=5),
                                     T.link(-1004456246394, 513))], now, MSK)
    assert text == ("Висящие тикеты (1)\n1. MONGI · Заявка 1 · 140.00 — 3 ч 5 мин\n"
                    "Итого: 1 · 140.00 · депозитов 1\nАктуально на 02.12 12:00")
    assert entities[0]["url"] == "https://t.me/c/4456246394/513"
    assert T.board([], now, MSK)[0] == "Висящие тикеты (0)\nнет\nАктуально на 02.12 12:00"
    ww = T.Line("Favorit", None, 900, now, None, "Aa11", "1881400183")
    text, _ = T.board([ww], now, MSK, kassas=["Favorit"])
    assert text.startswith("Висящие тикеты (1) на Favorit\n")
    assert text.endswith("1. 1881400183 · Заявка Aa11 · 900.00 — <1 мин\nИтого: 1 · 900.00 · выводов 1\n"
                         "Актуально на 02.12 12:00")
    assert T.total([T.Line("A", 1, 100, now, None), ww]) == "Итого: 2 · 1000.00 · депозитов 1 · выводов 1"


def test_board_of_several_kassas_is_one_message() -> None:
    now = datetime(2026, 12, 2, 12, 0, tzinfo=MSK)
    lines = [T.Line("Blade", 2, 200, now, T.link(-1004456246394, 2), None, "22"),
             T.Line("MONGI", 1, 100, now, T.link(-1004456246394, 1), None, "11")]
    text, entities = T.board(lines, now, MSK, kassas=["Mongi", "Monetra", "Blade"])
    assert text == ("Висящие тикеты (1) на Mongi\n1. 11 · Заявка 1 · 100.00 — <1 мин\n"
                    "Итого: 1 · 100.00 · депозитов 1\n\n"
                    "Висящие тикеты (0) на Monetra\nнет\n\n"
                    "Висящие тикеты (1) на Blade\n1. 22 · Заявка 2 · 200.00 — <1 мин\n"
                    "Итого: 1 · 200.00 · депозитов 1\n\nАктуально на 02.12 12:00")
    assert [text[e["offset"]:e["offset"] + e["length"]][:5] for e in entities] == ["1. 11", "1. 22"]
    many = [T.Line("Blade", n, 200, now, None, None, "22") for n in range(300)]
    text, _ = T.board([*many, lines[1]], now, MSK, kassas=["Mongi", "Blade"])
    assert T.units(text) <= T.LIMIT and "на Mongi\n1. 11" in text and "… ещё " in text and "Итого: 300" in text


def test_report() -> None:
    text = T.report(date(2026, 12, 2), {"MONGI": 2, "Blade": 3}, 4, 1, [7200.0], [600.0, 1800.0, 3600.0])
    assert text == ("ОТЧЕТ 02.12.2026\nСоздано на Blade: 3\nСоздано на MONGI: 2\nРешено: 4\nНерешено: 1\n"
                    "Среднее время тикета: 2 ч 0 мин\nСреднее время решения: 30 мин")
