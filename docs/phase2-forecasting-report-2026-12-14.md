# FinIntel Phase 2 — Forecasting Improvements (2026-12-14)

Script: `ml/phase2_forecasting.py` (seed 42, same 3 expanding walk-forward
folds as Phase 1/paper). Results: `ml/phase2_results/*.csv`.
Final models: `ml/train_phase2_models.py` → `backend/models/phase2_*.pkl`
(gitignored artifacts), served by `backend/app/services/phase2_forecasts.py`
at `GET /api/predictions/phase2/{revenue_growth|profit_up|distress}/{ticker}`.

## Feature engineering (19 new features, leakage-checked)

Revenue growth QoQ/YoY, net-income growth QoQ, net/operating/gross margin,
ROE, ROA, debt-to-equity, current ratio, quick ratio, EPS + EPS growth,
FCF + FCF growth, OCF margin, rolling 4Q revenue-growth mean, rolling
net-margin std, revenue vs rolling mean. All use current/past quarters
only; no `Y_`/`target_` column is a feature (asserted in code).

Ablation (profit growth): HistGB base features MAE 1.440 / R² 0.031 →
engineered MAE 1.423 / R² 0.044. XGBoost 1.534 → 1.492. Engineered
features help, modestly.

## Model comparison — profit growth (3-fold means)

| Model | MAE | RMSE | R² | Direction |
|---|---|---|---|---|
| HistGradientBoosting | **1.423** | 3.521 | 0.044 | 57.0% |
| CatBoost | 1.428 | **3.498** | **0.057** | 59.3% |
| RandomForest | 1.448 | 3.525 | 0.042 | **60.8%** |
| XGBoost | 1.492 | 3.541 | 0.033 | 59.3% |
| LightGBM | 1.495 | 3.525 | 0.042 | 59.2% |
| ExtraTrees | 1.548 | 3.595 | 0.003 | 56.8% |
| Zero-growth guess | 1.454 | — | −0.001 | — |
| Persistence (carry growth) | 2.220 | 4.348 | −0.465 | 48.9% |
| Seasonal naive | 2.219 | 4.355 | −0.493 | 48.3% |
| Ridge | 8.689 | 12.409 | −23.5 | 52.1% (fold-1 blow-up again) |

Honest reading: HistGB/CatBoost beat the zero-growth guess on MAE by only
~2%. The production RandomForest remains competitive (best direction) and
is kept; no swap is justified by this evidence.

## New targets

- **Revenue growth** — HistGB MAE 0.314, R² 0.191, direction 57.8%;
  CatBoost near-identical. But zero-growth MAE is 0.275 (lower): the model
  adds R²/direction signal, not MAE accuracy. Retained with that disclosure.
- **EPS growth** — rejected. Persistence MAE 8.80 beats every model
  (CatBoost 9.99 best model), direction ~47%. Target is too noisy
  (near-zero EPS denominators). Not shipped.
- **Profitability trend** (net income up next Q) — HistGB classifier
  AUC 0.689, accuracy 62.7% vs ~51% base rate. Retained as a probability.
- **Distress/loss risk** (next-Q net income < 0) — AUC 0.932,
  accuracy 85.8%, Brier 0.102 vs 0.249 base rate. Strongest Phase 2 model.

## Reliability

- Prediction intervals from walk-forward residuals (fold-2 → fold-3):
  80% interval covered **79.4%**, 95% covered **94.9%** — well calibrated,
  but wide (95% width ≈ 13.8 growth units). Now returned by
  `GET /api/predictions/ml-forecast/{ticker}` with historical performance,
  and shown in the Predictions tab. The tab's invented benchmark table
  (R² 0.93) and fake trajectory chart were removed.
- OOD suppression from Phase 1 applies to all Phase 2 models too
  (live AAPL currently suppressed: S&P 500 above training range).

## Generalisation

- Industry (final fold, HistGB): MAE 1.32–1.43 across
  Manufacturing/Other/Semiconductor/Tech; Unknown-sector rows worst (1.65).
- Company-level: trained on 80% of tickers, tested on held-out 20%
  (2024+): HistGB MAE 1.540, R² 0.028, direction 58.4% vs persistence
  2.356. Generalises to unseen companies, weaker than seen-company folds.

## Not done / limits

- Production profit model not retrained on engineered features (evidence
  gain ~2% MAE; would need live history feature parity + SHAP rework).
  Candidate for a later phase with a proper champion/challenger test.
- Quick ratio is imputed live (inventory split not in metrics table).
- CatBoost added to requirements; artifacts are gitignored like the RF.
