"""Run the six Stage-3 demonstration questions (hybrid, manager role).  python -m scripts.demo_queries"""
from __future__ import annotations

import sys

from backend.retrieval.factory import build_retriever

QUESTIONS = [
    "29 noyabrda BL-02 istehsal xətti niyə dayandı?",
    "29 noyabrda BL-03 xəttində hansı problem olub?",
    "29 noyabrda BL-02 dayanmasının keyfiyyətə təsiri təsdiqlənibmi?",
    "WO-20261129-01 iş əmrində hansı təmir görülüb?",
    "29 noyabrda hansı sifarişlər gecikib?",
    "Son dövrdə hansı avadanlıq problemləri daha çox qeydə alınıb?",
]


def main() -> int:
    r = build_retriever()
    for q in QUESTIONS:
        resp = r.search(q, role="manager", top_k=10)
        pq = resp.parsed
        print(f"\n=== {q}\n    parsed: dates={pq.dates} lines={pq.lines} records={pq.record_ids} "
              f"candidates={resp.diagnostics['candidate_chunks_after_filters']} latency={resp.diagnostics['latency_ms']}ms")
        for x in resp.results:
            rid = ",".join(x["record_ids"]) or "-"
            print(f" #{x['rank']} score={x['final_score']:.4f} dense#{x['dense_rank']} bm25#{x['bm25_rank']} "
                  f"{x['chunk_type']:<9} {x['source_file']} p.{x['page_number']} {x['date']} [{x['department']}] "
                  f"rec={rid} evid={[e['evidence_id'][3:9] for e in x['evidence']]} adj={list(x['adjustments'])}")
            print(f"      {x['text'][:140].replace(chr(10), ' ')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
