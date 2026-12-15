"""PDFR: a PDF in, its text out; broken files raise PdfError; a path works as bytes do."""

from __future__ import annotations

from pathlib import Path

import pytest

from autocash.modules.pdf_reader.PDFR_reader import MAX_BYTES, PdfError, pdf_text, to_text
from autocash.modules.pdf_reader.PDFR_tests.PDFR_make import make_pdf


def test_the_text_of_a_pdf() -> None:
    text = pdf_text(make_pdf(["Summa 1 000 RUB", "03.12.2026 16:28:55", "Phone +7 (978) 571-50-73"]))
    assert "Summa 1 000 RUB" in text and "03.12.2026 16:28:55" in text and "571-50-73" in text


async def test_a_path_and_bytes_give_the_same_text(tmp_path: Path) -> None:
    data = make_pdf(["Card **** 5078", "Amount 100.43"])
    file = tmp_path / "receipt.pdf"
    file.write_bytes(data)
    assert await to_text(file) == await to_text(data) == pdf_text(data)


def test_not_a_pdf_and_too_big_raise() -> None:
    with pytest.raises(PdfError):
        pdf_text(b"this is not a pdf at all")
    with pytest.raises(PdfError):
        pdf_text(b"%PDF-1.4\n" + b"0" * (MAX_BYTES + 1))


def test_a_pdf_without_text_is_empty() -> None:
    assert pdf_text(make_pdf([])) == ""


def test_the_document_gives_its_creation_time_and_producer() -> None:
    from datetime import UTC, datetime, timedelta, timezone

    from autocash.modules.pdf_reader.PDFR_reader import pdf_document

    utc = pdf_document(make_pdf(["Summa 100 RUB"], created="D:20261204154854Z"))
    assert utc.created == datetime(2026, 12, 4, 15, 48, 54, tzinfo=UTC) and utc.producer == "PDFR test"
    msk = pdf_document(make_pdf(["Summa 100 RUB"], created="D:20261125172306+03'00'"))
    assert msk.created == datetime(2026, 11, 25, 17, 23, 6, tzinfo=timezone(timedelta(hours=3)))
    bare = pdf_document(make_pdf(["Summa 100 RUB"]))
    assert bare.created is None and bare.producer == "" and bare.text == "Summa 100 RUB"
