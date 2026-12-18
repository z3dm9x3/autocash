# PDFR — PDF Reader (`modules/pdf_reader/`, D-PDFR-1)

Библиотека-конвертер, не модуль конвейера (нет подписок, команд, таблиц; в конфиг не включается). PDF → текст (pypdf), «сам не думает»: суммы и реквизиты ищет вызывающий.

**Вызов:** `PDFR_contract.py`: `to_text(path_or_bytes)`, `to_document(...)` → `PdfDocument` (`text`, `created` из `/CreationDate`, `producer`), `PdfError`. Первые 5 страниц; работа вне event loop.
**Кто пользуется:** AS 1.0, Check Reader.
**Файлы:** `PDFR_reader.py`, `PDFR_contract.py`, `PDFR_readme.md`.
