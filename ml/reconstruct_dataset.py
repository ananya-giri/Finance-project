"""Build versioned FinIntel master/features/targets datasets.

Example:
  FININTEL_DATASET_XLSX=/path/Financial_Performance_Final_ML_Ready.xlsx \
  FININTEL_MODIFIED_XLSX=/path/Financial_Performance_Modified_Colour_Rules.xlsx \
  python ml/reconstruct_dataset.py --version v1_2026-12-15
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path

from data_cleaning import (
    build_master, dataset_manifest, read_workbook, sha256_file,
    validate_modified_alignment, write_json,
)
from feature_engineering import build_ml_features, feature_columns
from target_generation import build_ml_targets


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default=os.getenv("FININTEL_DATASET_XLSX"))
    parser.add_argument("--modified", default=os.getenv("FININTEL_MODIFIED_XLSX"))
    parser.add_argument("--version", default="v1_2026-12-15")
    parser.add_argument("--output-dir", default=None)
    args = parser.parse_args()
    if not args.source or not args.modified:
        parser.error("Provide --source/--modified or FININTEL_DATASET_XLSX/FININTEL_MODIFIED_XLSX")

    source_path, modified_path = Path(args.source), Path(args.modified)
    source = read_workbook(source_path)
    modified = read_workbook(modified_path)
    alignment = validate_modified_alignment(modified, source)
    master = build_master(source, str(source_path))
    features = build_ml_features(master)
    targets = build_ml_targets(master)

    root = Path(__file__).resolve().parents[1]
    output = Path(args.output_dir) if args.output_dir else root / "data" / "processed" / args.version
    output.mkdir(parents=True, exist_ok=True)
    outputs = {
        "master_financial_dataset.csv.gz": master,
        "ml_features.csv.gz": features,
        "ml_targets.csv.gz": targets,
    }
    paths = []
    for filename, frame in outputs.items():
        path = output / filename
        frame.to_csv(path, index=False, compression="gzip")
        paths.append(path)

    metadata = {
        "dataset_version": args.version,
        "alignment": alignment,
        "source_workbook": {"file": source_path.name, "sha256": sha256_file(source_path)},
        "modified_workbook": {"file": modified_path.name, "sha256": sha256_file(modified_path)},
        "rows": int(len(master)),
        "tickers": int(master["Ticker"].nunique()),
        "macro_quarter_min": str(master["Macro Quarter"].min()),
        "macro_quarter_max": str(master["Macro Quarter"].max()),
        "master_columns": int(master.shape[1]),
        "feature_dataset_columns": int(features.shape[1]),
        "predictive_feature_columns": feature_columns(features),
        "target_dataset_columns": int(targets.shape[1]),
        "quality_counts": {
            "publish_before_report": int(master["publish_before_report"].sum()),
            "publish_date_missing": int(master["publish_date_missing"].sum()),
            "restated_after_publish": int(master["restated_after_publish"].sum()),
            "negative_revenue": int(master["negative_revenue"].sum()),
            "negative_next_revenue": int(master["negative_next_revenue"].sum()),
            "incomplete_2025_period": int(master["incomplete_2025_period"].sum()),
            "point_in_time_reliable": int(master["is_point_in_time_reliable"].sum()),
        },
        "policy": {
            "forecast_cutoff": "max(Publish Date, macro quarter end + 45 days)",
            "headline_exclusions": ["Size Category (full-history)", "Market Sentiment (provisional proxy)"],
            "identifiers_are_predictors": False,
            "distress_label": "not created; next_quarter_loss is loss risk only",
        },
    }
    manifest_path = output / "manifest.json"
    write_json(manifest_path, dataset_manifest(paths, metadata))
    print(f"Wrote {len(paths)} datasets and {manifest_path}")
    print(f"Rows={len(master)} tickers={metadata['tickers']} "
          f"features={len(metadata['predictive_feature_columns'])}")


if __name__ == "__main__":
    main()
