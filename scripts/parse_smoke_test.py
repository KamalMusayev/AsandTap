"""Parse representative pages. Usage: python -m scripts.parse_smoke_test"""
from __future__ import annotations

import json
import sys

from backend.parsing.dataset import discover_dataset, load_page_index
from backend.parsing.pymupdf_parser import get_parser
from config import get_settings

# (pdf, page): page 49 = the 29 November scenario in production/maintenance/shift
SAMPLES = [
    ("01_Production_Shift_and_Downtime.pdf", 49),
    ("02_Maintenance_Repair_And_PM_Orders.pdf", 49),
    ("03_Quality_Lab_And_Disposition.pdf", 49),
    ("04_Operator_Shift_Handover.pdf", 49),
    ("01_Production_Shift_and_Downtime.pdf", 1),
]


def main() -> int:
    s = get_settings()
    ds = discover_dataset(s.validate_dataset_dir())
    parser = get_parser(s.PARSER_BACKEND, load_page_index(ds.page_index_path))
    out = []
    for name, pno in SAMPLES:
        pc = parser.parse_page(ds.pdf(name), pno)
        kinds = {}
        for e in pc.elements:
            kinds[e.element_type.value] = kinds.get(e.element_type.value, 0) + 1
        first = next(e for e in pc.elements if e.element_type.value == "text" and e.record_id)
        print(f"\n== {name} p.{pno} | {pc.char_count} chars | elements={kinds} "
              f"| tables={pc.has_tables} images={pc.has_images}")
        print(f"   date={first.date} dept={first.department} roles={first.access_roles}")
        print(f"   record_id={first.record_id} bbox={first.bounding_box}")
        print(f"   text: {first.text[:160]!r}")
        out.append(pc.model_dump(mode="json"))
    path = s.DATASET_DIR.parent / "reports" / "parse_smoke_test.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\nFull output: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
