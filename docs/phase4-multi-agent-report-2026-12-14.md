# FinIntel Phase 4 — Multi-Agent Architecture (2026-12-14)

## What changed

- **True parallel Phase 1**: Financial, Economic, Geopolitical and Industry
  agents now run concurrently (ThreadPool, isolated DB session per agent,
  shared blackboard), with a 30s per-agent timeout. One agent failing or
  timing out yields a FAILED result for that agent only; the run status
  becomes PARTIAL instead of silently claiming completion. Live AAPL:
  Phase 1 wall time 55ms vs ~160ms summed agent time.
- **Evidence-based confidence**: fixed constants (0.88–0.96) replaced by
  `evidence_confidence(coverage × quality)` with a stated basis per agent,
  e.g. economic 25/28 indicators live → 0.88; forecasting 4/5 baseline
  inputs + ML suppressed → 0.69. Every result carries `confidence_basis`.
- **Industry agent rebuilt data-driven**: hardcoded sector CAGR (11.5% tech)
  and moat scores deleted. Sector growth is the stored sector-ETF proxy
  (labelled a market proxy, not revenue CAGR); moat is a disclosed
  heuristic from the company's gross/operating margin, ROE and FCF margin
  (25 pts each). Missing inputs → UNRATED/UNKNOWN with lower confidence.
- **Geopolitical agent**: sample seed events no longer drive the risk index
  (they had maxed it at the old 95 cap; GRI now 49.0 from 2 real events,
  cap corrected to 100).
- **Forecasting agent**: base growth uses historical CAGR blended with the
  capped sector proxy; no proxy → historical only, disclosed. The
  artificial 3% growth floor was removed.
- **Consensus with disagreement**: each agent emits a directional signal;
  the orchestrator reports the confidence-weighted mean, disagreement
  (weighted std), failed agents, and an adjusted conviction =
  base × evidence quality × (1 − 0.35·disagreement) × failure penalty.
  Exposed in the API (`consensus`, `phase1_parallel_ms`).
- Explainability no longer invents verified source counts; recommendation
  treats missing industry evidence as neutral 50, disclosed.

## Live verification (AAPL, 2026-12-14)

- All 7 agents COMPLETED, stance **BUY**, base conviction 73.8,
  **adjusted conviction 63.6** (disagreement 0.27, mean agent confidence
  0.90). This supersedes the Phase 1 figure of 70.7: the difference is
  sample events removed from GRI, proxy-based industry growth, and the
  disagreement/evidence adjustment — not a data change.
- 14 regression tests pass (added evidence-confidence and consensus
  penalty tests); frontend build passes.

## Limits

- Agents remain deterministic/rule-based specialists, not LLM agents;
  CrewAI/Gemini path is still optional and needs a configured API key.
- Recommendation agent spends most wall time on RAG embedding-model
  loading (~2s warm, longer cold).
- Signal mapping per agent is a disclosed heuristic, not learned weights;
  calibrating consensus weights against outcomes needs labelled history.
