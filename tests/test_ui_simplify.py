"""UI-simplification step: local hackathon demo entry (explicit opt-in, loopback only, no passwords) + concise-answer switch."""
import json

import pytest
from fastapi.testclient import TestClient

from backend.accounts.db import AppDB
from backend.api.app import create_app
from backend.llm.fake import FakeLLM
from config import get_settings
from tests.conftest import make_agent
from tests.test_stage4 import good_incident_llm

PW = "Str0ngPassw0rd"
S = get_settings()
DEMO = [("admin", "admin"), ("manager", "manager"), ("production", "production"), ("sales", "sales")]


def build(tools, tmp_path, demo: bool, llm=None):
    settings = S.model_copy(update={"REPORTS_DIR": tmp_path / "reports", "DEMO_LOGIN_ENABLED": demo})
    app = create_app(make_agent(tools, FakeLLM(llm or good_incident_llm)), settings, app_db=AppDB(tmp_path / "app.sqlite"))
    for u, r in DEMO:
        app.state.auth.create_user(u, r, PW, f"{u}@x.az", u.upper())
    app.state.auth.create_user("someone", "manager", PW, "s@x.az", "S")
    return app


def client(app, host="127.0.0.1"):
    return TestClient(app, base_url="http://127.0.0.1:8000", client=(host, 50123))


def test_demo_login_disabled_by_default(tools, tmp_path):
    app = build(tools, tmp_path, demo=False)
    c = client(app)
    assert c.get("/api/auth/demo").json() == {"enabled": False, "accounts": []}
    r = c.post("/api/auth/demo-login", json={"role": "admin"})
    assert r.status_code == 404
    assert c.get("/api/auth/me").status_code == 401           # no session was created


def test_demo_login_enabled_creates_a_real_backend_session(tools, tmp_path):
    app = build(tools, tmp_path, demo=True)
    c = client(app)
    info = c.get("/api/auth/demo").json()
    assert info["enabled"] and [a["role"] for a in info["accounts"]] == ["admin", "manager", "production", "sales"]
    assert [a["label"] for a in info["accounts"]] == ["Administrator", "Menecer", "İstehsalat əməkdaşı", "Satış əməkdaşı"]
    assert PW not in json.dumps(info) and "password" not in json.dumps(info).lower()
    r = c.post("/api/auth/demo-login", json={"role": "sales"})
    assert r.status_code == 200 and r.json()["user"]["role"] == "sales" and r.json()["csrf_token"]
    me = c.get("/api/auth/me").json()
    assert me["user"]["username"] == "sales" and me["user"]["role"] == "sales"
    assert "httponly" in r.headers["set-cookie"].lower()
    # a normal server-side session: role restrictions still apply (sales cannot use the admin API)
    assert c.get("/api/admin/users").status_code == 403
    # ... and the admin demo account gets the admin API
    a = client(app); a.post("/api/auth/demo-login", json={"role": "admin"})
    assert a.get("/api/admin/users", headers={"X-CSRF-Token": "x"}).status_code == 200


def test_demo_login_is_loopback_only_and_limited_to_the_four_accounts(tools, tmp_path):
    app = build(tools, tmp_path, demo=True)
    assert client(app, host="192.168.1.20").post("/api/auth/demo-login", json={"role": "admin"}).status_code == 403
    c = client(app)
    assert c.post("/api/auth/demo-login", json={"role": "someone"}).status_code == 404      # not one of the predefined demo accounts
    assert c.post("/api/auth/demo-login", json={"role": "maintenance"}).status_code == 404
    assert c.get("/api/auth/me").status_code == 401


def test_demo_login_respects_deactivation_and_role_tampering(tools, tmp_path):
    app = build(tools, tmp_path, demo=True)
    auth = app.state.auth
    uid = next(u.id for u in auth.list_users() if u.username == "production")
    auth.update_user(uid, active=False)
    c = client(app)
    assert "production" not in [a["role"] for a in c.get("/api/auth/demo").json()["accounts"]]
    assert c.post("/api/auth/demo-login", json={"role": "production"}).status_code == 404
    sid = next(u.id for u in auth.list_users() if u.username == "sales")
    auth.update_user(sid, role="admin")                       # username 'sales' no longer has the sales role -> not offered
    assert "sales" not in [a["role"] for a in c.get("/api/auth/demo").json()["accounts"]]


def test_demo_login_rejects_foreign_origin(tools, tmp_path):
    app = build(tools, tmp_path, demo=True)
    r = client(app).post("/api/auth/demo-login", json={"role": "manager"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403


def test_normal_login_and_demo_header_bypass_remain_closed(tools, tmp_path):
    app = build(tools, tmp_path, demo=True)
    c = client(app)
    assert c.post("/api/auth/login", json={"login": "manager", "password": "wrong"}).status_code == 401
    r = c.post("/api/ask", json={"question": "salam"}, headers={"X-Demo-Role": "admin"})
    assert r.status_code == 401                                 # the old header bypass is still disabled


def test_default_answer_is_concise_unless_the_user_asks_for_detail(tools, tmp_path):
    seen = []
    def llm(system, user):
        seen.append(user)
        return good_incident_llm(system, user)
    app = build(tools, tmp_path, demo=False, llm=llm)
    c = client(app)
    c.post("/api/auth/login", json={"login": "manager", "password": PW})
    csrf = c.get("/api/auth/me").json()["csrf_token"]
    q = "29 noyabr 2026-cı ildə BL-02 niyə dayandı?"
    r = c.post("/api/ask", json={"question": q}, headers={"X-CSRF-Token": csrf, "Origin": "http://127.0.0.1:5173"}).json()
    assert "execution_metadata" in r, r
    assert r["execution_metadata"]["answer_detail"] == "concise" and '"answer_detail": "concise"' in seen[-1]
    r2 = c.post("/api/ask", json={"question": q + " Ətraflı izah et, xronologiya ilə."}, headers={"X-CSRF-Token": csrf, "Origin": "http://127.0.0.1:5173"}).json()
    assert r2["execution_metadata"]["answer_detail"] == "detailed" and '"answer_detail": "detailed"' in seen[-1]
    # validation of the model output is unchanged: every returned citation is still resolvable and authorised
    assert all(cit["evidence_id"] for cit in r["citations"])


def test_system_prompt_requires_short_answers_by_default():
    from backend.agent.prompts import SYSTEM_PROMPT
    assert "2–3 cümlə" in SYSTEM_PROMPT and 'answer_detail="concise"' in SYSTEM_PROMPT and 'answer_detail="detailed"' in SYSTEM_PROMPT


def test_answer_is_built_from_validated_incident_items_when_the_model_leaves_answer_blocks_empty(tools, tmp_path):
    def llm(system, user):
        out = good_incident_llm(system, user)
        out.pop("answer"); out["answer_blocks"] = []
        return out
    app = build(tools, tmp_path, demo=False, llm=llm)
    c = client(app)
    c.post("/api/auth/login", json={"login": "manager", "password": PW})
    csrf = c.get("/api/auth/me").json()["csrf_token"]
    r = c.post("/api/ask", json={"question": "29 noyabr 2026-cı ildə BL-02 niyə dayandı? Ətraflı izah et."}, headers={"X-CSRF-Token": csrf, "Origin": "http://127.0.0.1:5173"}).json()
    assert r["answer"] and r["answer_blocks"], r["warnings"]
    assert all(b["citation_ids"] for b in r["answer_blocks"])                       # every sentence keeps its validated citation
    valid = {c["citation_id"] for c in r["citations"]}
    assert all(set(b["citation_ids"]) <= valid for b in r["answer_blocks"])
    assert not any(w["code"] == "answer_withheld" for w in r["warnings"])


def test_demo_login_by_username_case_insensitive_and_clear_error(tools, tmp_path):
    app = build(tools, tmp_path, demo=True)
    c = client(app)
    for name in ("admin", "manager", "production", "sales"):
        r = client(app).post("/api/auth/demo-login", json={"username": f" {name.upper()} "})
        assert r.status_code == 200 and r.json()["user"]["username"] == name
    r = c.post("/api/auth/demo-login", json={"username": "root"})
    assert r.status_code == 404 and r.json()["detail"]["code"] == "demo_unknown_user"
    assert c.post("/api/auth/demo-login", json={}).status_code == 404
    assert "password" not in str(client(app).post("/api/auth/demo-login", json={"username": "sales"}).json()).lower()
