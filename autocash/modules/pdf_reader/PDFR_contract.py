"""PDFR: the contract for other modules (TZ-15, D-ARCH-4) - PDF to text and to a document (D-PDFR-1, D-CR-1)."""

from autocash.modules.pdf_reader.PDFR_reader import PdfDocument, PdfError, to_document, to_text

__all__ = ["PdfDocument", "PdfError", "to_document", "to_text"]
