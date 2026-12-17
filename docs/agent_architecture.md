# FinIntel Agent Architecture — Roadmap Phase 4

## RAG + Agentic Context-Passing Pipeline
Both `EvidenceSupervisor` (`POST /api/agents/evidence-weighted/{ticker}`) and `OrchestratorAgent` (`POST /api/orchestration/run`) implement a two-layer RAG + Agentic pipeline:
1. **RAG Layer**: Historical filings, transcripts, risk reports, and `.pptx` status reports -> extraction & verification -> chunking -> `BAAI/bge-small-en-v1.5` embeddings -> ChromaDB + SQLite Hybrid Index -> **RAG QA Tool**.
2. **Agentic Context-Passing Layer**: Specialist agents pass explicit context payloads step-by-step (`context_handoffs`), feeding into Risk Scoring (`scored_risks`), Corporate Financial Performance Improvement & Mitigation (`performance_recommendations`, replacing stock Buy/Sell/Hold calls), Explainability, and JSON/PDF Reporting (`GET /api/reports/multi-agent/{run_id}/json` and `/pdf`).

## Strict output contract
Every agent returns `evidence-agent-v1`:
- agent, ticker, status
- directional signal (-1 to +1) or null
- evidence quality
- data completeness
- prediction uncertainty
- data freshness
- source references with provenance
- results
- limitations
- error
- completion timestamp

Confidence is not a single unexplained number. Evidence quality, completeness and uncertainty remain separate.

## Agents
1. Financial Data — SEC Company Facts + submissions
2. Market Data — FRED macro/index series
3. News/Event — GDELT discovery; unavailable on rate limit, never fabricated
4. Document Intelligence/RAG — adapter contract; requires RAG search callable injection
5. ML Forecasting — Phase 3 candidate profit-growth/profit-up only when feature row supplied; level models excluded because persistence wins
6. Financial Health — ratios from latest SEC facts
7. Scenario/Risk — documented assumption shocks, not causal estimates
8. Explainability — global SHAP importance from actual profit-growth pipeline
9. Recommendation/Consensus — evidence-weighted signal, disagreement check, abstention

## Abstention rules
Recommendation returns `INSUFFICIENT_EVIDENCE` when:
- fewer than two directional agents are usable, or
- mean completeness < 0.35, or
- mean evidence quality < 0.35, or
- directional disagreement range > 1.2

## Live smoke check
AAPL run on 2026-12-15: partial status, no schema validation errors. Financial data, market data, financial health and explainability succeeded. GDELT was rate-limited/unavailable. RAG callable was not injected. ML feature row was not supplied. Recommendation correctly abstained with only one usable directional agent.

## Remaining gaps
- Inject production RAG search into supervisor and verify citations
- Build live feature-row construction from SEC facts for ML agent
- Add prediction intervals and calibrated profit-up artifact
- Add persistent agent traces for evidence supervisor
- Licensed market/news provider for price, volume and backtesting
- Replace legacy orchestrator only after frontend consumes evidence contract and regression tests pass

## Gate decision
Roadmap Phase 5 product/frontend work may proceed against the evidence contract, but recommendation must remain abstention-capable and must not present candidate ML or GDELT discovery as verified investment evidence.
