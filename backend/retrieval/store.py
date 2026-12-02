"""Read-only chunk/evidence store with referential-integrity checks (never modifies Stage 2 files)."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from backend.ingestion.pipeline import read_jsonl
from backend.ingestion.ids import sha256_file


class RetrievalDataError(RuntimeError):
    pass


@dataclass
class ChunkStore:
    chunks: list[dict]
    evidence: dict[str, dict]
    chunks_path: Path
    chunks_sha256: str
    _texts: list[str] | None = None

    @classmethod
    def load(cls, processed_dir: Path) -> "ChunkStore":
        d = Path(processed_dir)
        cp, ep = d / "retrieval_chunks.jsonl", d / "evidence_index.jsonl"
        for p in (cp, ep):
            if not p.is_file():
                raise RetrievalDataError(f"missing {p}; run `python -m scripts.ingest` first")
        chunks = read_jsonl(cp)
        evidence = {e["evidence_id"]: e for e in read_jsonl(ep)}
        store = cls(chunks, evidence, cp, sha256_file(cp))
        store.validate()
        return store

    @property
    def retrieval_texts(self) -> list[str]:
        if self._texts is None:
            from backend.retrieval.retrieval_text import build_retrieval_texts
            self._texts = build_retrieval_texts(self.chunks)
        return self._texts

    def validate(self) -> None:
        ids = [c["chunk_id"] for c in self.chunks]
        if len(ids) != len(set(ids)):
            raise RetrievalDataError("duplicate chunk ids")
        for c in self.chunks:
            for ref in c["evidence_refs"] + c["related_evidence_refs"]:
                if ref not in self.evidence:
                    raise RetrievalDataError(f"chunk {c['chunk_id']} references unknown evidence {ref}")

    def evidence_for(self, chunk: dict) -> list[dict]:
        """Evidence records contained verbatim in the chunk (citable)."""
        return [self.evidence[r] for r in chunk["evidence_refs"]]

    def related_evidence_for(self, chunk: dict) -> list[dict]:
        """Evidence sharing the chunk's record id (e.g. table rows -> prose spans); not contained in the chunk."""
        return [self.evidence[r] for r in chunk["related_evidence_refs"]]
