"""Assemble a Retriever from project settings (persistent index is reused when valid)."""
from __future__ import annotations

import logging
from pathlib import Path

from backend.retrieval.bm25 import BM25Index
from backend.retrieval.dense_index import DenseIndex
from backend.retrieval.embedder import Embedder
from backend.retrieval.retriever import RankingConfig, Retriever
from backend.retrieval.store import ChunkStore
from config import Settings, get_settings
from config.settings import PROJECT_ROOT

logger = logging.getLogger(__name__)


def paths(subset: bool) -> tuple[Path, Path]:
    name = "quickstart" if subset else "full"
    return PROJECT_ROOT / "data/processed" / name, PROJECT_ROOT / "data/index" / name


def ranking_config(s: Settings) -> RankingConfig:
    return RankingConfig(rrf_k=s.RRF_K, dense_weight=s.DENSE_WEIGHT, bm25_weight=s.BM25_WEIGHT,
                         pool=s.CANDIDATE_POOL)


def make_embedder(s: Settings) -> Embedder:
    return Embedder(s.EMBEDDING_MODEL, s.EMBEDDING_DEVICE, s.EMBEDDING_BATCH_SIZE, s.EMBEDDING_MAX_SEQ_LENGTH)


def build_retriever(subset: bool = False, settings: Settings | None = None, embedder: Embedder | None = None,
                    rebuild_index: bool = False, config: RankingConfig | None = None) -> Retriever:
    s = settings or get_settings()
    proc, idx_dir = paths(subset)
    store = ChunkStore.load(proc)
    emb = embedder or make_embedder(s)
    dense = None
    if not rebuild_index:
        dense = DenseIndex.load(idx_dir, store, s.EMBEDDING_MODEL, s.EMBEDDING_MAX_SEQ_LENGTH, emb.info.revision)
    if dense is None:
        dense = DenseIndex.build(store, emb, idx_dir, s.EMBEDDING_BATCH_SIZE, s.EMBEDDING_MAX_SEQ_LENGTH)
    return Retriever(store, dense, emb, config=config or ranking_config(s), reference_date=s.effective_reference_date())
