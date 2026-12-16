"""Validation experiments for FinIntel headline models (2026-12-16).

Covers, on identical purged chronological folds as ``train_models.py``:
  * per-row out-of-fold (OOF) profit-up probabilities, raw and Platt-calibrated;
  * reliable-only (point-in-time-reliable rows) re-runs of the headline
    experiments, like-for-like against all-rows;
  * sector-type and trailing-size breakdowns from the all-rows OOF predictions;
  * paired statistical comparisons against the zero-growth / persistence /
    base-rate baselines (row bootstrap, ticker-cluster bootstrap, and a
    Diebold-Mariano-type statistic), with effect sizes, not just p-values;
  * capped vs uncapped evaluation of the growth targets (models are trained
    on fold-capped targets exactly as in Phase 3; only the evaluation
    target changes).

Headline model per target is the Phase 3 winner by mean fold MAE
(``ml/phase3_results/regression_summary.csv``); the profit-up classifier is
selected by mean calibrated Brier (``train_models.select_final_classifier``).
Only the headline model per target is refit here, so this does not re-run the
full model comparison and the fast-protocol limitation of Phase 3 (slow
models fully compared only on net_income/profit_growth) still applies to the
model-choice claim.

Fits are checkpointed after every fit; re-running resumes from the
checkpoint CSVs in ``--checkpoint-dir`` instead of refitting.

Note on preprocessing: regression fits use ``fit_regressor`` (a fresh
fold-internal preprocessor per fit, unscaled numerics for tree models),
whereas ``evaluate_regression`` in Phase 3 shared a scaled transform across
models. Tree splits are invariant to monotone numeric scaling in exact
arithmetic; histogram binning can cause negligible differences, so all-rows
numbers here should reproduce the published Phase 3 means up to that noise.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from preprocessing import model_feature_columns  # noqa: E402
from target_generation import purged_time_split  # noqa: E402
from train_models import (  # noqa: E402
    FOLDS, SEED, TARGETS, calibrated_probability, classification_metrics,
    classifiers, fit_regressor, inverse_signed_log, prepare_target,
    regression_metrics, regressors, select_final_classifier, signed_log,
)

warnings.filterwarnings("ignore")

SECTOR_COLUMN = "Type (Tech/Manufacturing/Semiconductor)"
SIZE_COLUMN = "Size_Trailing (leakage-fixed)"  # never full-history Size Category
BASELINE_MODELS = {"Persistence", "ZeroGrowth", "HistoricalAverage", "BaseRate"}
FALLBACK_HEADLINE_MODELS = {
    "net_income": "RandomForest",
    "profit_growth": "CatBoost",
    "revenue": "XGBoost",
    "gross_profit": "XGBoost",
    "operating_income": "XGBoost",
    "revenue_growth": "XGBoost",
}
DESCRIPTIVE_ONLY_N = 500


def load_data(dataset_dir: Path):
    features = pd.read_csv(dataset_dir / "ml_features.csv.gz")
    targets = pd.read_csv(dataset_dir / "ml_targets.csv.gz")
    manifest = json.loads((dataset_dir / "manifest.json").read_text())
    candidates = manifest["predictive_feature_columns"]
    data = features.merge(
        targets.drop(columns=["Ticker", "SimFinId", "Macro Quarter",
                              "forecast_cutoff_date", "is_point_in_time_reliable",
                              "quality_flags"]),
        on="row_key", how="inner", validate="one_to_one")
    return data, candidates, manifest


def headline_models(summary_path: Path) -> dict[str, str]:
    """Phase 3 winner per target by mean fold MAE (baselines excluded)."""
    if not summary_path.exists():
        return dict(FALLBACK_HEADLINE_MODELS)
    summary = pd.read_csv(summary_path)
    models = {}
    for target in TARGETS:
        part = summary[(summary.target == target)
                       & ~summary.model.isin(BASELINE_MODELS)].sort_values("MAE")
        models[target] = str(part.iloc[0]["model"]) if len(part) else FALLBACK_HEADLINE_MODELS[target]
    return models


def _checkpoint_append(path: Path, frame: pd.DataFrame) -> pd.DataFrame:
    if path.exists():
        combined = pd.concat([pd.read_csv(path), frame], ignore_index=True)
    else:
        combined = frame
    path.parent.mkdir(parents=True, exist_ok=True)
    combined.to_csv(path, index=False)
    return combined


def regression_oof(data, candidates, models, scope, checkpoint: Path) -> pd.DataFrame:
    """OOF predictions for the headline regressor of each target, one scope."""
    work_all = data if scope == "all_rows" else data[data["is_point_in_time_reliable"] == True]  # noqa: E712
    done = set()
    if checkpoint.exists():
        existing = pd.read_csv(checkpoint)
        done = {(r.scope, r.target, int(r.fold)) for r in existing.itertuples()}
    for target_name, spec in TARGETS.items():
        model_name = models[target_name]
        work = work_all.dropna(subset=[spec["column"]])
        for fold, (train_end, test_start, test_end) in enumerate(FOLDS, 1):
            if (scope, target_name, fold) in done:
                print(f"[skip checkpoint] {scope} {target_name} fold{fold}", flush=True)
                continue
            train, test = purged_time_split(work, train_end, test_start, test_end)
            y_train, y_test_capped, cap = prepare_target(
                train[spec["column"]], test[spec["column"]], spec["kind"])
            start = time.time()
            pipe = fit_regressor(model_name, regressors()[model_name], train, y_train, candidates)
            raw_pred = pipe.predict(test)
            if spec["kind"] == "level":
                raw_pred = np.clip(raw_pred,
                                   signed_log(np.array([cap[0]]))[0],
                                   signed_log(np.array([cap[1]]))[0])
                pred = inverse_signed_log(raw_pred)
                baseline = test[spec["current"]].fillna(
                    train[spec["current"]].median()).to_numpy(float)
                current = test[spec["current"]].to_numpy(float)
            else:
                pred = raw_pred
                baseline = np.zeros(len(test))
                current = np.full(len(test), np.nan)
            frame = pd.DataFrame({
                "scope": scope, "target": target_name, "model": model_name,
                "fold": fold, "n_train": len(train),
                "row_key": test["row_key"].to_numpy(),
                "Ticker": test["Ticker"].to_numpy(),
                "Macro Quarter": test["Macro Quarter"].to_numpy(),
                "sector_type": test[SECTOR_COLUMN].to_numpy(),
                "size_trailing": test[SIZE_COLUMN].to_numpy(),
                "is_point_in_time_reliable": test["is_point_in_time_reliable"].to_numpy(),
                "y_capped_eval": y_test_capped,
                "y_uncapped": test[spec["column"]].to_numpy(float),
                "prediction": pred,
                "baseline_prediction": baseline,
                "baseline_name": "Persistence" if spec["kind"] == "level" else "ZeroGrowth",
                "current_value": current,
                "cap_lower": cap[0], "cap_upper": cap[1],
            })
            _checkpoint_append(checkpoint, frame)
            mae = regression_metrics(y_test_capped, pred)["MAE"]
            print(f"{scope} {target_name} fold{fold} {model_name} "
                  f"n_train={len(train)} n_test={len(test)} MAE={mae:.4g} "
                  f"({time.time() - start:.1f}s)", flush=True)
    return pd.read_csv(checkpoint)


def classification_oof(data, candidates, scope, checkpoint: Path) -> pd.DataFrame:
    """OOF raw + calibrated probabilities for both candidate classifiers."""
    work_all = data if scope == "all_rows" else data[data["is_point_in_time_reliable"] == True]  # noqa: E712
    done = set()
    if checkpoint.exists():
        existing = pd.read_csv(checkpoint)
        done = {(r.scope, r.model, int(r.fold)) for r in existing.itertuples()}
    work = work_all.dropna(subset=["Y_Profit_Up_nextQ"])
    for fold, (train_end, test_start, test_end) in enumerate(FOLDS, 1):
        train, test = purged_time_split(work, train_end, test_start, test_end)
        base_rate = float(train["Y_Profit_Up_nextQ"].mean())
        for name, model in classifiers().items():
            if (scope, name, fold) in done:
                print(f"[skip checkpoint] {scope} profit_up {name} fold{fold}", flush=True)
                continue
            start = time.time()
            prob, raw, _, _ = calibrated_probability(name, model, train, test, candidates)
            frame = pd.DataFrame({
                "scope": scope, "target": "profit_up", "model": name,
                "fold": fold, "n_train": len(train),
                "row_key": test["row_key"].to_numpy(),
                "Ticker": test["Ticker"].to_numpy(),
                "Macro Quarter": test["Macro Quarter"].to_numpy(),
                "sector_type": test[SECTOR_COLUMN].to_numpy(),
                "size_trailing": test[SIZE_COLUMN].to_numpy(),
                "is_point_in_time_reliable": test["is_point_in_time_reliable"].to_numpy(),
                "label_profit_up": test["Y_Profit_Up_nextQ"].astype(int).to_numpy(),
                "probability_raw": raw,
                "probability_calibrated": prob,
                "base_rate_probability": base_rate,
            })
            _checkpoint_append(checkpoint, frame)
            brier = classification_metrics(frame["label_profit_up"], prob)["Brier"]
            print(f"{scope} profit_up fold{fold} {name} n_train={len(train)} "
                  f"n_test={len(test)} calibrated Brier={brier:.4f} "
                  f"({time.time() - start:.1f}s)", flush=True)
    return pd.read_csv(checkpoint)


# --------------------------------------------------------------------------
# Aggregation helpers
# --------------------------------------------------------------------------

def _regression_row(scope, target, model, evaluation, aggregation, fold,
                    n_train, part, y_column):
    y = part[y_column].to_numpy(float)
    pred = part["prediction"].to_numpy(float)
    baseline = part["baseline_prediction"].to_numpy(float)
    current = part["current_value"].to_numpy(float)
    metrics = regression_metrics(y, pred, None if np.all(np.isnan(current)) else current)
    base_metrics = regression_metrics(y, baseline, None if np.all(np.isnan(current)) else current)
    return {
        "scope": scope, "target": target, "model": model,
        "evaluation": evaluation, "aggregation": aggregation, "fold": fold,
        "n_train": n_train, "n_test": len(part),
        "MAE": metrics["MAE"], "RMSE": metrics["RMSE"], "R2": metrics["R2"],
        "directional_accuracy": metrics["directional_accuracy"],
        "baseline_name": part["baseline_name"].iloc[0],
        "baseline_MAE": base_metrics["MAE"],
        "MAE_minus_baseline": metrics["MAE"] - base_metrics["MAE"],
    }


def _classification_row(scope, model, variant, aggregation, fold, n_train, part):
    y = part["label_profit_up"].to_numpy(int)
    column = {"raw": "probability_raw", "calibrated": "probability_calibrated",
              "base_rate": "base_rate_probability"}[variant]
    metrics = classification_metrics(y, part[column].to_numpy(float))
    base_brier = float(np.mean((y - part["base_rate_probability"].to_numpy(float)) ** 2))
    return {
        "scope": scope, "target": "profit_up", "model": model,
        "evaluation": variant, "aggregation": aggregation, "fold": fold,
        "n_train": n_train, "n_test": len(part),
        "prevalence": float(y.mean()),
        "ROC_AUC": metrics["ROC_AUC"], "PR_AUC": metrics["PR_AUC"],
        "F1": metrics["F1"], "accuracy": metrics["accuracy"],
        "Brier": metrics["Brier"], "baseline_name": "BaseRate",
        "baseline_Brier": base_brier,
        "Brier_minus_baseline": metrics["Brier"] - base_brier,
    }


def results_table(regression: pd.DataFrame, classification: pd.DataFrame) -> pd.DataFrame:
    """Fold rows plus pooled-OOF and mean-of-folds rows, both scopes."""
    rows = []
    for (scope, target), part in regression.groupby(["scope", "target"]):
        model = part["model"].iloc[0]
        kind = TARGETS[target]["kind"]
        evaluations = [("capped", "y_capped_eval"), ("uncapped", "y_uncapped")] \
            if kind == "growth" else [("level", "y_uncapped")]
        for evaluation, y_column in evaluations:
            fold_rows = []
            for fold, fold_part in part.groupby("fold"):
                row = _regression_row(scope, target, model, evaluation, "fold",
                                      int(fold), int(fold_part["n_train"].iloc[0]),
                                      fold_part, y_column)
                rows.append(row); fold_rows.append(row)
            rows.append(_regression_row(scope, target, model, evaluation,
                                        "pooled_oof", "all", np.nan, part, y_column))
            mean_row = dict(fold_rows[0])
            mean_row.update({
                "aggregation": "mean_of_folds", "fold": "all",
                "n_train": np.nan, "n_test": int(part.shape[0]),
                **{key: float(np.mean([r[key] for r in fold_rows]))
                   for key in ["MAE", "RMSE", "R2", "directional_accuracy",
                               "baseline_MAE", "MAE_minus_baseline"]},
            })
            rows.append(mean_row)
    for (scope, model), part in classification.groupby(["scope", "model"]):
        for variant in ["raw", "calibrated"]:
            fold_rows = []
            for fold, fold_part in part.groupby("fold"):
                row = _classification_row(scope, model, variant, "fold", int(fold),
                                          int(fold_part["n_train"].iloc[0]), fold_part)
                rows.append(row); fold_rows.append(row)
            rows.append(_classification_row(scope, model, variant, "pooled_oof",
                                            "all", np.nan, part))
            mean_row = dict(fold_rows[0])
            mean_row.update({
                "aggregation": "mean_of_folds", "fold": "all",
                "n_train": np.nan, "n_test": int(part.shape[0]),
                **{key: float(np.mean([r[key] for r in fold_rows]))
                   for key in ["prevalence", "ROC_AUC", "PR_AUC", "F1", "accuracy",
                               "Brier", "baseline_Brier", "Brier_minus_baseline"]},
            })
            rows.append(mean_row)
    return pd.DataFrame(rows)


def sector_size_breakdown(regression: pd.DataFrame, classification: pd.DataFrame,
                          selected_classifier: str) -> pd.DataFrame:
    """All-rows pooled OOF breakdown by sector type and trailing size."""
    rows = []
    growth = regression[(regression.scope == "all_rows")
                        & (regression.target == "profit_growth")]
    profit_up = classification[(classification.scope == "all_rows")
                               & (classification.model == selected_classifier)]
    for grouping, column in [("sector_type", "sector_type"),
                             ("size_trailing", "size_trailing")]:
        for group, part in growth.groupby(column, dropna=False):
            y, pred = part["y_capped_eval"].to_numpy(float), part["prediction"].to_numpy(float)
            metrics = regression_metrics(y, pred)
            rows.append({
                "target": "profit_growth", "model": part["model"].iloc[0],
                "grouping": grouping, "group": str(group), "n": len(part),
                "descriptive_only": len(part) < DESCRIPTIVE_ONLY_N,
                "MAE_capped": metrics["MAE"],
                "baseline_MAE_capped": float(np.mean(np.abs(y))),
                "directional_accuracy": metrics["directional_accuracy"],
            })
        for group, part in profit_up.groupby(column, dropna=False):
            y = part["label_profit_up"].to_numpy(int)
            prob = part["probability_calibrated"].to_numpy(float)
            metrics = classification_metrics(y, prob) if len(np.unique(y)) == 2 else {}
            rows.append({
                "target": "profit_up", "model": selected_classifier,
                "grouping": grouping, "group": str(group), "n": len(part),
                "descriptive_only": len(part) < DESCRIPTIVE_ONLY_N,
                "prevalence": float(y.mean()),
                "ROC_AUC": metrics.get("ROC_AUC", np.nan),
                "Brier_calibrated": float(np.mean((y - prob) ** 2)),
                "baseline_Brier": float(np.mean(
                    (y - part["base_rate_probability"].to_numpy(float)) ** 2)),
            })
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------
# Paired statistical comparisons
# --------------------------------------------------------------------------

def _bootstrap_means(values: np.ndarray, reps: int, rng: np.random.Generator,
                     chunk: int = 1000) -> np.ndarray:
    n = len(values)
    out = np.empty(reps)
    for start in range(0, reps, chunk):
        take = min(chunk, reps - start)
        idx = rng.integers(0, n, size=(take, n))
        out[start:start + take] = values[idx].mean(axis=1)
    return out


def _cluster_bootstrap_means(diff: np.ndarray, groups: np.ndarray, reps: int,
                             rng: np.random.Generator, chunk: int = 500) -> np.ndarray:
    """Resample whole tickers; mean diff recomputed over resampled rows."""
    frame = pd.DataFrame({"g": groups, "d": diff}).groupby("g")["d"].agg(["sum", "count"])
    sums, counts = frame["sum"].to_numpy(float), frame["count"].to_numpy(float)
    n_groups = len(frame)
    out = np.empty(reps)
    for start in range(0, reps, chunk):
        take = min(chunk, reps - start)
        idx = rng.integers(0, n_groups, size=(take, n_groups))
        out[start:start + take] = sums[idx].sum(axis=1) / counts[idx].sum(axis=1)
    return out


def paired_comparison(diff: np.ndarray, groups: np.ndarray, baseline_loss: float,
                      reps: int = 10000, cluster_reps: int = 2000,
                      seed: int = SEED) -> dict:
    """Loss differential (model - baseline; negative = model better)."""
    diff = np.asarray(diff, dtype=float)
    n = len(diff)
    mean_diff = float(diff.mean())
    rng = np.random.default_rng(seed)
    boot = _bootstrap_means(diff, reps, rng)
    cluster_boot = _cluster_bootstrap_means(diff, np.asarray(groups), cluster_reps, rng)
    # Diebold-Mariano-type statistic: mean loss differential over its
    # standard error. Rows are a panel (many tickers x quarters), not one
    # time series, so this iid form is an approximation; the ticker-cluster
    # bootstrap CI above is the dependence-robust companion.
    dm_stat = mean_diff / (diff.std(ddof=1) / math.sqrt(n)) if diff.std(ddof=1) > 0 else np.nan
    dm_p = math.erfc(abs(dm_stat) / math.sqrt(2)) if np.isfinite(dm_stat) else np.nan
    # +1 correction: a bootstrap p-value is never exactly zero.
    boot_p = 2 * min((np.sum(boot >= 0) + 1) / (reps + 1),
                     (np.sum(boot <= 0) + 1) / (reps + 1))
    cluster_p = 2 * min((np.sum(cluster_boot >= 0) + 1) / (cluster_reps + 1),
                        (np.sum(cluster_boot <= 0) + 1) / (cluster_reps + 1))
    return {
        "n": n,
        "n_tickers": int(len(np.unique(groups))),
        "mean_loss_diff_model_minus_baseline": mean_diff,
        "relative_diff_vs_baseline_pct": 100 * mean_diff / baseline_loss if baseline_loss else np.nan,
        "bootstrap_ci_low": float(np.quantile(boot, 0.025)),
        "bootstrap_ci_high": float(np.quantile(boot, 0.975)),
        "bootstrap_p_two_sided": min(boot_p, 1.0),
        "cluster_bootstrap_ci_low": float(np.quantile(cluster_boot, 0.025)),
        "cluster_bootstrap_ci_high": float(np.quantile(cluster_boot, 0.975)),
        "cluster_bootstrap_p_two_sided": min(cluster_p, 1.0),
        "dm_statistic": float(dm_stat),
        "dm_p_two_sided": float(dm_p),
        "share_rows_model_better": float(np.mean(diff < 0)),
        "bootstrap_reps": reps,
        "cluster_bootstrap_reps": cluster_reps,
        "seed": seed,
    }


def statistical_comparisons(regression: pd.DataFrame, classification: pd.DataFrame,
                            selected_classifier: str, reps: int,
                            cluster_reps: int) -> pd.DataFrame:
    rows = []
    for scope in ["all_rows", "reliable_only"]:
        for target, part in regression[regression.scope == scope].groupby("target"):
            kind = TARGETS[target]["kind"]
            evaluations = [("capped", "y_capped_eval"), ("uncapped", "y_uncapped")] \
                if kind == "growth" else [("level", "y_uncapped")]
            for evaluation, y_column in evaluations:
                y = part[y_column].to_numpy(float)
                model_loss = np.abs(y - part["prediction"].to_numpy(float))
                baseline_loss = np.abs(y - part["baseline_prediction"].to_numpy(float))
                rows.append({
                    "scope": scope, "target": target, "model": part["model"].iloc[0],
                    "comparison": f"{part['model'].iloc[0]} vs {part['baseline_name'].iloc[0]}",
                    "evaluation": evaluation, "loss": "absolute_error",
                    "model_loss_mean": float(model_loss.mean()),
                    "baseline_loss_mean": float(baseline_loss.mean()),
                    **paired_comparison(model_loss - baseline_loss,
                                        part["Ticker"].to_numpy(),
                                        float(baseline_loss.mean()),
                                        reps, cluster_reps),
                })
        part = classification[(classification.scope == scope)
                              & (classification.model == selected_classifier)]
        y = part["label_profit_up"].to_numpy(float)
        for variant, column, baseline_column, baseline_name in [
                ("calibrated", "probability_calibrated", "base_rate_probability", "BaseRate"),
                ("calibrated_vs_raw", "probability_calibrated", "probability_raw", "RawUncalibrated")]:
            model_loss = (y - part[column].to_numpy(float)) ** 2
            baseline_loss = (y - part[baseline_column].to_numpy(float)) ** 2
            rows.append({
                "scope": scope, "target": "profit_up", "model": selected_classifier,
                "comparison": f"{selected_classifier} calibrated vs {baseline_name}",
                "evaluation": variant, "loss": "brier",
                "model_loss_mean": float(model_loss.mean()),
                "baseline_loss_mean": float(baseline_loss.mean()),
                **paired_comparison(model_loss - baseline_loss,
                                    part["Ticker"].to_numpy(),
                                    float(baseline_loss.mean()),
                                    reps, cluster_reps),
            })
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-dir", default="data/processed/v1_2026-12-15")
    parser.add_argument("--output-dir", default="ml/validation_results")
    parser.add_argument("--checkpoint-dir", default="ml/validation_results/checkpoints")
    parser.add_argument("--date-suffix", default="2026-12-16")
    parser.add_argument("--bootstrap-reps", type=int, default=10000)
    parser.add_argument("--cluster-bootstrap-reps", type=int, default=2000)
    args = parser.parse_args()

    dataset_dir, output_dir = Path(args.dataset_dir), Path(args.output_dir)
    checkpoint_dir = Path(args.checkpoint_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    data, candidates, manifest = load_data(dataset_dir)
    models = headline_models(Path("ml/phase3_results/regression_summary.csv"))
    print(f"Dataset {manifest['dataset_version']}: {len(data)} rows, "
          f"{int(data['is_point_in_time_reliable'].sum())} point-in-time reliable; "
          f"{len(candidates)} manifest predictive columns, "
          f"{len(model_feature_columns(candidates))} model features "
          f"(Fiscal Year excluded).", flush=True)
    print("Headline models:", models, flush=True)
    n_regression_fits = len(TARGETS) * len(FOLDS) * 2
    n_classification_fits = len(classifiers()) * len(FOLDS) * 2
    print(f"Fit plan: {n_regression_fits} regression + {n_classification_fits} "
          f"classification (+{n_classification_fits} Platt calibrators) "
          f"= {n_regression_fits + n_classification_fits} headline fits "
          f"(all_rows + reliable_only), checkpointed per fit.", flush=True)

    started = time.time()
    regression_frames, classification_frames = [], []
    for scope in ["all_rows", "reliable_only"]:
        regression_frames.append(regression_oof(
            data, candidates, models, scope,
            checkpoint_dir / f"regression_oof_{scope}.csv"))
        classification_frames.append(classification_oof(
            data, candidates, scope,
            checkpoint_dir / f"classification_oof_{scope}.csv"))
    regression = pd.concat(regression_frames, ignore_index=True)
    classification = pd.concat(classification_frames, ignore_index=True)
    print(f"OOF generation done in {time.time() - started:.1f}s", flush=True)

    # Selected classifier from the all-rows calibrated comparison, matching
    # train_models.main (mean calibrated Brier across folds).
    fold_metrics = []
    all_rows_class = classification[classification.scope == "all_rows"]
    for (fold, model), part in all_rows_class.groupby(["fold", "model"]):
        metrics = classification_metrics(
            part["label_profit_up"], part["probability_calibrated"])
        fold_metrics.append({"fold": fold, "model": model, "calibrated": True,
                             "Brier": metrics["Brier"], "ROC_AUC": metrics["ROC_AUC"]})
    selected = select_final_classifier(pd.DataFrame(fold_metrics))
    print("Selected profit_up classifier (mean calibrated Brier):", selected, flush=True)

    probabilities = classification[[
        "scope", "fold", "model", "row_key", "Ticker", "Macro Quarter",
        "sector_type", "size_trailing", "is_point_in_time_reliable",
        "label_profit_up", "probability_raw", "probability_calibrated",
        "base_rate_probability"]].copy()
    probabilities["selected_model"] = probabilities["model"] == selected
    probabilities_path = output_dir / f"FinIntel-Prediction-Probabilities-{args.date_suffix}.csv"
    probabilities.to_csv(probabilities_path, index=False)

    results = results_table(regression, classification)
    results_path = output_dir / f"FinIntel-Reliable-Only-Results-{args.date_suffix}.csv"
    results.to_csv(results_path, index=False)

    breakdown = sector_size_breakdown(regression, classification, selected)
    breakdown_path = output_dir / f"FinIntel-Sector-Size-Breakdown-{args.date_suffix}.csv"
    breakdown.to_csv(breakdown_path, index=False)

    comparisons = statistical_comparisons(
        regression, classification, selected,
        args.bootstrap_reps, args.cluster_bootstrap_reps)
    comparisons_path = output_dir / f"FinIntel-Statistical-Comparisons-{args.date_suffix}.csv"
    comparisons.to_csv(comparisons_path, index=False)

    for path in [probabilities_path, results_path, breakdown_path, comparisons_path]:
        print("Wrote", path, flush=True)
    print(f"Total runtime {time.time() - started:.1f}s", flush=True)


if __name__ == "__main__":
    main()
