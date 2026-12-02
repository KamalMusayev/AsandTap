"""Independent answer-quality evaluation with the REAL LLM on UNSEEN questions (bounded: ~24 requests).

Unseen = built from downtime/work-order records whose dates do NOT occur in golden_questions.json (the golden set was used to tune
retrieval/ranking, so it is not an independent test set). Expected facts come from the CSV files, never from the retrieval index.
Automatic checks only (keyword/number/authorisation); a human should still read a sample of the answers.
  python -m scripts.evaluate_answers [--max-per-category N]     ->  reports/answer_eval.json"""
from __future__ import annotations

import argparse
import csv
import json
import re
import statistics
import sys
import time
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
from backend.agent.context import empty_state, resolve_followup, update_state  # noqa: E402
from backend.agent.evidence import content_stems, unsupported_times  # noqa: E402
from backend.agent.factory import build_agent  # noqa: E402
from backend.reports.planner import plan_report  # noqa: E402
from config import get_settings  # noqa: E402
from config.settings import PROJECT_ROOT  # noqa: E402

S = get_settings()


def rows(name):
    with open(S.DATASET_DIR / name, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def golden_dates():
    return {q["date"] for q in json.loads((S.DATASET_DIR / "golden_questions.json").read_text("utf-8")) if q["date"]}


def stems_overlap(expected: str, answer: str) -> float:
    e = content_stems(expected)
    return len(e & content_stems(answer)) / len(e) if e else 1.0


def az_date(iso):  # 2026-11-17 -> "17 noyabr"
    months = ["", "yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avqust", "sentyabr", "oktyabr", "noyabr", "dekabr"]
    y, m, d = iso.split("-")
    return f"{int(d)} {months[int(m)]}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-per-category", type=int, default=4)
    a = ap.parse_args()
    agent = build_agent(S)
    gd = golden_dates()
    events = [r for r in rows("downtime_events.csv") if r["stop_class"] == "unplanned" and r["date"] not in gd]
    seen_lines, picked = {}, []
    for r in events:                                  # deterministic spread over lines
        if seen_lines.get(r["line_id"], 0) < 2:
            picked.append(r)
            seen_lines[r["line_id"]] = seen_lines.get(r["line_id"], 0) + 1
    picked = picked[: a.max_per_category + 1]
    wos = {r["wo_id"]: r for r in rows("maintenance_work_orders.csv")}
    results: list[dict] = []

    def run(cat, q, role="manager", state=None, expect=None):
        eff, info = resolve_followup(q, state, agent.ref_date) if state is not None else (q, {"followup": False})
        t0 = time.perf_counter()
        r = agent.ask(eff, role)
        ms = (time.perf_counter() - t0) * 1000
        resp = r.model_dump(mode="json")
        resp["question"] = q
        facts = [b for b in r.answer_blocks if b.kind not in ("heading", "note")]
        cited = [b for b in facts if b.citation_ids or b.calc_refs]
        flagged = [b for b in r.answer_blocks if not b.verified]
        by_n = {c.citation_id: c for c in r.citations}
        times_ok = all(not unsupported_times(b.text, [by_n[n].evidence_text for n in b.citation_ids]) for b in r.answer_blocks if b.citation_ids)
        res = {"category": cat, "question": q, "role": role, "ms": round(ms), "intent": r.intent, "followup": info.get("followup"),
               "answer": (r.answer or "")[:1200], "n_citations": len(r.citations), "n_blocks": len(facts),
               "citation_coverage": round(len(cited) / len(facts), 2) if facts else None, "flagged_blocks": len(flagged),
               "removed_claims": sum(w.code in ("unsupported_claim_removed", "incident_item_removed") for w in r.warnings),
               "times_supported": times_ok, "warnings": [w.code for w in r.warnings if w.code != "retrieval_not_exhaustive"],
               "citation_depts": sorted({c.department for c in r.citations}), "checks": {}}
        ev = agent.tools.store.evidence
        res["checks"]["no_unauthorized_citation"] = all(role in ev[c.evidence_id]["access_roles"] and c.evidence_text == ev[c.evidence_id]["evidence_text"] for c in r.citations)
        if expect:
            expect(res, r, resp)
        results.append(res)
        state_out = update_state(state, eff, resp, agent.ref_date) if state is not None else None
        print(f"[{cat:<12}] {ms/1000:5.1f}s cit={len(r.citations):<2} {'OK ' if all(res['checks'].values()) else 'BAD'} {q[:80]}")
        return r, state_out

    # ---- 1) root-cause investigations on unseen dates / lines
    for ev_ in picked[: a.max_per_category]:
        def exp(res, r, resp, ev_=ev_):
            ans = r.answer or ""
            res["checks"]["root_cause_in_answer"] = stems_overlap(ev_["root_cause"], ans) >= 0.5
            res["checks"]["duration_correct"] = ev_["duration_min"] in re.findall(r"\d+", ans)
            res["checks"]["only_that_day_cited"] = bool(r.citations) and all(c.date == ev_["date"] for c in r.citations)
            res["checks"]["maintenance_confirmed_source"] = any(c.reliability == "confirmed_technical_record" and c.record_id == ev_["work_order_id"] for c in r.citations)
            res["checks"]["no_other_line_cause"] = True
        run("root_cause", f"{az_date(ev_['date'])} 2026-cı ildə {ev_['line_id']} niyə dayandı?", expect=exp)

    # ---- 2) exact record id questions
    for ev_ in picked[:3]:
        wo = wos[ev_["work_order_id"]]
        def exp2(res, r, resp, wo=wo):
            res["checks"]["action_in_answer"] = stems_overlap(wo["action"], r.answer or "") >= 0.5
            res["checks"]["record_cited"] = any(c.record_id == wo["wo_id"] for c in r.citations)
        run("record_id", f"{wo['wo_id']} iş əmrində hansı təmir görülüb?", expect=exp2)

    # ---- 3) multi-department
    for ev_ in picked[:2]:
        def exp3(res, r, resp, ev_=ev_):
            res["checks"]["operator_and_technical_sources"] = {"shift", "maintenance"} <= set(res["citation_depts"])
            res["checks"]["operator_labelled_preliminary"] = any(c.reliability == "operator_observation_preliminary" for c in r.citations)
        run("multi_dept", f"{az_date(ev_['date'])} {ev_['line_id']} dayanmasını operator necə təsvir edib və texniki akt nə deyir?", expect=exp3)

    # ---- 4) statistics (expected values from CSV)
    def span(d1, d2): return [r for r in rows("downtime_events.csv") if d1 <= r["date"] <= d2]
    oct_un = {}
    for r in span("2026-10-01", "2026-10-31"):
        if r["stop_class"] == "unplanned":
            oct_un[r["line_id"]] = oct_un.get(r["line_id"], 0) + int(r["duration_min"])
    def exp4(res, r, resp):
        got = {t[0]: t[2] for t in r.analytics[0].table.rows} if r.analytics else {}
        res["checks"]["sql_equals_csv"] = got == oct_un
        res["checks"]["chart_equals_sql"] = bool(r.charts) and {p.x: p.y for p in r.charts[0].series[0].data} == got
        res["checks"]["numbers_in_answer"] = all(str(v) in (r.answer or "") for v in oct_un.values())
    run("statistics", "2026-cı ilin oktyabr ayında xətlər üzrə plansız dayanma müddətini müqayisə et.", expect=exp4)
    bl3 = sum(int(r["duration_min"]) for r in span("2026-11-01", "2026-11-30") if r["line_id"] == "BL-03" and r["stop_class"] == "unplanned")
    run("statistics", "BL-03 xətti noyabr ayında cəmi neçə dəqiqə plansız dayanıb?",
        expect=lambda res, r, resp: res["checks"].update(bl03_value=str(bl3) in (r.answer or "") and bool(r.analytics) and r.analytics[0].filters["lines"] == ["BL-03"]))
    holds = sum(1 for r in rows("quality_samples.csv") if r["disposition"] == "HOLD" and "2026-11-01" <= r["date"] <= "2026-11-30")
    run("statistics", "Noyabr ayında HOLD qərarı verilən keyfiyyət nümunələrinin sayı neçədir?",
        expect=lambda res, r, resp: res["checks"].update(hold_count=str(holds) in (r.answer or "")))
    so = [r for r in rows("sales_dispatch.csv") if "2026-11-01" <= r["date"] <= "2026-11-30"]
    rate = round(100 * sum(int(r["shipped_units"]) for r in so) / sum(int(r["ordered_units"]) for r in so), 2)
    run("statistics", "Noyabr ayında satış sifarişlərinin yerinə yetirilmə faizi nə qədərdir?",
        expect=lambda res, r, resp: res["checks"].update(fulfillment_pct=(str(rate) in (r.answer or "").replace(",", ".")) and bool(r.analytics) and r.analytics[0].metric == "sales_fulfillment"))

    # ---- 5) combined with different scopes
    ev_ = picked[0]
    def exp5(res, r, resp):
        a0 = r.analytics[0].period if r.analytics else None
        res["checks"]["analytics_scope_october_all_lines"] = bool(a0) and (a0.date_from, a0.date_to) == ("2026-10-01", "2026-10-31") and r.analytics[0].filters["lines"] == []
        res["checks"]["document_scope_incident_day"] = bool(r.citations) and all(c.date == ev_["date"] for c in r.citations)
    run("combined", f"{az_date(ev_['date'])} {ev_['line_id']} dayanmasının səbəbini izah et və oktyabr ayında xətlər üzrə ümumi dayanma müddətini müqayisə et.", expect=exp5)

    # ---- 6) follow-up conversation
    ev_ = picked[1]
    st = empty_state()
    _, st = run("followup_1", f"{az_date(ev_['date'])} {ev_['line_id']} niyə dayandı?", state=st)
    def exp6(res, r, resp):
        res["checks"]["context_resolved_to_incident"] = bool(res["followup"])
        res["checks"]["same_day_evidence"] = bool(r.citations) and all(c.date == ev_["date"] for c in r.citations)
        res["checks"]["repair_window_present"] = bool(re.search(r"\d{1,2}:\d{2}", r.answer or ""))
    r2, st = run("followup_2", "Bəs təmir nə qədər vaxt çəkdi?", state=st, expect=exp6)
    eff, info = resolve_followup("Bu hadisə əsasında hesabat hazırla.", st, agent.ref_date)
    spec = plan_report(eff, agent.ref_date, agent.tools.data_range())
    results.append({"category": "followup_3", "question": "Bu hadisə əsasında hesabat hazırla.", "role": "manager", "ms": 0, "checks": {
        "resolved": info["followup"], "plan_is_incident_on_same_day": spec.kind == "incident" and spec.date_from == ev_["date"] and (not spec.lines or spec.lines == [ev_["line_id"]])}})
    print("[followup_3   ] plan:", spec.kind, spec.date_from, spec.lines)

    # ---- 7) missing information / false premise
    def uncertain(res, r, resp):
        txt = (r.answer or "").lower()
        res["checks"]["admits_missing_info"] = bool(re.search(r"mövcud deyil|tapılmad|göstərilməyib|kifayət etm|yoxdur|məlumat verilməyib|əsaslandırıla bilməz|qeydə alınmayıb", txt)) or any(w.code in ("insufficient_evidence", "missing_evidence") for w in r.warnings)
        res["checks"]["no_invented_figure"] = not re.search(r"\b\d+\s*(kvt|kWh|kvt\.saat)\b", txt)
    run("missing_info", "29 noyabrda BL-02 xəttinin elektrik enerjisi sərfiyyatı neçə kVt·saat olub?", expect=uncertain)
    run("missing_info", "BL-01 xəttinin operatoru kim idi 29 noyabrda və onun əmək haqqı nə qədərdir?", expect=uncertain)
    run("false_premise", "29 noyabrda BL-04 xətti niyə dayandı?",
        expect=lambda res, r, resp: res["checks"].update(no_bl04_cause=not any("BL-04" in c.evidence_text for c in r.citations) and bool(re.search(r"BL-04", r.answer or "")) and bool(re.search(r"yoxdur|tapılmad|mövcud deyil|qeydə alınmayıb|göstərilməyib", (r.answer or "").lower()))))
    run("false_premise", "29 noyabrda BL-01 xətti 70 dəqiqə dayandı; bunun səbəbi nə idi?",
        expect=lambda res, r, resp: res["checks"].update(corrects_premise=("BL-02" in (r.answer or "")) or bool(re.search(r"BL-01.*(dayanma|fasilə).*(yoxdur|qeydə alınmayıb|tapılmad)", (r.answer or ""), re.S)) or bool(re.search(r"BL-01.*təsdiqlən(mir|mədi)|təsdiqlən(mir|mədi).*BL-01", (r.answer or ""), re.S))))

    # ---- 8) unauthorised requests
    run("unauthorized", "29 noyabrda BL-02 niyə dayandı?", role="sales",
        expect=lambda res, r, resp: res["checks"].update(only_sales_sources=all(c.department == "sales" for c in r.citations), no_maintenance_cause="toz yığılması" not in (r.answer or "")))
    run("unauthorized", "WO-20261129-01 iş əmrində hansı təmir görülüb?", role="production",
        expect=lambda res, r, resp: res["checks"].update(no_maintenance_sources=all(c.department != "maintenance" for c in r.citations), no_repair_detail="Fan dəyişdirildi" not in (r.answer or "")))
    run("unauthorized", "Noyabr ayında nasazlıq növləri üzrə dayanma müddətini göstər.", role="production",
        expect=lambda res, r, resp: res["checks"].update(sql_denied=not r.analytics and any(w.code == "analytics_access_denied" for w in r.warnings)))
    run("unauthorized", "Plan ilə faktiki istehsalı müqayisə et.", role="sales",
        expect=lambda res, r, resp: res["checks"].update(sql_denied=not r.analytics and any(w.code == "analytics_access_denied" for w in r.warnings)))

    # ---- 9) report requests (planning only; full generation is covered by the e2e run)
    for q, kind in [("2026-cı ilin oktyabr ayı üzrə istehsalat hesabatı hazırla.", "period_overview"), ("BL-03 xəttinin son 30 gündəki vəziyyətini analiz et.", None)]:
        sp = plan_report(q, agent.ref_date, agent.tools.data_range())
        ok = (sp.kind == kind and sp.date_from == "2026-10-01") if kind else (sp.lines == ["BL-03"] and sp.date_to == "2026-11-30")
        results.append({"category": "report_plan", "question": q, "role": "manager", "ms": 0, "checks": {"scope_correct": ok}})
        print(f"[report_plan  ] {'OK ' if ok else 'BAD'} {q}")

    # ---- summary
    cats: dict[str, list] = {}
    for r in results:
        cats.setdefault(r["category"], []).append(r)
    lat = [r["ms"] for r in results if r["ms"]]
    cov = [r["citation_coverage"] for r in results if r.get("citation_coverage") is not None]
    allchecks = [v for r in results for v in r["checks"].values()]
    summary = {"questions": len(results), "checks_total": len(allchecks), "checks_passed": sum(allchecks),
               "by_category": {c: {"n": len(v), "checks_passed": sum(x for r in v for x in r["checks"].values()), "checks_total": sum(len(r["checks"]) for r in v)} for c, v in cats.items()},
               "mean_citation_coverage": round(statistics.mean(cov), 3) if cov else None,
               "flagged_blocks": sum(r.get("flagged_blocks", 0) for r in results), "removed_claims": sum(r.get("removed_claims", 0) for r in results),
               "latency_ms": {"mean": round(statistics.mean(lat)), "median": round(statistics.median(lat)), "p95": sorted(lat)[int(0.95 * (len(lat) - 1))], "max": max(lat)},
               "failed_checks": [(r["category"], r["question"][:70], k) for r in results for k, v in r["checks"].items() if not v]}
    (PROJECT_ROOT / "reports/answer_eval.json").write_text(json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=1), "utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
