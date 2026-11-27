"""PDF rendering (WeasyPrint, free and local) and small pypdf helpers."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Protocol

from pypdf import PdfReader, PdfWriter

from rentagreement.errors import ConfigurationError


class PdfRenderer(Protocol):
    def __call__(self, html: str) -> bytes: ...


class WeasyPrintRenderer:
    """Free, local HTML->PDF. Needs Pango + Devanagari fonts (bundled in the Docker image)."""

    def __init__(self, base_dir: Path) -> None:
        self._base_url = str(base_dir)

    def __call__(self, html: str) -> bytes:
        try:
            from weasyprint import HTML
        except (ImportError, OSError) as exc:
            raise ConfigurationError(
                f"WeasyPrint is unavailable ({exc}); run inside the Docker image"
            ) from exc
        return HTML(string=html, base_url=self._base_url).write_pdf()  # type: ignore[no-any-return]


def page_count(pdf: bytes) -> int:
    return len(PdfReader(io.BytesIO(pdf)).pages)


def concat_pdfs(*documents: bytes) -> bytes:
    """Join PDFs in order, e.g. e-stamp certificate + agreement + signature certificate."""
    writer = PdfWriter()
    for source in documents:
        for page in PdfReader(io.BytesIO(source)).pages:
            writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
