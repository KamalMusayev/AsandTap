"""Verify that source_spans.jsonl anchors really exist in the original PDFs."""
from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

_WS = re.compile(r"\s+")


def _norm(s: str) -> str:
    return _WS.sub(" ", s).strip()


@dataclass
class SpanCheck:
    record_id: str
    source_file: str
    page_number: int
    text_found: bool = False          # evidence_text found in the page's text layer
    search_hit: bool = False          # page.search_for located it
    rects_in_bounds: bool = False     # all stored rects lie within the page
    rects_match_search: bool = False  # stored rects overlap what search_for finds
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.text_found and self.rects_in_bounds and self.rects_match_search


def verify_span(span: dict, pdf_path: Path, doc: pymupdf.Document | None = None) -> SpanCheck:
    res = SpanCheck(span["record_id"], span["source_file"], span["page_number"])
    own = doc is None
    try:
        doc = doc or pymupdf.open(pdf_path)
        if not 1 <= span["page_number"] <= doc.page_count:
            res.problems.append("page out of range")
            return res
        page = doc[span["page_number"] - 1]
        evidence = span["evidence_text"]
        res.text_found = _norm(evidence) in _norm(page.get_text())
        if not res.text_found:
            res.problems.append("evidence_text not in page text")

        found = page.search_for(evidence)
        res.search_hit = bool(found)

        rects = [pymupdf.Rect(r) for r in span.get("highlight_rects", [])]
        if not rects:
            res.problems.append("no highlight_rects")
        else:
            # small tolerance for float rounding
            bounds = page.rect + (-1, -1, 1, 1)
            res.rects_in_bounds = all(bounds.contains(r) and not r.is_empty for r in rects)
            if not res.rects_in_bounds:
                res.problems.append("rect outside page or empty")
            # every stored rect must overlap some search hit (coordinates are not recomputed)
            res.rects_match_search = bool(found) and all(
                any(r.intersects(f) for f in found) for r in rects
            )
            if not res.rects_match_search:
                res.problems.append("stored rects do not overlap search_for hits")
    finally:
        if own and doc is not None:
            doc.close()
    return res


def verify_sample(
    spans: list[dict], pdf_lookup, n: int = 200, seed: int = 42
) -> list[SpanCheck]:
    """pdf_lookup(name)->Path. Sample is stratified so every PDF is represented."""
    rng = random.Random(seed)
    by_file: dict[str, list[dict]] = {}
    for s in spans:
        by_file.setdefault(s["source_file"], []).append(s)
    per = max(1, n // len(by_file))
    if n >= len(spans):
        per = len(spans)
    results = []
    for name, items in sorted(by_file.items()):
        sample = rng.sample(items, min(per, len(items)))
        with pymupdf.open(pdf_lookup(name)) as doc:
            results += [verify_span(s, pdf_lookup(name), doc) for s in sample]
    return results
