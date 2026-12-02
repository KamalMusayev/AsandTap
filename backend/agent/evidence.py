"""Evidence classification, compact context selection, citation validation and numeric grounding."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import quote

from backend.agent.schemas import Citation
from backend.ingestion.ids import norm
from backend.retrieval.store import ChunkStore
from backend.retrieval.text_norm import MONTHS, fold

RELIABILITY_HELP = {
    "confirmed_technical_record": "Texniki xidmətin təsdiqlənmiş aktı (səbəb/diaqnoz üçün əsas mənbə).",
    "operator_observation_preliminary": "Operatorun ilkin müşahidəsi; texniki səbəbi təsdiqləmir.",
    "production_log_not_cause_confirmation": "İstehsal jurnalı; dayanmanın texniki səbəbini təsdiqləmir.",
    "production_record": "İstehsal qeydi (rəqəmlər/vaxtlar).",
    "maintenance_record": "Texniki xidmət qeydi (təsdiqlənmə statusu bölmə qeydinə görə).",
    "quality_record": "Keyfiyyət/laboratoriya qeydi.",
    "sales_record": "Satış/göndəriş qeydi.",
    "sales_record_cause_not_confirmed": "Satış qeydi; səbəb və ya təsir bölgüsü təsdiqlənməyib.",
    "warehouse_record": "Anbar qeydi.",
    "safety_record": "Təhlükəsizlik qeydi.",
    "management_summary": "Rəhbərlik xülasəsi (ikinci dərəcəli, ilkin mənbə deyil).",
    "reconstructed_table_row": "Cədvəl sətrindən qurulmuş mətn; sitat DEYİL, yalnız istiqamətləndirmə.",
    "kpi_summary": "KPI kartlarından qurulmuş xülasə; sitat DEYİL.",
}


def classify(chunk: dict) -> str:
    if chunk["chunk_type"] == "table_row":
        return "reconstructed_table_row"
    if chunk["chunk_type"] == "kpi_summary":
        return "kpi_summary"
    dept, note, text = chunk["department"], (chunk.get("section_note") or ""), chunk["text"]
    if dept == "shift":
        return "operator_observation_preliminary"
    if dept == "maintenance":
        return "confirmed_technical_record" if "Təsdiqlənmiş" in note else "maintenance_record"
    if dept == "production":
        return "production_log_not_cause_confirmation" if "təsdiqləmir" in note else "production_record"
    if dept == "sales":
        return "sales_record_cause_not_confirmed" if "təsdiqlənməyib" in text else "sales_record"
    return {"quality": "quality_record", "warehouse": "warehouse_record", "safety": "safety_record",
            "management": "management_summary"}.get(dept, "production_record")


@dataclass
class ContextItem:
    ref: str
    chunk: dict
    reliability: str
    citable: bool


@dataclass
class EvidenceContext:
    items: list[ContextItem] = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    @property
    def allowed_evidence_ids(self) -> set[str]:
        return {e["evidence_id"] for it in self.items if it.citable for e in it.chunk["evidence"]}

    @property
    def reliability_by_evidence(self) -> dict[str, str]:
        return {e["evidence_id"]: it.reliability for it in self.items for e in it.chunk["evidence"]}


def build_context(candidates: list[dict], extras: list[dict], max_chunks: int, numeric_intent: bool = False) -> EvidenceContext:
    """Pick a compact, diverse context. Candidate order is the retrieval order (extras = referenced records).
    Rules: citable prose first; at most 3 reconstructed table rows (non-citable orientation); KPI only for numeric
    questions; confirmed technical records are never dropped."""
    seen, ordered = set(), []
    for c in [*candidates, *extras]:
        if c["chunk_id"] not in seen:
            seen.add(c["chunk_id"])
            ordered.append(c)
    prose = [c for c in ordered if c["chunk_type"] == "prose" and c["evidence"]]
    rows = [c for c in ordered if c["chunk_type"] == "table_row"][:3]
    kpi = [c for c in ordered if c["chunk_type"] == "kpi_summary"][:1] if numeric_intent else []
    chosen = prose[:max_chunks]
    for c in prose:                                        # never lose confirmed diagnostic sources
        if classify(c) == "confirmed_technical_record" and c not in chosen:
            drop = next((x for x in reversed(chosen) if classify(x) != "confirmed_technical_record"), None)
            if drop is not None:
                chosen.remove(drop)
            chosen.append(c)
    chosen += rows + kpi                                   # non-citable orientation rows come on top of the cap
    items = [ContextItem(f"S{i + 1}", c, classify(c), citable=bool(c["evidence"])) for i, c in enumerate(chosen)]
    return EvidenceContext(items, {"candidates": len(ordered), "selected": len(items),
                                   "departments": sorted({it.chunk["department"] for it in items}),
                                   "confirmed_technical_records": sum(it.reliability == "confirmed_technical_record" for it in items)})


class CitationValidator:
    """Backend-side truth for citations: the LLM may only point at ids; everything else comes from the index."""

    def __init__(self, store: ChunkStore, role: str, allowed_ids: set[str] | None = None,
                 reliability: dict[str, str] | None = None):
        self.store, self.role = store, role
        self.allowed, self.reliability = allowed_ids, reliability or {}
        self._numbers: dict[str, int] = {}

    def check(self, evidence_id: str) -> tuple[bool, str | None]:
        ev = self.store.evidence.get(evidence_id)
        if ev is None:
            return False, "unknown_evidence_id"
        if self.role not in ev["access_roles"]:
            return False, "not_authorized"
        if self.allowed is not None and evidence_id not in self.allowed:
            return False, "not_in_retrieved_context"
        return True, None

    def number(self, evidence_id: str) -> int:
        if evidence_id not in self._numbers:
            self._numbers[evidence_id] = len(self._numbers) + 1
        return self._numbers[evidence_id]

    def citation(self, evidence_id: str, n: int) -> Citation:
        e = self.store.evidence[evidence_id]
        return Citation(
            citation_id=n, evidence_id=evidence_id, source_file=e["source_file"], page_number=e["page_number"],
            record_id=e["record_id"], department=e["department"], date=e["date"], evidence_text=e["evidence_text"],
            highlight_rects=e["highlight_rects"], resolved_highlight_rects=e["resolved_highlight_rects"],
            anchor_status=e["anchor_status"], pdf_url=f"/api/pdf/{quote(e['source_file'])}",
            reliability=self.reliability.get(evidence_id))

    def all_citations(self) -> list[Citation]:
        return [self.citation(eid, n) for eid, n in sorted(self._numbers.items(), key=lambda kv: kv[1])]


# ----------------------------------------------------------------------------- numeric grounding
_DATE_STRIP = re.compile(rf"\b\d{{1,2}}\s+(?:{'|'.join(MONTHS)})\w*|\b\d{{4}}-\d{{2}}-\d{{2}}|\b\d{{2}}\.\d{{2}}\.\d{{4}}|\b20\d{{2}}\b|\[[^\]]*\]",
                        re.I)
_TIME = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
_ID_STRIP = re.compile(r"\b[a-z]{1,5}\d*(?:-[a-z0-9]+)+\b", re.I)     # BL-02, WO-20261129-01, BL02-PCK-07, LOT-…
_NUM = re.compile(r"\d+(?:[.,]\d+)*")


def numbers(text: str, strip_dates: bool = False) -> set[str]:
    t = _ID_STRIP.sub(" ", _DATE_STRIP.sub(" ", fold(text))) if strip_dates else text
    out = set()
    for m in _NUM.findall(t):
        if re.fullmatch(r"\d{1,3}(,\d{3})+", m):
            m = m.replace(",", "")
        out.add(m.replace(",", ".") if re.fullmatch(r"\d+,\d+", m) else m)
        out.update(re.split(r"[.,]", m))          # '14.5' also contributes '14' and '5'; times split by ':' already
    return out


def ungrounded_numbers(claim_text: str, support_texts: list[str], min_digits: int = 1) -> list[str]:
    have = set()
    for t in support_texts:
        have |= numbers(t)
    return sorted(n for n in numbers(claim_text, strip_dates=True)
                  if len(n.replace(".", "")) >= min_digits and n not in have and n.lstrip("0") not in have)


def has_fact_tokens(text: str) -> bool:
    """Times or numbers (identifiers/dates excluded) that must be backed by evidence."""
    t = _ID_STRIP.sub(" ", _DATE_STRIP.sub(" ", fold(text)))
    return bool(_TIME.search(t) or re.search(r"\d{2,}", t))


def content_stems(text: str) -> set[str]:
    from backend.retrieval.text_norm import tokenize
    return {t for t in tokenize(_DATE_STRIP.sub(" ", text)) if t.isalpha() and len(t) >= 4}


def support_overlap(claim_text: str, support_texts: list[str]) -> float:
    """Share of the claim's content stems that occur in the cited evidence (cheap lexical support signal)."""
    c = content_stems(claim_text)
    if not c:
        return 1.0
    ev = set()
    for t in support_texts:
        ev |= content_stems(t)
    return len(c & ev) / len(c)




def unsupported_times(text: str, support_texts: list[str]) -> list[str]:
    hay = " ".join(support_texts)
    hay_times = {f"{int(h):02d}:{m}" for h, m in _TIME.findall(hay)}
    hay_flat = hay.replace("–", "-")
    out = []
    for h, m in _TIME.findall(text):
        t = f"{int(h):02d}:{m}"
        if t not in hay_times and t not in hay_flat:
            out.append(t)
    return out


_QUOTE = re.compile(r"[«“\"]([^»”\"]{25,})[»”\"]")


def unverified_quotes(answer: str, support_texts: list[str]) -> list[str]:
    hay = norm(" ".join(support_texts))
    return [q for q in _QUOTE.findall(answer) if norm(q) not in hay]
