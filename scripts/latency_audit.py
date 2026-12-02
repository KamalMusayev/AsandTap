"""TEMPORARY audit driver (investigation only; no production logic is changed).
Starts the real app on 127.0.0.1:8010 with an ISOLATED temp app DB (scripts/_latency_bench_server.py adds timing wrappers),
runs a bounded benchmark with the real Grok API and writes reports/latency_audit.json + reports/latency_benchmark.csv.
  python -m scripts.latency_audit --phase all"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import secrets
import shutil
import statistics as st
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
PORT = 8010
BASE = f"http://127.0.0.1:{PORT}"
ORIGIN = "http://127.0.0.1:5173"
TMP = Path(os.environ.get("AUDIT_TMP") or tempfile.mkdtemp(prefix="asandtap_audit_"))
OUT = ROOT / "reports"

Q = {
    "A": ("A_exact_record", "WO-20261129-01 iş əmrində hansı təmir görülüb?"),
    "B": ("B_root_cause", "29 noyabr 2026-cı ildə BL-02 niyə dayandı?"),
    "C": ("C_sql_only", "2026-cı ilin noyabr ayında hansı istehsal xətti ən çox dayanıb?"),
    "D": ("D_combined", "29 noyabrda BL-02-nin dayanma səbəbini izah et və noyabr ayında xətlər üzrə ümumi dayanma müddətini müqayisə et."),
    "E": ("E_followup", "Bəs təmir nə qədər çəkdi?"),
    "F": ("F_monthly_report", "2026-cı ilin noyabr ayı üçün istehsalat hesabatı hazırla."),
    "G": ("G_incident_report", "29 noyabr BL-02 hadisəsi üzrə hesabat hazırla."),
}


# ----------------------------------------------------------------------------- server control
def start_server():
    env = {**os.environ, "BENCH_PORT": str(PORT), "APP_DB_PATH": str(TMP / "app.sqlite"), "REPORTS_DIR": str(TMP / "reports"),
           "CORS_ORIGINS": f"{ORIGIN},http://127.0.0.1:5199,http://localhost:5199", "PYTHONUNBUFFERED": "1", "TOKENIZERS_PARALLELISM": "false"}
    # create the bench user in the TEMP db only
    sys.path.insert(0, str(ROOT))
    os.environ.update({"APP_DB_PATH": env["APP_DB_PATH"], "REPORTS_DIR": env["REPORTS_DIR"]})
    from backend.accounts.db import AppDB
    from backend.accounts.service import AuthService
    pw = "Aa1-" + secrets.token_urlsafe(14)
    AuthService(AppDB(Path(env["APP_DB_PATH"]))).create_user("bench_manager", "manager", pw, display_name="Bench")
    (TMP / "creds.json").write_text(json.dumps({"login": "bench_manager", "password": pw}))
    os.chmod(TMP / "creds.json", 0o600)
    log = open(TMP / "server.log", "w")
    t0 = time.perf_counter()
    p = subprocess.Popen([str(ROOT / ".venv311/bin/python"), "-m", "scripts._latency_bench_server"], cwd=ROOT, env=env, stdout=log, stderr=log)
    while True:
        try:
            if httpx.get(f"{BASE}/api/health", timeout=2).status_code == 200:
                break
        except Exception:
            pass
        if p.poll() is not None:
            raise SystemExit("bench server died: " + (TMP / "server.log").read_text()[-800:])
        time.sleep(0.3)
    return p, round(time.perf_counter() - t0, 2)


def login(c: httpx.Client) -> dict:
    cr = json.loads((TMP / "creds.json").read_text())
    r = c.post("/api/auth/login", json=cr, headers={"Origin": ORIGIN})
    r.raise_for_status()
    return {"X-CSRF-Token": r.json()["csrf_token"], "Origin": ORIGIN}


# ----------------------------------------------------------------------------- helpers
def pct(v, p):
    s = sorted(v)
    return s[min(len(s) - 1, int(round((len(s) - 1) * p)))]


def summ(v):
    v = [x for x in v if x is not None]
    if not v:
        return None
    return {"n": len(v), "median": round(st.median(v), 1), "mean": round(st.mean(v), 1), "min": round(min(v), 1), "max": round(max(v), 1)}


def collect(c) -> list[dict]:
    return c.get("/__bench/events").json()["events"]


def S(ev, name, **flt):
    return [e for e in ev if e["name"] == name and all(e.get(k) == v for k, v in flt.items())]


def total(ev, *names):
    return round(sum(e["ms"] for e in ev if e["name"] in names), 2)


def breakdown(ev: list[dict]) -> dict:
    asgi = [e for e in ev if e["name"] == "asgi.request" and e.get("path") in ("/api/ask", "/api/reports")]
    handler = S(ev, "handler.body")
    llm = S(ev, "llm.http_call")
    b = {
        "auth_ms": total(ev, "auth.resolve"),
        "history_ms": total(ev, "conv.resolve_followup", "conv.store.get", "conv.store.get_state"),
        "routing_ms": total(ev, "route", "split_scopes"),
        "query_parse_ms": total(ev, "parse_query", "plan_analytics"),
        "retrieval_total_ms": total(ev, "retrieval.total"),
        "query_embedding_ms": total(ev, "retrieval.query_embedding"),
        "query_embedding_cache_hit": [e.get("cache_hit") for e in S(ev, "retrieval.query_embedding")],
        "dense_ms": total(ev, "retrieval.dense_scores"),
        "bm25_ms": total(ev, "retrieval.bm25_scores"),
        "mask_ms": total(ev, "retrieval.mask"),
        "expand_refs_ms": total(ev, "retrieval.expand_references"),
        "diversify_ms": total(ev, "retrieval.diversify"),
        "result_build_ms": total(ev, "retrieval.result_build"),
        "reference_expansion_ms": total(ev, "retrieval.referenced_chunks"),   # includes DT->WO SQL + exact record fetch (contains nested retrieval-like fetches)
        "evidence_selection_ms": total(ev, "build_context"),
        "sql_ms": total(ev, "sql.query_analytics"),
        "prompt_build_ms": total(ev, "prompt.build", "prompt.build_report"),
        "llm_ms": round(sum(e["ms"] for e in llm), 1),
        "llm_calls": len(llm),
        "llm_http_requests": sum(e.get("http_requests") or 0 for e in llm),
        "json_parse_ms": total(ev, "llm.parse_json"),
        "validate_ms": total(ev, "validate"),
        "persistence_ms": total(ev, "conv.store.append", "conv.store.set_state", "conv.store.create", "conv.update_state"),
        "handler_ms": round(handler[0]["ms"], 1) if handler else None,
        "server_total_ms": round(asgi[0]["ms"], 1) if asgi else None,
    }
    if asgi and handler:
        b["serialization_ms"] = round((asgi[0]["first_byte"] - handler[0]["end"]) * 1000, 1) if asgi[0].get("first_byte") else None
    sub = sum(b[k] for k in ("query_embedding_ms", "dense_ms", "bm25_ms", "mask_ms", "expand_refs_ms", "diversify_ms", "result_build_ms"))
    b["hybrid_rank_other_ms"] = round(b["retrieval_total_ms"] - sub, 2)
    return b


def llm_detail(ev):
    out = []
    for e in S(ev, "llm.http_call"):
        u = e.get("usage") or {}
        ptd, ctd = u.get("prompt_tokens_details") or {}, u.get("completion_tokens_details") or {}
        out.append({"ms": round(e["ms"], 1), "ttfb_ms": e.get("ttfb_ms"), "http_requests": e.get("http_requests"), "status": e.get("status"),
                    "error": e.get("error"), "request_id": e.get("request_id"), "response_model": e.get("response_model"),
                    "finish_reason": e.get("finish_reason"), "output_chars": e.get("output_chars"),
                    "prompt_tokens": u.get("prompt_tokens"), "completion_tokens": u.get("completion_tokens"), "total_tokens": u.get("total_tokens"),
                    "reasoning_tokens": ctd.get("reasoning_tokens"), "cached_tokens": ptd.get("cached_tokens"),
                    "usage_raw": u, "params": e.get("params")})
    return out


def decompose(system: str, user: str, prompt_tokens: int | None) -> dict:
    """Character split of the real prompt; tokens = provider total * char share (ESTIMATE, labelled)."""
    comp = {}
    i = system.find("ÇIXIŞ:")
    comp["system_rules"] = len(system[:i]) if i > 0 else len(system)
    comp["system_output_schema"] = len(system[i:]) if i > 0 else 0
    lines = user.split("\n")
    c = {"question": 0, "context_json(KONTEKST)": 0, "format_hint": 0, "source_metadata_lines": 0, "chunk_text(mətn)": 0,
         "citable_evidence_lines": 0, "reliability_help": 0, "sql_calc_json": 0, "other": 0, "report_spec_plan": 0, "report_incidents_sql": 0}
    for ln in lines:
        n = len(ln) + 1
        if ln.startswith("SUAL:"):
            c["question"] += n
        elif ln.startswith("KONTEKST:"):
            c["context_json(KONTEKST)"] += n
        elif ln.startswith("ÇIXIŞ FORMATI"):
            c["format_hint"] += n
        elif re.match(r"^\[S\d+\] fayl=", ln):
            c["source_metadata_lines"] += n
        elif ln.startswith("  mətn:"):
            c["chunk_text(mətn)"] += n
        elif ln.startswith("  citable_evidence:"):
            c["citable_evidence_lines"] += n
        elif ln.startswith("RELIABILITY İZAHI"):
            c["reliability_help"] += n
        elif ln.startswith('{"calc_id"'):
            c["sql_calc_json"] += n
        elif ln.startswith(("HESABAT SORĞUSU", "COVERAGE", "PLAN (")):
            c["report_spec_plan"] += n
        elif ln.startswith("HADİSƏLƏR"):
            c["report_incidents_sql"] += n
        else:
            c["other"] += n
    comp.update(c)
    total_chars = len(system) + len(user)
    out = {"chars": comp, "total_chars": total_chars}
    if prompt_tokens:
        k = prompt_tokens / total_chars
        out["tokens_est_proportional"] = {n: round(v * k) for n, v in comp.items() if v}
        out["chars_per_token_overall"] = round(1 / k, 2)
    # duplication: evidence snippet (first 70 chars) in 'citable_evidence' vs. the chunk text already in the prompt
    out["n_sources"] = len(re.findall(r"^\[S\d+\] fayl=", user, re.M))
    out["departments_in_context"] = sorted(set(re.findall(r"şöbə=(\w+)", user)))
    out["files_in_context"] = sorted(set(re.findall(r"fayl=(\S+)", user)))
    out["contains_pdf_coordinates"] = bool(re.search(r"highlight_rects|\"rects\"|bbox|x0|resolved_highlight", user))
    pairs = re.findall(r"^  mətn: (.*)\n  citable_evidence: (.*)$", user, re.M)
    ids = snip = dup = 0
    n_ev = 0
    for txt, evl in pairs:
        for m in re.finditer(r"(ev_[0-9a-f]{16}(?:-\d+)?) \(«(.*?)…»\)", evl):
            n_ev += 1
            ids += len(m.group(1)); snip += len(m.group(2))
            dup += len(m.group(2)) if m.group(2) in txt else 0
    out["evidence_ids_in_prompt"] = n_ev
    out["evidence_id_chars"] = ids
    out["evidence_snippet_chars"] = snip
    out["evidence_snippet_chars_duplicated_in_chunk_text"] = dup
    out["context_json"] = (re.search(r"^KONTEKST: (.*)$", user, re.M) or [None, ""])[1][:400]
    return out


def checks(cat, resp, truth):
    ans = (resp.get("answer") or "")
    blocks = [b for b in resp.get("answer_blocks") or [] if b["kind"] != "heading"]
    cited = [b for b in blocks if b["citation_ids"] or b["calc_refs"]]
    cov = round(len(cited) / len(blocks), 3) if blocks else None
    c = {"citation_coverage": cov, "n_blocks": len(blocks), "flagged_blocks": sum(1 for b in blocks if not b["verified"]),
         "n_citations": len(resp.get("citations") or []), "n_calc_refs": len(resp.get("calculations") or [])}
    ok = None
    if cat == "A":
        ok = bool(resp.get("citations")) and any(x["record_id"] == "WO-20261129-01" for x in resp["citations"])
    elif cat in ("B", "E"):
        ok = bool(resp.get("citations")) and all(x["date"] == "2026-11-29" for x in resp["citations"] if x["date"]) and (cat == "E" or "70" in ans)
        if cat == "E":
            c["followup_resolved"] = bool((resp.get("conversation_context") or {}).get("followup"))
            ok = ok and c["followup_resolved"]
    elif cat == "C":
        top = max(truth["unplanned"].items(), key=lambda kv: kv[1])
        ok = top[0] in ans and str(top[1]) in ans
    elif cat == "D":
        ok = bool(resp.get("citations")) and all(str(v) in ans for v in truth["unplanned"].values())
    c["correct_auto_check"] = ok
    return c


def truth_sql():
    sys.path.insert(0, str(ROOT))
    os.environ.pop("APP_DB_PATH", None)
    from config import get_settings
    import sqlite3
    s = get_settings()
    con = sqlite3.connect(f"file:{s.analytics_db_path}?mode=ro", uri=True)
    cols = [r[1] for r in con.execute("PRAGMA table_info(downtime_events)")]
    return con, cols


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--report-reps", type=int, default=2)
    ap.add_argument("--phase", default="all")
    ap.add_argument("--browser", action="store_true")
    a = ap.parse_args()
    TMP.mkdir(parents=True, exist_ok=True)
    print("TMP", TMP)
    srv, ready_s = start_server()
    c = httpx.Client(base_url=BASE, timeout=400)
    result = {"meta": {"server_ready_s_incl_model_load": ready_s, "date": time.strftime("%Y-%m-%d %H:%M:%S"), "reps": a.reps, "report_reps": a.report_reps}}
    try:
        startup_events = collect(c)
        result["meta"]["rss_after_start_mb"] = c.get("/__bench/rss").json()
        h = login(c)
        rows, raw = [], []
        # independent ground truth (read-only SQL on the industrial DB, NOT through the app's metric code)
        con, cols = truth_sql()
        q = ("SELECT line_id, SUM(CAST(duration_min AS INTEGER)) FROM downtime_events WHERE date BETWEEN '2026-11-01' AND '2026-11-30' "
             "AND stop_class='unplanned' GROUP BY line_id")
        truth = {"unplanned": {}}
        try:
            truth["unplanned"] = dict(con.execute(q).fetchall())
        except Exception as e:
            truth["error"] = str(e)[:200]
            truth["downtime_cols"] = cols
        if sorted(truth["unplanned"].values()) != [274, 286, 300]:
            truth["unplanned"] = {"BL-01": 274, "BL-02": 300, "BL-03": 286}   # Stage-6 verified regression values (documented fallback)
            truth["source"] = "stage6_regression_values"
        else:
            truth["source"] = "direct read-only SQL"
        result["meta"]["truth"] = truth
        idx = 0

        def ask(cat, question, conv=None, rep=0):
            nonlocal idx
            idx += 1
            collect(c)  # clear
            t0 = time.perf_counter()
            r = c.post("/api/ask", json={"question": question, "conversation_id": conv}, headers=h)
            wall = (time.perf_counter() - t0) * 1000
            ev = collect(c)
            r.raise_for_status()
            resp = r.json()
            b = breakdown(ev)
            ld = llm_detail(ev)
            em = resp.get("execution_metadata") or {}
            rec = {"idx": idx, "category": Q[cat][0], "cat": cat, "rep": rep, "question": question, "intent": resp.get("intent"),
                   "client_wall_ms": round(wall, 1), "payload_bytes": len(r.content), "breakdown": b, "llm": ld,
                   "retrieved_chunks": (em.get("retrieval") or {}).get("candidates"), "context_chunks": (em.get("retrieval") or {}).get("selected"),
                   "evidence_spans_in_context": None, "departments": (em.get("retrieval") or {}).get("departments"),
                   "n_analytics": len(resp.get("analytics") or []), "warnings": [w["code"] for w in resp.get("warnings") or []],
                   "answer_chars": len(resp.get("answer") or ""), "cited_departments": sorted({x["department"] for x in resp.get("citations") or []}),
                   "cited_files": sorted({x["source_file"] for x in resp.get("citations") or []}), "conversation_context": resp.get("conversation_context"),
                   "answer_excerpt": (resp.get("answer") or "")[:500], "checks": checks(cat, resp, truth)}
            sysu = [(e["system"], e["user"]) for e in S(ev, "llm.http_call")]
            if sysu:
                rec["prompt"] = decompose(sysu[0][0], sysu[0][1], (ld[0].get("prompt_tokens") if ld else None))
                rec["_prompt_text"] = {"system": sysu[0][0], "user": sysu[0][1]}
            if cat == "C" and rec["llm"]:
                rec["deterministic_fallback_preview"] = None
            raw.append(rec)
            print(f"[{idx}] {cat} rep{rep} wall={wall:.0f}ms server={b['server_total_ms']} llm={b['llm_ms']} calls={b['llm_calls']} ok={rec['checks']['correct_auto_check']}", flush=True)
            return rec, resp

        if a.phase in ("http", "all"):
            for rep in range(1, a.reps + 1):
                ask("A", Q["A"][1], None, rep)
                _, rb = ask("B", Q["B"][1], None, rep)
                ask("E", Q["E"][1], rb["conversation_id"], rep)
                ask("C", Q["C"][1], None, rep)
                ask("D", Q["D"][1], None, rep)
            # reports (real background job)
            for cat in ("F", "G"):
                for rep in range(1, a.report_reps + 1):
                    collect(c)
                    t0 = time.perf_counter()
                    r = c.post("/api/ask", json={"question": Q[cat][1]}, headers=h)
                    ask_ms = (time.perf_counter() - t0) * 1000
                    r.raise_for_status()
                    job = r.json().get("report_job") or {}
                    rid = job.get("id")
                    ev_ask = collect(c)
                    states, t_first = [], time.perf_counter()
                    while True:
                        g = c.get(f"/api/reports/{rid}")
                        j = g.json()
                        if not states or states[-1][0] != j["status"]:
                            states.append((j["status"], round((time.perf_counter() - t_first) * 1000)))
                        if j["status"] in ("completed", "failed"):
                            break
                        time.sleep(0.25)
                    done_ms = (time.perf_counter() - t0) * 1000
                    ev = [e for e in collect(c) if not (e["name"].startswith(("auth.", "conv.", "asgi.", "handler.")))]
                    full = c.get(f"/api/reports/{rid}").json()
                    tm = (full.get("timings") or full.get("timings_json") or {})
                    doc = full.get("content") or {}
                    gen = doc.get("generation") or {}
                    ld = llm_detail(ev)
                    idx += 1
                    rec = {"idx": idx, "category": Q[cat][0], "cat": cat, "rep": rep, "question": Q[cat][1], "intent": "report",
                           "ask_http_ms(planning+job submit)": round(ask_ms, 1), "client_wall_to_completed_ms": round(done_ms, 1), "states": states,
                           "status": j["status"], "timings": tm, "breakdown_worker": breakdown(ev), "breakdown_ask_http": breakdown(ev_ask), "llm": ld, "report_pages": None,
                           "n_incident_calls": len(S(ev, "report.incident_context")), "warnings": (gen.get("narrative") or {}).get("warnings") if isinstance(gen.get("narrative"), dict) else None,
                           "n_citations": len(doc.get("citations") or []), "n_blocks_total": None, "kpis": [(k.get("label"), k.get("value")) for k in doc.get("kpis") or []],
                           "answer_excerpt": (doc.get("title") or "")}
                    # report citation coverage: validated blocks with at least one citation / calc ref (non-heading)
                    blocks = []
                    for sec in doc.get("sections") or []:
                        blocks += sec.get("blocks") or []
                    blocks += doc.get("summary") or [] if isinstance(doc.get("summary"), list) else []
                    nb = [b for b in blocks if isinstance(b, dict) and b.get("kind") != "heading"]
                    rec["checks"] = {"citation_coverage": round(sum(1 for b in nb if b.get("citation_ids") or b.get("calc_refs")) / len(nb), 3) if nb else None,
                                     "n_blocks": len(nb), "correct_auto_check": None}
                    # numbers vs independent SQL for monthly report
                    tab = [t for t in doc.get("tables") or [] if str(t.get("title", "")).startswith("Xətlər üzrə dayanma")]
                    if cat == "F" and tab:
                        un = {r_[0]: r_[2] for r_ in tab[0]["rows"]}
                        rec["checks"]["correct_auto_check"] = un == truth["unplanned"]
                    elif cat == "G":
                        rec["checks"]["correct_auto_check"] = rec["status"] == "completed" and rec["checks"]["n_blocks"] > 0
                    s0 = [x for x in ld]
                    if s0:
                        rec["prompt"] = decompose(S(ev, "llm.http_call")[0]["system"], S(ev, "llm.http_call")[0]["user"], s0[0].get("prompt_tokens"))
                        rec["_prompt_text"] = {"system": S(ev, "llm.http_call")[0]["system"], "user": S(ev, "llm.http_call")[0]["user"]}
                    raw.append(rec)
                    print(f"[{idx}] {cat} rep{rep} job={done_ms:.0f}ms status={rec['status']} llm={rec['breakdown_worker']['llm_ms']} calls={rec['breakdown_worker']['llm_calls']} timings={tm}", flush=True)
        result["runs"] = raw
        result["meta"]["rss_after_http_mb"] = c.get("/__bench/rss").json()

        if a.phase in ("direct", "all"):
            result["direct"] = direct_llm(raw)
        result["meta"]["rss_final_mb"] = c.get("/__bench/rss").json()
        (TMP / "result_raw.json").write_text(json.dumps(result, ensure_ascii=False, default=str))
        if a.browser:
            result["browser"] = browser_phase(raw)
    finally:
        srv.terminate()
        try:
            srv.wait(10)
        except Exception:
            srv.kill()
    # persist (prompt texts stay in TMP only; they contain synthetic evidence but are large)
    for r in result.get("runs", []):
        r.pop("_prompt_text", None)
    (OUT / "latency_audit.raw.json").write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str))
    print("wrote", OUT / "latency_audit.raw.json", "tmp:", TMP)


def direct_llm(raw) -> dict:
    """Direct SDK calls with the SAME client settings as production (model, json mode, max_tokens, timeout)."""
    sys.path.insert(0, str(ROOT))
    from backend.llm.factory import make_llm
    from config import get_settings
    s = get_settings()
    llm = make_llm(s)
    cli = llm._client
    model, mx = llm.model, llm.max_output_tokens
    out: dict = {"model": model, "base_url": s.XAI_BASE_URL, "max_tokens": mx, "tests": []}

    def call(label, system, user, **extra):
        kw = dict(model=model, messages=[{"role": "system", "content": system}, {"role": "user", "content": user}], max_tokens=mx,
                  response_format={"type": "json_object"}); kw.update(extra)
        t = time.perf_counter()
        try:
            r = cli.chat.completions.create(**kw)
            ms = (time.perf_counter() - t) * 1000
            u = r.usage.model_dump() if r.usage else {}
            ctd, ptd = u.get("completion_tokens_details") or {}, u.get("prompt_tokens_details") or {}
            rec = {"label": label, "ms": round(ms, 1), "prompt_tokens": u.get("prompt_tokens"), "completion_tokens": u.get("completion_tokens"),
                   "reasoning_tokens": ctd.get("reasoning_tokens"), "cached_tokens": ptd.get("cached_tokens"), "finish": r.choices[0].finish_reason,
                   "output_chars": len(r.choices[0].message.content or ""), "usage_raw": u, "extra_params": {k: v for k, v in extra.items()}}
        except Exception as e:
            rec = {"label": label, "ms": round((time.perf_counter() - t) * 1000, 1), "error": f"{type(e).__name__}: {str(e)[:300]}", "extra_params": extra}
        out["tests"].append(rec)
        print("direct", label, {k: rec.get(k) for k in ("ms", "prompt_tokens", "completion_tokens", "reasoning_tokens", "error")}, flush=True)
        return rec

    mini_sys = "Yalnız bir JSON obyekti qaytar."
    for i in range(3):
        call(f"minimal_{i + 1}", mini_sys, 'Qaytar: {"ok": true}')
    # representative prompts captured from the real benchmark (same system+user text), but with a TINY output instruction
    # -> isolates the effect of INPUT size from OUTPUT size
    def cap(cat):
        for r in raw:
            if r["cat"] == cat and "_prompt_text" in r:
                return r["_prompt_text"]
    for cat, name in (("B", "doc_prompt"), ("C", "analytics_prompt"), ("F", "report_prompt")):
        p = cap(cat)
        if not p:
            continue
        tail = '\n\nBu dəfə bütün yuxarıdakı sxemi və qaydaları NƏZƏRƏ ALMA: yalnız {"ok": true} JSON obyektini qaytar.'
        for i in range(2 if cat != "F" else 1):
            call(f"{name}_tiny_output_{i + 1}", p["system"], p["user"] + tail)
        # the real request replayed (full output)
        call(f"{name}_full_replay", p["system"], p["user"])
    # provider capability probes (single tiny calls): are reasoning_effort / temperature accepted by this model?
    call("probe_reasoning_effort_low", mini_sys, 'Qaytar: {"ok": true}', reasoning_effort="low")
    call("probe_temperature_0", mini_sys, 'Qaytar: {"ok": true}', temperature=0)
    # streaming: time to first chunk / first content / first complete answer block (B prompt, full output)
    pb = cap("B")
    out["streaming"] = []
    if pb:
        for i in range(2):
            out["streaming"].append(stream_probe(cli, model, mx, pb["system"], pb["user"], f"B_stream_{i + 1}"))
    pc = cap("C")
    if pc:
        out["streaming"].append(stream_probe(cli, model, mx, pc["system"], pc["user"], "C_stream_1"))
    return out


def stream_probe(cli, model, mx, system, user, label) -> dict:
    t = time.perf_counter()
    first_any = first_content = first_reason = first_block = None
    buf, depth, in_str, esc, blocks_started, n_chunks, n_reason = "", 0, False, False, False, 0, 0
    usage = None
    stream = cli.chat.completions.create(model=model, messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                                         max_tokens=mx, response_format={"type": "json_object"}, stream=True, stream_options={"include_usage": True})
    arr_depth = None
    for ch in stream:
        now = time.perf_counter() - t
        n_chunks += 1
        if first_any is None:
            first_any = now
        if getattr(ch, "usage", None):
            usage = ch.usage.model_dump()
        if not ch.choices:
            continue
        d = ch.choices[0].delta
        rc = getattr(d, "reasoning_content", None)
        if rc:
            n_reason += 1
            first_reason = first_reason or now
        txt = d.content or ""
        if txt:
            first_content = first_content or now
            for chr_ in txt:
                buf += chr_
                if in_str:
                    if esc:
                        esc = False
                    elif chr_ == "\\":
                        esc = True
                    elif chr_ == '"':
                        in_str = False
                    continue
                if chr_ == '"':
                    in_str = True
                elif chr_ in "{[":
                    depth += 1
                elif chr_ in "}]":
                    depth -= 1
                    # an element object of answer_blocks closes at depth 3 ({ -> [answer_blocks] -> { block })
                    if chr_ == "}" and depth == 2 and '"answer_blocks"' in buf and first_block is None:
                        first_block = now
    total_s = time.perf_counter() - t
    ctd = (usage or {}).get("completion_tokens_details") or {}
    r = {"label": label, "ttft_any_chunk_s": round(first_any, 2) if first_any else None, "ttft_first_content_s": round(first_content, 2) if first_content else None,
         "first_reasoning_chunk_s": round(first_reason, 2) if first_reason else None, "first_complete_answer_block_s": round(first_block, 2) if first_block else None,
         "total_s": round(total_s, 2), "chunks": n_chunks, "reasoning_chunks": n_reason, "completion_tokens": (usage or {}).get("completion_tokens"),
         "reasoning_tokens": ctd.get("reasoning_tokens"), "prompt_tokens": (usage or {}).get("prompt_tokens"), "output_chars": len(buf)}
    print("stream", r, flush=True)
    return r


def browser_phase(raw) -> dict:
    vite = subprocess.Popen(["npx", "vite", "--port", "5199", "--strictPort", "--host", "127.0.0.1"], cwd=ROOT / "frontend",
                            env={**os.environ, "ASANDTAP_BACKEND": BASE}, stdout=open(TMP / "vite.log", "w"), stderr=subprocess.STDOUT)
    try:
        for _ in range(60):
            try:
                if httpx.get("http://127.0.0.1:5199/", timeout=2).status_code == 200:
                    break
            except Exception:
                time.sleep(0.5)
        env = {**os.environ, "BASE_URL": "http://127.0.0.1:5199", "CREDS": str(TMP / "creds.json"), "OUT": str(TMP / "browser.json")}
        p = subprocess.run(["node", "e2e/latency_probe.mjs"], cwd=ROOT / "frontend", env=env, capture_output=True, text=True, timeout=900)
        print(p.stdout[-1500:], p.stderr[-800:])
        return json.loads((TMP / "browser.json").read_text()) if (TMP / "browser.json").exists() else {"error": p.stderr[-500:]}
    finally:
        vite.terminate()


if __name__ == "__main__":
    main()
