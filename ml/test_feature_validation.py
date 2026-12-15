import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

from preprocessing import TrainQuantileClipper, build_preprocessor, model_feature_columns
from validate_features import profile_features, recommendation


class FeatureValidationTests(unittest.TestCase):
    def test_fiscal_year_excluded_from_model_features(self):
        self.assertEqual(model_feature_columns(["Fiscal Year", "Revenue"]), ["Revenue"])
        self.assertEqual(recommendation("Fiscal Year", 0)[0], "exclude")

    def test_clipper_learns_bounds_from_training_only(self):
        clipper = TrainQuantileClipper(0, 1).fit(np.array([[0.0], [10.0]]))
        transformed = clipper.transform(np.array([[-100.0], [100.0]]))
        self.assertEqual(transformed.ravel().tolist(), [0.0, 10.0])

    def test_preprocessor_handles_missing_and_unknown_category(self):
        candidates = ["Fiscal Year", "Fiscal Period", "Size_Trailing (leakage-fixed)",
                      "Revenue", "eng_net_margin"]
        train = pd.DataFrame({
            "Fiscal Year": [2021, 2022, 2023],
            "Fiscal Period": ["Q1", "Q2", "Q3"],
            "Size_Trailing (leakage-fixed)": ["Small", "Medium", "Large"],
            "Revenue": [100.0, np.nan, -1000.0],
            "eng_net_margin": [0.1, np.nan, 1000.0],
        })
        test = train.iloc[[0]].copy()
        test["Fiscal Period"] = "Q9"
        test["Revenue"] = 1e12
        preprocessor = build_preprocessor(candidates)
        train_out = preprocessor.fit_transform(train)
        test_out = preprocessor.transform(test)
        if hasattr(train_out, "toarray"):
            train_out, test_out = train_out.toarray(), test_out.toarray()
        self.assertEqual(train_out.shape[1], test_out.shape[1])
        self.assertTrue(np.isfinite(train_out).all())
        self.assertTrue(np.isfinite(test_out).all())

    def test_profile_flags_high_missing_as_optional(self):
        frame = pd.DataFrame({"Dividends Paid": [np.nan, np.nan, 1.0]})
        profile = profile_features(frame, ["Dividends Paid"])
        self.assertEqual(profile.loc[0, "decision"], "optional")


if __name__ == "__main__":
    unittest.main()
