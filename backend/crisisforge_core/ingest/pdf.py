"""PDF text extraction with word positions, and page rendering.

Coordinates: every box is in PDF *points* (1/72 inch) with the origin at the TOP-LEFT of the page and y
increasing downwards, the same orientation as a rendered image. A box can therefore be drawn on the page
image by multiplying by the render scale. (Raw PDF coordinates have the origin at the bottom-left; that
flip is handled by pdfplumber, and tests verify the result against rendered pixels.)
"""

from __future__ import annotations

import importlib.metadata as metadata
import io
import threading
from dataclasses import dataclass
from pathlib import Path

import pdfplumber
import pypdfium2 as pdfium


class IngestError(ValueError):
    """The file is not a readable PDF."""


EXTRACTOR = f"pdfplumber {metadata.version('pdfplumber')} + pypdfium2 {metadata.version('pypdfium2')}"

# pypdfium2 wraps a C library that is not thread-safe; FastAPI serves sync endpoints from a thread pool.
_PDFIUM_LOCK = threading.Lock()


@dataclass(frozen=True)
class Word:
    idx: int  # position in reading order on its page
    text: str
    x0: float
    top: float
    x1: float
    bottom: float


@dataclass
class PageData:
    page_no: int  # 1-based, equal to the page number a reader counts in the PDF viewer
    width: float
    height: float
    rotation: int
    text: str
    words: list[Word]
    n_images: int
    n_graphics: int  # vector lines, rectangles and curves (table borders, flowcharts, vector maps)


def extract_pages(pdf_path: Path) -> list[PageData]:
    """Extract text, word boxes and image counts for every page."""
    pages: list[PageData] = []
    try:
        with pdfplumber.open(pdf_path) as pdf:
            if not pdf.pages:
                raise IngestError("the PDF has no pages")
            for page_no, page in enumerate(pdf.pages, start=1):
                raw = page.extract_words(x_tolerance=1.5, y_tolerance=3, keep_blank_chars=False, use_text_flow=False)
                words = [Word(idx=i, text=w["text"], x0=round(float(w["x0"]), 2), top=round(float(w["top"]), 2),
                              x1=round(float(w["x1"]), 2), bottom=round(float(w["bottom"]), 2))
                         for i, w in enumerate(raw)]
                pages.append(PageData(page_no=page_no, width=round(float(page.width), 2),
                                      height=round(float(page.height), 2), rotation=int(page.rotation or 0),
                                      text=page.extract_text() or "", words=words, n_images=len(page.images),
                                      n_graphics=len(page.lines) + len(page.rects) + len(page.curves)))
    except IngestError:
        raise
    except Exception as exc:  # pdfminer raises many unrelated types for damaged files
        raise IngestError(f"could not read the PDF: {type(exc).__name__}: {exc}"[:300]) from exc
    return pages


def render_page_png(pdf_path: Path, page_no: int, scale: float = 2.0) -> bytes:
    """Render one page to PNG. scale=2 is 144 dpi (a US-letter page becomes 1224 x 1584 px)."""
    with _PDFIUM_LOCK:
        document = pdfium.PdfDocument(str(pdf_path))
        try:
            if not 1 <= page_no <= len(document):
                raise IndexError(f"page {page_no} out of range 1..{len(document)}")
            image = document[page_no - 1].render(scale=scale).to_pil().convert("RGB")
        finally:
            document.close()
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
