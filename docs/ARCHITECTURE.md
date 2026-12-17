# FinIntel Architecture

## Layers

```
React SPA (frontend-react)
  -> typed API client (src/services/api.ts)
FastAPI (backend/app/main.py)
  -> middleware: gzip, CORS (explicit origins from env)
  -> router (backend/app/api/router.py) — thin HTTP layer, schemas in api/schemas.py
Services (backend/app/services) — all business logic
  agents/        seven specialist agents + orchestrator (parallel phase 1)
  rag_service    hybrid BM25 + vector retrieval, ticker isolation
  ml_forecast / phase2_forecasts   models, intervals, OOD suppression, SHAP
  impact_assessment, monte_carlo, scenario_analysis
  sentiment_service (FinBERT), chat_service, portfolio_service
  market_intelligence, document_ingestion/quality, scheduler_service
Models (backend/app/models) — SQLAlchemy, one module per aggregate
Database — SQLite by default; DATABASE_URL switches to Postgres
```

Rules that keep it clean:

- The router validates and delegates; it contains no business logic.
- Services never import the router or schemas; agents communicate through
  `AgentContext` and explicit `context_handoffs` / persisted traces,
  not unlogged direct calls.
- Recommendations target corporate financial performance improvement and
  risk mitigation (margin, capital structure, cash conversion, ROIC,
  supply-chain resilience) — never equity Buy/Sell/Hold trading calls.
- Every run exposes its RAG retrieval lineage (`rag_pipeline`), step-by-step
  `context_handoffs`, `scored_risks`, `performance_recommendations`, and
  downloadable JSON/PDF reports (`reporting_service`).
- Every external input (news, filings, indicators) is labelled with its
  source and verification state; sample/demo data is excluded by default.
- Forecasts and explanations share one OOD guard: suppressed, never
  extrapolated silently.
- Configuration is environment-driven (`backend/app/config.py`); secrets
  live in `backend/.env`, never in code or git.

## Scaling path

Current shape is a modular monolith — the right size for one team and one
database. Scale in this order, only when measured:

1. **Database**: set `DATABASE_URL` to Postgres; models are plain
   SQLAlchemy. Add indexes on `(ticker, created_at)` for run/event tables
   as they grow.
2. **Stateless API**: the backend holds no session state; run multiple
   uvicorn workers/replicas behind a load balancer. Keep the scheduler in
   exactly one replica (`FININTEL_SCHEDULER_ENABLED`).
3. **Background work**: ingestion, indexing and retraining move from the
   in-process scheduler to a queue (e.g. Redis + worker) when job volume
   or duration grows; service functions already take a DB session and are
   queue-ready.
4. **Retrieval**: SQLite chunk search is fine at thousands of chunks.
   Beyond that, move vectors to pgvector/Qdrant behind `rag_service`
   (callers use its search API only).
5. **Models**: artifacts are files loaded lazily; serve from object
   storage with versioned names when multiple replicas need them.
6. **Caching**: indicator/news reads are the hot path; add a short-TTL
   cache in `market_intelligence` before adding infrastructure.

## Deliberate non-goals (for now)

- No microservices: network boundaries would cost more than they save at
  this scale.
- No auth/multi-tenancy yet: watchlist/holdings are single-user tables;
  add a user foreign key + auth middleware when accounts are introduced.
- Optional LLM narration (CrewAI/Gemini) is isolated behind
  `crewai_orchestrator` and never required for core flows.
