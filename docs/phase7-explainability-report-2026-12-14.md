# FinIntel Phase 7 — Explainable AI Improvement (2026-12-14)

## What changed

- **Exact factor attribution**: the Explainability Agent now uses the
  recommendation agent's actual component scores and weights.
  Contributions sum to the conviction index; the faithfulness gap is
  reported (live AAPL: total 73.83 pts, gap 0.03 from rounding).
  Each factor shows score, weight, contribution and sensitivity
  (conviction pts per +10 factor score).
- **Computed counterfactuals**: templated triggers ("yields below
  3.75%…", "tariffs >15%") replaced by arithmetic from stance
  thresholds. Live AAPL BUY at 73.8: upgrade to STRONG_BUY needs
  +6.2 conviction pts; no single factor can do it alone (financial
  score would need +20.7, beyond its headroom) — stated with
  feasibility per factor. Downgrade threshold computed the same way.
- **No invented causal text**: default operating margin 28%, ROE 30%,
  10Y 4.25%, fed funds 4.85%, "East Asia near-shoring" and "high
  switching costs" narratives removed. Causal chain uses actual
  values or states "unavailable".
- **SHAP for Phase 2 models**: `GET /api/explainability/phase2/{model}/{ticker}`
  for revenue_growth / profit_up / distress. Same OOD suppression as
  forecasts; contributions grouped to original features; base +
  contributions reconstruct model output with reported gap.

## Verification

- Live orchestration AAPL: BUY, adjusted conviction 63.6 (unchanged),
  attribution gap 0.03 pts, counterfactuals computed.
- Phase 2 SHAP on production inputs: correctly suppressed (S&P input
  out of training range). Positive path verified on a DB copy with
  S&P forced to 5000 (test copy only): revenue-growth base 0.167,
  output 0.037, gap 0.0; distress log-odds −2.21, gap 0.0, top
  drivers eng_roa/eng_op_margin negative (lower distress), liabilities
  positive — directionally sensible.
- 17 regression tests pass; frontend build passes.

## Limits

- Attribution explains the weighted-score recommendation, whose weights
  are design choices, not learned importances.
- SHAP values explain model output for one input; not causal effects.
- Counterfactuals are single-factor arithmetic; joint changes and
  real-world feasibility of moving a factor are out of scope.
