# FinIntel Roadmap Checklist Verification

## Phase 1 — Dataset
- [x] Original dataset identifiers/dates restored by exact row alignment
- [x] Feature/target separation approved: orange Y, yellow+green X
- [x] Leakage checks and feature engineering implemented
- [x] Cleaned dataset, manifest and data dictionary reviewed

## Phase 2 — ML
- [x] Baseline models trained first
- [x] CatBoost, XGBoost, HistGradientBoosting compared; RandomForest/LightGBM/Ridge included where protocol allowed
- [x] Chronological purged and company-held-out results reviewed
- [x] Models selected separately per target
- [x] Candidate artifacts, metadata/checksums and SHAP explanations saved
- [!] Level models do not beat persistence; distress model not trained without valid distress labels

## Phase 3 — Live data
- [x] SEC EDGAR submissions/Company Facts configured and live-verified
- [x] FRED configured; CSV fallback live-verified, API vintage metadata needs FRED_API_KEY
- [x] Market-price source configured: Stooq daily OHLCV for research/demo
- [!] Stooq is not a licensed institutional feed; licensed provider still required for backtesting/redistribution
- [x] News/event source configured: GDELT discovery
- [!] GDELT live requests currently rate-limited; connector returns unavailable honestly
- [x] Timestamps, provenance, cache, retry and data-quality guardrails implemented

## Phase 4 — Agents
- [x] Strict evidence-agent input/output contracts finalised
- [x] Financial, market and news data-fetching agents integrated
- [x] ML agent integrated with live SEC/FRED feature construction
- [x] Financial health agent integrated
- [x] Production RAG injected into supervisor with ticker isolation
- [x] Scenario/risk and explainability agents integrated
- [x] Supervisor and recommendation consensus connected with abstention

## Phase 5 — Product
- [x] Evidence agents connected to dashboard
- [x] Error, stale/missing-data and abstention states implemented
- [x] Cross-company isolation and concurrency tests added
- [x] End-to-end supervisor tests added
- [!] Visual screenshot QA and licensed-data backtesting remain

## Phase 6 — Research
- [x] Experimental configurations and results recorded
- [x] Architecture/checklist documentation updated
- [x] Limitations reported honestly
- [x] Research paper revised with verified roadmap results
- [!] Paper compile requires sn-jnl.cls/Overleaf; co-author/affiliation confirmation remains
- [!] CI workflow and SHAP PNG remain local-only due GitHub connector permission/binary limits

## Architecture
```mermaid
flowchart TD
  SEC[SEC EDGAR] --> Financial[Financial Data Agent]
  FRED[FRED] --> Market[Market Data Agent]
  Stooq[Stooq prices] --> Market
  GDELT[GDELT] --> News[News/Event Agent]
  Docs[Verified documents] --> RAG[Document/RAG Agent]
  SEC --> Features[Live feature builder]
  FRED --> Features
  Features --> ML[ML Forecasting Agent]
  Financial --> Health[Financial Health Agent]
  ML --> Scenario[Scenario/Risk Agent]
  SHAP[SHAP artifacts] --> Explain[Explainability Agent]
  Financial --> Supervisor[Evidence Supervisor]
  Market --> Supervisor
  News --> Supervisor
  RAG --> Supervisor
  ML --> Supervisor
  Health --> Supervisor
  Scenario --> Supervisor
  Explain --> Supervisor
  Supervisor --> Recommendation[Recommendation / Abstention]
  Recommendation --> UI[Evidence Agents Dashboard]
```
