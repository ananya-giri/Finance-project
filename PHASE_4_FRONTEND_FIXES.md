# Phase 4 Report: Frontend Audit & Security/Bug Fixes

> **Branch & Isolation:** Implemented in isolated Git worktree `wt-security-audit-fixes` on branch `security-audit-fixes` (branched from `origin/main` at `e543f99`), preserving the claymorphic design system and existing component architecture.

---

## 1. Summary of Frontend Fixes (`frontend-react/` & `frontend/`)

1. **Authentication Flow, Token Handling & Security Gate**
   - **Affected Files:** `frontend-react/src/services/api.ts`, `frontend-react/src/components/AuthModal.tsx` (new), `frontend-react/src/App.tsx`, `frontend-react/src/components/Header.tsx`.
   - **Original Problem:** Neither the React SPA nor the legacy frontend supported authentication, login/registration, session cookies/Bearer tokens, or 401 session-expiry handling.
   - **Fix Applied:**
     - Updated Axios client (`api.ts`) with `withCredentials: true`, automatic `Authorization: Bearer <token>` header injection from `sessionStorage` (`finintel_access_token`) + in-memory cache, a global `401` interceptor callback (`setOnUnauthorized`), and auth API helpers (`fetchAuthStatus`, `loginUser`, `registerUser`, `logoutUser`).
     - Added `AuthModal.tsx` allowing first-time bootstrap admin creation or standard sign-in/registration when `AUTH_REQUIRED=true`.
     - Added authenticated user badge (`username (role)`) and Sign Out button in `Header.tsx`.

2. **XSS Prevention & URL Sanitization**
   - **Affected Files:** `frontend-react/src/utils/safety.ts` (new), `frontend-react/src/components/EvidenceAgentsTab.tsx`, `frontend/js/app.js`.
   - **Original Problem:**
     - `EvidenceAgentsTab.tsx` rendered backend-provided `source.source_url` directly inside `<a href={source.source_url}>` without scheme validation (`javascript:` URL risk) and used `rel="noreferrer"` without `noopener`.
     - Legacy `frontend/js/app.js` interpolated unescaped strings (`c.name`, `d.title`, `err.message`, `c.excerpt`, `ev.title`, `item.title`, `item.source_url`) into `.innerHTML` templates.
   - **Fix Applied:**
     - Created `isSafeHttpUrl()` (`http:` / `https:` only) in `frontend-react/src/utils/safety.ts` and gated `<a href=...>` links in `EvidenceAgentsTab.tsx` with `rel="noopener noreferrer"`.
     - Added `escapeHtml()`, `safeHttpUrl()`, and an authenticated `window.fetch` wrapper (injecting Bearer token & `credentials: 'same-origin'` on `/api/*` routes) in legacy `frontend/js/app.js`, escaping `.innerHTML` interpolations and validating `item.source_url`.

3. **Broken API Field Mappings & Fake/Hardcoded Data Removal**
   - **Affected Files:** `DashboardTab.tsx`, `IngestTab.tsx`, `MetricsTab.tsx`, `SchedulerTab.tsx`, `MarketIntelligenceTab.tsx`, `RagTab.tsx`, `RecommendationsTab.tsx`, `ExplainabilityTab.tsx`, `types.ts`.
   - **Original Problems & Fixes Applied:**
     - `DashboardTab.tsx`: Fixed line checking non-existent `mlForecast?.predicted_growth_pct != null` before reading `predicted_net_income_growth_pct` (which previously caused valid ML forecasts to render as unavailable).
     - `MetricsTab.tsx`: Fixed summary KPI lookups (`summary.latest_revenue` etc. -> `summary.latest_metrics.revenue`, `ebitda`, `net_profit`, `free_cash_flow`), fixed chart axis/bar keys (`period_end` -> `fiscal_period`, `net_income` -> `net_profit`), and scaled dollar series by `1e9` to match the `($B)` legend labels instead of mixing raw dollars with `$B` labels.
     - `IngestTab.tsx`: Stopped reporting "Ingestion Successful! Inserted 1200+ daily points" when backend returned `status: "UNAVAILABLE"`; replaced fabricated `'1,260+'` and `'5 Years Span'` defaults with real `CompanyResponse` fields (`years_of_data_available`, `latest_fiscal_period`, `has_five_year_history`).
     - `SchedulerTab.tsx`: Stopped rendering an always-green pulsing dot regardless of scheduler status; replaced hardcoded `Every 6 Hours` / `~2 hours` / `Enabled` text and the two fake fallback audit rows with live `SchedulerStatusResponse` fields (`scheduler_active`, `poll_interval_minutes`, `next_scheduled_run`, `monitored_companies_count`) and real `UpdateLogItem` columns (`created_at`, `event_type`, `ticker`, `details`, `status`).
     - `MarketIntelligenceTab.tsx`: Replaced the 4 hardcoded indicator cards (`4.28%`, `2.7%`, `4.75%`, `MODERATE`) with live `/api/market-intelligence/indicators` data, rendered the live `impact-matrix` table from `/api/market-intelligence/impact-matrix`, and surfaced sync/load errors visibly.
     - `RagTab.tsx`: Removed fake empty-string SHA-256 (`'e3b0c442...'`) and `|| 0.88` similarity fallbacks; displayed live index status (`indexed_documents_count / eligible_documents_count`, `total_chunks_stored`), `insufficient_evidence_reason`, and real chunk metadata hashes (`content_hash`).
     - `RecommendationsTab.tsx`: Aligned category filter pill IDs to backend enums (`COST_OPTIMIZATION`, `INVESTMENT_PRIORITIZATION`, `RISK_MITIGATION`, `MARKET_EXPANSION`, `PRICING_STRATEGIES`, `CAPITAL_ALLOCATION`) and rendered actual backend fields (`category_name`, `priority`, `action_steps`, `expected_impact`, `timeframe`).
     - `ExplainabilityTab.tsx`: Added forecast metric selector, wired `explainRecommendation` alongside `explainPrediction` & `fetchTraceability`, and mapped chart/driver/citation keys to real backend fields (`display_name`, `absolute_importance`, `key_driver`, `directional_weight`, `weight_pct`, `rationale`, `document_title`, `attribution_weight`, `excerpt`, `sha256_hash`).

4. **Navigation, State Synchronization, Error Handling & Responsiveness**
   - **Affected Files:** `App.tsx`, `Sidebar.tsx`, `Header.tsx`, `DocumentsTab.tsx`, `EvidenceAgentsTab.tsx`, `ImpactTab.tsx`, `OrchestrationTab.tsx`, `PredictionsTab.tsx`, `PortfolioTab.tsx`.
   - **Fixes Applied:**
     - Fixed `selectedTicker` stale closure inside `App.tsx`'s `useEffect` polling loop using `selectedTickerRef`.
     - Added React `key={selectedTicker}` on ticker-scoped tabs in `App.tsx` so switching companies cleanly resets stale forecasts, narratives, documents, evidence runs, or recommendations without triggering cascading `set-state-in-effect` warnings.
     - Added responsive mobile navigation drawer + overlay in `Sidebar.tsx` and mobile menu toggle in `Header.tsx`, plus a not-found notice when Quick-Jump targets an un-ingested ticker.
     - Added `try/catch` error handling across `PortfolioTab.tsx` buttons and surfaced `available: false` backend reasons.
     - Resolved `package.json` / `package-lock.json` desync (`npm install --no-audit --no-fund`) so frontend builds cleanly.

---

## 2. Verification Results

| Check | Command | Result | Details |
|---|---|---|---|
| **Static Linter (`oxlint`)** | `npm run lint` in `frontend-react/` | **PASS (0 errors, 4 warnings, exit code 0)** | Scanned 27 files with 116 rules in 41ms. Remaining 4 warnings are pre-existing style notices (`react(set-state-in-effect)` for initial async `loadData()` in `App.tsx`, `SchedulerTab.tsx`, `MarketIntelligenceTab.tsx`, `MetricsTab.tsx`), reduced from 32 warnings before fixes. |
| **TypeScript & Vite Production Build** | `npm run build` (`tsc -b && vite build`) in `frontend-react/` | **PASS (exit code 0, built in 968ms)** | Strict TypeScript compilation passed cleanly; Vite transformed 2537 modules into `dist/index.html` (`0.82 kB`), `dist/assets/index-BTIZZ9F-.css` (`47.20 kB`), and `dist/assets/index-i5CJDh4Q.js` (`834.47 kB`). |

---

## 3. Unresolved Issues / Verification Gaps

1. **Automated Browser E2E Verification Pending (Phase 5):** Full headless Chromium/Playwright click-through of each React tab against a live running server has not yet been executed (scheduled for Phase 5 verification once Batch 2 fixes are approved).
2. **Legacy Vanilla Frontend Parity (`frontend/`):** Security escaping and `window.fetch` Bearer injection were applied to `frontend/js/app.js`; however, the primary UI served by `main.py` when built is `frontend-react/dist`, and the legacy static HTML does not expose a dedicated `/api/auth/login` modal when `AUTH_REQUIRED=true` (relying on session cookie or `sessionStorage` from the main React app).
