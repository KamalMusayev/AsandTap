"""Persistent NumPy dense index with a manifest that detects stale / mismatched indexes."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from backend.retrieval.embedder import MODEL_DIM, Embedder
from backend.retrieval.retrieval_text import EMBED_TEXT_VERSION
from backend.retrieval.store import ChunkStore

VECTORS, IDS, MANIFEST = "embeddings.npy", "chunk_ids.json", "manifest.json"


class StaleIndexError(RuntimeError):
    pass


def fingerprint(store: ChunkStore, model_name: str, max_seq_length: int) -> str:
    h = hashlib.sha256()
    h.update(f"{store.chunks_sha256}|{EMBED_TEXT_VERSION}|{model_name}|{max_seq_length}".encode())
    return h.hexdigest()


@dataclass
class DenseIndex:
    vectors: np.ndarray
    chunk_ids: list[str]
    manifest: dict

    # ------------------------------------------------------------------ build
    @classmethod
    def build(cls, store: ChunkStore, embedder: Embedder, out_dir: Path, batch_size: int | None = None,
              max_seq_length: int = 512, progress=None) -> "DenseIndex":
        t0 = time.time()
        texts = store.retrieval_texts
        bs = batch_size or embedder.batch_size
        parts = []
        for i in range(0, len(texts), bs * 8):  # sub-batches so progress can be shown
            parts.append(embedder.encode(texts[i:i + bs * 8], batch_size=bs))
            if progress:
                progress(min(i + bs * 8, len(texts)), len(texts))
        vectors = np.vstack(parts).astype(np.float32)
        secs = time.time() - t0
        ids = [c["chunk_id"] for c in store.chunks]
        manifest = {
            "embedding_model": embedder.info.name, "model_revision": embedder.info.revision,
            "dimension": int(vectors.shape[1]), "num_chunks": len(ids), "dtype": "float32",
            "normalized": True, "similarity": "cosine (dot product of L2-normalised vectors)",
            "source_chunks_file": store.chunks_path.name, "source_chunks_sha256": store.chunks_sha256,
            "embed_text_version": EMBED_TEXT_VERSION, "max_seq_length": max_seq_length,
            "batch_size": bs, "device": embedder.info.device,
            "fingerprint": fingerprint(store, embedder.info.name, max_seq_length),
            "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "build_seconds": round(secs, 2),
        }
        idx = cls(vectors, ids, manifest)
        idx._validate_arrays()
        idx.save(out_dir)
        return idx

    def save(self, out_dir: Path) -> None:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=".idx-", dir=out_dir))
        try:
            np.save(tmp / VECTORS, self.vectors)
            (tmp / IDS).write_text(json.dumps(self.chunk_ids), "utf-8")
            self.manifest["vectors_sha256"] = hashlib.sha256((tmp / VECTORS).read_bytes()).hexdigest()
            self.manifest["index_bytes"] = (tmp / VECTORS).stat().st_size
            (tmp / MANIFEST).write_text(json.dumps(self.manifest, ensure_ascii=False, indent=2), "utf-8")
            for n in (VECTORS, IDS, MANIFEST):
                os.replace(tmp / n, out_dir / n)
        finally:
            for p in tmp.glob("*"):
                p.unlink()
            tmp.rmdir()

    # ------------------------------------------------------------------ load / validate
    @classmethod
    def load(cls, index_dir: Path, store: ChunkStore, model_name: str = "BAAI/bge-m3",
             max_seq_length: int = 512, model_revision: str | None = None) -> "DenseIndex":
        d = Path(index_dir)
        if not (d / MANIFEST).is_file():
            raise StaleIndexError(f"no index at {d}; run `python -m scripts.build_index`")
        man = json.loads((d / MANIFEST).read_text("utf-8"))
        if man["embedding_model"] != model_name:
            raise StaleIndexError(f"index built with {man['embedding_model']}, requested {model_name}")
        if model_revision and man.get("model_revision") and man["model_revision"] != model_revision:
            raise StaleIndexError(f"index model revision {man['model_revision']} != {model_revision}")
        if man["fingerprint"] != fingerprint(store, model_name, max_seq_length):
            raise StaleIndexError("index is stale: chunk data, embedding text version or settings changed; rebuild it")
        vectors = np.load(d / VECTORS)
        ids = json.loads((d / IDS).read_text("utf-8"))
        idx = cls(vectors, ids, man)
        idx._validate_arrays()
        if ids != [c["chunk_id"] for c in store.chunks]:
            raise StaleIndexError("vector/chunk alignment mismatch")
        if hashlib.sha256((d / VECTORS).read_bytes()).hexdigest() != man["vectors_sha256"]:
            raise StaleIndexError("embeddings.npy was modified after build")
        return idx

    def _validate_arrays(self) -> None:
        v = self.vectors
        if v.ndim != 2 or v.shape[1] != MODEL_DIM or v.shape[1] != self.manifest["dimension"]:
            raise StaleIndexError(f"bad embedding shape {v.shape}")
        if v.shape[0] != len(self.chunk_ids) or v.shape[0] != self.manifest["num_chunks"]:
            raise StaleIndexError("vector count != chunk id count")
        if not np.isfinite(v).all():
            raise StaleIndexError("non-finite embeddings")
        if not np.allclose(np.linalg.norm(v, axis=1), 1.0, atol=1e-3):
            raise StaleIndexError("embeddings are not L2-normalised")

    def scores(self, qvec: np.ndarray) -> np.ndarray:
        return self.vectors @ qvec
