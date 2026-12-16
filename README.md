# FinIntel

Agentic, multilingual financial-intelligence platform: seven specialist
agents, hybrid retrieval over verified documents, forecasting with
calibrated intervals, impact assessment, Monte Carlo scenarios, ranked
recommendations, exact explanations, portfolio/watchlist tooling and
same-language chat — one API, one database, one React frontend.

Design and scaling notes: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## What it does

- **Multi-agent analysis** — financial, economic, geopolitical and
  industry agents run in parallel (timeouts, failure isolation), then
  forecasting, recommendation and explainability; consensus reports
  disagreement and an adjusted conviction.
- **Evidence** — documents are verified/quarantined by content, indexed
  with SHA-256 integrity, and searched with hybrid BM25 + vector
  retrieval; ticker isolation is enforced, citations travel with answers.
- **Forecasting** — model zoo benchmarked walk-forward against
  zero-growth/persistence baselines; revenue-growth, profit-trend and
  distress models; calibrated prediction intervals; out-of-distribution
  inputs suppress forecasts instead of extrapolating.
- **Sentiment** — FinBERT on real news (lexicon only as labelled
  fallback), wired into classification and the ML feature.
- **Impact & scenarios** — quantified per-event impact with confidence
  (documented prior coefficients), mechanism shocks, and Monte Carlo
  outcome percentiles.
- **Explainability** — exact factor attribution summing to conviction,
  computed counterfactuals, SHAP for the production models.
- **Multilingual chat** — 18-language detection, same-language grounded
  answers (full templates EN/HI/ES/FR/DE), voice via Web Speech.
- **Portfolio** — watchlist, holdings with concentration (HHI) and
  weighted signals, company comparison, automated markdown reports.

Honest limits are documented in `docs/phase*-report-2026-12-14.md`:
forecasting skill is weak (distress prediction is the strong model),
impact coefficients are priors not causal estimates, and the optional
CrewAI/Gemini narration layer needs an API key and is unverified live.

## Run locally

```bash
pip install -r requirements.txt
python -m uvicorn backend.app.main:app --reload --port 8000
```

```bash
cd frontend-react
npm install
npm run dev        # development UI
npm run build      # production build (served by the backend if present)
```

## Configuration (environment)

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | SQLAlchemy URL (default: local SQLite `data/fintech.db`) |
| `FININTEL_SCHEDULER_ENABLED` | Background monitoring jobs on/off |
| `FININTEL_ALLOW_SAMPLE_EVENTS` | Demo seed events (default off; never live data) |
| `FININTEL_CORS_ORIGINS` | Comma-separated browser origins allowed to call the API |
| `GOOGLE_API_KEY` | Optional Gemini narration (backend/.env; never commit) |
| `GEMINI_MODEL` | Gemini model name |

Model artifacts (`backend/models/*.pkl`) and the binary database are
local-only: never commit or push `data/fintech.db`, `data/chroma_db/`
or uploaded filing texts. A fresh clone reports ML unavailable
honestly until models are trained/copied
(`ml/train_phase2_models.py`) and the production corpus is rebuilt
locally — exact cleanup + SEC-ingest commands, prerequisites and
verification counts are in
[docs/production-data-rebuild.md](docs/production-data-rebuild.md).

## Tests

```bash
python -m unittest backend.tests.test_core_reliability
cd frontend-react && npm run build
```

## Layout

```
backend/app/
  api/        FastAPI router + schemas (thin HTTP layer)
  services/   business logic (agents/, RAG, forecasting, impact, ...)
  models/     SQLAlchemy models
  config.py   environment-driven configuration
frontend-react/src/
  components/ one tab component per feature area
  services/   typed API client
ml/           offline training/evaluation scripts and results
docs/         architecture + dated evaluation reports
```
