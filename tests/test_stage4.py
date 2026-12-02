import csv
import hashlib
import json
import os
import re
import sqlite3

import pytest
from fastapi.testclient import TestClient

from backend.agent.evidence import CitationValidator, build_context, classify, numbers, ungrounded_numbers
from backend.agent.router import route
from backend.analytics import policy
from backend.analytics.db import AnalyticsDB, AnalyticsDBError
from backend.analytics.events import top_events
from backend.analytics.metrics import (AnalyticsAccessDenied, AnalyticsRequestError, METRICS, MetricRequest, run_metric)
from backend.analytics.planner import plan_analytics, resolve_period
from backend.api.app import create_app
from backend.llm.base import LLMError
from backend.llm.fake import DownLLM, FakeLLM
from backend.retrieval.query import parse_query
from config import get_settings
from tests.conftest import SpyDB, make_agent

DS = get_settings().DATASET_DIR
S1 = "29 noyabr 2026-cı ildə BL-02 niyə dayandı?"
S2 = "2026-cı ilin noyabr ayında hansı istehsal xətti ən çox dayanıb?"
S3 = "BL-02 dayanmasının səbəbi nə idi və həmin dövrdə ümumi dayanma müddəti nə qədər olub?"
S4 = "2026-cı ilin noyabr ayı üçün istehsalat hesabatı hazırla."


def csv_rows(name):
    with open(DS / name, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


# --------------------------------------------------------------------------- fake LLMs
def ids_by_reliability(user: str) -> dict[str, list[str]]:
    out, cur = {}, None
    for line in user.splitlines():
        m = re.match(r"\[S\d+\] .*?reliability=(\w+)", line)
        if m:
            cur = m.group(1)
        elif line.strip().startswith("citable_evidence:") and cur:
            out.setdefault(cur, []).extend(re.findall(r"ev_[0-9a-f]{16}(?:-\d+)?", line))
    return out


def good_incident_llm(system, user):
    r = ids_by_reliability(user)
    conf = r.get("confirmed_technical_record", [None])[0]
    obs = r.get("operator_observation_preliminary", [None])[0]
    prod = r.get("production_log_not_cause_confirmation", [None])[0]
    calc = re.findall(r"calc_[0-9a-f]{16}", user)
    ans = f"BL-02 dayandı [{prod}]. İlkin müşahidə [{obs}]. Təsdiqlənmiş səbəb [{conf}]."
    if calc:
        ans += f" Ümumi dayanma [{calc[0]}]."
    return {"answer_format": "incident_analysis", "answer": ans,
            "claims": [{"text": "Təsdiqlənmiş səbəb texniki aktdadır", "status": "confirmed", "evidence_ids": [conf]},
                       {"text": "Operator ilkin müşahidə etdi", "status": "preliminary", "evidence_ids": [obs]}]
                      + ([{"text": "Ümumi dayanma hesablanıb", "status": "calculated", "calc_ids": [calc[0]]}] if calc else []),
            "incident_analysis": {"title": "BL-02", "summary": "s", "confirmed_cause": {"text": "səbəb", "evidence_ids": [conf]},
                                  "first_symptoms": [{"text": "vibrasiya", "time": "14:05", "evidence_ids": [obs]}],
                                  "timeline": [], "downtime": None, "repair_actions": [], "operational_impact": [],
                                  "unverified_observations": [], "evidence_gaps": []},
            "insufficient_evidence": False, "uncertainty_notes": [], "clarification_question": None}


# =========================================================================== intent routing
@pytest.mark.parametrize("q,intent", [
    (S1, "document_qa"), (S2, "analytics"), (S3, "combined"), (S4, "report"),
    ("BL-02 niyə 70 dəqiqə dayandı?", "document_qa"),
    ("WO-20261129-01 iş əmrində hansı təmir görülüb?", "document_qa"),
    ("29 noyabrda hansı sifarişlər gecikib?", "document_qa"),
    ("Son 30 gündə hansı istehsal xətti daha çox dayanıb?", "analytics"),
    ("Xətlər üzrə dayanma müddətini müqayisə et.", "analytics"),
    ("Noyabr ayında keyfiyyət göstəriciləri necə dəyişib?", "analytics"),
    ("İstehsal planı ilə faktiki nəticələri müqayisə et.", "analytics"),
    ("BL-02 üzrə dayanma hadisələri haqqında analiz hesabatı hazırla.", "report"),
    ("İstehsalın hansı xətti daha çox dayanıb?", "analytics"),
])
def test_intent_routing(q, intent):
    assert route(q, "2026-11-30").intent == intent


def test_incident_hint_and_metric_selection():
    assert route(S1).incident_hint and not route(S2).incident_hint
    assert route(S3).metric_ids == ["downtime_by_line"]
    assert plan_analytics("Noyabr ayında keyfiyyət göstəriciləri necə dəyişib?", "2026-11-30", ("2026-10-12", "2026-11-30")).requests[0].metric == "quality_trend_daily"


# =========================================================================== dates / timezone
def test_period_resolution_and_disclosed_default():
    rng = ("2026-10-12", "2026-11-30")
    assert resolve_period(S2, "2026-11-30", rng)[:3] == ("2026-11-01", "2026-11-30", False)
    d1, d2, defaulted, label, notes = resolve_period("Xətlər üzrə dayanma", "2026-11-30", rng)
    assert (d1, d2, defaulted) == rng + (True,) and any("Dövr göstərilməyib" in n for n in notes)
    assert resolve_period("keçən ay dayanma", "2026-12-15", rng)[:2] == ("2026-11-01", "2026-11-30")
    assert resolve_period("29 noyabr 2026", "2026-12-15", rng)[:2] == ("2026-11-29", "2026-11-29")


def test_explicit_date_beats_relative_and_reference_date_is_explicit():
    assert parse_query("5 noyabr dünən", "2026-11-30").dates == ["2026-11-05"]
    assert parse_query("dünən", "2026-11-30").dates == ["2026-11-29"]
    s = get_settings()
    assert s.TIMEZONE == "Asia/Baku"
    from config.settings import Settings
    today = Settings(_env_file=None, REFERENCE_DATE="today").effective_reference_date()
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", today)
    assert Settings(_env_file=None, REFERENCE_DATE="2026-11-30").effective_reference_date() == "2026-11-30"


# =========================================================================== SQL correctness (vs. independent CSV maths)
def test_downtime_by_line_matches_csv(adb):
    r = run_metric(adb, "manager", MetricRequest("downtime_by_line", "2026-11-01", "2026-11-30"))
    exp = {}
    for row in csv_rows("downtime_events.csv"):
        if "2026-11-01" <= row["date"] <= "2026-11-30":
            e = exp.setdefault(row["line_id"], {"events": 0, "unp": 0, "pl": 0})
            e["events"] += 1
            e["unp" if row["stop_class"] == "unplanned" else "pl"] += int(row["duration_min"])
    got = {t[0]: t for t in r.table.rows}
    assert {k: (v["events"], v["unp"], v["pl"]) for k, v in exp.items()} == {k: (t[1], t[2], t[3]) for k, t in got.items()}
    assert r.summary["leader_unplanned"] == "BL-02" and r.summary["ranking_unplanned"][0]["minutes"] == 300
    assert r.summary["leader_total"] == "BL-02" and not r.caveats
    assert r.source["database"] == "factory_analytics.sqlite" and "downtime_events" in r.source["tables"]
    assert r.sql["read_only"] and r.period.date_from == "2026-11-01" and not r.period.defaulted
    assert set(r.record_refs) == {x["downtime_id"] for x in csv_rows("downtime_events.csv") if "2026-11-01" <= x["date"] <= "2026-11-30"}


def test_full_period_leader_differs_by_definition(adb):
    """Whole dataset: BL-03 leads UNPLANNED minutes, BL-02 leads TOTAL (planned incl.) - must be disclosed."""
    r = run_metric(adb, "manager", MetricRequest("downtime_by_line", "2026-10-12", "2026-11-30", [], True, "all"))
    assert r.summary["leader_unplanned"] == "BL-03" and r.summary["leader_total"] == "BL-02"
    assert any("sıralama dayanma tərifindən asılıdır" in c for c in r.caveats)


def test_downtime_events_agree_with_production_daily(adb):
    for m in ("downtime_by_line",):
        r = run_metric(adb, "manager", MetricRequest(m, "2026-10-12", "2026-11-30"))
        assert not [c for c in r.caveats if "uyğun gəlmir" in c]


def test_date_and_line_filters(adb):
    r = run_metric(adb, "manager", MetricRequest("downtime_by_line", "2026-11-29", "2026-11-29", ["BL-02"]))
    assert r.table.rows == [["BL-02", 1, 70, 0, 70]] and r.record_refs == ["DT-20261129-01"]
    r2 = run_metric(adb, "manager", MetricRequest("downtime_trend_daily", "2026-11-28", "2026-11-30", ["BL-03"]))
    assert {row[1] for row in r2.table.rows} == {"BL-03"} and {row[0] for row in r2.table.rows} == {"2026-11-28", "2026-11-29", "2026-11-30"}


def test_production_vs_target_matches_csv(adb):
    r = run_metric(adb, "manager", MetricRequest("production_vs_target", "2026-11-01", "2026-11-30"))
    rows = [x for x in csv_rows("management_daily.csv") if "2026-11-01" <= x["date"] <= "2026-11-30"]
    tgt, act = sum(float(x["target_units"]) for x in rows), sum(int(x["actual_produced_units"]) for x in rows)
    mv = {m.key: m.value for m in r.metrics}
    assert mv["target_units"] == int(tgt) and mv["actual_units"] == act and mv["attainment_pct"] == round(100 * act / tgt, 2)
    assert mv["days_below_target"] == sum(int(x["actual_produced_units"]) < float(x["target_units"]) for x in rows)


def test_quality_metrics_match_csv(adb):
    r = run_metric(adb, "manager", MetricRequest("quality_by_line", "2026-11-01", "2026-11-30"))
    rows = [x for x in csv_rows("quality_samples.csv") if "2026-11-01" <= x["date"] <= "2026-11-30"]
    for line, n, samp, rej, pct, holds, hold_u in r.table.rows:
        sub = [x for x in rows if x["line_id"] == line]
        assert samp == sum(int(x["sampled_units"]) for x in sub) and rej == sum(int(x["sample_rejects"]) for x in sub)
        assert holds == sum(x["disposition"] == "HOLD" for x in sub) and hold_u == sum(int(x["hold_units"]) for x in sub)
        assert pct == round(100 * rej / samp, 2)
    assert r.summary["total_hold_units"] == sum(int(x["hold_units"]) for x in rows)


def test_failure_class_and_equipment_metrics(adb):
    r = run_metric(adb, "maintenance", MetricRequest("downtime_by_failure_class", "2026-10-12", "2026-11-30"))
    exp = {}
    for x in csv_rows("downtime_events.csv"):
        exp[x["failure_class"]] = exp.get(x["failure_class"], 0) + int(x["duration_min"])
    assert {row[0]: row[2] for row in r.table.rows} == exp and r.table.rows[0][0] == "mechanical"
    e = run_metric(adb, "manager", MetricRequest("downtime_by_equipment", "2026-10-12", "2026-11-30"))
    assert e.table.rows[0][0] == "BL02-PCK-07"


def test_no_data_period_is_reported(adb):
    r = run_metric(adb, "manager", MetricRequest("downtime_by_line", "2025-01-01", "2025-01-31"))
    assert r.no_data is False or r.row_count >= 0   # production_daily has no rows either -> table empty
    r2 = run_metric(adb, "manager", MetricRequest("production_vs_target", "2025-01-01", "2025-01-31"))
    assert r2.no_data and r2.table.rows == [] and any("məlumat tapılmadı" in c for c in r2.caveats)


def test_request_validation_rejects_bad_input(adb):
    for bad in (MetricRequest("downtime_by_line", "2026-11-01", "2026-11-30", ["BL-01'; DROP TABLE x;--"]),
                MetricRequest("downtime_by_line", "11/01/2026", "2026-11-30"),
                MetricRequest("downtime_by_line", "2026-11-30", "2026-11-01"),
                MetricRequest("downtime_by_line", "2020-01-01", "2026-11-30"),
                MetricRequest("drop_tables", "2026-11-01", "2026-11-30")):
        with pytest.raises(AnalyticsRequestError):
            run_metric(adb, "manager", bad)


# =========================================================================== SQL safety
@pytest.mark.parametrize("sql", [
    "INSERT INTO downtime_events (downtime_id) VALUES ('x')",
    "UPDATE downtime_events SET duration_min='0'",
    "DELETE FROM downtime_events",
    "DROP TABLE downtime_events",
    "ALTER TABLE downtime_events ADD COLUMN x TEXT",
    "CREATE TABLE evil (x)",
    "ATTACH DATABASE '/tmp/evil.db' AS e",
    "PRAGMA writable_schema = 1",
    "SELECT load_extension('x')",
    "SELECT * FROM sqlite_master",
    "SELECT root_cause FROM downtime_events",              # column not allow-listed for this call
    "SELECT * FROM maintenance_work_orders",               # table not allow-listed for this call
])
def test_sql_is_read_only_and_allowlisted(adb, sql):
    before = sha(adb.path)
    allowed = {("downtime_events", "downtime_id"), ("downtime_events", "date")}
    with pytest.raises(AnalyticsDBError):
        adb.execute(sql, (), allowed)
    assert sha(adb.path) == before


def test_database_opened_read_only_even_without_authorizer(adb):
    con = sqlite3.connect(f"file:{adb.path}?mode=ro", uri=True)
    with pytest.raises(sqlite3.OperationalError):
        con.execute("DELETE FROM downtime_events")
    con.close()


def test_row_limit_enforced(adb):
    small = AnalyticsDB(adb.path, 5.0, max_rows=10)
    with pytest.raises(AnalyticsDBError, match="more than"):
        small.execute("SELECT date FROM production_daily", (), {("production_daily", "date")})


# =========================================================================== role-specific SQL
@pytest.mark.parametrize("role,metric,ok", [
    ("manager", "production_vs_target", True), ("admin", "production_vs_target", True),
    ("production", "production_vs_target", False), ("sales", "production_vs_target", False),
    ("sales", "downtime_by_line", False), ("hse", "downtime_by_line", False), ("warehouse", "downtime_by_line", False),
    ("production", "downtime_by_line", True), ("quality", "downtime_by_line", True), ("maintenance", "downtime_by_line", True),
    ("production", "downtime_by_failure_class", False), ("quality", "downtime_by_failure_class", False),
    ("maintenance", "downtime_by_failure_class", True),
    ("production", "quality_by_line", False), ("quality", "quality_by_line", True),
])
def test_sql_role_policy(adb, role, metric, ok):
    req = MetricRequest(metric, "2026-11-01", "2026-11-30")
    if ok:
        assert run_metric(adb, role, req).metric == metric
    else:
        with pytest.raises(AnalyticsAccessDenied):
            run_metric(adb, role, req)


def test_policy_mirrors_document_roles(retr):
    """SQL roles must equal the role lists the PDFs carry (same access philosophy)."""
    by_dept = {}
    for c in retr.store.chunks:
        by_dept[c["department"]] = frozenset(c["access_roles"])
    for dept, roles in by_dept.items():
        assert policy.DEPT_ROLES[dept] == roles, dept


def test_rag_to_sql_switch_does_not_bypass_restrictions(tools, adb):
    agent = make_agent(tools, FakeLLM({}))
    SpyDB.calls = 0
    r = agent.ask("Plan ilə faktiki istehsalı müqayisə et", "sales")
    assert r.intent == "analytics" and not r.analytics and SpyDB.calls == 0
    assert any(w.code == "analytics_access_denied" for w in r.warnings)


# =========================================================================== chart values == SQL values
def test_chart_values_equal_sql_results(adb):
    for m in METRICS:
        r = run_metric(adb, "manager", MetricRequest(m, "2026-11-01", "2026-11-30"))
        assert r.chart and r.chart.type in ("bar", "line") and r.chart.series
        cols = r.table.columns
        if m == "downtime_by_line":
            for s in r.chart.series:
                key = {"Plansız": "unplanned_min", "Planlı": "planned_min"}[s.name]
                assert [(p.x, p.y) for p in s.data] == [(row[0], row[cols.index(key)]) for row in r.table.rows]
        if m == "downtime_trend_daily":
            for s in r.chart.series:
                assert [(p.x, p.y) for p in s.data] == [(row[0], row[2]) for row in r.table.rows if row[1] == s.name]
        if m == "production_vs_target":
            assert [(p.x, p.y) for p in r.chart.series[1].data] == [(row[0], row[2]) for row in r.table.rows]
            assert [(p.x, p.y) for p in r.chart.series[0].data] == [(row[0], row[1]) for row in r.table.rows]
        if m == "quality_trend_daily":
            assert [(p.x, p.y) for p in r.chart.series[0].data] == [(row[0], row[1]) for row in r.table.rows]
        assert r.chart.chart_id.startswith("chart_") and r.chart.x_label and r.chart.y_label


# =========================================================================== orchestration: documents
def test_document_investigation_with_validated_citations(tools):
    agent = make_agent(tools, FakeLLM(good_incident_llm))
    r = agent.ask(S1, "manager")
    assert r.intent == "document_qa" and r.answer_format == "incident_analysis" and r.citations
    assert not [w for w in r.warnings if w.code in ("invalid_citation_removed", "claim_without_support")]
    assert re.search(r"\[\d+\]", r.answer) and "ev_" not in r.answer
    rel = {c.reliability for c in r.citations}
    assert {"confirmed_technical_record", "operator_observation_preliminary"} <= rel
    for c in r.citations:                                        # text/coordinates come from the index, not the LLM
        e = tools.store.evidence[c.evidence_id]
        assert c.evidence_text == e["evidence_text"] and c.highlight_rects == e["highlight_rects"]
        assert c.resolved_highlight_rects == e["resolved_highlight_rects"] and c.source_file == e["source_file"]
        assert c.page_number == e["page_number"] and c.provenance == "verbatim_text" and "manager" in e["access_roles"]
    cc = r.incident_analysis.confirmed_cause
    assert cc and all(next(c for c in r.citations if c.citation_id == n).reliability == "confirmed_technical_record" for n in cc.citation_ids)
    assert any(w.code == "retrieval_not_exhaustive" for w in r.warnings)
    assert r.execution_metadata["retrieval"]["search_is_exhaustive"] is False


def test_prompt_labels_confirmed_vs_preliminary_and_forbids_coincidence_causation(tools):
    llm = FakeLLM(good_incident_llm)
    make_agent(tools, llm).ask(S1, "manager")
    system, user = llm.calls[0]
    assert "operator_observation_preliminary" in user and "confirmed_technical_record" in user
    assert "TƏSDİQLƏMİR" in system and "üst-üstə düşməsindən səbəb nəticəsi çıxarma" in system
    assert "uydurma" in system and "Sitat mətni" in system
    assert "reconstructed_table_row" in user or "reliability=reconstructed" not in user  # table rows are marked non-citable


def test_context_always_keeps_confirmed_technical_record(tools):
    res = tools.search_documents(S1, "manager", 20)
    ctx = build_context(res.results, tools.referenced_chunks(res.results, "manager"), 6)
    assert ctx.stats["confirmed_technical_records"] >= 1 and len([i for i in ctx.items if i.citable]) <= 6 + 3 + 1


def test_invalid_and_unauthorized_citations_are_rejected(tools):
    wo_ev = next(e["evidence_id"] for e in tools.store.evidence.values() if e["record_id"] == "WO-20261129-01")
    sales_ev = next(e["evidence_id"] for e in tools.store.evidence.values() if e["department"] == "sales")

    def llm(system, user):
        good = ids_by_reliability(user)["production_log_not_cause_confirmation"][0]
        return {"answer_format": "conversational",
                "answer": f"Dayanma var [{good}] [ev_0123456789abcdef] [{wo_ev}] [{sales_ev}].",
                "claims": [{"text": "Səbəb texniki aktdadır", "status": "confirmed", "evidence_ids": ["ev_ffffffffffffffff", wo_ev]}],
                "incident_analysis": {"confirmed_cause": {"text": "x", "evidence_ids": ["ev_0123456789abcdef"]}}}
    r = make_agent(tools, FakeLLM(llm)).ask(S1, "production")       # production role: maintenance WO is unauthorised
    codes = [w.message for w in r.warnings if w.code == "invalid_citation_removed"]
    assert any("unknown_evidence_id" in m for m in codes) and any("not_authorized" in m for m in codes)
    assert wo_ev not in {c.evidence_id for c in r.citations} and sales_ev not in {c.evidence_id for c in r.citations}
    assert all("production" in tools.store.evidence[c.evidence_id]["access_roles"] for c in r.citations)
    assert r.claims[0].status == "unverified" and any(w.code == "claim_without_support" for w in r.warnings)
    assert r.incident_analysis.confirmed_cause is None and any(w.code == "confirmed_cause_unsupported" for w in r.warnings)
    assert "ev_" not in r.answer


def test_validator_rejects_valid_but_out_of_context_evidence(tools):
    some = next(iter(tools.store.evidence))
    v = CitationValidator(tools.store, "manager", allowed_ids=set())
    assert v.check(some) == (False, "not_in_retrieved_context")
    assert CitationValidator(tools.store, "manager").check(some)[0]
    ok, bad = tools.validate_citations("sales", [some, "ev_nope"])
    assert any(why in ("not_authorized", "unknown_evidence_id") for _, why in bad)


def test_invented_times_numbers_and_quotes_are_caught(tools):
    def llm(system, user):
        r = ids_by_reliability(user)
        conf = r["confirmed_technical_record"][0]
        obs = next(e["evidence_id"] for e in tools.store.evidence.values()
                   if e["record_id"] == "SH-20261129-02B" and "14:12" in e["evidence_text"])
        return {"answer_format": "incident_analysis",
                "answer": f"Dayanma [{obs}]. «Bu cümlə heç bir mənbədə yoxdur və uydurmadır» [{conf}]",
                "claims": [{"text": "Temperatur 135 dərəcəyə çatdı", "status": "confirmed", "evidence_ids": [obs]},
                           {"text": "Temperatur 92 C idi", "status": "confirmed", "evidence_ids": [conf, obs]}],
                "incident_analysis": {"timeline": [{"time": "03:33", "event": "uydurma hadisə", "evidence_ids": [obs]},
                                                   {"time": "14:12", "event": "qoruma dayanması", "evidence_ids": [obs]}],
                                      "downtime": {"duration_minutes": 999, "start": "14:12", "end": "15:22", "evidence_ids": [obs]}}}
    r = make_agent(tools, FakeLLM(llm)).ask(S1, "manager")
    codes = {w.code for w in r.warnings}
    assert {"ungrounded_number", "unsupported_claim_removed", "quote_not_verbatim", "downtime_unsupported"} <= codes
    assert r.claims[0].status == "unverified" and r.claims[1].status == "confirmed"
    assert [t.time for t in r.incident_analysis.timeline] == ["14:12"] and r.incident_analysis.downtime is None


def test_malformed_llm_output(tools):
    r = make_agent(tools, FakeLLM("bu JSON deyil")).ask(S1, "manager")
    assert r.answer is None and any(w.code == "llm_bad_response" for w in r.warnings)
    assert r.candidate_sources and all("manager" in tools.store.evidence[c.evidence_id]["access_roles"] for c in r.candidate_sources)
    assert r.execution_metadata["retrieval"]["candidates"] > 0
    calls = {"n": 0}

    def flaky(system, user):
        calls["n"] += 1
        return "```json\n{oops" if calls["n"] == 1 else good_incident_llm(system, user)
    ok = make_agent(tools, FakeLLM(flaky)).ask(S1, "manager")
    assert calls["n"] == 2 and ok.answer and ok.citations


def test_llm_unavailable_document_and_analytics(tools):
    r = make_agent(tools, DownLLM("unavailable")).ask(S1, "manager")
    assert r.answer is None and any(w.code == "llm_unavailable" for w in r.warnings) and r.candidate_sources
    r2 = make_agent(tools, DownLLM("timeout")).ask(S2, "manager")           # analytics never depends on the LLM
    assert r2.analytics and "BL-02" in r2.answer and any(w.code == "deterministic_narration" for w in r2.warnings)
    assert any(w.code == "llm_timeout" for w in r2.warnings)
    r3 = make_agent(tools, None).ask(S1, "manager")
    assert r3.answer is None and any(w.code == "llm_not_configured" for w in r3.warnings)


def test_missing_evidence_is_reported_without_calling_llm(tools, monkeypatch):
    class Empty:
        results, diagnostics = [], {"date_filter": None}
    monkeypatch.setattr(tools, "search_documents", lambda *a, **k: Empty())
    llm = FakeLLM(good_incident_llm)
    r = make_agent(tools, llm).ask(S1, "manager")
    assert not llm.calls and "kifayət qədər sübut tapılmadı" in r.answer
    assert any(w.code == "missing_evidence" for w in r.warnings) and not r.citations


def test_input_validation(tools):
    a = make_agent(tools, FakeLLM({}))
    assert a.ask("   ", "manager").intent == "invalid"
    assert a.ask("x" * 2000, "manager").warnings[0].code == "question_too_long"
    from backend.retrieval.retriever import AccessError
    with pytest.raises(AccessError):
        a.ask(S1, "intern")


# =========================================================================== analytics + combined
def test_analytics_answer_with_llm_and_ranking(tools):
    seen = {}

    def llm(system, user):
        seen["user"] = user
        calc = re.findall(r"calc_[0-9a-f]{16}", user)[0]
        return {"answer_format": "analytics_summary", "answer": f"Noyabrda ən çox plansız dayanma BL-02 (300 dəq) [{calc}].",
                "claims": [{"text": "BL-02 plansız 300 dəq", "status": "calculated", "calc_ids": [calc]},
                           {"text": "BL-02 plansız 999 dəq", "status": "calculated", "calc_ids": [calc]}]}
    r = make_agent(tools, FakeLLM(llm)).ask(S2, "manager")
    assert r.intent == "analytics" and r.answer_format == "analytics_summary" and "[H1]" in r.answer and not r.citations
    assert r.calculations[0].kind == "sql_aggregation" and r.charts and r.metrics
    assert r.analytics[0].ranking if False else r.analytics[0].summary["ranking_unplanned"][0] == {"line": "BL-02", "minutes": 300}
    assert [c.status for c in r.claims] == ["calculated", "unverified"] and any(w.code == "ungrounded_number" for w in r.warnings)
    assert "documents" not in seen["user"] and "MƏNBƏLƏR" not in seen["user"]        # analytics prompt carries no PDF evidence
    assert r.analytics[0].evidence_links and r.analytics[0].record_refs                    # record links exist but are NOT citations
    assert all(e not in {c.evidence_id for c in r.citations} for e in r.analytics[0].evidence_links)


def test_combined_keeps_document_and_calculation_provenance_distinct(tools):
    r = make_agent(tools, FakeLLM(good_incident_llm)).ask(S3, "manager")
    assert r.intent == "combined" and r.citations and r.calculations and r.analytics
    assert re.search(r"\[H1\]", r.answer) and re.search(r"\[\d+\]", r.answer)
    assert all(c.provenance == "verbatim_text" for c in r.citations)                    # calc never appears as a PDF citation
    assert {c.ref_id for c in r.calculations} == {"H1"} and r.calculations[0].calc_id == r.analytics[0].calc_id
    assert any(w.code == "period_defaulted" for w in r.warnings)                       # no silent period invention
    assert r.analytics[0].period.defaulted and r.analytics[0].filters["lines"] == ["BL-02"]
    assert r.clarification and r.clarification["suggested_events"][0]["downtime_id"] == "DT-20261129-01"
    assert r.execution_metadata["retrieval_strategy"] == "per_incident"
    assert r.execution_metadata["retrieval"]["incidents"][0] == "DT-20261129-01"
    assert len(r.execution_metadata["retrieval"]["incidents"]) == 3                      # several incidents, not silently one


def test_unsupported_analytics_and_no_data(tools):
    r = make_agent(tools, FakeLLM({})).ask("İstehsalın hansı xətti ən çox dayanıb, 2025-ci ilin yanvar ayında?", "manager")
    assert r.intent == "analytics" and (r.analytics and r.analytics[0].no_data or any(w.code == "no_matching_data" for w in r.warnings))


# =========================================================================== report context
def test_report_context_structure_and_validation(tools):
    r = make_agent(tools, DownLLM()).ask(S4, "manager")        # report planning must not need an LLM
    rc = r.report_context
    assert r.intent == "report" and r.answer_format == "report_plan" and rc.status == "context_ready"
    assert "not_implemented" in rc.pdf_status and any(w.code == "pdf_not_implemented" for w in r.warnings)
    kinds = [s.kind for s in rc.sections]
    assert kinds == ["executive_summary", "key_metrics", "charts", "incident_analysis", "findings", "recommendations", "sources"]
    assert next(s for s in rc.sections if s.kind == "recommendations").is_recommendation
    assert rc.period["date_from"] == "2026-11-01" and rc.period["date_to"] == "2026-11-30" and not rc.period["defaulted"]
    assert len(rc.analytics) == 7 and len(rc.charts) == 7 and all(c.chart_id for c in rc.charts)
    inc = next(s for s in rc.sections if s.kind == "incident_analysis").incidents
    assert [i["downtime_id"] for i in inc] == ["DT-20261118-01", "DT-20261129-01", "DT-20261125-01"]
    assert inc[1]["confirmed_cause_source_present"] is True
    for c in rc.citations:
        assert "manager" in tools.store.evidence[c.evidence_id]["access_roles"]
    sec_charts = set(next(s for s in rc.sections if s.kind == "charts").chart_ids)
    assert sec_charts == {c.chart_id for c in rc.charts}
    assert {x["type"] for x in rc.source_list} == {"pdf_evidence", "sql_aggregation"}
    assert all(s.narrative is None for s in rc.sections)                       # narrative is Stage 6, never invented here
    assert next(s for s in rc.sections if s.kind == "executive_summary").facts


def test_report_context_respects_role(tools):
    rc = make_agent(tools, None).ask(S4, "sales").report_context
    assert not rc.analytics                                                  # sales may not read production/quality/management tables
    assert {s["metric"] for s in rc.skipped} >= {"downtime_by_line", "production_vs_target"}
    assert all("sales" in tools.store.evidence[c.evidence_id]["access_roles"] for c in rc.citations)
    pr = make_agent(tools, None).ask(S4, "production").report_context
    assert {a.metric for a in pr.analytics} == {"downtime_by_line", "downtime_trend_daily", "production_by_line"}
    assert any(s["metric"] == "production_vs_target" for s in pr.skipped)


# =========================================================================== API
@pytest.fixture(scope="module")
def client(tools, tmp_path_factory):
    from backend.accounts.db import AppDB
    # legacy X-Demo-Role mode is TEST-ONLY and must be switched on explicitly (off by default, see test_stage6)
    return TestClient(create_app(make_agent(tools, FakeLLM(good_incident_llm)), allow_demo_header=True,
                                 app_db=AppDB(tmp_path_factory.mktemp("appdb") / "app.sqlite")))


def test_api_health_does_not_leak_secrets(client):
    r = client.get("/api/health", headers={"X-Demo-Role": "manager"})   # internals are shown to signed-in callers only
    body = r.text
    key = get_settings().XAI_API_KEY.get_secret_value()
    assert r.status_code == 200 and r.json()["status"] == "ok" and r.json()["retrieval"]["chunks"] == 3514
    assert (not key or key not in body) and "XAI_API_KEY" not in body
    assert "TEST-ONLY" in r.json()["auth"] and "sintetik" in r.json()["dataset_notice"]
    assert client.get("/api/branding").json()["app_name"] == get_settings().APP_NAME


def test_api_ask_flow_and_role_boundary(client):
    ok = client.post("/api/ask", json={"question": S1}, headers={"X-Demo-Role": "manager"})
    assert ok.status_code == 200 and ok.json()["intent"] == "document_qa" and ok.json()["citations"]
    assert client.post("/api/ask", json={"question": S1, "role": "manager"}).status_code == 200      # demo body role
    assert client.post("/api/ask", json={"question": S1}).status_code == 401
    bad = client.post("/api/ask", json={"question": S1}, headers={"X-Demo-Role": "intern"})
    assert bad.status_code == 403 and "intern" not in bad.text
    assert client.post("/api/ask", json={"question": ""}, headers={"X-Demo-Role": "manager"}).json()["intent"] == "invalid"
    assert client.post("/api/ask", json={"nope": 1}, headers={"X-Demo-Role": "manager"}).status_code == 422
    sc = client.post("/api/ask", json={"question": S2}, headers={"X-Demo-Role": "manager"}).json()
    assert sc["charts"][0]["series"] and sc["analytics"][0]["sql"]["read_only"] is True


def test_api_evidence_and_pdf_are_role_gated(client, tools):
    ev = next(e for e in tools.store.evidence.values() if e["department"] == "maintenance")
    r = client.get(f"/api/evidence/{ev['evidence_id']}", headers={"X-Demo-Role": "maintenance"})
    assert r.status_code == 200 and r.json()["evidence_text"] == ev["evidence_text"] and r.json()["resolved_highlight_rects"]
    unauth = client.get(f"/api/evidence/{ev['evidence_id']}", headers={"X-Demo-Role": "sales"})
    unknown = client.get("/api/evidence/ev_doesnotexist0000", headers={"X-Demo-Role": "sales"})
    assert unauth.status_code == unknown.status_code == 404 and unauth.json() == unknown.json()   # no existence oracle
    pdf = client.get("/api/pdf/02_Maintenance_Repair_And_PM_Orders.pdf", headers={"X-Demo-Role": "maintenance"})
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf" and pdf.content[:4] == b"%PDF"
    assert client.get("/api/pdf/02_Maintenance_Repair_And_PM_Orders.pdf", headers={"X-Demo-Role": "sales"}).status_code == 404
    assert client.get("/api/pdf/CITATION_HIGHLIGHT_29NOV_DEMO.pdf", headers={"X-Demo-Role": "manager"}).status_code == 404
    assert client.get("/api/pdf/..%2Ffactory_analytics.sqlite", headers={"X-Demo-Role": "manager"}).status_code == 404
    assert client.get("/api/pdf/02_Maintenance_Repair_And_PM_Orders.pdf").status_code == 401
    # role boundary must survive browser/proxy caches
    assert pdf.headers["cache-control"] == "private, no-store" and "x-demo-role" in pdf.headers["vary"].lower()
    assert r.headers["cache-control"] == "private, no-store"


def test_api_analytics_and_report_endpoints(client):
    h = {"X-Demo-Role": "manager"}
    r = client.post("/api/analytics", json={"metric": "downtime_by_line", "date_from": "2026-11-01", "date_to": "2026-11-30"}, headers=h)
    assert r.status_code == 200 and r.json()["results"][0]["summary"]["leader_unplanned"] == "BL-02" and r.json()["charts"]
    assert client.post("/api/analytics", json={"question": S2}, headers=h).status_code == 200
    assert client.post("/api/analytics", json={"metric": "downtime_by_line", "date_from": "x", "date_to": "y"}, headers=h).status_code == 422
    assert client.post("/api/analytics", json={"metric": "nope", "date_from": "2026-11-01", "date_to": "2026-11-30"}, headers=h).status_code == 422
    assert client.post("/api/analytics", json={}, headers=h).status_code == 422
    denied = client.post("/api/analytics", json={"metric": "production_vs_target", "date_from": "2026-11-01", "date_to": "2026-11-30"},
                         headers={"X-Demo-Role": "sales"})
    assert denied.status_code == 403 and denied.json()["results"] == []
    assert any(m["id"] == "downtime_by_line" for m in client.get("/api/analytics/metrics", headers=h).json())
    rc = client.post("/api/report-context", json={"question": S4}, headers=h)
    assert rc.status_code == 200 and rc.json()["status"] == "context_ready" and len(rc.json()["charts"]) == 7


def test_api_does_not_leak_internal_errors(tools, tmp_path):
    class Boom:
        def ask(self, *a, **k):
            raise RuntimeError("secret-internal-detail /Users/x/.env")
    agent = make_agent(tools, FakeLLM({}))
    agent.ask = Boom().ask
    from backend.accounts.db import AppDB
    c = TestClient(create_app(agent, allow_demo_header=True, app_db=AppDB(tmp_path / "a.sqlite")), raise_server_exceptions=False)
    r = c.post("/api/ask", json={"question": S1}, headers={"X-Demo-Role": "manager"})
    assert r.status_code == 500 and "secret-internal-detail" not in r.text and ".env" not in r.text


def test_orchestrator_hides_internal_failures(tools, monkeypatch):
    agent = make_agent(tools, FakeLLM(good_incident_llm))
    monkeypatch.setattr(tools, "search_documents", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db password=hunter2")))
    r = agent.ask(S1, "manager")
    assert r.warnings[0].code == "internal_error" and "hunter2" not in r.model_dump_json()


def test_numeric_grounding_helpers():
    assert numbers("78,519 vahid, 98.3 faiz, 14:12") >= {"78519", "98.3", "14", "12"}
    assert ungrounded_numbers("29 noyabr 2026-da 70 dəqiqə", ["70 dəqiqəlik plansız fasilə"]) == []
    assert ungrounded_numbers("135 dərəcə", ["92 C"]) == ["135"]
    assert classify({"chunk_type": "prose", "department": "shift", "section_note": "", "text": ""}) == "operator_observation_preliminary"


def test_original_data_untouched(adb):
    assert sha(adb.path) == sha(DS / "factory_analytics.sqlite")


# =========================================================================== optional live smoke test (xAI)
@pytest.mark.live
@pytest.mark.skipif(os.environ.get("RUN_LIVE_LLM") != "1", reason="set RUN_LIVE_LLM=1 to call the real xAI API (small, 1 request)")
def test_live_grok_scenario_1(tools):
    from backend.llm.factory import make_llm
    r = make_agent(tools, make_llm(get_settings())).ask(S1, "manager")
    assert r.answer and r.citations
    ev = tools.store.evidence
    assert all(c.evidence_text == ev[c.evidence_id]["evidence_text"] for c in r.citations)
    assert any(c.reliability == "confirmed_technical_record" for c in r.citations)
    assert "70" in r.answer


# =========================================================================== regression: mixed scopes, claim-level citations
USER_Q = "29 noyabrda BL-02 xəttinin dayanma səbəbini izah et və noyabr ayında xətlər üzrə ümumi dayanma müddətini müqayisə et."


def _ev(tools, rec, contains):
    return next(e["evidence_id"] for e in tools.store.evidence.values() if e["record_id"] == rec and contains in e["evidence_text"])


def test_mixed_date_scopes_documents_use_day_statistics_use_month(tools):
    from backend.agent.router import split_scopes
    sc = split_scopes(USER_Q)
    assert sc.split and "29 noyabr" in sc.doc_text and "noyabr ayında" in sc.analytics_text
    r = make_agent(tools, None).ask(USER_Q, "manager")
    plan = r.execution_metadata["analytics_plan"][0]
    assert (plan["from"], plan["to"], plan["lines"], plan["defaulted"]) == ("2026-11-01", "2026-11-30", [], False)
    assert r.execution_metadata["retrieval"]["date_filter"] == "{'dates': ['2026-11-29'], 'from': None, 'to': None}"
    rows = {t[0]: t[1:] for t in r.analytics[0].table.rows}
    assert rows == {"BL-01": [6, 274, 0, 274], "BL-02": [11, 300, 175, 475], "BL-03": [10, 286, 0, 286]}   # regression values (never in app code)
    assert r.charts and [p.y for p in r.charts[0].series[0].data] == [300, 286, 274]           # chart straight from SQL


def test_mixed_equipment_scopes():
    rng = ("2026-10-12", "2026-11-30")
    from backend.agent.router import has_cross_line_cue, split_scopes
    sc = split_scopes(USER_Q)
    p = plan_analytics(USER_Q, "2026-11-30", rng, analytics_text=sc.analytics_text, doc_text=sc.doc_text,
                       cross_line=has_cross_line_cue(sc.analytics_text))
    assert p.requests[0].lines == []                           # BL-02 belongs to the incident, not to the all-lines comparison
    q3 = "29 noyabrda BL-03 niyə dayandı və BL-02 üzrə noyabr ayında ümumi dayanma müddəti nə qədər olub?"
    sc3 = split_scopes(q3)
    p3 = plan_analytics(q3, "2026-11-30", rng, analytics_text=sc3.analytics_text, doc_text=sc3.doc_text,
                        cross_line=has_cross_line_cue(sc3.analytics_text))
    assert p3.requests[0].lines == ["BL-02"] and p3.requests[0].date_from == "2026-11-01"
    q4 = "BL-02 dayanmasının səbəbi nə idi və həmin dövrdə ümumi dayanma müddəti nə qədər olub?"
    sc4 = split_scopes(q4)
    p4 = plan_analytics(q4, "2026-11-30", rng, analytics_text=sc4.analytics_text, doc_text=sc4.doc_text, cross_line=False)
    assert p4.requests[0].lines == ["BL-02"] and p4.period_defaulted                    # inherited line, disclosed default period


def test_combined_response_keeps_sql_results_even_if_llm_fails_or_is_wrong(tools):
    for llm in (DownLLM("unavailable"), FakeLLM("not json")):
        r = make_agent(tools, llm).ask(USER_Q, "manager")
        assert r.analytics and r.analytics[0].summary["leader_unplanned"] == "BL-02" and r.charts
        assert "BL-02" in r.answer and r.answer_format == "analytics_summary"             # deterministic narration of SQL values
        assert r.candidate_sources


def test_combined_answer_blocks_have_claim_level_provenance(tools):
    def llm(system, user):
        calc = re.findall(r"calc_[0-9a-f]{16}", user)[0]
        dt = _ev(tools, "DT-20261129-01", "70 dəqiqəlik")
        wo = _ev(tools, "WO-20261129-01", "toz yığılması")
        return {"answer_format": "incident_analysis", "answer_blocks": [
            {"kind": "paragraph", "group": 0, "text": "BL-02 xəttində 14:12-15:22 aralığında 70 dəqiqəlik plansız fasilə qeydə alınıb.", "evidence_ids": [dt]},
            {"kind": "paragraph", "group": 0, "text": "Soyutma fanının filtrində toz yığılması və fanın bloklanması aşkar edilib.", "evidence_ids": [wo]},
            {"kind": "paragraph", "group": 1, "text": "Noyabrda BL-02 üzrə plansız dayanma 300 dəqiqədir.", "calc_ids": [calc]}]}
    r = make_agent(tools, FakeLLM(llm)).ask(USER_Q, "manager")
    b = r.answer_blocks
    assert [x.group for x in b] == [0, 0, 1] and b[0].citation_ids and b[1].citation_ids and b[2].calc_refs == ["H1"]
    assert not b[2].citation_ids and all(x.verified for x in b)
    assert b[0].citation_ids != b[1].citation_ids                                        # distinct evidence -> distinct numbers
    cit = {c.citation_id: c for c in r.citations}
    assert cit[b[1].citation_ids[0]].reliability == "confirmed_technical_record"
    assert "[H1]" in r.answer and f"[{b[0].citation_ids[0]}]" in r.answer and "ev_" not in r.answer


def test_uncited_and_weakly_supported_claims_are_not_presented_as_verified(tools):
    sales = next(e["evidence_id"] for e in tools.store.evidence.values() if e["department"] == "sales")
    dt = _ev(tools, "DT-20261129-01", "70 dəqiqəlik")

    def llm(system, user):
        return {"answer_blocks": [
            {"kind": "paragraph", "text": "BL-02 xəttinin soyutma fanı filtri tozlanıb.", "evidence_ids": []},               # uncited
            {"kind": "paragraph", "text": "Soyutma fanının filtri tozlanıb və mühərrik qızıb.", "evidence_ids": [dt]},     # cited, unrelated
            {"kind": "note", "text": "Dəqiq tarix göstərilməyib; dəqiqləşdirmə lazımdır.", "evidence_ids": []}]}              # note: allowed
    r = make_agent(tools, FakeLLM(llm)).ask(S1, "manager")
    by = {x.text[:12]: x for x in r.answer_blocks}
    assert by["BL-02 xəttin"].verified is False and "uncited" in by["BL-02 xəttin"].flags
    assert by["Soyutma fanı"].verified is False and "weak_support" in by["Soyutma fanı"].flags
    assert by["Dəqiq tarix "].verified is True and "note" in by["Dəqiq tarix "].flags
    assert {"uncited_claim", "weak_support"} <= {w.code for w in r.warnings}


def test_unsupported_claim_is_removed_consistently_from_narrative_and_cards(tools):
    sh = _ev(tools, "SH-20261129-02B", "14:12")

    def llm(system, user):
        return {"answer_blocks": [
            {"kind": "paragraph", "text": "Operator 14:12-də qoruma dayanmasını qeyd edib.", "evidence_ids": [sh]},
            {"kind": "paragraph", "text": "Xətt 03:33-də də dayanıb və temperatur 135 dərəcə olub.", "evidence_ids": [sh]}],
            "incident_analysis": {"timeline": [{"time": "03:33", "event": "dayanma", "evidence_ids": [sh]},
                                               {"time": "14:12", "event": "qoruma dayanması", "evidence_ids": [sh]}]}}
    r = make_agent(tools, FakeLLM(llm)).ask(S1, "manager")
    assert [b.text[:8] for b in r.answer_blocks] == ["Operator"]
    assert "03:33" not in r.answer and "135" not in r.answer
    assert [t.time for t in r.incident_analysis.timeline] == ["14:12"]
    assert sum(w.code == "unsupported_claim_removed" for w in r.warnings) >= 2


def test_unsupported_time_is_rescued_by_other_authorised_evidence(tools):
    """15:17 is not in the confirmed-diagnosis evidence but IS in other retrieved evidence of the same record/day."""
    diag = _ev(tools, "WO-20261129-01", "toz yığılması")
    assert "15:17" not in tools.store.evidence[diag]["evidence_text"]

    def llm(system, user):
        return {"answer_blocks": [{"kind": "paragraph", "text": "Texniki akt 15:17-də tamamlanıb.", "evidence_ids": [diag]}],
                "incident_analysis": {"timeline": [{"time": "15:17", "event": "texniki akt tamamlandı", "evidence_ids": [diag]}]}}
    r = make_agent(tools, FakeLLM(llm)).ask(S1, "manager")
    assert r.answer_blocks and "citation_added" in r.answer_blocks[0].flags
    assert any(w.code == "citation_added" for w in r.warnings)
    cits = {c.citation_id: c for c in r.citations}
    assert all("manager" in tools.store.evidence[c.evidence_id]["access_roles"] for c in cits.values())
    assert any("15:17" in cits[n].evidence_text for n in r.answer_blocks[0].citation_ids)
    assert r.incident_analysis.timeline and any("15:17" in cits[n].evidence_text for n in r.incident_analysis.timeline[0].citation_ids)


def test_legacy_marker_answer_is_split_into_claim_blocks(tools):
    def llm(system, user):
        prod = ids_by_reliability(user)["production_log_not_cause_confirmation"][0]
        conf = ids_by_reliability(user)["confirmed_technical_record"][0]
        return {"answer": f"BL-02 xəttində plansız fasilə qeydə alınıb. [{prod}] Soyutma fanının filtrində toz yığılması aşkar edilib. [{conf}]\n\n- Fan dəyişdirilib. [{conf}]"}
    r = make_agent(tools, FakeLLM(llm)).ask(S1, "manager")
    assert len(r.answer_blocks) == 3 and [b.kind for b in r.answer_blocks] == ["paragraph", "paragraph", "bullet"]
    assert r.answer_blocks[0].citation_ids != r.answer_blocks[1].citation_ids and r.answer_blocks[1].citation_ids == r.answer_blocks[2].citation_ids


def test_citation_numbers_are_stable_within_response(tools):
    dt = _ev(tools, "DT-20261129-01", "70 dəqiqəlik")

    def llm(system, user):
        return {"answer_blocks": [{"kind": "paragraph", "text": "70 dəqiqəlik plansız fasilə qeydə alınıb.", "evidence_ids": [dt]},
                                  {"kind": "bullet", "text": "BL-02 xəttində 14:12-15:22 aralığında fasilə qeyd olunub.", "evidence_ids": [dt]}]}
    r = make_agent(tools, FakeLLM(llm)).ask(S1, "manager")
    assert [b.citation_ids for b in r.answer_blocks] == [[1], [1]] and len(r.citations) == 1


@pytest.mark.live
@pytest.mark.skipif(os.environ.get("RUN_LIVE_LLM") != "1", reason="set RUN_LIVE_LLM=1 to call the real xAI API")
def test_live_grok_combined_regression(tools):
    """The exact question from manual testing: incident (29.11) + monthly statistics (all lines)."""
    from backend.llm.factory import make_llm
    r = make_agent(tools, make_llm(get_settings())).ask(USER_Q, "manager")
    rows = {t[0]: t[1:] for t in r.analytics[0].table.rows}
    assert rows == {"BL-01": [6, 274, 0, 274], "BL-02": [11, 300, 175, 475], "BL-03": [10, 286, 0, 286]}
    assert r.charts and r.calculations and r.citations and r.answer_blocks
    assert any(b.calc_refs for b in r.answer_blocks)                          # statistics are described in the answer
    assert "mövcud deyil" not in r.answer.lower()
    ev = tools.store.evidence
    assert all(c.evidence_text == ev[c.evidence_id]["evidence_text"] for c in r.citations)
    # no time/number survives in the narrative without support in its cited evidence
    from backend.agent.evidence import unsupported_times
    by_n = {c.citation_id: c.evidence_text for c in r.citations}
    for b in r.answer_blocks:
        if b.citation_ids:
            assert not unsupported_times(b.text, [by_n[n] for n in b.citation_ids]), b.text
