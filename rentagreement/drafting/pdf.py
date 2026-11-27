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


def prepend_pdf(cover: bytes, document: bytes) -> bytes:
    """Place e.g. an e-stamp certificate before the agreement pages."""
    writer = PdfWriter()
    for source in (cover, document):
        for page in PdfReader(io.BytesIO(source)).pages:
            writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
