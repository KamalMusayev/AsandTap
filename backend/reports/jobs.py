"""Report job lifecycle: queued -> collecting -> narrating -> rendering -> completed | failed (real states, no fake percentages).
One worker thread keeps the local setup simple and the GPU/embedder uncontended; identical in-flight requests are de-duplicated."""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor

from backend.accounts.stores import ReportStore
from backend.reports.generator import ReportError, ReportGenerator
from backend.reports.pdf import render_pdf
from backend.reports.planner import ReportSpec, plan_report

logger = logging.getLogger(__name__)


class ReportJobs:
    def __init__(self, store: ReportStore, agent_getter, settings, brand_getter):
        self.store, self.agent_getter, self.settings, self.brand = store, agent_getter, settings, brand_getter
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="report")
        store.fail_stale()

    def plan(self, text: str) -> ReportSpec:
        a = self.agent_getter()
        return plan_report(text, a.ref_date, a.tools.data_range())

    def submit(self, user, text: str, spec: ReportSpec, conversation_id: str | None) -> tuple[str, bool]:
        rid, dup = self.store.create(user.id, text, conversation_id)
        if not dup:
            self.pool.submit(self._run, rid, user, text, spec)
        return rid, dup

    def _run(self, rid: str, user, text: str, spec: ReportSpec) -> None:
        t0 = time.perf_counter()
        try:
            agent = self.agent_getter()
            gen = ReportGenerator(agent.tools, agent.llm, self.settings, agent.ref_date)
            doc = gen.generate(spec, user.role, rid, text, on_stage=lambda s: self.store.set_stage(rid, s))
            if time.perf_counter() - t0 > self.settings.REPORT_TIMEOUT_SECONDS:
                raise ReportError("timeout", "Hesabat yaradılması vaxt limitini aşdı")
            self.store.set_stage(rid, "rendering", title=doc.title)
            t1 = time.perf_counter()
            pdf = render_pdf(doc, self.store.dir / f"{rid}.pdf", self.brand(), prepared_for=user.display_name or user.username)
            timings = {**doc.generation["timings_ms"], "render_ms": pdf["render_ms"], "pdf_bytes": pdf["bytes"],
                       "total_ms": round((time.perf_counter() - t0) * 1000, 1)}
            doc.generation["timings_ms"] = timings
            self.store.set_stage(rid, "completed", title=doc.title, content=doc.model_dump(mode="json"), pdf_path=f"{rid}.pdf", timings=timings)
        except ReportError as e:
            self.store.set_stage(rid, "failed", error=e.message)
        except Exception:
            logger.exception("report job failed")
            self.store.set_stage(rid, "failed", error="Hesabat yaradılarkən daxili xəta baş verdi")
