"""PDFR - PDF Reader: a PDF in, its text out (customer 2026-12-03, D-PDFR-1).

It does not think: no amounts, dates or requisites are looked for here - the caller reads the text. The work is
CPU-bound (А-7): it runs in a worker thread, bounded by the size of the file, the number of pages and a timeout.
A PDF without a text layer (a scan) gives an empty string; a broken or locked one raises PdfError.

`pdf_document` / `to_document` give also what the file says about itself: the time it was created (the metadata
`/CreationDate`, not the time of the file on a disk) and its producer (Check Reader, D-CR-1).
"""

from __future__ import annotations

import asyncio
import io
import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from pypdf import PdfReader
from pypdf.errors import PyPdfError

logging.getLogger("pypdf").setLevel(logging.ERROR)  # malformed files of banks warn a lot; the result is what counts

MAX_BYTES = 5_000_000  # a receipt is tens of kilobytes; more is not a receipt
MAX_PAGES = 5
TIMEOUT_S = 10.0


class PdfError(Exception):
    """The file is not a readable PDF (broken, locked, too big, too slow)."""


@dataclass(frozen=True, slots=True)
class PdfDocument:
    text: str
    created: datetime | None = None  # /CreationDate of the document; aware when the PDF gives the offset
    producer: str = ""  # /Producer and /Creator joined: the program that made the PDF


def pdf_document(data: bytes, *, max_pages: int = MAX_PAGES) -> PdfDocument:
    """The text of the first `max_pages` pages (joined by a line feed) and the metadata of the document."""
    if len(data) > MAX_BYTES:
        raise PdfError(f"the file is {len(data)} bytes, more than {MAX_BYTES}")
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted and not reader.decrypt(""):
            raise PdfError("the PDF is locked with a password")
        pages = [page.extract_text() or "" for page in reader.pages[:max_pages]]
        meta = _meta(reader)
    except PdfError:
        raise
    except (PyPdfError, ValueError, KeyError, TypeError, AttributeError, IndexError, OSError) as exc:
        raise PdfError(f"not a readable PDF: {exc!r}") from exc
    return PdfDocument("\n".join(p.strip() for p in pages if p.strip()), *meta)


def _meta(reader: PdfReader) -> tuple[datetime | None, str]:
    """(creation time, producer); broken metadata is no metadata - the text still counts."""
    try:
        info: Any = reader.metadata
    except (PyPdfError, ValueError, KeyError, TypeError, AttributeError):
        return None, ""
    if info is None:
        return None, ""
    try:
        created = info.creation_date
    except (ValueError, TypeError, AttributeError):  # a date pypdf can not parse
        created = None
    producer = " / ".join(str(info.get(k) or "").strip() for k in ("/Producer", "/Creator") if info.get(k))
    return (created if isinstance(created, datetime) else None), producer


def pdf_text(data: bytes, *, max_pages: int = MAX_PAGES) -> str:
    """The text of the first `max_pages` pages, the pages joined by a line feed."""
    return pdf_document(data, max_pages=max_pages).text


async def to_document(source: bytes | str | Path, *, max_pages: int = MAX_PAGES,
                      timeout_s: float = TIMEOUT_S) -> PdfDocument:
    """`pdf_document` of a PDF given as bytes or as a path, off the event loop."""
    data = source if isinstance(source, bytes) else await asyncio.to_thread(Path(source).read_bytes)
    try:
        return await asyncio.wait_for(asyncio.to_thread(pdf_document, data, max_pages=max_pages), timeout_s)
    except TimeoutError as exc:
        raise PdfError(f"reading took longer than {timeout_s:g} s") from exc


async def to_text(source: bytes | str | Path, *, max_pages: int = MAX_PAGES, timeout_s: float = TIMEOUT_S) -> str:
    """The text of a PDF given as bytes or as a path, off the event loop."""
    return (await to_document(source, max_pages=max_pages, timeout_s=timeout_s)).text
