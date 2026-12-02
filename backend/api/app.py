"""Local FastAPI backend.  Run:  uvicorn backend.api.app:app --port 8000

Authentication: server-side sessions (HttpOnly cookie) + CSRF header; roles are resolved from the users table on every request.
The legacy X-Demo-Role bypass exists ONLY behind settings.ALLOW_DEMO_ROLE_HEADER (test-only, off by default)."""
from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from backend.accounts.db import AppDB
from backend.accounts.service import AuthError, AuthService
from backend.accounts.stores import ConversationStore, ReportStore
from backend.agent import report as report_mod
from backend.agent.context import empty_state, resolve_followup, update_state
from backend.agent.evidence import CitationValidator
from backend.agent.orchestrator import InvestigationAgent
from backend.agent.schemas import AskRequest, AskResponse, DATASET_NOTICE
from backend.analytics import policy
from backend.analytics.metrics import METRICS, MetricRequest, validate_request
from backend.analytics.planner import AnalyticsPlan, plan_analytics, resolve_period
from backend.api import identity
from backend.reports.jobs import ReportJobs
from backend.retrieval.retriever import AccessError
from config import Settings, get_settings

logger = logging.getLogger(__name__)
NO_SHARED_CACHE = {"Cache-Control": "private, no-store", "Vary": "X-Demo-Role, Cookie"}
PUBLIC_PATHS = {"/api/health", "/api/branding"}
LOOPBACK = {"127.0.0.1", "::1", "localhost"}
DEMO_ACCOUNTS = [("admin", "Administrator"), ("manager", "Menecer"), ("production", "İstehsalat əməkdaşı"), ("sales", "Satış əməkdaşı")]
DOC_TITLES = {
    "01_Production_Shift_and_Downtime.pdf": "İstehsal jurnalı", "02_Maintenance_Repair_And_PM_Orders.pdf": "Texniki xidmət aktları",
    "03_Quality_Lab_And_Disposition.pdf": "Keyfiyyət laboratoriyası", "04_Operator_Shift_Handover.pdf": "Operator növbə jurnalı",
    "05_Warehouse_Stock_And_Reservations.pdf": "Anbar qalıqları", "06_Sales_Dispatch_And_Orders.pdf": "Satış və göndəriş",
    "07_HSE_Permits_And_Safety.pdf": "Təhlükəsizlik icazələri", "08_Management_Daily_Decision_Briefs.pdf": "Rəhbərlik qərar xülasəsi"}


class DemoLoginBody(BaseModel):
    username: str | None = Field(None, max_length=40)
    role: str | None = Field(None, max_length=40)       # legacy alias of `username` (demo usernames equal their roles)


class LoginBody(BaseModel):
    login: str = Field(..., max_length=200)
    password: str = Field(..., max_length=500)


class AnalyticsRequestBody(BaseModel):
    role: str | None = None
    question: str | None = Field(default=None, max_length=1500)
    metric: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    lines: list[str] = Field(default_factory=list)


class ReportBody(BaseModel):
    role: str | None = None
    question: str | None = Field(default=None, max_length=1500)
    request: str | None = Field(default=None, max_length=1500)
    conversation_id: str | None = None


class ConvBody(BaseModel):
    title: str = Field(default="Yeni söhbət", max_length=120)


class NewUser(BaseModel):
    username: str
    role: str
    email: str | None = None
    display_name: str = ""
    password: str | None = None


class UserPatch(BaseModel):
    role: str | None = None
    active: bool | None = None
    display_name: str | None = None


def create_app(agent: InvestigationAgent | None = None, settings: Settings | None = None, *, allow_demo_header: bool | None = None,
               app_db: AppDB | None = None) -> FastAPI:
    settings = settings or get_settings()
    demo_ok = settings.ALLOW_DEMO_ROLE_HEADER if allow_demo_header is None else allow_demo_header
    db = app_db or AppDB(settings.APP_DB_PATH)
    auth = AuthService(db, ttl_hours=settings.SESSION_TTL_HOURS, idle_minutes=settings.SESSION_IDLE_MINUTES, max_failures=settings.LOGIN_MAX_FAILURES,
                       lockout_minutes=settings.LOGIN_LOCKOUT_MINUTES, min_password=settings.MIN_PASSWORD_LENGTH)
    convs = ConversationStore(db)
    rstore = ReportStore(db, settings.REPORTS_DIR)
    origins = {o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()}
    state: dict = {"agent": agent}
    lock = threading.Lock()
    jobs_holder: dict = {}

    def ag() -> InvestigationAgent:
        a = state["agent"]
        if a is None:
            raise HTTPException(503, detail={"code": "starting", "message": "Xidmət hələ hazır deyil"})
        return a

    def jobs() -> ReportJobs:
        if "j" not in jobs_holder:
            jobs_holder["j"] = ReportJobs(rstore, ag, settings, lambda: {"name": settings.APP_NAME, "tagline": settings.APP_TAGLINE})
        return jobs_holder["j"]

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if state["agent"] is None:
            from backend.agent.factory import build_agent
            state["agent"] = build_agent(settings)
        jobs()
        yield

    app = FastAPI(title=f"{settings.APP_NAME} API", description=settings.APP_DESCRIPTION, version="0.6.0", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=sorted(origins), allow_methods=["GET", "POST", "PATCH", "DELETE"], allow_headers=["*"], allow_credentials=True)
    app.state.auth, app.state.convs, app.state.reports, app.state.db = auth, convs, rstore, db

    @app.middleware("http")
    async def no_shared_cache(request: Request, call_next):
        resp = await call_next(request)
        if request.url.path.startswith("/api/") and request.url.path not in PUBLIC_PATHS:
            resp.headers.update(NO_SHARED_CACHE)      # no browser/proxy may cache protected API responses (PDFs, evidence, reports…)
        return resp

    def roles() -> list[str]:
        return sorted(policy.KNOWN_ROLES)

    def who(request: Request, body_role: str | None = None, *, csrf: bool = True, required: bool = True):
        return identity.resolve(request, auth, roles(), allow_demo=demo_ok, allowed_origins=origins, body_role=body_role, enforce_csrf=csrf, required=required)

    def session_user(request: Request):
        p = who(request)
        if p.via != "session":
            raise HTTPException(401, detail={"code": "unauthenticated", "message": "Daxil olmaq lazımdır"})
        return p

    def admin_only(request: Request):
        p = session_user(request)
        if p.role != "admin":
            raise HTTPException(403, detail={"code": "forbidden", "message": "Bu əməliyyat yalnız administrator üçündür"})
        return p

    @app.exception_handler(AccessError)
    async def _access(_: Request, __: AccessError):
        return JSONResponse(status_code=403, content={"detail": {"code": "forbidden", "message": "Naməlum və ya icazəsiz rol"}})

    @app.exception_handler(AuthError)
    async def _autherr(_: Request, e: AuthError):
        return JSONResponse(status_code=e.status, content={"detail": {"code": e.code, "message": str(e)}})

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception):
        logger.exception("unhandled error")
        return JSONResponse(status_code=500, content={"detail": {"code": "internal_error", "message": "Daxili xəta"}})

    # ------------------------------------------------------------------ public status
    @app.get("/api/health")
    def health(request: Request):
        a = state["agent"]
        p = who(request, required=False)
        info = {"status": "ok" if a else "starting", "app_name": settings.APP_NAME, "tagline": settings.APP_TAGLINE, "dataset_notice": DATASET_NOTICE,
                "auth": "session" if not demo_ok else "TEST-ONLY demo header enabled", "authenticated": bool(p), "llm": None}
        if a:
            info["llm"] = {"configured": bool(a.llm)}
            if p:   # internals only for signed-in users
                info["llm"] = ({"provider": a.llm.provider, "model": a.llm.model, "configured": True} if a.llm else {"configured": False, "reason": a.llm_init_error})
                info["analytics_db"] = bool(a.tools.db)
                info["retrieval"] = {"chunks": a.tools.retriever.n, "roles": a.tools.known_roles(), "embedding_model": a.tools.retriever.dense.manifest["embedding_model"]}
                info["reference_date"], info["timezone"] = a.ref_date, settings.TIMEZONE
        return info

    @app.get("/api/branding")
    def branding():
        return {"app_name": settings.APP_NAME, "tagline": settings.APP_TAGLINE, "description": settings.APP_DESCRIPTION}

    # ------------------------------------------------------------------ auth
    def _me(p: identity.Principal) -> dict:
        return {"user": {"id": p.user_id, "username": p.username, "display_name": p.display_name, "role": p.role},
                "csrf_token": p.session.csrf_token if p.session else None}

    @app.post("/api/auth/login")
    def login(body: LoginBody, request: Request, response: Response):
        origin = request.headers.get("origin")
        if origin and origin not in origins and origin != f"{request.url.scheme}://{request.headers.get('host', '')}":
            raise HTTPException(403, detail={"code": "bad_origin", "message": "Sorğunun mənşəyi icazəli deyil"})
        user = auth.authenticate(body.login, body.password)
        token, sess = auth.create_session(user)
        response.set_cookie(identity.COOKIE, token, max_age=int(settings.SESSION_TTL_HOURS * 3600), httponly=True, samesite="lax",
                            secure=settings.COOKIE_SECURE, path="/")
        return {"user": {"id": user.id, "username": user.username, "display_name": user.display_name, "role": user.role}, "csrf_token": sess.csrf_token}

    # ---- LOCAL hackathon demo entry (explicit opt-in). No password is involved and none is exposed: the backend itself creates a normal
    # server-side session for one of the predefined demo accounts. Loopback clients only; disabled unless DEMO_LOGIN_ENABLED=true.
    def _demo_accounts() -> list[dict]:
        if not settings.DEMO_LOGIN_ENABLED:
            return []
        have = {u.username: u for u in auth.list_users() if u.active}
        return [{"role": r, "label": lbl} for r, lbl in DEMO_ACCOUNTS if r in have and have[r].role == r]

    @app.get("/api/auth/demo")
    def demo_accounts():
        acc = _demo_accounts()
        return {"enabled": bool(acc), "accounts": acc}

    @app.post("/api/auth/demo-login")
    def demo_login(body: DemoLoginBody, request: Request, response: Response):
        if not settings.DEMO_LOGIN_ENABLED:
            raise HTTPException(404, detail={"code": "not_found", "message": "Tapılmadı"})
        host = request.client.host if request.client else ""
        if host not in LOOPBACK:
            raise HTTPException(403, detail={"code": "demo_local_only", "message": "Demo giriş yalnız lokal maşından mümkündür"})
        origin = request.headers.get("origin")
        if origin and origin not in origins and origin != f"{request.url.scheme}://{request.headers.get('host', '')}":
            raise HTTPException(403, detail={"code": "bad_origin", "message": "Sorğunun mənşəyi icazəli deyil"})
        name = (body.username or body.role or "").strip().lower()
        if not name or name not in {a["role"] for a in _demo_accounts()}:
            raise HTTPException(404, detail={"code": "demo_unknown_user", "message": "Belə demo istifadəçi yoxdur. Yalnız admin, manager, production və sales mövcuddur."})
        user = next(u for u in auth.list_users() if u.username == name)
        token, sess = auth.create_session(user)
        response.set_cookie(identity.COOKIE, token, max_age=int(settings.SESSION_TTL_HOURS * 3600), httponly=True, samesite="lax",
                            secure=settings.COOKIE_SECURE, path="/")
        return {"user": {"id": user.id, "username": user.username, "display_name": user.display_name, "role": user.role}, "csrf_token": sess.csrf_token}

    @app.get("/api/auth/me")
    def me(request: Request):
        return _me(who(request))

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response):
        who(request)
        auth.logout(request.cookies.get(identity.COOKIE))
        response.delete_cookie(identity.COOKIE, path="/")
        return {"ok": True}

    # ------------------------------------------------------------------ conversations (owned by the authenticated user)
    @app.get("/api/conversations")
    def list_conversations(request: Request):
        return convs.list(session_user(request).user_id)

    @app.post("/api/conversations")
    def create_conversation(body: ConvBody, request: Request):
        return convs.create(session_user(request).user_id, body.title)

    @app.get("/api/conversations/{cid}")
    def get_conversation(cid: str, request: Request):
        c = convs.get(session_user(request).user_id, cid)
        if not c:
            raise HTTPException(404, detail={"code": "not_found", "message": "Söhbət tapılmadı"})
        return c

    @app.patch("/api/conversations/{cid}")
    def rename_conversation(cid: str, body: ConvBody, request: Request):
        if not convs.rename(session_user(request).user_id, cid, body.title):
            raise HTTPException(404, detail={"code": "not_found", "message": "Söhbət tapılmadı"})
        return {"ok": True}

    @app.delete("/api/conversations/{cid}")
    def delete_conversation(cid: str, request: Request):
        if not convs.delete(session_user(request).user_id, cid):
            raise HTTPException(404, detail={"code": "not_found", "message": "Söhbət tapılmadı"})
        return {"ok": True}

    # ------------------------------------------------------------------ ask
    @app.post("/api/ask", response_model=AskResponse)
    def ask(body: AskRequest, request: Request):
        a = ag()
        p = who(request, body.role)
        uid = p.user_id if p.via == "session" else None
        cid = body.conversation_id
        if uid is not None:
            if cid and not convs.get(uid, cid):
                raise HTTPException(404, detail={"code": "not_found", "message": "Söhbət tapılmadı"})
            if not cid:
                cid = convs.create(uid, (body.question.strip()[:57] + "…") if len(body.question.strip()) > 60 else (body.question.strip() or "Yeni söhbət"))["id"]
        st = convs.get_state(uid, cid) if uid is not None and cid else None
        effective, info = resolve_followup(body.question, st, a.ref_date) if st is not None else (body.question, {"followup": False})
        import time as _t
        t0 = _t.perf_counter()
        with lock:
            resp = a.ask(effective, p.role, body.debug)
        resp.question = body.question
        if info.get("followup"):
            resp.conversation_context = {"followup": True, "used": info["used"], "entities": info.get("entities")}
        resp.execution_metadata["conversation_context"] = resp.conversation_context
        if uid is not None and resp.intent == "report":
            _start_report(resp, effective, p, cid)
        if uid is not None and cid:
            um = convs.append(uid, cid, kind="user", text=body.question)
            elapsed = (_t.perf_counter() - t0) * 1000
            am = convs.append(uid, cid, kind="assistant", text=resp.answer or "", response=resp.model_dump(mode="json"), elapsed_ms=elapsed, question=body.question)
            convs.set_state(uid, cid, update_state(st, effective, resp.model_dump(mode="json"), a.ref_date))
            resp.conversation_id, resp.user_message_id, resp.assistant_message_id = cid, um["id"], am["id"]
            resp.execution_metadata["timings_ms"]["total_with_context"] = round(elapsed, 1)
        return resp

    def _start_report(resp: AskResponse, effective: str, p: identity.Principal, cid: str | None) -> None:
        """Report intent for a signed-in user: plan synchronously (cheap), then run a real background job."""
        j = jobs()
        spec = j.plan(effective)
        resp.report_context, resp.analytics, resp.charts, resp.metrics, resp.citations, resp.calculations = None, [], [], [], [], []
        resp.answer_format = "report_plan"
        if spec.clarification:
            resp.answer, resp.clarification = spec.clarification, {"question": spec.clarification, "message": spec.clarification}
            return
        user = type("U", (), {"id": p.user_id, "role": p.role, "display_name": p.display_name, "username": p.username})()
        rid, dup = j.submit(user, effective, spec, cid)
        resp.report_job = {"id": rid, "status": rstore.get(p.user_id, rid, False)["status"], "title": spec.title, "duplicate": dup,
                           "scope": spec.as_scope()}
        resp.answer = (f"**{spec.title}** hazırlanır. Hesabat statistikaları SQL ilə, hadisə sübutları isə sənədlər üzrə toplanır; "
                       "hazır olduqda bu söhbətdə və “Hesabatlar” bölməsində görünəcək, PDF kimi yüklənə biləcək." if not dup else
                       f"Eyni sorğu üzrə hesabat artıq hazırlanır: **{spec.title}**.")
        resp.warnings = [w for w in resp.warnings if w.code != "pdf_not_implemented"]

    # ------------------------------------------------------------------ reports
    @app.post("/api/reports")
    def create_report(body: ReportBody, request: Request, response: Response):
        p = session_user(request)
        text = (body.request or body.question or "").strip()
        if not text:
            raise HTTPException(422, detail={"code": "empty_request", "message": "Hesabat sorğusu boşdur"})
        if body.conversation_id and not convs.get(p.user_id, body.conversation_id):
            raise HTTPException(404, detail={"code": "not_found", "message": "Söhbət tapılmadı"})
        spec = jobs().plan(text)
        if spec.clarification:
            return {"needs_clarification": True, "question": spec.clarification}
        user = type("U", (), {"id": p.user_id, "role": p.role, "display_name": p.display_name, "username": p.username})()
        rid, dup = jobs().submit(user, text, spec, body.conversation_id)
        response.status_code = 200 if dup else 202
        return {"id": rid, "status": rstore.get(p.user_id, rid, False)["status"], "duplicate": dup, "title": spec.title}

    @app.get("/api/reports")
    def list_reports(request: Request):
        return rstore.list(session_user(request).user_id)

    @app.get("/api/reports/{rid}")
    def get_report(rid: str, request: Request):
        r = rstore.get(session_user(request).user_id, rid)
        if not r:
            raise HTTPException(404, detail={"code": "not_found", "message": "Hesabat tapılmadı"})
        return r

    @app.get("/api/reports/{rid}/pdf")
    def report_pdf(rid: str, request: Request):
        p = session_user(request)
        path = rstore.pdf_path(p.user_id, rid)
        if not path:
            raise HTTPException(404, detail={"code": "not_found", "message": "Hesabat PDF-i tapılmadı"})
        return FileResponse(path, media_type="application/pdf", filename=f"asandtap-hesabat-{rid}.pdf", headers=NO_SHARED_CACHE)

    @app.delete("/api/reports/{rid}")
    def delete_report(rid: str, request: Request):
        if not rstore.delete(session_user(request).user_id, rid):
            raise HTTPException(404, detail={"code": "not_found", "message": "Hesabat tapılmadı və ya hələ hazırlanır"})
        return {"ok": True}

    # ------------------------------------------------------------------ authorised source library
    @app.get("/api/sources")
    def sources(request: Request, q: str | None = None):
        p = who(request)
        a = ag()
        info: dict[str, dict] = {}
        for c in a.tools.store.chunks:
            if p.role not in c["access_roles"]:
                continue
            d = info.setdefault(c["source_file"], {"file": c["source_file"], "title": DOC_TITLES.get(c["source_file"], c["source_file"]),
                                                   "department": c["department"], "pages": 0, "date_from": c["date"], "date_to": c["date"], "chunks": 0})
            d["pages"] = max(d["pages"], c["page_number"])
            d["date_from"], d["date_to"] = min(d["date_from"], c["date"]), max(d["date_to"], c["date"])
            d["chunks"] += 1
        out = sorted(info.values(), key=lambda x: x["file"])
        if q:
            ql = q.lower()
            out = [d for d in out if ql in d["title"].lower() or ql in d["file"].lower() or ql in d["department"].lower()]
        return [{**d, "type": "PDF (orijinal)"} for d in out]

    # ------------------------------------------------------------------ analytics / report-context (compat) / evidence / pdf
    @app.get("/api/analytics/metrics")
    def list_metrics(request: Request):
        who(request)
        return [{"id": m.id, "title": m.title, "definition": m.definition, "columns": sorted(f"{t}.{c}" for t, c in m.columns)} for m in METRICS.values()]

    @app.post("/api/analytics")
    def analytics(body: AnalyticsRequestBody, request: Request):
        a = ag()
        p = who(request, body.role)
        t = a.tools
        if body.metric:
            try:
                d1, d2, defaulted, label, notes = (body.date_from, body.date_to, False, f"{body.date_from} – {body.date_to}", []) \
                    if body.date_from and body.date_to else resolve_period(body.question or "", a.ref_date, t.data_range())
                reqs = [MetricRequest(body.metric, d1, d2, body.lines, defaulted if not (body.date_from and body.date_to) else False, label, notes)]
                for r in reqs:
                    validate_request(r)
                plan = AnalyticsPlan(reqs, reqs[0].period_defaulted, notes)
            except ValueError as e:
                raise HTTPException(422, detail={"code": "invalid_analytics_request", "message": str(e)})
        elif body.question:
            plan = plan_analytics(body.question, a.ref_date, t.data_range())
            if plan is None:
                raise HTTPException(422, detail={"code": "unsupported_analytics_question", "message": "Dəstəklənən hesablama tapılmadı"})
        else:
            raise HTTPException(422, detail={"code": "metric_or_question_required", "message": "metric və ya question verin"})
        with lock:
            results, problems = t.query_analytics(p.role, plan)
        status = 200 if results else (403 if any(x["code"] == "analytics_access_denied" for x in problems) else 422)
        return JSONResponse(status_code=status, content={"results": [r.model_dump() for r in results], "warnings": problems,
                                                         "charts": [r.chart.model_dump() for r in results if r.chart], "dataset_notice": DATASET_NOTICE})

    @app.post("/api/report-context")
    def report_context(body: ReportBody, request: Request):
        a = ag()
        p = who(request, body.role)
        with lock:
            return report_mod.prepare_report_context(a.tools, body.question or body.request or "", p.role, a.ref_date, settings.TIMEZONE)

    @app.get("/api/evidence/{evidence_id}")
    def evidence(evidence_id: str, request: Request):
        a = ag()
        p = who(request)
        v = CitationValidator(a.tools.store, p.role)
        ok, _ = v.check(evidence_id)
        if not ok:
            raise HTTPException(404, detail={"code": "not_found", "message": "Sübut tapılmadı"})
        return v.citation(evidence_id, 1)

    @app.get("/api/pdf/{source_file}")
    def pdf(source_file: str, request: Request):
        a = ag()
        p = who(request)
        chunks = [c for c in a.tools.store.chunks if c["source_file"] == source_file]
        if not chunks or p.role not in chunks[0]["access_roles"]:
            raise HTTPException(404, detail={"code": "not_found", "message": "Sənəd tapılmadı"})
        path = settings.DATASET_DIR / Path(source_file).name
        if not path.is_file():
            raise HTTPException(404, detail={"code": "not_found", "message": "Sənəd tapılmadı"})
        return FileResponse(path, media_type="application/pdf", filename=path.name, headers=NO_SHARED_CACHE)

    # ------------------------------------------------------------------ admin
    def _udict(u) -> dict:
        return {"id": u.id, "username": u.username, "email": u.email, "display_name": u.display_name, "role": u.role, "active": u.active}

    @app.get("/api/admin/users")
    def admin_users(request: Request):
        admin_only(request)
        return [_udict(u) for u in auth.list_users()]

    @app.post("/api/admin/users")
    def admin_create(body: NewUser, request: Request):
        admin_only(request)
        pw = body.password or auth.generate_password()
        u = auth.create_user(body.username, body.role, pw, body.email, body.display_name)
        return {"user": _udict(u), "generated_password": pw if not body.password else None}

    @app.patch("/api/admin/users/{uid}")
    def admin_patch(uid: int, body: UserPatch, request: Request):
        p = admin_only(request)
        if uid == p.user_id and (body.active is False or (body.role and body.role != "admin")):
            raise AuthError("self_lockout", "Öz hesabınızı deaktiv edə və ya rolunuzu aşağı sala bilməzsiniz", 409)
        return _udict(auth.update_user(uid, role=body.role, active=body.active, display_name=body.display_name))

    @app.post("/api/admin/users/{uid}/reset-password")
    def admin_reset(uid: int, request: Request):
        admin_only(request)
        pw = auth.generate_password()
        auth.set_password(uid, pw)   # also revokes all of the user's sessions
        return {"generated_password": pw, "note": "Parol yalnız bir dəfə göstərilir; istifadəçinin bütün sessiyaları bağlandı."}

    @app.get("/api/admin/access")
    def admin_access(request: Request):
        admin_only(request)
        a = ag()
        docs: dict[str, dict] = {}
        for c in a.tools.store.chunks:
            docs.setdefault(c["source_file"], {"file": c["source_file"], "title": DOC_TITLES.get(c["source_file"], c["source_file"]), "department": c["department"],
                                               "roles": sorted(c["access_roles"])})
        return {"roles": sorted(policy.KNOWN_ROLES), "departments": {d: sorted(r) for d, r in policy.DEPT_ROLES.items()},
                "tables": {t: {"department": d, "roles": sorted(policy.DEPT_ROLES[d])} for t, d in policy.TABLE_DEPT.items()},
                "documents": sorted(docs.values(), key=lambda x: x["file"])}

    return app


app = create_app()
