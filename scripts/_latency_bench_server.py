"""TEMPORARY audit tool (not production code): runs the REAL app on an isolated port/DB with timing wrappers.
Nothing in backend/ is modified: methods are wrapped at runtime in THIS process only.
Env: BENCH_PORT, APP_DB_PATH, REPORTS_DIR (set by scripts/latency_audit.py)."""
from __future__ import annotations

import json
import os
import resource
import threading
import time
from functools import wraps

import uvicorn

EVENTS: list[dict] = []
_L = threading.Lock()
T0 = time.perf_counter()


def rec(name: str, t_start: float, t_end: float, **extra):
    with _L:
        EVENTS.append({"name": name, "start": t_start, "end": t_end, "ms": round((t_end - t_start) * 1000, 3),
                       "thread": threading.current_thread().name, **extra})


def timed(owner, attr: str, name: str | None = None, extra=None):
    fn = getattr(owner, attr)

    @wraps(fn)
    def w(*a, **k):
        pre = extra(a, k) if extra else {}     # evaluated BEFORE the call (e.g. cache state)
        t = time.perf_counter()
        try:
            return fn(*a, **k)
        finally:
            rec(name or attr, t, time.perf_counter(), **pre)
    setattr(owner, attr, w)


def install():
    from backend.accounts import stores
    from backend.agent import answering, orchestrator, prompts as aprompts, tools
    from backend.api import app as appmod, identity
    from backend.llm import openai_compat
    from backend.reports import generator, prompts as rprompts
    from backend.retrieval import bm25, dense_index, retriever

    timed(identity, "resolve", "auth.resolve")
    timed(appmod, "resolve_followup", "conv.resolve_followup")
    timed(appmod, "update_state", "conv.update_state")
    for m in ("get", "get_state", "set_state", "append", "create"):
        timed(stores.ConversationStore, m, f"conv.store.{m}")
    timed(orchestrator, "route", "route")
    timed(orchestrator, "split_scopes", "split_scopes")
    timed(orchestrator, "parse_query", "parse_query")
    timed(orchestrator, "plan_analytics", "plan_analytics")
    timed(orchestrator, "build_context", "build_context")
    timed(tools.AgentTools, "search_documents", "retrieval.total")
    timed(tools.AgentTools, "referenced_chunks", "retrieval.referenced_chunks")
    timed(tools.AgentTools, "query_analytics", "sql.query_analytics")
    timed(tools, "run_metric", "sql.run_metric", lambda a, k: {"metric": getattr(a[2], "metric", None)})
    timed(tools.AgentTools, "data_range", "data_range")
    timed(retriever.Retriever, "_qvec", "retrieval.query_embedding", lambda a, k: {"cache_hit": a[1] in a[0]._qcache})
    timed(retriever.Retriever, "_mask", "retrieval.mask")
    timed(dense_index.DenseIndex, "scores", "retrieval.dense_scores")
    timed(bm25.BM25Index, "scores", "retrieval.bm25_scores")
    timed(retriever.Retriever, "_expand_references", "retrieval.expand_references")
    timed(retriever.Retriever, "_diversify", "retrieval.diversify")
    timed(retriever.Retriever, "_result", "retrieval.result_build")
    timed(aprompts, "render_user_prompt", "prompt.build")
    timed(rprompts, "render_report_prompt", "prompt.build_report")
    timed(answering, "parse_json_object", "llm.parse_json")
    timed(answering.Answerer, "_validate", "validate")
    timed(answering.Answerer, "generate", "answerer.generate")
    timed(generator.ReportGenerator, "generate", "report.generate")
    timed(generator.ReportGenerator, "_narrate", "report.narrate")
    timed(generator.ReportGenerator, "_incidents", "report.incidents")
    timed(generator.ReportGenerator, "_incident_context", "report.incident_context")

    # --- LLM transport: wrap the SDK call and the httpx layer (counts real HTTP requests incl. SDK retries)
    orig_init = openai_compat.OpenAICompatClient.__init__

    def init(self, *a, **k):
        orig_init(self, *a, **k)
        cli = self._client
        create = cli.chat.completions.create
        info = {"http": 0}

        def on_req(request):
            info["http"] += 1
            info.setdefault("t_send", []).append(time.perf_counter())

        def on_resp(response):
            info.setdefault("t_headers", []).append(time.perf_counter())
            info["status"] = response.status_code
            info["req_id"] = response.headers.get("x-request-id")
            info["hdr_names"] = sorted(response.headers.keys())

        cli._client.event_hooks["request"].append(on_req)
        cli._client.event_hooks["response"].append(on_resp)
        self._bench = info

        def wrapped(*aa, **kk):
            info["http"] = 0; info["t_send"] = []; info["t_headers"] = []
            t = time.perf_counter()
            err = None
            try:
                r = create(*aa, **kk)
            except Exception as e:  # noqa
                err = type(e).__name__
                raise
            finally:
                t1 = time.perf_counter()
                msgs = kk.get("messages") or []
                ev = {"http_requests": info["http"], "error": err, "status": info.get("status"), "request_id": info.get("req_id"),
                      "params": {k: v for k, v in kk.items() if k != "messages"}, "system": msgs[0]["content"] if msgs else "",
                      "user": msgs[1]["content"] if len(msgs) > 1 else "",
                      "ttfb_ms": round((info["t_headers"][-1] - info["t_send"][-1]) * 1000, 1) if info["t_headers"] and info["t_send"] else None}
                try:
                    ev["usage"] = r.usage.model_dump() if r.usage else None   # noqa: F821
                    ev["response_id"], ev["response_model"] = r.id, r.model   # noqa: F821
                    ev["finish_reason"] = r.choices[0].finish_reason if r.choices else None   # noqa: F821
                    ev["output_chars"] = len(r.choices[0].message.content or "") if r.choices else 0   # noqa: F821
                    ev["fingerprint"] = getattr(r, "system_fingerprint", None)   # noqa: F821
                except Exception:
                    pass
                rec("llm.http_call", t, t1, **ev)
            return r
        cli.chat.completions.create = wrapped
        self._bench_create = create

    openai_compat.OpenAICompatClient.__init__ = init


class Timing:
    """Pure ASGI wrapper: request start, first response byte (after FastAPI serialisation), body end."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        t = time.perf_counter()
        mark = {}

        async def snd(msg):
            if msg["type"] == "http.response.start":
                mark["first"] = time.perf_counter()
            if msg["type"] == "http.response.body" and not msg.get("more_body"):
                mark["end"] = time.perf_counter()
            await send(msg)
        try:
            await self.app(scope, receive, snd)
        finally:
            if scope["path"].startswith("/api/"):
                rec("asgi.request", t, mark.get("end", time.perf_counter()), path=scope["path"], method=scope["method"],
                    first_byte=mark.get("first"))


def main():
    os.environ.setdefault("ALLOW_DEMO_ROLE_HEADER", "false")
    install()
    from backend.api.app import create_app
    from backend.accounts.db import AppDB
    from config import get_settings
    s = get_settings()
    app = create_app(settings=s, allow_demo_header=False, app_db=AppDB(s.APP_DB_PATH))

    # time the handler body of /api/ask and /api/reports (everything between "request parsed" and "response object returned")
    for r in app.routes:
        ep = getattr(r, "endpoint", None)
        if ep is not None and ep.__name__ in ("ask", "create_report", "reports_create"):
            d = r.dependant
            orig = d.call

            def mk(orig):
                @wraps(orig)
                def w(*a, **k):
                    t = time.perf_counter()
                    try:
                        return orig(*a, **k)
                    finally:
                        rec("handler.body", t, time.perf_counter(), fn=orig.__name__)
                return w
            d.call = mk(orig)

    @app.get("/__bench/events")
    def events(clear: bool = True):
        with _L:
            out = list(EVENTS)
            if clear:
                EVENTS.clear()
        return {"now": time.perf_counter(), "events": out}

    @app.get("/__bench/rss")
    def rss():
        return {"peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6, 1), "pid": os.getpid()}

    uvicorn.run(Timing(app), host="127.0.0.1", port=int(os.environ["BENCH_PORT"]), log_level="warning")


if __name__ == "__main__":
    main()
