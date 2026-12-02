"""First BGE-M3 test: load, encode, similarity, MPS vs CPU.  python -m scripts.embedding_check"""
from __future__ import annotations

import resource
import sys
import time

import numpy as np

from backend.retrieval.embedder import Embedder
from config import get_settings

QUESTIONS = ["29 noyabrda BL-02 istehsal xətti niyə dayandı?",
             "WO-20261129-01 iş əmrində hansı təmir görülüb?",
             "Sifariş qalığı neçə vahiddir?"]
DOCS = [
    "WO-20261129-01 Şikayət: 14:05 vibrasiya, 14:09 temperatur 92 C, 14:12 qoruma dayanması. Diaqnostika: Soyutma fanının filtrində toz yığılması, fanın bloklanması və mühərrikin qızması.",  # relevant Q1/Q2
    "Fan dəyişdirildi, filtr təmizləndi, izolyasiya və temperatur sınağı tamamlandı.",              # relevant Q2
    "SO-20261129-02 18000 vahidlik sifarişdən 15000 vahid göndərildi; 3000 vahid açıq qaldı.",       # relevant Q3
    "Təcili dayandırma düymələrinin əlçatanlığı vizual təsdiqlənib.",                                # irrelevant
    "Qeyd B növbəsində məhsul dəyişikliyi üçün etiket və barkod oxunuşu nümunəvi qaydada yoxlanılıb.",  # irrelevant
]


def rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6  # bytes on macOS


def main() -> int:
    s = get_settings()
    emb = Embedder(s.EMBEDDING_MODEL, s.EMBEDDING_DEVICE, s.EMBEDDING_BATCH_SIZE, s.EMBEDDING_MAX_SEQ_LENGTH)
    i = emb.info
    print(f"model={i.name} revision={i.revision} dim={i.dim} device={i.device} load={i.load_seconds}s "
          f"peak_rss={rss_mb():.0f} MB")
    q, d = emb.encode(QUESTIONS), emb.encode(DOCS)
    print("shapes", q.shape, d.shape, "norms", np.round(np.linalg.norm(d, axis=1), 4).tolist())
    sim = q @ d.T
    print("\ncosine similarity (rows=questions, cols=docs: [rel-Q1/2, rel-Q2, rel-Q3, irrel, irrel])")
    for k, row in zip(QUESTIONS, sim):
        print(f"  {np.round(row, 3).tolist()}  best=doc{int(row.argmax())}  {k}")
    # gate: every relevant doc must outscore every genuinely irrelevant doc (3, 4)
    REL = {0: [0], 1: [0, 1], 2: [2]}
    ok = []
    for qi, rel in REL.items():
        margin = min(sim[qi][r] for r in rel) - max(sim[qi][3], sim[qi][4])
        ok.append(bool(margin > 0))
        print(f"  Q{qi + 1}: margin(relevant - best irrelevant) = {margin:+.3f}")
    print("relevant > irrelevant for all questions:", ok)

    # device reliability: compare against CPU, and time a batch
    texts = DOCS * 8
    t0 = time.time(); v_dev = emb.encode(texts); t_dev = time.time() - t0
    print(f"\n{i.device}: {len(texts)} texts in {t_dev:.2f}s")
    if i.device != "cpu":
        cpu = Embedder(s.EMBEDDING_MODEL, "cpu", s.EMBEDDING_BATCH_SIZE, s.EMBEDDING_MAX_SEQ_LENGTH)
        t0 = time.time(); v_cpu = cpu.encode(texts); t_cpu = time.time() - t0
        cos = (v_dev * v_cpu).sum(1)
        print(f"cpu: {len(texts)} texts in {t_cpu:.2f}s; {i.device} vs cpu cosine min={cos.min():.5f}")
    return 0 if all(ok) and np.isfinite(sim).all() else 1


if __name__ == "__main__":
    sys.exit(main())
