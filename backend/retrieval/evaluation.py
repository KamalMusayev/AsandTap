"""Retrieval evaluation against golden_questions.json (evaluation only: never indexed, never given to the retriever).

The retriever receives ONLY the question text and a role. Expected evidence is used afterwards for scoring.
Matching granularity: evidence (exact span linked to the chunk) > page (file+page) > document (file)."""
from __future__ import annotations

import json
import random
import statistics
import time
from collections import defaultdict
from pathlib import Path

from backend.ingestion.ids import norm
from backend.retrieval.query import parse_query
from backend.retrieval.retriever import AccessError, Retriever

CONFIGS = {
    "dense":              dict(mode="dense"),
    "bm25":               dict(mode="bm25"),
    "hybrid-rrf":         dict(mode="hybrid", adjust=False, diversify=False),
    "hybrid-noexpand":    dict(mode="hybrid", expand=False),
    "hybrid-full":        dict(mode="hybrid"),
}


def load_golden(path: Path) -> list[dict]:
    return json.loads(Path(path).read_text("utf-8"))


def _ev_key(file, page, text):
    return (file, page, norm(text))


def _chunk_ev_keys(r: dict) -> set:
    return {_ev_key(r["source_file"], r["page_number"], e["evidence_text"]) for e in r["evidence"]}


def score_question(q: dict, results: list[dict], parsed_date: str | None, k_list=(5, 10, 20)) -> dict:
    exp = [_ev_key(e["source_file"], e["page_number"], e["evidence_text"]) for e in q["example_evidence"]]
    exp_pages = {(e["source_file"], e["page_number"]) for e in q["example_evidence"]}
    exp_files = {e["source_file"] for e in q["example_evidence"]}
    exp_depts = set(q["source_departments"])
    out = {"case_id": q["case_id"], "n_expected": len(exp)}
    first = None
    for rank, r in enumerate(results, 1):
        if _chunk_ev_keys(r) & set(exp):
            first = rank
            break
    out["rr"] = 1 / first if first else 0.0
    out["first_relevant_rank"] = first
    for k in k_list:
        top = results[:k]
        found = set().union(*[_chunk_ev_keys(r) for r in top]) if top else set()
        out[f"ev_recall@{k}"] = len([e for e in exp if e in found]) / len(exp)
        out[f"ev_hit@{k}"] = float(any(e in found for e in exp))
        out[f"page_recall@{k}"] = len(exp_pages & {(r["source_file"], r["page_number"]) for r in top}) / len(exp_pages)
        out[f"doc_recall@{k}"] = len(exp_files & {r["source_file"] for r in top}) / len(exp_files)
        out[f"dept_coverage@{k}"] = len(exp_depts & {r["department"] for r in top}) / len(exp_depts)
        out[f"all_depts@{k}"] = float(exp_depts <= {r["department"] for r in top})
    top5 = results[:5]
    out["date_precision@5"] = (sum(r["date"] == parsed_date for r in top5) / len(top5)) if parsed_date and top5 else None
    out["missing_evidence"] = [e[2][:80] for e in exp if e not in set().union(*[_chunk_ev_keys(r) for r in results[:10]] or [set()])]
    return out


def mean(vals):
    vals = [v for v in vals if v is not None]
    return round(statistics.mean(vals), 4) if vals else None


def run_golden(retriever: Retriever, golden: list[dict], role: str = "manager", top_k: int = 20,
               use_query_filters: bool = True, configs: dict | None = None) -> dict:
    """Returns {config: {per_question:[...], summary:{...}}} for all configs."""
    out = {}
    for name, kw in (configs or CONFIGS).items():
        per = []
        for q in golden:
            pq = parse_query(q["question_az"], retriever.reference_date)
            resp = retriever.search(q["question_az"], role=role, top_k=top_k,
                                    use_query_filters=use_query_filters, **kw)
            s = score_question(q, resp.results, pq.dates[0] if len(pq.dates) == 1 else None)
            s["retrieved"] = [(r["source_file"][:2], r["page_number"], (r["record_ids"] or r["inferred_record_ids"] or ["-"])[0],
                               r["chunk_type"]) for r in resp.results[:10]]
            per.append(s)
        keys = ["ev_recall@5", "ev_recall@10", "ev_recall@20", "ev_hit@5", "ev_hit@10", "rr", "page_recall@10", "doc_recall@10",
                "dept_coverage@5", "dept_coverage@10", "all_depts@10", "date_precision@5"]
        multi = [p for p, q in zip(per, golden) if len(q["source_departments"]) >= 3]
        out[name] = {"per_question": per,
                     "summary": {k: mean(p[k] for p in per) for k in keys},
                     "summary_3plus_departments": {k: mean(p[k] for p in multi) for k in keys},
                     "n_questions": len(per), "n_multi_dept_questions": len(multi)}
    return out


def latency_stats(retriever: Retriever, queries: list[str], role: str = "manager", mode="hybrid", runs=1) -> dict:
    retriever._qcache.clear()   # cold: includes query embedding
    cold = []
    for q in queries:
        cold.append(retriever.search(q, role=role, top_k=10, mode=mode).diagnostics["latency_ms"])
    warm = [retriever.search(q, role=role, top_k=10, mode=mode).diagnostics["latency_ms"] for q in queries]
    return {"cold_ms_mean": round(statistics.mean(cold), 1), "cold_ms_p95": round(sorted(cold)[int(.95 * (len(cold) - 1))], 1),
            "warm_ms_mean": round(statistics.mean(warm), 1), "n": len(queries)}


def identifier_probes(retriever: Retriever, n_per_prefix: int = 8, seed: int = 7) -> dict:
    """Independent of the golden set: ask for a record by its id; its chunk must come first."""
    rng = random.Random(seed)
    by_prefix = defaultdict(set)
    for c in retriever.store.chunks:
        for r in c["record_ids"]:
            by_prefix[r.split("-")[0]].add(r)
    probes = []
    for p, ids in sorted(by_prefix.items()):
        probes += rng.sample(sorted(ids), min(n_per_prefix, len(ids)))
    res = {}
    for name, kw in CONFIGS.items():
        top1 = top3 = 0
        for rid in probes:
            r = retriever.search(f"{rid} qeydində nə yazılıb?", role="manager", top_k=3, use_query_filters=True, **kw).results
            top1 += bool(r and rid in r[0]["record_ids"])
            top3 += any(rid in x["record_ids"] for x in r)
        res[name] = {"top1": round(top1 / len(probes), 4), "top3": round(top3 / len(probes), 4), "n": len(probes)}
    return res


def line_disambiguation(retriever: Retriever, golden: list[dict]) -> dict:
    """For questions naming a line (BL-0X): share of top-5 chunks that talk ONLY about a different line."""
    out = {}
    for name, kw in CONFIGS.items():
        wrong = tot = 0
        for q in golden:
            pq = parse_query(q["question_az"], retriever.reference_date)
            if not pq.lines:
                continue
            for r in retriever.search(q["question_az"], role="manager", top_k=5, **kw).results:
                lines = set(retriever._lines[retriever._cid_index[r["chunk_id"]]])
                tot += 1
                wrong += bool(lines and not (lines & set(pq.lines)))
        out[name] = {"wrong_line_share@5": round(wrong / tot, 4) if tot else None, "chunks_checked": tot}
    return out


def access_checks(retriever: Retriever, golden: list[dict], top_k: int = 10) -> dict:
    res = {"roles": {}, "unknown_role_rejected": False}
    base = {}
    for role in retriever.roles_known:
        viol = n = 0
        rec = []
        for q in golden:
            resp = retriever.search(q["question_az"], role=role, top_k=top_k)
            for r in resp.results:
                n += 1
                viol += role not in r["access_roles"]
            pq = parse_query(q["question_az"], retriever.reference_date)
            rec.append(score_question(q, resp.results, None)["ev_recall@10"])
        res["roles"][role] = {"results_returned": n, "unauthorised_results": viol,
                              "mean_ev_recall@10": mean(rec)}
    try:
        retriever.search("test", role="intern", top_k=3)
    except AccessError:
        res["unknown_role_rejected"] = True
    return res


def analyze_failures(retriever: Retriever, golden: list[dict], per_question: list[dict], role="manager",
                     pool: int = 60) -> list[dict]:
    """For every expected evidence missing from the hybrid top-10, find WHY (query/filter/dense/lexical/rank/chunk)."""
    ev_by_key = {}
    for e in retriever.store.evidence.values():
        ev_by_key.setdefault(_ev_key(e["source_file"], e["page_number"], e["evidence_text"]), e)
    chunk_of: dict[tuple, list[int]] = defaultdict(list)
    for i, c in enumerate(retriever.store.chunks):
        for r in c["evidence_refs"]:
            e = retriever.store.evidence[r]
            chunk_of[_ev_key(e["source_file"], e["page_number"], e["evidence_text"])].append(i)
    out = []
    qmap = {q["case_id"]: q for q in golden}
    for p in per_question:
        if p["ev_recall@10"] >= 1.0:
            continue
        q = qmap[p["case_id"]]
        pq = parse_query(q["question_az"], retriever.reference_date)
        ranks = {}
        for mode in ("dense", "bm25", "hybrid"):
            resp = retriever.search(q["question_az"], role=role, top_k=retriever.n, mode=mode,
                                    **({} if mode != "hybrid" else {}))
            ranks[mode] = {r["chunk_id"]: r["rank"] for r in resp.results}
        for e in q["example_evidence"]:
            k = _ev_key(e["source_file"], e["page_number"], e["evidence_text"])
            if k in {x for x in p["missing_evidence"]} or norm(e["evidence_text"])[:80] in p["missing_evidence"]:
                ev = ev_by_key.get(k)
                cidx = chunk_of.get(k, [])
                if ev is None:
                    cause, detail = "missing evidence", "not in evidence_index"
                elif not cidx:
                    cause, detail = "chunk structure", "evidence not linked to any chunk"
                elif role not in ev["access_roles"]:
                    cause, detail = "access", f"role {role} not allowed"
                else:
                    cid = retriever.store.chunks[cidx[0]]["chunk_id"]
                    rd, rb, rh = (ranks[m].get(cid) for m in ("dense", "bm25", "hybrid"))
                    date_ok = (not pq.has_date) or pq.date_allowed(ev["date"])
                    if not date_ok:
                        cause = "metadata filtering / query interpretation"
                        detail = f"query dates {pq.dates} != evidence date {ev['date']}"
                    elif not pq.has_date and rh and rh > 10:
                        cause, detail = "query interpretation", "no date in question; evidence on other days outranked"
                    elif (rd and rd <= pool) or (rb and rb <= pool):
                        cause = "ranking"
                        detail = f"candidate (dense={rd}, bm25={rb}) but hybrid rank {rh} > 10"
                    else:
                        cause = "dense + lexical miss"
                        detail = f"dense rank {rd}, bm25 rank {rb}, hybrid rank {rh}"
                    detail += f" [rank dense={rd} bm25={rb} hybrid={rh}; chunk {cid}, type {retriever.store.chunks[cidx[0]]['chunk_type']}]"
                out.append({"case_id": p["case_id"], "question": q["question_az"], "missing": e["evidence_text"][:100],
                            "record_id": e["record_id"], "cause": cause, "detail": detail})
    return out
