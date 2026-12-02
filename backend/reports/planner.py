"""Report intent -> ReportSpec. The scope comes from the user's request (and resolved conversation context), not from a template."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from backend.analytics.planner import resolve_period
from backend.retrieval.query import parse_query
from backend.retrieval.text_norm import fold

PRODUCTION_SET = ["downtime_by_line", "downtime_trend_daily", "production_by_line", "production_vs_target", "quality_by_line", "downtime_by_failure_class"]
LABEL = {"period_overview": "İstehsalat hesabatı", "line_analysis": "Xətt təhlili hesabatı", "incident": "Hadisə hesabatı",
         "quality": "Keyfiyyət hesabatı", "sales": "Satış və göndəriş hesabatı", "maintenance": "Texniki xidmət hesabatı"}


@dataclass
class ReportSpec:
    kind: str
    title: str
    date_from: str
    date_to: str
    period_defaulted: bool
    period_label: str
    lines: list[str] = field(default_factory=list)
    record_ids: list[str] = field(default_factory=list)
    metrics: list[str] = field(default_factory=list)
    include_incidents: bool = True
    detail: str = "standard"               # brief | standard | detailed
    assumptions: list[str] = field(default_factory=list)
    clarification: str | None = None
    focus: str = ""

    def as_scope(self) -> dict:
        return {"kind": self.kind, "period": {"date_from": self.date_from, "date_to": self.date_to, "defaulted": self.period_defaulted, "label": self.period_label},
                "lines": self.lines or "bütün xətlər", "record_ids": self.record_ids, "detail": self.detail, "assumptions": self.assumptions, "focus": self.focus}


def _has(f: str, *pats: str) -> bool:
    return any(re.search(p, f) for p in pats)


def plan_report(question: str, reference_date: str, data_range: tuple[str, str]) -> ReportSpec:
    f = fold(question)
    pq = parse_query(question, reference_date)
    detail = "detailed" if _has(f, r"etrafli", r"detalli", r"genis", r"tam hesabat") else "brief" if _has(f, r"\bqisa\b", r"xulase") else "standard"
    single_day = len(pq.dates) == 1 and not pq.date_from
    event_words = _has(f, r"hadise", r"dayanma", r"niye", r"sebeb", r"nasazliq", r"problem", r"qeza")
    incident_like = bool(pq.record_ids) or (single_day and event_words)

    d1, d2, defaulted, label, notes = resolve_period(question, reference_date, data_range)
    notes = [n for n in notes if "relative" not in n]
    if not incident_like and _has(f, r"\bhadise") and defaulted and not pq.lines:
        return ReportSpec("incident", "", d1, d2, True, label, clarification="Hansı hadisə və ya tarix üçün hesabat hazırlamalıyam? (məsələn: 29 noyabr, və ya DT-20261129-01)")
    if incident_like:
        if not (single_day or pq.record_ids):
            return ReportSpec("incident", "", d1, d2, defaulted, label, clarification="Hansı hadisə və ya tarix üçün hesabat hazırlamalıyam? (məsələn: 29 noyabr, və ya DT-20261129-01)")
        if not single_day and pq.record_ids:  # date is encoded in the record id: PREFIX-YYYYMMDD-NN
            m = re.search(r"-(\d{4})(\d{2})(\d{2})-", pq.record_ids[0])
            if m:
                d1 = d2 = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
                label, defaulted = d1, False
        else:
            d1 = d2 = pq.dates[0]
            label, defaulted = d1, False
        notes = []
        lines = list(pq.lines)
        sp = ReportSpec("incident", "", d1, d2, False, label, lines, [r for r in pq.record_ids if r.startswith(("DT-", "WO-", "SH-", "PR-"))],
                        ["downtime_by_line", "downtime_by_failure_class", "quality_by_line"], True, detail, notes,
                        focus="Hadisə üzrə sübutlu təhlil" )
        sp.title = f"{LABEL['incident']}: {label.split('-')[2]}.{label.split('-')[1]}.{label.split('-')[0]}" + (f" · {', '.join(lines)}" if lines else "")
        return sp

    if _has(f, r"keyfiyyet", r"defekt", r"qusur", r"\bhold\b") and not _has(f, r"istehsalat hesabat"):
        kind, metrics, inc = "quality", ["quality_by_line", "quality_trend_daily"], False
    elif _has(f, r"satis", r"sifaris", r"gonderis", r"catdirilma") and not _has(f, r"istehsal"):
        kind, metrics, inc = "sales", ["sales_fulfillment"], False
        if _has(f, r"anbar", r"qaliq"):
            metrics.append("inventory_availability")
    elif _has(f, r"texniki xidmet", r"is emri", r"temir") and not _has(f, r"istehsalat hesabat"):
        kind, metrics, inc = "maintenance", ["maintenance_frequency", "downtime_by_failure_class", "downtime_by_equipment"], True
    elif pq.lines:
        kind, metrics, inc = "line_analysis", ["downtime_by_line", "downtime_trend_daily", "production_by_line", "quality_by_line", "downtime_by_failure_class"], True
    else:
        kind, metrics, inc = "period_overview", list(PRODUCTION_SET), True
    title = f"{LABEL[kind]}: {label}" + (f" · {', '.join(pq.lines)}" if pq.lines else "")
    return ReportSpec(kind, title, d1, d2, defaulted, label, list(pq.lines), [], metrics, inc, detail, notes,
                      focus={"quality": "Keyfiyyət göstəriciləri", "sales": "Satış və göndəriş", "maintenance": "Texniki xidmət və nasazlıqlar"}.get(kind, ""))
