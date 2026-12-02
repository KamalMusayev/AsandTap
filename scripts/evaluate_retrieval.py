"""Full golden-question evaluation (dense vs BM25 vs hybrid) + identifier/line/access/latency checks.
  python -m scripts.evaluate_retrieval [--no-query-filters] [--errors] [--subset]
Writes reports/retrieval_eval.json"""
from __future__ import annotations

import argparse
import json
import sys

from backend.retrieval import evaluation as ev
from backend.retrieval.factory import build_retriever
from config import get_settings
from config.settings import PROJECT_ROOT


def table(res: dict, key="summary") -> None:
    cols = ["ev_recall@5", "ev_recall@10", "ev_recall@20", "ev_hit@5", "ev_hit@10", "rr", "page_recall@10", "dept_coverage@5",
            "dept_coverage@10", "all_depts@10", "date_precision@5"]
    print(f"{'config':<13}" + "".join(f"{c.replace('ev_', 'EV-').replace('rr', 'MRR'):>14}" for c in cols))
    for name, r in res.items():
        print(f"{name:<13}" + "".join(f"{(r[key][c] if r[key][c] is not None else float('nan')):>14.3f}" for c in cols))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--subset", action="store_true")
    ap.add_argument("--no-query-filters", action="store_true", help="do not use date filters derived from the question")
    ap.add_argument("--errors", action="store_true", help="print failure analysis")
    ap.add_argument("--role", default="manager")
    a = ap.parse_args()
    s = get_settings()
    golden = ev.load_golden(s.DATASET_DIR / "golden_questions.json")
    r = build_retriever(subset=a.subset)
    qf = not a.no_query_filters
    res = ev.run_golden(r, golden, role=a.role, use_query_filters=qf)
    print(f"Golden questions: {len(golden)} | role={a.role} | query-derived date filter={'on' if qf else 'off'}\n")
    print("== all questions (evidence-level matching; MRR = first chunk containing expected evidence)")
    table(res)
    n3 = res["hybrid-full"]["n_multi_dept_questions"]
    print(f"\n== questions needing >=3 departments (n={n3})")
    table(res, "summary_3plus_departments")

    nofilter = ev.run_golden(r, golden, role=a.role, use_query_filters=False) if qf else None
    if nofilter:
        print("\n== same, WITHOUT query-derived date filter (pure ranking quality)")
        table(nofilter)

    fails = ev.analyze_failures(r, golden, res["hybrid-full"]["per_question"], role=a.role)
    print(f"\n== hybrid-full: {len(fails)} expected evidence items missing from top-10")
    from collections import Counter
    print(dict(Counter(f["cause"] for f in fails)))
    if a.errors:
        for f in fails:
            print(f"  {f['case_id']} [{f['cause']}] {f['record_id']}: {f['missing'][:70]} -> {f['detail']}")

    print("\n== record-id probes (independent of golden): top1 / top3 over", end=" ")
    probes = ev.identifier_probes(r)
    print(next(iter(probes.values()))["n"], "ids")
    for k, v in probes.items():
        print(f"  {k:<13} top1={v['top1']:.3f} top3={v['top3']:.3f}")
    lines = ev.line_disambiguation(r, golden)
    print("\n== line disambiguation (top-5 chunks that discuss ONLY another line)")
    for k, v in lines.items():
        print(f"  {k:<13} {v}")
    acc = ev.access_checks(r, golden)
    print("\n== access control (every result must list the caller's role)")
    for role, v in acc["roles"].items():
        print(f"  {role:<12} {v}")
    print("  unknown role rejected:", acc["unknown_role_rejected"])
    lat = ev.latency_stats(r, [q["question_az"] for q in golden])
    print("\n== hybrid latency:", lat)

    out = {"settings": s.safe_dict(), "role": a.role, "query_filters": qf, "results": res,
           "results_no_query_filter": nofilter, "failures": fails, "probes": probes, "line_disambiguation": lines,
           "access": acc, "latency": lat, "index_manifest": r.dense.manifest}
    path = PROJECT_ROOT / "reports/retrieval_eval.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), "utf-8")
    print("\nsaved", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
