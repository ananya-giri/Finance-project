# FinIntel Phase 8 — Frontend/UX Dashboards (2026-12-14)

## What was wrong

- Dashboard chart was hardcoded sample data (2021–2025 "estimates")
  with an invented "+12.4% YoY" badge; status cards claimed ChromaDB
  indexing, "8 CrewAI" agents, and scheduler "Active" even when off.
- Orchestration tab displayed simulated log lines with invented numbers
  (VaR −3.42%, Fed Funds 4.75%, 1,260 records) and discarded the real
  API response.
- Metrics tab fell back to invented quarterly figures and default
  card values ($119.5B revenue etc.) when data was missing.
- Scheduler tab claimed simulated ingestion queued auto-retraining.

## What changed

- **Dashboard is live**: annual revenue/profit chart from stored
  statements (actuals only, empty state when none), RAG index status
  and chunk count, scheduler on/off honestly, latest agent run stance
  and conviction, FinBERT sentiment card, ML forecast card (suppression
  stated plainly), CrewAI configuration status with missing pieces.
  Launchpad now links orchestration, scenarios/Monte Carlo, impact,
  explainability and multilingual chat.
- **Orchestration tab shows the real run**: stance, adjusted
  conviction, status, total/parallel timings, executive summary,
  consensus (weighted signal, disagreement, base→adjusted conviction,
  failures), per-agent status/confidence/basis/summary, and actual
  inter-agent messages. Errors surface instead of fake success.
- **Metrics tab**: no sample fallback; missing values read
  "unavailable".
- **Scheduler tab**: simulation described as dry-run; failure stated.

## Verification

- API field names checked against live responses before wiring
  (rag status, sentiment, ml-forecast, crewai status, metrics).
- Frontend build passes; 17 backend regression tests pass.
- No backend changes in this phase.

## Limits

- No browser screenshot verification was done in this environment;
  visual check still recommended before demo.
- Other tabs (Recommendations, Explainability) still use older layouts;
  they consume real APIs but could surface Phase 7 counterfactuals
  more prominently in a later polish pass.
