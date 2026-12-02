"""BM25 over chunk contextual_text using the Azerbaijani-aware tokenizer (original text untouched)."""
from __future__ import annotations

import numpy as np
from rank_bm25 import BM25Okapi

from backend.retrieval.text_norm import tokenize


class BM25Index:
    def __init__(self, texts: list[str]):
        self.docs = [tokenize(t) for t in texts]
        self.bm25 = BM25Okapi(self.docs)

    def scores(self, query_tokens: list[str]) -> np.ndarray:
        if not query_tokens:
            return np.zeros(len(self.docs))
        return np.asarray(self.bm25.get_scores(query_tokens), dtype=np.float64)
