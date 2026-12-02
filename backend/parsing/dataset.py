"""Read-only dataset discovery and metadata loaders."""
from __future__ import annotations

import csv
import json
import logging
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


class DatasetError(RuntimeError):
    pass


@dataclass(frozen=True)
class Dataset:
    root: Path
    pdfs: list[Path]  # the primary PDFs only (not demo/quick-start copies)
    manifest: dict
    source_spans_path: Path | None
    golden_questions_path: Path | None
    sqlite_path: Path | None
    page_index_path: Path | None

    def pdf(self, name: str) -> Path:
        for p in self.pdfs:
            if p.name == name:
                return p
        raise DatasetError(f"PDF not in primary dataset: {name}")


def find_dataset_dir(search_root: Path) -> Path | None:
    """Find a dataset directory (contains manifest.json with a 'pdfs' list) under search_root."""
    for cand in sorted(search_root.iterdir()):
        mf = cand / "manifest.json"
        if cand.is_dir() and mf.is_file():
            try:
                if "pdfs" in json.loads(mf.read_text(encoding="utf-8")):
                    return cand
            except (OSError, json.JSONDecodeError):
                continue
    return None


def _opt(p: Path) -> Path | None:
    return p if p.is_file() else None


def discover_dataset(root: Path) -> Dataset:
    root = Path(root)
    if not root.is_dir():
        raise DatasetError(f"Dataset directory not found: {root}")
    manifest: dict = {}
    mf = root / "manifest.json"
    if mf.is_file():
        manifest = json.loads(mf.read_text(encoding="utf-8"))
    names = manifest.get("pdfs") or sorted(p.name for p in root.glob("[0-9][0-9]_*.pdf"))
    pdfs = []
    for n in names:
        p = root / n  # top-level only: QUICK_START_3_DAY_SUBSET/ and EXAMPLES/ are excluded
        if not p.is_file():
            raise DatasetError(f"PDF listed in manifest is missing: {p}")
        pdfs.append(p)
    if not pdfs:
        raise DatasetError(f"No primary PDFs found in {root}")
    return Dataset(
        root=root,
        pdfs=pdfs,
        manifest=manifest,
        source_spans_path=_opt(root / "source_spans.jsonl"),
        golden_questions_path=_opt(root / "golden_questions.json"),
        sqlite_path=_opt(root / "factory_analytics.sqlite"),
        page_index_path=_opt(root / "document_page_index.csv"),
    )


def load_source_spans(path: Path) -> list[dict]:
    """Load citation anchors. Malformed lines raise (never silently dropped)."""
    spans = []
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                spans.append(json.loads(line))
            except json.JSONDecodeError as e:
                raise DatasetError(f"{path.name}:{i} malformed JSON: {e}") from e
    return spans


def load_page_index(path: Path) -> dict[tuple[str, int], dict]:
    """(source_file, page_number) -> row with date/department/record_ids/access_roles."""
    out: dict[tuple[str, int], dict] = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            out[(row["source_file"], int(row["page_number"]))] = row
    return out


def split_roles(s: str | None) -> list[str]:
    return [r for r in (s or "").split(";") if r]
