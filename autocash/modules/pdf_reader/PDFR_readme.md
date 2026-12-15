# PDFR — PDF Reader

Конвертер: на вход PDF-файл, на выход его текст. Сам ничего не ищет и не решает: суммы, даты и реквизиты в тексте ищет тот, кто его вызвал (заказчик 2026-12-03, D-PDFR-1).

Это не модуль конвейера: подписок, команд, таблиц и сообщений в Telegram нет, в `modules` конфига его включать не нужно. Это библиотека, которую вызывают другие модули.

## Как вызвать

```python
from autocash.modules.pdf_reader import PDFR_reader

text = await PDFR_reader.to_text(path_or_bytes)   # str; PdfError — файл не читается
text = PDFR_reader.pdf_text(data)                   # то же синхронно (для потоков и тестов)
doc = await PDFR_reader.to_document(path_or_bytes)  # PdfDocument: text, created, producer (D-CR-1)
```

- `created` — дата создания документа из метаданных PDF (`/CreationDate`), а не дата файла на диске; с поясом, если он
  есть в PDF; нет метаданных — `None`. `producer` — `/Producer` и `/Creator` через « / ».

- Страницы склеиваются переводом строки; читаются первые `MAX_PAGES` (5).
- Работа в отдельном потоке (А-7), не дольше `TIMEOUT_S` (10 с); файл больше `MAX_BYTES` (5 МБ) не читается.
- PDF без текстового слоя (скан, картинка) даёт пустую строку.
- Битый файл или файл с паролем — `PdfError`.

## Кто пользуется

- **Check Reader** (`check_reader/CR_parse.py`, D-CR-1): нормальная форма чека; по T-2 — единственный, кто читает чеки.
- **Autosup** (`autosup/AS_receipt.py`, D-AS-26): чек игрока скачивается аккаунтом диалога (`Services.download`, `urgent=True`), PDFR даёт текст, Autosup ищет в нём сумму, время и реквизит и сравнивает с заявками игрока.

## Зависимости

`pypdf` (чистый Python, без системных библиотек) — в `requirements.txt`. От ядра ничего.

## Файлы

| Файл | Что |
|---|---|
| `PDFR_reader.py` | `pdf_text`, `to_text`, `pdf_document`, `to_document`, `PdfDocument`, `PdfError` |
| `PDFR_tests/PDFR_make.py` | минимальный текстовый PDF для тестов (латиница и цифры; `created` — `/CreationDate`) |
| `PDFR_tests/PDFR_test_reader.py` | текст, путь и байты, битый и слишком большой файл, PDF без текста |

Тесты: `timeout 120 python -m pytest -q autocash/modules/pdf_reader`.

## Контракт (ТЗ-15, D-ARCH-4)

Другие модули импортируют у этого модуля только `PDFR_contract.py`: `to_text`, `to_document`, `PdfDocument`, `PdfError`.
