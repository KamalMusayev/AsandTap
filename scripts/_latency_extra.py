"""TEMPORARY audit probes: (1) LLM-free embedding timing, (2) reasoning_effort replay on REAL captured prompts, (3) concurrency (global lock / report worker)."""
import json, os, statistics as st, sys, threading, time, warnings
warnings.filterwarnings("ignore")
from pathlib import Path
import httpx
import scripts.latency_audit as la
ROOT = la.ROOT
out = {}
prompts = json.load(open(Path(os.environ["PROMPTS"])))["runs"]
cap = {r["cat"]: r["_prompt_text"] for r in prompts if "_prompt_text" in r}

# ---------------- (1) embedding timing, no LLM
from backend.agent.factory import build_agent
from backend.agent.context import empty_state, resolve_followup
from config import get_settings
S = get_settings()
ag = build_agent(S, llm_disabled=True)
emb = ag.tools.retriever.embedder
stt = empty_state(); stt["incident"] = {"date": "2026-11-29", "line": "BL-02", "record_ids": ["DT-20261129-01", "WO-20261129-01", "SH-20261129-02B", "HS-20261129-LOTO", "QC-20261129-02B"], "downtime_id": "DT-20261129-01"}
stt["last_intent"] = "document_qa"
eff, info = resolve_followup("Bəs təmir nə qədər çəkdi?", stt, ag.ref_date)
qs = {"B_plain": "29 noyabr 2026-cı ildə BL-02 niyə dayandı?", "E_raw_followup": "Bəs təmir nə qədər çəkdi?", "E_effective(with [Kontekst])": eff}
emb_res = {"effective_followup_query_chars": len(eff), "effective_followup_query": eff[:300]}
emb.encode(["warmup"])
for k, q in qs.items():
    ts = []
    for _ in range(8):
        t = time.perf_counter(); emb.encode([q]); ts.append((time.perf_counter() - t) * 1000)
    emb_res[k] = {"chars": len(q), "ms_each": [round(x, 1) for x in ts], "median": round(st.median(ts), 1)}
out["embedding_ms_in_isolation"] = emb_res
print(json.dumps(emb_res, ensure_ascii=False)[:900], flush=True)
del ag

# ---------------- (2) reasoning_effort on real prompts
from backend.llm.factory import make_llm
llm = make_llm(S); cli = llm._client
def call(label, cat, **extra):
    p = cap[cat]; t = time.perf_counter()
    kw = dict(model=llm.model, messages=[{"role": "system", "content": p["system"]}, {"role": "user", "content": p["user"]}], max_tokens=llm.max_output_tokens, response_format={"type": "json_object"}); kw.update(extra)
    try:
        r = cli.chat.completions.create(**kw); ms = (time.perf_counter() - t) * 1000
        u = r.usage.model_dump(); txt = r.choices[0].message.content or ""
        rec = {"label": label, "ms": round(ms), "completion": u["completion_tokens"], "reasoning": (u.get("completion_tokens_details") or {}).get("reasoning_tokens"), "prompt": u["prompt_tokens"], "out_chars": len(txt), "extra": extra,
               "json_ok": txt.strip().startswith("{")}
        try: j = json.loads(txt); rec["n_blocks"] = len(j.get("answer_blocks") or []); rec["has_incident"] = bool(j.get("incident_analysis"))
        except Exception: rec["n_blocks"] = None
    except Exception as e:
        rec = {"label": label, "error": f"{type(e).__name__}: {str(e)[:200]}", "extra": extra}
    print(rec, flush=True); return rec
rr = []
for cat in ("C", "B"):
    rr.append(call(f"{cat}_default_control", cat))
    for i in range(2 if cat == "C" else 1):
        rr.append(call(f"{cat}_reasoning_effort_low_{i+1}", cat, reasoning_effort="low"))
out["reasoning_effort_replay"] = rr

# ---------------- (3) concurrency on the real app (isolated stack)
srv, ready = la.start_server(); c = httpx.Client(base_url=la.BASE, timeout=400)
try:
    h = la.login(c); res = {}
    def ask(key, q):
        t = time.perf_counter(); r = httpx.Client(base_url=la.BASE, timeout=400, cookies=c.cookies).post("/api/ask", json={"question": q}, headers=h)
        res[key] = {"ms": round((time.perf_counter() - t) * 1000), "status": r.status_code, "t_start": t}
    q1 = la.Q["C"][1]; q2 = "2026-cı ilin noyabr ayında xətlər üzrə plansız dayanma müddətini müqayisə et."
    ask("solo_C", q1)
    th = [threading.Thread(target=ask, args=("par_1", q1)), threading.Thread(target=ask, args=("par_2", q2))]
    for t in th: t.start()
    for t in th: t.join()
    out["concurrent_2_asks"] = {k: {"ms": v["ms"], "status": v["status"]} for k, v in res.items()}
    # an ask while a report job is running
    t0 = time.perf_counter(); rj = c.post("/api/ask", json={"question": la.Q["F"][1]}, headers=h).json()["report_job"]["id"]
    time.sleep(1.0)
    tc = time.perf_counter(); r2 = c.post("/api/ask", json={"question": q1}, headers=h); c_ms = (time.perf_counter() - tc) * 1000
    while True:
        j = c.get(f"/api/reports/{rj}").json()
        if j["status"] in ("completed", "failed"): break
        time.sleep(0.5)
    out["ask_during_report"] = {"ask_ms_while_report_running": round(c_ms), "report_total_ms": round((time.perf_counter() - t0) * 1000), "report_status": j["status"], "solo_C_ms_reference": res["solo_C"]["ms"],
                                "report_timings": j.get("timings")}
finally:
    srv.terminate()
json.dump(out, open(ROOT / "reports/latency_extra.raw.json", "w"), ensure_ascii=False, indent=1)
print(json.dumps({k: v for k, v in out.items() if k != "embedding_ms_in_isolation"}, ensure_ascii=False, indent=1)[:2500])
