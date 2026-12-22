"""Reading PDFs with pypdfium2 (Apache/BSD). Not PyMuPDF: it is AGPL, which the desktop app could not ship under."""

from __future__ import annotations

from pathlib import Path


def page_count(pdf: bytes) -> int:
    import pypdfium2

    doc = pypdfium2.PdfDocument(pdf)
    try:
        return len(doc)
    finally:
        doc.close()


def text(source: Path | bytes) -> str:
    import pypdfium2

    doc = pypdfium2.PdfDocument(source)
    try:
        pages = []
        for page in doc:
            tp = page.get_textpage()
            pages.append(tp.get_text_range())
            tp.close()
            page.close()
        return "\n".join(pages).replace("\r\n", "\n").strip()
    finally:
        doc.close()
