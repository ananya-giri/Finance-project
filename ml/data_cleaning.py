"""Dataset reconstruction and data-quality checks for FinIntel.

Phase 1 principle: recover identifiers/dates from the final source workbook,
preserve original values, and flag questionable records instead of silently
repairing them.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

YELLOW_X = [
    "Fiscal Year", "Fiscal Period", "Inflation Rate (%)", "Interest Rate (%)",
    "Share market index", "Total Current Assets", "Total Noncurrent Assets",
    "Total Current Liabilities", "Total Noncurrent Liabilities", "Total Equity",
    "Net Cash from Operating Activities",
    "Net Cash from Acquisitions & Divestitures",
    "Net Cash from Investing Activities", "Dividends Paid",
    "Size Category (Small/ Medium/Large based on Revenue)",
    "Market Sentiment (0-1)", "Size_Trailing (leakage-fixed)",
]
GREEN_X = [
    "Revenue", "Cost of Revenue", "Gross Profit", "Operating Expenses",
    "Selling, General & Administrative", "Research & Development",
    "Operating Income (Loss)", "Non-Operating Income (Loss)",
    "Interest Expense, Net", "Pretax Income (Loss), Adj.",
    "Abnormal Gains (Losses)", "Pretax Income (Loss)",
    "Income Tax (Expense) Benefit, Net",
    "Income (Loss) from Continuing Operations", "Net Income",
    "Net Income (Common)",
]
ORANGE_Y = [
    "Y_NetIncome_nextQ", "Y_Revenue_nextQ", "Y_GrossProfit_nextQ",
    "Y_OperatingIncome_nextQ", "Y_NetIncome_Growth_nextQ",
    "Y_NetIncome_Growth_nextQ_Capped", "Y_Revenue_Growth_nextQ",
    "Y_Profit_Up_nextQ", "Y_DividendsPaid_nextQ",
    "Y_DividendsPaid_Growth_nextQ",
]
RETAINED_COLUMNS = YELLOW_X + GREEN_X + ORANGE_Y
# Headline features respect the colour rule, then remove known unsafe fields.
EXCLUDED_HEADLINE_FEATURES = {
    "Size Category (Small/ Medium/Large based on Revenue)",  # full-history mean
    "Market Sentiment (0-1)",  # retrospective provisional proxy
}
HEADLINE_X = [c for c in YELLOW_X + GREEN_X if c not in EXCLUDED_HEADLINE_FEATURES]
IDENTIFIER_COLUMNS = [
    "row_key", "Ticker", "SimFinId", "Currency", "Fiscal Year", "Fiscal Period",
    "Report Date", "Quarter", "Macro Quarter", "Publish Date", "Restated Date",
    "Type (Tech/Manufacturing/Semiconductor)",
]
DATE_COLUMNS = ["Report Date", "Publish Date", "Restated Date"]


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_workbook(path: str | Path, sheet: str = "Combined_Quarterly") -> pd.DataFrame:
    return pd.read_excel(path, sheet_name=sheet)


def validate_modified_alignment(modified: pd.DataFrame, source: pd.DataFrame) -> dict:
    """Verify the colour-rule workbook is an exact row-aligned subset."""
    missing = [c for c in RETAINED_COLUMNS if c not in modified.columns]
    if missing:
        raise ValueError(f"Modified workbook missing retained columns: {missing}")
    if len(modified) != len(source):
        raise ValueError(f"Row count mismatch: modified={len(modified)} source={len(source)}")
    mismatches = {}
    for col in RETAINED_COLUMNS:
        left = modified[col].reset_index(drop=True)
        right = source[col].reset_index(drop=True)
        both_missing = left.isna() & right.isna()
        unequal = ~(left.eq(right) | both_missing)
        count = int(unequal.sum())
        if count:
            mismatches[col] = count
    if mismatches:
        raise ValueError(f"Retained-column mismatches: {mismatches}")
    return {"rows": int(len(source)), "retained_columns": len(RETAINED_COLUMNS),
            "cell_mismatches": 0}


def _quarter_period(values: pd.Series) -> pd.PeriodIndex:
    return pd.PeriodIndex(values.astype(str), freq="Q")


def add_quality_metadata(df: pd.DataFrame, source_file: str,
                         macro_release_lag_days: int = 45) -> pd.DataFrame:
    """Add provenance, availability and quality flags without changing values."""
    out = df.copy()
    for col in DATE_COLUMNS:
        out[col] = pd.to_datetime(out[col], errors="coerce")
    out.insert(0, "row_key", out["Ticker"].astype(str) + "|" + out["Macro Quarter"].astype(str))
    out["source_file"] = Path(source_file).name
    out["source_sheet"] = "Combined_Quarterly"
    out["source_row_number"] = np.arange(2, len(out) + 2)  # Excel header is row 1

    macro = _quarter_period(out["Macro Quarter"])
    out["macro_quarter_end"] = macro.end_time.normalize()
    # Full-quarter macro averages are not known at quarter start. A conservative
    # release lag prevents treating them as available before publication.
    out["macro_available_date"] = out["macro_quarter_end"] + pd.Timedelta(days=macro_release_lag_days)
    out["feature_available_date"] = out[["Publish Date", "macro_available_date"]].max(axis=1)
    out["forecast_cutoff_date"] = out["feature_available_date"]

    out["publish_before_report"] = out["Publish Date"] < out["Report Date"]
    out["publish_date_missing"] = out["Publish Date"].isna()
    out["restated_after_publish"] = out["Restated Date"] > out["Publish Date"]
    out["is_restated"] = out["restated_after_publish"].fillna(False)
    out["is_point_in_time_reliable"] = ~out["is_restated"] & ~out["publish_before_report"].fillna(True)
    out["negative_revenue"] = out["Revenue"] < 0
    out["negative_next_revenue"] = out["Y_Revenue_nextQ"] < 0
    out["incomplete_2025_period"] = out["Macro Quarter"].isin(["2025-Q1", "2025-Q2"])
    out["duplicate_ticker_macro_quarter"] = out.duplicated(
        ["Ticker", "Macro Quarter"], keep=False)
    out["quality_flags"] = [
        ";".join(flag for flag, active in zip(
            ["publish_before_report", "publish_date_missing", "restated_after_publish",
             "negative_revenue", "negative_next_revenue", "incomplete_2025_period",
             "duplicate_ticker_macro_quarter"],
            [row.publish_before_report, row.publish_date_missing,
             row.restated_after_publish, row.negative_revenue,
             row.negative_next_revenue, row.incomplete_2025_period,
             row.duplicate_ticker_macro_quarter]) if bool(active) is True)
        for row in out.itertuples(index=False)
    ]
    return out


def build_master(source: pd.DataFrame, source_file: str) -> pd.DataFrame:
    master = add_quality_metadata(source, source_file)
    if master["row_key"].duplicated().any():
        dupes = master.loc[master["row_key"].duplicated(keep=False), "row_key"].head(10).tolist()
        raise ValueError(f"Duplicate row_key values: {dupes}")
    return master


def dataset_manifest(paths: Iterable[Path], metadata: dict) -> dict:
    files = []
    for path in paths:
        files.append({"file": path.name, "bytes": path.stat().st_size,
                      "sha256": sha256_file(path)})
    return {**metadata, "files": files}


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8")
