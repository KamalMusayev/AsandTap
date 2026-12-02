"""Deterministic intent router (testable, no LLM): document_qa | analytics | combined | report."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from backend.analytics.planner import choose_metrics
from backend.ingestion.ids import RECORD_ID_RE
from backend.retrieval.query import parse_query
from backend.retrieval.text_norm import fold

REPORT = (r"hesabat", r"\breport\b", r"hazirla.*(analiz|icmal)", r"icmal")
ANALYTIC = (r"\b(en|daha) (cox|az|yuksek|asagi)\b", r"\bsayi\b", r"\bnece (numune|sifaris|hadise|is emri|defe|nasazliq)", r"\bgoster\b", r"umumi (dayanma|muddet)", r"\btoplam\b", r"\bcemi\b",
            r"xetler uzre", r"muqayise", r"\btrend", r"dinamika", r"deyisib", r"statistika", r"\borta\b", r"faiz",
            r"qrafik|diaqram|chart", r"plan ile faktiki|plan ve faktiki", r"nece defe", r"son \d+ gun", r"ay ərzində|ay erzinde",
            r"nece dayanma muddeti|dayanma muddeti(ni)? muqayise", r"ne qeder dayanma|dayanma muddeti ne qeder")
DOCUMENT = (r"\bniye\b", r"sebeb", r"ne bas verdi", r"ne olub", r"hansi problem", r"diaqnoz", r"temir", r"\bkim\b",
            r"tesdiq", r"nece aradan qaldirildi", r"ne ucun", r"hansi (qeyd|sened|akt)", r"qeyd edilib", r"ilkin")


@dataclass
class RoutedIntent:
    intent: str                      # document_qa | analytics | combined | report
    reasons: list[str] = field(default_factory=list)
    metric_ids: list[str] = field(default_factory=list)
    incident_hint: bool = False      # why-question about a specific line/equipment/record


_SPLIT = re.compile(r"\s*(?:,\s*|;\s*|\s+və\s+|\s+həm də\s+|\s+həmçinin\s+|\s+eyni zamanda\s+)", re.I)
CROSS_LINE = (r"xetler uzre", r"butun xetler", r"xetlerin", r"xetleri muqayise", r"her xett", r"hansi (istehsal )?xett",
              r"xetler arasinda", r"xetler uzerinde")


@dataclass
class Scopes:
    """Which part of a two-part question is about documents and which about statistics (each has its own date/line scope)."""
    doc_text: str
    analytics_text: str
    split: bool = False


def _analytic_cue(t: str) -> bool:
    f = fold(t)
    return bool(choose_metrics(t)[0] and _any(f, ANALYTIC))


def _doc_cue(t: str) -> bool:
    f = fold(t)
    return bool(_any(f, DOCUMENT)) or bool(parse_query(t, "2026-11-30").record_ids)


def split_scopes(question: str) -> Scopes:
    for m in _SPLIT.finditer(question):
        left, right = question[:m.start()], question[m.end():]
        if len(left) < 8 or len(right) < 8:
            continue
        if _doc_cue(left) and not _analytic_cue(left) and _analytic_cue(right) and not _doc_cue(right):
            return Scopes(left.strip(" ,;."), right.strip(" ,;."), True)
        if _analytic_cue(left) and not _doc_cue(left) and _doc_cue(right) and not _analytic_cue(right):
            return Scopes(right.strip(" ,;."), left.strip(" ,;."), True)
    return Scopes(question, question, False)


def has_cross_line_cue(text: str) -> bool:
    return bool(_any(fold(text), CROSS_LINE))


def _any(f: str, pats) -> list[str]:
    return [p for p in pats if re.search(p, f)]


def route(question: str, reference_date: str = "2026-11-30") -> RoutedIntent:
    f = fold(question)
    pq = parse_query(question, reference_date)
    sc = split_scopes(question)
    metric_ids, why = choose_metrics(sc.analytics_text)
    a, d = _any(f, ANALYTIC), _any(f, DOCUMENT)
    has_entity = bool(pq.record_ids or pq.equipment_ids or pq.lines)
    incident = bool(has_entity and (_any(f, (r"\bniye\b", r"sebeb", r"ne bas", r"problem", r"dayandi", r"ne ucun", r"ne olub"))))
    if _any(f, REPORT):
        return RoutedIntent("report", ["hesabat sorğusu"], metric_ids)
    if pq.record_ids and not a:
        return RoutedIntent("document_qa", ["record ID sorğusu"], incident_hint=incident)
    if metric_ids and a and d:
        return RoutedIntent("combined", ["analitik: " + ", ".join(a[:2]), "sənəd: " + ", ".join(d[:2])], metric_ids, incident)
    if metric_ids and a:
        return RoutedIntent("analytics", ["analitik: " + ", ".join(a[:2]), why], metric_ids)
    reasons = ["sənəd siqnalları: " + ", ".join(d[:2])] if d else ["defolt: sənəd sualı"]
    return RoutedIntent("document_qa", reasons, [], incident)
