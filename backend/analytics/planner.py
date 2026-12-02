"""Deterministic analytical planning: question -> metric requests (period, filters, disclosed assumptions)."""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date

from backend.analytics.metrics import MetricRequest
from backend.retrieval.query import parse_query
from backend.retrieval.text_norm import MONTHS, fold

_MONTH_ALT = "|".join(MONTHS)
_RE_MONTH = re.compile(rf"\b({_MONTH_ALT})\w*")
_RE_YEAR = re.compile(r"\b(20\d{2})\b")
AZ_MONTH = {v: k for k, v in MONTHS.items()}


@dataclass
class AnalyticsPlan:
    requests: list[MetricRequest]
    period_defaulted: bool
    assumptions: list[str] = field(default_factory=list)
    metric_reason: str = ""


def resolve_period(question: str, reference_date: str, data_range: tuple[str, str]) -> tuple[str, str, bool, str, list[str]]:
    """-> (from, to, defaulted, label, assumptions). Explicit dates in the question always win."""
    ref = date.fromisoformat(reference_date)
    f = fold(question)
    pq = parse_query(question, reference_date)
    notes: list[str] = list(pq.notes)
    if pq.date_from:
        return pq.date_from, pq.date_to or pq.date_from, False, f"{pq.date_from} – {pq.date_to or pq.date_from}", notes
    if pq.dates:
        a, b = pq.dates[0], pq.dates[-1]
        return a, b, False, a if a == b else f"{a} – {b}", notes
    ym = _RE_YEAR.search(f)
    if re.search(r"\bkecen ay\b", f):
        y, m = (ref.year, ref.month - 1) if ref.month > 1 else (ref.year - 1, 12)
        return _month(y, m, "keçən ay", notes, ref)
    if re.search(r"\bbu ay\b", f):
        return _month(ref.year, ref.month, "bu ay", notes, ref)
    mm = _RE_MONTH.search(f)
    if mm:
        y = int(ym.group(1)) if ym else ref.year
        if not ym:
            notes.append(f"İl göstərilməyib; istinad ilinin ({ref.year}) ili götürüldü.")
        return _month(y, MONTHS[mm.group(1)], f"{AZ_MONTH[MONTHS[mm.group(1)]]} {y}", notes)
    a, b = data_range
    notes.append(f"Dövr göstərilməyib; bütün mövcud məlumat dövrü ({a} – {b}) götürüldü.")
    return a, b, True, f"{a} – {b} (defolt: bütün məlumat)", notes


def _month(y, m, label, notes, ref=None):
    last = calendar.monthrange(y, m)[1]
    return f"{y:04d}-{m:02d}-01", f"{y:04d}-{m:02d}-{last:02d}", False, label if "20" in label else f"{label} ({y}-{m:02d})", notes


def _has(f: str, *pats: str) -> bool:
    return any(re.search(p, f) for p in pats)


TREND = (r"\btrend", r"dinamika", r"gundelik", r"gunler uzre", r"nece deyis", r"deyisib", r"zamana gore", r"hefte uzre")
QUALITY = (r"keyfiyyet", r"defekt", r"qusur", r"\bhold\b", r"\bbrak\b", r"cixdas")
PLAN = (r"\bplan", r"hedef", r"faktiki")
PRODUCTION = (r"istehsal", r"mehsuldarliq", r"buraxilis")
DOWNTIME = (r"dayan", r"fasile", r"\bdowntime\b")
EQUIPMENT = (r"avadanliq", r"ehtiyat hisse")
SALES = (r"sifaris", r"gonderis", r"catdirilma", r"satis", r"gecik", r"musteri")
MAINT = (r"texniki xidmet", r"is emri", r"temir tezliyi", r"baxis tezliyi", r"profilaktik")
INVENT = (r"anbar", r"qaliq", r"sku", r"hazir mehsul")
FAILURE = (r"nasazliq", r"problem", r"sebeb sinif", r"nasazliq novu", r"failure")


def choose_metrics(question: str) -> tuple[list[str], str]:
    f = fold(question)
    trend = _has(f, *TREND)
    ids: list[str] = []
    if _has(f, *EQUIPMENT) and _has(f, *FAILURE, *DOWNTIME, r"qeyde alin", r"daha cox"):
        ids += ["downtime_by_equipment", "downtime_by_failure_class"]
        reason = "avadanlıq/nasazlıq sualı"
    elif _has(f, *FAILURE) and _has(f, r"nov", r"sinif", r"daha cox", r"en cox") and not _has(f, *QUALITY):
        ids += ["downtime_by_failure_class"]
        reason = "nasazlıq növü sualı"
    elif _has(f, *QUALITY):
        ids += ["quality_trend_daily" if trend else "quality_by_line"]
        reason = "keyfiyyət sualı"
    elif _has(f, *PLAN) and _has(f, *PRODUCTION):
        ids += ["production_vs_target"]
        reason = "plan/faktiki istehsal sualı"
    elif _has(f, *DOWNTIME):
        ids += ["downtime_trend_daily" if trend else "downtime_by_line"]
        reason = "dayanma sualı"
    elif _has(f, *PRODUCTION):
        ids += ["production_by_line"]
        reason = "istehsal sualı"
    elif _has(f, *MAINT) and _has(f, r"nece", r"tezlik", r"say", r"ne qeder", r"muqayise", r"statistika"):
        ids += ["maintenance_frequency"]
        reason = "texniki xidmət tezliyi sualı"
    elif _has(f, *SALES):
        ids += ["sales_fulfillment"]
        reason = "satış/göndəriş sualı"
    elif _has(f, *INVENT):
        ids += ["inventory_availability"]
        reason = "anbar mövcudluğu sualı"
    else:
        reason = ""
    return ids, reason


def plan_analytics(question: str, reference_date: str, data_range: tuple[str, str], *,
                   analytics_text: str | None = None, doc_text: str | None = None,
                   cross_line: bool | None = None) -> AnalyticsPlan | None:
    """Plan from the ANALYTICS clause only. Dates/lines of the document clause never leak into the statistics:
    'BL-02 on 29 Nov: why? + compare all lines in November' => documents 29.11/BL-02, statistics Nov/all lines."""
    text = analytics_text or question
    ids, reason = choose_metrics(text)
    if not ids:
        return None
    d1, d2, defaulted, label, notes = resolve_period(text, reference_date, data_range)
    pq = parse_query(text, reference_date)
    lines = list(pq.lines)
    notes = list(notes)
    if analytics_text and analytics_text != question:                 # two-part question
        if defaulted and re.search(r"\bhemin\b", fold(text)) and doc_text:      # 'həmin gün/dövr' -> the incident's date
            dq = parse_query(doc_text, reference_date)
            if dq.dates or dq.date_from:
                d1 = dq.date_from or dq.dates[0]
                d2 = dq.date_to or dq.dates[-1]
                defaulted, label = False, f"{d1} – {d2} (sualın sənəd hissəsindəki 'həmin' dövr)"
                notes = [f"'həmin dövr' sualın sənəd hissəsindəki tarixə ({d1}) uyğun götürüldü."]
        if not lines and not cross_line:
            lines = list(parse_query(question, reference_date).lines)   # no cross-line cue: keep the asked line
            if lines:
                notes.append(f"Statistika sualda göstərilən xətt ({', '.join(lines)}) üzrə hesablandı.")
    reqs = [MetricRequest(metric=i, date_from=d1, date_to=d2, lines=lines, period_defaulted=defaulted,
                          period_label=label, assumptions=list(notes)) for i in ids]
    return AnalyticsPlan(reqs, defaulted, notes, reason)
