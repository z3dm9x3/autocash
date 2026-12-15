"""CR: receipts of the banks read into the normal form (CR_parse, CR_banks.yaml, D-CR-1).

The texts are what PDFR (pypdf) gives for real receipts of 25.11-05.12.2026 (data/accounts/<Dmitry>/Send), the line
order and the glued labels kept as is; names, phones, accounts and operation ids are replaced.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from autocash.modules.check_reader import CR_parse as P
from autocash.modules.pdf_reader.PDFR_reader import PdfDocument

MSK = timezone(timedelta(hours=3))

TBANK = """25.11.2026  17:03:20
Итого 25 125 ₽
Перевод По номеру телефона
Статус Успешно
25 000 ₽Сумма
Комиссия 125 ₽
Ирина СоколоваОтправитель
Телефон получателя +7 (900) 111-22-33
Получатель Пётр С.
Банк получателя Сбербанк
Идентификатор операции
СБП
B11111111111111A0B111111111
22222
Описание операции Внешний перевод по номеру
телефона +79001112233
Счет списания 408178100000****1111
Служба поддержки fb@tbank.ru
По вопросам зачисления обращайтесь к получателю
Квитанция  № 1-000-000-000-000
"""

SBER = """Операция
Сумма перевода
20000.00  ₽
Комиссия
0.00  ₽
Счёт отправителя
•• 1234
Банк получателя
ОТП Банк
ФИО получателя перевода
Иван Иванович И
Номер операции в СБП
A2222222222222222G10070011910401
Номер телефона получателя
+7 900 222-33-44
Анна Петровна П.
ФИО отправителя
Перевод по СБП
Чек по операции
03 декабря 2026 18:02:58 (МСК)
- - - - - - - - - - - - - - - - - -
"""

RSHB = """Перевод по номеру телефона
через СБП
Исполнен
20000 ₽
04.12.2026, 18:48
Счёт списания
40817...0000
Получатель
Сергей Сергеевич С
Номер телефона получателя
79003334455
Комиссия
0 ₽
Банк получателя
Альфа-Банк
Идентификатор операции в СБП
A3333333333333333B10040011910503
Сообщение
Исполнен
АО "Россельхозбанк"
"""

ORACLE = """Сформирована
25.11.2026 18:35 мск
 Квитанция о переводе по СБП
 Сумма перевода
9 500 RUR
Комиссия
0 RUR
Дата и время перевода
25.11.2026 18:35:03 мск
Номер операции
C000000000000000
Получатель
Олег Олегович О


Номер телефона получателя
+7 (900) 444-55-66
Банк получателя
Озон Банк (Ozon)
Счёт списания
40817810000000000000
Идентификатор операции в СБП
A4444444444444444G10000011900501
Сообщение получателю
Перевод денежных средств
"""


def read(text: str, created: datetime | None = None, name: str = "check.pdf") -> P.Check:
    return P.read(PdfDocument(text, created, ""), name, P.templates())


def test_tbank_glued_labels_fee_total_and_a_split_operation_id() -> None:
    c = read(TBANK, datetime(2026, 11, 25, 17, 3, 34, tzinfo=MSK), "receipt_25.11.2026.pdf")
    assert c.bank == "Т-Банк" and c.file_name == "receipt_25.11.2026.pdf"
    assert c.transfer_at is not None and c.transfer_at.show() == "25.11.2026 17:03:20"
    assert c.amount == P.Money(Decimal(25000), "₽") and c.fee == P.Money(Decimal(125), "₽")
    assert c.total is not None and c.total.show() == "25 125 ₽"
    assert (c.sender_name, c.sender_account, c.sender_bank) == ("Ирина Соколова", "408178100000****1111", "Т-Банк")
    assert (c.receiver_name, c.receiver_phone, c.receiver_bank) == ("Пётр С.", "+79001112233", "Сбербанк")
    assert c.operation_id == "B11111111111111A0B11111111122222"
    assert (c.status, c.final) == ("Успешно", "ok")
    assert c.created_at is not None and c.created_at.show() == "25.11.2026 17:03:34" and c.created_from == "pdf"


def test_sber_values_before_labels_and_a_date_in_words() -> None:
    c = read(SBER, datetime(2026, 12, 3, 18, 3, 3, tzinfo=MSK))
    assert c.bank == "Сбербанк"
    assert c.transfer_at is not None and c.transfer_at.show() == "03.12.2026 18:02:58"
    assert c.amount is not None and c.amount.show() == "20 000 ₽" and c.fee == P.Money(Decimal(0), "₽")
    assert (c.sender_name, c.sender_account, c.sender_bank) == ("Анна Петровна П.", "•• 1234", "Сбербанк")
    assert (c.receiver_name, c.receiver_phone, c.receiver_bank) == ("Иван Иванович И", "+79002223344", "ОТП Банк")
    assert c.operation_id == "A2222222222222222G10070011910401"
    assert (c.status, c.final) == (None, None)  # no status in the receipt: «не указана» (customer 2026-12-11)


def test_rshb_amount_above_the_date_and_utc_metadata_to_msk() -> None:
    c = read(RSHB, datetime(2026, 12, 4, 15, 48, 54, tzinfo=UTC))
    assert c.bank == "Россельхозбанк" and c.sender_bank == "Россельхозбанк"
    assert c.transfer_at is not None and c.transfer_at.show() == "04.12.2026 18:48"  # no seconds in the receipt
    assert c.amount is not None and c.amount.show() == "20 000 ₽"
    assert (c.sender_name, c.sender_account) == (None, "40817...0000")
    assert (c.receiver_name, c.receiver_phone) == ("Сергей Сергеевич С", "+79003334455")
    assert (c.status, c.final) == ("Исполнен", "ok")
    assert c.created_at is not None and c.created_at.show() == "04.12.2026 18:48:54"  # 15:48:54 UTC


def test_an_unknown_bank_by_the_common_rules_and_the_creation_from_the_text() -> None:
    c = read(ORACLE)  # no /CreationDate in the PDF
    assert c.bank is None
    assert c.transfer_at is not None and c.transfer_at.show() == "25.11.2026 18:35:03"
    assert c.amount is not None and c.amount.show() == "9 500 ₽"
    assert (c.receiver_name, c.receiver_phone, c.receiver_bank) == ("Олег Олегович О", "+79004445566",
                                                                    "Озон Банк (Ozon)")
    assert c.sender_account == "40817810000000000000" and c.sender_bank is None
    assert c.operation_id == "A4444444444444444G10000011900501"
    assert c.created_at is not None and c.created_at.show() == "25.11.2026 18:35" and c.created_from == "text"


def test_the_answer_card() -> None:
    text, entities = P.card(read(TBANK, datetime(2026, 11, 25, 17, 3, 34, tzinfo=MSK), "r.pdf")).render()
    assert text.splitlines() == [
        "[CR] 🧾 Чек · Т-Банк",
        "├ файл: r.pdf",
        "├ перевод: 25.11.2026 17:03:20 МСК",
        "├ сумма: 25 000 ₽ · комиссия 125 ₽ · итого 25 125 ₽",
        "├ отправитель: Ирина Соколова · 408178100000****1111 · Т-Банк",
        "├ получатель: Пётр С. · +79001112233 · Сбербанк",
        "├ операция СБП: B11111111111111A0B11111111122222",
        "├ финализация: ✅ Успешно",
        "└ документ создан: 25.11.2026 17:03:34 МСК",
    ]
    code = [text.encode("utf-16-le")[2 * e["offset"]:2 * (e["offset"] + e["length"])].decode("utf-16-le")
            for e in entities if e["_"] == "MessageEntityCode"]
    assert code == ["r.pdf", "25.11.2026 17:03:20", "25 000 ₽", "408178100000****1111", "+79001112233",
                    "B11111111111111A0B11111111122222"]
    sber = P.card(read(SBER)).plain().splitlines()
    assert "├ финализация: не указана" in sber and "└ документ создан: —" in sber
    assert "├ файл: check.pdf" in sber


def test_no_text_and_not_a_check() -> None:
    with pytest.raises(P.CheckError) as e:
        read("  \n ")
    assert e.value.code == "no_text" and "нет текста" in e.value.text
    with pytest.raises(P.CheckError) as e:
        read("Договор оказания услуг\nот 03.12.2026 18:00\nСтороны договорились")
    assert e.value.code == "not_a_check" and "данных чека нет" in e.value.text


def test_a_refused_status_is_a_failure() -> None:
    c = read(TBANK.replace("Статус Успешно", "Статус Операция не выполнена"))
    assert c.final == "fail" and "❌ Операция не выполнена" in P.card(c).plain()


def test_values() -> None:
    assert P.money("19 597,50 ₽") == P.Money(Decimal("19597.50"), "₽")
    assert P.money("9 500 RUR") == P.Money(Decimal(9500), "₽")
    assert P.money("1 000.00 KZT") == P.Money(Decimal("1000.00"), "KZT")
    assert P.money("нет суммы") is None
    assert P.Money(Decimal("19597.5"), "₽").show() == "19 597,50 ₽"
    assert P.phone("+7 (951) 708-78-08") == P.phone("89517087808") == P.phone("9517087808") == "+79517087808"
    assert P.phone("5536") is None
    s = P.stamp("2026-12-03T18:02:58")
    assert s is not None and s.at == datetime(2026, 12, 3, 18, 2, 58, tzinfo=P.MSK) and s.seconds
    assert P.stamp("31.02.2026 10:00") is None  # no such day


def test_the_templates_are_checked(tmp_path: Path) -> None:
    bad = tmp_path / "banks.yaml"
    bad.write_text("banks:\n  - id: x\n    name: X\n    detect: [X]\n    fields:\n      amount: [{label: A, re: B}]\n",
                   "utf-8")
    with pytest.raises(ValueError, match="exactly one"):
        P.templates(bad)
    bad.write_text("common:\n  colour: [label: Цвет]\n", "utf-8")
    with pytest.raises(ValueError, match="unknown fields"):
        P.templates(bad)
    bad.write_text("common:\n  amount: [re: '\\d+']\n", "utf-8")
    with pytest.raises(ValueError, match=r"\(\?P<v>"):
        P.templates(bad)
