"""PyMuPDF-based extraction for native-text PDFs."""
from __future__ import annotations

import logging
import re
from pathlib import Path

import pymupdf

from backend.parsing.dataset import split_roles
from backend.schemas import ElementType, ExtractedElement, PageContent

logger = logging.getLogger(__name__)

RECORD_ID_RE = re.compile(r"\b[A-Z]{2,4}-\d{8}-\d{2}[A-Z]?\b")


class PDFParseError(RuntimeError):
    pass


def _bbox(r) -> tuple[float, float, float, float]:
    return (round(r[0], 2), round(r[1], 2), round(r[2], 2), round(r[3], 2))


class PyMuPDFParser:
    name = "pymupdf"

    def __init__(self, page_index: dict[tuple[str, int], dict] | None = None):
        self.page_index = page_index or {}

    def open(self, pdf_path: Path) -> pymupdf.Document:
        pdf_path = Path(pdf_path)
        if not pdf_path.is_file():
            raise PDFParseError(f"PDF not found: {pdf_path}")
        try:
            doc = pymupdf.open(pdf_path)
        except Exception as e:  # pymupdf raises FileDataError etc.
            raise PDFParseError(f"Cannot open PDF {pdf_path.name}: {e}") from e
        if doc.page_count == 0:
            raise PDFParseError(f"PDF has no pages: {pdf_path.name}")
        return doc

    def parse_page(self, pdf_path: Path, page_number: int) -> PageContent:
        """page_number is 1-based (the physical page, as cited)."""
        pdf_path = Path(pdf_path)
        with self.open(pdf_path) as doc:
            if not 1 <= page_number <= doc.page_count:
                raise PDFParseError(
                    f"{pdf_path.name} has {doc.page_count} pages; requested {page_number}"
                )
            return self._parse(doc[page_number - 1], pdf_path.name, page_number)

    def _parse(self, page: pymupdf.Page, source_file: str, page_number: int) -> PageContent:
        meta = self.page_index.get((source_file, page_number), {})
        page_record_ids = [r for r in (meta.get("record_ids") or "").split(";") if r]
        common = dict(
            source_file=source_file,
            page_number=page_number,
            date=meta.get("date") or None,
            department=meta.get("department") or None,
            access_roles=split_roles(meta.get("access_roles")),
        )
        elements: list[ExtractedElement] = []
        char_count = 0

        tables = page.find_tables().tables
        table_rects = [pymupdf.Rect(t.bbox) for t in tables]

        for x0, y0, x1, y1, text, block_no, block_type in page.get_text("blocks"):
            if block_type != 0 or not text.strip():
                continue
            char_count += len(text)
            inside = any(pymupdf.Rect(x0, y0, x1, y1).intersects(r) for r in table_rects)
            # prefer IDs the page index declares; fall back to the generic pattern
            rid = next((r for r in page_record_ids if r in text), None)
            if rid is None and (m := RECORD_ID_RE.search(text)):
                rid = m.group(0)
            elements.append(
                ExtractedElement(
                    **common,
                    element_type=ElementType.TEXT,
                    text=text.strip(),
                    bounding_box=_bbox((x0, y0, x1, y1)),
                    record_id=rid,
                    metadata={"block_no": block_no, "inside_table": inside,
                              "page_record_ids": page_record_ids},
                )
            )
        for i, t in enumerate(tables):
            rows = t.extract()
            elements.append(
                ExtractedElement(
                    **common,
                    element_type=ElementType.TABLE,
                    text="\n".join(" | ".join(c or "" for c in row) for row in rows),
                    bounding_box=_bbox(t.bbox),
                    metadata={"table_index": i, "rows": rows, "n_rows": len(rows),
                              "n_cols": t.col_count},
                )
            )
        images = page.get_image_info()
        for i, im in enumerate(images):
            elements.append(
                ExtractedElement(
                    **common,
                    element_type=ElementType.IMAGE,
                    bounding_box=_bbox(im["bbox"]),
                    metadata={"image_index": i, "width": im.get("width"),
                              "height": im.get("height"), "description": None},
                )
            )
        return PageContent(
            source_file=source_file,
            page_number=page_number,
            width=page.rect.width,
            height=page.rect.height,
            char_count=char_count,
            has_tables=bool(tables),
            has_images=bool(images),
            elements=elements,
        )


def get_parser(backend: str, page_index=None):
    """Parser factory. 'auto' = PyMuPDF for now; Docling is wired in Stage 2."""
    if backend in ("auto", "pymupdf"):
        return PyMuPDFParser(page_index)
    if backend == "docling":
        raise NotImplementedError(
            "Docling backend is planned for Stage 2 (complex tables). "
            "Use PARSER_BACKEND=pymupdf or auto."
        )
    raise ValueError(f"Unknown PARSER_BACKEND: {backend}")
