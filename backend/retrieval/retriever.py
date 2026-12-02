"""Hybrid retriever: BGE-M3 dense + BM25, fused with Reciprocal Rank Fusion (RRF),
metadata/role filtering, generic-chunk priors and department/record diversification."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np

from backend.retrieval.bm25 import BM25Index
from backend.retrieval.dense_index import DenseIndex
from backend.retrieval.query import ParsedQuery, parse_query
from backend.retrieval.store import ChunkStore
from backend.retrieval.text_norm import fold, tokenize

NUMERIC_INTENT = ("umumi", "cemi", "toplam", "kpi", "gosterici", "ne qeder")


class AccessError(ValueError):
    """Unknown role => deny. Roles come from the trusted application layer, never from raw client input."""


@dataclass
class RankingConfig:
    rrf_k: int = 30
    dense_weight: float = 1.0
    bm25_weight: float = 0.5
    pool: int = 60
    id_bonus: float = 4.0        # query record id is one of the chunk's own (established) record ids
    id_mention_bonus: float = 0.5  # query record id only inferred/mentioned in the chunk
    line_bonus: float = 0.25     # query line (BL-02) mentioned by the chunk
    line_penalty: float = 0.35   # chunk talks only about OTHER lines
    kpi_prior: float = 0.6       # KPI summary chunks, unless the question is about totals/KPIs
    no_record_prior: float = 0.8  # general notes without any record id
    dept_decay: float = 0.92     # per already-selected chunk of the same department
    expand_seeds: int = 8        # top results whose EXPLICIT record-id references are followed
    expand_factor: float = 0.8   # referenced chunk score = factor * seed score (only if it scores higher)
    dup_decay: float = 1.0       # per already-selected chunk of the same record+page (1.0 = off; sibling chunks hold different evidence)


@dataclass
class SearchFilters:
    dates: list[str] | None = None
    date_from: str | None = None
    date_to: str | None = None
    departments: list[str] | None = None
    lines: list[str] | None = None
    record_ids: list[str] | None = None


@dataclass
class SearchResponse:
    query: str
    parsed: ParsedQuery
    results: list[dict]
    diagnostics: dict = field(default_factory=dict)


class Retriever:
    def __init__(self, store: ChunkStore, dense: DenseIndex, embedder, bm25: BM25Index | None = None,
                 config: RankingConfig | None = None, reference_date: str = "2026-11-30"):
        self.store, self.dense, self.embedder = store, dense, embedder
        self.bm25 = bm25 or BM25Index(store.retrieval_texts)
        self.cfg = config or RankingConfig()
        self.reference_date = reference_date
        ch = store.chunks
        self.n = len(ch)
        self.dates = np.array([c["date"] for c in ch])
        self.depts = np.array([c["department"] for c in ch])
        self.roles_known = sorted({r for c in ch for r in c["access_roles"]})
        self._role_mask = {r: np.array([r in c["access_roles"] for c in ch]) for r in self.roles_known}
        self._lines = [set(c["entities"]["lines"]) | {f"BL-0{e[3]}" for e in c["entities"]["equipment_ids"]}
                       for c in ch]
        self._ids = [set(c["record_ids"]) | set(c["inferred_record_ids"]) | set(c["mentioned_record_ids"])
                     for c in ch]
        self._cid_index = {c['chunk_id']: i for i, c in enumerate(ch)}
        self._by_record: dict[str, list[int]] = {}
        for i, c in enumerate(ch):
            for r in c['record_ids']:
                self._by_record.setdefault(r, []).append(i)
        self._qcache: dict[str, np.ndarray] = {}

    # ------------------------------------------------------------------ helpers
    def _qvec(self, q: str) -> np.ndarray:
        if q not in self._qcache:
            self._qcache[q] = self.embedder.encode([q])[0]
        return self._qcache[q]

    def _mask(self, role: str, pq: ParsedQuery, f: SearchFilters, use_query_filters: bool, diag: dict):
        if role not in self._role_mask:
            raise AccessError(f"unknown role {role!r}; known roles: {self.roles_known}")
        mask = self._role_mask[role].copy()  # access control FIRST: unauthorised chunks never enter scoring
        diag["authorised_chunks"] = int(mask.sum())
        if f.departments:
            mask &= np.isin(self.depts, f.departments)
        dates = list(f.dates or [])
        d_from, d_to = f.date_from, f.date_to
        if use_query_filters and not (dates or d_from):
            dates, d_from, d_to = pq.dates, pq.date_from, pq.date_to
        if dates or d_from:
            dm = np.zeros(self.n, bool)
            if dates:
                dm |= np.isin(self.dates, dates)
            if d_from:
                dm |= (self.dates >= d_from) & (self.dates <= (d_to or d_from))
            if (mask & dm).any():
                mask &= dm
                diag["date_filter"] = {"dates": dates, "from": d_from, "to": d_to}
            else:
                diag["date_filter"] = "relaxed (no authorised chunk matched the requested date)"
        return mask

    @staticmethod
    def _ranks(scores: np.ndarray, idx: np.ndarray, limit: int, positive_only: bool) -> dict[int, int]:
        s = scores[idx]
        order = np.argsort(-s, kind="stable")[:limit]
        return {int(idx[o]): r + 1 for r, o in enumerate(order) if not positive_only or s[o] > 0}

    # ------------------------------------------------------------------ search
    def search(self, query: str, *, role: str, top_k: int = 10, mode: str = "hybrid",
               filters: SearchFilters | None = None, use_query_filters: bool = True,
               adjust: bool = True, diversify: bool = True, expand: bool = True) -> SearchResponse:
        if mode not in ("hybrid", "dense", "bm25"):
            raise ValueError(mode)
        t0 = time.perf_counter()
        f = filters or SearchFilters()
        pq = parse_query(query, self.reference_date)
        diag: dict = {"mode": mode}
        mask = self._mask(role, pq, f, use_query_filters, diag)
        idx = np.flatnonzero(mask)
        diag["candidate_chunks_after_filters"] = int(len(idx))
        if len(idx) == 0:
            return SearchResponse(query, pq, [], diag)

        dense_s = bm25_s = None
        if mode in ("hybrid", "dense"):
            dense_s = self.dense.scores(self._qvec(query))
        if mode in ("hybrid", "bm25"):
            qtok = tokenize(query) + [d.replace("-", "") for d in pq.all_dates()]
            bm25_s = self.bm25.scores(qtok)
            diag["bm25_query_tokens"] = qtok

        cfg = self.cfg
        pool = max(cfg.pool, top_k)
        d_rank = self._ranks(dense_s, idx, pool, False) if dense_s is not None else {}
        b_rank = self._ranks(bm25_s, idx, pool, True) if bm25_s is not None else {}
        qrec = set(f.record_ids or pq.record_ids)
        injected = [int(i) for i in idx if qrec & self._ids[i]] if qrec else []
        diag["id_injected"] = len(injected)

        if mode == "dense":
            order = list(d_rank)
        elif mode == "bm25":
            order = list(b_rank)
        else:
            order = list(dict.fromkeys([*d_rank, *b_rank, *injected]))
        rows = []
        qf = fold(query)
        numeric = any(w in qf for w in NUMERIC_INTENT)
        qlines = set(f.lines or pq.lines)
        for i in order:
            c = self.store.chunks[i]
            rrf = (cfg.dense_weight / (cfg.rrf_k + d_rank[i]) if i in d_rank else 0.0) + \
                  (cfg.bm25_weight / (cfg.rrf_k + b_rank[i]) if i in b_rank else 0.0)
            if mode == "dense":
                rrf = float(dense_s[i])
            elif mode == "bm25":
                rrf = float(bm25_s[i])
            adj = {}
            mult = 1.0
            if mode == "hybrid" and adjust:
                if qrec and qrec & set(c["record_ids"]):
                    adj["record_id_match"] = cfg.id_bonus
                    mult *= 1 + cfg.id_bonus
                elif qrec and qrec & self._ids[i]:
                    adj["record_id_mentioned"] = cfg.id_mention_bonus
                    mult *= 1 + cfg.id_mention_bonus
                if qlines and self._lines[i]:
                    if qlines & self._lines[i]:
                        adj["line_match"] = cfg.line_bonus
                        mult *= 1 + cfg.line_bonus
                    else:
                        adj["other_line_only"] = -cfg.line_penalty
                        mult *= 1 - cfg.line_penalty
                if c["chunk_type"] == "kpi_summary" and not numeric:
                    adj["kpi_prior"] = cfg.kpi_prior
                    mult *= cfg.kpi_prior
                elif c["chunk_type"] == "prose" and not (c["record_ids"] or c["inferred_record_ids"]):
                    adj["general_note_prior"] = cfg.no_record_prior
                    mult *= cfg.no_record_prior
            rows.append({"i": i, "base": rrf, "score": rrf * mult, "adj": adj})

        rows.sort(key=lambda r: (-r["score"], r["i"]))
        if mode == "hybrid" and adjust and expand and cfg.expand_seeds:
            rows = self._expand_references(rows, mask)
        if mode == "hybrid" and diversify:
            rows = self._diversify(rows, top_k)
        else:
            for r in rows:
                r["final"] = r["score"]
        results = [self._result(r, d_rank, b_rank, dense_s, bm25_s, mode, rank + 1)
                   for rank, r in enumerate(rows[:top_k])]
        diag["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        return SearchResponse(query, pq, results, diag)

    def fetch_by_record_ids(self, record_ids: list[str], *, role: str, dates: list[str] | None = None,
                            limit: int = 20) -> list[dict]:
        """Exact lookup of chunks whose ESTABLISHED record_ids contain the ids (role-filtered, optional dates)."""
        if role not in self._role_mask:
            raise AccessError(f"unknown role {role!r}; known roles: {self.roles_known}")
        mask = self._role_mask[role]
        idx = []
        for rid in record_ids:
            for j in self._by_record.get(rid, []):
                if mask[j] and (not dates or self.dates[j] in dates) and j not in idx:
                    idx.append(j)
        rows = [{"i": j, "base": 0.0, "score": 0.0, "final": 0.0, "adj": {"lookup": "record_id"}} for j in idx[:limit]]
        return [self._result(r, {}, {}, None, None, "lookup", k + 1) for k, r in enumerate(rows)]

    def _expand_references(self, rows: list[dict], mask: np.ndarray) -> list[dict]:
        """Follow record ids that a top chunk explicitly cites (e.g. an operator note citing its work order).
        The relationship is stated in the source text; nothing is inferred."""
        cfg = self.cfg
        by_i = {r["i"]: r for r in rows}
        for seed in rows[:cfg.expand_seeds]:
            c = self.store.chunks[seed["i"]]
            for m in c["mentioned_record_ids"]:
                for j in self._by_record.get(m, []):
                    if not mask[j] or j == seed["i"] or self.store.chunks[j]["chunk_type"] == "kpi_summary":
                        continue
                    sc = seed["score"] * cfg.expand_factor
                    cur = by_i.get(j)
                    if cur is None:
                        by_i[j] = {"i": j, "base": seed["base"] * cfg.expand_factor, "score": sc,
                                   "adj": {"reference_expansion": f"cited by {c['record_ids'][:1]} -> {m}"}}
                    elif sc > cur["score"]:
                        cur["score"] = sc
                        cur["adj"] = {**cur["adj"], "reference_expansion": f"cited by {c['record_ids'][:1]} -> {m}"}
        out = list(by_i.values())
        out.sort(key=lambda r: (-r["score"], r["i"]))
        return out

    def _diversify(self, rows: list[dict], k: int) -> list[dict]:
        cfg = self.cfg
        remaining, chosen = list(rows), []
        dept_n: dict[str, int] = {}
        rec_n: dict[tuple, int] = {}
        while remaining and len(chosen) < max(k, 1):
            best, best_s = None, -1.0
            for r in remaining:
                c = self.store.chunks[r["i"]]
                key = (c["source_file"], c["page_number"], (c["record_ids"] or c["inferred_record_ids"] or [None])[0])
                s = r["score"] * cfg.dept_decay ** dept_n.get(c["department"], 0)
                if key[2]:
                    s *= cfg.dup_decay ** rec_n.get(key, 0)
                if s > best_s:
                    best, best_s, best_key = r, s, key
            best["final"] = best_s
            best["adj"] = {**best["adj"], "diversity_factor": round(best_s / best["score"], 4) if best["score"] else 1}
            chosen.append(best)
            remaining.remove(best)
            c = self.store.chunks[best["i"]]
            dept_n[c["department"]] = dept_n.get(c["department"], 0) + 1
            if best_key[2]:
                rec_n[best_key] = rec_n.get(best_key, 0) + 1
        return chosen + remaining

    def _result(self, r, d_rank, b_rank, dense_s, bm25_s, mode, rank) -> dict:
        i = r["i"]
        c = self.store.chunks[i]
        return {
            "rank": rank, "chunk_id": c["chunk_id"], "chunk_type": c["chunk_type"],
            "text": c["text"], "contextual_text": c["contextual_text"],
            "source_file": c["source_file"], "page_number": c["page_number"], "date": c["date"],
            "department": c["department"], "section_no": c["section_no"], "section_title": c["section_title"],
            "section_note": c["section_note"],
            "record_ids": c["record_ids"], "inferred_record_ids": c["inferred_record_ids"],
            "mentioned_record_ids": c["mentioned_record_ids"], "access_roles": c["access_roles"],
            "provenance": c["provenance"], "source_bboxes": c["source_bboxes"],
            "evidence_refs": c["evidence_refs"],
            "evidence": [{k: e[k] for k in ("evidence_id", "record_id", "evidence_text", "highlight_rects",
                                            "resolved_highlight_rects", "anchor_status")}
                         for e in self.store.evidence_for(c)],
            "related_evidence_refs": c["related_evidence_refs"],
            "dense_rank": d_rank.get(i), "dense_score": round(float(dense_s[i]), 4) if dense_s is not None else None,
            "bm25_rank": b_rank.get(i), "bm25_score": round(float(bm25_s[i]), 4) if bm25_s is not None else None,
            "rrf_score": round(r["base"], 6), "final_score": round(r["final"], 6),
            "retrieval_method": mode, "adjustments": r["adj"],
        }
