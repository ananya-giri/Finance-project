# FinIntel Project Audit — Phase 1

**Audit date:** 2026-12-15  
**Repository state inspected:** branch `cleanup-polish`, commit `3969c78`, clean working tree before this audit file was added.  
**Scope:** repository structure, backend, frontend, database, APIs, agents, forecasting, recommendation, SHAP, sentiment, RAG, datasets, ML scripts, tests, builds and reproducibility.  
**Change policy for this phase:** inspection and planning only. No production code, dataset workbook, model artifact or database was modified.

## Executive conclusion

FinIntel is no longer a shell: the deterministic multi-agent system, document quarantine, hybrid RAG, FinBERT sentiment path, ML forecast with out-of-distribution suppression, exact recommendation attribution, scenarios/Monte Carlo, watchlist/portfolio/comparison and live-data dashboard work are substantially implemented.

It is **not yet evidence-grade enough** for the proposed research positioning, *An Evidence-Weighted Multi-Agent Framework for Explainable Financial Forecasting and Decision Support*, for five main reasons:

1. The modified colour-rule workbook cannot be used alone for time-series training because identifiers and calendar-quarter fields were removed.
2. Existing ML results do not use the modified 33-X schema and contain timing/leakage problems: fold-boundary label overlap, target clipping outside early folds, restated values, publication-date ignorance and provisional sentiment.
3. At least one frontend path still displays invented recommendation data by default/on API error.
4. Agent outputs are not yet strict, provenance-bearing contracts; confidence, evidence quality, completeness and prediction uncertainty are not cleanly separated.
5. Fresh-clone reproducibility is incomplete: dataset and production model provenance are outside the repo, dependencies/model revisions are not fully locked, and there is no CI/deployment contract.

The correct next step is **Phase 1 dataset reconstruction plus leakage-safe validation design**, before retraining models or redesigning agents.

---

## 1. Repository and system inventory

### Backend

- FastAPI monolith: `backend/app/main.py`.
- One large API router: `backend/app/api/router.py` (about 1,252 lines, 72 routes).
- Schemas: `backend/app/api/schemas.py`.
- Configuration: `backend/app/config.py`.
- Database setup: `backend/app/database.py`.
- ORM models: `backend/app/models/`.
- Business logic: `backend/app/services/`.
- Agents: `backend/app/services/agents/`.
- CORS origins are configuration-driven and gzip is enabled.
- No authentication/authorization layer was found. Watchlist and portfolio are therefore single-user/global.
- No API versioning or general rate limiting was found.
- Scheduler: APScheduler in `backend/app/services/scheduler_service.py`, enabled by default unless disabled. Multi-replica deployment would need scheduler ownership control.

### Frontend

- React/TypeScript/Vite application in `frontend-react/`.
- Fifteen tab components under `frontend-react/src/components/`.
- Axios client: `frontend-react/src/services/api.ts`, using same-origin `/api` paths.
- Legacy frontend still exists in `frontend/`; `backend/app/main.py` serves React `dist` first and silently falls back to legacy UI if the build is absent. This can mask a failed production build and creates duplicate maintenance/stale-content risk.

### Database

- SQLite by default through SQLAlchemy; `DATABASE_URL` can select another database, but no PostgreSQL driver is declared.
- No Alembic/versioned migrations. Schema creation is `create_all` plus one additive SQLite column migration.
- Local `data/fintech.db` integrity check passed; no foreign-key violations were found.
- Selected local counts at audit time: 4 companies, 106 financial statements, 35 structured-metric rows, 28 economic indicators, 19 market events, 5 documents, 609 document chunks, 9 orchestration runs, 63 agent traces, 15 prediction runs, 26 scenario runs, 12 recommendation reports, 0 watchlist items and 0 portfolio holdings.
- `data/fintech.db` and four upload files are tracked in Git despite ignore rules/README wording saying binary/runtime data is not versioned. Decide whether these are seed fixtures or runtime state; currently they are neither cleanly.

### External integrations found

- yfinance/Yahoo chart API and Yahoo Finance RSS: `historical_ingestion.py`, `market_intelligence.py`.
- FRED CSV (`fredgraph.csv`, no API key): `market_intelligence.py`.
- SEC EDGAR submissions/archives: mainly repair/evidence ingestion in `repair_service.py`, not yet a complete Company Facts statement pipeline.
- Hugging Face downloads for BGE embeddings and FinBERT ONNX files.
- Optional Gemini/CrewAI, configuration-dependent.

Missing/weak integration areas:

- No SEC Company Facts structured financials as primary statement source.
- No licensed market-data provider or price/volume history suitable for recommendation backtesting.
- No GDELT/news API beyond Yahoo RSS and manual/seeded events.
- No consistent retry/backoff/rate-limit/circuit-breaker layer.
- Provenance is uneven: not every record carries source URL/identifier, publication time, retrieval time, units, currency and data version.

---

## 2. Agent audit

| Agent/component | Status | Main limitation |
|---|---|---|
| Financial Analysis | Implemented | Deterministic weighted scoring from stored metrics |
| Economic Intelligence | Implemented, data-dependent | Stored indicators; confidence is coverage-based |
| Geopolitical Risk | Implemented, heuristic | Real events only by default; rule-based risk score |
| Industry Intelligence | Partial | Sector-ETF proxy and moat heuristic, not true industry fundamentals |
| Forecasting | Implemented, model-dependent | ML may be OOD-suppressed/unavailable; dataset/model provenance weak |
| Recommendation | Implemented, heuristic | Fixed weights/thresholds; no insufficient-evidence abstention |
| Explainability | Implemented | Strong attribution/counterfactuals; legacy reference-model explanation can confuse |
| Orchestrator | Implemented | Parallel execution, timeout/failure isolation, disagreement penalty |
| CrewAI/Gemini crew | Non-functional unless configured | Missing key/dependencies; deterministic agents remain system of record |

### Contract weakness

`AgentResult` in `backend/app/services/agents/base_agent.py` standardises ID/status/confidence/summary/data/error, but `data` is an untyped dictionary. There is no strict per-agent schema for:

- source references;
- units/currency;
- data timestamp/freshness;
- forecast cutoff;
- limitations;
- calibrated uncertainty;
- evidence quality versus data completeness versus model confidence.

These must be separated before FinIntel can credibly call itself evidence-weighted.

---

## 3. Forecasting, recommendation, SHAP, sentiment and RAG

### Forecasting

Implemented:

- Production profit-growth RandomForest path in `backend/app/services/ml_forecast.py`, with OOD detection/suppression, intervals, historical-performance disclosure and production-model SHAP when not suppressed.
- Revenue-growth, profit-up and current “distress” models in `backend/app/services/phase2_forecasts.py`.
- Classical prediction engine in `backend/app/services/prediction_engine.py` (Prophet/ARIMA/XGBoost/linear), with guards against one-point holdout wins.
- Training/evaluation scripts in `ml/`.

Problems:

- Current “distress” means next-quarter net income below zero. That is **loss risk**, not financial distress. Rename it or replace the label.
- Production artifact `backend/models/finance_best_model.pkl` is about 890 MiB locally, gitignored, and no repository training script/provenance record was found for it.
- Phase-2 artifacts lack dataset version/hash, training cutoff, feature-schema version, calibration and model-card metadata.
- `requirements.txt` pins scikit-learn 1.5.2 while the production model was trained under 1.9.1; pickle loading is version-sensitive.
- No model registry entry binds artifact checksum to dataset hash, code commit, library versions, hyperparameters and metrics.

### Recommendation

- Fixed weighted conviction and stance thresholds in `recommendation_agent.py`.
- Strategic recommendations in `recommendation_service.py`, optional Gemini summary.
- No abstention state when evidence is insufficient.
- No historical backtest with transaction costs, benchmark, drawdown or Sharpe ratio.
- Final stance still comes from the recommendation agent rather than a fully evidence-weighted decision policy.

### SHAP/explainability

Strong:

- Production-model SHAP in `ml_forecast.py`.
- Phase-2 SHAP in `phase2_forecasts.py`.
- Exact factor attribution and counterfactuals in `explainability_agent.py`.

Weak:

- `explainability_engine.py` fits a separate reference model and explicitly is not the production forecast model. If shown beside production SHAP without unmistakable labelling, users can be misled.
- No first-class SHAP summary plots/global-importance artifacts were found.

### Sentiment

- Live path uses ProsusAI FinBERT through quantized ONNX, lazy loading, batch inference and labelled lexicon fallback.
- Sample-seed events are excluded from ticker sentiment; empty state is reported honestly.
- Event category/severity remain keyword-based.
- Training sentiment is a provisional quarterly proxy, so live FinBERT input creates distribution-shift risk.

### RAG

Implemented in `rag_service.py` and `document_quality.py`:

- 700-character chunks with 120 overlap;
- BGE-small embeddings;
- BM25 + vector reciprocal-rank fusion;
- MMR diversity selection;
- ticker isolation;
- quarantine/sample exclusion;
- grounded citations and insufficient-evidence guardrail.

Gaps:

- ChromaDB code remains while production retrieval is SQLite-backed; choose one architecture.
- No cross-encoder reranker.
- Citation support is provenance/retrieval-based, not entailment-verified.
- Embedding/FinBERT model revisions are not pinned by commit/checksum.

---

## 4. Hardcoded, dummy, simulated and placeholder findings

### Critical

1. **Invented frontend recommendations can be displayed**
   - `frontend-react/src/components/RecommendationsTab.tsx`
   - `defaultRecs` contains invented priority scores, justifications and impact claims.
   - It is used when no report exists and in the API-error catch path.
   - This must be removed before any demo or paper claim.

2. **Dead invented explainability defaults**
   - `frontend-react/src/components/ExplainabilityTab.tsx`
   - Invented SHAP values, hashes, snippets and document names appear unused in rendering, but dead dummy code should be deleted.

### Controlled but risky

- `SAMPLE_SEED` events exist behind `FININTEL_ALLOW_SAMPLE_EVENTS`; production paths exclude them by default. Demo mode must never be enabled silently in production.
- Scheduler simulation endpoint is dry-run and does not persist simulated financials; naming/UI must not imply a real filing arrived.
- Impact coefficients are documented developer priors, not learned causal effects.
- Scenario multipliers are assumption-driven. Monte Carlo is better grounded but still not a forecast.
- Historical ingestion defaults missing sector/industry/country/currency/company name to Technology/Diversified/USA/USD/`{ticker} Corp`; these can silently contaminate metadata.
- `sample_data/` and legacy frontend sample scenarios increase audit/confusion surface.

---

## 5. Dataset audit

### Modified workbook

`Financial_Performance_Modified_Colour_Rules.xlsx`:

- Sheets: `Combined_Quarterly`, `Column_Roles`, `Methodology`, `README_Method`, `Checks`, `Cleaning_Log`.
- `Combined_Quarterly`: **47,692 data rows × 43 columns**.
- Header colours verified: **17 yellow, 16 green, 10 orange, 0 non-coloured**.
- X = 33 yellow+green columns; Y = 10 orange columns.
- No Ticker, SimFinId, Report Date, Publish Date, Restated Date, Quarter or Macro Quarter.

Conclusion: the modified workbook is a valid colour-rule view, but **not independently trainable** as a panel time-series dataset. Without ticker and macro quarter, rows cannot be grouped, lagged, purged, split chronologically or audited for target alignment.

`Size_Trailing` is yellow/X but sits after the orange block because it was originally last. Positional X/Y slicing would therefore be unsafe; select by name/role.

### Recovery source

`Financial_Performance_Final_ML_Ready.xlsx`:

- `Combined_Quarterly`: **47,692 rows × 82 columns**.
- Header colours: 39 non-coloured, 17 yellow, 16 green, 10 orange.
- All 43 retained columns were compared cell-by-cell with the modified workbook: **row order identical, 0 mismatches**.
- Identifiers/dates can therefore be recovered exactly by row position, then validated with a stable row key and `(Ticker, Macro Quarter)` uniqueness.

Earlier workbooks should not replace the final workbook as recovery source because row cleaning and target generation changed afterwards.

### Coverage and identifiers

From the final workbook:

- 3,648 unique tickers and 3,648 unique SimFinIds.
- No duplicate `(Ticker, Macro Quarter)`, `(Ticker, Fiscal Year, Fiscal Period)` or exact duplicate rows found.
- Currency is USD for all rows.
- Macro Quarter actually runs **2020-Q3 through 2025-Q2**, despite some documentation saying 2020-Q2–2025-Q4.
- Rows by macro year: 2020: 4,673; 2021: 10,053; 2022: 10,383; 2023: 10,127; 2024: 9,745; 2025: 2,711 (2,458 in Q1, only 253 in Q2).
- Report Date complete: 2020-07-31 to 2025-05-31.
- Publish Date: 47,684 non-null, range 2008-10-01 to 2026-05-06; median lag after report date 39 days; 38 rows publish before report date, extreme lag −4,382 days. Quarantine/verify anomalies.
- Restated Date: 47,684 non-null, range 2008-10-01 to 2026-06-05; 13,296 rows restated after publish date. Values therefore look latest/restated, not point-in-time originally reported.
- Sector/industry recovery is limited: only coarse `Type` exists, with Other 17,094 rows, Unknown 15,392, Manufacturing 9,583, Tech 4,617, Semiconductor 1,006. Unknown covers 1,564 tickers. No complete ticker-to-sector/industry mapping for 3,648 companies was found.
- Type was mapped from a NASDAQ screener accessed in 2026 according to Methodology; retrospective classification must be disclosed and has survivorship/coverage bias.

### Target availability and quality

Available rows:

- `Y_NetIncome_nextQ`: 44,023
- `Y_Revenue_nextQ`: 39,396
- `Y_GrossProfit_nextQ`: 34,671
- `Y_OperatingIncome_nextQ`: 44,022
- `Y_NetIncome_Growth_nextQ`: 43,988
- `Y_Revenue_Growth_nextQ`: 38,968
- `Y_Profit_Up_nextQ`: 44,023
- `Y_DividendsPaid_nextQ`: 15,285
- `Y_DividendsPaid_Growth_nextQ`: 14,358

Material anomalies:

- Next-quarter revenue ranges about −$901.1B to $900.7B; negative revenue at that scale needs unit/source verification.
- Uncapped growth targets explode when denominators are near zero or negative.
- Dividend targets retain sign/period-mixing problems and must remain a separate experiment.
- Mechanical target alignment is correct: `Y_NetIncome_nextQ` equals next row Net Income for all 44,023 available cases, each with a one-quarter macro gap.

### Missingness highlights

- Long Term Investments & Receivables: 77.0%
- Dividend growth target: 69.9%
- Dividend target: 68.0%
- Net Cash from Acquisitions & Divestitures: 67.9%
- Dividends Paid: 65.6%
- Research & Development: 51.0%
- Inventories: 45.5%
- Gross Profit/Cost of Revenue: 21.6% each
- Revenue: 10.9%

Missingness is unlikely to be random across company size/sector/reporting style; imputation must be fold-internal and missingness indicators should be evaluated.

---

## 6. Leakage and timing audit

### Size Category — exclude from model features

Methodology defines it from mean quarterly revenue over **all available quarters**. It is future-informed for historical rows. Keep only as a retrospective descriptor in the master dataset, never in `ml_features`.

### Size_Trailing — arithmetic verified, timing caveat remains

- Defined as expanding mean revenue through current quarter with fixed thresholds.
- Independently reconstructed from Ticker/Macro Quarter/Revenue: **100% match**.
- No future-quarter leakage in arithmetic.
- It includes current-quarter revenue, so it is available only after that statement is published. It must not be used for a forecast claimed to be made at quarter-end before filing.

### Sentiment — experimental only

- Only 9 unique values, one per macro quarter, identical for every company.
- Retrospective rule-based proxy with no article timestamps, ticker linkage, source IDs or publication cutoff.
- Exclude from headline models or retain only in a labelled ablation.
- Constant within quarter, so collinear with quarter/macro effects.

### Target clipping — recalculate inside folds

- Capped profit-growth thresholds −20.3558 / 17.3326 are 1st/99th percentiles through 2023-Q4.
- Acceptable only for a split beginning 2024-Q1; earlier walk-forward folds use future information to define targets.
- `ml/phase2_forecasting.py` clips revenue/EPS growth using whole-dataset quantiles before folding: direct preprocessing leakage.

### Fold-boundary label overlap — purge required

Existing splits use feature Macro Quarter. Training through 2021-Q4 includes next-quarter outcomes realised in 2022-Q1, while testing starts with 2022-Q1 feature rows. That is label-period overlap.

Required fix: split by target period/publication availability and purge/embargo at least one quarter at every boundary.

### Publication, restatement and macro timing

- Existing splits ignore Publish Date.
- Restated values may contain information unavailable at forecast time.
- Quarterly macro averages are assigned by report-date quarter; full-quarter CPI/fed funds/index averages are not known at quarter start and may not be fully known at filing publication.
- Every feature needs `available_date` logic relative to a declared forecast cutoff.

---

## 7. Existing ML evaluation validity

### `ml/phase2_forecasting.py`

Strengths:

- chronological expanding folds;
- imputation/encoding inside pipelines;
- ticker used for grouping/lags, not as categorical predictor;
- lag/rolling features generally current/past only;
- persistence/seasonal baselines, company-held-out evaluation, intervals and Brier score.

Validity problems:

- Does not use modified 33-X schema; includes discarded non-coloured fields and Type, excludes some retained columns.
- Fold-boundary label overlap.
- Global clipping for some targets; capped target thresholds unavailable in early folds.
- Persistence evaluated on a non-null subset while models use full test rows; comparisons are not always identical-row.
- Fold metrics are unweighted means despite different fold sizes.
- Distress label invalid as distress.
- Classification lacks precision/recall/F1/PR-AUC/confusion/calibration reporting.
- Company-held-out split is one random seed, unstratified, still boundary-overlapping.
- No publication/restatement/point-in-time handling.
- Raw skewed financial levels lack a declared transform/winsorisation/unit-anomaly policy.

### `ml/train_phase2_models.py`

- Trains on all rows, including incomplete 2025/restated data.
- No dataset version/hash, cutoff, calibration or model card.
- Distress artifact inherits invalid label.
- Not production-ready under the new evidence standard.

### Goal-file training scripts

- Stronger reporting exists in paper-capped training, but schema mismatch, boundary overlap, early-fold clipping leakage, sentiment proxy and restated values remain.
- Dividend corrected analysis appropriately separates dividends and audits sign issues, but still uses old schema/timing.

**Audit decision:** existing metrics are preliminary. Do not present them as modified-dataset or leakage-safe results. Re-run headline models after reconstruction.

---

## 8. Tests and builds actually run

### Backend tests

Command used the Finance goal venv with scheduler disabled:

```bash
PYTHONDONTWRITEBYTECODE=1 FININTEL_SCHEDULER_ENABLED=false \
NO_PROXY=localhost,127.0.0.1 no_proxy=localhost,127.0.0.1 \
~/workspace/goals/finance-project-dataset-and-ml-model-training/venv/bin/python \
-m unittest backend.tests.test_core_reliability -v
```

Result: **18 tests passed in 0.902s**.

Caveats:

- This was not a clean `requirements.txt` environment; goal venv versions are much newer.
- ChromaDB/CrewAI/LangChain missing there; Chroma failures degrade to SQLite with repeated warnings.
- `datetime.utcnow()` deprecation warnings present.
- Directly running the test file would miss later test classes because `unittest.main()` appears before them; module invocation discovers all 18.

### Frontend

```bash
cd frontend-react
npm run build
npm run lint
```

- Build passed: 2,534 modules transformed.
- JS bundle 813.74 kB, 236.24 kB gzip; Vite chunk-size warning.
- Lint passed with **35 warnings, 0 errors**, including unused placeholder explainability data and React effect/dependency warnings.
- Build regenerated ignored `dist/` files only; working tree remained clean before this audit.

### Coverage gaps

No maintained automated coverage for:

- API contracts across 72 endpoints;
- frontend unit/component/accessibility/E2E;
- data schema/duplicate/date/leakage tests;
- ML temporal/company-held-out/calibration regression tests;
- agent contracts/timeouts/failure injection;
- real FinBERT/embedding/SEC/FRED/Yahoo/Gemini/CrewAI integration fixtures;
- SHAP against saved production artifacts;
- migrations/concurrency/backup/Postgres;
- deployment/security/auth;
- CI.

---

## 9. Reproducibility blockers

1. Training workbook is outside the repo; ML scripts require `FININTEL_DATASET_XLSX` pointing elsewhere.
2. Production model has no repo training script or provenance manifest.
3. Model artifacts are gitignored; fresh clone has no production models.
4. Python dependencies are mostly pinned but not locked; LightGBM/SciPy are used without direct declaration; tokenizers/huggingface-hub unpinned; no Python version/lockfile.
5. Runtime, ML-training, dev and test dependencies are mixed in one requirements file.
6. Hugging Face model revisions/checksums are not pinned.
7. Frontend has `package-lock.json`, but no Node/npm `engines`; supported path should be documented `npm ci` with a Node version.
8. No Dockerfile/Compose/deployment manifest/CI workflow/readiness contract was found.
9. `.env.example` omits several variables code reads.
10. Scheduler defaults on, which is risky for tests/replicas/fresh starts.

---

## 10. Priority risk register

| Priority | Risk | Required action |
|---|---|---|
| P0 | Invented recommendations displayed by default/on error | Remove dummy path; show honest empty/error state |
| P0 | Modified workbook lacks identifiers/time | Reconstruct master/features/targets from final workbook |
| P0 | Leakage/timing invalidates headline metrics | Purge boundaries, fold-internal clipping, availability dates, exclude Size Category/sentiment from headline X |
| P0 | Distress label is only next-quarter loss | Rename to loss risk or build validated distress label |
| P1 | Agent confidence/provenance contracts weak | Strict schemas, freshness, units, limitations, separate uncertainty |
| P1 | Recommendation cannot abstain | Evidence gates and insufficient-evidence state |
| P1 | Model/dataset provenance absent | Versioned manifests, hashes, model cards, registry |
| P1 | Fresh clone cannot reproduce training/inference | Locked deps, dataset/model delivery path, CI, smoke test |
| P2 | Legacy frontend/sample paths in production serving | Archive/remove after confirming no dependency |
| P2 | SQLite RAG vs ChromaDB dual path | Choose one retrieval architecture |
| P2 | No auth/user isolation | Add before treating portfolio/watchlist as product features |
| P2 | Router monolith | Split by domain during agent/API redesign, not as a cosmetic rewrite |

---

## 11. Recommended implementation plan

### Phase 1 — Audit and dataset reconstruction

Deliverables:

- This `PROJECT_AUDIT.md`.
- `data_audit.md`
- `dataset_dictionary.md`
- `data_cleaning.py`
- `feature_engineering.py`
- `target_generation.py`
- Versioned outputs:
  - `master_financial_dataset`
  - `ml_features`
  - `ml_targets`
- Automated data-quality and leakage tests.

Reconstruction rules:

1. Use `Financial_Performance_Final_ML_Ready.xlsx` as recovery source; never overwrite either workbook.
2. Recover identifiers/dates by exact row alignment; materialise `row_key`; validate `(Ticker, Macro Quarter)` uniqueness and retained-column equality.
3. Master dataset includes Ticker, SimFinId, Report/Publish/Restated dates, Fiscal Year/Period, Macro Quarter, currency, coarse Type, financial/macro fields, targets, source and quality flags.
4. Add `forecast_cutoff_date`, `feature_available_date`, `target_period`, `target_available_date`, `is_restated`, `source_file`, `source_sheet`.
5. `ml_features` contains only information available by declared cutoff. Exclude identifiers as predictors, Size Category, provisional sentiment from headline features, all Y columns and future/restated values.
6. `ml_targets` preserves uncapped targets; capped variants are generated with thresholds learned inside each training fold.
7. Quarantine publish-date anomalies and unit anomalies; do not silently repair them.
8. Treat 2025-Q1/Q2 as incomplete/maturity-limited, not a clean full-year test.
9. Keep dividends separate: payer classification plus amount regression after sign/period audit.
10. Rename current distress output to next-quarter loss probability until a defensible distress label exists.

**Approval gate:** dataset schema, forecast cutoff definition, target definitions and split/purge policy.

### Phase 2 — Feature engineering and validation

- Ratios: current, quick if inputs valid, debt-to-equity, margins, ROA, ROE, cash-flow ratios.
- Growth: QoQ/YoY revenue and profit, rolling 4-quarter statistics, earnings volatility.
- Sector-relative features only after sector coverage/point-in-time limitations are handled.
- All transforms, clipping, imputation, scaling and sector statistics fitted inside training folds.
- Leakage tests: no feature timestamp after cutoff; no target-derived columns in X; no full-history aggregates; boundary purge verified.

**Approval gate:** feature list and leakage-test results.

### Phase 3 — Model training and selection

Targets in priority order:

1. Next-quarter Net Income
2. Next-quarter Net Income Growth, capped and uncapped
3. Next-quarter Revenue
4. Next-quarter Profit Up/Down, calibrated probability
5. Next-quarter Gross Profit
6. Next-quarter Operating Income

Dividend forecasting separate. Distress only after label validation.

Models:

- Regression: CatBoost, XGBoost, HistGradientBoosting, Random Forest, Ridge/ElasticNet; LightGBM optional.
- Classification: CatBoost, XGBoost, Logistic Regression.
- Chronological validation plus company-held-out evaluation.
- Initial split train through 2023-Q4, validate 2024, test 2025 only subject to completeness/publication maturity; add purged walk-forward folds.
- Metrics: MAE, RMSE, R², directional accuracy, zero-growth and historical-average baselines on identical rows; classification precision/recall/F1/ROC-AUC/PR-AUC/confusion/Brier/calibration.
- Breakdowns by period, sector/Type, size and seen/unseen companies.
- SHAP from actual selected artifacts; global importance, summary plots, individual explanations and uncertainty.

**Approval gate:** model selection evidence and model cards before production replacement.

### Phase 4 — Real-world API integrations

- SEC EDGAR Company Facts/submissions as primary filings/financials.
- FRED API for macro series with release/vintage timestamps.
- Licensed market/news providers evaluated for reliability, coverage, licensing, rate limits, freshness and cost.
- GDELT for event discovery, not as sole evidence.
- Every record retains source, URL/ID, ticker mapping, publication/retrieval timestamps, period, units, currency and version.
- Rate limiting, retries/backoff, caching, validation, dedupe, attribution, structured errors and fallback.

**Approval gate:** provider choices, licensing/cost and API-key handling.

### Phase 5 — Agent architecture

Implement separated Financial Data, Market Data, News/Event, Document/RAG, ML Forecasting, Financial Health, Scenario/Risk, Explainability and Recommendation/Consensus agents under a supervisor.

Requirements:

- strict input/output JSON schemas;
- parallel independent fetching, dependent-task planning;
- timeouts/retries/fallbacks/traces;
- disagreement detection;
- provenance and freshness validation before recommendation influence;
- one shared financial-metric calculation library;
- no retraining during ordinary queries.

**Approval gate:** agent contracts and orchestration design.

### Phase 6 — Recommendation, risk and explainability

- Evidence-weighted recommendation with abstention.
- Separate model confidence, evidence quality, completeness and prediction uncertainty.
- Scenario shocks with documented assumptions; Monte Carlo only with validated parameters.
- Backtesting only after licensed price history exists, including costs, benchmark, drawdown and Sharpe.
- No causal event claims without a research design supporting them.

**Approval gate:** recommendation policy and abstention thresholds.

### Phase 7 — Frontend, testing and deployment

- Remove all dummy/default financial content; honest loading/empty/stale/error states.
- Display health, history, forecasts/intervals, news/sentiment, events, scenarios, SHAP, agent status, citations and rationale from backend only.
- API/agent/RAG/data/ML/frontend/E2E/deployment tests and CI.
- Locked dependencies, migrations, readiness checks, deployment manifests, backup/restore and fresh-clone smoke test.

**Approval gate:** release readiness and deployment target.

---

## 12. Immediate decision needed

Before modifying the existing system, approve or revise:

1. Phase 1 reconstruction from `Financial_Performance_Final_ML_Ready.xlsx` as recovery source.
2. Forecast cutoff definition: prediction made after current-quarter filing publication, not at quarter-end.
3. Headline feature policy: exclude `Size Category` and provisional sentiment; allow verified `Size_Trailing` only when available by cutoff.
4. Split policy: target-period/publication-aware splits with at least one-quarter purge; 2025 treated as maturity-limited.
5. Rename current distress model to next-quarter loss probability until a real distress label is validated.
6. Remove frontend dummy recommendations/dead explainability defaults as the first code fix after audit approval.

No Phase 2+ architectural change should start until these decisions are approved.
