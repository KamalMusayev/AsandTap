"""Layout-aware page analysis with PyMuPDF (line level) -> typed elements.

The factory PDFs share one layout: title block, KPI cards, numbered sections
("01  Title" + a right-aligned note), tables, prose paragraphs, footer.
Everything is derived from font size/weight and geometry, with table detection
by PyMuPDF's find_tables().  Unclassifiable lines are counted, never dropped silently.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from statistics import median

import pymupdf

from backend.ingestion.ids import find_entities, find_record_ids, norm, stable_id, unique

SECTION_RE = re.compile(r"^(\d{2})\s+(.+)$")
DATE_HEADER_RE = re.compile(r"^\d{2}\.\d{2}\.\d{4}\s*[·/]")
LEADING_ID_RE = re.compile(r"^((?!LOT-)[A-Z]{1,4}(?:-[A-Z]{1,4})?-\d{8}(?:-[A-Z0-9]{1,6})?)\b")
BBox = tuple[float, float, float, float]


@dataclass
class Line:
    text: str
    bbox: BBox
    size: float
    bold: bool


@dataclass
class Paragraph:
    text: str
    bbox: BBox
    line_bboxes: list[BBox]
    section_no: str | None
    section_title: str | None
    section_note: str | None
    leading_id: str | None


@dataclass
class Table:
    index: int
    bbox: BBox
    headers: list[str]
    rows: list[list[str]]
    row_bboxes: list[BBox]
    cell_bboxes: list[list[BBox | None]]
    section_no: str | None = None
    section_title: str | None = None
    section_note: str | None = None


@dataclass
class Section:
    number: str
    title: str
    note: str | None
    bbox: BBox


@dataclass
class ParsedPage:
    width: float
    height: float
    page_label: str | None            # e.g. "TEXNİKİ XİDMƏT"
    title: str | None                 # e.g. "Təmir aktları və preventiv baxışlar"
    printed_date: str | None          # as printed in the header
    printed_page: str | None          # "49/50" from footer
    kpis: list[tuple[str, str, BBox]] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)
    paragraphs: list[Paragraph] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    table_lines_removed: int = 0      # table-cell lines NOT re-indexed as narrative
    unclassified: list[str] = field(default_factory=list)
    char_count: int = 0


def _bb(r) -> BBox:
    return (round(r[0], 2), round(r[1], 2), round(r[2], 2), round(r[3], 2))


def _union(boxes: list[BBox]) -> BBox:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def _lines(page: pymupdf.Page) -> list[Line]:
    out = []
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            spans = [s for s in l["spans"] if s["text"].strip()]
            if not spans:
                continue
            out.append(Line(
                text=norm("".join(s["text"] for s in l["spans"])),
                bbox=_bb(l["bbox"]),
                size=round(spans[0]["size"], 1),
                bold=bool(spans[0]["flags"] & 16),
            ))
    out.sort(key=lambda x: (round(x.bbox[1]), x.bbox[0]))
    return out


def _extract_tables(page: pymupdf.Page) -> list[Table]:
    tables = []
    for i, t in enumerate(page.find_tables().tables):
        rows = [[norm(c or "") for c in r] for r in t.extract()]
        if len(rows) < 2:
            continue
        cells = [[_bb(c) if c else None for c in row.cells] for row in t.rows]
        tables.append(Table(
            index=i, bbox=_bb(t.bbox), headers=rows[0], rows=rows[1:],
            row_bboxes=[_bb(row.bbox) for row in t.rows[1:]],
            cell_bboxes=cells[1:],
        ))
    return tables


def parse_page_layout(page: pymupdf.Page, para_gap: float = 1.5) -> ParsedPage:
    lines = _lines(page)
    tables = _extract_tables(page)
    pp = ParsedPage(width=page.rect.width, height=page.rect.height, page_label=None,
                    title=None, printed_date=None, printed_page=None, tables=tables)
    pp.char_count = len(page.get_text())
    trect = [pymupdf.Rect(t.bbox) + (-1.5, -1.5, 1.5, 1.5) for t in tables]

    body: list[Line] = []
    for ln in lines:
        c = pymupdf.Point((ln.bbox[0] + ln.bbox[2]) / 2, (ln.bbox[1] + ln.bbox[3]) / 2)
        if any(r.contains(c) for r in trect):
            pp.table_lines_removed += 1  # structured table owns this text
        else:
            body.append(ln)

    # --- classify non-table lines ---
    first_section_y = None
    for ln in body:
        if ln.bold and ln.size >= 15.5:
            pp.title = ln.text
        elif ln.bold and ln.size == 10.0 and (m := SECTION_RE.match(ln.text)):
            pp.sections.append(Section(m.group(1), m.group(2), None, ln.bbox))
            first_section_y = first_section_y or ln.bbox[1]
    sec_y = first_section_y if first_section_y is not None else 1e9

    cards_labels, cards_values = [], []
    prose: list[Line] = []
    for ln in body:
        y = ln.bbox[1]
        if ln.bold and ln.size >= 15.5:
            continue
        if ln.bold and ln.size == 10.0 and SECTION_RE.match(ln.text):
            continue
        if ln.size == 7.3 and y > page.rect.height - 60:  # footer
            if m := re.search(r"Səhifə\s+(\d+/\d+)", ln.text):
                pp.printed_page = m.group(1)
            continue
        if ln.size == 10.0 and ln.bold and y < 60:
            pp.page_label = ln.text
        elif y < 60 and DATE_HEADER_RE.match(ln.text):  # size varies by PDF (8.5 / 9.0)
            pp.printed_date = re.split(r"[·/]", ln.text)[0].strip()
        elif ln.size == 7.5 and y < sec_y:
            cards_labels.append(ln)
        elif ln.size == 12.5 and ln.bold and y < sec_y:
            cards_values.append(ln)
        elif ln.size == 8.0 and pp.sections:
            # right-aligned note next to a section heading
            for s in reversed(pp.sections):
                if abs(s.bbox[1] - y) < 6:
                    s.note = ln.text if not s.note else s.note + " " + ln.text
                    break
            else:
                pp.unclassified.append(ln.text)
        elif ln.size == 8.5 and pp.sections:
            prose.append(ln)
        else:
            pp.unclassified.append(f"{ln.size}:{ln.text[:60]}")

    for lab in cards_labels:
        val = next((v for v in cards_values
                    if abs(v.bbox[0] - lab.bbox[0]) < 4 and 0 < v.bbox[1] - lab.bbox[1] < 30), None)
        if val:
            pp.kpis.append((lab.text, val.text, _union([lab.bbox, val.bbox])))
        else:
            pp.unclassified.append(f"card-without-value:{lab.text}")

    def section_at(y: float) -> Section | None:
        cur = None
        for s in pp.sections:
            if s.bbox[1] <= y:
                cur = s
        return cur

    for t in tables:
        s = section_at(t.bbox[1])
        if s:
            t.section_no, t.section_title, t.section_note = s.number, s.title, s.note

    # --- paragraphs: consecutive prose lines, split by vertical gap or section change ---
    pitches = [b.bbox[1] - a.bbox[1] for a, b in zip(prose, prose[1:])
               if 0 < b.bbox[1] - a.bbox[1] < 20]
    pitch = median(pitches) if pitches else 13.7
    cur: list[Line] = []

    def flush():
        if not cur:
            return
        s = section_at(cur[0].bbox[1])
        text = " ".join(l.text for l in cur)
        m = LEADING_ID_RE.match(text)
        pp.paragraphs.append(Paragraph(
            text=text, bbox=_union([l.bbox for l in cur]), line_bboxes=[l.bbox for l in cur],
            section_no=s.number if s else None, section_title=s.title if s else None,
            section_note=s.note if s else None, leading_id=m.group(1) if m else None))
        cur.clear()

    for ln in prose:
        if cur:
            same_sec = section_at(cur[-1].bbox[1]) is section_at(ln.bbox[1])
            if ln.bbox[1] - cur[-1].bbox[1] > pitch * para_gap or not same_sec:
                flush()
        cur.append(ln)
    flush()
    return pp
