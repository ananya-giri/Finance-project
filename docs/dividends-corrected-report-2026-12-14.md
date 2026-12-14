# Dividend forecasting data fix + OOD feature ranges (Phase 1)

Date: 2026-12-14. Dataset: `Financial_Performance_Final_ML_Ready.xlsx`
(47,692 rows, read-only; repo/DB/paper untouched).
Script: `run_dividends_corrected.py` in this directory. Seed 42.

## 1. Sign-convention audit

`Y_DividendsPaid_nextQ` is not an independent column: per
`add_y_dividends_paid_2026-11-26.py` it is the same ticker's
`Dividends Paid` value at Macro Quarter t+1, copied verbatim (no sign
transformation). So the sign question is entirely about the source
`Dividends Paid` column.

| column | non-null | negative | zero | positive |
|---|---|---|---|---|
| Dividends Paid (source) | 16,405 | 15,534 | 652 | 219 |
| Y_DividendsPaid_nextQ (raw) | 15,285 | 14,554 | 526 | 205 |

Evidence that the positives are sign errors, not a second convention:

- The dominant convention is unambiguous: dividends paid are a cash
  outflow recorded negative (15,534 of
  16,405 source values).
- 219 positive source rows across
  133 tickers; 128 tickers show
  BOTH signs in different quarters and only 5 ticker(s)
  are positive-only. A genuine alternative convention (e.g. a data vendor
  reporting some filers positive) would be consistent per ticker, not flip
  quarter to quarter.
- Neighbouring quarters of the same ticker are overwhelmingly negative:
  of positive rows with a previous-quarter value,
  175/198 are preceded by a
  negative dividend; of those with a next-quarter value,
  146/153 are followed by one.
  The positive is an isolated flip inside a negative series.
- Magnitudes are dividend-scale but systematically LARGER than a normal
  quarter: median ratio to the ticker's median |negative| quarterly
  dividend is 2.09x
  (IQR 0.87–3.06;
  only 29% within 0.5x–2x).
  Median positive value $29.7M vs median
  |negative| $21.6M.
- Many positives look like ANNUAL/YTD cumulative totals recorded positive,
  not quarterly amounts with a flipped sign: the median ratio of a positive
  value to the same ticker's same-calendar-year sum of |negative| quarterly
  dividends is 1.00
  (57% within 0.8–1.25x of the full-year
  total), and 66% of positives fall in Q4. E.g. PEP/EPD/MPLX
  Q4 positives are ~3–3.6x their normal quarterly dividend
  (`audit_largest_positive_dividends.csv`). A minority are reversal pairs:
  38 positives have a near-equal opposite-sign value the
  previous quarter (IIIN: -$30.13B then +$30.10B, vs a usual ~$0.58M).
- Positives occur in every year {'2020': 31, '2021': 57, '2022': 39, '2023': 45, '2024': 44, '2025': 3}, i.e. scattered
  source noise, not a one-off regime change.
- Example (IIIN): [('2020-Q3', -578000000.0), ('2020-Q4', -29551.0), ('2021-Q1', -30130970449.0), ('2021-Q2', 30100288000.0), ('2021-Q3', -582000.0), ('2021-Q4', -39410.0), ('2022-Q1', -39953590.0), ('2022-Q2', -585000.0), ('2022-Q3', -584000.0), ('2022-Q4', -39501000.0), ('2023-Q1', -584000.0), ('2023-Q2', -583000.0), ('2023-Q3', -584000.0), ('2023-Q4', -49191000.0), ('2024-Q1', -584000.0), ('2024-Q2', -584000.0), ('2024-Q3', -583000.0), ('2024-Q4', -20014000.0), ('2025-Q1', -582000.0)] — the +$30.1B quarter sits between
  negative quarters and is far above the ticker's usual scale; that row
  may additionally be a magnitude/data error, not only a sign error
  (see `audit_largest_positive_dividends.csv`).

Verdict: positive `Dividends Paid` values are source-data errors, not a
second convention — sign is inconsistent within ticker and positives sit
inside negative series. Two error types are mixed together: (i) sign
flips / reversal pairs, and (ii) annual/YTD cumulative totals recorded
positive (mostly Q4). abs() fixes the sign for both but does NOT fix the
period-mixing in type (ii): those rows' amounts are up to ~4x a quarterly
dividend. That is why flagged rows are kept visible and a variant
excluding them is reported below; for production training they should be
excluded or replaced with the true quarterly value, not merely abs()-ed.
Note also: the dataset now has 82 columns including
`Y_DividendsPaid_Growth_nextQ` (14,358 non-null, range -1 to 1,999,998) —
that growth column inherits the sign/period errors and should not be
used as a target until regenerated from the corrected amount.

## 2. Corrected target

`Y_DividendsPaidAmount_nextQ = abs(Y_DividendsPaid_nextQ)` — the amount
paid next quarter, always >= 0. Justification: the economically
meaningful quantity is the amount; the raw target mixed two signs for the
same quantity, so a model/persistence forecast of -X against an actual +X
was charged 2X error for a correct magnitude. Rows whose source value was
positive (205 of 15,285) are flagged
(`dividend_sign_corrected`), not dropped, so the sample is identical to
the raw-target run and real dividend payers are not censored. Persistence
is likewise `abs(current Dividends Paid)`, missing -> 0 (same disclosed
convention as the raw run). Features, folds, hyperparameters unchanged
from `train_finance_model_paper_capped.py`; RandomForest/Ridge skipped.

## 3. Re-evaluation (3 walk-forward folds, same as before)

Walk-forward means:

| model | MAE | RMSE | R2 |
|---|---|---|---|
| Persistence (baseline) | $24.0M | $193.9M | 0.781 |
| XGBoost | $69.5M | $335.2M | 0.343 |
| LightGBM | $104.6M | $379.9M | 0.128 |

Per fold:

| fold | model | n_train | n_test | MAE | RMSE | R2 |
|---|---|---|---|---|---|---|
| 1 | Persistence (baseline) | 4,878 | 3,383 | $23.3M | $151.5M | 0.846 |
| 1 | XGBoost | 4,878 | 3,383 | $76.3M | $324.1M | 0.295 |
| 1 | LightGBM | 4,878 | 3,383 | $124.8M | $425.4M | -0.215 |
| 2 | Persistence (baseline) | 8,261 | 3,488 | $23.6M | $198.8M | 0.773 |
| 2 | XGBoost | 8,261 | 3,488 | $67.4M | $345.7M | 0.312 |
| 2 | LightGBM | 8,261 | 3,488 | $98.2M | $376.5M | 0.184 |
| 3 | Persistence (baseline) | 11,749 | 3,536 | $25.0M | $231.3M | 0.726 |
| 3 | XGBoost | 11,749 | 3,536 | $64.9M | $335.8M | 0.422 |
| 3 | LightGBM | 11,749 | 3,536 | $90.7M | $337.8M | 0.415 |

Diebold–Mariano, final fold, XGBoost vs persistence (squared errors):
statistic 0.976, p = 0.3292 (n = 3,536).

Previous raw-target run for comparison: persistence MAE $27.4M / R2 0.719;
XGBoost MAE $70.3M / R2 0.344; DM p = 0.384. Note the corrected target is
a different scale (amounts >= 0), so MAE/R2 are not directly comparable
number-for-number; the comparison that matters is model vs persistence
within each version. Sensitivity (final fold, sign-corrected test rows
excluded) is in `dividends_corrected_finalfold_excl_corrected.csv`.

Variant B (sign-corrected rows excluded from train and test; means):
| LightGBM | $74.4M | $222.2M | 0.694 |
| Persistence (baseline) | $21.4M | $176.3M | 0.812 |
| XGBoost | $60.3M | $286.4M | 0.504 |

Plain reading: dividends remain sticky and persistence is the number to
beat in every variant; no dividend-forecasting skill claim beyond what
the DM test supports.

## 4. OOD training feature ranges

`feature_ranges.json`: min, p1, p25, median, p75, p99, max, mean, std and
missing count for the 29 numeric ML features
(`ml_forecast.py` NUMERIC_FEATURES), computed over all 47,692 dataset
rows. Example: `Share market index` training max is 5907.04
(p99 5907.04); the live input of 7,182.78 noted earlier is above
the training max, i.e. out-of-distribution. The backend can load this
JSON to flag/warn on live inputs outside [min, max] (hard OOD) or beyond
[p1, p99] (soft OOD).

## Files

- `dividends_corrected_results.csv` — per-fold MAE/RMSE/R2
- `dividends_corrected_summary.csv` — walk-forward means +/- 95% CI
- `dividends_corrected_dm.csv` — DM test, final fold
- `dividends_corrected_finalfold_excl_corrected.csv` — sensitivity (final fold, test rows only)
- `dividends_corrected_excl_flagged_results.csv` / `_summary.csv` — variant B, flagged rows excluded from train+test
- `audit_all_positive_dividend_rows.csv`, `audit_largest_positive_dividends.csv`
- `feature_ranges.json`
- `run_dividends_corrected.py` — the script that produced all of the above
