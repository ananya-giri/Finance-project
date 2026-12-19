# Phase 3 Report: Backend Audit & Security/Bug Fixes

> **Branch & Isolation:** Implemented in isolated Git worktree `wt-security-audit-fixes` on branch `security-audit-fixes` (branched from `origin/main` at `e543f99`), leaving local dirty `main` (`5fdc6ba`) and all 12 remote branches untouched.  
> **Note:** Phase 5/6 and `git push` have **not** been started (per Batch 2 stop condition).

---

## 1. Summary of Backend Fixes

All confirmed Critical, High, Medium, and functional issues identified in Phases 1–2 within the backend were addressed while preserving existing API contracts and response shapes:

1. **Authentication, Session Security & Role-Based Access Control (RBAC)**
   - **Affected Files:** `backend/app/models/user.py` (new), `backend/app/models/__init__.py`, `backend/app/database.py`, `backend/app/security.py` (new), `backend/app/api/router.py`, `backend/app/api/schemas.py`, `backend/app/config.py`, `backend/.env.example`.
   - **Original Problem:** Every `/api/*` endpoint was completely unauthenticated; no user model, password hashing, session storage, or RBAC existed.
   - **Fix Applied:**
     - Added `User` (`users`) and `UserSession` (`user_sessions`) ORM models storing only SHA-256 `token_hash` (never raw tokens).
     - Implemented PBKDF2-HMAC-SHA256 password hashing (`600,000` iterations, 16-byte `secrets.token_bytes` salt, constant-time `hmac.compare_digest` verification) and password strength rules (`validate_password_strength`).
     - Added revocable HMAC-SHA256 signed session tokens with configurable TTL (`FININTEL_SESSION_TTL_MINUTES`, default 480) via HttpOnly `SameSite=Lax` cookie (`finintel_session`), `Authorization: Bearer <token>`, or optional `X-API-Key` service header.
     - Added `/api/auth/status`, `/api/auth/register` (first bootstrap user defaults to `admin`; privilege escalation on subsequent registrations blocked with HTTP 403), `/api/auth/login`, `/api/auth/logout` (sets `revoked=True`), and `/api/auth/me`.
     - Protected all operational endpoints with `Depends(require_auth)` (read) and `Depends(require_role("analyst", "admin"))` / `Depends(require_role("admin"))` (mutations/admin operations such as `/api/rag/repair`, `/api/rag/index*`, `/api/predictions/retrain/*`, `/api/scheduler/*` mutations). Can be toggled for local development only via `FININTEL_AUTH_REQUIRED=false`.

2. **CORS Hardening, Rate Limiting & HTTP Security Headers**
   - **Affected Files:** `backend/app/config.py`, `backend/app/main.py`, `backend/app/security.py`.
   - **Original Problem:** `FININTEL_CORS_ORIGINS` permitted `*` alongside `allow_credentials=True`; no rate limiting or HTTP security headers existed.
   - **Fix Applied:**
     - Stripped `"*"` from `CORS_ORIGINS` when credentials are enabled (`allow_headers=["Authorization", "Content-Type", "X-API-Key"]`).
     - Added thread-safe `SlidingWindowRateLimiter` and `RateLimitMiddleware` enforcing per-IP limits (`FININTEL_RATE_LIMIT_PER_MIN=120`, and stricter `FININTEL_EXPENSIVE_RATE_LIMIT_PER_MIN=25` for `/api/auth/login`, `/api/auth/register`, uploads, indexing/repair, orchestration, retraining, and ingestion) returning `HTTP 429` with `Retry-After`.
     - Added `SecurityHeadersMiddleware` setting `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, strict `Content-Security-Policy`, and `Cache-Control: no-store` on `/api/auth*`.

3. **File Upload Security, Path Traversal & Streaming Size Enforcement**
   - **Affected Files:** `backend/app/api/router.py`, `backend/app/services/document_ingestion.py`, `backend/app/services/rag_service.py`, `backend/app/services/chroma_service.py`, `backend/app/services/repair_service.py`.
   - **Original Problems:**
     - `upload_document` read the entire upload into RAM before checking 25 MB, and its `HTTPException(413)` inside `try:` was caught by `except Exception:` and converted into `HTTP 500`.
     - `document_ingestion.py` stored unsanitized `original_filename` (allowing client path fragments) and did not validate file magic-byte signatures.
     - `RAGService._load_document_text` fell back to reading `doc.file_path` and `UPLOAD_DIR / doc.file_name` without canonical `.resolve()` containment checks.
     - Quarantining/deleting chunks in `RAGService` and `repair_service` only cleared SQLite `DocumentChunk` rows, leaving stale ChromaDB vectors behind.
   - **Fix Applied:**
     - Streamed upload reads in 1 MB chunks in `upload_document`, returning proper `HTTP 413` via explicit `except HTTPException: raise`.
     - Sanitized filenames with `Path(...).name` and added magic-byte/content verification (`%PDF-` for `.pdf`, `PK\x03\x04` for `.xlsx`, `\xd0\xcf\x11\xe0` for `.xls`, `json.loads` for `.json`, null-byte rejection for text/CSV/logs).
     - Enforced strict canonical `UPLOAD_DIR.resolve()` containment in `RAGService._load_document_text`.
     - Added `ChromaService.delete_document_chunks(doc_id)` and wired it into both `RAGService.index_document` and `repair_service.repair_documents`.

4. **Safe ML Artifact Deserialization & Lazy Optional Imports**
   - **Affected Files:** `backend/app/services/phase3_inference.py`, `backend/app/services/ml_forecast.py`, `backend/app/services/phase2_forecasts.py`, `backend/app/api/router.py`.
   - **Original Problems:**
     - `phase3_inference.py` imported `joblib` at module import time, breaking any module or test importing `evidence_agents.py` when `joblib` is absent.
     - `ml_forecast.py` trusted arbitrary `FINANCE_MODEL_PATH` without directory containment and unpickled without SHA-256 checksum verification; `phase2_forecasts.py` unpickled without checksum checks.
     - `POST /api/explainability/prediction` raised `HTTP 500` when `sklearn`/`shap` were unavailable.
   - **Fix Applied:**
     - Moved `import joblib` lazily inside `phase3_inference._load()` returning `{"error": "joblib_not_installed"}` if missing, and enforced `artifact_dir` path containment.
     - Added `backend/models` containment check on `FINANCE_MODEL_PATH` (overridable only via `FININTEL_ALLOW_EXTERNAL_MODEL_PATH=true`) and SHA-256 verification (`FINANCE_MODEL_SHA256` / `backend/models/model_checksums.json`) before `pickle.load` in `ml_forecast.py` and `phase2_forecasts.py`.
     - Caught `(ImportError, RuntimeError)` in `explain_prediction_endpoint` to return `HTTP 503` with clear diagnostic text instead of `HTTP 500`.

5. **Input Validation, XSS/XXE Prevention, Prompt Framing & Concurrency Fixes**
   - **Affected Files:** `backend/app/api/schemas.py`, `backend/app/api/router.py`, `backend/app/services/market_intelligence.py`, `backend/app/services/scenario_analysis.py`, `backend/app/services/chat_service.py`, `backend/app/services/recommendation_service.py`, `backend/app/services/agents/base_agent.py`, `backend/app/services/agents/orchestrator_agent.py`.
   - **Original Problems:**
     - Inline Pydantic models lived inside `router.py`; `MonteCarloRequest` had unbounded `paths`/`quarters`; `source_url` accepted `javascript:` URIs; `ticker` path/query params lacked validation; `get_update_logs` had unbounded `limit`.
     - Yahoo Finance RSS XML parser accepted arbitrary payloads without size limits or `DOCTYPE`/`ENTITY` guards and stored unvalidated `source_url` links.
     - `ScenarioAnalysisEngine._compute_quantitative_shock` divided by `(net_profit + 1e-6)` and `(ebitda + 1e-6)` rather than `abs(...) + 1e-6`, inverting EPS shock direction when net profit was negative.
     - LLM prompts in `scenario_analysis.py`, `chat_service.py`, and `recommendation_service.py` concatenated user/RAG text without delimiter framing.
     - `AgentContext.shared_memory` lacked a lock, and `ThreadPoolExecutor` `with`-blocks in `orchestrator_agent.py` called `shutdown(wait=True)` even after timeout.
   - **Fix Applied:**
     - Consolidated all request schemas into `schemas.py` with ticker normalization (`normalize_ticker`), URL scheme validation (`is_safe_http_url`), and numeric bounds (`MonteCarloRequest`, `ImpactAssessmentRequest`, `HoldingRequest`, `Query(..., le=...)`).
     - Guarded `collect_live_market_news` with a 2 MB size cap, `<!DOCTYPE` / `<!ENTITY` rejection, and `is_safe_http_url()` filtering.
     - Fixed `abs(net_profit)` / `abs(ebitda)` / `abs(eps)` math in `_compute_quantitative_shock`.
     - Wrapped untrusted RAG/question inputs in `<untrusted_context>` / `<user_question>` delimiters with explicit data-only instructions.
     - Added `threading.Lock` in `AgentContext` and explicit `pool.shutdown(wait=not timed_out, cancel_futures=True)` in `orchestrator_agent.py`.

6. **Dead Code / Schema Hygiene & Error Sanitizing**
   - **Affected Files:** Deleted `backend/app/models/recommendation.py`; updated `backend/app/api/router.py`, `backend/verify_fr028_to_fr044.py`.
   - **Fix Applied:**
     - Removed dead `backend/app/models/recommendation.py` which conflicted with `recommendations.py` over the `recommendation_reports` table.
     - Replaced raw `str(e)` 500 error details in `router.py` with structured server-side `logger.exception(...)` logs and generic safe client messages.
     - Stripped filesystem paths (`directory` key) from `/api/ready` and `/api/data-integration/status` responses.
     - Updated `backend/verify_fr028_to_fr044.py` section 5 to create an admin session token and pass `Authorization: Bearer ...` headers.

---

## 2. Added Security Regression Suite

- Created `backend/tests/test_security_and_bugs.py` (isolated temp SQLite DB; zero mutation to `data/fintech.db`) covering:
  - `test_password_hashing_pbkdf2`
  - `test_auth_lifecycle_rbac_and_revocation` (401 unauthenticated, `/api/ready` path stripping, bootstrap admin, 403 self-escalation block, viewer RBAC read-only vs 403 write, `nosniff`/`DENY`/`no-store` headers, logout token revocation)
  - `test_upload_limit_returns_413_and_rejects_bad_magic_bytes`
  - `test_rag_load_document_blocks_path_traversal`
  - `test_market_event_url_and_ticker_validation` (`javascript:` URL rejection -> 422, path-like ticker rejection)
  - `test_rss_xml_rejects_doctype_entity` (XXE guard)
  - `test_scenario_negative_profit_no_sign_inversion`
  - `test_rate_limiter_enforces_limit`
  - `test_phase3_inference_imports_cleanly_without_joblib`
  - `test_agent_context_lock_present`

---

## 3. Verification Results

| Check | Command / Scope | Result | Notes |
|---|---|---|---|
| **Backend Unit & Security Suites** | `python -m unittest backend.tests.test_checklist_completion backend.tests.test_connectors_validation backend.tests.test_core_reliability backend.tests.test_data_integration backend.tests.test_evidence_agents backend.tests.test_multi_agent_decision_engine backend.tests.test_rag_citation_quality backend.tests.test_security_and_bugs backend.tests.test_ticker_isolation -v` | **PASS (110/110 tests in 10.448s, exit code 0)** | Ran after final backend edit (`router.py`). All 10 new security tests passed. Previously errored suites (`test_checklist_completion`, `test_evidence_agents`, `test_multi_agent_decision_engine`) now pass thanks to lazy `joblib` import. |
| **FastAPI Lifespan, DB & API Smoke Verification** | `smoke_verify.py` (isolated SQLite DB + `with TestClient(app)` + `init_db()` + `/openapi.json` + `/` + `/api/health` + `/api/ready` + `/api/auth/status` + `/api/auth/register` + 23 authenticated endpoints) | **PASS (`ALL_23_ENDPOINT_CHECKS_PASSED`, exit code 0)** | Verified `users` & `user_sessions` tables created at startup. `/api/explainability/prediction` cleanly returned `HTTP 503` (missing `sklearn`) instead of `HTTP 500`. |
| **Phase 3 Calibration Tests** | `python -m unittest backend.tests.test_phase3_inference_calibration -v` | **ERROR (`ModuleNotFoundError: No module named 'joblib'`)** | `test_phase3_inference_calibration.py` directly imports `joblib` at module top level; `.venv` lacks optional ML packages. |
| **FR-028 to FR-044 Integration Script** | `python backend/verify_fr028_to_fr044.py` | **NOT COMPLETED IN WORKTREE (`exit code 1`)** | Gitignored `data/fintech.db` does not exist in clean worktree `wt-security-audit-fixes` (`ValueError: Company AAPL not found`); also requires `sklearn` + `shap` for Section 4. |

---

## 4. Unresolved Issues / Environment Limitations

1. **Optional Heavy ML/Vector Dependencies Absent from `.venv`:** `joblib`, `scikit-learn`, `xgboost`, `shap`, `chromadb`, and `fastembed` embedding weights download (offline HuggingFace lookup) are not present/reachable in the current `.venv`/sandbox. Core deterministic engines, hybrid BM25 RAG, predictions, scenarios, recommendations, impact assessment, portfolio/watchlist, chat, and security controls are verified working; full `shap`/`joblib` inference paths remain unexecuted until installed in a full ML environment.
2. **In-Memory Rate Limiter Scope:** `SlidingWindowRateLimiter` uses per-process memory and assumes single-worker deployment (or requires a Redis backend for multi-worker/distributed deployments).
3. **Ephemeral `SESSION_SECRET` Default:** When `FININTEL_SESSION_SECRET` is unset, `config.py` generates a per-process CSPRNG secret so sessions invalidate across server restarts unless `FININTEL_SESSION_SECRET` is configured in production.
