"""Validate ingestion outputs.  python -m scripts.validate_ingestion [--subset]"""
from __future__ import annotations

import argparse
import sys

from backend.ingestion.validate import validate
from backend.parsing.dataset import discover_dataset
from config import get_settings
from config.settings import PROJECT_ROOT


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--subset", action="store_true")
    a = ap.parse_args()
    root = get_settings().validate_dataset_dir()
    if a.subset:
        ds, out, csv_dir = discover_dataset(root / "QUICK_START_3_DAY_SUBSET"), PROJECT_ROOT / "data/processed/quickstart", None
    else:
        ds, out, csv_dir = discover_dataset(root), PROJECT_ROOT / "data/processed/full", root
    checks = validate(out, ds, csv_dir)
    for c in checks:
        print(f"[{'PASS' if c.ok else 'FAIL'}] {c.name}" + (f" — {c.detail}" if c.detail else ""))
        for p in c.problems:
            print("        ", p)
    failed = [c for c in checks if not c.ok]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
