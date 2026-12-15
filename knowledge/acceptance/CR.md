# CR — Check Reader: критерии приёмки (D-CR-1, 2026-12-14)

| Критерий (заказчик 11.12 и 14.12) | Тест |
|---|---|
| `/cr check` ответом на PDF-чек — содержимое чека ответом на команду через Outbox | `CR_test_module.py::test_the_receipt_in_the_normal_form_in_reply_to_the_command` |
| Поля: имя файла, дата и время перевода, сумма, отправитель, получатель, финализация, дата создания документа | `CR_test_parse.py::test_tbank_…`, `test_sber_…`, `test_rshb_…`, `test_the_answer_card` |
| Дата создания — из документа (метаданные PDF), не из файла; UTC → МСК; без метаданных — из текста | `CR_test_parse.py::test_rshb_amount_above_the_date_and_utc_metadata_to_msk`, `test_an_unknown_bank_…`; `PDFR_test_reader.py::test_the_document_gives_its_creation_time_and_producer` |
| Финализация без статуса — «не указана» | `CR_test_parse.py::test_sber_…`, `test_the_answer_card` |
| Ошибка, если данных нет: нет ответа на сообщение, нет PDF, скан без текста, не чек, битый PDF | `CR_test_module.py::test_the_errors_are_answered`; `CR_test_parse.py::test_no_text_and_not_a_check` |
| Права manager+; другим — ничего в чат, отказ в logs | `CR_test_module.py::test_only_managers_and_higher` |
| Работает везде (в т. ч. в нечитаемой группе) | `CR_test_module.py` — группа без роли (`other`, не читается) |
| Шаблоны банков в конфиге (П-2), проверка файла | `CR_test_parse.py::test_the_templates_are_checked`; `CR_test_module.py` — `banks_file` |
| Неизвестный банк читается общими правилами | `CR_test_parse.py::test_an_unknown_bank_by_the_common_rules_and_the_creation_from_the_text` |

Проверка на живых данных (2026-12-14): 7 реальных чеков из `data\accounts\<Dmitry>\Send` разобраны полностью
(Т-Банк ×2, Сбербанк ×2, Россельхоз ×2, квитанция СБП Oracle BI ×1); `20261125.pdf` (картинка) — «в PDF нет текста».
ruff, mypy — чисто; `pytest autocash/modules/check_reader autocash/modules/pdf_reader autocash/modules/autosup/AS_tests/AS_test_search.py` — зелёные.
