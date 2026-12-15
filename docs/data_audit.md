# FinIntel Data Audit — Phase 1 Reconstruction

**Dataset version:** `v1_2026-12-15`  
**Generated:** 2026-12-15  
**Original workbooks:** not overwritten.

## Inputs

- Recovery source: `Financial_Performance_Final_ML_Ready.xlsx`
- Colour-rule view: `Financial_Performance_Modified_Colour_Rules.xlsx`
- Alignment check: 47,692 rows, 43 retained columns, **0 cell mismatches**
- Recovered coverage: 3,648 tickers, Macro Quarter 2020-Q3 to 2025-Q2

The modified workbook alone is not trainable as a panel dataset because it has no ticker or calendar-quarter identifier. Identifiers and dates were recovered by exact row alignment from the final workbook and validated through `row_key = Ticker|Macro Quarter` uniqueness.

## Outputs

Generated under `data/processed/v1_2026-12-15/`:

- `master_financial_dataset.csv.gz` — 47,692 rows × 100 columns
- `ml_features.csv.gz` — 47,692 rows × 62 columns, including audit metadata and 48 predictive candidate columns
- `ml_targets.csv.gz` — 47,692 rows × 23 columns
- `manifest.json` — source/output hashes, counts, policy and quality summary

Large CSV outputs are gitignored and regenerated with:

```bash
cd ml
FININTEL_DATASET_XLSX=/path/Financial_Performance_Final_ML_Ready.xlsx \
FININTEL_MODIFIED_XLSX=/path/Financial_Performance_Modified_Colour_Rules.xlsx \
python reconstruct_dataset.py --version v1_2026-12-15
```

## Forecast timing policy

A forecast is defined as made only after current-quarter information is available:

```text
forecast_cutoff_date = max(Publish Date, macro quarter end + 45 days)
```

The 45-day macro lag is a conservative availability assumption for full-quarter macro averages. It must be replaced by series-specific release/vintage timestamps when FRED integration is implemented.

## Feature policy

Headline predictive candidates are the yellow+green colour-rule X columns, excluding:

- `Size Category...` — calculated from mean revenue over all quarters, therefore future-informed.
- `Market Sentiment (0-1)` — retrospective provisional quarterly proxy, experimental only.

That leaves 31 raw headline features. Seventeen leakage-safe engineered candidates are added, for 48 predictive candidate columns. Identifiers, dates, Type and quality flags are audit/grouping metadata, not predictors.

Engineered candidates use current/past rows only: current ratio, debt-to-equity, margins, ROA, ROE, operating-cash-flow ratios, QoQ/YoY growth, rolling revenue statistics, rolling margin volatility and earnings volatility.

Quick ratio is **not** generated from headline X because cash/receivables/inventory are outside the colour-rule feature set. Sector-relative features are deferred because sector/industry coverage is incomplete and Type is retrospective/coarse.

## Target policy

Original orange targets are preserved. Added fields:

- `target_period`
- `target_available_date`
- `target_next_row_gap_quarters`
- `next_quarter_loss` — loss risk only, **not financial distress**
- `dividend_payer_nextQ`
- `Y_DividendsPaid_abs_nextQ`

Capped targets for modelling must be regenerated with thresholds learned inside each training fold using `fold_capped_target`. The workbook's capped column is preserved for provenance but is not leakage-safe for early walk-forward folds.

Splits must purge label overlap. `purged_time_split` removes training rows whose target period reaches the test window.

## Quality findings retained as flags

| Flag | Rows |
|---|---:|
| Publish date before report date | 38 |
| Publish date missing | 8 |
| Restated after publish | 13,296 |
| Negative revenue | 220 |
| Negative next-quarter revenue | 201 |
| Incomplete 2025 period | 2,711 |
| Point-in-time reliable | 34,386 |

No questionable values were silently repaired. Restated rows are flagged because latest/restated financials may not equal values available at the original forecast date.

## Remaining limitations

- True sector/industry history is unavailable; only coarse retrospective Type exists.
- Point-in-time originally reported values are not recovered; restatement risk remains.
- Macro release timing uses a conservative fixed lag, not vintage data.
- Dividend sign/period mixing remains; dividend forecasting stays separate.
- 2025-Q1/Q2 are incomplete/maturity-limited and are not a clean full-year test.
- Existing model metrics remain preliminary and must be rerun under this dataset/split policy in Phase 3.
