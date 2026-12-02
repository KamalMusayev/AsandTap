"""Measured latencies of every pipeline stage (no LLM calls here; LLM/report timings are read from the real runs).
  python -m scripts.measure_performance"""
from __future__ import annotations

import json
import sqlite3
import statistics
import sys
import time
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
from config import get_settings  # noqa: E402

S = get_settings()


def ms(f, n=1):
    t = []
    for _ in range(n):
        t0 = time.perf_counter(); f(); t.append((time.perf_counter() - t0) * 1000)
    return round(statistics.mean(t), 1), round(max(t), 1)


def main() -> int:
    out: dict = {}
    t0 = time.perf_counter()
    from backend.agent.factory import build_agent
    agent = build_agent(S, llm_disabled=True)
    out["startup_total_s (BGE-M3 load + index + BM25 + DB)"] = round(time.perf_counter() - t0, 2)
    out["embedding_model_load_s"] = agent.tools.retriever.embedder.info.load_seconds
    out["embedding_device"] = agent.tools.retriever.embedder.info.device
    qs = ["29 noyabrda BL-02 niyə dayandı?", "WO-20261129-01 iş əmrində hansı təmir görülüb?", "18 oktyabr BL-03 niyə dayandı?", "noyabr satış qalığı", "BL-01 kompressor"]
    r = agent.tools.retriever
    r._qcache.clear()
    out["retrieval_cold_ms (incl. query embedding) mean/max"] = ms(lambda: [r.search(q, role="manager", top_k=20) for q in qs[:1]], 1)
    r._qcache.clear()
    cold = [ms(lambda q=q: r.search(q, role="manager", top_k=20))[0] for q in qs]
    out["retrieval_cold_ms mean"] = round(statistics.mean(cold), 1)
    out["retrieval_warm_ms mean"] = ms(lambda: [r.search(q, role="manager", top_k=20) for q in qs], 3)[0] / len(qs)
    from backend.analytics.metrics import METRICS, MetricRequest, run_metric
    out["sql_metric_ms (mean over 11 metrics, Nov)"] = ms(lambda: [run_metric(agent.tools.db, "manager", MetricRequest(m, "2026-11-01", "2026-11-30")) for m in METRICS], 3)[0] / len(METRICS)
    from backend.reports.generator import ReportGenerator
    from backend.reports.pdf import render_pdf
    from backend.reports.planner import plan_report
    spec = plan_report("2026-cı ilin noyabr ayı üzrə istehsalat hesabatını qrafiklərlə hazırla.", agent.ref_date, agent.tools.data_range())
    gen = ReportGenerator(agent.tools, None, S, agent.ref_date)
    box = {}
    def g(): box["doc"] = gen.generate(spec, "manager", "perf", "perf")
    out["report_collect_no_llm_ms (11 SQL + incident evidence)"] = ms(g)[0]
    pdf = Path("/tmp/_perf.pdf")
    out["pdf_render_ms (10-11 pages)"] = ms(lambda: render_pdf(box["doc"], pdf, {"name": "AsandTap", "tagline": ""}, "x"), 3)[0]
    out["pdf_bytes"] = pdf.stat().st_size
    c = sqlite3.connect(S.APP_DB_PATH)
    rows = [json.loads(x[0]) for x in c.execute("SELECT timings_json FROM reports WHERE status='completed' AND timings_json IS NOT NULL")]
    if rows:
        for k in ("collect_ms", "narrate_ms", "render_ms", "total_ms"):
            v = [x[k] for x in rows if k in x]
            out[f"REAL reports ({len(v)}): {k} min/median/max"] = [round(min(v)), round(statistics.median(v)), round(max(v))]
    ev = Path(S.APP_DB_PATH.parent.parent.parent / "reports/answer_eval.json")
    if ev.exists():
        e = json.loads(ev.read_text())["summary"]["latency_ms"]
        out["REAL LLM answers (27 unseen questions) mean/median/p95/max ms"] = [e["mean"], e["median"], e["p95"], e["max"]]
    import resource
    out["peak_rss_MB (this process)"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    Path(S.APP_DB_PATH.parent.parent.parent / "reports/performance.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
