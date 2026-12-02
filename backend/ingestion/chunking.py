"""Evidence-aware chunking.

Rules
  * never crosses page (hence document/date) or section boundaries
  * prose: consecutive paragraphs that belong to the same record(s) stay together
    (so a diagnosis and its corrective action are one chunk); different records never merge
  * paragraphs with no established record are grouped only with other unassigned
    paragraphs of the same section
  * table rows: one chunk per row (row structure and identifiers stay intact)
  * KPI cards: one reconstructed summary chunk per page
  * groups above MAX_TOKENS are split at paragraph, then sentence boundaries
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from backend.ingestion.ids import norm

CHARS_PER_TOKEN = 3.5     # conservative estimate for Azerbaijani with XLM-R/BGE-M3 sentencepiece
MAX_TOKENS = 450
SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-ZƏÖÜÇŞĞİ0-9])")


def est_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


@dataclass
class ParaUnit:
    element_id: str
    text: str
    record_ids: tuple[str, ...]


def group_paragraphs(units: list[ParaUnit]) -> list[list[ParaUnit]]:
    """Group consecutive paragraphs with an identical, non-empty record set; or consecutive
    paragraphs that all have no established record."""
    groups: list[list[ParaUnit]] = []
    for u in units:
        if groups and groups[-1][-1].record_ids == u.record_ids:
            groups[-1].append(u)
        else:
            groups.append([u])
    return groups


def split_oversized(group: list[ParaUnit], max_tokens: int = MAX_TOKENS) -> list[list[tuple[str, str]]]:
    """Return pieces as lists of (element_id, text); splits only when needed."""
    pieces: list[list[tuple[str, str]]] = []
    cur: list[tuple[str, str]] = []
    size = 0
    for u in group:
        parts = [u.text]
        if est_tokens(u.text) > max_tokens:
            parts = []
            buf = ""
            for sent in SENT_SPLIT.split(u.text):
                if buf and est_tokens(buf + " " + sent) > max_tokens:
                    parts.append(buf)
                    buf = sent
                else:
                    buf = f"{buf} {sent}".strip()
            if buf:
                parts.append(buf)
        for part in parts:
            t = est_tokens(part)
            if cur and size + t > max_tokens:
                pieces.append(cur)
                cur, size = [], 0
            cur.append((u.element_id, norm(part)))
            size += t
    if cur:
        pieces.append(cur)
    return pieces
