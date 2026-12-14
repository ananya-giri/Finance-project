"""
FinIntel Phase 2: forecasting improvements. 2026-12-14.

- Feature engineering: growth (QoQ/YoY), margins, ROE/ROA, leverage,
  liquidity, EPS + EPS growth, FCF growth, rolling indicators.
  All features use current/past quarters only (leakage-checked).
- Models: persistence, seasonal-naive, Ridge, RandomForest, ExtraTrees,
  HistGradientBoosting, XGBoost, LightGBM, CatBoost.
- Targets: net-income growth (capped, existing), revenue growth,
  EPS growth, profitability trend (classification), loss/distress risk
  (classification: next-quarter net income < 0).
- Evaluation: same 3 expanding walk-forward folds as Phase 1/paper,
  DM test vs persistence, industry breakdown, company-level
  generalisation (held-out tickers), prediction-interval coverage.

Reads $FININTEL_DATASET_XLSX or ../Financial_Performance_Final_ML_Ready.xlsx.
Writes CSVs + report into ml/phase2_results/. Seed 42.
"""

import json
import os
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

warnings.filterwarnings("ignore")

HERE = Path(__file__).resolve().parent
DATA = Path(os.getenv("FININTEL_DATASET_XLSX", HERE.parent / "Financial_Performance_Final_ML_Ready.xlsx"))
OUT = HERE / "phase2_results"
OUT.mkdir(exist_ok=True)
SEED = 42

BASE_NUMERIC = [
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
CATEGORICAL = ["Type (Tech/Manufacturing/Semiconductor)", "Size_Trailing (leakage-fixed)"]
FOLDS = [("2021-Q4", "2022-Q1", "2022-Q4"),
         ("2022-Q4", "2023-Q1", "2023-Q4"),
         ("2023-Q4", "2024-Q1", None)]


def safe_div(a, b):
    return a / b.replace(0, np.nan)


def engineer(df: pd.DataFrame) -> pd.DataFrame:
    d = df.sort_values(["Ticker", "Macro Quarter"]).copy()
    g = d.groupby("Ticker", sort=False)
    rev, ni = d["Revenue"], d["Net Income"]
    eps = safe_div(d["Net Income (Common)"], d["Shares (Diluted)"])
    fcf = d["Net Cash from Operating Activities"] + d["Change in Fixed Assets & Intangibles"].fillna(0)
    d["_eps"] = eps
    d["_fcf"] = fcf
    d["eng_rev_growth_qoq"] = safe_div(rev, g["Revenue"].shift(1)) - 1
    d["eng_rev_growth_yoy"] = safe_div(rev, g["Revenue"].shift(4)) - 1
    d["eng_ni_growth_qoq"] = safe_div(ni, g["Net Income"].shift(1)) - 1
    d["eng_net_margin"] = safe_div(ni, rev)
    d["eng_op_margin"] = safe_div(d["Operating Income (Loss)"], rev)
    d["eng_gross_margin"] = safe_div(d["Gross Profit"], rev)
    d["eng_roe"] = safe_div(ni, d["Total Equity"])
    d["eng_roa"] = safe_div(ni, d["Total Assets"])
    d["eng_debt_to_equity"] = safe_div(d["Total Liabilities"], d["Total Equity"])
    d["eng_current_ratio"] = safe_div(d["Total Current Assets"], d["Total Current Liabilities"])
    d["eng_quick_ratio"] = safe_div(
        d["Total Current Assets"] - d["Inventories"].fillna(0),
        d["Total Current Liabilities"],
    )
    d["eng_eps"] = eps
    d["eng_eps_growth_qoq"] = safe_div(eps, g["_eps"].shift(1)) - 1
    d["eng_fcf"] = fcf
    d["eng_fcf_growth_qoq"] = safe_div(fcf, g["_fcf"].shift(1)) - 1
    d["eng_ocf_margin"] = safe_div(d["Net Cash from Operating Activities"], rev)
    d["eng_rev_growth_roll4_mean"] = g["eng_rev_growth_qoq"].transform(
        lambda s: s.rolling(4, min_periods=1).mean()
    )
    d["eng_net_margin_roll4_std"] = g["eng_net_margin"].transform(
        lambda s: s.rolling(4, min_periods=2).std()
    )
    d["eng_rev_vs_roll4_mean"] = safe_div(
        rev, g["Revenue"].transform(lambda s: s.rolling(4, min_periods=1).mean())
    )
    eng = [c for c in d.columns if c.startswith("eng_")]
    d[eng] = d[eng].replace([np.inf, -np.inf], np.nan).clip(-10, 10)
    # Targets
    d["target_profit_growth"] = d["Y_NetIncome_Growth_nextQ_Capped"]
    rev_g = d["Y_Revenue_Growth_nextQ"].replace([np.inf, -np.inf], np.nan)
    d["target_revenue_growth"] = rev_g.clip(rev_g.quantile(0.005), rev_g.quantile(0.995))
    eps_next = g["_eps"].shift(-1)
    eps_g = (safe_div(eps_next, eps) - 1).replace([np.inf, -np.inf], np.nan)
    d["target_eps_growth"] = eps_g.clip(eps_g.quantile(0.005), eps_g.quantile(0.995))
    d["target_profit_up"] = d["Y_Profit_Up_nextQ"]
    d["target_distress"] = (d["Y_NetIncome_nextQ"] < 0).astype(float)
    d.loc[d["Y_NetIncome_nextQ"].isna(), "target_distress"] = np.nan
    # Persistence / seasonal-naive references (current/past only)
    d["persist_profit_growth"] = d["eng_ni_growth_qoq"].clip(-20.36, 17.33)
    d["seasonal_profit_growth"] = g["eng_ni_growth_qoq"].shift(4).clip(-20.36, 17.33)
    d["persist_revenue_growth"] = d["eng_rev_growth_qoq"]
    d["persist_eps_growth"] = d["eng_eps_growth_qoq"]
    return d


def make_models():
    from catboost import CatBoostRegressor
    from lightgbm import LGBMRegressor
    from sklearn.ensemble import (
        ExtraTreesRegressor,
        HistGradientBoostingRegressor,
        RandomForestRegressor,
    )
    from sklearn.linear_model import Ridge
    from xgboost import XGBRegressor

    return {
        "Ridge": Ridge(alpha=10.0),
        "RandomForest": RandomForestRegressor(n_estimators=200, n_jobs=-1, random_state=SEED),
        "ExtraTrees": ExtraTreesRegressor(n_estimators=200, n_jobs=-1, random_state=SEED),
        "HistGradientBoosting": HistGradientBoostingRegressor(
            max_iter=400, learning_rate=0.05, random_state=SEED
        ),
        "XGBoost": XGBRegressor(
            n_estimators=400, learning_rate=0.05, max_depth=6, subsample=0.9,
            colsample_bytree=0.9, n_jobs=-1, random_state=SEED,
        ),
        "LightGBM": LGBMRegressor(
            n_estimators=400, learning_rate=0.05, num_leaves=63, n_jobs=-1,
            random_state=SEED, verbose=-1,
        ),
        "CatBoost": CatBoostRegressor(
            iterations=400, learning_rate=0.05, depth=6, random_seed=SEED,
            verbose=False, thread_count=-1,
        ),
    }


def pipeline(model, numeric):
    from sklearn.compose import ColumnTransformer
    from sklearn.impute import SimpleImputer
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import OneHotEncoder, StandardScaler

    steps = [("imputer", SimpleImputer(strategy="median"))]
    if model.__class__.__name__ == "Ridge":
        steps.append(("scaler", StandardScaler()))
    pre = ColumnTransformer(
        [
            ("num", Pipeline(steps), numeric),
            ("cat", Pipeline([
                ("imputer", SimpleImputer(strategy="most_frequent")),
                ("onehot", OneHotEncoder(handle_unknown="ignore")),
            ]), CATEGORICAL),
        ]
    )
    return Pipeline([("pre", pre), ("model", model)])


def reg_metrics(y, p):
    from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

    y, p = np.asarray(y, float), np.asarray(p, float)
    return {
        "MAE": mean_absolute_error(y, p),
        "RMSE": mean_squared_error(y, p) ** 0.5,
        "R2": r2_score(y, p),
        "direction_acc": float(np.mean(np.sign(y) == np.sign(p))),
    }


def diebold_mariano(e1, e2):
    d = np.asarray(e1, float) ** 2 - np.asarray(e2, float) ** 2
    n = len(d)
    d_mean = d.mean()
    lag = max(1, int(n ** (1 / 3)))
    var = np.var(d, ddof=1)
    for k in range(1, lag + 1):
        var += 2 * (1 - k / (lag + 1)) * np.mean((d[k:] - d_mean) * (d[:-k] - d_mean))
    var /= n
    if var <= 0:
        return float("nan"), float("nan")
    s = d_mean / np.sqrt(var)
    return float(s), float(2 * (1 - stats.norm.cdf(abs(s))))


def run_regression(d, target, persist_col, numeric, model_names, label):
    rows, final_preds = [], {}
    work = d.dropna(subset=[target]).copy()
    for fold_i, (tr_end, te_start, te_end) in enumerate(FOLDS, start=1):
        train = work[work["Macro Quarter"] <= tr_end]
        test = work[work["Macro Quarter"] >= te_start]
        if te_end:
            test = test[test["Macro Quarter"] <= te_end]
        # Persistence (+ seasonal naive for profit target)
        for name, col in [("Persistence", persist_col)] + (
            [("SeasonalNaive", "seasonal_profit_growth")] if target == "target_profit_growth" else []
        ):
            mask = test[col].notna()
            m = reg_metrics(test.loc[mask, target], test.loc[mask, col])
            rows.append({"target": label, "fold": fold_i, "model": name,
                         "n_test": int(mask.sum()), **m})
            if fold_i == 3:
                final_preds[name] = (test.loc[mask, target].values, test.loc[mask, col].values,
                                     test.loc[mask, "Type (Tech/Manufacturing/Semiconductor)"].values)
        models = make_models()
        for name in model_names:
            pipe = pipeline(models[name], numeric)
            pipe.fit(train[numeric + CATEGORICAL], train[target])
            pred = pipe.predict(test[numeric + CATEGORICAL])
            m = reg_metrics(test[target], pred)
            rows.append({"target": label, "fold": fold_i, "model": name,
                         "n_test": len(test), **m})
            if fold_i == 3:
                final_preds[name] = (test[target].values, pred,
                                     test["Type (Tech/Manufacturing/Semiconductor)"].values)
            print(f"{label} fold{fold_i} {name}: MAE={m['MAE']:.4f} R2={m['R2']:.3f}", flush=True)
    return pd.DataFrame(rows), final_preds


def main():
    df = pd.read_excel(DATA, sheet_name="Combined_Quarterly")
    print(f"dataset {df.shape}", flush=True)
    d = engineer(df)
    eng = [c for c in d.columns if c.startswith("eng_")]
    numeric_all = BASE_NUMERIC + eng
    # Leakage check: no target/future columns among features.
    assert not any(c.startswith("Y_") or c.startswith("target_") for c in numeric_all + CATEGORICAL)
    print(f"engineered features: {len(eng)}; leakage check passed", flush=True)

    all_rows = []
    # 1) Profit growth: full zoo, engineered features
    rows, final = run_regression(
        d, "target_profit_growth", "persist_profit_growth", numeric_all,
        list(make_models().keys()), "profit_growth_eng",
    )
    all_rows.append(rows)
    # 2) Ablation: base features only, two strong models
    rows_base, _ = run_regression(
        d, "target_profit_growth", "persist_profit_growth", BASE_NUMERIC,
        ["HistGradientBoosting", "XGBoost"], "profit_growth_base",
    )
    all_rows.append(rows_base)
    # 3) Revenue + EPS growth: subset zoo
    for target, persist, label in [
        ("target_revenue_growth", "persist_revenue_growth", "revenue_growth"),
        ("target_eps_growth", "persist_eps_growth", "eps_growth"),
    ]:
        rows_t, _ = run_regression(
            d, target, persist, numeric_all,
            ["ExtraTrees", "HistGradientBoosting", "XGBoost", "CatBoost"], label,
        )
        all_rows.append(rows_t)

    results = pd.concat(all_rows, ignore_index=True)
    results.to_csv(OUT / "phase2_regression_results.csv", index=False)
    summary = (
        results.groupby(["target", "model"])[["MAE", "RMSE", "R2", "direction_acc"]]
        .mean().reset_index().sort_values(["target", "MAE"])
    )
    summary.to_csv(OUT / "phase2_regression_summary.csv", index=False)
    print(summary.to_string(), flush=True)

    # DM tests, final fold, profit growth vs persistence (aligned on persistence mask)
    dm_rows = []
    y_p, p_p, _ = final["Persistence"]
    for name, (y, p, _) in final.items():
        if name in ("Persistence",):
            continue
        # Models were evaluated on full test; persistence on non-null subset.
        # Recompute DM only when lengths match; else note.
        if len(y) == len(y_p):
            stat, pval = diebold_mariano(y - p, y_p - p_p)
            dm_rows.append({"model": name, "DM_stat": stat, "p_value": pval, "n": len(y)})
    pd.DataFrame(dm_rows).to_csv(OUT / "phase2_dm.csv", index=False)

    # Industry breakdown, final fold: persistence vs best-MAE model
    best_name = summary[summary.target == "profit_growth_eng"].iloc[0]["model"]
    ind_rows = []
    for name in ["Persistence", best_name]:
        y, p, types = final[name]
        for t in sorted(set(types.astype(str))):
            mask = types.astype(str) == t
            if mask.sum() >= 30:
                m = reg_metrics(y[mask], p[mask])
                ind_rows.append({"model": name, "industry_type": t, "n": int(mask.sum()), **m})
    pd.DataFrame(ind_rows).to_csv(OUT / "phase2_industry.csv", index=False)

    # Prediction intervals: residual quantiles from fold-2 -> coverage on fold-3
    # Refit best model on fold2 train, residuals on fold2 test, apply to fold3.
    work = d.dropna(subset=["target_profit_growth"])
    tr2 = work[work["Macro Quarter"] <= FOLDS[1][0]]
    te2 = work[(work["Macro Quarter"] >= FOLDS[1][1]) & (work["Macro Quarter"] <= FOLDS[1][2])]
    te3 = work[work["Macro Quarter"] >= FOLDS[2][1]]
    model = make_models().get(best_name) or make_models()["HistGradientBoosting"]
    pipe = pipeline(model, numeric_all)
    pipe.fit(tr2[numeric_all + CATEGORICAL], tr2["target_profit_growth"])
    resid2 = te2["target_profit_growth"].values - pipe.predict(te2[numeric_all + CATEGORICAL])
    y3, p3, _ = final[best_name] if best_name in final else (te3["target_profit_growth"].values, pipe.predict(te3[numeric_all + CATEGORICAL]), None)
    interval_rows = []
    for level in (0.80, 0.95):
        lo_q, hi_q = np.quantile(resid2, [(1 - level) / 2, 1 - (1 - level) / 2])
        covered = np.mean((y3 >= p3 + lo_q) & (y3 <= p3 + hi_q))
        interval_rows.append({
            "model": best_name, "nominal_level": level,
            "empirical_coverage": float(covered),
            "interval_width": float(hi_q - lo_q),
            "lower_offset": float(lo_q), "upper_offset": float(hi_q),
        })
    pd.DataFrame(interval_rows).to_csv(OUT / "phase2_intervals.csv", index=False)
    print(interval_rows, flush=True)

    # Classification: profit trend + distress
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import accuracy_score, brier_score_loss, roc_auc_score

    class_rows = []
    for target, label in [("target_profit_up", "profit_up"), ("target_distress", "distress_loss")]:
        work_c = d.dropna(subset=[target])
        for fold_i, (tr_end, te_start, te_end) in enumerate(FOLDS, start=1):
            train = work_c[work_c["Macro Quarter"] <= tr_end]
            test = work_c[work_c["Macro Quarter"] >= te_start]
            if te_end:
                test = test[test["Macro Quarter"] <= te_end]
            base_rate = train[target].mean()
            for name, clf in [
                ("BaseRate", None),
                ("LogisticRegression", LogisticRegression(max_iter=1000)),
                ("HistGradientBoosting", HistGradientBoostingClassifier(max_iter=300, random_state=SEED)),
            ]:
                if clf is None:
                    prob = np.full(len(test), base_rate)
                else:
                    pipe_c = pipeline(clf, numeric_all)
                    pipe_c.fit(train[numeric_all + CATEGORICAL], train[target])
                    prob = pipe_c.predict_proba(test[numeric_all + CATEGORICAL])[:, 1]
                y = test[target].values
                class_rows.append({
                    "target": label, "fold": fold_i, "model": name, "n_test": len(test),
                    "base_rate": float(y.mean()),
                    "AUC": float(roc_auc_score(y, prob)) if len(set(y)) > 1 else np.nan,
                    "accuracy": float(accuracy_score(y, prob >= 0.5)),
                    "brier": float(brier_score_loss(y, prob)),
                })
            print(f"{label} fold{fold_i} done", flush=True)
    class_df = pd.DataFrame(class_rows)
    class_df.to_csv(OUT / "phase2_classification.csv", index=False)
    print(class_df.groupby(["target", "model"])[["AUC", "accuracy", "brier"]].mean(), flush=True)

    # Company-level generalisation: held-out tickers
    rng = np.random.RandomState(SEED)
    tickers = np.array(sorted(work["Ticker"].dropna().unique()))
    rng.shuffle(tickers)
    held_out = set(tickers[: int(0.2 * len(tickers))])
    train_g = work[(work["Macro Quarter"] <= "2023-Q4") & (~work["Ticker"].isin(held_out))]
    test_g = work[(work["Macro Quarter"] >= "2024-Q1") & (work["Ticker"].isin(held_out))]
    gen_rows = []
    mask = test_g["persist_profit_growth"].notna()
    gen_rows.append({"model": "Persistence", "n_test": int(mask.sum()),
                     **reg_metrics(test_g.loc[mask, "target_profit_growth"],
                                   test_g.loc[mask, "persist_profit_growth"])})
    for name in ["HistGradientBoosting", "XGBoost"]:
        pipe_g = pipeline(make_models()[name], numeric_all)
        pipe_g.fit(train_g[numeric_all + CATEGORICAL], train_g["target_profit_growth"])
        pred_g = pipe_g.predict(test_g[numeric_all + CATEGORICAL])
        gen_rows.append({"model": name, "n_test": len(test_g),
                         **reg_metrics(test_g["target_profit_growth"], pred_g)})
    pd.DataFrame(gen_rows).to_csv(OUT / "phase2_company_generalisation.csv", index=False)
    print(gen_rows, flush=True)

    meta = {
        "engineered_features": eng,
        "best_profit_model_by_mae": str(best_name),
        "folds": FOLDS,
        "seed": SEED,
    }
    (OUT / "phase2_meta.json").write_text(json.dumps(meta, indent=2))
    print("DONE", flush=True)


if __name__ == "__main__":
    main()
