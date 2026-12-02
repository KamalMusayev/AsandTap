# AsandTap — AI Knowledge Assistant

Azərbaycan dilli, mənbəyə əsaslanan (evidence-grounded) istehsalat bilik köməkçisi. Sənədlərdən cavab çıxarır, hər faktı orijinal PDF səhifəsi və sarı vurğulanmış cümlə ilə göstərir.
Brend adı (`APP_NAME`, `APP_TAGLINE`, `APP_DESCRIPTION`) yalnız `.env` / [config/settings.py](config/settings.py) üzərindən idarə olunur.

## Architecture

```
PDF (read-only) ──PyMuPDF──▶ ExtractedElement (text/table/image + bbox + page + metadata)
source_spans.jsonl ─────────▶ verified citation anchors (file, page, evidence_text, highlight_rects)
            Stage 2: chunking ─▶ Stage 3: BGE-M3 + hybrid search ─▶ Stage 4: Grok ─▶ Stage 5: React/PDF.js
```

| Layer | Choice |
|---|---|
| Backend | Python 3.11 + FastAPI (Stage 4) |
| Parsing | PyMuPDF (native text, coordinates); Docling only for hard layouts (Stage 2, if needed); OCR / image descriptions off by default |
| Embeddings | BAAI/bge-m3 (Stage 3, not installed yet) |
| LLM | xAI Grok (model name configurable) |
| Frontend | React + TS + Tailwind, PDF.js (Stage 5) |

## Stages
1. **Foundation + parser PoC** (done) 2. **Full parsing & chunking** (done) 3. **BGE-M3 + hybrid retrieval** (done) 4. **Investigation agent, SQL analytics, API** (done) 5. **Frontend, inline citations, PDF evidence viewer** (done) 6. **Reports + PDF, real authentication, conversation memory, source library, admin** (done) 3. Embeddings & hybrid retrieval 4. Grok + grounded answers 5. Frontend & interactive citations 6. Access control, analytics, demo.

## Layout
```
backend/schemas.py            ExtractedElement / PageContent / Provenance schema
backend/ingestion/            Stage 2: page_parser, table_text, chunking, pipeline, validate
data/processed/{full,quickstart}/  persisted ingestion outputs (jsonl + manifest + report)
backend/parsing/              dataset discovery, PyMuPDF parser, citation verification
config/settings.py            all env-based settings
scripts/                      inspect_dataset, parse_smoke_test, verify_citations
tests/                        pytest suite   reports/  generated diagnostics   data/processed/  future artifacts
frontend/                     (Stage 5)
```

## Setup (macOS)
Python 3.11 is used (3.12 isn't installed; 3.14 is avoided because Docling/torch wheels lag). The system Python is untouched.
The older `.venv` (Python 3.14, only openai + python-dotenv for `test.py`) is left as is.

```bash
cd hackaton_rag1
/opt/homebrew/bin/python3.11 -m venv .venv311
source .venv311/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
cp .env.example .env      # only if you have no .env yet; never commit .env
```

Set the dataset path in `.env` (relative to project root or absolute): `DATASET_DIR=Factory_A_Industrial_RAG_V3`.

## Run (from project root, venv active)
```bash
python -m scripts.inspect_dataset --json reports/dataset_inspection.json   # ~50 s (table detection on 400 pages)
python -m scripts.parse_smoke_test                                          # parses pp. 1 and 49 of several PDFs
python -m scripts.verify_citations --all                                    # all 2348 spans (or --n 200 for a sample)
python -m pytest -v                                                         # automated tests
```

The dataset is read-only; nothing in it is modified. Demo PDF (`EXAMPLES/`) and `QUICK_START_3_DAY_SUBSET/` are never counted as primary documents.

## Stage 2 — ingestion & chunking (venv active, project root)
```bash
python -m scripts.ingest --subset            # quick-start (24 pages, ~5 s)  -> data/processed/quickstart
python -m scripts.ingest                     # all 400 pages (~70 s)         -> data/processed/full
python -m scripts.ingest --rebuild           # force; default skips when PDFs/params are unchanged
python -m scripts.validate_ingestion         # 21 integrity checks incl. table cells vs. the CSVs (--subset too)
python -m scripts.inspect_chunks --stats
python -m scripts.inspect_chunks --date 2026-11-29 --contains BL-02 --type prose
python -m pytest -v                          # all tests (Stage 1-3)
```
Outputs: `parsed_pages`, `parsed_elements`, `retrieval_chunks`, `evidence_index` (`.jsonl`), `ingestion_manifest.json` (sha256 of inputs/outputs), `ingestion_report.json`.
Chunk `provenance` is `verbatim_text` (prose, quotable) or `reconstructed_text` (table-row / KPI sentences derived from cells; never quote as verbatim).
`record_ids` are established (leading ID in the text or an unambiguous source span); `inferred_record_ids` come only from layout continuation; unknown stays empty.
Evidence keeps the original `highlight_rects`; `resolved_highlight_rects` equals them unless identical text is shared by several records (then narrowed to the record's own paragraph).

## Stage 3 — embeddings & hybrid retrieval (venv active, project root)
New dependencies (in `requirements.txt`): `numpy`, `torch`, `sentence-transformers`, `rank-bm25`. The model `BAAI/bge-m3` is read
from the local Hugging Face cache first (no network needed once cached); `EMBEDDING_DEVICE=auto` uses MPS after a real forward-pass probe, else CPU.
```bash
python -m pip install -r requirements.txt
python -m scripts.embedding_check                    # load model, similarity sanity test, MPS vs CPU
python -m scripts.build_index --subset               # quick-start index  -> data/index/quickstart
python -m scripts.build_index                        # full index (3,514 chunks, ~80 s on M1 Pro) -> data/index/full
python -m scripts.build_index --rebuild              # force; default reuses a valid index, refuses a stale one
python -m scripts.search "29 noyabrda BL-02 istehsal xətti niyə dayandı?" --mode compare   # dense | bm25 | hybrid
python -m scripts.search "WO-20261129-01 iş əmrində hansı təmir görülüb?" --role maintenance --explain
python -m scripts.demo_queries                       # the six demonstration questions
python -m scripts.evaluate_retrieval --errors        # 36 golden questions: dense / bm25 / hybrid + probes + access + latency
python -m scripts.tune_ranking                       # the small grid used to choose ranking defaults (tuned on the golden set)
```
`evaluate_retrieval` writes `reports/retrieval_eval.json`. Ranking knobs (`RRF_K`, `DENSE_WEIGHT`, `BM25_WEIGHT`, `CANDIDATE_POOL`,
`REFERENCE_DATE`) are in `.env`; the remaining generic weights are in `RankingConfig` ([backend/retrieval/retriever.py](backend/retrieval/retriever.py)).
`role` is a trusted internal argument of `Retriever.search` (unknown roles are denied); real authentication comes in Stage 6.

## Stage 4 — investigation agent, SQL analytics, API (venv active, project root)
New dependencies: `openai` (OpenAI-compatible client for xAI Grok), `fastapi`, `uvicorn`, `httpx`, `truststore` (OS trust store for corporate TLS proxies).
Provider/model come from `.env` (`LLM_PROVIDER=xai`, `XAI_*`; a second OpenAI-compatible provider via `OPENAI_*`). Keys are never logged or returned.
```bash
scripts/run_backend.sh 8000                                  # API on http://127.0.0.1:8000  (docs: /docs)
python -m scripts.ask "29 noyabr 2026-cı ildə BL-02 niyə dayandı?"       # terminal, real Grok
python -m scripts.ask "2026-cı ilin noyabr ayında hansı istehsal xətti ən çox dayanıb?" --json
python -m scripts.ask "..." --no-llm                         # retrieval/SQL only (no model call)
python -m pytest -q                                          # all tests (no network)
RUN_LIVE_LLM=1 python -m pytest -q -m live                   # optional: 1 real xAI request
# (Stage 6: the API now requires a real session - see "Stage 6" below; X-Demo-Role works only with ALLOW_DEMO_ROLE_HEADER=true, which is TEST-ONLY)
```
Endpoints: `GET /api/health`, `GET /api/branding`, `POST /api/ask`, `GET /api/analytics/metrics`, `POST /api/analytics`,
`POST /api/report-context`, `GET /api/evidence/{id}`, `GET /api/pdf/{file}` (the last two are role-gated; unauthorised == not found).
**Security note (superseded by Stage 6):** identity is now a server-side session; the old `X-Demo-Role` header is ignored unless the test-only flag is set. SQL is read-only, allow-listed templates enforced by a SQLite authorizer; free-form Text-to-SQL is not implemented.
All data is synthetic demo data. PDF report rendering is Stage 6; `report-context` returns the validated plan only.

## Stage 5 — frontend (React + TypeScript + Vite + Tailwind)
Needs Node 20+ (tested with Node 24 / npm 11). Design tokens: [frontend/tailwind.config.js](frontend/tailwind.config.js); branding comes from `/api/branding` only.
```bash
scripts/dev.sh                        # backend :8000 + frontend :5173 together  ->  open http://127.0.0.1:5173
scripts/run_backend.sh 8000           # backend only
cd frontend && npm install && npm run dev        # frontend only (proxies /api to 127.0.0.1:8000; override: ASANDTAP_BACKEND=…)
cd frontend && npm run typecheck && npm test      # TypeScript + 45 unit/component tests (real-response fixtures)
cd frontend && npm run build                      # production build
cd frontend && node e2e/run.mjs                   # real-browser e2e (system Chrome + live backend + Grok); screenshots in e2e/screenshots/
```
Answers arrive as claim-level `answer_blocks` (text + validated citation ids). The UI renders `[n]` markers only from those ids; a click
opens the original PDF (fetched with the demo role header, `Cache-Control: no-store`, cached per role in memory) at the cited page and draws
only that evidence's `resolved_highlight_rects` (PyMuPDF top-left points x zoom). Calculations (`H1…`) open a methodology panel, never a PDF.
Conversations are stored server-side per account (Stage 6); nothing about identity or history lives in browser storage.

## Stage 6 — reports + PDF, authentication, conversation memory, source library, admin
New Python dependencies: `argon2-cffi` (password hashing), `reportlab` (PDF). The embedded font is DejaVu Sans (copied to `backend/reports/fonts/`, free licence; full Azerbaijani coverage).

### Start (everything, one command)
```bash
bash scripts/dev.sh        # seeds 4 demo accounts on the very first run, starts backend :8000 + frontend :5173, binds to 127.0.0.1 only
open http://127.0.0.1:5173
cat data/app/demo_credentials.txt     # random demo passwords (mode 600, git-ignored): admin / manager / production / sales
```
Passwords are generated randomly by [scripts/seed_demo_users.py](scripts/seed_demo_users.py); they are never in the source, the frontend bundle or git.

### Users, tests, reports (module commands, run from the project root with `.venv311`)
```bash
python -m scripts.create_user --username ayten --role production            # secure prompt; or --generate / --password-env VAR
python -m scripts.seed_demo_users --reset                                    # new random passwords for the demo accounts
python -m pytest -q                                                          # all backend tests (no network, fake LLM + real retrieval/SQL/PDF)
RUN_LIVE_LLM=1 python -m pytest -q -m live                                   # real xAI tests (small, explicit)
python -m scripts.generate_sample_report "2026-cı ilin noyabr ayı üzrə istehsalat hesabatını qrafiklərlə hazırla." --out reports/sample.pdf
python -m scripts.evaluate_answers                                           # real-LLM evaluation on UNSEEN questions -> reports/answer_eval.json
python -m scripts.measure_performance                                        # stage latencies -> reports/performance.json
cd frontend && npm run typecheck && npm test && npm run build && node e2e/run.mjs   # frontend checks + real-browser e2e (needs the stack running)
```

### What was added
* **Authentication** ([backend/accounts](backend/accounts)): separate `data/app/app.sqlite` (users, sessions, conversations, reports - never the industrial dataset); Argon2id hashes; server-side sessions in an `HttpOnly; SameSite=Lax` cookie (absolute 12 h + idle 3 h timeouts, `COOKIE_SECURE` for HTTPS); CSRF header on every unsafe request + Origin check; login lock-out; same error for unknown user / wrong password; role and active flag are read from the DB on every request; role change / deactivation / password reset revoke sessions. `X-Demo-Role` is disabled unless `ALLOW_DEMO_ROLE_HEADER=true` (tests only).
* **Reports**: natural-language request -> [planner](backend/reports/planner.py) (period, lines, kind, detail; asks when scope is missing, discloses defaults) -> [collection](backend/reports/generator.py) (full-population SQL statistics + bounded incident evidence, coverage stated) -> one grounded LLM narrative validated block by block -> one `ReportDocument` -> web preview AND [PDF](backend/reports/pdf.py) from the same object. Jobs run in a background worker with real states `queued -> collecting -> narrating -> rendering -> completed|failed`.
* **Conversation memory**: bounded, entity-based ([backend/agent/context.py](backend/agent/context.py)); follow-ups ("Bəs təmir nə qədər vaxt çəkdi?", "Bu hadisə əsasında hesabat hazırla") inherit date/line/records of the previous incident; explicit new constraints win; old answers are never evidence.
* **Source library** (`/api/sources`) and **admin panel** (`/api/admin/*`, admin role only, enforced on the server).
* **New SQL metrics**: `sales_fulfillment`, `maintenance_frequency`, `inventory_availability` (total 11).

### Demo script (≈10 min)
1. Log in as **manager** -> "29 noyabr 2026-cı ildə BL-02 niyə dayandı?" -> click `[1]`..`[n]` (exact yellow highlights).
2. "2026-cı ilin noyabr ayında xətlər üzrə plansız dayanma müddətini müqayisə et." (274 / 300 / 286) -> `H1` methodology.
3. "29 noyabrda BL-02-nin dayanma səbəbini izah et və noyabr ayında xətlər üzrə ümumi dayanma müddətini müqayisə et."
4. New chat: incident question -> "Bəs təmir nə qədər vaxt çəkdi?" -> "Bu hadisə əsasında hesabat hazırla." -> download the PDF.
5. "2026-cı ilin noyabr ayı üzrə istehsalat hesabatını qrafiklərlə hazırla." -> Hesabatlar -> PDF.
6. Log out, log in as **sales**: only the sales document, no manager history, production report is refused, a sales report works.
7. Log in as **admin** -> İdarəetmə: create a user, reset a password, deactivate.

### Known limitations
Free-form Text-to-SQL is **not** implemented (`ENABLE_TEXT_TO_SQL` is only a reserved flag). Not production-hardened: single-process, HTTP on localhost, in-memory login lock-out, no password-reset-by-email, no audit log. The LLM (Grok) is required for narrative; without it reports contain computed facts, charts and tables only and say so.

## UI simplification (post-Stage 6)
* **Concise answers by default:** 2–3 sentences with inline `[n]` citations, at most one chart (from the real SQL result), then a compact source list (one line per PDF page). Incident card/timeline are shown only when the question explicitly asks for detail ("ətraflı", "xronologiya", "tam izah"). Validation, retrieval and SQL are unchanged.
* **Evidence viewer:** a click opens the original PDF at the cited page in a panel of ~56% of the workspace, fit-to-width, exact yellow highlight, auto-scrolled; zoom/page controls kept. The navigation rail folds while evidence is open.
* **Branding:** the official logo lives in `frontend/src/assets/` (+ `frontend/public/favicon.png`) and is used only through `frontend/src/lib/brand.ts` / the `Logo` component.
* **Local hackathon demo entry (explicit opt-in):** `bash scripts/dev.sh --demo` (or `DEMO_LOGIN_ENABLED=true`) shows four role cards (Administrator, Menecer, İstehsalat əməkdaşı, Satış əməkdaşı) instead of the username/password form. The *backend* creates a normal server-side session for the predefined demo account (loopback clients only, no password in the browser, role limits unchanged). Default (`bash scripts/dev.sh`) keeps the normal login; the `X-Demo-Role` bypass remains disabled.
* Checks: `python -m pytest -q`, `cd frontend && npm test && npm run typecheck`, browser: `E2E_BASE=… node e2e/ui_simplify.mjs` (demo stack) and `E2E_BASE=… node e2e/run.mjs` (normal login stack).
