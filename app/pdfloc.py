"""Locate evidence on rendered PDF pages (PyMuPDF): page.search_for() boxes for sentences, image rects for figures,
and page rendering with highlight boxes for /api/docs/{id}/page/{n}.png."""
from __future__ import annotations

import re
import threading
from collections import OrderedDict
from pathlib import Path

from . import config

_docs: OrderedDict = OrderedDict()
_lock = threading.Lock()


def _open(path: str):
    import pymupdf

    p = Path(path)
    if not p.is_absolute():
        p = config.ROOT / p
    key = str(p)
    with _lock:
        if key in _docs:
            _docs.move_to_end(key)
            return _docs[key]
        doc = pymupdf.open(key)
        _docs[key] = doc
        while len(_docs) > 8:
            _docs.popitem(last=False)[1].close()
        return doc


def is_pdf(source_path: str | None) -> bool:
    return bool(source_path) and str(source_path).lower().endswith(".pdf")


def _rects(page, needle: str):
    try:
        return page.search_for(needle)
    except Exception:
        return []


def find_text_boxes(source_path: str, page_no: int, text: str) -> dict:
    """Boxes [x0, y0, x1, y1] (PDF points) of `text` on page `page_no` (1-based). Long sentences that are not found
    verbatim are located piecewise (runs of ~6 words). Returns {page, boxes, page_size, method}."""
    out = {"page": page_no, "boxes": [], "page_size": None, "method": None}
    if not is_pdf(source_path) or not page_no:
        return out
    try:
        doc = _open(source_path)
        page = doc[page_no - 1]
    except Exception:
        return out
    out["page_size"] = [round(page.rect.width, 1), round(page.rect.height, 1)]
    if len(page.get_text().strip()) < config.SCANNED_PAGE_MAX_CHARS:
        out["method"] = "scanned page (no text layer)"
        return out
    t = re.sub(r"\s+", " ", text).strip()
    rects = _rects(page, t)
    method = "exact"
    if not rects:
        words = t.split()
        rects = []
        for i in range(0, len(words), 6):
            piece = " ".join(words[i:i + 6])
            if len(piece) >= 8:
                rects += _rects(page, piece)
        method = "piecewise"
    out["boxes"] = [[round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1)] for r in rects]
    out["method"] = method if rects else "not found"
    return out


def figure_box(source_path: str, page_no: int, ordinal: int) -> dict:
    """Rect of the ordinal-th (0-based) figure-sized image on the page."""
    out = {"page": page_no, "boxes": [], "page_size": None, "method": "figure"}
    if not is_pdf(source_path) or not page_no:
        return out
    try:
        doc = _open(source_path)
        page = doc[page_no - 1]
        out["page_size"] = [round(page.rect.width, 1), round(page.rect.height, 1)]
        rects = []
        for img in page.get_images(full=True):
            if img[2] >= config.MIN_IMAGE_PX and img[3] >= config.MIN_IMAGE_PX:
                rects += list(page.get_image_rects(img[0]))[:1]
        if 0 <= ordinal < len(rects):
            r = rects[ordinal]
            out["boxes"] = [[round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1)]]
    except Exception:
        pass
    return out


def render_page(source_path: str, page_no: int, boxes: list[list[float]] | None = None, dpi: int = 110) -> bytes:
    """PNG of a PDF page with translucent highlight boxes drawn (the source file is never modified)."""
    import pymupdf

    src = _open(source_path)
    doc = pymupdf.open()
    doc.insert_pdf(src, from_page=page_no - 1, to_page=page_no - 1)
    page = doc[0]
    for b in boxes or []:
        r = pymupdf.Rect(*b)
        annot = page.add_rect_annot(r)
        annot.set_colors(stroke=(0.95, 0.6, 0.0), fill=(1.0, 0.85, 0.0))
        annot.set_opacity(0.35)
        annot.update()
    png = page.get_pixmap(dpi=dpi).tobytes("png")
    doc.close()
    return png


def page_count(source_path: str) -> int:
    try:
        return len(_open(source_path))
    except Exception:
        return 0


def page_sizes(source_path: str) -> list[list[float]]:
    """[[width, height], ...] in PDF points for every page (for client-side highlight overlays)."""
    try:
        return [[round(p.rect.width, 2), round(p.rect.height, 2)] for p in _open(source_path)]
    except Exception:
        return []
