"""Bounded investigation orchestrator: route -> (retrieve | calculate) -> generate -> validate -> respond.
At most one LLM call per request (plus one JSON-repair retry). No autonomous loops."""
from __future__ import annotations

import time
import uuid

from backend.agent import report as report_mod
from backend.agent.answering import Answerer, Generated
from backend.agent.evidence import CitationValidator, build_context
from backend.agent.router import RoutedIntent, has_cross_line_cue, route, split_scopes
from backend.agent.schemas import AskResponse, CalcRef, Citation, Warning_
from backend.agent.tools import AgentTools
from backend.analytics.events import top_events
from backend.analytics.metrics import AnalyticsAccessDenied
from backend.analytics.planner import plan_analytics
from backend.analytics.schemas import AnalyticsResult
from backend.llm.base import LLMClient, LLMError
from backend.retrieval.query import parse_query
from backend.retrieval.retriever import AccessError
from backend.retrieval.text_norm import fold
from config import Settings

MAX_QUESTION_CHARS = 1500
# The user explicitly asks for a long answer (details / timeline / full explanation): only then the extended answer + incident card are produced.
DETAIL_CUES = ("etrafli", "detalli", "genis izah", "tam izah", "xronologiya", "addim-addim", "addim addim", "hadise xronologiyasi", "batafsil", "etrafli izah")
NUMERIC_WORDS = ("umumi", "cemi", "toplam", "kpi", "gosterici", "ne qeder", "nece")


class InvestigationAgent:
    def __init__(self, tools: AgentTools, llm: LLMClient | None, settings: Settings, llm_init_error: str | None = None):
        self.tools, self.llm, self.settings = tools, llm, settings
        self.llm_init_error = llm_init_error
        self.ref_date = settings.effective_reference_date()

    # ------------------------------------------------------------------ public
    def ask(self, question: str, role: str, debug: bool = False) -> AskResponse:
        t0 = time.perf_counter()
        rid = uuid.uuid4().hex[:12]
        q = (question or "").strip()
        meta: dict = {"role": role, "reference_date": self.ref_date, "timezone": self.settings.TIMEZONE, "timings_ms": {}}
        if role not in self.tools.known_roles():
            raise AccessError(f"unknown role {role!r}")
        if not q:
            return AskResponse(request_id=rid, question=question or "", intent="invalid",
                               warnings=[Warning_(code="empty_question", message="Sual boşdur")], execution_metadata=meta)
        if len(q) > MAX_QUESTION_CHARS:
            return AskResponse(request_id=rid, question=q[:80], intent="invalid",
                               warnings=[Warning_(code="question_too_long", message=f"Sual {MAX_QUESTION_CHARS} simvoldan uzun ola bilməz")],
                               execution_metadata=meta)
        routed = route(q, self.ref_date)
        meta["routing"] = {"intent": routed.intent, "reasons": routed.reasons, "metric_ids": routed.metric_ids}
        try:
            if routed.intent == "report":
                resp = self._report(rid, q, role, meta)
            else:
                resp = self._investigate(rid, q, role, routed, meta, debug)
        except AccessError:
            raise
        except Exception:   # never leak internals to clients
            import logging
            logging.getLogger(__name__).exception("orchestrator failure")
            resp = AskResponse(request_id=rid, question=q, intent=routed.intent,
                               warnings=[Warning_(code="internal_error", message="Sorğu emal edilərkən daxili xəta baş verdi")],
                               execution_metadata=meta)
        resp.execution_metadata["timings_ms"]["total"] = round((time.perf_counter() - t0) * 1000, 1)
        return resp

    # ------------------------------------------------------------------ report
    def _report(self, rid, q, role, meta) -> AskResponse:
        t = time.perf_counter()
        rc = report_mod.prepare_report_context(self.tools, q, role, self.ref_date, self.settings.TIMEZONE)
        meta["timings_ms"]["report_context"] = round((time.perf_counter() - t) * 1000, 1)
        n_inc = sum(len(s.incidents) for s in rc.sections)
        answer = (f"**{rc.title}** üçün hesabat planı və konteksti hazırlandı: {len(rc.analytics)} hesablama, {len(rc.charts)} qrafik, "
                  f"{n_inc} hadisə, {len(rc.citations)} doğrulanmış sənəd sübutu. Narrativ mətn və PDF faylı sonrakı mərhələdə (Stage 6) yaradılacaq; "
                  "tövsiyələr müəyyən edilmiş faktlardan ayrıca işarələnəcək.")
        warns = [Warning_(code="pdf_not_implemented", message="PDF hesabatı hələ yaradılmır (Stage 6)")]
        warns += [Warning_(code="report_metric_skipped", message=f"{s['metric']}: {s['reason']}") for s in rc.skipped]
        if rc.period["defaulted"]:
            warns.append(Warning_(code="period_defaulted", message="; ".join(rc.period["assumptions"])))
        return AskResponse(request_id=rid, question=q, intent="report", answer=answer, answer_format="report_plan",
                           citations=rc.citations, metrics=rc.metrics, charts=rc.charts, analytics=rc.analytics,
                           report_context=rc, warnings=warns, execution_metadata=meta)

    # ------------------------------------------------------------------ document / analytics / combined
    def _investigate(self, rid, q, role, routed: RoutedIntent, meta, debug) -> AskResponse:
        timings = meta["timings_ms"]
        sc = split_scopes(q)                                   # document clause vs. statistics clause
        doc_q = sc.doc_text if sc.split else q
        pq = parse_query(doc_q, self.ref_date)                 # dates/lines used for DOCUMENT retrieval
        if sc.split:
            meta["scopes"] = {"document": sc.doc_text, "analytics": sc.analytics_text}
        warnings: list[Warning_] = []
        want_docs = routed.intent in ("document_qa", "combined")
        want_calc = routed.intent in ("analytics", "combined")

        calcs: list[AnalyticsResult] = []
        if want_calc:
            t = time.perf_counter()
            plan = plan_analytics(q, self.ref_date, self.tools.data_range(),
                                  analytics_text=sc.analytics_text if sc.split else None,
                                  doc_text=sc.doc_text if sc.split else None,
                                  cross_line=has_cross_line_cue(sc.analytics_text))
            if plan is None:
                warnings.append(Warning_(code="analytics_not_supported", message="Bu analitik sual üçün dəstəklənən hesablama tapılmadı"))
            else:
                calcs, problems = self.tools.query_analytics(role, plan)
                warnings += [Warning_(code=p["code"], message=p["message"]) for p in problems]
                if plan.period_defaulted:
                    warnings.append(Warning_(code="period_defaulted", message="; ".join(plan.assumptions)))
                for c in calcs:
                    if c.no_data:
                        warnings.append(Warning_(code="no_matching_data", message=f"{c.title}: seçilmiş dövr/filtr üçün məlumat yoxdur"))
                meta["analytics_plan"] = [{"metric": r.metric, "from": r.date_from, "to": r.date_to, "lines": r.lines,
                                           "defaulted": r.period_defaulted} for r in plan.requests]
            timings["analytics"] = round((time.perf_counter() - t) * 1000, 1)

        ctx, validator, cands = None, CitationValidator(self.tools.store, role), []
        if want_docs:
            t = time.perf_counter()
            numeric = any(w in fold(q) for w in NUMERIC_WORDS)
            events = self._top_events(role, pq) if (not pq.has_date and pq.lines and routed.incident_hint) else []
            if events:   # no date: evidence per longest incident instead of one blended, ambiguous result list
                ctx, n_cand, n_ex = self._per_incident_context(doc_q, role, events)
                sr = type("SR", (), {"results": [None] * n_cand, "diagnostics": {"date_filter": "per_incident"}})()
                extras = [None] * n_ex
                meta["retrieval_strategy"] = "per_incident"
            else:
                sr = self.tools.search_documents(doc_q, role, self.settings.RETRIEVAL_CANDIDATES)
                extras = self.tools.referenced_chunks(sr.results, role)
                ctx = build_context(sr.results, extras, self.settings.CONTEXT_MAX_CHUNKS, numeric)
            validator = CitationValidator(self.tools.store, role, ctx.allowed_evidence_ids, ctx.reliability_by_evidence)
            timings["retrieval"] = round((time.perf_counter() - t) * 1000, 1)
            meta["retrieval"] = {"candidates": len(sr.results), "date_filter": str(sr.diagnostics.get("date_filter")),
                                 "referenced_chunks_added": len(extras), **ctx.stats,
                                 "search_is_exhaustive": False}
            warnings.append(Warning_(code="retrieval_not_exhaustive", message="Axtarış tam olmaya bilər; cavab yalnız tapılmış sübutlara əsaslanır"))
            if debug:
                meta["context_sources"] = [{"ref": it.ref, "chunk_id": it.chunk["chunk_id"], "reliability": it.reliability,
                                            "file": it.chunk["source_file"], "page": it.chunk["page_number"]} for it in ctx.items]
            if not pq.has_date and pq.lines and routed.incident_hint:
                clar = self._clarification(role, pq)
                if clar:
                    meta["clarification"] = clar
                    warnings.append(Warning_(code="period_not_specified", message="Sualda tarix göstərilməyib; mənbələr bir neçə hadisəni əhatə edə bilər"))

        resolved = {"strategy": meta.get("retrieval_strategy", "standard"), "reference_date": self.ref_date, "timezone": self.settings.TIMEZONE, "role": role,
                    "dates": pq.all_dates()[:40], "lines": pq.lines, "record_ids": pq.record_ids,
                    "period_specified": pq.has_date or bool(calcs and not calcs[0].period.defaulted),
                    "document_scope": {"dates": pq.all_dates()[:40], "lines": pq.lines} if sc.split else None,
                    "analytics_scope": ({"period": calcs[0].period.model_dump(), "lines": calcs[0].filters.get("lines") or "bütün xətlər"}
                                        if calcs else None),
                    "dataset": "sintetik demo"}
        detailed = any(c in fold(q) for c in DETAIL_CUES)
        resolved["answer_detail"] = "detailed" if detailed else "concise"
        meta["answer_detail"] = resolved["answer_detail"]
        hint = ("incident_analysis" if (routed.incident_hint and detailed) else "analytics_summary" if routed.intent == "analytics" else "conversational")

        gen: Generated | None = None
        has_evidence = bool(ctx and ctx.allowed_evidence_ids)
        can_llm = (want_docs and has_evidence) or bool(calcs)
        if want_docs and not has_evidence:
            warnings.append(Warning_(code="missing_evidence", message="Səlahiyyətli sənədlərdə sualı dəstəkləyən sübut tapılmadı"))
        if can_llm:
            gen = self._generate(q, ctx if want_docs else None, calcs, resolved, hint, validator, warnings, meta)

        answer, fmt = None, "none"
        citations: list[Citation] = []
        claims, incident, crefs, blocks = [], None, [], []
        if gen is not None and gen.answer:
            answer, fmt, claims, incident, crefs = gen.answer, gen.answer_format, gen.claims, gen.incident, gen.calc_refs
            blocks = gen.answer_blocks
            warnings += gen.warnings
            citations = validator.all_citations()
            if gen.clarification_question:
                meta["clarification"] = {**meta.get("clarification", {}), "question": gen.clarification_question}
            if gen.insufficient:
                warnings.append(Warning_(code="insufficient_evidence", message="Model sübutların kifayət etmədiyini bildirdi"))
        elif gen is None or not gen.answer:
            if calcs:   # analytics never depends on the LLM: deterministic fallback narration of computed values
                answer, fmt = fallback_analytics_text(calcs), "analytics_summary"
                crefs = [CalcRef(ref_id=f"H{i + 1}", calc_id=c.calc_id, title=c.title, metric=c.metric) for i, c in enumerate(calcs)]
                warnings.append(Warning_(code="deterministic_narration", message="Cavab LLM olmadan, hesablanmış nəticələrdən qurulub"))
            elif want_docs and not has_evidence:
                answer, fmt = "Səlahiyyətli sənədlərdə bu sualı cavablandırmaq üçün kifayət qədər sübut tapılmadı.", "conversational"
            elif want_docs and gen is not None:      # the model answered, but nothing it claimed survived validation: say so honestly
                warnings += gen.warnings
                answer, fmt = ("Sübutla təsdiqlənən cavab yaratmaq mümkün olmadı: modelin cavabındakı iddialar mənbələrlə təsdiqlənmədiyi üçün göstərilmir. "
                               "Tapılmış mənbələr aşağıda verilir; sualı dəqiqləşdirin (tarix, xətt, qeyd ID)."), "conversational"
                warnings.append(Warning_(code="answer_withheld", message="Cavab sübutla təsdiqlənmədiyi üçün göstərilmir"))
            if want_docs and has_evidence and not (gen and gen.answer):
                cands = self._candidate_sources(ctx, role)
        if want_calc and not calcs and not answer:
            answer, fmt = "Bu analitik sual üçün hesablama aparıla bilmədi (bax: xəbərdarlıqlar).", "none"
        meta["synthetic_demo_data"] = True
        return AskResponse(
            request_id=rid, question=q, intent=routed.intent, answer=answer, answer_blocks=blocks, answer_format=fmt, incident_analysis=incident,
            claims=claims, citations=citations, calculations=crefs, metrics=[m for c in calcs for m in c.metrics],
            charts=[c.chart for c in calcs if c.chart], analytics=calcs, candidate_sources=cands,
            clarification=meta.pop("clarification", None), warnings=_dedupe(warnings), execution_metadata=meta)

    # ------------------------------------------------------------------ helpers
    def _generate(self, q, ctx, calcs, resolved, hint, validator, warnings, meta) -> Generated | None:
        if self.llm is None:
            warnings.append(Warning_(code="llm_not_configured", message=self.llm_init_error or "LLM konfiqurasiya olunmayıb"))
            return None
        t = time.perf_counter()
        try:
            g = Answerer(self.llm).generate(q, ctx=ctx, calcs=calcs, resolved=resolved, format_hint=hint, validator=validator)
        except LLMError as e:
            warnings.append(Warning_(code=f"llm_{e.code}", message=str(e)))
            meta["timings_ms"]["llm"] = round((time.perf_counter() - t) * 1000, 1)
            return None
        meta["timings_ms"]["llm"] = round(g.llm_ms or (time.perf_counter() - t) * 1000, 1)
        meta["llm"] = {"provider": self.llm.provider, "model": g.model, "usage": g.usage}
        return g

    def _candidate_sources(self, ctx, role) -> list[Citation]:
        v = CitationValidator(self.tools.store, role, ctx.allowed_evidence_ids, ctx.reliability_by_evidence)
        for it in ctx.items[:8]:
            for e in it.chunk["evidence"]:
                if v.check(e["evidence_id"])[0]:
                    v.number(e["evidence_id"])
        return v.all_citations()[:12]

    def _top_events(self, role, pq, n: int = 3) -> list[dict]:
        if self.tools.db is None:
            return []
        try:
            lo, hi = self.tools.data_range()
            return top_events(self.tools.db, role, lo, hi, pq.lines, n=n)
        except Exception:
            return []

    def _per_incident_context(self, q, role, events):
        from backend.agent.evidence import EvidenceContext, ContextItem
        from backend.retrieval.retriever import SearchFilters
        items, n_cand, n_ex = [], 0, 0
        for ev in events:
            res = self.tools.search_documents(f"{ev['line_id']} {ev['date']} {q}", role, self.settings.RETRIEVAL_CANDIDATES,
                                              SearchFilters(dates=[ev["date"]]))
            ex = self.tools.referenced_chunks(res.results, role)
            c = build_context(res.results, ex, 7)
            n_cand += len(res.results)
            n_ex += len(ex)
            items += c.items
        merged = EvidenceContext([ContextItem(f"S{i + 1}", it.chunk, it.reliability, it.citable) for i, it in enumerate(items)],
                                 {"candidates": n_cand, "selected": len(items), "incidents": [e["downtime_id"] for e in events],
                                  "departments": sorted({it.chunk["department"] for it in items}),
                                  "confirmed_technical_records": sum(it.reliability == "confirmed_technical_record" for it in items)})
        return merged, n_cand, n_ex

    def _clarification(self, role, pq) -> dict | None:
        db = self.tools.db
        if db is None:
            return None
        try:
            lo, hi = self.tools.data_range()
            ev = top_events(db, role, lo, hi, pq.lines, n=5)
        except (AnalyticsAccessDenied, Exception):
            return None
        if not ev:
            return None
        return {"message": "Dəqiq tarix göstərilməyib. Hansı hadisəni nəzərdə tutursunuz?",
                "suggested_events": ev, "basis": "downtime_events (plansız, müddətə görə ən uzun hadisələr; SQL ilə hesablanıb)"}


def _dedupe(ws: list[Warning_]) -> list[Warning_]:
    seen, out = set(), []
    for w in ws:
        k = (w.code, w.message)
        if k not in seen:
            seen.add(k)
            out.append(w)
    return out


def fallback_analytics_text(calcs: list[AnalyticsResult]) -> str:
    parts = []
    for i, c in enumerate(calcs, 1):
        head = f"**{c.title}** (dövr: {c.period.date_from} – {c.period.date_to}{', defolt dövr' if c.period.defaulted else ''}) [H{i}]"
        if c.no_data:
            parts.append(head + ": məlumat tapılmadı.")
            continue
        rows = "; ".join(", ".join(f"{col}={val}" for col, val in zip(c.table.columns, r)) for r in c.table.rows[:5])
        extra = (" " + " ".join(c.caveats[:2])) if c.caveats else ""
        parts.append(f"{head}: {rows}.{extra}")
    return "\n\n".join(parts)
