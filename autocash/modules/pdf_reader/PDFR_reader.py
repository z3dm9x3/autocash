"""PDFR - PDF Reader: a PDF in, its text out (customer 2026-12-03, D-PDFR-1).

It does not think: no amounts, dates or requisites are looked for here - the caller reads the text. The work is
CPU-bound (А-7): it runs in a worker thread, bounded by the size of the file, the number of pages and a timeout.
A PDF without a text layer (a scan) gives an empty string; a broken or locked one raises PdfError.
"""

from __future__ import annotations

import asyncio
import io
import logging
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PyPdfError

logging.getLogger("pypdf").setLevel(logging.ERROR)  # malformed files of banks warn a lot; the result is what counts

MAX_BYTES = 5_000_000  # a receipt is tens of kilobytes; more is not a receipt
MAX_PAGES = 5
TIMEOUT_S = 10.0


class PdfError(Exception):
    """The file is not a readable PDF (broken, locked, too big, too slow)."""


def pdf_text(data: bytes, *, max_pages: int = MAX_PAGES) -> str:
    """The text of the first `max_pages` pages, the pages joined by a line feed."""
    if len(data) > MAX_BYTES:
        raise PdfError(f"the file is {len(data)} bytes, more than {MAX_BYTES}")
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted and not reader.decrypt(""):
            raise PdfError("the PDF is locked with a password")
        pages = [page.extract_text() or "" for page in reader.pages[:max_pages]]
    except PdfError:
        raise
    except (PyPdfError, ValueError, KeyError, TypeError, AttributeError, IndexError, OSError) as exc:
        raise PdfError(f"not a readable PDF: {exc!r}") from exc
    return "\n".join(p.strip() for p in pages if p.strip())


async def to_text(source: bytes | str | Path, *, max_pages: int = MAX_PAGES, timeout_s: float = TIMEOUT_S) -> str:
    """The text of a PDF given as bytes or as a path, off the event loop."""
    data = source if isinstance(source, bytes) else await asyncio.to_thread(Path(source).read_bytes)
    try:
        return await asyncio.wait_for(asyncio.to_thread(pdf_text, data, max_pages=max_pages), timeout_s)
    except TimeoutError as exc:
        raise PdfError(f"reading took longer than {timeout_s:g} s") from exc
