"""Report generation: scope -> full-population SQL statistics + bounded incident evidence -> grounded narrative -> validated ReportDocument."""
from __future__ import annotations

import time
from typing import Callable

from backend.agent.answering import Answerer
from backend.agent.evidence import CitationValidator, ContextItem, EvidenceContext, build_context
from backend.agent.report import facts_from
from backend.agent.schemas import AnswerBlock
from backend.agent.tools import AgentTools
from backend.analytics.events import count_events, top_events
from backend.analytics.metrics import AnalyticsAccessDenied, MetricRequest
from backend.analytics.planner import AnalyticsPlan
from backend.analytics.schemas import AnalyticsResult
from backend.llm.base import LLMClient, LLMError
from backend.reports import prompts
from backend.reports.planner import ReportSpec
from backend.reports.schemas import (Kpi, ReportCalc, ReportChart, ReportDocument, ReportSection, ReportTable)
from backend.retrieval.retriever import SearchFilters
from config import Settings

SECTION_DEFS = [  # id, title, metrics
    ("downtime", "Dayanma təhlili", ["downtime_by_line", "downtime_trend_daily"]),
    ("production", "İstehsal göstəriciləri", ["production_by_line", "production_vs_target"]),
    ("quality", "Keyfiyyət göstəriciləri", ["quality_by_line", "quality_trend_daily"]),
    ("causes", "Nasazlıq növləri və avadanlıq", ["downtime_by_failure_class", "downtime_by_equipment"]),
    ("maintenance", "Texniki xidmət fəaliyyəti", ["maintenance_frequency"]),
    ("sales", "Satış və göndəriş", ["sales_fulfillment"]),
    ("inventory", "Anbar mövcudluğu", ["inventory_availability"]),
]
KPI_PRIORITY = ["downtime_by_line", "production_vs_target", "production_by_line", "quality_by_line", "sales_fulfillment",
                "maintenance_frequency", "inventory_availability", "downtime_by_failure_class"]
TREND = ("downtime_trend_daily", "quality_trend_daily")


class ReportError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


class ReportGenerator:
    def __init__(self, tools: AgentTools, llm: LLMClient | None, settings: Settings, ref_date: str):
        self.tools, self.llm, self.settings, self.ref_date = tools, llm, settings, ref_date

    # ------------------------------------------------------------------ evidence collection (bounded, authorised)
    def _incidents(self, spec: ReportSpec, role: str, skipped: list[str]) -> tuple[list[dict], int]:
        if not spec.include_incidents or self.tools.db is None:
            return [], 0
        try:
            events = top_events(self.tools.db, role, spec.date_from, spec.date_to, spec.lines or None, n=20)
        except AnalyticsAccessDenied:
            skipped.append("hadisə təhlili (istehsal jurnalına çıxış yoxdur)")
            return [], 0
        wanted = [r for r in spec.record_ids if r.startswith("DT-")]
        if wanted:
            events = [e for e in events if e["downtime_id"] in wanted] or events
        limit = 5 if spec.kind == "incident" else self.settings.REPORT_MAX_INCIDENTS
        return events[:limit], count_events(self.tools.db, role, spec.date_from, spec.date_to, spec.lines or None)

    def _incident_context(self, events: list[dict], role: str, extra_ids: list[str]) -> tuple[EvidenceContext, list[dict]]:
        items, seen, incidents = [], set(), []
        for ev in events:
            q = f"{ev['date']} {ev['line_id']} {ev['downtime_id']} dayanma səbəbi"
            res = self.tools.search_documents(q, role, 20, SearchFilters(dates=[ev["date"]], lines=[ev["line_id"]]))
            extras = self.tools.referenced_chunks(res.results, role)
            ctx = build_context(res.results, extras, 8)
            mine = []
            for it in ctx.items:
                if it.chunk["chunk_id"] in seen:
                    continue
                seen.add(it.chunk["chunk_id"])
                items.append(it)
                mine += [e["evidence_id"] for e in it.chunk["evidence"]]
            incidents.append({**ev, "evidence_ids": mine})
        if extra_ids:   # records named by the user (e.g. WO-…): exact, role-filtered lookup
            for c in self.tools.get_event_evidence(role, extra_ids, limit=6):
                if c["chunk_type"] == "prose" and c["evidence"] and c["chunk_id"] not in seen:
                    seen.add(c["chunk_id"])
                    from backend.agent.evidence import classify
                    items.append(ContextItem("S?", c, classify(c), True))
        merged = EvidenceContext([ContextItem(f"S{i + 1}", it.chunk, it.reliability, it.citable) for i, it in enumerate(items)],
                                 {"selected": len(items)})
        return merged, incidents

    def _sales_context(self, calc: AnalyticsResult, role: str) -> EvidenceContext:
        ids = calc.record_refs[:4]
        chunks = [c for c in self.tools.get_event_evidence(role, ids, limit=12) if c["chunk_type"] == "prose" and c["evidence"]] if ids else []
        return build_context(chunks, [], 8)

    # ------------------------------------------------------------------ main
    def generate(self, spec: ReportSpec, role: str, report_id: str, request_text: str, on_stage: Callable[[str], None] = lambda s: None) -> ReportDocument:
        t0 = time.perf_counter()
        timings: dict[str, float] = {}
        on_stage("collecting")
        reqs = [MetricRequest(m, spec.date_from, spec.date_to, list(spec.lines), spec.period_defaulted, spec.period_label, list(spec.assumptions)) for m in spec.metrics]
        calcs, problems = self.tools.query_analytics(role, AnalyticsPlan(reqs, spec.period_defaulted, spec.assumptions))
        skipped = [p["message"] for p in problems]
        empty = [c.title for c in calcs if c.no_data]
        calcs = [c for c in calcs if not c.no_data]
        events, n_events = self._incidents(spec, role, skipped)
        if not calcs and not events:
            raise ReportError("no_authorized_data", "Bu hesabat üçün sizin rola açıq məlumat yoxdur və ya seçilmiş dövrdə məlumat tapılmadı.")
        ctx, incidents = None, []
        if events:
            ctx, incidents = self._incident_context(events, role, [r for r in spec.record_ids if not r.startswith("DT-")])
        elif spec.kind == "sales" and calcs:
            ctx = self._sales_context(calcs[0], role)
        timings["collect_ms"] = round((time.perf_counter() - t0) * 1000, 1)

        calc_no = {c.calc_id: i + 1 for i, c in enumerate(calcs)}          # stable H-numbering = order of calculations
        ref = {c.calc_id: f"H{n}" for c, n in zip(calcs, calc_no.values())}
        by_metric = {c.metric: c for c in calcs}
        plan = self._plan_sections(spec, by_metric, ref, bool(incidents))
        validator = CitationValidator(self.tools.store, role, ctx.allowed_evidence_ids if ctx else set(), ctx.reliability_by_evidence if ctx else {})

        coverage = self._coverage(spec, n_events, incidents)
        on_stage("narrating")
        t1 = time.perf_counter()
        narrative, nmeta = self._narrate(spec, plan, ctx, calcs, incidents, coverage, skipped, validator, calc_no)
        timings["narrate_ms"] = round((time.perf_counter() - t1) * 1000, 1)

        doc = self._assemble(spec, report_id, request_text, calcs, ref, plan, narrative, validator, coverage, skipped, empty, nmeta, incidents, role)
        doc.generation["timings_ms"] = {**timings, "total_generate_ms": round((time.perf_counter() - t0) * 1000, 1)}
        self.validate(doc)
        return doc

    # ------------------------------------------------------------------ planning helpers
    def _plan_sections(self, spec, by_metric, ref, has_incidents) -> list[dict]:
        plan = []
        for sid, title, metrics in SECTION_DEFS:
            avail = [by_metric[m] for m in metrics if m in by_metric]
            if avail:
                plan.append({"section_id": sid, "title": title, "kind": "analysis", "calc_refs": [ref[c.calc_id] for c in avail],
                             "calc_ids": [c.calc_id for c in avail]})
        if has_incidents:
            inc = {"section_id": "incidents", "title": "Hadisənin araşdırılması" if spec.kind == "incident" else "Seçilmiş hadisələrin araşdırılması",
                   "kind": "incidents", "calc_refs": [], "calc_ids": []}
            plan.insert(0 if spec.kind == "incident" else min(1, len(plan)), inc)
        return plan

    def _coverage(self, spec, n_events, incidents) -> str:
        if not incidents:
            return "Hadisə üzrə sənəd araşdırması aparılmayıb; hesabat yalnız hesablanmış göstəricilərə əsaslanır."
        if len(incidents) >= n_events:
            return f"Dövrdə qeydə alınmış {n_events} plansız dayanma hadisəsinin hamısı sənədlər üzrə araşdırılıb."
        return (f"Dövrdə {n_events} plansız dayanma hadisəsi var; müddətinə görə ən uzun {len(incidents)} hadisə sənədlər üzrə ətraflı araşdırılıb "
                f"(nümayəndəli seçim, tam əhatə DEYİL). Qalan hadisələr yalnız ümumi statistikaya daxildir.")

    # ------------------------------------------------------------------ narrative (single LLM call, per-block validation)
    def _narrate(self, spec, plan, ctx, calcs, incidents, coverage, skipped, v, calc_no):
        meta = {"narrative_available": False, "llm": None, "warnings": [], "error": None}
        if self.llm is None:
            meta["error"] = "LLM konfiqurasiya olunmayıb"
            return None, meta
        info = {"kind": spec.kind, "title": spec.title, "period": f"{spec.date_from} – {spec.date_to}", "period_defaulted": spec.period_defaulted,
                "lines": spec.lines or "bütün xətlər", "detail": spec.detail, "focus": spec.focus, "assumptions": spec.assumptions}
        user = prompts.render_report_prompt(info, [{k: p[k] for k in ("section_id", "title", "calc_refs")} | {"calc_ids": p["calc_ids"]} for p in plan], ctx, calcs, incidents,
                                            coverage, skipped)
        ans = Answerer(self.llm)
        try:
            raw, usage, ms = ans._call(prompts.REPORT_SYSTEM, user)
        except LLMError as e:
            meta["error"] = f"{e.code}"
            return None, meta
        meta.update(narrative_available=True, llm={"provider": self.llm.provider, "model": getattr(self.llm, "model", None), "usage": usage, "latency_ms": ms})
        warnings = meta["warnings"]

        def val(blocks, force_note=False):
            if not isinstance(blocks, list):
                return []
            if force_note:
                blocks = [{**b, "kind": "note"} for b in blocks]
            g = ans._validate({"answer_blocks": blocks}, ctx, calcs, v, calc_no)
            warnings.extend(w.code for w in g.warnings if w.code != "empty_answer")
            return g.answer_blocks

        out = {"summary": val(raw.get("executive_summary")), "sections": {}, "findings": val(raw.get("findings")),
               "limitations": val(raw.get("limitations"), force_note=True), "recommendations": []}
        for s in raw.get("sections") or []:
            if isinstance(s, dict) and any(p["section_id"] == s.get("section_id") for p in plan):
                out["sections"][s["section_id"]] = val(s.get("blocks"))
        recs = []
        for r in raw.get("recommendations") or []:
            if isinstance(r, dict) and isinstance(r.get("text"), str):
                recs.append({"text": r["text"], "evidence_ids": r.get("basis_evidence_ids") or [], "calc_ids": r.get("basis_calc_ids") or []})
        for b in val(recs, force_note=True):
            b.kind = "bullet"
            b.flags = [*b.flags, "recommendation"]
            out["recommendations"].append(b)
        return out, meta

    # ------------------------------------------------------------------ assembly
    @staticmethod
    def _clean(blocks: list[AnswerBlock]) -> tuple[list[AnswerBlock], int]:
        """Reports never show uncited factual claims: remove them (weakly supported ones stay, visibly flagged)."""
        kept = [b for b in blocks if "uncited" not in b.flags]
        return kept, len(blocks) - len(kept)

    def _assemble(self, spec, report_id, request_text, calcs, ref, plan, narr, v, coverage, skipped, empty, nmeta, incidents, role) -> ReportDocument:
        removed = 0
        sections: list[ReportSection] = []
        by_id = {c.calc_id: c for c in calcs}
        for p in plan:
            blocks, r = self._clean(narr["sections"].get(p["section_id"], [])) if narr else ([], 0)
            removed += r
            if not blocks and p["kind"] == "analysis":      # model text was removed/absent: fall back to COMPUTED facts only (clearly flagged)
                for cid in p["calc_ids"]:
                    for fact in facts_from(by_id[cid]):
                        blocks.append(AnswerBlock(block_id=len(blocks), group=len(blocks), kind="bullet", text=fact.replace(" [hesablama]", ""),
                                                  citation_ids=[], calc_refs=[ref[cid]], verified=True, flags=["computed"]))
            refs = p["calc_refs"]
            charts = [ref[cid] for cid in p["calc_ids"] if by_id[cid].chart]
            tables = [ref[cid] for cid in p["calc_ids"] if by_id[cid].metric not in TREND]
            sections.append(ReportSection(section_id=p["section_id"], title=p["title"], kind=p["kind"], blocks=blocks, chart_refs=charts, table_refs=tables))
        if narr:
            f, r1 = self._clean(narr["findings"]); removed += r1
            if f:
                sections.append(ReportSection(section_id="findings", title="Təsdiqlənmiş nəticələr", kind="findings", blocks=f))
            lim, r2 = self._clean(narr["limitations"]); removed += r2
            if lim:
                sections.append(ReportSection(section_id="limitations_ai", title="Qeyri-müəyyənliklər və açıq suallar", kind="limitations", blocks=lim))
            if narr["recommendations"]:
                sections.append(ReportSection(section_id="recommendations", title="Tövsiyələr (fakt deyil)", kind="recommendations", blocks=narr["recommendations"]))
            summary, r3 = self._clean(narr["summary"]); removed += r3
        else:   # no AI narrative: only deterministic, computed facts (clearly labelled), never invented prose
            summary = []
            for i, c in enumerate(calcs):
                for fact in facts_from(c):
                    summary.append(AnswerBlock(block_id=len(summary), group=len(summary), kind="bullet", text=fact.replace(" [hesablama]", ""),
                                               citation_ids=[], calc_refs=[ref[c.calc_id]], verified=True, flags=["computed"]))
        kpis = self._kpis(calcs, ref)
        charts = [ReportChart(calc_ref=ref[c.calc_id], chart=c.chart, caption=self._caption(c, ref[c.calc_id])) for c in calcs if c.chart]
        tables = [ReportTable(calc_ref=ref[c.calc_id], title=c.title, columns=c.table.columns, rows=c.table.rows[:40],
                              note=(f"Cədvəlin ilk 40 sətri göstərilir (cəmi {c.row_count})." if c.row_count > 40 else None))
                  for c in calcs if c.metric not in TREND]
        calcdocs = [ReportCalc(ref_id=ref[c.calc_id], calc_id=c.calc_id, metric=c.metric, title=c.title, definition=c.definition,
                               period=c.period.model_dump(), filters=c.filters, source=c.source, sql_templates=c.sql["templates"],
                               sql_parameters=c.sql["parameters"], caveats=c.caveats, assumptions=c.assumptions, row_count=c.row_count,
                               record_refs=c.record_refs[:30]) for c in calcs]
        limits = self._limitations(spec, coverage, skipped, empty, nmeta, removed, role, calcs)
        citations = v.all_citations()
        lines = ", ".join(spec.lines) if spec.lines else "bütün xətlər"
        return ReportDocument(
            report_id=report_id, title=spec.title, subtitle=f"Dövr: {spec.date_from} – {spec.date_to} · Əhatə: {lines}", request=request_text,
            created_at=time.time(), scope={**spec.as_scope(), "coverage": coverage}, executive_summary=summary, kpis=kpis, sections=sections,
            charts=charts, tables=tables, calculations=calcdocs, citations=citations, limitations=limits,
            generation={"narrative_available": nmeta["narrative_available"], "llm": nmeta["llm"], "llm_error": nmeta["error"],
                        "validation_warning_counts": {k: nmeta["warnings"].count(k) for k in sorted(set(nmeta["warnings"]))},
                        "removed_uncited_or_unsupported_blocks": removed, "investigated_incidents": [i["downtime_id"] for i in incidents],
                        "reference_date": self.ref_date, "timezone": self.settings.TIMEZONE, "synthetic_demo_data": True})

    @staticmethod
    def _caption(c: AnalyticsResult, ref: str) -> str:
        lines = c.filters.get("lines") or []
        return f"[{ref}] Dövr: {c.period.date_from} – {c.period.date_to} · Xətt: {', '.join(lines) if lines else 'bütün xətlər'} · Mənbə: {', '.join(c.source['tables'])}"

    @staticmethod
    def _kpis(calcs: list[AnalyticsResult], ref: dict) -> list[Kpi]:
        out: list[Kpi] = []
        for m in KPI_PRIORITY:
            c = next((x for x in calcs if x.metric == m), None)
            if not c:
                continue
            groups: dict = {}
            for mv in c.metrics:
                groups.setdefault(mv.group, []).append(mv)
            picks = [x for x in groups.get(None, [])[:4]] if None in groups else [items[0] for g, items in groups.items()]
            for mv in picks:
                if len(out) < 10:
                    out.append(Kpi(label=mv.label, value=mv.value, unit=mv.unit, group=mv.group, calc_ref=ref[c.calc_id]))
        return out

    def _limitations(self, spec, coverage, skipped, empty, nmeta, removed, role, calcs) -> list[str]:
        L = ["Bütün göstəricilər və sənədlər sintetik demo məlumatlarıdır; real müəssisə sənədi deyil.", coverage]
        L.append(f"Statistik göstəricilər seçilmiş əhatə daxilində sizin səlahiyyətli məlumatların BÜTÜN əhalisi üzrə SQL ilə hesablanıb (yalnız axtarışla tapılmış parçalar üzrə deyil).")
        if spec.period_defaulted:
            L.append("Dövr sorğuda göstərilmədiyi üçün bütün mövcud məlumat dövrü götürülüb: " + "; ".join(spec.assumptions or [spec.period_label]))
        for a in spec.assumptions:
            if not spec.period_defaulted:
                L.append(a)
        if skipped:
            L.append("Bu rol üçün əlçatan olmayan və ya hesablana bilməyən hissələr hesabata daxil edilməyib: " + "; ".join(dict.fromkeys(skipped)))
        if empty:
            L.append("Seçilmiş dövrdə məlumat tapılmayan göstəricilər: " + ", ".join(empty) + " (sıfır hadisə ilə çatışmayan məlumat fərqlidir).")
        if not nmeta["narrative_available"]:
            L.append("Süni intellekt şərhi bu hesabat üçün əlçatan olmadı (" + str(nmeta["error"]) + "); hesabat yalnız hesablanmış göstəricilər, qrafiklər və cədvəllərdən ibarətdir.")
        if removed:
            L.append(f"Sübutla təsdiqlənməyən {removed} ifadə hesabatdan çıxarılıb.")
        if role not in ("admin", "manager"):
            L.append("Hesabat yalnız sizin rolunuza açıq sənəd və verilənlərə əsaslanır; digər şöbələrin məlumatları daxil edilməyib.")
        if any(c.caveats for c in calcs):
            L.extend(dict.fromkeys(cv for c in calcs for cv in c.caveats[:2]))
        return list(dict.fromkeys(L))

    # ------------------------------------------------------------------ integrity validation (before anything is persisted/rendered)
    def validate(self, doc: ReportDocument) -> None:
        cit = {c.citation_id for c in doc.citations}
        refs = {c.ref_id for c in doc.calculations}
        ev = self.tools.store.evidence
        blocks = [b for s in doc.sections for b in s.blocks] + doc.executive_summary
        for b in blocks:
            if not set(b.citation_ids) <= cit or not set(b.calc_refs) <= refs:
                raise ReportError("invalid_reference", "Hesabatda etibarsız istinad aşkarlandı")
        for c in doc.citations:
            e = ev.get(c.evidence_id)
            if e is None or c.evidence_text != e["evidence_text"] or c.resolved_highlight_rects != e["resolved_highlight_rects"]:
                raise ReportError("invalid_citation", "Hesabatdakı sitat indeksə uyğun deyil")
        for ch in doc.charts:
            if ch.calc_ref not in refs:
                raise ReportError("invalid_chart", "Qrafikin hesablama istinadı yoxdur")
