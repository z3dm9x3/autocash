"""A minimal text PDF for tests (Helvetica, latin letters and digits): PDFR and its callers use it."""

from __future__ import annotations


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", r"\(").replace(")", r"\)")


def make_pdf(lines: list[str], *, created: str | None = None) -> bytes:
    """`created`: the metadata /CreationDate as PDF writes it (D:20261204154854Z, D:20261125172306+03'00')."""
    stream = "BT /F1 11 Tf 20 800 Td 14 TL " + " ".join(f"({_esc(x)}) Tj T*" for x in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    if created is not None:
        objects.append(f"<< /CreationDate ({_esc(created)}) /Producer (PDFR test) >>")
    out, offsets = "%PDF-1.4\n", []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out.encode("latin-1")))
        out += f"{i} 0 obj\n{body}\nendobj\n"
    xref = len(out.encode("latin-1"))
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offsets)
    info = f" /Info {len(objects)} 0 R" if created is not None else ""
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R{info} >>\nstartxref\n{xref}\n%%EOF\n"
    return out.encode("latin-1")
