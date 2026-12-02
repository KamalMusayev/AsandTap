"""Inspect generated chunks.
  python -m scripts.inspect_chunks --stats
  python -m scripts.inspect_chunks --date 2026-11-29 --contains BL-02 [--type prose] [--file 02_] [--record WO-20261129-01]
"""
from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter

from backend.ingestion.pipeline import load_outputs
from config.settings import PROJECT_ROOT


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--subset", action="store_true")
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--date"), ap.add_argument("--file", help="source file prefix, e.g. 02_")
    ap.add_argument("--type", choices=["prose", "table_row", "kpi_summary"])
    ap.add_argument("--record"), ap.add_argument("--contains")
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--json", action="store_true", help="print full chunk JSON")
    a = ap.parse_args()
    d = load_outputs(PROJECT_ROOT / "data/processed" / ("quickstart" if a.subset else "full"))
    chunks = d["retrieval_chunks"]
    if a.stats:
        print("chunks:", len(chunks), dict(Counter(c["chunk_type"] for c in chunks)))
        for t in ("prose", "table_row", "kpi_summary"):
            x = [c["est_tokens"] for c in chunks if c["chunk_type"] == t]
            print(f"  {t}: est tokens min/median/max = {min(x)}/{statistics.median(x)}/{max(x)}")
        print("per file:", dict(Counter(c["source_file"] for c in chunks)))
        print("chunks with evidence_refs:", sum(bool(c["evidence_refs"]) for c in chunks))
        return
    sel = [c for c in chunks
           if (not a.date or c["date"] == a.date) and (not a.file or c["source_file"].startswith(a.file))
           and (not a.type or c["chunk_type"] == a.type)
           and (not a.record or a.record in c["record_ids"] + c["inferred_record_ids"] + c["mentioned_record_ids"])
           and (not a.contains or a.contains in c["text"])]
    print(f"{len(sel)} chunks matched")
    for c in sel[: a.limit]:
        if a.json:
            print(json.dumps(c, ensure_ascii=False, indent=1))
            continue
        print(f"\n[{c['chunk_type']}] {c['source_file']} p.{c['page_number']} {c['date']} sec {c['section_no']} "
              f"records={c['record_ids']} inferred={c['inferred_record_ids']} evid={len(c['evidence_refs'])} "
              f"~{c['est_tokens']}tok\n  {c['text'][:300]}")


if __name__ == "__main__":
    main()
