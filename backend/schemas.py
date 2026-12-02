"""Standardised extraction schema shared by all parsers (PyMuPDF now, Docling later)."""
from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

BBox = tuple[float, float, float, float]  # PDF points: x0, y0, x1, y1 (top-left origin)


class ElementType(str, Enum):
    TEXT = "text"
    TABLE = "table"
    IMAGE = "image"


class Provenance(str, Enum):
    """What kind of text an indexed unit is. Only VERBATIM_TEXT may be quoted as-is."""

    VERBATIM_TEXT = "verbatim_text"            # exact text from the PDF text layer
    STRUCTURED_TABLE = "structured_table"      # original table cells + cell coordinates
    RECONSTRUCTED_TEXT = "reconstructed_text"  # sentence derived from table/KPI cells
    OCR_TEXT = "ocr_text"
    IMAGE_DESCRIPTION = "image_description"    # model-generated, never a quotation


class ExtractedElement(BaseModel):
    source_file: str  # original filename, never altered
    page_number: int  # 1-based, matches the physical PDF page
    element_type: ElementType
    text: str = ""
    bounding_box: BBox | None = None
    date: str | None = None
    record_id: str | None = None
    department: str | None = None
    access_roles: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    # Stage 2 additions (all optional so Stage 1 callers keep working)
    element_id: str | None = None
    record_ids: list[str] = Field(default_factory=list)  # records this element belongs to
    provenance: Provenance = Provenance.VERBATIM_TEXT


class PageContent(BaseModel):
    source_file: str
    page_number: int
    width: float
    height: float
    char_count: int
    has_tables: bool
    has_images: bool
    elements: list[ExtractedElement]
