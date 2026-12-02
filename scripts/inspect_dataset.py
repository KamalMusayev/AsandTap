"""Dataset inspection CLI.  Usage: python -m scripts.inspect_dataset [--dataset DIR] [--json]"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

import pymupdf

from backend.parsing.dataset import DatasetError, discover_dataset, load_page_index, load_source_spans
from config import get_settings

OCR_CHAR_THRESHOLD = 30


def inspect(dataset_dir: Path) -> dict:
    ds = discover_dataset(dataset_dir)
    report: dict = {"dataset_dir": str(ds.root), "pdfs": [], "problems": []}
    total_pages = 0
    for pdf in ds.pdfs:
        with pymupdf.open(pdf) as doc:
            chars, tbl_pages, img_pages, ocr_pages, per_page = [], 0, 0, [], []
            for i, page in enumerate(doc, 1):
                n = len(page.get_text())
                has_t = bool(page.find_tables().tables)
                n_img = len(page.get_image_info())
                chars.append(n)
                tbl_pages += has_t
                img_pages += bool(n_img)
                if n < OCR_CHAR_THRESHOLD:
                    ocr_pages.append(i)
                per_page.append((i, n, has_t, n_img))
            report["pdfs"].append({
                "file": pdf.name, "pages": doc.page_count,
                "chars_min": min(chars), "chars_avg": round(sum(chars) / len(chars)),
                "chars_max": max(chars), "pages_with_tables": tbl_pages,
                "pages_with_images": img_pages, "pages_needing_ocr": ocr_pages,
            })
            total_pages += doc.page_count
    report["total_pdfs"] = len(ds.pdfs)
    report["total_pages"] = total_pages
    report["manifest_expected"] = {"pdfs": len(ds.manifest.get("pdfs", [])),
                                   "pages": ds.manifest.get("total_pages")}
    if ds.manifest.get("total_pages") and ds.manifest["total_pages"] != total_pages:
        report["problems"].append("page total differs from manifest")

    if ds.source_spans_path:
        spans = load_source_spans(ds.source_spans_path)
        report["source_spans"] = {"count": len(spans), "expected": ds.manifest.get("source_spans")}
    else:
        report["source_spans"] = None
        report["problems"].append("source_spans.jsonl missing")
    if ds.golden_questions_path:
        report["golden_questions"] = len(json.loads(ds.golden_questions_path.read_text("utf-8")))
    else:
        report["golden_questions"] = None
        report["problems"].append("golden_questions.json missing")
    if ds.sqlite_path:
        with sqlite3.connect(f"file:{ds.sqlite_path}?mode=ro", uri=True) as c:
            report["sqlite_tables"] = [r[0] for r in c.execute(
                "select name from sqlite_master where type='table' order by 1")]
    else:
        report["sqlite_tables"] = None
        report["problems"].append("factory_analytics.sqlite missing")
    if ds.page_index_path:
        report["page_index_rows"] = len(load_page_index(ds.page_index_path))
    return report


def print_report(r: dict) -> None:
    print(f"Dataset: {r['dataset_dir']}")
    print(f"{'PDF':<46}{'pages':>6}{'chars min/avg/max':>20}{'tbl pg':>8}{'img pg':>8}{'OCR pg':>8}")
    for p in r["pdfs"]:
        print(f"{p['file']:<46}{p['pages']:>6}"
              f"{p['chars_min']:>7}/{p['chars_avg']}/{p['chars_max']:<8}"
              f"{p['pages_with_tables']:>8}{p['pages_with_images']:>8}{len(p['pages_needing_ocr']):>8}")
    print(f"\nPrimary PDFs: {r['total_pdfs']}   Total pages: {r['total_pages']}")
    print(f"source_spans: {r['source_spans']}")
    print(f"golden_questions: {r['golden_questions']}")
    print(f"sqlite tables: {r['sqlite_tables']}")
    print(f"page index rows: {r.get('page_index_rows')}")
    print("Problems:", r["problems"] or "none")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dataset", type=Path, help="override DATASET_DIR")
    ap.add_argument("--json", type=Path, help="also write the report to this JSON file")
    a = ap.parse_args()
    try:
        s = get_settings()
        r = inspect(a.dataset or s.validate_dataset_dir())
    except (DatasetError, FileNotFoundError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print_report(r)
    if a.json:
        a.json.parent.mkdir(parents=True, exist_ok=True)
        a.json.write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
    return 1 if r["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
