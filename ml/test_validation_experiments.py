"""Tests for calibration persistence/selection and validation statistics."""
import sys
import unittest
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

from train_models import (
    apply_calibrator, calibrated_probability, classifiers, select_final_classifier,
)
from validation_experiments import paired_comparison, sector_size_breakdown


def _synthetic_profit_up(n_per_quarter=60, seed=0):
    rng = np.random.RandomState(seed)
    frames = []
    for qi in range(10):
        quarter = f"{2020 + qi // 4}-Q{qi % 4 + 1}"
        signal = rng.randn(n_per_quarter)
        label = (rng.rand(n_per_quarter) < 1 / (1 + np.exp(-signal))).astype(int)
        frames.append(pd.DataFrame({
            "Macro Quarter": quarter,
            "eng_net_margin": signal,
            "Revenue": rng.randn(n_per_quarter) * 1000,
            "Y_Profit_Up_nextQ": label,
        }))
    return pd.concat(frames, ignore_index=True)


class CalibrationTests(unittest.TestCase):
    def test_calibrator_returned_and_applies_to_raw_probabilities(self):
        data = _synthetic_profit_up()
        train, test = data.iloc[:480], data.iloc[480:]
        candidates = ["Revenue", "eng_net_margin"]
        calibrated, raw, pipe, calibrator = calibrated_probability(
            "LogisticRegression", classifiers()["LogisticRegression"],
            train, test, candidates)
        np.testing.assert_allclose(calibrated, apply_calibrator(calibrator, raw))
        self.assertTrue(np.all((calibrated >= 0) & (calibrated <= 1)))

    def test_calibrator_survives_joblib_roundtrip_inside_artifact_payload(self):
        data = _synthetic_profit_up()
        train, test = data.iloc[:480], data.iloc[480:]
        candidates = ["Revenue", "eng_net_margin"]
        calibrated, raw, pipe, calibrator = calibrated_probability(
            "LogisticRegression", classifiers()["LogisticRegression"],
            train, test, candidates)
        path = Path(self.id().replace(".", "_") + ".joblib")
        try:
            joblib.dump({"pipeline": pipe, "calibrator": calibrator,
                         "kind": "classification"}, path)
            payload = joblib.load(path)
        finally:
            path.unlink(missing_ok=True)
        self.assertIn("calibrator", payload)
        restored_raw = payload["pipeline"].predict_proba(test)[:, 1]
        np.testing.assert_allclose(
            apply_calibrator(payload["calibrator"], restored_raw), calibrated)

    def test_selection_uses_calibrated_brier_not_raw_or_hardcoded(self):
        classification = pd.DataFrame([
            {"fold": 1, "model": "HistGradientBoosting", "calibrated": True,
             "Brier": 0.24, "ROC_AUC": 0.70},
            {"fold": 2, "model": "HistGradientBoosting", "calibrated": True,
             "Brier": 0.24, "ROC_AUC": 0.70},
            {"fold": 1, "model": "LogisticRegression", "calibrated": True,
             "Brier": 0.22, "ROC_AUC": 0.65},
            {"fold": 2, "model": "LogisticRegression", "calibrated": True,
             "Brier": 0.22, "ROC_AUC": 0.65},
            # A better raw score must not win: serving uses calibrated probs.
            {"fold": 1, "model": "HistGradientBoosting", "calibrated": False,
             "Brier": 0.10, "ROC_AUC": 0.99},
        ])
        self.assertEqual(select_final_classifier(classification), "LogisticRegression")

    def test_selection_requires_calibrated_rows(self):
        classification = pd.DataFrame([
            {"fold": 1, "model": "X", "calibrated": False,
             "Brier": 0.2, "ROC_AUC": 0.6}])
        with self.assertRaises(ValueError):
            select_final_classifier(classification)


class StatisticsTests(unittest.TestCase):
    def test_paired_comparison_detects_clear_improvement(self):
        rng = np.random.RandomState(1)
        diff = -0.5 + rng.randn(2000) * 0.1  # model loss always lower
        groups = np.array([f"T{i % 100}" for i in range(2000)])
        result = paired_comparison(diff, groups, baseline_loss=2.0,
                                   reps=500, cluster_reps=200)
        self.assertLess(result["bootstrap_ci_high"], 0)
        self.assertLess(result["cluster_bootstrap_ci_high"], 0)
        self.assertLess(result["dm_p_two_sided"], 0.001)
        self.assertAlmostEqual(result["relative_diff_vs_baseline_pct"], -25.0, delta=2)

    def test_paired_comparison_null_difference_not_significant(self):
        rng = np.random.RandomState(2)
        diff = rng.randn(2000)
        groups = np.array([f"T{i % 100}" for i in range(2000)])
        result = paired_comparison(diff, groups, baseline_loss=1.0,
                                   reps=500, cluster_reps=200)
        self.assertLess(result["bootstrap_ci_low"], 0)
        self.assertGreater(result["bootstrap_ci_high"], 0)

    def test_breakdown_flags_small_groups_descriptive_only(self):
        regression = pd.DataFrame({
            "scope": ["all_rows"] * 4, "target": ["profit_growth"] * 4,
            "model": ["CatBoost"] * 4,
            "sector_type": ["Tech", "Tech", "Semiconductor", "Semiconductor"],
            "size_trailing": ["Large"] * 4,
            "y_capped_eval": [1.0, -1.0, 0.5, -0.5],
            "prediction": [0.5, -0.5, 0.1, -0.1],
        })
        classification = pd.DataFrame({
            "scope": ["all_rows"] * 4, "model": ["HistGradientBoosting"] * 4,
            "sector_type": ["Tech", "Tech", "Semiconductor", "Semiconductor"],
            "size_trailing": ["Large"] * 4,
            "label_profit_up": [1, 0, 1, 0],
            "probability_calibrated": [0.8, 0.3, 0.6, 0.4],
            "base_rate_probability": [0.5] * 4,
        })
        breakdown = sector_size_breakdown(regression, classification,
                                          "HistGradientBoosting")
        self.assertTrue(breakdown["descriptive_only"].all())
        self.assertEqual(set(breakdown["grouping"]), {"sector_type", "size_trailing"})


if __name__ == "__main__":
    unittest.main()
