"""HTML -> multi-page PDF with PyMuPDF's Story API (no browser, no network access).

Every piece of user or document text must be escaped by the caller (`esc`): the HTML
is built from our own templates only. Story renders no scripts and fetches nothing.
"""

from __future__ import annotations

import html
import io
from collections.abc import Iterable
from datetime import date
from typing import Any

import pymupdf

from app.core.errors import AppError, ErrorCode
from app.core.logging import get_logger

logger = get_logger(__name__)

# PyMuPDF ships no usable type information (same approach as app/documents/pdf.py).
_pdf: Any = pymupdf

CSS = """
* { font-family: sans-serif; }
body { font-size: 9.5pt; line-height: 1.35; color: #1f2937; }
h1 { font-size: 18pt; margin: 0 0 4pt 0; color: #111827; }
h2 { font-size: 12.5pt; margin: 14pt 0 4pt 0; color: #111827; border-bottom: 1px solid #d1d5db; }
h3 { font-size: 10.5pt; margin: 8pt 0 2pt 0; color: #111827; }
p { margin: 0 0 4pt 0; }
.muted { color: #6b7280; font-size: 8.5pt; }
.note { color: #374151; font-size: 8.5pt; background-color: #f3f4f6; padding: 4pt; }
.score { font-size: 22pt; font-weight: bold; color: #111827; }
table { border-collapse: collapse; width: 100%; margin: 2pt 0 6pt 0; }
th { text-align: left; background-color: #f3f4f6; font-size: 8.5pt; }
th, td { border: 1px solid #e5e7eb; padding: 3pt; vertical-align: top; }
ul { margin: 0 0 4pt 12pt; padding: 0; }
li { margin: 0 0 1pt 0; }
"""


class ReportError(AppError):
    status_code = 500
    code = ErrorCode.REPORT_FAILED


def esc(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def bullets(items: Iterable[object]) -> str:
    rows = "".join(f"<li>{esc(i)}</li>" for i in items if i)
    return f"<ul>{rows}</ul>" if rows else ""


def table(headers: list[str], rows: list[list[object]]) -> str:
    head = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in row) + "</tr>" for row in rows)
    return f"<table><tr>{head}</tr>{body}</table>"


def render_pdf(title: str, body_html: str, *, subtitle: str | None = None) -> bytes:
    """Render a report; any failure becomes a safe REPORT_FAILED error."""
    header = f"<h1>{esc(title)}</h1>"
    if subtitle:
        header += f'<p class="muted">{esc(subtitle)}</p>'
    document = f"<body>{header}{body_html}</body>"
    try:
        story = _pdf.Story(html=document, user_css=CSS)
        buffer = io.BytesIO()
        writer = _pdf.DocumentWriter(buffer)
        page = _pdf.paper_rect("a4")
        area = _pdf.Rect(page.x0 + 48, page.y0 + 48, page.x1 - 48, page.y1 - 56)
        more = True
        pages = 0
        while more:
            device = writer.begin_page(page)
            more, _ = story.place(area)
            story.draw(device)
            writer.end_page()
            pages += 1
            if pages > 200:
                raise RuntimeError("report too long")
        writer.close()
        return _number_pages(buffer.getvalue(), title)
    except Exception as exc:
        logger.exception("report_render_failed", error_type=type(exc).__name__)
        raise ReportError("The report could not be generated. Please try again.") from exc


def _number_pages(data: bytes, title: str) -> bytes:
    doc = _pdf.open(stream=data, filetype="pdf")
    total = doc.page_count
    for index, page in enumerate(doc):
        footer = (
            f"{title[:60]}  ·  generated {date.today().isoformat()}  ·  page {index + 1} of {total}"
        )
        page.insert_text((48, page.rect.height - 28), footer, fontsize=7.5, color=(0.42, 0.45, 0.5))
    doc.set_metadata(
        {"title": title[:200], "creator": "AI Placement Analyzer", "producer": "PyMuPDF"}
    )
    out: bytes = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return out
