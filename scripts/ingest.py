"""Ingest PDFs.  python -m scripts.ingest [--subset] [--rebuild]
Default: all 400 pages -> data/processed/full ; --subset: quick-start -> data/processed/quickstart"""
from __future__ import annotations

import argparse
import json
import logging
import sys

from backend.ingestion.pipeline import ingest
from backend.parsing.dataset import DatasetError, discover_dataset
from config import get_settings
from config.settings import PROJECT_ROOT


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--subset", action="store_true", help="ingest QUICK_START_3_DAY_SUBSET (24 pages)")
    ap.add_argument("--rebuild", action="store_true", help="ignore up-to-date check and re-ingest")
    a = ap.parse_args()
    logging.basicConfig(level=logging.WARNING)
    s = get_settings()
    root = s.validate_dataset_dir()
    try:
        if a.subset:
            root, out = root / "QUICK_START_3_DAY_SUBSET", PROJECT_ROOT / "data/processed/quickstart"
        else:
            out = PROJECT_ROOT / "data/processed/full"
        res = ingest(discover_dataset(root), out, rebuild=a.rebuild)
    except DatasetError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    r = res.report
    print("UP TO DATE (inputs unchanged; use --rebuild to force)" if res.skipped else "INGESTED")
    for k in ("processed_pdfs", "processed_pages", "text_blocks", "tables", "structured_table_rows",
              "chunks", "chunks_by_type", "evidence_spans_total", "evidence_spans_linked",
              "evidence_spans_missing", "parsing_errors", "empty_pages", "processing_seconds"):
        print(f"  {k}: {r[k]}")
    print(f"  output: {out}")
    return 0 if r["parsing_errors"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
