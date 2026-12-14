# FinIntel Phase 5 — Data-Driven Scenarios + Monte Carlo (2026-12-14)

## Elasticity estimation (ml/phase5_elasticities.py)

Within-company demeaned panel regressions on 36k company-quarters
(winsorised/clipped targets):

- Revenue growth: R² 0.064. Lagged growth coefficient **−0.24**
  (mean reversion, t=−47.7). Interest-rate and inflation changes have
  *positive* coefficients (+0.019, +0.030) — nominal revenue grows in
  inflationary/tightening periods in this sample. That is confounding,
  not a causal demand elasticity, so these coefficients were **not**
  substituted into the scenario shock formulas; doing so would claim
  rate hikes raise revenue. The scenario engine keeps its disclosed
  mechanism assumptions.
- Operating margin change: R² 0.018; lagged growth −0.069.
- Net income growth: R² 0.001 — macro changes explain almost nothing;
  S&P log change coefficient +1.26 (t=2.7) is the only notable signal.
- Volatilities for simulation: median company quarterly revenue-growth
  std **0.141**, operating-margin std **0.061**, growth/margin-change
  correlation **0.377**.

## Monte Carlo (backend/app/services/monte_carlo.py)

- Correlated normal growth + margin-change shocks, mean reversion −0.24,
  seeded (reproducible), optional first-year revenue shock overlay.
- Parameters from the company's own quarterly history when ≥4 growth
  observations exist, else dataset medians; source stated in response.
- API: `POST /api/scenarios/monte-carlo`; panel added to Scenarios tab.
- Output: final revenue/profit percentiles (p5–p95), year marks,
  probability revenue ends below start.

Live AAPL (12 quarters, 10,000 paths, seed 42): mean growth 4.77%/qtr,
volatility 18.7% (company history, 6 observations — seasonal quarters
inflate both, disclosed in the response note). Final quarterly revenue
p5 $65.6B / p50 $164.7B / p95 $380.0B; probability below start 25.2%.
With a −15% first-year shock: p50 $145.9B, probability below start 32.6%.

## Impact coefficients

The FR-024–027 impact engine coefficients remain documented priors.
Phase 5 evidence (macro regressions above) does not identify causal
event-type effects — the dataset has no event labels — so recalibrating
them from this data would be false precision. They stay labelled priors
until labelled event/outcome data exists.

## Limits

- Normal shocks understate fat tails; quarterly seasonality is not
  modelled explicitly.
- Percentiles are simulation spread under stated assumptions, not
  forecast confidence intervals.
- 15 regression tests pass; frontend build passes.
