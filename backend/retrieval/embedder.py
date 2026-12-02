"""BAAI/bge-m3 dense embedder (Sentence Transformers) with verified device selection."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import numpy as np

logger = logging.getLogger(__name__)
MODEL_DIM = 1024


@dataclass
class ModelInfo:
    name: str
    revision: str | None
    dim: int
    device: str
    load_seconds: float


def _probe_device(model, device: str) -> bool:
    """MPS may report available yet fail on an op; run a real forward pass and compare to sanity."""
    try:
        v = model.encode(["Sınaq cümləsi: BL-02 xətti dayandı."], convert_to_numpy=True,
                         normalize_embeddings=True)
        return bool(np.isfinite(v).all() and v.shape[1] == MODEL_DIM
                    and abs(float(np.linalg.norm(v[0])) - 1.0) < 1e-3)
    except Exception as e:  # unsupported op, OOM, ...
        logger.warning("device %s failed probe: %s", device, e)
        return False


class Embedder:
    def __init__(self, model_name: str = "BAAI/bge-m3", device: str = "auto",
                 batch_size: int = 16, max_seq_length: int = 512):
        import torch
        from sentence_transformers import SentenceTransformer

        self.batch_size = batch_size
        t0 = time.time()
        want = device
        if device == "auto":
            want = "mps" if torch.backends.mps.is_available() else "cpu"
        model = self._load(SentenceTransformer, model_name, want)
        model.max_seq_length = max_seq_length
        if want == "mps" and not _probe_device(model, "mps"):
            logger.warning("MPS probe failed; falling back to CPU")
            model = self._load(SentenceTransformer, model_name, "cpu")
            model.max_seq_length = max_seq_length
            want = "cpu"
        self.model = model
        rev = getattr(getattr(model[0].auto_model, "config", None), "_commit_hash", None)
        if not rev:
            try:  # revision = snapshot directory name of the cached model
                from pathlib import Path

                from huggingface_hub import snapshot_download
                rev = Path(snapshot_download(model_name, local_files_only=True)).name
            except Exception:
                rev = None
        self.info = ModelInfo(model_name, rev, model.get_sentence_embedding_dimension(), want,
                              round(time.time() - t0, 2))
        if self.info.dim != MODEL_DIM:
            raise RuntimeError(f"{model_name} produced dim {self.info.dim}, expected {MODEL_DIM}")

    @staticmethod
    def _load(cls, model_name: str, device: str):
        """Prefer the local Hugging Face cache (no network); download only if it is absent."""
        try:
            return cls(model_name, device=device, local_files_only=True)
        except Exception as e:
            logger.warning("model not in local cache (%s); trying network", type(e).__name__)
            return cls(model_name, device=device)

    def encode(self, texts: list[str], batch_size: int | None = None) -> np.ndarray:
        """L2-normalised float32 vectors (so dot product == cosine similarity)."""
        import torch
        with torch.inference_mode():
            v = self.model.encode(texts, batch_size=batch_size or self.batch_size,
                                  convert_to_numpy=True, normalize_embeddings=True,
                                  show_progress_bar=False)
        v = v.astype(np.float32)
        if not np.isfinite(v).all():
            raise RuntimeError("non-finite values in embeddings")
        return v
