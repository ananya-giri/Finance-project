# FinIntel Feature Validation — Phase 2

**Dataset:** `v1_2026-12-15`

## Decision summary

- Candidate features profiled: **48**
- Model features after exclusions: **47**
- Infinite values: **0**
- Constant features: **0**
- Decision counts: `{'keep': 35, 'keep_with_clipping': 7, 'optional': 5, 'exclude': 1}`

## Excluded

- `Fiscal Year`: time index; numeric use encourages extrapolation into unseen years. `Fiscal Period` remains for seasonality.

## Optional high-missingness features

- `Net Cash from Acquisitions & Divestitures`
- `Dividends Paid`
- `Research & Development`
- `Abnormal Gains (Losses)`

These remain candidates only with missing indicators and Phase 3 ablation. Missingness may reflect reporting style/company type, so silent zero-filling is prohibited.

## Extreme-ratio handling

Margins, leverage, cash-flow ratios and growth features contain extreme values from near-zero or negative denominators. They are retained only through training-fold quantile clipping. Monetary levels additionally use signed-log compression. No clipping, imputation, scaling or encoding statistic is learned from validation/test rows.

## Redundancy

25 numeric pairs have absolute correlation at least 0.95, concentrated in income-statement levels. They are not automatically dropped because differences between pretax/continuing/net/common income can carry information; linear models must use regularisation and Phase 3 must run feature-group ablation.

## Purged folds

| Requested train end | Actual train feature max | Train target max | Test | Train rows | Test rows | Overlap |
|---|---|---|---|---:|---:|---|
| 2021-Q4 | 2021-Q3 | 2021-Q4 | 2022-Q1–2022-Q4 | 12166 | 10383 | False |
| 2022-Q4 | 2022-Q3 | 2022-Q4 | 2023-Q1–2023-Q4 | 22557 | 10127 | False |
| 2023-Q4 | 2023-Q3 | 2023-Q4 | 2024-Q1–2024-Q4 | 32806 | 9745 | False |

## Preprocessing verification

- Fit scope: training fold only
- Train transformed shape: [32806, 91]
- Test transformed shape: [9745, 91]
- Train finite: True
- Test finite: True

## Deferred features

- Quick ratio: required cash/receivables/inventory inputs are outside headline colour-rule X.
- Sector-relative features: sector/industry coverage is incomplete and Type is retrospective/coarse.
- Real sentiment: provisional proxy remains excluded until timestamped news sentiment is validated.

## Phase 3 gate

Approve the 47-feature model set, optional-feature ablation policy, purged folds and fold-internal preprocessing before model training.
