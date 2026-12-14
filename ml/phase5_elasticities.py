"""
Phase 5: estimate scenario elasticities from the dataset (2026-12-14).

Within-company (fixed-effects demeaned) panel regressions of quarterly
outcomes on macro changes:
  - revenue growth QoQ
  - operating margin change (pp)
  - net income growth (capped)
on: interest-rate change (pp), inflation change (pp), log S&P 500 change,
lagged revenue growth. Also reports historical volatilities used as
Monte Carlo defaults. Writes ml/phase5_results/elasticities.json which
the backend loads (backend/app/services/elasticities.json copy).

Association, not proven causation: macro variables are common across
companies in a quarter, so identification is time-series variation.
"""

import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
DATA = Path(os.getenv("FININTEL_DATASET_XLSX", HERE.parent / "Financial_Performance_Final_ML_Ready.xlsx"))
OUT = HERE / "phase5_results"
OUT.mkdir(exist_ok=True)


def ols(y, X, names):
    X1 = np.column_stack([np.ones(len(y)), X])
    beta, *_ = np.linalg.lstsq(X1, y, rcond=None)
    resid = y - X1 @ beta
    dof = max(1, len(y) - X1.shape[1])
    sigma2 = float(resid @ resid) / dof
    cov = sigma2 * np.linalg.pinv(X1.T @ X1)
    se = np.sqrt(np.diag(cov))
    ss_tot = float(((y - y.mean()) ** 2).sum())
    r2 = 1.0 - float(resid @ resid) / ss_tot if ss_tot else float("nan")
    return {
        "intercept": float(beta[0]),
        "coefficients": {
            name: {"estimate": float(beta[i + 1]), "std_error": float(se[i + 1]),
                   "t_stat": float(beta[i + 1] / se[i + 1]) if se[i + 1] else None}
            for i, name in enumerate(names)
        },
        "r2": r2,
        "n": int(len(y)),
        "residual_std": float(np.sqrt(sigma2)),
    }


def main():
    df = pd.read_excel(DATA, sheet_name="Combined_Quarterly")
    d = df.sort_values(["Ticker", "Macro Quarter"]).copy()
    g = d.groupby("Ticker", sort=False)
    d["rev_growth"] = (d["Revenue"] / g["Revenue"].shift(1) - 1).clip(-0.9, 2.0)
    d["op_margin"] = (d["Operating Income (Loss)"] / d["Revenue"].replace(0, np.nan)).clip(-1.0, 1.0)
    d["op_margin_change"] = d["op_margin"] - g["op_margin"].shift(1)
    # Macro series are common per quarter: build quarter-level changes.
    macro = (
        d.groupby("Macro Quarter")[["Interest Rate (%)", "Inflation Rate (%)", "Share market index"]]
        .median()
        .sort_index()
    )
    macro["d_interest_pp"] = macro["Interest Rate (%)"].diff()
    macro["d_inflation_pp"] = macro["Inflation Rate (%)"].diff()
    macro["d_log_sp500"] = np.log(macro["Share market index"]).diff()
    d = d.merge(
        macro[["d_interest_pp", "d_inflation_pp", "d_log_sp500"]],
        left_on="Macro Quarter", right_index=True, how="left",
    )
    d = d.replace([np.inf, -np.inf], np.nan)
    d["lag_rev_growth"] = d.groupby("Ticker", sort=False)["rev_growth"].shift(1)
    d["ni_growth_capped"] = d["Y_NetIncome_Growth_nextQ_Capped"]

    features = ["d_interest_pp", "d_inflation_pp", "d_log_sp500", "lag_rev_growth"]
    results = {}
    for target in ["rev_growth", "op_margin_change", "ni_growth_capped"]:
        work = d.dropna(subset=[target] + features).copy()
        # Winsorise target at 0.5/99.5 pct to limit outlier domination.
        lo, hi = work[target].quantile([0.005, 0.995])
        work[target] = work[target].clip(lo, hi)
        # Within-company demeaning (fixed effects).
        cols = [target] + features
        demeaned = work[cols] - work.groupby("Ticker")[cols].transform("mean")
        results[target] = ols(
            demeaned[target].values, demeaned[features].values, features
        )
        print(target, json.dumps(results[target], indent=1))

    volatility = {
        "rev_growth_std_median_company": float(
            d.groupby("Ticker")["rev_growth"].std().median()
        ),
        "rev_growth_std_pooled": float(d["rev_growth"].clip(-2, 2).std()),
        "op_margin_std_median_company": float(
            d.groupby("Ticker")["op_margin"].std().median()
        ),
        "corr_rev_growth_op_margin_change": float(
            d[["rev_growth", "op_margin_change"]].corr().iloc[0, 1]
        ),
    }
    print("volatility", volatility)

    payload = {
        "method": "within-company demeaned OLS, winsorised targets, seed-free closed form",
        "caveat": "Association from time-series macro variation; not proven causation.",
        "regressions": results,
        "volatility": volatility,
        "source": "ml/phase5_elasticities.py, 2026-12-14",
    }
    (OUT / "elasticities.json").write_text(json.dumps(payload, indent=2))
    backend_copy = HERE.parent / "backend" / "app" / "services" / "elasticities.json"
    backend_copy.write_text(json.dumps(payload, indent=2))
    print("wrote", OUT / "elasticities.json", "and", backend_copy)


if __name__ == "__main__":
    main()
