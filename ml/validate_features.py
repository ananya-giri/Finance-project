"""Phase 2 feature validation for the reconstructed FinIntel dataset."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from preprocessing import build_preprocessor, model_feature_columns
from target_generation import purged_time_split

OPTIONAL_HIGH_MISSING = {
    "Net Cash from Acquisitions & Divestitures", "Dividends Paid",
    "Research & Development", "Abnormal Gains (Losses)",
    "eng_revenue_growth_yoy",
}
REVIEW_EXTREME_RATIO = {
    "eng_debt_to_equity", "eng_operating_margin", "eng_net_margin",
    "eng_ocf_margin", "eng_ocf_to_net_income", "eng_net_income_growth_qoq",
    "eng_net_margin_roll4_std",
}


def recommendation(feature: str, missing_pct: float) -> tuple[str, str]:
    if feature == "Fiscal Year":
        return "exclude", "Time index; numeric use encourages unseen-year extrapolation"
    if feature in OPTIONAL_HIGH_MISSING or missing_pct >= 40:
        return "optional", "High missingness; retain only with missing indicator and ablation"
    if feature in REVIEW_EXTREME_RATIO:
        return "keep_with_clipping", "Near-zero denominators create extreme ratios; train-fold clipping required"
    return "keep", "Passes Phase 2 availability and basic quality checks"


def profile_features(features: pd.DataFrame, candidates: list[str]) -> pd.DataFrame:
    rows = []
    for feature in candidates:
        series = features[feature]
        numeric = pd.to_numeric(series, errors="coerce")
        missing_pct = float(series.isna().mean() * 100)
        decision, reason = recommendation(feature, missing_pct)
        rows.append({
            "feature": feature,
            "dtype": str(series.dtype),
            "missing_pct": round(missing_pct, 2),
            "unique_values": int(series.nunique(dropna=True)),
            "min": numeric.min(), "p01": numeric.quantile(0.01),
            "median": numeric.median(), "p99": numeric.quantile(0.99),
            "max": numeric.max(),
            "infinite_values": int(np.isinf(numeric).sum()),
            "decision": decision, "reason": reason,
        })
    return pd.DataFrame(rows)


def high_correlations(features: pd.DataFrame, candidates: list[str],
                      threshold: float = 0.95) -> list[dict]:
    numeric = features[candidates].apply(pd.to_numeric, errors="coerce")
    corr = numeric.corr(min_periods=1000).abs()
    pairs = []
    for i, left in enumerate(candidates):
        for right in candidates[i + 1:]:
            value = corr.loc[left, right]
            if pd.notna(value) and value >= threshold:
                pairs.append({"left": left, "right": right,
                              "abs_correlation": round(float(value), 4)})
    return sorted(pairs, key=lambda x: x["abs_correlation"], reverse=True)


def validate(dataset_dir: Path) -> dict:
    features = pd.read_csv(dataset_dir / "ml_features.csv.gz")
    targets = pd.read_csv(dataset_dir / "ml_targets.csv.gz")
    manifest = json.loads((dataset_dir / "manifest.json").read_text())
    candidates = manifest["predictive_feature_columns"]
    profile = profile_features(features, candidates)
    correlations = high_correlations(features, candidates)

    merged = features.merge(
        targets[["row_key", "target_period"]], on="row_key", how="left",
        validate="one_to_one")
    folds = []
    for train_end, test_start, test_end in [
            ("2021-Q4", "2022-Q1", "2022-Q4"),
            ("2022-Q4", "2023-Q1", "2023-Q4"),
            ("2023-Q4", "2024-Q1", "2024-Q4")]:
        train, test = purged_time_split(merged, train_end, test_start, test_end)
        folds.append({
            "train_end_requested": train_end,
            "train_feature_max": str(train["Macro Quarter"].max()),
            "train_target_max": str(train["target_period"].max()),
            "test_start": test_start, "test_end": test_end,
            "train_rows": int(len(train)), "test_rows": int(len(test)),
            "label_overlap": bool(train["target_period"].max() >= test_start),
        })

    train, test = purged_time_split(merged, "2023-Q4", "2024-Q1", "2024-Q4")
    preprocessor = build_preprocessor(candidates)
    transformed_train = preprocessor.fit_transform(train)
    transformed_test = preprocessor.transform(test)
    if hasattr(transformed_train, "toarray"):
        transformed_train = transformed_train.toarray()
        transformed_test = transformed_test.toarray()

    checks = {
        "candidate_features": len(candidates),
        "model_features_after_exclusions": len(model_feature_columns(candidates)),
        "infinite_feature_values": int(profile["infinite_values"].sum()),
        "constant_features": profile.loc[profile["unique_values"] <= 1, "feature"].tolist(),
        "high_missing_features": profile.loc[profile["missing_pct"] >= 40, "feature"].tolist(),
        "decision_counts": profile["decision"].value_counts().to_dict(),
        "high_correlation_pairs": correlations,
        "folds": folds,
        "preprocessing": {
            "train_shape": list(transformed_train.shape),
            "test_shape": list(transformed_test.shape),
            "train_finite": bool(np.isfinite(transformed_train).all()),
            "test_finite": bool(np.isfinite(transformed_test).all()),
            "fit_scope": "training fold only",
        },
    }
    profile.to_csv(dataset_dir / "feature_profile.csv", index=False)
    registry = {
        "dataset_version": manifest["dataset_version"],
        "candidate_features": candidates,
        "model_features": model_feature_columns(candidates),
        "excluded": {"Fiscal Year": "time index / extrapolation risk"},
        "decisions": profile[["feature", "decision", "reason"]].to_dict("records"),
        "checks": checks,
    }
    (dataset_dir / "feature_registry.json").write_text(
        json.dumps(registry, indent=2, default=str) + "\n")
    return registry


def write_report(registry: dict, path: Path) -> None:
    checks = registry["checks"]
    lines = [
        "# FinIntel Feature Validation — Phase 2", "",
        f"**Dataset:** `{registry['dataset_version']}`", "",
        "## Decision summary", "",
        f"- Candidate features profiled: **{checks['candidate_features']}**",
        f"- Model features after exclusions: **{checks['model_features_after_exclusions']}**",
        f"- Infinite values: **{checks['infinite_feature_values']}**",
        f"- Constant features: **{len(checks['constant_features'])}**",
        f"- Decision counts: `{checks['decision_counts']}`", "",
        "## Excluded", "",
        "- `Fiscal Year`: time index; numeric use encourages extrapolation into unseen years. `Fiscal Period` remains for seasonality.", "",
        "## Optional high-missingness features", "",
    ]
    lines += [f"- `{x}`" for x in checks["high_missing_features"]]
    lines += [
        "", "These remain candidates only with missing indicators and Phase 3 ablation. "
        "Missingness may reflect reporting style/company type, so silent zero-filling is prohibited.", "",
        "## Extreme-ratio handling", "",
        "Margins, leverage, cash-flow ratios and growth features contain extreme values from near-zero or negative denominators. "
        "They are retained only through training-fold quantile clipping. Monetary levels additionally use signed-log compression. "
        "No clipping, imputation, scaling or encoding statistic is learned from validation/test rows.", "",
        "## Redundancy", "",
        f"{len(checks['high_correlation_pairs'])} numeric pairs have absolute correlation at least 0.95, concentrated in income-statement levels. "
        "They are not automatically dropped because differences between pretax/continuing/net/common income can carry information; "
        "linear models must use regularisation and Phase 3 must run feature-group ablation.", "",
        "## Purged folds", "",
        "| Requested train end | Actual train feature max | Train target max | Test | Train rows | Test rows | Overlap |",
        "|---|---|---|---|---:|---:|---|",
    ]
    for fold in checks["folds"]:
        lines.append(
            f"| {fold['train_end_requested']} | {fold['train_feature_max']} | "
            f"{fold['train_target_max']} | {fold['test_start']}–{fold['test_end']} | "
            f"{fold['train_rows']} | {fold['test_rows']} | {fold['label_overlap']} |")
    lines += [
        "", "## Preprocessing verification", "",
        f"- Fit scope: {checks['preprocessing']['fit_scope']}",
        f"- Train transformed shape: {checks['preprocessing']['train_shape']}",
        f"- Test transformed shape: {checks['preprocessing']['test_shape']}",
        f"- Train finite: {checks['preprocessing']['train_finite']}",
        f"- Test finite: {checks['preprocessing']['test_finite']}", "",
        "## Deferred features", "",
        "- Quick ratio: required cash/receivables/inventory inputs are outside headline colour-rule X.",
        "- Sector-relative features: sector/industry coverage is incomplete and Type is retrospective/coarse.",
        "- Real sentiment: provisional proxy remains excluded until timestamped news sentiment is validated.", "",
        "## Phase 3 gate", "",
        "Approve the 47-feature model set, optional-feature ablation policy, purged folds and fold-internal preprocessing before model training.",
    ]
    path.write_text("\n".join(lines) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-dir", default="data/processed/v1_2026-12-15")
    parser.add_argument("--report", default="docs/feature_validation.md")
    args = parser.parse_args()
    registry = validate(Path(args.dataset_dir))
    write_report(registry, Path(args.report))
    print(json.dumps(registry["checks"], indent=2, default=str))


if __name__ == "__main__":
    main()
