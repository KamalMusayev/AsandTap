"""TEMPORARY: merge raw audit outputs -> reports/latency_audit.json + reports/latency_benchmark.csv (+ prints tables)."""
import csv, json, statistics as st, sys
from pathlib import Path
R = Path("reports")
d = json.load(open(sys.argv[1])); br = json.load(open(R / "latency_audit.raw.json"))["browser"]; d["browser"] = br
runs = d["runs"]

def sm(v):
    v = [x for x in v if x is not None]
    return None if not v else {"n": len(v), "median": round(st.median(v), 1), "mean": round(st.mean(v), 1), "min": round(min(v), 1), "max": round(max(v), 1)}

def tok(r):
    l = r["llm"]
    return {"prompt": sum(x["prompt_tokens"] or 0 for x in l), "completion": sum(x["completion_tokens"] or 0 for x in l),
            "reasoning": sum(x["reasoning_tokens"] or 0 for x in l), "cached": sum(x["cached_tokens"] or 0 for x in l)}

cats = {}
for r in runs:
    c = cats.setdefault(r["category"], [])
    c.append(r)
agg = {}
for k, rs in cats.items():
    isr = rs[0]["intent"] == "report"
    B = [(x.get("breakdown_worker") if isr else x["breakdown"]) for x in rs]
    T = [tok(x) for x in rs]
    a = {"n": len(rs), "intent": sorted({x["intent"] for x in rs}),
         "total_ms": sm([x["timings"]["total_ms"] if isr else x["breakdown"]["server_total_ms"] for x in rs]),
         "client_wall_ms": sm([x.get("client_wall_to_completed_ms") if isr else x["client_wall_ms"] for x in rs]),
         "llm_ms": sm([b["llm_ms"] for b in B]),
         "llm_share_pct": round(100 * st.mean([b["llm_ms"] / ((x["timings"]["total_ms"] if isr else x["breakdown"]["server_total_ms"]) or 1) for b, x in zip(B, rs)]), 1),
         "non_llm_ms": sm([((x["timings"]["total_ms"] if isr else x["breakdown"]["server_total_ms"]) - b["llm_ms"]) for b, x in zip(B, rs)]),
         "retrieval_ms": sm([b["retrieval_total_ms"] for b in B]), "sql_ms": sm([b["sql_ms"] for b in B]),
         "validate_ms": sm([b["validate_ms"] for b in B]), "persistence_ms": sm([b["persistence_ms"] for b in B]) if not isr else None,
         "llm_calls": sm([b["llm_calls"] for b in B]), "http_requests": sm([b["llm_http_requests"] for b in B]),
         "prompt_tokens": sm([t["prompt"] for t in T]), "completion_tokens": sm([t["completion"] for t in T]),
         "reasoning_tokens": sm([t["reasoning"] for t in T]), "cached_tokens": sm([t["cached"] for t in T]),
         "output_total_tokens(completion+reasoning)": sm([t["completion"] + t["reasoning"] for t in T]),
         "retrieved_chunks": sm([x.get("retrieved_chunks") for x in rs]), "context_chunks": sm([x.get("context_chunks") for x in rs]),
         "evidence_ids_in_prompt": sm([x.get("prompt", {}).get("evidence_ids_in_prompt") for x in rs]),
         "citation_coverage": sm([x["checks"].get("citation_coverage") for x in rs]),
         "auto_correct": f'{sum(1 for x in rs if x["checks"].get("correct_auto_check"))}/{len(rs)}',
         "cold_first_request_ms": (rs[0]["breakdown"]["server_total_ms"] if not isr else rs[0]["timings"]["total_ms"]),
         "warm_later_ms": sm([(x["breakdown"]["server_total_ms"] if not isr else x["timings"]["total_ms"]) for x in rs[1:]])}
    agg[k] = a
# regression: latency vs output tokens / input tokens over ALL single-call LLM events (benchmark + direct)
pts = []
for r in runs:
    for l in r["llm"]:
        if l["completion_tokens"] is not None:
            pts.append((l["ms"], l["prompt_tokens"], l["completion_tokens"] + (l["reasoning_tokens"] or 0), l["completion_tokens"], l["reasoning_tokens"] or 0, r["category"]))
for t in d["direct"]["tests"]:
    if "error" not in t:
        pts.append((t["ms"], t["prompt_tokens"], (t["completion_tokens"] or 0) + (t["reasoning_tokens"] or 0), t["completion_tokens"], t["reasoning_tokens"] or 0, t["label"]))
import numpy as np
A = np.array([[p[0], p[1], p[2], p[3], p[4]] for p in pts], float)
def corr(i, j): return round(float(np.corrcoef(A[:, i], A[:, j])[0, 1]), 3)
X = np.c_[np.ones(len(A)), A[:, 1], A[:, 2]]
coef = np.linalg.lstsq(X, A[:, 0], rcond=None)[0]
reg = {"n_calls": len(A), "corr_latency_vs_input_tokens": corr(0, 1), "corr_latency_vs_output_tokens(compl+reason)": corr(0, 2),
       "corr_latency_vs_completion_tokens": corr(0, 3), "corr_latency_vs_reasoning_tokens": corr(0, 4),
       "ols_ms = a + b*input + c*output": {"a_ms": round(coef[0]), "b_ms_per_1k_input_tokens": round(coef[1] * 1000, 1), "c_ms_per_output_token": round(coef[2], 2)},
       "tokens_per_s_median(output/latency, benchmark calls)": round(float(np.median([p[2] / (p[0] / 1000) for p in pts if p[2] > 800])), 1)}
d["aggregate"] = agg; d["latency_regression"] = reg
d["points"] = [{"ms": p[0], "prompt": p[1], "output_total": p[2], "completion": p[3], "reasoning": p[4], "src": p[5]} for p in pts]
json.dump(d, open(R / "latency_audit.json", "w"), ensure_ascii=False, indent=1, default=str)
with open(R / "latency_benchmark.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["idx", "category", "rep", "cold_first_request", "intent", "total_backend_ms", "client_wall_ms", "llm_ms", "non_llm_ms", "retrieval_ms", "query_embedding_ms", "sql_ms", "prompt_build_ms", "validate_ms", "persistence_ms",
                "auth_ms", "history_ms", "serialization_ms", "llm_calls", "http_requests", "prompt_tokens", "completion_tokens", "reasoning_tokens", "cached_tokens", "retrieved_chunks", "context_chunks", "evidence_ids_in_prompt",
                "citation_coverage", "auto_correct", "report_collect_ms", "report_render_ms"])
    for r in runs:
        isr = r["intent"] == "report"; b = r.get("breakdown_worker") if isr else r["breakdown"]; t = tok(r); ab = r.get("breakdown_ask_http") or {}
        tot = r["timings"]["total_ms"] if isr else b["server_total_ms"]
        w.writerow([r["idx"], r["category"], r["rep"], int(r["idx"] == 1), r["intent"], tot, r.get("client_wall_to_completed_ms") if isr else r["client_wall_ms"], b["llm_ms"], round(tot - b["llm_ms"], 1),
                    b["retrieval_total_ms"], b["query_embedding_ms"], b["sql_ms"], b["prompt_build_ms"], b["validate_ms"], "" if isr else b["persistence_ms"], "" if isr else b["auth_ms"], "" if isr else b["history_ms"],
                    "" if isr else b.get("serialization_ms"), b["llm_calls"], b["llm_http_requests"], t["prompt"], t["completion"], t["reasoning"], t["cached"], r.get("retrieved_chunks"), r.get("context_chunks"),
                    r.get("prompt", {}).get("evidence_ids_in_prompt"), r["checks"].get("citation_coverage"), r["checks"].get("correct_auto_check"),
                    r.get("timings", {}).get("collect_ms") if isr else "", r.get("timings", {}).get("render_ms") if isr else ""])
print(json.dumps(agg, ensure_ascii=False, indent=1)); print(json.dumps(reg, indent=1))
