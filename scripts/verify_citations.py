"""Verify citation anchors. Usage: python -m scripts.verify_citations [--n 200 | --all]"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter

from backend.parsing.citations import verify_sample
from backend.parsing.dataset import discover_dataset, load_source_spans
from config import get_settings


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    s = get_settings()
    ds = discover_dataset(s.validate_dataset_dir())
    spans = load_source_spans(ds.source_spans_path)
    n = len(spans) if a.all else a.n
    res = verify_sample(spans, ds.pdf, n=n)
    ok = [r for r in res if r.ok]
    print(f"Checked {len(res)} spans: {len(ok)} fully OK, {len(res) - len(ok)} failed")
    for k in ("text_found", "search_hit", "rects_in_bounds", "rects_match_search"):
        print(f"  {k}: {sum(getattr(r, k) for r in res)}/{len(res)}")
    probs = Counter(p for r in res for p in r.problems)
    print("  problems:", dict(probs) or "none")
    for r in [r for r in res if not r.ok][:10]:
        print("  FAIL", r.source_file, r.page_number, r.record_id, r.problems)
    (s.DATASET_DIR.parent / "reports" / "citation_verification.json").write_text(
        json.dumps([r.__dict__ | {"ok": r.ok} for r in res], ensure_ascii=False, indent=1))
    return 0 if len(ok) == len(res) else 1


if __name__ == "__main__":
    sys.exit(main())
