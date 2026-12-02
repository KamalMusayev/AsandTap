"""Build/reuse the persistent dense index.
  python -m scripts.build_index --subset      # quick-start
  python -m scripts.build_index               # all 3,514 chunks
  python -m scripts.build_index --rebuild     # force
"""
from __future__ import annotations

import argparse
import json
import resource
import sys
import time

from backend.retrieval.dense_index import DenseIndex, StaleIndexError
from backend.retrieval.factory import make_embedder, paths
from backend.retrieval.store import ChunkStore
from config import get_settings


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--subset", action="store_true")
    ap.add_argument("--rebuild", action="store_true")
    ap.add_argument("--batch-size", type=int)
    a = ap.parse_args()
    s = get_settings()
    proc, idx_dir = paths(a.subset)
    store = ChunkStore.load(proc)
    bs = a.batch_size or s.EMBEDDING_BATCH_SIZE
    if not a.rebuild:
        try:
            idx = DenseIndex.load(idx_dir, store, s.EMBEDDING_MODEL, s.EMBEDDING_MAX_SEQ_LENGTH)
            print(f"UP TO DATE: reusing {idx_dir} ({len(idx.chunk_ids)} chunks, built "
                  f"{idx.manifest['created_utc']}, {idx.manifest['build_seconds']}s)")
            return 0
        except StaleIndexError as e:
            print(f"index needs (re)build: {e}")
    t0 = time.time()
    emb = make_embedder(s)
    print(f"model loaded in {emb.info.load_seconds}s on {emb.info.device} (revision {emb.info.revision})")
    step = {"n": 0}

    def progress(done, total):
        if done // 500 != step["n"] or done == total:
            step["n"] = done // 500
            print(f"  embedded {done}/{total}  ({time.time() - t0:.0f}s elapsed)", flush=True)

    idx = DenseIndex.build(store, emb, idx_dir, bs, s.EMBEDDING_MAX_SEQ_LENGTH, progress)
    m = idx.manifest
    print(json.dumps({k: m[k] for k in ("embedding_model", "model_revision", "dimension", "num_chunks", "device",
                                        "batch_size", "build_seconds", "index_bytes", "fingerprint")}, indent=1))
    print(f"total {time.time() - t0:.1f}s, peak RSS {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6:.0f} MB, "
          f"output {idx_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
