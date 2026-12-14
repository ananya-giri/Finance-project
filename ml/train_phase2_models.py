"""
Train final Phase 2 models on all dataset rows and save artifacts.

Models retained from ml/phase2_forecasting.py walk-forward evaluation:
- revenue growth: HistGradientBoosting (R2 0.19, direction 57.8%;
  note zero-growth beats it on MAE — disclosed in model info)
- profit trend (up/down): HistGradientBoostingClassifier (AUC 0.689)
- distress/loss risk: HistGradientBoostingClassifier (AUC 0.932)
EPS growth was rejected (persistence best MAE, direction ~47%).

Artifacts go to backend/models/ (gitignored, like the production RF).
Also writes backend/app/services/forecast_intervals.json from the
walk-forward residual intervals.
"""

import json
import os
import pickle
from pathlib import Path

import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

from phase2_forecasting import BASE_NUMERIC, CATEGORICAL, DATA, OUT, engineer, pipeline

HERE = Path(__file__).resolve().parent
MODELS_DIR = HERE.parent / "backend" / "models"
MODELS_DIR.mkdir(parents=True, exist_ok=True)


def main():
    df = pd.read_excel(DATA, sheet_name="Combined_Quarterly")
    d = engineer(df)
    eng = [c for c in d.columns if c.startswith("eng_")]
    numeric = BASE_NUMERIC + eng

    specs = [
        ("revenue_growth", "target_revenue_growth",
         HistGradientBoostingRegressor(max_iter=400, learning_rate=0.05, random_state=42)),
        ("profit_up", "target_profit_up",
         HistGradientBoostingClassifier(max_iter=300, random_state=42)),
        ("distress", "target_distress",
         HistGradientBoostingClassifier(max_iter=300, random_state=42)),
    ]
    for name, target, model in specs:
        work = d.dropna(subset=[target])
        pipe = pipeline(model, numeric)
        pipe.fit(work[numeric + CATEGORICAL], work[target])
        path = MODELS_DIR / f"phase2_{name}.pkl"
        with open(path, "wb") as fh:
            pickle.dump({"pipeline": pipe, "numeric": numeric, "categorical": CATEGORICAL}, fh)
        print(name, "trained on", len(work), "rows ->", path, f"({path.stat().st_size/1e6:.1f} MB)")

    intervals = pd.read_csv(OUT / "phase2_intervals.csv")
    config = {
        "intervals": {
            str(int(row.nominal_level * 100)): {
                "lower_offset": float(row.lower_offset),
                "upper_offset": float(row.upper_offset),
                "empirical_coverage": float(row.empirical_coverage),
            }
            for row in intervals.itertuples()
        },
        "historical_performance": (
            "Profit-growth model: walk-forward MAE 1.42-1.45 vs 1.45 for guessing "
            "zero growth, R2 0.04-0.06, direction right ~57-61% (2022-2025 folds). "
            "80% interval covered 79.4% of outcomes, 95% interval 94.9%. "
            "Weak signal — rough direction only."
        ),
        "source": "ml/phase2_forecasting.py, 2026-12-14, seed 42",
    }
    out = HERE.parent / "backend" / "app" / "services" / "forecast_intervals.json"
    out.write_text(json.dumps(config, indent=2))
    print("intervals ->", out)


if __name__ == "__main__":
    main()
