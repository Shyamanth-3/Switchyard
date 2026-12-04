"""Page images with evidence highlighted."""

from pathlib import Path

import pymupdf

from procurement_core.schemas.common import Evidence


def render_highlight(pdf: Path, page: int, evidence: list[Evidence], output: Path) -> None:
    """Render a 1-based page. The caller supplies evidence for this PDF's document ID."""
    with pymupdf.open(pdf) as document:
        if not document.is_pdf:
            raise ValueError("highlighting requires a PDF")
        if not 1 <= page <= document.page_count:
            raise ValueError(f"page must be between 1 and {document.page_count}")
        source_page = document[page - 1]
        for item in evidence:
            pages = [item.page] if item.page else (item.table_ref.pages if item.table_ref else [])
            if not item.verified or page not in pages:
                continue
            if item.bbox is not None and len(pages) == 1:
                box = item.bbox
                rectangles = [pymupdf.Rect(box.x0, box.y0, box.x1, box.y1)]
            else:
                rectangles = source_page.search_for(" ".join(item.quote.split()))
            for rectangle in rectangles:
                source_page.draw_rect(rectangle, color=(0.82, 0.36, 0), width=1.5)
        png = source_page.get_pixmap(matrix=pymupdf.Matrix(2, 2)).tobytes("png")
    output.write_bytes(png)
