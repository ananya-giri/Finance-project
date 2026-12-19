# Final Security Audit Report (`security-audit-fixes`)

**Repository:** `https://github.com/ananya-giri/Finance-project` (FinIntel Financial Intelligence Platform)  
**Audit Branch:** `security-audit-fixes` (branched from `origin/main` at `e543f99`)  
**Audit Scope:** Full-stack assessment across FastAPI backend (`backend/app/`), React 19 SPA (`frontend-react/`), legacy HTML/JS fallback UI (`frontend/`), dependencies (`requirements.txt`, `.venv`, `frontend-react/package-lock.json`), configuration, and all 12 Git branches (`Phase 1` through `Phase 6`).  
**Assessment Status:** All identified **confirmed critical/high application code vulnerabilities** identified in Phase 2 have been remediated and verified in code and automated tests. However, **unresolved Python third-party dependency advisories**, **missing optional ML/vector dependencies (`joblib`, `scikit-learn`, `shap`, `xgboost`, `chromadb`)**, and **pre-existing inline event handlers in legacy HTML (`frontend/index.html`)** remain and must be addressed before production deployment. **Do not treat this application as completely secure or production-ready out of the box.**

---

## 1. Executive Summary & Risk Posture

| Severity | Finding | Original Status (`origin/main` / local `main`) | Post-Fix Status (`security-audit-fixes`) |
| --- | --- | --- | --- |
| **Critical** | Complete Absence of Authentication & RBAC across API endpoints | 65 routes completely unauthenticated | **Resolved** (`User`, `UserSession`, PBKDF2-SHA256 `600k` rounds, revocable session tokens + HttpOnly cookies + `X-API-Key`, RBAC roles `viewer`/`analyst`/`admin`) |
| **Critical** | Wildcard CORS (`*`) with `allow_credentials=True` | Present on local `main` (`5fdc6ba`); fixed on `origin/main` (`e543f99`) | **Hardened** (`*` stripped whenever `allow_credentials=True`; explicit `FININTEL_CORS_ORIGINS` & headers enforced and E2E-tested) |
| **High** | Unsafe `pickle.load()` Deserialization Without Integrity Checks | Unchecked `.pkl` loading + arbitrary `FINANCE_MODEL_PATH` | **Mitigated** (directory containment + `SHA-256` manifest/env verification in `ml_forecast.py` & `phase2_forecasts.py`; lazy `joblib` + SHA-256 in `phase3_inference.py`; Bandit `B301` informational warning remains while `.pkl` format is used) |
| **High** | Missing Rate Limiting & Memory-Exhaustion / 500 on Oversized Upload | No rate limiter; full RAM read before 25 MB check; 413 swallowed as 500 | **Resolved** (`RateLimitMiddleware` sliding-window `120/min` std & `25/min` expensive returning `429` + `Retry-After`; chunked 1 MB streaming upload enforcing 25 MB -> proper `413`) |
| **High** | Stored/Reflected DOM XSS in Legacy UI & Unvalidated `source_url` Links | Unescaped `.innerHTML` templates; `javascript:` URIs accepted & rendered | **Resolved in React SPA (`safety.ts`) & Backend (`schemas.py`, `market_intelligence.py`); Legacy UI Escaped (`escapeHtml`, `safeHttpUrl`)** — see legacy inline `onclick` CSP caveat below |
| **Medium** | Path Traversal Fallback in `RAGService._load_document_text` & Extension-Only Upload Validation | Fallback `UPLOAD_DIR / doc.file_name` lacked canonical containment; no magic-byte check | **Resolved** (`Path(...).name` filename sanitization, canonical `UPLOAD_DIR.resolve()` containment, and magic-byte/UTF-8 signature checks for PDF/XLSX/XLS/JSON/text) |
| **Medium** | Missing CSRF Defense & HTTP Security Response Headers | No security headers middleware; cookie/form safety unaddressed | **Resolved** (`SecurityHeadersMiddleware` setting `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, `Content-Security-Policy`, and `Cache-Control: no-store` on `/api/auth*`; `SameSite=Lax` cookie + Bearer auth) |
| **Medium** | Raw Exception String Disclosure in HTTP 500 Responses & `/api/ready` Paths | Raw `str(e)` returned on 500s; local directory paths exposed | **Resolved** (`logger.exception(...)` server-side + safe generic client errors; `directory` keys stripped from `/api/ready` and `/api/data-integration/status`) |
| **Medium (Risk)** | LLM Prompt Injection Surface (`chat_service.py`, `scenario_analysis.py`, `recommendation_service.py`) | Direct string concatenation of user queries & RAG snippets | **Hardened** (untrusted context & questions isolated inside `<untrusted_context>` / `<user_question>` / `<context>` XML delimiters with data-only system instructions) |
| **Medium / Low** | Outdated / Vulnerable Python Dependencies (`pip-audit`) | Multiple transitive & pinned advisories unassessed | **Open / Documented** (6 vulnerable `.venv` packages across 95 advisories; 8 vulnerable `==`-pinned entries in `requirements.txt`; React `npm audit` = **0** vulns) |
| **Low** | RSS XML Parsing Without `defusedxml` & Missing Parameter Bounds | Unbounded RSS read via stdlib `ET`; missing ticker & limit bounds | **Mitigated** (2 MB RSS cap + strict `<!DOCTYPE`/`<!ENTITY` rejection + safe URL check; shared `normalize_ticker` + strict `Query`/`Field` bounds; Bandit `B314` remains since stdlib `ET` is used) |

---

## 2. Detailed Vulnerability Analysis & Remediations

### F-01: Missing Authentication, Session Management & RBAC (Critical — Fixed)
- **Root Cause:** None of the 65 routes in `backend/app/api/router.py` verified identity or permissions; anyone reaching the API could trigger ingestion, document uploads, vector repairs, simulations, or paid Gemini LLM runs.
- **Fixes Applied:**
  - Added `User` and `UserSession` ORM models in [user.py](backend/app/models/user.py) storing only salted PBKDF2-HMAC-SHA256 (`600,000` iterations) password hashes and SHA-256 `token_hash` session records (never raw tokens).
  - Implemented session lifecycle, HMAC-signed cookies (`HttpOnly`, `SameSite=Lax`, configurable TTL via `FININTEL_SESSION_TTL_MINUTES`), `Authorization: Bearer` tokens, optional `X-API-Key`, and `require_auth` / `require_role(...)` dependencies in [security.py](backend/app/security.py).
  - Added `/api/auth/status`, `/api/auth/register` (bootstrap first user -> `admin`; subsequent registrations attempting `admin` or `analyst` self-assignment blocked with HTTP `403`), `/api/auth/login`, `/api/auth/logout` (immediate DB revocation), and `/api/auth/me` (`Cache-Control: no-store`).
  - Added React [AuthModal.tsx](frontend-react/src/components/AuthModal.tsx), `authChecked` pre-mount gate + state clearing on logout in [App.tsx](frontend-react/src/App.tsx), immediate `401` token purge in [api.ts](frontend-react/src/services/api.ts), and Parity Auth Modal + `patchApiFetch` in legacy [index.html](frontend/index.html) / [app.js](frontend/js/app.js).

### F-02: Wildcard CORS Misconfiguration (Critical on local `main` — Fixed)
- **Root Cause:** Local `main` (`5fdc6ba`) allowed `allow_origins=["*"]` with `allow_credentials=True`.
- **Fix Applied:** Hardened [config.py](backend/app/config.py) so wildcard `"*"` is explicitly filtered out of `CORS_ORIGINS`, and restricted `allow_headers` in [main.py](backend/app/main.py) to `["Authorization", "Content-Type", "X-API-Key"]`. Verified live via Playwright CORS preflight (`http://localhost:5173` allowed, `https://evil.example` blocked).

### F-03: Unsafe Model Deserialization (`pickle.load`) (High — Mitigated)
- **Root Cause:** `ml_forecast.py` and `phase2_forecasts.py` called `pickle.load()` without cryptographic integrity checks or directory boundaries on `FINANCE_MODEL_PATH`, while `phase3_inference.py` imported `joblib` eagerly at module import time.
- **Fixes Applied:**
  - Enforced canonical containment under `backend/models/` (`FININTEL_ALLOW_EXTERNAL_MODEL_PATH=false` default) and optional/manifest SHA-256 verification before `pickle.load` in [ml_forecast.py](backend/app/services/ml_forecast.py) and [phase2_forecasts.py](backend/app/services/phase2_forecasts.py).
  - Moved `import joblib` lazily inside `_load()` with SHA-256 & path checks in [phase3_inference.py](backend/app/services/phase3_inference.py).
  - *Remaining Note:* Using `.pkl`/`.joblib` still triggers Bandit `B301` (`Medium` warning); long-term hardening should migrate artifacts to `skops` or `ONNX` and make SHA-256 manifests mandatory rather than optional when present.

### F-04: Missing Rate Limiting & Upload Memory Exhaustion / Status Code Bug (High — Fixed)
- **Root Cause:** Expensive CPU, ingestion, auth, and LLM endpoints had no throttling; `upload_document` read the entire upload into RAM before checking 25 MB and turned `HTTPException(413)` into `500` via a broad `except Exception:`.
- **Fixes Applied:**
  - Added thread-safe `SlidingWindowRateLimiter` & `RateLimitMiddleware` (`FININTEL_RATE_LIMIT_PER_MIN=120`, `FININTEL_EXPENSIVE_RATE_LIMIT_PER_MIN=25`) in [security.py](backend/app/security.py), wired in [main.py](backend/app/main.py). Verified live HTTP `429` + `Retry-After: 60`.
  - Refactored `upload_document` in [router.py](backend/app/api/router.py) to read 1 MB chunks, abort at `> 25 MB`, and re-raise `HTTPException` (`400`/`413`) cleanly.

### F-05: DOM XSS & Unsafe `javascript:` URLs (High in Legacy UI / Medium in React — Fixed / Mitigated)
- **Root Cause:** `EvidenceAgentsTab.tsx` rendered unvalidated `source.source_url` into `<a href=...>`; legacy `frontend/js/app.js` used raw `.innerHTML` string interpolation; backend accepted arbitrary URL schemes on market events and RSS `<link>` tags.
- **Fixes Applied:**
  - Added `is_safe_http_url()` in backend [schemas.py](backend/app/api/schemas.py) & [market_intelligence.py](backend/app/services/market_intelligence.py), and `isSafeHttpUrl()` in [safety.ts](frontend-react/src/utils/safety.ts) for [EvidenceAgentsTab.tsx](frontend-react/src/components/EvidenceAgentsTab.tsx) (`rel="noopener noreferrer"`).
  - Added `escapeHtml()` and `safeHttpUrl()` across dynamic templates in [app.js](frontend/js/app.js), and migrated the newly added `#legacy-auth-modal` handlers out of inline HTML attributes so CSP `script-src 'self'` does not block login.
  - *Remaining Legacy UI Caveat:* Pre-existing tabs/modals in legacy [index.html](frontend/index.html) still contain inline `onclick=` attributes blocked under strict `script-src 'self'` CSP; the supported primary UI is the React SPA (`frontend-react`).

### F-06: Path Traversal Fallback, Magic-Byte Checks & Vector Sync (Medium — Fixed)
- **Fixes Applied:**
  - Sanitized uploaded filenames (`Path(...).name`) and added magic-byte/UTF-8 signature checks (`%PDF-`, `PK\x03\x04`, `\xd0\xcf\x11\xe0`, `json.loads`, zero-byte check) in [document_ingestion.py](backend/app/services/document_ingestion.py).
  - Enforced canonical `UPLOAD_DIR.resolve()` containment in [rag_service.py](backend/app/services/rag_service.py) (`_load_document_text`).
  - Added `ChromaService.delete_document_chunks()` in [chroma_service.py](backend/app/services/chroma_service.py) and wired cleanup on document quarantine in [rag_service.py](backend/app/services/rag_service.py) & [repair_service.py](backend/app/services/repair_service.py).

### F-07 through F-10: Security Headers, Exception Sanitization, Prompt Delimiters, XXE Guards & Input Bounds (Medium/Low — Fixed)
- Added `SecurityHeadersMiddleware` (`nosniff`, `DENY`, `strict-origin-when-cross-origin`, `Permissions-Policy`, `Content-Security-Policy`, `Cache-Control: no-store` on `/api/auth*`).
- Replaced raw exception strings in 500 responses with server logs + safe messages; removed `directory` filesystem paths from `/api/ready` and `/api/data-integration/status`.
- Added XML prompt delimiters in [chat_service.py](backend/app/services/chat_service.py), [scenario_analysis.py](backend/app/services/scenario_analysis.py), and [recommendation_service.py](backend/app/services/recommendation_service.py).
- Added 2 MB size cap and `<!DOCTYPE`/`<!ENTITY` rejection before `ET.fromstring` in [market_intelligence.py](backend/app/services/market_intelligence.py).
- Consolidated schemas into [schemas.py](backend/app/api/schemas.py) with `normalize_ticker` and strict numeric bounds.

---

## 3. Dependency Vulnerability Scan Results

### 3.1 Frontend (`frontend-react/package-lock.json`)
- **Tool:** `npm audit --json`
- **Result:** **0 vulnerabilities** (`0` critical, `0` high, `0` moderate, `0` low across `217` dependencies).

### 3.2 Python Runtime Environment (`.venv`, 71 installed packages)
- **Tool:** `pip-audit --path .venv/Lib/site-packages --format json`
- **Result:** **6 vulnerable packages (95 advisories)**:

| Installed Package | Current Version | Advisory Count | Fixed Version(s) Reported by `pip-audit` |
| --- | --- | --- | --- |
| `pillow` | `12.3.0` | 42 | `13.0.0` |
| `filelock` | `4.2.4` | 30 | `4.2.12`, `4.3.0` |
| `starlette` | `0.38.6` | 14 | `0.40.0`+ *(constrained by `fastapi==0.115.0`)* |
| `pdfminer-six` | `20231228` | 4 | `20251107`, `20251230` *(constrained by `pdfplumber==0.11.4`)* |
| `requests` | `2.32.3` | 4 | `2.32.4`, `2.33.0` |
| `soupsieve` | `3.0.4` | 1 | `4.0.0` |

### 3.3 Pinned `requirements.txt` (34 `==`-pinned entries audited offline)
- **Tool:** `pip-audit -r <pinned_req> --no-deps --disable-pip --format json` *(Note: `tokenizers` and `huggingface-hub` on lines 76–77 are unpinned and excluded from `--no-deps` lookup.)*
- **Result:** **8 vulnerable pinned packages**:
  - `python-dotenv==1.0.1` (fix `1.2.2`)
  - `requests==2.32.3` (fixes `2.32.4`, `2.33.0`)
  - `crewai-tools==0.17.0` (fix `1.15.1`)
  - `langchain==0.3.7` (fixes `0.3.30`, `1.3.9`)
  - `langchain-community==0.3.5` (fix `0.3.27`)
  - `langchain-core==0.3.15` (fix `0.3.80`+)
  - `chromadb==0.5.18` (3 advisories, `fixes: []` in reported advisory feed)
  - `sentence-transformers==3.3.0` (fix `5.6.0`)

*(Dependency upgrades were intentionally **not** forced in this branch because `fastapi==0.115.0`, `crewai==0.80.0`, `pdfplumber==0.11.4`, and `cmdstanpy==1.2.5` impose tight transitive upper bounds and the full ML/RAG stack is not installed in `.venv` for upgrade regression testing.)*

---

## 4. Static Analysis (`bandit`) & Secret Scan Summary

- **`bandit -r backend\app -ll` (16,894 LOC):** **0 High**, **6 Medium**, **18 Low**.
  - **1× `B314` (Medium)** at `backend/app/services/market_intelligence.py:915` (`ET.fromstring` on RSS — mitigated by 2 MB cap + `<!DOCTYPE`/`<!ENTITY` check; migrate to `defusedxml` when installed).
  - **2× `B301` (Medium)** at `backend/app/services/ml_forecast.py:192` and `backend/app/services/phase2_forecasts.py:66` (`pickle.load` — mitigated by canonical directory containment + SHA-256 checksum checks).
  - **3× `B615` (Medium)** at `backend/app/services/sentiment_service.py:56-58` (`hf_hub_download` without pinned `revision=` — only used if FinBERT weights are missing locally in `FININTEL_FINBERT_DIR`).
- **Hardcoded Secrets Scan:** **0 matches** across modified, added, and tracked non-doc files for `AIza...`, `sk-...`, PEM private keys, or GitHub PATs. `.env`, `.venv`, `.db`, `uploads/`, and binary `.pkl`/`.joblib` artifacts remain excluded via `.gitignore`.
