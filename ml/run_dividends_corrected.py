"""
FinIntel Phase 1: dividend sign-convention audit + corrected-target
re-evaluation + OOD training feature ranges. 2026-12-14.

Reads the ML-ready dataset (read-only) from $FININTEL_DATASET_XLSX, else
../Financial_Performance_Final_ML_Ready.xlsx relative to this file.
Writes only into this directory.
Models/folds/hyperparameters identical to train_finance_model_paper_capped.py
(3 expanding walk-forward folds, seed 42, same 29 numeric + 2 categorical
features), RandomForest and Ridge skipped (speed; Ridge fold-1 blow-up
already documented). No bootstrap.
"""
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

HERE = Path(__file__).resolve().parent
DATA = Path(os.getenv("FININTEL_DATASET_XLSX", HERE.parent / "Financial_Performance_Final_ML_Ready.xlsx"))
SEED = 42
NUMERIC_FEATURES = [  # identical to ml_forecast.py NUMERIC_FEATURES / capped script
    "Inflation Rate (%)", "Interest Rate (%)", "Share market index",
    "Shares (Basic)", "Cash, Cash Equivalents & Short Term Investments",
    "Accounts & Notes Receivable", "Inventories", "Total Current Assets",
    "Property, Plant & Equipment, Net", "Total Assets",
    "Total Current Liabilities", "Long Term Debt", "Total Liabilities",
    "Total Equity", "Net Cash from Operating Activities",
    "Net Cash from Investing Activities", "Net Cash from Financing Activities",
    "Revenue", "Cost of Revenue", "Gross Profit", "Operating Expenses",
    "Selling, General & Administrative", "Research & Development",
    "Operating Income (Loss)", "Interest Expense, Net",
    "Pretax Income (Loss)", "Income Tax (Expense) Benefit, Net",
    "Net Income", "Market Sentiment (0-1)",
]
CATEGORICAL_FEATURES = ["Type (Tech/Manufacturing/Semiconductor)",
                        "Size_Trailing (leakage-fixed)"]
FOLDS = [("2021-Q4", "2022-Q1", "2022-Q4"),
         ("2022-Q4", "2023-Q1", "2023-Q4"),
         ("2023-Q4", "2024-Q1", None)]


def metrics(y, p):
    from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
    return {"MAE": mean_absolute_error(y, p),
            "RMSE": mean_squared_error(y, p) ** 0.5,
            "R2": r2_score(y, p)}


def diebold_mariano(e1, e2):
    d = np.asarray(e1, float) ** 2 - np.asarray(e2, float) ** 2
    n = len(d); d_mean = d.mean()
    lag = max(1, int(n ** (1 / 3)))
    var = np.var(d, ddof=1)
    for k in range(1, lag + 1):
        var += 2 * (1 - k / (lag + 1)) * np.mean((d[k:] - d_mean) * (d[:-k] - d_mean))
    var /= n
    if var <= 0:
        return float("nan"), float("nan")
    s = d_mean / np.sqrt(var)
    return float(s), float(2 * (1 - stats.norm.cdf(abs(s))))


def sign_counts(s):
    s = s.dropna()
    return {"non_null": int(len(s)), "negative": int((s < 0).sum()),
            "zero": int((s == 0).sum()), "positive": int((s > 0).sum())}


def main():
    df = pd.read_excel(DATA, sheet_name="Combined_Quarterly")
    print(f"dataset {df.shape}")
    div_cols = [c for c in df.columns if "dividend" in c.lower()]
    print("dividend columns:", div_cols)

    # ---------- (1) sign-convention audit ----------
    src, y = df["Dividends Paid"], df["Y_DividendsPaid_nextQ"]
    audit = {"source_DividendsPaid": sign_counts(src), "Y_raw": sign_counts(y)}

    d = df.sort_values(["Ticker", "Macro Quarter"]).copy()
    d["prev_div"] = d.groupby("Ticker")["Dividends Paid"].shift(1)
    d["next_div"] = d.groupby("Ticker")["Dividends Paid"].shift(-1)
    pos = d[d["Dividends Paid"] > 0].copy()
    audit["positive_source_rows"] = int(len(pos))
    audit["positive_source_tickers"] = int(pos["Ticker"].nunique())
    # tickers that ever show both signs
    g = d.dropna(subset=["Dividends Paid"]).groupby("Ticker")["Dividends Paid"]
    both = g.apply(lambda s: (s > 0).any() and (s < 0).any())
    only_pos = g.apply(lambda s: (s > 0).any() and not (s < 0).any())
    audit["tickers_both_signs"] = int(both.sum())
    audit["tickers_positive_only"] = int(only_pos.sum())
    audit["tickers_with_any_dividend_value"] = int(g.ngroups)
    # neighbourhood of positive rows: sign of adjacent quarters (same ticker)
    for col in ["prev_div", "next_div"]:
        s = pos[col].dropna()
        audit[f"positive_rows_{col}"] = {"available": int(len(s)),
            "negative": int((s < 0).sum()), "zero": int((s == 0).sum()),
            "positive": int((s > 0).sum())}
    # magnitude sanity: |positive| vs ticker's median |negative| dividend
    med_neg = (d[d["Dividends Paid"] < 0].groupby("Ticker")["Dividends Paid"]
               .apply(lambda s: s.abs().median()))
    pos["ticker_median_abs_negative"] = pos["Ticker"].map(med_neg)
    ratio = (pos["Dividends Paid"] / pos["ticker_median_abs_negative"]).dropna()
    audit["pos_magnitude_vs_ticker_median_abs_negative"] = {
        "n_with_negative_history": int(len(ratio)),
        "median_ratio": float(ratio.median()),
        "p25_ratio": float(ratio.quantile(.25)), "p75_ratio": float(ratio.quantile(.75)),
        "share_within_0.5x_to_2x": float(((ratio >= .5) & (ratio <= 2)).mean())}
    # quarter distribution of positives (source error would cluster?)
    audit["positive_by_year"] = (pos["Macro Quarter"].astype(str).str[:4]
                                 .value_counts().sort_index().to_dict())
    audit["positive_magnitude_usd"] = {
        "median": float(pos["Dividends Paid"].median()),
        "max": float(pos["Dividends Paid"].max()),
        "sum": float(pos["Dividends Paid"].sum())}
    audit["negative_magnitude_usd"] = {
        "median_abs": float(src[src < 0].abs().median()),
        "max_abs": float(src[src < 0].abs().max())}
    # does a positive value duplicate the abs of another quarter (restatement)?
    iiin = d[d["Ticker"] == "IIIN"][["Macro Quarter", "Dividends Paid"]]
    audit["IIIN_series"] = [(str(q), None if pd.isna(v) else float(v))
                            for q, v in iiin.itertuples(index=False)]
    # largest positive rows, for eyeballing
    top = pos.nlargest(10, "Dividends Paid")[
        ["Ticker", "Macro Quarter", "Dividends Paid", "prev_div", "next_div",
         "ticker_median_abs_negative"]]
    top.to_csv(HERE / "audit_largest_positive_dividends.csv", index=False)
    pos[["Ticker", "Macro Quarter", "Dividends Paid", "prev_div", "next_div",
         "ticker_median_abs_negative"]].to_csv(
        HERE / "audit_all_positive_dividend_rows.csv", index=False)
    print(json.dumps(audit, indent=1, default=str))

    # ---------- (2) corrected target ----------
    # Amount paid next quarter: dividends are a cash outflow; the economically
    # meaningful quantity is the amount. abs() maps the dominant negative
    # convention and the anomalous positives onto one scale. Rows whose
    # source value was positive are flagged, not dropped (dropping would
    # censor real dividend payers and change the sample vs the raw run).
    df["Y_DividendsPaidAmount_nextQ"] = y.abs()
    df["dividend_sign_corrected"] = (y > 0).astype(int)  # NaN -> 0; only used where Y present
    n_corr = int(((y > 0)).sum())
    print(f"corrected target rows: {df['Y_DividendsPaidAmount_nextQ'].notna().sum()}, "
          f"sign-corrected: {n_corr}")

    # ---------- (3) re-evaluation, same folds ----------
    from sklearn.compose import ColumnTransformer
    from sklearn.impute import SimpleImputer
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import OneHotEncoder, StandardScaler
    from xgboost import XGBRegressor
    from lightgbm import LGBMRegressor

    def make(model):
        pre = ColumnTransformer([
            ("num", Pipeline([("imp", SimpleImputer(strategy="median")),
                              ("sc", StandardScaler())]), NUMERIC_FEATURES),
            ("cat", Pipeline([("imp", SimpleImputer(strategy="most_frequent")),
                              ("oh", OneHotEncoder(handle_unknown="ignore"))]),
             CATEGORICAL_FEATURES)])
        return Pipeline([("pre", pre), ("m", model)])

    work = df[df["Y_DividendsPaidAmount_nextQ"].notna()].copy()
    rows, final = [], {}
    for i, (tr_end, te_start, te_end) in enumerate(FOLDS, 1):
        train = work[work["Macro Quarter"] <= tr_end]
        test = work[work["Macro Quarter"] >= te_start]
        if te_end:
            test = test[test["Macro Quarter"] <= te_end]
        yte = test["Y_DividendsPaidAmount_nextQ"].to_numpy(float)
        # persistence: amount paid this quarter (abs), missing -> 0 (disclosed,
        # same convention as the raw run)
        p_pred = test["Dividends Paid"].abs().fillna(0).to_numpy(float)
        preds = {"Persistence (baseline)": p_pred}
        for name, mdl in [
            ("XGBoost", XGBRegressor(n_estimators=500, max_depth=6, learning_rate=0.05,
                                     subsample=0.9, colsample_bytree=0.9,
                                     n_jobs=-1, random_state=SEED)),
            ("LightGBM", LGBMRegressor(n_estimators=500, learning_rate=0.05,
                                       random_state=SEED, verbose=-1))]:
            m = make(mdl)
            m.fit(train[NUMERIC_FEATURES + CATEGORICAL_FEATURES],
                  train["Y_DividendsPaidAmount_nextQ"])
            preds[name] = m.predict(test[NUMERIC_FEATURES + CATEGORICAL_FEATURES])
        for name, p in preds.items():
            mm = metrics(yte, p)
            rows.append({"fold": i, "model": name, "n_train": len(train),
                         "n_test": len(test),
                         "n_test_sign_corrected": int(test["dividend_sign_corrected"].sum()),
                         **mm})
            print(f"fold{i} {name}: MAE={mm['MAE']/1e6:.2f}M RMSE={mm['RMSE']/1e6:.2f}M R2={mm['R2']:.3f}")
        if i == len(FOLDS):
            final = {"test": test, "y": yte, "preds": preds}

    results = pd.DataFrame(rows)
    results.to_csv(HERE / "dividends_corrected_results.csv", index=False)
    summ = []
    for name, grp in results.groupby("model"):
        r = {"model": name}
        for c in ["MAE", "RMSE", "R2"]:
            mean, sem = grp[c].mean(), grp[c].sem()
            half = stats.t.ppf(0.975, len(grp) - 1) * sem
            r[f"{c}_mean"], r[f"{c}_95CI_lo"], r[f"{c}_95CI_hi"] = mean, mean - half, mean + half
        summ.append(r)
    summary = pd.DataFrame(summ).sort_values("MAE_mean")
    summary.to_csv(HERE / "dividends_corrected_summary.csv", index=False)

    dm_rows = []
    for other in ["Persistence (baseline)"]:
        s, p = diebold_mariano(final["y"] - final["preds"]["XGBoost"],
                               final["y"] - final["preds"][other])
        dm_rows.append({"comparison": f"XGBoost vs {other}", "fold": 3,
                        "n_test": len(final["y"]), "DM_stat": s, "p_value": p})
        print(f"DM XGBoost vs {other}: stat={s:.3f} p={p:.4g}")
    pd.DataFrame(dm_rows).to_csv(HERE / "dividends_corrected_dm.csv", index=False)

    # sensitivity: final fold excluding sign-corrected test rows
    keep = final["test"]["dividend_sign_corrected"].to_numpy() == 0
    sens = [{"model": n, "n_test": int(keep.sum()),
             **metrics(final["y"][keep], p[keep])} for n, p in final["preds"].items()]
    pd.DataFrame(sens).to_csv(HERE / "dividends_corrected_finalfold_excl_corrected.csv",
                              index=False)

    # ---------- (4) OOD training feature ranges ----------
    ranges = {"_meta": {
        "source": "Financial_Performance_Final_ML_Ready.xlsx (Combined_Quarterly)",
        "n_rows": int(len(df)), "generated": "2026-12-14",
        "features": "ml_forecast.py NUMERIC_FEATURES (29)",
        "note": "Full-dataset ranges. Live inputs outside [min,max] (or beyond "
                "p1/p99) are out-of-distribution for the production model."}}
    for c in NUMERIC_FEATURES:
        s = pd.to_numeric(df[c], errors="coerce").dropna()
        ranges[c] = {"count": int(len(s)), "missing": int(len(df) - len(s)),
                     "min": float(s.min()), "p1": float(s.quantile(.01)),
                     "p25": float(s.quantile(.25)), "median": float(s.median()),
                     "p75": float(s.quantile(.75)), "p99": float(s.quantile(.99)),
                     "max": float(s.max()), "mean": float(s.mean()),
                     "std": float(s.std())}
    (HERE / "feature_ranges.json").write_text(json.dumps(ranges, indent=1))
    spx = ranges["Share market index"]
    print(f"S&P500 feature: min={spx['min']:.2f} p99={spx['p99']:.2f} max={spx['max']:.2f}")

    # ---------- report ----------
    def mrow(name):
        r = summary[summary.model == name].iloc[0]
        return (f"| {name} | ${r.MAE_mean/1e6:.1f}M | ${r.RMSE_mean/1e6:.1f}M | "
                f"{r.R2_mean:.3f} |")
    def frow(fold, name):
        r = results[(results.fold == fold) & (results.model == name)].iloc[0]
        return (f"| {fold} | {name} | {int(r.n_train):,} | {int(r.n_test):,} | "
                f"${r.MAE/1e6:.1f}M | ${r.RMSE/1e6:.1f}M | {r.R2:.3f} |")
    a = audit; dm = dm_rows[0]
    report = f"""# Dividend forecasting data fix + OOD feature ranges (Phase 1)

Date: 2026-12-14. Dataset: `Financial_Performance_Final_ML_Ready.xlsx`
({len(df):,} rows, read-only; repo/DB/paper untouched).
Script: `run_dividends_corrected.py` in this directory. Seed 42.

## 1. Sign-convention audit

`Y_DividendsPaid_nextQ` is not an independent column: per
`add_y_dividends_paid_2026-11-26.py` it is the same ticker's
`Dividends Paid` value at Macro Quarter t+1, copied verbatim (no sign
transformation). So the sign question is entirely about the source
`Dividends Paid` column.

| column | non-null | negative | zero | positive |
|---|---|---|---|---|
| Dividends Paid (source) | {a['source_DividendsPaid']['non_null']:,} | {a['source_DividendsPaid']['negative']:,} | {a['source_DividendsPaid']['zero']:,} | {a['source_DividendsPaid']['positive']:,} |
| Y_DividendsPaid_nextQ (raw) | {a['Y_raw']['non_null']:,} | {a['Y_raw']['negative']:,} | {a['Y_raw']['zero']:,} | {a['Y_raw']['positive']:,} |

Evidence that the positives are sign errors, not a second convention:

- The dominant convention is unambiguous: dividends paid are a cash
  outflow recorded negative ({a['source_DividendsPaid']['negative']:,} of
  {a['source_DividendsPaid']['non_null']:,} source values).
- {a['positive_source_rows']} positive source rows across
  {a['positive_source_tickers']} tickers; {a['tickers_both_signs']} tickers show
  BOTH signs in different quarters and only {a['tickers_positive_only']} ticker(s)
  are positive-only. A genuine alternative convention (e.g. a data vendor
  reporting some filers positive) would be consistent per ticker, not flip
  quarter to quarter.
- Neighbouring quarters of the same ticker are overwhelmingly negative:
  of positive rows with a previous-quarter value,
  {a['positive_rows_prev_div']['negative']}/{a['positive_rows_prev_div']['available']} are preceded by a
  negative dividend; of those with a next-quarter value,
  {a['positive_rows_next_div']['negative']}/{a['positive_rows_next_div']['available']} are followed by one.
  The positive is an isolated flip inside a negative series.
- Magnitudes look like real dividend amounts with the sign dropped: for
  positive rows whose ticker has negative history, the median ratio of the
  positive value to the ticker's median |negative| dividend is
  {a['pos_magnitude_vs_ticker_median_abs_negative']['median_ratio']:.2f}
  (IQR {a['pos_magnitude_vs_ticker_median_abs_negative']['p25_ratio']:.2f}–{a['pos_magnitude_vs_ticker_median_abs_negative']['p75_ratio']:.2f};
  {a['pos_magnitude_vs_ticker_median_abs_negative']['share_within_0.5x_to_2x']*100:.0f}% within 0.5x–2x).
  Median positive value ${a['positive_magnitude_usd']['median']/1e6:.1f}M vs median
  |negative| ${a['negative_magnitude_usd']['median_abs']/1e6:.1f}M.
- Positives occur in every year {a['positive_by_year']}, i.e. scattered
  source noise, not a one-off regime change.
- Example (IIIN): {a['IIIN_series']} — the +$30.1B quarter sits between
  negative quarters and is far above the ticker's usual scale; that row
  may additionally be a magnitude/data error, not only a sign error
  (see `audit_largest_positive_dividends.csv`).

Verdict: positive `Dividends Paid` values are sign errors in the source
data (amounts are plausible dividend magnitudes; sign is inconsistent
within ticker). Caveat: a small number of the largest positives may also
be magnitude errors; abs() does not fix those, it only stops them from
also having the wrong sign.

## 2. Corrected target

`Y_DividendsPaidAmount_nextQ = abs(Y_DividendsPaid_nextQ)` — the amount
paid next quarter, always >= 0. Justification: the economically
meaningful quantity is the amount; the raw target mixed two signs for the
same quantity, so a model/persistence forecast of -X against an actual +X
was charged 2X error for a correct magnitude. Rows whose source value was
positive ({n_corr} of {a['Y_raw']['non_null']:,}) are flagged
(`dividend_sign_corrected`), not dropped, so the sample is identical to
the raw-target run and real dividend payers are not censored. Persistence
is likewise `abs(current Dividends Paid)`, missing -> 0 (same disclosed
convention as the raw run). Features, folds, hyperparameters unchanged
from `train_finance_model_paper_capped.py`; RandomForest/Ridge skipped.

## 3. Re-evaluation (3 walk-forward folds, same as before)

Walk-forward means:

| model | MAE | RMSE | R2 |
|---|---|---|---|
{mrow('Persistence (baseline)')}
{mrow('XGBoost')}
{mrow('LightGBM')}

Per fold:

| fold | model | n_train | n_test | MAE | RMSE | R2 |
|---|---|---|---|---|---|---|
{chr(10).join(frow(f, n) for f in (1,2,3) for n in ('Persistence (baseline)','XGBoost','LightGBM'))}

Diebold–Mariano, final fold, XGBoost vs persistence (squared errors):
statistic {dm['DM_stat']:.3f}, p = {dm['p_value']:.4g} (n = {dm['n_test']:,}).

Previous raw-target run for comparison: persistence MAE $27.4M / R2 0.719;
XGBoost MAE $70.3M / R2 0.344; DM p = 0.384. Note the corrected target is
a different scale (amounts >= 0), so MAE/R2 are not directly comparable
number-for-number; the comparison that matters is model vs persistence
within each version. Sensitivity (final fold, sign-corrected test rows
excluded) is in `dividends_corrected_finalfold_excl_corrected.csv`.

Plain reading: see summary table above — dividends remain sticky and
persistence is the number to beat; no dividend-forecasting skill claim
beyond what the DM test supports.

## 4. OOD training feature ranges

`feature_ranges.json`: min, p1, p25, median, p75, p99, max, mean, std and
missing count for the 29 numeric ML features
(`ml_forecast.py` NUMERIC_FEATURES), computed over all {len(df):,} dataset
rows. Example: `Share market index` training max is {spx['max']:.2f}
(p99 {spx['p99']:.2f}); the live input of 7,182.78 noted earlier is above
the training max, i.e. out-of-distribution. The backend can load this
JSON to flag/warn on live inputs outside [min, max] (hard OOD) or beyond
[p1, p99] (soft OOD).

## Files

- `dividends_corrected_results.csv` — per-fold MAE/RMSE/R2
- `dividends_corrected_summary.csv` — walk-forward means +/- 95% CI
- `dividends_corrected_dm.csv` — DM test, final fold
- `dividends_corrected_finalfold_excl_corrected.csv` — sensitivity
- `audit_all_positive_dividend_rows.csv`, `audit_largest_positive_dividends.csv`
- `feature_ranges.json`
- `run_dividends_corrected.py` — the script that produced all of the above
"""
    (HERE / "dividends_corrected_report.md").write_text(report)
    print("report written")


if __name__ == "__main__":
    main()
