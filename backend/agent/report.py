"""Report planning: builds a validated, renderer-ready ReportContext (no PDF in Stage 4)."""
from __future__ import annotations

from backend.agent.evidence import CitationValidator, build_context
from backend.agent.schemas import ReportContext, ReportSection
from backend.agent.tools import AgentTools
from backend.analytics.events import top_events
from backend.analytics.metrics import AnalyticsAccessDenied
from backend.analytics.planner import resolve_period
from backend.analytics.schemas import AnalyticsResult
from backend.ingestion.ids import stable_id
from backend.retrieval.query import parse_query
from backend.retrieval.retriever import SearchFilters

REPORT_METRICS = ["downtime_by_line", "downtime_trend_daily", "production_vs_target", "production_by_line",
                  "quality_by_line", "quality_trend_daily", "downtime_by_failure_class"]


def facts_from(c: AnalyticsResult) -> list[str]:
    s, p = c.summary, c.period
    per = f"{p.date_from} – {p.date_to}"
    f: list[str] = []
    if c.metric == "downtime_by_line" and s:
        f.append(f"{per}: plansız dayanma üzrə lider {s['leader_unplanned']} "
                 f"({next(x['minutes'] for x in s['ranking_unplanned'] if x['line'] == s['leader_unplanned'])} dəq); "
                 f"zavod üzrə plansız {s['total_unplanned_min']} dəq, planlı {s['total_planned_min']} dəq. [hesablama]")
    elif c.metric == "production_vs_target" and s.get("attainment_pct") is not None:
        f.append(f"{per}: plan yerinə yetirmə {s['attainment_pct']}%, hədəfdən aşağı {s['days_below_target']}/{s['days']} gün. [hesablama]")
    elif c.metric == "quality_by_line" and s:
        f.append(f"{per}: HOLD qərarlı nümunə {s['total_hold_samples']}, HOLD vahidləri {s['total_hold_units']}. [hesablama]")
    elif c.metric == "quality_trend_daily" and s.get("worst_day"):
        f.append(f"{per}: ən yüksək nümunə qüsur faizi {s['worst_day']['reject_pct']}% ({s['worst_day']['date']}). [hesablama]")
    elif c.metric == "downtime_by_failure_class" and s.get("top"):
        t = s["top"][0]
        f.append(f"{per}: ən çox dayanma müddəti nasazlıq növü '{t['failure_class']}' ({t['minutes']} dəq, {t['events']} hadisə). [hesablama]")
    elif c.metric == "downtime_trend_daily" and s.get("peak_days"):
        f.append(f"{per}: xətlər üzrə ən yüksək gündəlik plansız dayanma: " + "; ".join(
            f"{k} {v['minutes']} dəq ({v['date']})" for k, v in s["peak_days"].items()) + ". [hesablama]")
    elif c.metric == "production_by_line" and s.get("leader_produced"):
        f.append(f"{per}: ən çox istehsal edən xətt {s['leader_produced']}. [hesablama]")
    return f


def prepare_report_context(tools: AgentTools, question: str, role: str, reference_date: str, tz: str,
                           max_incidents: int = 3) -> ReportContext:
    d1, d2, defaulted, label, notes = resolve_period(question, reference_date, tools.data_range())
    pq = parse_query(question, reference_date)
    from backend.analytics.metrics import MetricRequest
    plan_reqs = [MetricRequest(m, d1, d2, list(pq.lines), defaulted, label, list(notes)) for m in REPORT_METRICS]
    from backend.analytics.planner import AnalyticsPlan
    results, problems = tools.query_analytics(role, AnalyticsPlan(plan_reqs, defaulted, notes))
    skipped = [{"metric": p.get("metric", ""), "reason": p["message"]} for p in problems]

    # incidents: largest unplanned downtime events in scope (production-log columns), with authorised evidence
    incidents, v = [], CitationValidator(tools.store, role)
    try:
        events = top_events(tools.db, role, d1, d2, list(pq.lines), n=max_incidents) if tools.db else []
    except AnalyticsAccessDenied as e:
        events = []
        skipped.append({"metric": "incident_analysis", "reason": f"'{role}' rolu {', '.join(e.departments)} məlumatına çıxışa malik deyil"})
    for ev in events:
        q = f"{ev['date']} {ev['line_id']} {ev['downtime_id']} dayanma səbəbi"
        res = tools.search_documents(q, role, 20, SearchFilters(dates=[ev["date"]], lines=[ev["line_id"]]))
        extras = tools.referenced_chunks(res.results, role)
        ctx = build_context(res.results, extras, 10)
        ev_items = []
        for it in ctx.items:
            for e in it.chunk["evidence"]:
                ok, _ = v.check(e["evidence_id"])
                if ok:
                    v.number(e["evidence_id"])
                    ev_items.append({"evidence_id": e["evidence_id"], "department": it.chunk["department"],
                                     "reliability": it.reliability})
        incidents.append({**ev, "evidence": ev_items,
                          "confirmed_cause_source_present": any(x["reliability"] == "confirmed_technical_record" for x in ev_items)})
    v.reliability = {x["evidence_id"]: x["reliability"] for i in incidents for x in i["evidence"]}
    citations = v.all_citations()

    metrics = [m for r in results for m in r.metrics]
    charts = [r.chart for r in results if r.chart]
    key_calc = [r.calc_id for r in results if r.metric in ("downtime_by_line", "production_vs_target", "quality_by_line", "production_by_line")]
    all_facts = [f for r in results for f in facts_from(r)]
    sections = [
        ReportSection(section_id="summary", title="İcraçı xülasə", kind="executive_summary", facts=all_facts[:5],
                      calc_ids=key_calc, note="Narrativ mətn Stage 6-da yaradılacaq; 'facts' yalnız hesablanmış nəticələrdir."),
        ReportSection(section_id="metrics", title="Əsas göstəricilər", kind="key_metrics", calc_ids=[r.calc_id for r in results],
                      narrative_status="computed", facts=all_facts),
        ReportSection(section_id="charts", title="Qrafiklər", kind="charts", chart_ids=[c.chart_id for c in charts], narrative_status="computed"),
        ReportSection(section_id="incidents", title="Hadisə təhlili", kind="incident_analysis", incidents=incidents,
                      evidence_ids=[c.evidence_id for c in citations],
                      note="Hər hadisə üçün sübutlar ID və etibarlılıq səviyyəsi ilə verilir; səbəb yalnız təsdiqlənmiş texniki qeyd varsa 'təsdiqlənmiş' sayılacaq."),
        ReportSection(section_id="findings", title="Təsdiqlənmiş nəticələr və açıq suallar", kind="findings"),
        ReportSection(section_id="recommendations", title="Tövsiyələr", kind="recommendations", is_recommendation=True,
                      note="Tövsiyələr müəyyən edilmiş fakt deyil; faktlardan aydın ayrılmalıdır."),
        ReportSection(section_id="sources", title="Mənbələr", kind="sources", narrative_status="computed"),
    ]
    source_list = [{"type": "pdf_evidence", "source_file": c.source_file, "page_number": c.page_number, "evidence_id": c.evidence_id,
                    "record_id": c.record_id} for c in citations]
    source_list += [{"type": "sql_aggregation", "calc_id": r.calc_id, "database": r.source["database"], "tables": r.source["tables"],
                     "metric": r.metric} for r in results]
    rid = stable_id("rep", question, d1, d2, role)
    ctx_obj = ReportContext(
        report_id=rid, title=f"İstehsalat hesabatı: {label}", scope={"lines": pq.lines or "bütün xətlər", "question": question,
                                                                  "role": role},
        period={"date_from": d1, "date_to": d2, "defaulted": defaulted, "label": label, "assumptions": notes},
        sections=sections, metrics=metrics, charts=charts, analytics=results, citations=citations, source_list=source_list,
        skipped=skipped, generation_metadata={"reference_date": reference_date, "timezone": tz, "llm_used": False,
                                              "tools": ["query_analytics", "search_documents", "get_event_evidence", "validate_citations"],
                                              "synthetic_demo_data": True, "metrics_computed": len(results)})
    validate_report_context(ctx_obj, tools, role)
    return ctx_obj


def validate_report_context(rc: ReportContext, tools: AgentTools, role: str) -> None:
    """Every referenced evidence/chart/calc id must exist, belong to this report and be authorised."""
    chart_ids = {c.chart_id for c in rc.charts}
    calc_ids = {a.calc_id for a in rc.analytics}
    for s in rc.sections:
        ok, bad = tools.validate_citations(role, s.evidence_ids)
        if bad:
            raise ValueError(f"report section {s.section_id} references invalid evidence: {bad}")
        if not set(s.chart_ids) <= chart_ids or not set(s.calc_ids) <= calc_ids:
            raise ValueError(f"report section {s.section_id} references unknown chart/calculation")
