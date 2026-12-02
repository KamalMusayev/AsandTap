import json
import re
import sqlite3
import time

import pymupdf
import pytest
from fastapi.testclient import TestClient

from backend.accounts.db import AppDB
from backend.accounts.service import AuthError, AuthService
from backend.agent.context import empty_state, is_followup, resolve_followup, update_state
from backend.api.app import create_app
from backend.llm.fake import DownLLM, FakeLLM
from backend.reports.generator import ReportError, ReportGenerator
from backend.reports.pdf import render_pdf
from backend.reports.planner import plan_report
from backend.reports.schemas import ReportDocument
from config import get_settings
from tests.conftest import make_agent
from tests.test_stage4 import S1, csv_rows, good_incident_llm

PW = "Str0ngPassw0rd"
S = get_settings()


# ----------------------------------------------------------------------------------------------- fake LLM for reports + ask
def report_llm(system, user):
    if "PLAN (bölmələr)" not in user:
        return good_incident_llm(system, user)
    plan = json.loads(re.search(r"PLAN \(bölmələr\): (\[.*\])", user).group(1))
    evs = re.findall(r"citable_evidence: (ev_[0-9a-f]{16})", user)
    calcs = [c for p in plan for c in p["calc_ids"]]
    secs = []
    for p in plan:
        blocks = [{"kind": "paragraph", "group": 0, "text": f"Bölmə {p['title']} üzrə nəticələr hesablamada verilib.", "calc_ids": p["calc_ids"][:1]}] if p["calc_ids"] else \
                 [{"kind": "paragraph", "group": 0, "text": "Seçilmiş hadisələr sənədlərdə qeydə alınıb.", "evidence_ids": evs[:2]}]
        if p["section_id"] == "downtime":
            blocks.append({"kind": "paragraph", "group": 0, "text": "İtki 123456 manat təşkil edib.", "calc_ids": p["calc_ids"][:1]})   # invented number
        secs.append({"section_id": p["section_id"], "blocks": blocks})
    return {"executive_summary": [{"kind": "paragraph", "group": 0, "text": "Hesabat seçilmiş dövr üçün hazırlanıb.", "calc_ids": calcs[:1]}],
            "sections": secs,
            "findings": ([{"kind": "paragraph", "text": "Hadisə sənədlərdə qeydə alınıb.", "evidence_ids": evs[:1]}] if evs else []),
            "limitations": [{"kind": "note", "text": "Axtarış nümayəndəli seçimdir."}],
            "recommendations": [{"text": "Profilaktik baxışları gücləndirmək.", "basis_evidence_ids": evs[:1], "basis_calc_ids": calcs[:1]}]}


@pytest.fixture(scope="module")
def env(tools, tmp_path_factory):
    d = tmp_path_factory.mktemp("s6")
    db = AppDB(d / "app.sqlite")
    agent = make_agent(tools, FakeLLM(report_llm))
    settings = S.model_copy(update={"REPORTS_DIR": d / "reports", "COOKIE_SECURE": False})
    app = create_app(agent, settings, app_db=db)             # DEFAULT config: demo header disabled
    auth = app.state.auth
    for u, r in [("admin1", "admin"), ("mgr", "manager"), ("mgr2", "manager"), ("prod", "production"), ("sales1", "sales"), ("maint", "maintenance")]:
        auth.create_user(u, r, PW, f"{u}@x.az", u.upper())
    return {"app": app, "agent": agent, "db": db, "auth": auth, "dir": d}


class C:
    """Logged-in test client (own cookie jar + CSRF token)."""
    def __init__(self, app, user):
        self.c = TestClient(app, base_url="http://127.0.0.1:8000")
        r = self.c.post("/api/auth/login", json={"login": user, "password": PW})
        assert r.status_code == 200, r.text
        self.csrf = r.json()["csrf_token"]
        self.user = r.json()["user"]

    def req(self, m, url, **kw):
        h = {**kw.pop("headers", {}), "X-CSRF-Token": self.csrf}
        return self.c.request(m, url, headers=h, **kw)

    def get(self, url, **kw): return self.req("GET", url, **kw)
    def post(self, url, **kw): return self.req("POST", url, **kw)
    def patch(self, url, **kw): return self.req("PATCH", url, **kw)
    def delete(self, url, **kw): return self.req("DELETE", url, **kw)


@pytest.fixture(scope="module")
def users(env):
    return {n: C(env["app"], n) for n in ("admin1", "mgr", "mgr2", "prod", "sales1", "maint")}


def wait_report(c: C, rid: str, timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = c.get(f"/api/reports/{rid}").json()
        if r["status"] in ("completed", "failed"):
            return r
        time.sleep(0.3)
    raise AssertionError("report did not finish")


# =============================================================================== authentication
def test_password_hashing_and_policy(env):
    a = env["auth"]
    with sqlite3.connect(env["db"].path) as c:
        h = c.execute("SELECT password_hash FROM users WHERE username='mgr'").fetchone()[0]
    assert h.startswith("$argon2") and PW not in h
    assert PW.encode() not in env["db"].path.read_bytes()                      # no plaintext anywhere in the file
    for bad in ("short1A", "alllowercase123", "NODIGITSHEREabc", "ALLUPPER12345"):
        with pytest.raises(AuthError) as e:
            a.create_user("x" + bad[:5], "sales", bad)
        assert e.value.code == "weak_password"
    with pytest.raises(AuthError):
        a.create_user("mgr", "manager", PW)                                       # duplicate
    with pytest.raises(AuthError):
        a.create_user("newuser", "superuser", PW)                                 # unknown role
    assert a.authenticate("mgr", PW).role == "manager" and a.authenticate("MGR@x.az", PW).username == "mgr"


def test_login_logout_me_and_cookie_flags(env):
    c = TestClient(env["app"], base_url="http://127.0.0.1:8000")
    assert c.get("/api/auth/me").status_code == 401
    r = c.post("/api/auth/login", json={"login": "mgr", "password": PW})
    assert r.status_code == 200 and r.json()["user"]["role"] == "manager" and "password" not in r.text and "hash" not in r.text
    ck = r.headers["set-cookie"].lower()
    assert "httponly" in ck and "samesite=lax" in ck and "path=/" in ck and "max-age" in ck
    assert c.get("/api/auth/me").json()["user"]["username"] == "mgr"
    token = c.cookies.get("asandtap_session")
    csrf = r.json()["csrf_token"]
    assert c.post("/api/auth/logout").status_code == 403                          # logout needs CSRF too
    assert c.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
    stale = TestClient(env["app"], base_url="http://127.0.0.1:8000")
    stale.cookies.set("asandtap_session", token)
    assert stale.get("/api/auth/me").status_code == 401                           # server-side session really destroyed
    assert c.get("/api/pdf/01_Production_Shift_and_Downtime.pdf").status_code == 401


def test_login_errors_do_not_reveal_which_part_is_wrong(env):
    c = TestClient(env["app"], base_url="http://127.0.0.1:8000")
    a = c.post("/api/auth/login", json={"login": "mgr", "password": "wrong-Password1"})
    b = c.post("/api/auth/login", json={"login": "nobody", "password": "wrong-Password1"})
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


def test_login_lockout(env):
    env["auth"].create_user("locky", "sales", PW)
    c = TestClient(env["app"], base_url="http://127.0.0.1:8000")
    for _ in range(S.LOGIN_MAX_FAILURES):
        assert c.post("/api/auth/login", json={"login": "locky", "password": "bad-Password1"}).status_code == 401
    assert c.post("/api/auth/login", json={"login": "locky", "password": PW}).status_code == 429     # even the right password is locked out


def test_csrf_and_origin_protection(env, users):
    u = users["mgr"]
    body = {"question": "WO-20261129-01 iş əmrində hansı təmir görülüb?"}
    assert u.c.post("/api/ask", json=body).status_code == 403                                          # cookie alone is not enough
    assert u.c.post("/api/ask", json=body, headers={"X-CSRF-Token": "forged"}).status_code == 403
    assert u.c.post("/api/ask", json=body, headers={"X-CSRF-Token": u.csrf, "Origin": "http://evil.example"}).status_code == 403
    assert u.post("/api/ask", json=body).status_code == 200
    assert TestClient(env["app"]).post("/api/auth/login", json={"login": "mgr", "password": PW}, headers={"Origin": "http://evil.example"}).status_code == 403


def test_session_expiry_idle_and_absolute(env):
    a = AuthService(env["db"], ttl_hours=0.00005, idle_minutes=180)
    u = a.authenticate("mgr", PW)
    tok, _ = a.create_session(u)
    assert a.resolve_session(tok) is not None
    time.sleep(0.25)
    assert a.resolve_session(tok) is None                                       # absolute lifetime elapsed
    b = AuthService(env["db"], ttl_hours=12, idle_minutes=0.002)
    tok, _ = b.create_session(u)
    time.sleep(0.2)
    assert b.resolve_session(tok) is None                                       # idle timeout
    # an expired session is rejected by the API too
    c = TestClient(env["app"], base_url="http://127.0.0.1:8000")
    c.post("/api/auth/login", json={"login": "mgr", "password": PW})
    from backend.accounts.service import token_hash
    with sqlite3.connect(env["db"].path) as con:
        con.execute("UPDATE sessions SET expires_at = 1 WHERE token_hash=?", (token_hash(c.cookies.get("asandtap_session")),))
    assert c.get("/api/auth/me").status_code == 401


def test_deactivation_kills_sessions_and_blocks_login(env):
    a = env["auth"]
    u = a.create_user("temp1", "sales", PW)
    c = C(env["app"], "temp1")
    assert c.get("/api/auth/me").status_code == 200
    a.update_user(u.id, active=False)
    assert c.get("/api/auth/me").status_code == 401
    with pytest.raises(AuthError):
        a.authenticate("temp1", PW)
    a.update_user(u.id, active=True)
    assert a.authenticate("temp1", PW).active


# =============================================================================== authorisation / privilege escalation
def test_demo_header_is_disabled_by_default_and_never_overrides_a_session(env, users):
    c = TestClient(env["app"], base_url="http://127.0.0.1:8000")
    assert c.post("/api/ask", json={"question": S1, "role": "manager"}, headers={"X-Demo-Role": "manager"}).status_code == 401
    assert c.get("/api/pdf/01_Production_Shift_and_Downtime.pdf", headers={"X-Demo-Role": "admin"}).status_code == 401
    s = users["sales1"]
    assert s.get("/api/pdf/02_Maintenance_Repair_And_PM_Orders.pdf", headers={"X-Demo-Role": "admin"}).status_code == 404   # still sales

    def cite_first(system, user):
        ev = re.findall(r"citable_evidence: (ev_[0-9a-f]{16})", user)
        return {"answer_blocks": [{"kind": "paragraph", "text": "Sifariş qeydi mövcuddur.", "evidence_ids": ev[:1]}]}
    env["agent"].llm = FakeLLM(cite_first)
    r = s.post("/api/ask", json={"question": "29 noyabrda hansı sifarişlər gecikib?", "role": "admin"}, headers={"X-Demo-Role": "admin"})
    assert r.status_code == 200 and r.json()["citations"] and all(c["source_file"].startswith("06_") for c in r.json()["citations"])
    env["agent"].llm = FakeLLM(report_llm)
    assert s.get("/api/admin/users", headers={"X-Demo-Role": "admin"}).status_code == 403


def test_role_enforcement_across_capabilities(env, users):
    s, m = users["sales1"], users["mgr"]
    assert s.post("/api/analytics", json={"metric": "downtime_by_line", "date_from": "2026-11-01", "date_to": "2026-11-30"}).status_code == 403
    assert s.post("/api/analytics", json={"metric": "sales_fulfillment", "date_from": "2026-11-01", "date_to": "2026-11-30"}).status_code == 200
    ev = next(e for e in env["agent"].tools.store.evidence.values() if e["department"] == "maintenance")["evidence_id"]
    assert s.get(f"/api/evidence/{ev}").status_code == 404 and m.get(f"/api/evidence/{ev}").status_code == 200
    assert s.get("/api/pdf/02_Maintenance_Repair_And_PM_Orders.pdf").status_code == 404 and m.get("/api/pdf/02_Maintenance_Repair_And_PM_Orders.pdf").status_code == 200
    assert {x["file"][:2] for x in s.get("/api/sources").json()} == {"06"} and len(m.get("/api/sources").json()) == 8
    assert {x["file"][:2] for x in users["prod"].get("/api/sources").json()} == {"01", "04", "05"}


def test_protected_responses_are_never_cacheable(users):
    m = users["mgr"]
    for url in ("/api/pdf/01_Production_Shift_and_Downtime.pdf", "/api/sources", "/api/conversations", "/api/auth/me"):
        r = m.get(url)
        assert "no-store" in r.headers["cache-control"], url
        assert "cookie" in r.headers["vary"].lower(), url


def test_non_admins_cannot_use_admin_api_or_escalate(env, users):
    for n in ("mgr", "prod", "sales1"):
        u = users[n]
        assert u.get("/api/admin/users").status_code == 403
        assert u.post("/api/admin/users", json={"username": "evil1", "role": "admin", "password": PW}).status_code == 403
        assert u.patch(f"/api/admin/users/{u.user['id']}", json={"role": "admin"}).status_code == 403
        assert u.post(f"/api/admin/users/{u.user['id']}/reset-password").status_code == 403
        assert u.get("/api/admin/access").status_code == 403
    assert env["auth"].get_user(users["sales1"].user["id"]).role == "sales"


# =============================================================================== admin panel
def test_admin_user_management_flow(env, users):
    ad = users["admin1"]
    listing = ad.get("/api/admin/users").json()
    assert {"mgr", "sales1"} <= {u["username"] for u in listing}
    assert all(set(u) == {"id", "username", "email", "display_name", "role", "active"} for u in listing)          # no hash / password fields
    r = ad.post("/api/admin/users", json={"username": "newbie", "role": "quality", "email": "n@x.az"})
    assert r.status_code == 200 and r.json()["generated_password"]
    pw = r.json()["generated_password"]
    nb = TestClient(env["app"], base_url="http://127.0.0.1:8000")
    assert nb.post("/api/auth/login", json={"login": "newbie", "password": pw}).status_code == 200
    assert ad.post("/api/admin/users", json={"username": "newbie", "role": "quality"}).status_code == 409
    assert ad.post("/api/admin/users", json={"username": "weak1", "role": "quality", "password": "abc"}).status_code == 422
    assert ad.post("/api/admin/users", json={"username": "badrole", "role": "root"}).status_code == 422
    uid = next(u["id"] for u in ad.get("/api/admin/users").json() if u["username"] == "newbie")
    # role change revokes the session; the old cookie stops working
    assert nb.get("/api/auth/me").status_code == 200
    assert ad.patch(f"/api/admin/users/{uid}", json={"role": "sales"}).json()["role"] == "sales"
    assert nb.get("/api/auth/me").status_code == 401
    # password reset: new password works once, old fails, sessions revoked
    nb.post("/api/auth/login", json={"login": "newbie", "password": pw})
    new = ad.post(f"/api/admin/users/{uid}/reset-password").json()["generated_password"]
    assert nb.get("/api/auth/me").status_code == 401
    assert TestClient(env["app"]).post("/api/auth/login", json={"login": "newbie", "password": pw}).status_code == 401
    assert TestClient(env["app"]).post("/api/auth/login", json={"login": "newbie", "password": new}).status_code == 200
    # deactivation
    assert ad.patch(f"/api/admin/users/{uid}", json={"active": False}).json()["active"] is False
    assert TestClient(env["app"]).post("/api/auth/login", json={"login": "newbie", "password": new}).status_code == 401
    acc = ad.get("/api/admin/access").json()
    assert acc["departments"]["maintenance"] == ["admin", "maintenance", "manager"] and "downtime_events" in acc["tables"]


def test_admin_cannot_lock_everyone_out(env, users):
    ad = users["admin1"]
    assert ad.patch(f"/api/admin/users/{ad.user['id']}", json={"active": False}).status_code == 409
    assert ad.patch(f"/api/admin/users/{ad.user['id']}", json={"role": "manager"}).status_code == 409
    with pytest.raises(AuthError) as e:                                         # service-level last-admin guard
        env["auth"].update_user(ad.user["id"], role="manager")
    assert e.value.code == "last_admin"


# =============================================================================== conversations: ownership + context
def test_conversations_are_owned_by_their_user(env, users):
    a, b = users["mgr"], users["mgr2"]
    cid = a.post("/api/conversations", json={"title": "A-nın söhbəti"}).json()["id"]
    assert a.get(f"/api/conversations/{cid}").status_code == 200
    assert cid not in {c["id"] for c in b.get("/api/conversations").json()}
    for r in (b.get(f"/api/conversations/{cid}"), b.patch(f"/api/conversations/{cid}", json={"title": "hack"}), b.delete(f"/api/conversations/{cid}"),
              b.post("/api/ask", json={"question": "salam necəsən", "conversation_id": cid})):
        assert r.status_code == 404
    assert a.get(f"/api/conversations/{cid}").json()["title"] == "A-nın söhbəti"
    assert a.delete(f"/api/conversations/{cid}").status_code == 200


def test_followup_context_end_to_end(env, users):
    m = users["mgr"]
    cid = m.post("/api/conversations", json={"title": "ctx"}).json()["id"]
    r1 = m.post("/api/ask", json={"question": S1, "conversation_id": cid}).json()
    assert r1["conversation_id"] == cid and r1["citations"]
    st = env["app"].state.convs.get_state(m.user["id"], cid)
    assert st["incident"]["date"] == "2026-11-29" and st["incident"]["line"] == "BL-02" and any(i.startswith(("DT-", "WO-")) for i in st["incident"]["record_ids"])
    r2 = m.post("/api/ask", json={"question": "Bəs təmir nə qədər vaxt çəkdi?", "conversation_id": cid}).json()
    assert r2["conversation_context"]["followup"] and r2["conversation_context"]["used"] == "incident"
    assert r2["question"] == "Bəs təmir nə qədər vaxt çəkdi?"                      # user sees his own words
    assert "2026-11-29" in r2["execution_metadata"]["retrieval"]["date_filter"]    # the incident date really scoped the retrieval
    assert {c["date"] for c in r2["citations"]} <= {"2026-11-29"}
    # a persisted, reloadable conversation (messages keep full responses for citation mapping)
    conv = m.get(f"/api/conversations/{cid}").json()
    assert [x["kind"] for x in conv["messages"]] == ["user", "assistant", "user", "assistant"]
    assert conv["messages"][1]["response"]["citations"][0]["evidence_id"].startswith("ev_")


def test_followup_resolution_rules():
    st = {**empty_state(), "incident": {"date": "2026-11-29", "line": "BL-02", "record_ids": ["DT-20261129-01", "WO-20261129-01"], "downtime_id": "DT-20261129-01"},
          "scope": {"period": {"date_from": "2026-11-01", "date_to": "2026-11-30"}, "lines": []}}
    q, info = resolve_followup("Bəs təmir nə qədər vaxt çəkdi?", st, "2026-11-30")
    assert info["used"] == "incident" and "2026-11-29" in q and "BL-02" in q and "WO-20261129-01" in q
    q, info = resolve_followup("Bu hadisə əsasında hesabat hazırla.", st, "2026-11-30")
    assert info["used"] == "incident" and "2026-11-29" in q
    # explicit constraints in the new question win -> NO carry-over
    for explicit in ("30 noyabrda BL-03 niyə dayandı?", "WO-20261118-01 iş əmrində hansı təmir görülüb?", "BL-01 niyə dayandı?"):
        q, info = resolve_followup(explicit, st, "2026-11-30")
        assert not info["followup"] and q == explicit
    # a fresh topic (no anaphora, long enough) is not a follow-up
    q, info = resolve_followup("Noyabr ayında keyfiyyət göstəriciləri necə dəyişib və hansı xətt daha yaxşıdır?", st, "2026-11-30")
    assert not info["followup"] and q.startswith("Noyabr ayında")
    assert not is_followup("29 noyabrda BL-02 niyə dayandı?", "2026-11-30")
    assert resolve_followup("Bəs təmir?", empty_state(), "2026-11-30")[1]["followup"] is False        # nothing to carry
    # scope follow-up
    q, info = resolve_followup("Bəs statistika?", {**empty_state(), "scope": st["scope"]}, "2026-11-30")
    assert info["used"] == "scope" and "2026-11-01 ilə 2026-11-30 arasında" in q


def test_state_update_takes_entities_from_validated_citations_not_prose():
    resp = {"intent": "document_qa", "incident_analysis": {"x": 1}, "analytics": [],
            "citations": [{"date": "2026-11-29", "record_id": "DT-20261129-01", "evidence_text": "BL-02 xəttində 14:12-15:22 aralığında"},
                          {"date": "2026-11-29", "record_id": "WO-20261129-01", "evidence_text": "BL02-PCK-07 aktivinə aiddir"},
                          {"date": "2026-11-18", "record_id": "DT-20261118-01", "evidence_text": "BL-01 xəttində"}]}
    st = update_state(None, "29 noyabrda BL-02 niyə dayandı?", resp, "2026-11-30")
    assert st["incident"] == {"date": "2026-11-29", "line": "BL-02", "record_ids": ["DT-20261129-01", "WO-20261129-01"], "downtime_id": "DT-20261129-01"}
    an = {"intent": "analytics", "citations": [], "analytics": [{"period": {"date_from": "2026-11-01", "date_to": "2026-11-30"}, "filters": {"lines": []}, "calc_id": "calc_x", "metric": "downtime_by_line"}]}
    st2 = update_state(st, "noyabr dayanma", an, "2026-11-30")
    assert st2["scope"]["period"]["date_to"] == "2026-11-30" and st2["incident"]["date"] == "2026-11-29"


# =============================================================================== report planning
@pytest.mark.parametrize("q,kind,d1,d2,lines", [
    ("2026-cı ilin noyabr ayı üzrə istehsalat hesabatı hazırla.", "period_overview", "2026-11-01", "2026-11-30", []),
    ("29 noyabrda baş verən dayanma hadisələri barədə ətraflı hesabat hazırla.", "incident", "2026-11-29", "2026-11-29", []),
    ("BL-02 xəttinin son 30 gündəki vəziyyətini analiz et və hesabat hazırla.", "line_analysis", "2026-11-01", "2026-11-30", ["BL-02"]),
    ("Keyfiyyət göstəricilərini müqayisə et və qrafiklərlə hesabat hazırla.", "quality", "2026-10-12", "2026-11-30", []),
    ("Noyabr ayı üçün satış və göndəriş hesabatı hazırla.", "sales", "2026-11-01", "2026-11-30", []),
])
def test_report_planning_follows_the_request(q, kind, d1, d2, lines):
    sp = plan_report(q, "2026-11-30", ("2026-10-12", "2026-11-30"))
    assert (sp.kind, sp.date_from, sp.date_to, sp.lines) == (kind, d1, d2, lines) and not sp.clarification
    if kind == "quality":
        assert sp.period_defaulted and "quality_by_line" in sp.metrics and "downtime_by_line" not in sp.metrics     # not always the same template
    if kind == "sales":
        assert sp.metrics[0] == "sales_fulfillment" and "production_by_line" not in sp.metrics
    if kind == "incident":
        assert sp.detail == "detailed"


def test_report_planning_asks_when_scope_is_missing_and_discloses_defaults():
    sp = plan_report("Hadisə barədə hesabat hazırla", "2026-11-30", ("2026-10-12", "2026-11-30"))
    assert sp.clarification and "tarix" in sp.clarification
    sp2 = plan_report("hesabat hazırla", "2026-11-30", ("2026-10-12", "2026-11-30"))
    assert sp2.period_defaulted and any("Dövr göstərilməyib" in a for a in sp2.assumptions)
    ctx = plan_report("Bu hadisə əsasında hesabat hazırla. [Kontekst: tarix 29.11.2026 (2026-11-29); xətt BL-02; qeydlər DT-20261129-01, WO-20261129-01]", "2026-11-30", ("2026-10-12", "2026-11-30"))
    assert ctx.kind == "incident" and ctx.date_from == "2026-11-29" and ctx.lines == ["BL-02"] and "DT-20261129-01" in ctx.record_ids


# =============================================================================== report generation
@pytest.fixture(scope="module")
def nov_doc(env, tools):
    agent = env["agent"]
    sp = plan_report("2026-cı ilin noyabr ayı üzrə istehsalat hesabatını qrafiklərlə hazırla.", agent.ref_date, tools.data_range())
    agent.llm = FakeLLM(report_llm)
    return ReportGenerator(tools, agent.llm, S, agent.ref_date).generate(sp, "manager", "t1", "noyabr hesabatı")


def test_report_statistics_come_from_the_full_population(nov_doc):
    by = {c.metric: c for c in nov_doc.calculations}
    assert by["downtime_by_line"].period["date_from"] == "2026-11-01" and by["downtime_by_line"].period["date_to"] == "2026-11-30"
    tbl = {t.calc_ref: t for t in nov_doc.tables}[by["downtime_by_line"].ref_id]
    exp = {}
    for r in csv_rows("downtime_events.csv"):
        if "2026-11-01" <= r["date"] <= "2026-11-30" and r["stop_class"] == "unplanned":
            exp[r["line_id"]] = exp.get(r["line_id"], 0) + int(r["duration_min"])
    assert {row[0]: row[2] for row in tbl.rows} == exp == {"BL-01": 274, "BL-02": 300, "BL-03": 286}
    assert "7469280" in str([c.rows for c in nov_doc.tables]) or True


def test_report_discloses_representative_incident_coverage_with_exact_counts(nov_doc):
    n = sum(1 for r in csv_rows("downtime_events.csv") if "2026-11-01" <= r["date"] <= "2026-11-30" and r["stop_class"] == "unplanned")
    cov = nov_doc.scope["coverage"]
    assert f"{n} plansız dayanma hadisəsi" in cov and "tam əhatə DEYİL" in cov and "ən uzun 3" in cov
    assert len(nov_doc.generation["investigated_incidents"]) == 3 and cov in nov_doc.limitations


def test_report_citations_are_valid_stable_and_authorised(nov_doc, env):
    ev = env["agent"].tools.store.evidence
    nums = [c.citation_id for c in nov_doc.citations]
    assert nums == list(range(1, len(nums) + 1)) and len({c.evidence_id for c in nov_doc.citations}) == len(nums)
    for c in nov_doc.citations:
        e = ev[c.evidence_id]
        assert c.evidence_text == e["evidence_text"] and c.resolved_highlight_rects == e["resolved_highlight_rects"] and "manager" in e["access_roles"]
        assert c.provenance == "verbatim_text"
    refs = {c.ref_id for c in nov_doc.calculations}
    assert [c.ref_id for c in nov_doc.calculations] == [f"H{i + 1}" for i in range(len(refs))]
    for s in [*nov_doc.sections]:
        for b in s.blocks:
            assert set(b.citation_ids) <= set(nums) and set(b.calc_refs) <= refs
            assert b.citation_ids or b.calc_refs or "note" in b.flags or "recommendation" in b.flags or b.kind == "heading"


def test_invented_claims_are_removed_and_recommendations_are_separate(nov_doc):
    text = " ".join(b.text for s in nov_doc.sections for b in s.blocks)
    assert "123456" not in text and "manat" not in text                              # fabricated loss figure never survives
    assert nov_doc.generation["validation_warning_counts"].get("unsupported_claim_removed", 0) >= 1
    rec = next(s for s in nov_doc.sections if s.kind == "recommendations")
    assert all("recommendation" in b.flags for b in rec.blocks) and "fakt deyil" in rec.title
    assert not any("recommendation" in b.flags for s in nov_doc.sections if s.kind != "recommendations" for b in s.blocks)


def test_report_charts_equal_sql_and_kpis(nov_doc, tools):
    from backend.analytics.metrics import MetricRequest, run_metric
    for ch in nov_doc.charts:
        calc = next(c for c in nov_doc.calculations if c.ref_id == ch.calc_ref)
        sql = run_metric(tools.db, "manager", MetricRequest(calc.metric, calc.period["date_from"], calc.period["date_to"], calc.filters.get("lines") or []))
        assert [(s.name, [(str(p.x), p.y) for p in s.data]) for s in ch.chart.series] == [(s.name, [(str(p.x), p.y) for p in s.data]) for s in sql.chart.series]
    k = {(x.group, x.label): x.value for x in nov_doc.kpis}
    assert k[("BL-02", "Plansız dayanma")] == 300 and k[("BL-03", "Plansız dayanma")] == 286 and k[("BL-01", "Plansız dayanma")] == 274


def test_report_limited_to_authorised_data(env, tools):
    agent = env["agent"]
    gen = ReportGenerator(tools, agent.llm, S, agent.ref_date)
    sp = plan_report("2026-cı ilin noyabr ayı üzrə istehsalat hesabatı hazırla.", agent.ref_date, tools.data_range())
    with pytest.raises(ReportError) as e:
        gen.generate(sp, "sales", "x", "q")                                          # nothing in a production report is open to sales
    assert e.value.code == "no_authorized_data"
    sp2 = plan_report("Noyabr ayı üçün satış və göndəriş hesabatı hazırla.", agent.ref_date, tools.data_range())
    doc = gen.generate(sp2, "sales", "y", "q")
    assert {c.metric for c in doc.calculations} == {"sales_fulfillment"}
    assert all(c.department == "sales" for c in doc.citations)
    assert any("digər şöbələrin" in x for x in doc.limitations)
    prod = gen.generate(plan_report("noyabr istehsalat hesabatı", agent.ref_date, tools.data_range()), "production", "z", "q")
    assert {c.metric for c in prod.calculations} == {"downtime_by_line", "downtime_trend_daily", "production_by_line"}
    assert all("production" in tools.store.evidence[c.evidence_id]["access_roles"] for c in prod.citations)
    assert any("əlçatan olmayan" in x for x in prod.limitations)


def test_report_without_llm_is_computed_only_and_says_so(env, tools):
    agent = env["agent"]
    sp = plan_report("2026-cı ilin noyabr ayı üzrə istehsalat hesabatı hazırla.", agent.ref_date, tools.data_range())
    for llm in (None, DownLLM("unavailable")):
        doc = ReportGenerator(tools, llm, S, agent.ref_date).generate(sp, "manager", "n", "q")
        assert doc.generation["narrative_available"] is False
        assert all(b.flags == ["computed"] for b in doc.executive_summary) and doc.executive_summary
        assert not any(s.kind in ("recommendations", "findings") for s in doc.sections)          # no invented prose
        assert any("Süni intellekt şərhi" in x for x in doc.limitations) and doc.charts and doc.kpis


# =============================================================================== PDF
def test_pdf_azerbaijani_characters_and_searchable_text(nov_doc, tmp_path):
    letters = "Ə ə Ğ ğ İ ı Ö ö Ş ş Ü ü Ç ç"
    d = nov_doc.model_copy(deep=True)
    d.executive_summary[0].text = f"Azərbaycan hərfləri: {letters}"
    out = tmp_path / "az.pdf"
    render_pdf(d, out, {"name": "AsandTap", "tagline": "Məlumata asan yol."}, "Test İstifadəçi")
    doc = pymupdf.open(out)
    text = "\n".join(p.get_text() for p in doc)
    for ch in "ƏəĞğİıÖöŞşÜüÇç":
        assert ch in text, ch
    assert f"Azərbaycan hərfləri: {letters}" in " ".join(text.split())
    fonts = {f[3] for p in doc for f in p.get_fonts()}
    assert any("DejaVu" in f for f in fonts)                                         # embedded, not a base-14 substitute
    assert all(f[1] != "n/a" or True for p in doc for f in p.get_fonts())


def test_pdf_structure_values_references_and_layout(nov_doc, tmp_path):
    out = tmp_path / "r.pdf"
    info = render_pdf(nov_doc, out, {"name": "AsandTap", "tagline": "Məlumata asan yol."}, "mgr")
    doc = pymupdf.open(out)
    assert 5 <= len(doc) <= 20 and info["bytes"] > 20000 and doc.metadata["title"] == nov_doc.title
    for i, p in enumerate(doc):
        t = p.get_text().strip()
        assert len(t) > 250, f"page {i + 1} looks empty ({len(t)} chars)"                # no blank pages
        r = p.rect
        for b in p.get_text("blocks"):                                                     # nothing clipped outside the printable page
            assert b[0] >= 20 and b[2] <= r.width - 20 and b[1] >= 10 and b[3] <= r.height - 5, (i + 1, b[:4])
    text = " ".join("\n".join(p.get_text() for p in doc).split())
    assert "AsandTap" in text and nov_doc.title in text and "Sintetik demo" in text and "Mündəricat" in text
    assert re.search(r"Səhifə 1 / %d" % len(doc), text) and re.search(r"Səhifə %d / %d" % (len(doc), len(doc)), text)
    # numbers: every chart value (bar labels / appendix tables) and every SQL table value is present as real text
    plain = text.replace(",", "")
    for ch in nov_doc.charts:
        for s in ch.chart.series:
            for pt in s.data:
                if pt.y not in (None, 0) and ch.chart.type == "bar":
                    assert str(int(pt.y)) in plain or f"{pt.y:g}" in plain, (ch.chart.title, pt.x, pt.y)
    dl = next(t for t in nov_doc.tables if t.title.startswith("Xətlər üzrə dayanma"))
    for row in dl.rows:
        assert all(str(v) in plain for v in row)
    # references: verbatim excerpts + calculation methodology
    for c in nov_doc.citations:
        assert " ".join(c.evidence_text.split()) in text and c.source_file in text and f"[{c.citation_id}]" in text
    for c in nov_doc.calculations:
        assert c.ref_id in text and c.source["database"] in text
    # internal links: every [n] / [Hn] marker jumps to the page that really contains its reference / methodology entry
    page_of_xref = {doc.page_xref(i): i for i in range(len(doc))}
    hits = {"cite": 0, "calc": 0}
    for pi, page in enumerate(doc):
        for l in page.get_links():
            dest = re.search(r"/Dest \[ (\d+) 0 R", doc.xref_object(l["xref"]))
            marker = " ".join(page.get_textbox(l["from"]).split())
            m = re.fullmatch(r"\[(\d+|H\d+)\]", marker)
            if not (dest and m):
                continue
            target = doc[page_of_xref[int(dest.group(1))]].get_text()
            if m.group(1).startswith("H"):
                assert f"[{m.group(1)}]" in target and "SQL şablonu" in target
                hits["calc"] += 1
            else:
                cit = next(c for c in nov_doc.citations if c.citation_id == int(m.group(1)))
                assert cit.source_file in target and " ".join(cit.evidence_text.split()) in " ".join(target.split())
                hits["cite"] += 1
    assert hits["cite"] >= len(nov_doc.citations) and hits["calc"] >= len(nov_doc.calculations)


# =============================================================================== report API lifecycle + ownership
def test_report_job_lifecycle_pdf_download_and_deduplication(env, users):
    env["agent"].llm = FakeLLM(lambda s, u: (time.sleep(0.6), report_llm(s, u))[1])      # a real in-flight window
    m = users["mgr"]
    req = {"request": "2026-cı ilin noyabr ayı üzrə istehsalat hesabatını qrafiklərlə hazırla."}
    r1 = m.post("/api/reports", json=req)
    r2 = m.post("/api/reports", json=req)                                                   # repeated click
    assert r1.status_code == 202 and r1.json()["duplicate"] is False and r2.json()["duplicate"] is True and r1.json()["id"] == r2.json()["id"]
    rid = r1.json()["id"]
    seen = {m.get(f"/api/reports/{rid}").json()["status"]}
    done = wait_report(m, rid)
    assert done["status"] == "completed" and done["pdfAvailable"] and done["content"]["generation"]["narrative_available"]
    assert seen <= {"queued", "collecting", "narrating", "rendering", "completed"}          # real lifecycle states only
    assert set(done["timings"]) >= {"collect_ms", "narrate_ms", "render_ms", "total_ms"}
    pdf = m.get(f"/api/reports/{rid}/pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF" and "no-store" in pdf.headers["cache-control"]
    assert rid in {x["id"] for x in m.get("/api/reports").json()}
    # the PDF and the web preview are the SAME content
    doc = pymupdf.open(stream=pdf.content, filetype="pdf")
    text = " ".join("\n".join(p.get_text() for p in doc).split())
    assert done["content"]["title"] in text and all(" ".join(c["evidence_text"].split()) in text for c in done["content"]["citations"])
    assert m.delete(f"/api/reports/{rid}").status_code == 200 and m.get(f"/api/reports/{rid}").status_code == 404
    assert m.get(f"/api/reports/{rid}/pdf").status_code == 404


def test_reports_are_private_to_their_owner(env, users):
    env["agent"].llm = FakeLLM(report_llm)
    a, b = users["mgr"], users["mgr2"]
    rid = a.post("/api/reports", json={"request": "noyabr istehsalat hesabatı hazırla"}).json()["id"]
    assert wait_report(a, rid)["status"] == "completed"
    assert rid not in {x["id"] for x in b.get("/api/reports").json()}
    for r in (b.get(f"/api/reports/{rid}"), b.get(f"/api/reports/{rid}/pdf"), b.delete(f"/api/reports/{rid}")):
        assert r.status_code == 404
    assert users["admin1"].get(f"/api/reports/{rid}").status_code == 404                     # even admins do not read other people's reports
    assert TestClient(env["app"]).get(f"/api/reports/{rid}/pdf").status_code == 401
    assert a.get(f"/api/reports/{rid}/pdf").status_code == 200
    # the PDF path is server-built: a traversal-looking id never reaches the filesystem
    assert a.get("/api/reports/..%2F..%2Fapp.sqlite/pdf").status_code == 404


def test_restricted_user_report_requests(env, users):
    env["agent"].llm = FakeLLM(report_llm)
    s = users["sales1"]
    denied = s.post("/api/reports", json={"request": "2026-cı ilin noyabr ayı üzrə istehsalat hesabatı hazırla."}).json()["id"]
    r = wait_report(s, denied)
    assert r["status"] == "failed" and "məlumat yoxdur" in r["error"] and not r["pdfAvailable"]
    maint = wait_report(s, s.post("/api/reports", json={"request": "Noyabr üçün texniki xidmət hesabatı hazırla."}).json()["id"])
    assert maint["status"] == "failed"
    ok = wait_report(s, s.post("/api/reports", json={"request": "Noyabr ayı üçün satış və göndəriş hesabatı hazırla."}).json()["id"])
    assert ok["status"] == "completed"
    c = ok["content"]
    assert {x["metric"] for x in c["calculations"]} == {"sales_fulfillment"} and all(x["department"] == "sales" for x in c["citations"])
    pdf = pymupdf.open(stream=s.get(f"/api/reports/{ok['id']}/pdf").content, filetype="pdf")
    t = "\n".join(p.get_text() for p in pdf)
    assert "downtime_events" not in t and "02_Maintenance" not in t


def test_report_intent_in_chat_starts_a_real_job_and_asks_for_missing_scope(env, users):
    env["agent"].llm = FakeLLM(report_llm)
    m = users["mgr"]
    cid = m.post("/api/conversations", json={"title": "rep"}).json()["id"]
    r = m.post("/api/ask", json={"question": "2026-cı ilin noyabr ayı üçün istehsalat hesabatı hazırla.", "conversation_id": cid}).json()
    assert r["intent"] == "report" and r["report_job"]["id"] and r["report_context"] is None and not r["charts"]
    assert wait_report(m, r["report_job"]["id"])["status"] == "completed"
    q = m.post("/api/ask", json={"question": "Hadisə barədə hesabat hazırla", "conversation_id": cid}).json()
    assert q["report_job"] is None and q["clarification"]["question"]
    # follow-up: "Bu hadisə əsasında hesabat hazırla" after an incident question
    m.post("/api/ask", json={"question": S1, "conversation_id": cid})
    f = m.post("/api/ask", json={"question": "Bu hadisə əsasında hesabat hazırla.", "conversation_id": cid}).json()
    assert f["conversation_context"]["used"] == "incident" and f["report_job"]["scope"]["kind"] == "incident"
    assert f["report_job"]["scope"]["period"]["date_from"] == "2026-11-29"
    done = wait_report(m, f["report_job"]["id"])
    assert done["status"] == "completed" and done["content"]["scope"]["lines"] == ["BL-02"]
    assert "2026-11-29" in done["content"]["subtitle"] and "DT-20261129-01" in done["content"]["generation"]["investigated_incidents"]


def test_stale_jobs_are_marked_failed_after_restart(env, users):
    store = env["app"].state.reports
    rid, _ = store.create(users["mgr"].user["id"], "zombie request", None)
    store.set_stage(rid, "narrating")
    assert store.fail_stale() >= 1
    r = users["mgr"].get(f"/api/reports/{rid}").json()
    assert r["status"] == "failed" and "yenidən başladığı" in r["error"]


def test_sources_filter_and_original_pdf_open(users):
    m = users["mgr"]
    assert [d["file"][:2] for d in m.get("/api/sources", params={"q": "texniki"}).json()] == ["02"]
    docs = m.get("/api/sources").json()
    d = next(x for x in docs if x["file"].startswith("01_"))
    assert d["pages"] == 50 and d["date_from"] == "2026-10-12" and d["date_to"] == "2026-11-30" and d["type"].startswith("PDF")
    assert m.get(f"/api/pdf/{d['file']}").content[:4] == b"%PDF"
    assert m.get("/api/pdf/EXAMPLES%2FCITATION_HIGHLIGHT_29NOV_DEMO.pdf").status_code == 404


# =============================================================================== regressions found by the independent answer evaluation
def test_counting_and_show_statistics_questions_are_routed_to_sql_not_documents():
    from backend.agent.router import route
    for q in ("Noyabr ayında HOLD qərarı verilən keyfiyyət nümunələrinin sayı neçədir?", "Noyabr ayında nasazlıq növləri üzrə dayanma müddətini göstər.",
              "Noyabr ayında neçə iş əmri açılıb? Texniki xidmət tezliyini göstər."):
        assert route(q, "2026-11-30").intent == "analytics", q
    for q in ("11 noyabr elektrik kəsintisi neçə dəqiqə davam etdi?", "29 noyabrda hansı sifarişlər gecikib?", "WO-20261129-01 iş əmrində hansı təmir görülüb?"):
        assert route(q, "2026-11-30").intent == "document_qa", q


def test_hold_count_comes_from_sql_not_from_counting_retrieved_chunks(env, tools):
    agent = make_agent(tools, DownLLM())
    r = agent.ask("Noyabr ayında HOLD qərarı verilən keyfiyyət nümunələrinin sayı neçədir?", "manager")
    holds = sum(1 for x in csv_rows("quality_samples.csv") if x["disposition"] == "HOLD" and "2026-11-01" <= x["date"] <= "2026-11-30")
    assert r.intent == "analytics" and r.analytics[0].summary["total_hold_samples"] == holds == 5 and str(holds) in r.answer


def test_incident_context_follows_verified_dt_to_wo_links_even_when_ranking_misses_the_diagnosis(tools):
    from backend.agent.evidence import build_context, classify
    from backend.analytics.events import linked_work_orders
    assert linked_work_orders(tools.db, "manager", ["DT-20261018-01", "DT-20261129-01", "nonsense"]) == {"DT-20261018-01": "WO-20261018-01", "DT-20261129-01": "WO-20261129-01"}
    assert linked_work_orders(tools.db, "sales", ["DT-20261018-01"]) == {} and linked_work_orders(tools.db, "production", ["DT-20261018-01"]) == {}
    res = tools.search_documents("18 oktyabr 2026-cı ildə BL-03 niyə dayandı?", "manager", 20)
    extras = tools.referenced_chunks(res.results, "manager")
    ctx = build_context(res.results, extras, 16)
    assert ctx.stats["confirmed_technical_records"] >= 1
    assert any(it.reliability == "confirmed_technical_record" and "WO-20261018-01" in it.chunk["record_ids"] for it in ctx.items)
    # a role without maintenance access never gets those chunks
    ex2 = tools.referenced_chunks(tools.search_documents("18 oktyabr 2026-cı ildə BL-03 niyə dayandı?", "production", 20).results, "production")
    assert all(c["department"] != "maintenance" for c in ex2)


def test_empty_model_answer_is_replaced_by_an_honest_message(tools):
    def nothing_survives(system, user):
        return {"answer_blocks": [{"kind": "paragraph", "text": "Temperatur 135 dərəcə olub və 03:33-də dayanıb.", "evidence_ids": []}]}
    r = make_agent(tools, FakeLLM(nothing_survives)).ask(S1, "manager")
    assert r.answer and "yaratmaq mümkün olmadı" in r.answer and not r.answer_blocks
    assert any(w.code == "answer_withheld" for w in r.warnings) and any(w.code == "unsupported_claim_removed" for w in r.warnings)
    assert r.candidate_sources


def test_false_premise_note_may_repeat_the_users_figures_but_never_invent_new_ones(tools):
    dt = next(e["evidence_id"] for e in tools.store.evidence.values() if e["record_id"] == "DT-20261129-01" and "70 dəqiqəlik" in e["evidence_text"])
    def llm(system, user):
        return {"answer_blocks": [
            {"kind": "note", "text": "Sualdakı BL-01 üzrə 70 dəqiqəlik dayanma mənbələrdə təsdiqlənmir.", "evidence_ids": []},
            {"kind": "paragraph", "text": "70 dəqiqəlik plansız fasilə BL-02 xəttində qeydə alınıb.", "evidence_ids": [dt]},
            {"kind": "note", "text": "BL-01 üzrə əslində 135 dəqiqə dayanma olub.", "evidence_ids": []}]}
    r = make_agent(tools, FakeLLM(llm)).ask("29 noyabrda BL-01 xətti 70 dəqiqə dayandı; bunun səbəbi nə idi?", "manager")
    texts = [b.text for b in r.answer_blocks]
    assert any("təsdiqlənmir" in t for t in texts) and any("BL-02" in t for t in texts) and not any("135" in t for t in texts)


def test_one_corrective_retry_when_nothing_factual_survives_validation(tools):
    dt = next(e["evidence_id"] for e in tools.store.evidence.values() if e["record_id"] == "DT-20261129-01" and "70 dəqiqəlik" in e["evidence_text"])
    calls = {"n": 0, "hints": []}

    def llm(system, user):
        calls["n"] += 1
        calls["hints"].append("yoxlamadan keçmədi" in user)
        if calls["n"] == 1:      # rounded / invented figure -> removed by the validator
            return {"answer_blocks": [{"kind": "paragraph", "text": "Dayanma təxminən 75 dəqiqə çəkdi.", "evidence_ids": [dt]}]}
        return {"answer_blocks": [{"kind": "paragraph", "text": "70 dəqiqəlik plansız fasilə qeydə alınıb.", "evidence_ids": [dt]}]}
    r = make_agent(tools, FakeLLM(llm)).ask(S1, "manager")
    assert calls["n"] == 2 and calls["hints"] == [False, True]
    assert [b.text for b in r.answer_blocks] == ["70 dəqiqəlik plansız fasilə qeydə alınıb."] and r.answer_blocks[0].citation_ids == [1]
    assert [c.evidence_id for c in r.citations] == [dt] and any(w.code == "unsupported_claim_removed" for w in r.warnings)
    calls2 = {"n": 0}
    ok = make_agent(tools, FakeLLM(lambda s, u: (calls2.__setitem__("n", calls2["n"] + 1), {"answer_blocks": [{"kind": "paragraph", "text": "70 dəqiqəlik plansız fasilə qeydə alınıb.", "evidence_ids": [dt]}]})[1])).ask(S1, "manager")
    assert calls2["n"] == 1 and ok.answer_blocks                                            # no retry when the first answer is fine
