"""Small, transparent grid over the generic ranking knobs (uses the golden set: report this honestly as tuned-on-eval).
  python -m scripts.tune_ranking"""
from __future__ import annotations

import itertools
import sys
from dataclasses import replace

from backend.retrieval import evaluation as ev
from backend.retrieval.factory import build_retriever
from config import get_settings


def main() -> int:
    s = get_settings()
    golden = ev.load_golden(s.DATASET_DIR / "golden_questions.json")
    r = build_retriever()
    base = r.cfg
    rows = []
    for dd, pd, kp, nr, bw, rk in itertools.product([0.92], [1.0], [0.6], [0.8], [0.5, 0.75, 1.0], [10, 30, 60]):
        r.cfg = replace(base, dept_decay=dd, dup_decay=pd, kpi_prior=kp, no_record_prior=nr, bm25_weight=bw, rrf_k=rk)
        res = ev.run_golden(r, golden, configs={"h": dict(mode="hybrid")})["h"]["summary"]
        rows.append((dd, pd, kp, nr, res, bw, rk))
    rows.sort(key=lambda x: -(x[4]["ev_recall@10"] + x[4]["dept_coverage@10"] + x[4]["rr"]))
    print("dept_decay dup_decay kpi_prior no_rec | EV-R@5 EV-R@10 hit@10 MRR dept@10 allDepts@10")
    for dd, pd, kp, nr, m, bw, rk in rows[:12]:
        print(f"bm25_w={bw} rrf_k={rk:>3} | {m['ev_recall@5']:.3f} {m['ev_recall@10']:.3f} {m['ev_hit@10']:.3f} "
              f"{m['rr']:.3f} {m['dept_coverage@10']:.3f} {m['all_depts@10']:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
