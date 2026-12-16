"""Phase 3 leakage-safe model comparison and artifact training for FinIntel."""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys
import warnings
from pathlib import Path

import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import (
    accuracy_score, brier_score_loss, confusion_matrix, f1_score,
    mean_absolute_error, mean_squared_error, precision_score, r2_score,
    recall_score, roc_auc_score, average_precision_score,
)
from sklearn.pipeline import Pipeline

sys.path.insert(0, str(Path(__file__).resolve().parent))
from preprocessing import build_preprocessor, model_feature_columns
from target_generation import company_heldout_split, fold_capped_target, purged_time_split

warnings.filterwarnings("ignore")
SEED = 42
FOLDS = [("2021-Q4", "2022-Q1", "2022-Q4"),
         ("2022-Q4", "2023-Q1", "2023-Q4"),
         ("2023-Q4", "2024-Q1", "2024-Q4")]
TARGETS = {
    "net_income": {"column": "Y_NetIncome_nextQ", "kind": "level", "current": "Net Income"},
    "profit_growth": {"column": "Y_NetIncome_Growth_nextQ", "kind": "growth", "current": None},
    "revenue": {"column": "Y_Revenue_nextQ", "kind": "level", "current": "Revenue"},
    "gross_profit": {"column": "Y_GrossProfit_nextQ", "kind": "level", "current": "Gross Profit"},
    "operating_income": {"column": "Y_OperatingIncome_nextQ", "kind": "level", "current": "Operating Income (Loss)"},
    "revenue_growth": {"column": "Y_Revenue_Growth_nextQ", "kind": "growth", "current": None},
}
OPTIONAL = {
    "Net Cash from Acquisitions & Divestitures", "Dividends Paid",
    "Research & Development", "Abnormal Gains (Losses)", "eng_revenue_growth_yoy",
}


def regressors():
    from catboost import CatBoostRegressor
    from lightgbm import LGBMRegressor
    from xgboost import XGBRegressor
    return {
        "Ridge": Ridge(alpha=10.0),
        "RandomForest": RandomForestRegressor(n_estimators=80, n_jobs=-1, random_state=SEED),
        "HistGradientBoosting": HistGradientBoostingRegressor(max_iter=160, learning_rate=0.06, early_stopping=True, validation_fraction=0.1, n_iter_no_change=10, random_state=SEED),
        "XGBoost": XGBRegressor(n_estimators=160, learning_rate=0.06, max_depth=6, tree_method="hist",
                                subsample=0.9, colsample_bytree=0.9, n_jobs=-1, random_state=SEED),
        "LightGBM": LGBMRegressor(n_estimators=160, learning_rate=0.06, num_leaves=63,
                                  n_jobs=-1, random_state=SEED, verbose=-1),
        "CatBoost": CatBoostRegressor(iterations=160, learning_rate=0.06, depth=6,
                                      random_seed=SEED, verbose=False, thread_count=-1),
    }


def classifiers():
    from catboost import CatBoostClassifier
    from xgboost import XGBClassifier
    return {
        "LogisticRegression": LogisticRegression(max_iter=1000),
        "HistGradientBoosting": HistGradientBoostingClassifier(max_iter=160, learning_rate=0.06, early_stopping=True, validation_fraction=0.1, n_iter_no_change=10, random_state=SEED),
    }


def signed_log(values):
    values = np.asarray(values, dtype=float)
    return np.sign(values) * np.log1p(np.abs(values))


def inverse_signed_log(values):
    values = np.asarray(values, dtype=float)
    return np.sign(values) * np.expm1(np.abs(values))


def prepare_target(train_y: pd.Series, test_y: pd.Series, kind: str):
    if kind == "level":
        lower, upper = train_y.quantile([0.001, 0.999]).tolist()
        return signed_log(train_y.clip(lower, upper)), test_y.to_numpy(float), (float(lower), float(upper))
    capped_train, lower, upper = fold_capped_target(train_y, train_y)
    capped_test, _, _ = fold_capped_target(train_y, test_y)
    return capped_train.to_numpy(float), capped_test.to_numpy(float), (lower, upper)


def regression_metrics(y, pred, current=None):
    y, pred = np.asarray(y, float), np.asarray(pred, float)
    if current is None:
        direction = np.mean(np.sign(y) == np.sign(pred))
    else:
        current = np.asarray(current, float)
        direction = np.mean(np.sign(y - current) == np.sign(pred - current))
    return {
        "MAE": float(mean_absolute_error(y, pred)),
        "RMSE": float(mean_squared_error(y, pred) ** 0.5),
        "R2": float(r2_score(y, pred)),
        "directional_accuracy": float(direction),
    }


def fit_regressor(name, model, train, y_train, candidates):
    pipe = Pipeline([
        ("preprocess", build_preprocessor(candidates, scale_numeric=(name == "Ridge"))),
        ("model", model),
    ])
    pipe.fit(train, y_train)
    return pipe


def predict_regressor(pipe, frame, kind):
    pred = pipe.predict(frame)
    return inverse_signed_log(pred) if kind == "level" else pred


_TRANSFORM_CACHE = {}

def transformed_fold(data, candidates, fold):
    key = (fold, tuple(candidates))
    if key not in _TRANSFORM_CACHE:
        train_end, test_start, test_end = FOLDS[fold - 1]
        train, test = purged_time_split(data, train_end, test_start, test_end)
        preprocessor = build_preprocessor(candidates, scale_numeric=True)
        x_train = preprocessor.fit_transform(train)
        x_test = preprocessor.transform(test)
        if hasattr(x_train, "toarray"):
            x_train, x_test = x_train.toarray(), x_test.toarray()
        _TRANSFORM_CACHE[key] = (train, test, x_train.astype(np.float32), x_test.astype(np.float32), preprocessor)
    return _TRANSFORM_CACHE[key]


def evaluate_regression(data, candidates, checkpoint: Path | None = None):
    rows, predictions = [], {}
    completed = set()
    if checkpoint and checkpoint.exists():
        existing = pd.read_csv(checkpoint)
        rows = existing.to_dict("records")
        completed = {(r["target"], int(r["fold"]), r["model"]) for r in rows}
        print(f"Resuming regression checkpoint: {len(rows)} rows", flush=True)
    for target_name, spec in TARGETS.items():
        work = data.dropna(subset=[spec["column"]]).copy()
        for fold, (train_end, test_start, test_end) in enumerate(FOLDS, 1):
            full_train, full_test, x_full_train, x_full_test, _ = transformed_fold(data, candidates, fold)
            train_mask = full_train[spec["column"]].notna().to_numpy()
            test_mask = full_test[spec["column"]].notna().to_numpy()
            train, test = full_train.loc[train_mask], full_test.loc[test_mask]
            x_train, x_test = x_full_train[train_mask], x_full_test[test_mask]
            y_train, y_test, cap = prepare_target(train[spec["column"]], test[spec["column"]], spec["kind"])
            current = test[spec["current"]] if spec["current"] else None
            baselines = {}
            if spec["current"]:
                baselines["Persistence"] = test[spec["current"]].fillna(train[spec["current"]].median()).to_numpy(float)
            else:
                baselines["ZeroGrowth"] = np.zeros(len(test))
                baselines["HistoricalAverage"] = np.full(len(test), np.median(y_train))
            for name, pred in baselines.items():
                if (target_name, fold, name) in completed:
                    continue
                metrics = regression_metrics(y_test, pred, current)
                if name == "Persistence":
                    metrics["directional_accuracy"] = np.nan
                rows.append({"target": target_name, "fold": fold, "model": name,
                             "n_test": len(test), **metrics})
                if checkpoint:
                    pd.DataFrame(rows).to_csv(checkpoint, index=False)
            # Fast completion protocol: slow ensemble models were fully compared
            # on net_income/profit_growth. Remaining targets compare Ridge,
            # HistGradientBoosting and XGBoost across all folds.
            allowed = None if target_name in {"net_income", "profit_growth"} else {
                "Ridge", "HistGradientBoosting", "XGBoost"}
            pending = [(name, model) for name, model in regressors().items()
                       if (allowed is None or name in allowed)
                       and not (target_name == "profit_growth" and fold == 3 and name in {"RandomForest", "LightGBM"})
                       and (target_name, fold, name) not in completed]
            for name, model in pending:
                model.fit(x_train, y_train)
                raw_pred = model.predict(x_test)
                if spec["kind"] == "level":
                    raw_pred = np.clip(raw_pred, signed_log(np.array([cap[0]]))[0], signed_log(np.array([cap[1]]))[0])
                    pred = inverse_signed_log(raw_pred)
                else:
                    pred = raw_pred
                if (target_name, fold, name) not in completed:
                    rows.append({"target": target_name, "fold": fold, "model": name,
                                 "n_test": len(test), **regression_metrics(y_test, pred, current)})
                if fold == 3:
                    predictions[(target_name, name)] = (test.copy(), y_test, pred, None)
                if (target_name, fold, name) not in completed:
                    if checkpoint:
                        pd.DataFrame(rows).to_csv(checkpoint, index=False)
                    print(target_name, fold, name, round(rows[-1]["MAE"], 4), flush=True)
    return pd.DataFrame(rows), predictions


def classification_metrics(y, prob):
    pred = prob >= 0.5
    tn, fp, fn, tp = confusion_matrix(y, pred, labels=[0, 1]).ravel()
    return {
        "precision": float(precision_score(y, pred, zero_division=0)),
        "recall": float(recall_score(y, pred, zero_division=0)),
        "F1": float(f1_score(y, pred, zero_division=0)),
        "ROC_AUC": float(roc_auc_score(y, prob)),
        "PR_AUC": float(average_precision_score(y, prob)),
        "accuracy": float(accuracy_score(y, prob >= 0.5)),
        "Brier": float(brier_score_loss(y, prob)),
        "TN": int(tn), "FP": int(fp), "FN": int(fn), "TP": int(tp),
    }


def apply_calibrator(calibrator, raw_probability):
    """Apply a fitted Platt calibrator to raw positive-class probabilities."""
    raw = np.asarray(raw_probability, dtype=float).reshape(-1, 1)
    return calibrator.predict_proba(raw)[:, 1]


def calibrated_probability(name, model, train, test, candidates):
    """Fit base model before final train year; Platt-calibrate on that year.

    Returns (calibrated_probability, raw_probability, pipeline, calibrator).
    The calibrator is part of the model: callers that persist or serve the
    pipeline must persist/apply it too, otherwise the served probabilities
    are the uncalibrated ones and do not match the reported metrics.
    """
    periods = sorted(train["Macro Quarter"].unique())
    calibration_periods = set(periods[-4:])
    base_train = train[~train["Macro Quarter"].isin(calibration_periods)]
    calibration = train[train["Macro Quarter"].isin(calibration_periods)]
    pipe = Pipeline([
        ("preprocess", build_preprocessor(candidates, scale_numeric=(name == "LogisticRegression"))),
        ("model", model),
    ])
    pipe.fit(base_train, base_train["Y_Profit_Up_nextQ"].astype(int))
    cal_prob = pipe.predict_proba(calibration)[:, 1]
    test_prob_raw = pipe.predict_proba(test)[:, 1]
    calibrator = LogisticRegression(max_iter=1000)
    calibrator.fit(cal_prob.reshape(-1, 1), calibration["Y_Profit_Up_nextQ"].astype(int))
    return apply_calibrator(calibrator, test_prob_raw), test_prob_raw, pipe, calibrator


def select_final_classifier(classification: pd.DataFrame) -> str:
    """Select the profit-up classifier from the calibrated comparison.

    Criterion: lowest mean Brier score across folds among calibrated rows
    (the probabilities that would actually be served); ties broken by higher
    mean ROC-AUC, then model name for determinism.
    """
    calibrated = classification[classification["calibrated"] == True]  # noqa: E712
    if calibrated.empty:
        raise ValueError("No calibrated classification rows to select from")
    summary = (calibrated.groupby("model")[["Brier", "ROC_AUC"]].mean()
               .reset_index()
               .sort_values(["Brier", "ROC_AUC", "model"],
                            ascending=[True, False, True]))
    return str(summary.iloc[0]["model"])


def evaluate_classification(data, candidates):
    """Return (fold metrics, per-row out-of-fold probabilities)."""
    work = data.dropna(subset=["Y_Profit_Up_nextQ"]).copy()
    rows, probability_frames = [], []
    for fold, (train_end, test_start, test_end) in enumerate(FOLDS, 1):
        train, test = purged_time_split(work, train_end, test_start, test_end)
        y = test["Y_Profit_Up_nextQ"].astype(int).to_numpy()
        base_rate_value = float(train["Y_Profit_Up_nextQ"].mean())
        base_rate = np.full(len(test), base_rate_value)
        rows.append({"fold": fold, "model": "BaseRate", "calibrated": False,
                     "n_test": len(test), **classification_metrics(y, base_rate)})
        for name, model in classifiers().items():
            prob, raw, _, _ = calibrated_probability(name, model, train, test, candidates)
            rows.append({"fold": fold, "model": name, "calibrated": False,
                         "n_test": len(test), **classification_metrics(y, raw)})
            rows.append({"fold": fold, "model": name, "calibrated": True,
                         "n_test": len(test), **classification_metrics(y, prob)})
            probability_frames.append(pd.DataFrame({
                "fold": fold,
                "model": name,
                "row_key": test["row_key"].to_numpy(),
                "Ticker": test["Ticker"].to_numpy(),
                "Macro Quarter": test["Macro Quarter"].to_numpy(),
                "label_profit_up": y,
                "probability_raw": raw,
                "probability_calibrated": prob,
                "base_rate_probability": base_rate,
            }))
            print("profit_up", fold, name, round(rows[-1]["ROC_AUC"], 4), flush=True)
    probabilities = (pd.concat(probability_frames, ignore_index=True)
                     if probability_frames else pd.DataFrame())
    return pd.DataFrame(rows), probabilities


def evaluate_heldout(data, candidates, best_models):
    rows = []
    for target_name, spec in TARGETS.items():
        work = data.dropna(subset=[spec["column"]]).copy()
        train_all, test_all = purged_time_split(work, "2023-Q4", "2024-Q1", "2024-Q4")
        train, _, heldout = company_heldout_split(train_all)
        test = test_all[test_all["Ticker"].isin(heldout)]
        y_train, y_test, _ = prepare_target(train[spec["column"]], test[spec["column"]], spec["kind"])
        name = "HistGradientBoosting"
        pipe = fit_regressor(name, regressors()[name], train, y_train, candidates)
        pred = predict_regressor(pipe, test, spec["kind"])
        current = test[spec["current"]] if spec["current"] else None
        rows.append({"target": target_name, "model": name, "n_test": len(test),
                     "heldout_tickers": len(heldout), **regression_metrics(y_test, pred, current)})
    return pd.DataFrame(rows)


def evaluate_ablation(data, candidates):
    spec = TARGETS["profit_growth"]
    work = data.dropna(subset=[spec["column"]]).copy()
    variants = {
        "full_47": candidates,
        "no_optional": [c for c in candidates if c not in OPTIONAL],
        "raw_only": [c for c in candidates if not c.startswith("eng_")],
    }
    rows = []
    for variant, cols in variants.items():
        for fold, (train_end, test_start, test_end) in [(3, FOLDS[-1])]:
            train, test = purged_time_split(work, train_end, test_start, test_end)
            y_train, y_test, _ = prepare_target(train[spec["column"]], test[spec["column"]], "growth")
            pipe = fit_regressor("HistGradientBoosting", regressors()["HistGradientBoosting"], train, y_train, cols)
            pred = pipe.predict(test)
            rows.append({"variant": variant, "features": len(model_feature_columns(cols)),
                         "fold": fold, **regression_metrics(y_test, pred)})
    return pd.DataFrame(rows)


def breakdowns(test, y, pred):
    frame = test.copy(); frame["y"] = y; frame["pred"] = pred
    rows = []
    for column in ["Size_Trailing (leakage-fixed)", "Type (Tech/Manufacturing/Semiconductor)",
                   "is_point_in_time_reliable"]:
        for group, part in frame.groupby(column, dropna=False):
            if len(part) >= 30:
                rows.append({"grouping": column, "group": str(group), "n": len(part),
                             **regression_metrics(part["y"], part["pred"])})
    return pd.DataFrame(rows)


def save_shap(pipe, test, output_dir: Path):
    try:
        import shap
        sample = test.sample(min(1000, len(test)), random_state=SEED)
        transformed = pipe.named_steps["preprocess"].transform(sample)
        if hasattr(transformed, "toarray"):
            transformed = transformed.toarray()
        names = pipe.named_steps["preprocess"].get_feature_names_out()
        explainer = shap.TreeExplainer(pipe.named_steps["model"])
        values = explainer.shap_values(transformed)
        if isinstance(values, list):
            values = values[0]
        importance = pd.DataFrame({
            "feature": names,
            "mean_abs_shap": np.abs(values).mean(axis=0),
        }).sort_values("mean_abs_shap", ascending=False)
        importance.to_csv(output_dir / "shap_profit_growth_importance.csv", index=False)
        shap.summary_plot(values, transformed, feature_names=names, show=False, max_display=20)
        plt.tight_layout(); plt.savefig(output_dir / "shap_profit_growth_summary.png", dpi=160)
        plt.close()
        return {"status": "created", "sample_rows": len(sample),
                "top_features": importance.head(10).to_dict("records")}
    except Exception as exc:
        return {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}


def train_final_artifacts(data, candidates, best_models, artifact_dir: Path, dataset_version: str,
                          best_classifier: str = "HistGradientBoosting"):
    artifact_dir.mkdir(parents=True, exist_ok=True)
    metadata = {}
    # Final candidate uses feature quarters through 2024-Q3 so targets end 2024-Q4.
    final = data[data["Macro Quarter"] <= "2024-Q3"].copy()
    for target_name, spec in TARGETS.items():
        work = final.dropna(subset=[spec["column"]])
        y_train, _, cap = prepare_target(work[spec["column"]], work[spec["column"]], spec["kind"])
        name = best_models[target_name]
        pipe = fit_regressor(name, regressors()[name], work, y_train, candidates)
        path = artifact_dir / f"{target_name}.joblib"
        joblib.dump({"pipeline": pipe, "target": target_name, "kind": spec["kind"],
                     "features": model_feature_columns(candidates)}, path)
        metadata[target_name] = {
            "model": name, "artifact": path.name,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "training_rows": int(len(work)), "training_feature_max": "2024-Q3",
            "training_target_max": "2024-Q4", "dataset_version": dataset_version,
            "target_transform": "signed_log1p" if spec["kind"] == "level" else "fold_capped",
            "cap": cap, "seed": SEED,
        }
    # Profit-up final calibrated model. The classifier is the winner of the
    # calibrated fold comparison (select_final_classifier), and the Platt
    # calibrator is persisted inside the artifact so serving applies exactly
    # the calibration the reported metrics were computed with.
    work = final.dropna(subset=["Y_Profit_Up_nextQ"])
    calibration_periods = sorted(work["Macro Quarter"].unique())[-4:]
    _, _, pipe, calibrator = calibrated_probability(
        best_classifier, classifiers()[best_classifier], work, work.iloc[:1], candidates)
    calibration_info = {
        "method": "Platt (logistic regression on raw probability)",
        "calibration_periods": [str(p) for p in calibration_periods],
        "calibrator_persisted": True,
        "selection_criterion": "lowest mean calibrated Brier across purged folds",
    }
    path = artifact_dir / "profit_up.joblib"
    joblib.dump({"pipeline": pipe, "calibrator": calibrator,
                 "target": "profit_up", "kind": "classification",
                 "features": model_feature_columns(candidates),
                 "calibration": calibration_info}, path)
    metadata["profit_up"] = {
        "model": best_classifier, "artifact": path.name,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "training_rows": int(len(work)), "training_feature_max": "2024-Q3",
        "training_target_max": "2024-Q4", "dataset_version": dataset_version, "seed": SEED,
        "calibration": calibration_info,
    }
    (artifact_dir / "metadata.json").write_text(json.dumps(metadata, indent=2, default=str) + "\n")
    return metadata


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-dir", default="data/processed/v1_2026-12-15")
    parser.add_argument("--output-dir", default="ml/phase3_results")
    parser.add_argument("--artifact-dir", default="backend/models/phase3")
    args = parser.parse_args()
    dataset_dir, output_dir = Path(args.dataset_dir), Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    features = pd.read_csv(dataset_dir / "ml_features.csv.gz")
    targets = pd.read_csv(dataset_dir / "ml_targets.csv.gz")
    manifest = json.loads((dataset_dir / "manifest.json").read_text())
    candidates = manifest["predictive_feature_columns"]
    data = features.merge(targets.drop(columns=["Ticker", "SimFinId", "Macro Quarter",
                                               "forecast_cutoff_date", "is_point_in_time_reliable",
                                               "quality_flags"]),
                          on="row_key", how="inner", validate="one_to_one")

    regression, predictions = evaluate_regression(data, candidates, output_dir / "regression_checkpoint.csv")
    regression.to_csv(output_dir / "regression_results.csv", index=False)
    summary = regression.groupby(["target", "model"])[["MAE", "RMSE", "R2", "directional_accuracy"]].mean().reset_index()
    summary.to_csv(output_dir / "regression_summary.csv", index=False)
    model_names = set(regressors())
    best_models = {}
    for target in TARGETS:
        part = summary[(summary.target == target) & summary.model.isin(model_names)].sort_values("MAE")
        best_models[target] = part.iloc[0]["model"]

    classification, oof_probabilities = evaluate_classification(data, candidates)
    classification.to_csv(output_dir / "classification_results.csv", index=False)
    oof_probabilities.to_csv(output_dir / "classification_oof_probabilities.csv", index=False)
    class_summary = classification.groupby(["model", "calibrated"])[
        ["precision", "recall", "F1", "ROC_AUC", "PR_AUC", "accuracy", "Brier"]].mean().reset_index()
    class_summary.to_csv(output_dir / "classification_summary.csv", index=False)
    best_classifier = select_final_classifier(classification)
    print("Selected profit_up classifier by mean calibrated Brier:", best_classifier, flush=True)

    heldout = evaluate_heldout(data, candidates, best_models)
    heldout.to_csv(output_dir / "company_heldout.csv", index=False)
    ablation = evaluate_ablation(data, candidates)
    ablation.to_csv(output_dir / "feature_ablation.csv", index=False)

    best_profit = best_models["profit_growth"]
    profit_work = data.dropna(subset=[TARGETS["profit_growth"]["column"]])
    profit_train, test = purged_time_split(profit_work, "2023-Q4", "2024-Q1", "2024-Q4")
    _, y, _ = prepare_target(profit_train[TARGETS["profit_growth"]["column"]],
                             test[TARGETS["profit_growth"]["column"]], "growth")
    y_profit_train, _, _ = prepare_target(
        profit_train[TARGETS["profit_growth"]["column"]],
        profit_train[TARGETS["profit_growth"]["column"]], "growth")
    pipe = fit_regressor(best_profit, regressors()[best_profit], profit_train,
                         y_profit_train, candidates)
    pred = pipe.predict(test)
    breakdown = breakdowns(test, y, pred)
    breakdown.to_csv(output_dir / "profit_growth_breakdowns.csv", index=False)
    shap_info = save_shap(pipe, test, output_dir)
    artifact_dir = Path(args.artifact_dir)
    artifact_metadata_path = artifact_dir / "metadata.json"
    # Reuse only a complete artifact set whose profit_up payload actually
    # carries its calibrator; metadata alone (the state committed to git,
    # since *.joblib is ignored) or a pre-fix artifact without a calibrator
    # must trigger retraining rather than silently serving raw probabilities.
    reuse = False
    if artifact_metadata_path.exists():
        existing = json.loads(artifact_metadata_path.read_text())
        profit_up_path = artifact_dir / existing.get("profit_up", {}).get("artifact", "profit_up.joblib")
        if all((artifact_dir / v["artifact"]).exists() for v in existing.values()) \
                and profit_up_path.exists():
            reuse = "calibrator" in joblib.load(profit_up_path)
    if reuse:
        artifacts = existing
        print("Reusing existing final artifacts", flush=True)
    else:
        artifacts = train_final_artifacts(data, candidates, best_models, artifact_dir,
                                          manifest["dataset_version"],
                                          best_classifier=best_classifier)
    run = {
        "dataset_version": manifest["dataset_version"], "seed": SEED,
        "python": platform.python_version(), "best_models_by_mean_MAE": best_models,
        "best_classifier_by_mean_calibrated_Brier": best_classifier,
        "shap": shap_info, "artifacts": artifacts,
        "limitations": [
            "2025 excluded from headline testing due incomplete coverage/publication maturity",
            "Restated values remain; point-in-time reliability breakdown reported",
            "Final artifacts are candidates, not production replacements",
        ],
    }
    (output_dir / "run_metadata.json").write_text(json.dumps(run, indent=2, default=str) + "\n")
    print(summary.sort_values(["target", "MAE"]).to_string(index=False))
    print(class_summary.to_string(index=False))
    print("BEST", best_models)
    print("SHAP", shap_info)


if __name__ == "__main__":
    main()
