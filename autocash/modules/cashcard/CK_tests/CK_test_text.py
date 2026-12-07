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
    assert T.card(card("failcheck")) == ("MelID: 1881400183\nTGID: 8955323130 @khazanov_v\nУспешных депозитов: 3\n"
                                         "Касса: Pulpy\nЗаявка: 1508714\nСумма: 2003.00\nПричина: Укажите причину")
    assert T.card(card("failcheck", "Прислал не тот чек")).endswith("\nПричина: Прислал не тот чек")


def test_card_sup_has_no_deposits_and_no_word_reason() -> None:
    assert T.card(card("sup")) == ("MelID: 1881400183\nTGID: 8955323130 @khazanov_v\nКасса: Pulpy\nЗаявка: 1508714\n"
                                   "Сумма: 2003.00")
    assert T.card(card("sup", "оплата на другой банк")).endswith("Сумма: 2003.00\nоплата на другой банк")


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
    assert text == "Висящие тикеты (1) на 02.12 12:00:\n1. MONGI · Заявка 1 · 140.00 — 3 ч 5 мин"
    assert entities[0]["url"] == "https://t.me/c/4456246394/513"
    assert T.board([], now, MSK)[0].endswith(":\nнет")


def test_report() -> None:
    text = T.report(date(2026, 12, 2), {"MONGI": 2, "Blade": 3}, 4, 1, [7200.0], [600.0, 1800.0, 3600.0])
    assert text == ("ОТЧЕТ 02.12.2026\nСоздано на Blade: 3\nСоздано на MONGI: 2\nРешено: 4\nНерешено: 1\n"
                    "Среднее время тикета: 2 ч 0 мин\nСреднее время решения: 30 мин")
