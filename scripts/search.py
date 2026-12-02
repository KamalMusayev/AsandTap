"""Run one retrieval query.
  python -m scripts.search "29 noyabrda BL-02 istehsal xətti niyə dayandı?" [--role manager] [--mode hybrid|dense|bm25|compare]
"""
from __future__ import annotations

import argparse
import json
import sys

from backend.retrieval.factory import build_retriever
from backend.retrieval.retriever import SearchFilters
from config import get_settings


def show(resp, full=False):
    pq = resp.parsed
    print(f"  parsed: dates={pq.dates} range={pq.date_from}..{pq.date_to} lines={pq.lines} records={pq.record_ids} "
          f"| {resp.diagnostics.get('date_filter')} | {resp.diagnostics['candidate_chunks_after_filters']} candidates "
          f"| {resp.diagnostics.get('latency_ms')} ms")
    for r in resp.results:
        recs = ",".join(r["record_ids"]) or ("~" + ",".join(r["inferred_record_ids"]) if r["inferred_record_ids"] else "-")
        print(f"  #{r['rank']:>2} {r['final_score']:.4f} [d={r['dense_rank']} b={r['bm25_rank']}] {r['chunk_type']:<11} "
              f"{r['source_file'][:2]} p.{r['page_number']:<2} {r['date']} {r['department']:<11} rec={recs} "
              f"ev={len(r['evidence'])}")
        print(f"       {r['text'][:150].replace(chr(10), ' ')}")
        if full:
            print("      ", json.dumps(r["adjustments"], ensure_ascii=False), [e["evidence_id"] for e in r["evidence"]])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--role", default="manager", help="trusted internal role (NOT client-supplied in production)")
    ap.add_argument("--mode", default="hybrid", choices=["hybrid", "dense", "bm25", "compare"])
    ap.add_argument("--top-k", type=int, default=get_settings().RETRIEVAL_TOP_K)
    ap.add_argument("--subset", action="store_true")
    ap.add_argument("--department", action="append")
    ap.add_argument("--no-query-filters", action="store_true")
    ap.add_argument("--explain", action="store_true")
    a = ap.parse_args()
    r = build_retriever(subset=a.subset)
    f = SearchFilters(departments=a.department)
    for mode in (["dense", "bm25", "hybrid"] if a.mode == "compare" else [a.mode]):
        print(f"\n== {mode} | role={a.role} | {a.query}")
        show(r.search(a.query, role=a.role, top_k=a.top_k, mode=mode, filters=f,
                      use_query_filters=not a.no_query_filters), a.explain)
    return 0


if __name__ == "__main__":
    sys.exit(main())
