"""Independently testable tools used by the orchestrator."""
from __future__ import annotations

from collections import defaultdict

from backend.agent.evidence import CitationValidator
from backend.analytics import policy
from backend.analytics.db import AnalyticsDB, AnalyticsDBError
from backend.analytics.events import linked_work_orders
from backend.analytics.metrics import (AnalyticsAccessDenied, MetricRequest, run_metric)
from backend.analytics.planner import AnalyticsPlan
from backend.analytics.schemas import AnalyticsResult
from backend.retrieval.retriever import AccessError, Retriever, SearchFilters, SearchResponse


class AgentTools:
    def __init__(self, retriever: Retriever, db: AnalyticsDB | None, candidates: int = 20):
        self.retriever, self.db, self.candidates = retriever, db, candidates
        self.store = retriever.store
        self._by_record: dict[str, list[str]] = defaultdict(list)
        for e in self.store.evidence.values():
            self._by_record[e["record_id"]].append(e["evidence_id"])

    # -- search_documents -------------------------------------------------------------
    def search_documents(self, question: str, role: str, top_k: int | None = None,
                         filters: SearchFilters | None = None) -> SearchResponse:
        return self.retriever.search(question, role=role, top_k=top_k or self.candidates, filters=filters)

    # -- get_event_evidence ------------------------------------------------------------
    def get_event_evidence(self, role: str, record_ids: list[str], dates: list[str] | None = None, limit: int = 12) -> list[dict]:
        """Exact (ID-based) lookup of record chunks, role-filtered."""
        return self.retriever.fetch_by_record_ids(record_ids, role=role, dates=dates, limit=limit)

    def referenced_chunks(self, results: list[dict], role: str, cap: int = 8) -> list[dict]:
        """Records that retrieved chunks explicitly cite (same date), as citable prose chunks."""
        out, seen = [], {r["chunk_id"] for r in results}
        for r in results[:10]:
            for rid in r["mentioned_record_ids"]:
                for c in self.get_event_evidence(role, [rid], dates=[r["date"]], limit=3):
                    if c["chunk_id"] not in seen and c["chunk_type"] == "prose" and c["evidence"]:
                        seen.add(c["chunk_id"])
                        out.append(c)
        # verified incident -> work-order relationship from the structured records (the confirmed diagnosis lives in the WO)
        if self.db is not None:
            dts = [rid for r in results for rid in (*r["record_ids"], *r["mentioned_record_ids"]) if rid.startswith("DT-")]
            try:
                links = linked_work_orders(self.db, role, dts)
            except AnalyticsDBError:
                links = {}
            for dt, wo in links.items():
                date = f"{dt[3:7]}-{dt[7:9]}-{dt[9:11]}"
                for c in self.get_event_evidence(role, [wo], dates=[date], limit=6):
                    if c["chunk_id"] not in seen and c["chunk_type"] == "prose" and c["evidence"]:
                        seen.add(c["chunk_id"])
                        out.append(c)
        return out[:cap + 6]

    # -- query_analytics ---------------------------------------------------------------
    def query_analytics(self, role: str, plan: AnalyticsPlan) -> tuple[list[AnalyticsResult], list[dict]]:
        """-> (results, problems). Access denials/DB failures become problems, never silent."""
        results, problems = [], []
        if self.db is None:
            return [], [{"code": "analytics_unavailable", "message": "Analitik verilənlər bazası mövcud deyil"}]
        for req in plan.requests:
            try:
                r = run_metric(self.db, role, req)
                r.evidence_links = self.evidence_for_records(r.record_refs, role)
                results.append(r)
            except AnalyticsAccessDenied as e:
                problems.append({"code": "analytics_access_denied", "metric": req.metric,
                                 "message": f"'{role}' rolu bu hesablama üçün lazım olan məlumata ({', '.join(e.departments)}) çıxış hüququna malik deyil"})
            except (AnalyticsDBError, ValueError) as e:
                problems.append({"code": "analytics_error", "metric": req.metric, "message": "Hesablama icra oluna bilmədi"})
        return results, problems

    def evidence_for_records(self, record_ids: list[str], role: str, cap: int = 40) -> list[str]:
        out = []
        for rid in record_ids:
            for eid in self._by_record.get(rid, []):
                if role in self.store.evidence[eid]["access_roles"] and eid not in out:
                    out.append(eid)
        return out[:cap]

    # -- validate_citations ------------------------------------------------------------
    def validate_citations(self, role: str, evidence_ids: list[str], allowed: set[str] | None = None):
        v = CitationValidator(self.store, role, allowed)
        ok, bad = [], []
        for i in evidence_ids:
            good, why = v.check(i)
            (ok if good else bad).append(i if good else (i, why))
        return ok, bad

    def data_range(self) -> tuple[str, str]:
        dates = [c["date"] for c in self.retriever.store.chunks]
        return min(dates), max(dates)

    def known_roles(self) -> list[str]:
        return self.retriever.roles_known
