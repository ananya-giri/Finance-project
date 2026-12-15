# FinIntel Model Comparison — Roadmap Phase 2 / Model Training

**Dataset:** `v1_2026-12-15`  
**Evaluation:** purged chronological folds testing 2022, 2023 and 2024; 2025 excluded from headline testing due incomplete coverage/publication maturity.  
**Features:** 47 approved model features; preprocessing fitted inside each training fold.

## Executive gate result

**Partial pass. Do not promote level forecasts to production.**

- Profit-growth and profit-direction models beat simple baselines modestly.
- Revenue-growth models improve R²/direction but do **not** beat zero-growth MAE.
- Net income, revenue, gross profit and operating income level models do **not** beat persistence MAE. Persistence remains the honest level baseline.
- Company-held-out performance is materially weaker for profit growth, showing limited unseen-company generalisation.

## Regression summary, mean across folds

| Target | Best model by MAE | Model MAE | Baseline | Baseline MAE | Beats baseline? |
|---|---|---:|---|---:|---|
| Net Income | RandomForest | $150.2M | Persistence | $118.0M | No |
| Profit Growth | CatBoost | 1.431 | Zero growth | 1.465 | Yes, modest |
| Revenue | XGBoost | $479.6M | Persistence | $190.8M | No |
| Gross Profit | XGBoost | $297.9M | Persistence | $133.4M | No |
| Operating Income | XGBoost | $164.9M | Persistence | $87.6M | No |
| Revenue Growth | XGBoost | 0.250 | Zero growth | 0.226 | No on MAE |

Profit-growth CatBoost: RMSE 3.558, R² 0.053, directional accuracy 58.6%. HistGradientBoosting is nearly tied on MAE at 1.433.

Revenue-growth XGBoost has R² 0.155 and directional accuracy 62.8%, but zero-growth still has lower MAE because many revenue changes are small.

Level-model failure is informative: predicting signed-log levels across companies of vastly different scale is inferior to carrying forward the current value. A future iteration should predict change/ratio relative to current value and reconstruct levels, then compare against persistence on identical rows.

## Profit-direction classification

Mean across folds, calibrated HistGradientBoosting:

- Precision 0.608
- Recall 0.623
- F1 0.615
- ROC-AUC 0.658
- PR-AUC 0.663
- Accuracy 0.607
- Brier 0.228, better than base-rate 0.250

Calibration was Platt scaling fitted on the final four quarters of each training fold, never on test data. Calibration slightly improved Brier score.

## Company-held-out evaluation

HistGradientBoosting, 2024 test rows from held-out tickers:

- Profit growth MAE 1.531, R² 0.090, direction 59.8%
- Revenue growth MAE 0.179, R² 0.192, direction 63.3%
- Level targets remain scale-sensitive and should not be promoted without beating persistence in the same held-out protocol.

## Feature ablation, profit growth fold 3

| Variant | Features | MAE | R² | Direction |
|---|---:|---:|---:|---:|
| Full | 47 | 1.439 | 0.087 | 57.4% |
| No optional high-missing | 42 | 1.464 | 0.045 | 56.0% |
| Raw only | 30 | 1.460 | 0.058 | 57.5% |

Engineered and optional features help in fold 3, but this is one fold and must not be over-claimed.

## SHAP

SHAP was generated from the actual CatBoost profit-growth pipeline on 1,000 fold-3 test rows. Top mean absolute SHAP features include YoY revenue growth, continuing-operations income, adjusted pretax income, net income, abnormal gains, ROA and missingness indicators for dividends/R&D.

Artifacts:

- `ml/phase3_results/shap_profit_growth_importance.csv`
- `ml/phase3_results/shap_profit_growth_summary.png`

## Candidate artifacts

Versioned candidate artifacts and checksums are under `backend/models/phase3/` with `metadata.json`. They are exposed through isolated Phase 3 inference endpoints and are **not** production replacements.

The net-income RandomForest artifact is about 360 MB, which is itself a deployment concern.

## Protocol limitations

- To control runtime on limited CPU, RandomForest/LightGBM/CatBoost were fully compared on net income and profit growth; secondary targets compared Ridge, HistGradientBoosting and XGBoost across all folds.
- Profit-growth fold-3 RandomForest/LightGBM were skipped in the fast completion protocol; their fold-1/2 results remain in the checkpoint.
- Classification compared LogisticRegression and HistGradientBoosting with calibration; CatBoost/XGBoost classifiers were not completed in the fast protocol.
- Restated values remain in training data; point-in-time reliability breakdown is reported separately.
- No distress model was trained because a defensible distress label does not yet exist.
- Dividend forecasting remains a separate experiment.

## Roadmap gate decision

Proceed to real-world data integration only with this limitation carried forward: FinIntel may use profit-growth/profit-direction signals cautiously, must retain persistence for level forecasts, and must abstain or disclose uncertainty when model evidence is weak.
