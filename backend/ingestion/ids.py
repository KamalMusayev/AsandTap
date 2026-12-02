"""Deterministic, content-based identifiers and text normalisation (never Python hash())."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

_WS = re.compile(r"\s+")

# Record identifiers: PR-20261129-02, WO-..., QC-...-02B, HS-20261129-LOTO, SP-WO-20261129-01 ...
# LOT-* identifiers are lots, not records, and are extracted separately.
RECORD_ID_RE = re.compile(r"\b(?!LOT-)[A-Z]{1,4}(?:-[A-Z]{1,4})?-\d{8}(?:-[A-Z0-9]{1,6})?\b")
LOT_ID_RE = re.compile(r"\bLOT-\d{8}-[A-Z0-9]+\b")
LINE_ID_RE = re.compile(r"\bBL-0\d\b")
EQUIPMENT_ID_RE = re.compile(r"\bBL0\d-[A-Z]{3}-\d{2}\b")


def norm(s: str) -> str:
    return _WS.sub(" ", s).strip()


def stable_id(prefix: str, *parts: object, n: int = 16) -> str:
    h = hashlib.sha1("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()
    return f"{prefix}_{h[:n]}"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def unique(seq):
    return list(dict.fromkeys(seq))


def find_record_ids(text: str) -> list[str]:
    return unique(RECORD_ID_RE.findall(text))


def find_entities(text: str) -> dict[str, list[str]]:
    return {
        "lines": unique(LINE_ID_RE.findall(text)),
        "equipment_ids": unique(EQUIPMENT_ID_RE.findall(text)),
        "lot_ids": unique(LOT_ID_RE.findall(text)),
    }
