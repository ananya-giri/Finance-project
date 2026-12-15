# FinIntel Dataset Dictionary — v1_2026-12-15

## Dataset roles

| Dataset | Purpose | May be used as model input? |
|---|---|---|
| `master_financial_dataset` | Complete recovered historical records, provenance and quality flags | No, contains targets and unsafe fields |
| `ml_features` | Audit metadata plus information available by forecast cutoff | Only predictive candidate columns |
| `ml_targets` | Future outcomes and target timing | Training/evaluation labels only |

## Key and timing fields

| Field | Meaning | Predictor? |
|---|---|---|
| `row_key` | `Ticker|Macro Quarter` stable join key | No |
| `Ticker`, `SimFinId` | Company identifiers for grouping/audit | No |
| `Macro Quarter` | Calendar quarter assigned to the record | Split/grouping only |
| `Report Date` | Financial period report date | No |
| `Publish Date` | Statement publication date | Timing only |
| `Restated Date` | Latest restatement date in source | Timing/quality only |
| `macro_available_date` | Macro quarter end + 45 days | Timing only |
| `feature_available_date` | Latest required feature availability date | Timing only |
| `forecast_cutoff_date` | Earliest defensible forecast date | Timing only |
| `target_period` | Next macro quarter | Split only |
| `target_available_date` | Next-quarter statement publish date when gap is one quarter | Evaluation timing only |
| `is_point_in_time_reliable` | No restated-after-publish or publish-before-report flag | Quality gate |
| `quality_flags` | Semicolon-separated data-quality flags | Quality gate |

## Raw headline features

Thirty-one yellow+green columns remain after excluding full-history Size Category and provisional sentiment:

- Fiscal Year, Fiscal Period
- Inflation Rate (%), Interest Rate (%), Share market index
- Total Current/Noncurrent Assets
- Total Current/Noncurrent Liabilities
- Total Equity
- Net Cash from Operating Activities
- Net Cash from Acquisitions & Divestitures
- Net Cash from Investing Activities
- Dividends Paid
- Size_Trailing (leakage-fixed)
- Sixteen green income-statement columns from Revenue through Net Income (Common)

`Size_Trailing` is valid only at/after the forecast cutoff because it includes current-quarter revenue.

## Engineered candidate features

| Field | Definition |
|---|---|
| `eng_current_ratio` | Total Current Assets / Total Current Liabilities |
| `eng_debt_to_equity` | (Current + Noncurrent Liabilities) / Total Equity |
| `eng_gross_margin` | Gross Profit / Revenue |
| `eng_operating_margin` | Operating Income / Revenue |
| `eng_net_margin` | Net Income / Revenue |
| `eng_roa` | Net Income / (Current + Noncurrent Assets) |
| `eng_roe` | Net Income / Total Equity |
| `eng_ocf_margin` | Operating Cash Flow / Revenue |
| `eng_ocf_to_net_income` | Operating Cash Flow / Net Income |
| `eng_revenue_growth_qoq` | Revenue versus prior quarter |
| `eng_revenue_growth_yoy` | Revenue versus four quarters earlier |
| `eng_net_income_growth_qoq` | Net Income versus prior quarter |
| `eng_revenue_roll4_mean` | Trailing four-quarter mean revenue including current |
| `eng_revenue_vs_roll4_mean` | Revenue / trailing four-quarter mean |
| `eng_revenue_growth_roll4_mean` | Trailing mean QoQ revenue growth |
| `eng_net_margin_roll4_std` | Trailing net-margin volatility |
| `eng_earnings_volatility_roll4` | Trailing Net Income standard deviation |

All lag/rolling calculations are grouped by ticker and use current/past rows only.

## Targets

| Field | Meaning |
|---|---|
| `Y_NetIncome_nextQ` | Next-quarter Net Income |
| `Y_Revenue_nextQ` | Next-quarter Revenue |
| `Y_GrossProfit_nextQ` | Next-quarter Gross Profit |
| `Y_OperatingIncome_nextQ` | Next-quarter Operating Income |
| `Y_NetIncome_Growth_nextQ` | Uncapped next-quarter Net Income growth |
| `Y_NetIncome_Growth_nextQ_Capped` | Workbook capped growth; provenance only for early folds |
| `Y_Revenue_Growth_nextQ` | Next-quarter Revenue growth |
| `Y_Profit_Up_nextQ` | Whether next-quarter Net Income increases |
| `Y_DividendsPaid_nextQ` | Signed next-quarter Dividends Paid |
| `Y_DividendsPaid_Growth_nextQ` | Signed dividend growth; separate experiment only |
| `next_quarter_loss` | Next-quarter Net Income below zero; not distress |
| `dividend_payer_nextQ` | Absolute next-quarter dividends greater than zero |
| `Y_DividendsPaid_abs_nextQ` | Absolute next-quarter dividend amount |

## Excluded from headline features

- `Size Category...`: full-history future information.
- `Market Sentiment (0-1)`: retrospective provisional proxy.
- Ticker/SimFinId: grouping only, never memorised predictors.
- Type: coarse, incomplete and retrospective; analysis breakdown only until validated.
- All Y/target columns.
- Non-coloured financial fields remain in master for audit/future approved feature work, but are not headline colour-rule features.
