import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

from data_cleaning import HEADLINE_X, ORANGE_Y, build_master, validate_modified_alignment
from feature_engineering import build_ml_features, feature_columns
from target_generation import build_ml_targets, fold_capped_target, purged_time_split


def synthetic_source(rows=6):
    data = {
        "Ticker": ["AAA"] * rows,
        "SimFinId": [1] * rows,
        "Currency": ["USD"] * rows,
        "Fiscal Year": [2021, 2021, 2021, 2021, 2022, 2022][:rows],
        "Fiscal Period": ["Q1", "Q2", "Q3", "Q4", "Q1", "Q2"][:rows],
        "Report Date": pd.to_datetime(
            ["2021-03-31", "2021-06-30", "2021-09-30", "2021-12-31",
             "2022-03-31", "2022-06-30"][:rows]),
        "Quarter": ["2021-Q1", "2021-Q2", "2021-Q3", "2021-Q4", "2022-Q1", "2022-Q2"][:rows],
        "Macro Quarter": ["2021-Q1", "2021-Q2", "2021-Q3", "2021-Q4", "2022-Q1", "2022-Q2"][:rows],
        "Publish Date": pd.to_datetime(
            ["2021-05-01", "2021-08-01", "2021-11-01", "2022-02-01",
             "2022-05-01", "2022-08-01"][:rows]),
        "Restated Date": pd.to_datetime(
            ["2021-05-01", "2021-08-01", "2021-11-01", "2022-02-01",
             "2022-05-01", "2022-08-01"][:rows]),
        "Type (Tech/Manufacturing/Semiconductor)": ["Tech"] * rows,
        "Size Category (Small/ Medium/Large based on Revenue)": ["Large"] * rows,
        "Market Sentiment (0-1)": [0.5] * rows,
        "Size_Trailing (leakage-fixed)": ["Large"] * rows,
        "Revenue": [100, 110, 120, 130, 140, 150][:rows],
        "Net Income": [10, 11, 12, 13, 14, -1][:rows],
        "Gross Profit": [40, 44, 48, 52, 56, 60][:rows],
        "Operating Income (Loss)": [20, 22, 24, 26, 28, 30][:rows],
        "Total Current Assets": [200] * rows,
        "Total Noncurrent Assets": [300] * rows,
        "Total Current Liabilities": [100] * rows,
        "Total Noncurrent Liabilities": [100] * rows,
        "Total Equity": [300] * rows,
        "Net Cash from Operating Activities": [15] * rows,
        "Dividends Paid": [-2] * rows,
    }
    for col in HEADLINE_X:
        data.setdefault(col, [1.0] * rows)
    for col in ORANGE_Y:
        data.setdefault(col, [np.nan] * rows)
    data["Y_NetIncome_nextQ"] = [11, 12, 13, 14, -1, np.nan][:rows]
    data["Y_DividendsPaid_nextQ"] = [-2, -2, -2, -2, -2, np.nan][:rows]
    return pd.DataFrame(data)


class DatasetReconstructionTests(unittest.TestCase):
    def setUp(self):
        self.source = synthetic_source()
        self.master = build_master(self.source, "source.xlsx")

    def test_alignment_requires_exact_retained_cells(self):
        modified = self.source.copy()
        result = validate_modified_alignment(modified, self.source)
        self.assertEqual(result["cell_mismatches"], 0)
        modified.loc[0, "Revenue"] = 999
        with self.assertRaises(ValueError):
            validate_modified_alignment(modified, self.source)

    def test_headline_features_exclude_unsafe_and_targets(self):
        features = build_ml_features(self.master)
        self.assertNotIn("Size Category (Small/ Medium/Large based on Revenue)", features)
        self.assertNotIn("Market Sentiment (0-1)", features)
        self.assertTrue(set(ORANGE_Y).isdisjoint(feature_columns(features)))
        self.assertNotIn("Ticker", feature_columns(features))

    def test_engineered_features_do_not_use_future_rows(self):
        before = build_ml_features(self.master)
        changed = self.master.copy()
        changed.loc[changed["Macro Quarter"] == "2022-Q2", "Revenue"] = 999999
        after = build_ml_features(changed)
        cols = [c for c in feature_columns(before) if c.startswith("eng_")]
        pd.testing.assert_frame_equal(
            before.loc[before["Macro Quarter"] < "2022-Q2", cols].reset_index(drop=True),
            after.loc[after["Macro Quarter"] < "2022-Q2", cols].reset_index(drop=True))

    def test_cutoff_is_after_publish_and_macro_release(self):
        self.assertTrue((self.master["forecast_cutoff_date"] >= self.master["Publish Date"]).all())
        self.assertTrue((self.master["forecast_cutoff_date"] >= self.master["macro_available_date"]).all())

    def test_loss_label_is_not_called_distress(self):
        targets = build_ml_targets(self.master)
        self.assertIn("next_quarter_loss", targets)
        self.assertNotIn("distress", " ".join(targets.columns).lower())
        self.assertEqual(targets.loc[targets["Macro Quarter"] == "2022-Q1",
                                     "next_quarter_loss"].iloc[0], 1.0)

    def test_fold_cap_uses_training_thresholds_only(self):
        capped, lower, upper = fold_capped_target(
            pd.Series([0, 1, 2, 3, 100]), pd.Series([-10, 50, 500]),
            lower_q=0.0, upper_q=0.75)
        self.assertEqual((lower, upper), (0.0, 3.0))
        self.assertEqual(capped.tolist(), [0.0, 3.0, 3.0])

    def test_purged_split_removes_label_overlap(self):
        targets = build_ml_targets(self.master)
        train, test = purged_time_split(targets, "2021-Q4", "2022-Q1", purge_quarters=1)
        self.assertLess(train["target_period"].max(), "2022-Q1")
        self.assertEqual(test["Macro Quarter"].min(), "2022-Q1")
        self.assertNotIn("2021-Q4", set(train["Macro Quarter"]))


if __name__ == "__main__":
    unittest.main()
