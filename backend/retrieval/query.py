"""Query understanding: dates (Azerbaijani forms + relative), line / equipment / record ids.
Generic: no question-specific logic. The reference date is supplied by the caller."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from backend.retrieval.text_norm import MONTHS, fold, iso

_MONTH_ALT = "|".join(MONTHS)
_ORD = r"(?:-?(?:ci|cı|cu|cü|inci|ıncı|uncu|üncü))?"
_RE_DAY_MONTH = re.compile(rf"\b(\d{{1,2}}){_ORD}\s+({_MONTH_ALT})\w*(?:\s+(20\d{{2}})\b)?")
_RE_RANGE_DM = re.compile(rf"\b(\d{{1,2}})\s*[-–]\s*(\d{{1,2}})\s+({_MONTH_ALT})\w*(?:\s+(20\d{{2}})\b)?")
_RE_DMY = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b")
_RE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_RE_LINE = re.compile(r"\bbl[-\s]?0?([1-9])\b", re.I)
_RE_EQUIP = re.compile(r"\bBL0\d-[A-Z]{3}-\d{2}\b", re.I)
_RE_RECORD = re.compile(r"\b(?!LOT-)[A-Z]{1,4}(?:-[A-Z]{1,4})?-\d{8}(?:-[A-Z0-9]{1,6})?\b", re.I)
_RE_LAST_N = re.compile(r"\bson\s+(\d{1,3})\s+gun")
_RANGE_MARKERS = re.compile(r"\b(?:den|dan)\b.*\b(?:dek|qeder)\b|\barasi\b|\bile\b.*\barasinda\b")


@dataclass
class ParsedQuery:
    text: str
    dates: list[str] = field(default_factory=list)       # explicit/relative single dates (ISO)
    date_from: str | None = None                          # inclusive range
    date_to: str | None = None
    lines: list[str] = field(default_factory=list)       # 'BL-02'
    equipment_ids: list[str] = field(default_factory=list)
    record_ids: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def has_date(self) -> bool:
        return bool(self.dates or self.date_from)

    def date_allowed(self, d: str) -> bool:
        if self.date_from and self.date_from <= d <= (self.date_to or self.date_from):
            return True
        return d in self.dates

    def all_dates(self) -> list[str]:
        out = list(self.dates)
        if self.date_from:
            a, b = date.fromisoformat(self.date_from), date.fromisoformat(self.date_to or self.date_from)
            out += [iso(a + timedelta(days=i)) for i in range((b - a).days + 1)]
        return sorted(set(out))


def parse_query(text: str, reference_date: str) -> ParsedQuery:
    ref = date.fromisoformat(reference_date)
    f = fold(text)
    pq = ParsedQuery(text=text)
    found: set[str] = set()

    def add(y, m, d):
        try:
            found.add(iso(date(int(y), int(m), int(d))))
        except ValueError:
            pq.notes.append(f"invalid date {d}.{m}.{y}")

    for m in _RE_ISO.finditer(f):
        add(*m.groups())
    for m in _RE_DMY.finditer(f):
        add(m.group(3), m.group(2), m.group(1))
    spans_used: list[tuple[int, int]] = []
    for m in _RE_RANGE_DM.finditer(f):
        y = int(m.group(4) or ref.year)
        a, b, mo = int(m.group(1)), int(m.group(2)), MONTHS[m.group(3)]
        try:
            pq.date_from, pq.date_to = iso(date(y, mo, min(a, b))), iso(date(y, mo, max(a, b)))
            spans_used.append(m.span())
        except ValueError:
            pass
    for m in _RE_DAY_MONTH.finditer(f):
        if any(s <= m.start() < e or s < m.end() <= e for s, e in spans_used):
            continue
        add(m.group(3) or ref.year, MONTHS[m.group(2)], m.group(1))
    # two explicit dates + range markers => inclusive range, otherwise both are allowed dates
    if len(found) == 2 and _RANGE_MARKERS.search(f):
        pq.date_from, pq.date_to = sorted(found)
        found.clear()
    pq.dates = sorted(found)

    rel = {"bu gun": 0, "bugun": 0, "dunen": 1, "sragagun": 2}
    explicit = bool(pq.dates or pq.date_from)           # an explicit date in the question always wins
    for word, back in ([] if explicit else rel.items()):
        if re.search(rf"\b{word}\b", f):
            pq.dates = sorted(set(pq.dates) | {iso(ref - timedelta(days=back))})
            pq.notes.append(f"relative date '{word}' resolved against reference date {reference_date}")
    if explicit:
        pass
    elif (m := _RE_LAST_N.search(f)):
        n = int(m.group(1))
        pq.date_from, pq.date_to = iso(ref - timedelta(days=n - 1)), iso(ref)
        pq.notes.append(f"'son {n} gün' resolved against reference date {reference_date}")
    elif re.search(r"\bson\s+hefte\b", f):
        pq.date_from, pq.date_to = iso(ref - timedelta(days=6)), iso(ref)
        pq.notes.append(f"'son həftə' resolved against reference date {reference_date}")

    pq.equipment_ids = list(dict.fromkeys(m.group(0).upper() for m in _RE_EQUIP.finditer(text)))
    pq.record_ids = list(dict.fromkeys(m.group(0).upper() for m in _RE_RECORD.finditer(text)))
    lines = [f"BL-0{m.group(1)}" for m in _RE_LINE.finditer(text)]
    lines += [f"BL-0{e[3]}" for e in pq.equipment_ids]
    pq.lines = list(dict.fromkeys(lines))
    return pq
