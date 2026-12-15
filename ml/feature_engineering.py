"""Leakage-safe candidate feature engineering for FinIntel Phase 1.

All rolling/lag features use current and past rows only, grouped by ticker and
ordered by Macro Quarter. They are candidates for Phase 2 approval; inclusion
here does not mean a production model has adopted them.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from data_cleaning import HEADLINE_X, IDENTIFIER_COLUMNS


def _safe_divide(numerator: pd.Series, denominator: pd.Series) -> pd.Series:
    return numerator / denominator.replace(0, np.nan)


def add_engineered_features(master: pd.DataFrame) -> pd.DataFrame:
    df = master.sort_values(["Ticker", "Macro Quarter"]).copy()
    grouped = df.groupby("Ticker", sort=False)
    revenue = df["Revenue"]
    net_income = df["Net Income"]
    total_assets_proxy = df["Total Current Assets"] + df["Total Noncurrent Assets"]
    total_liabilities_proxy = (
        df["Total Current Liabilities"] + df["Total Noncurrent Liabilities"])

    df["eng_current_ratio"] = _safe_divide(
        df["Total Current Assets"], df["Total Current Liabilities"])
    # Quick ratio needs cash/receivables/inventory, which are outside the
    # colour-rule headline X set; do not fabricate it from retained columns.
    df["eng_debt_to_equity"] = _safe_divide(total_liabilities_proxy, df["Total Equity"])
    df["eng_gross_margin"] = _safe_divide(df["Gross Profit"], revenue)
    df["eng_operating_margin"] = _safe_divide(df["Operating Income (Loss)"], revenue)
    df["eng_net_margin"] = _safe_divide(net_income, revenue)
    df["eng_roa"] = _safe_divide(net_income, total_assets_proxy)
    df["eng_roe"] = _safe_divide(net_income, df["Total Equity"])
    df["eng_ocf_margin"] = _safe_divide(
        df["Net Cash from Operating Activities"], revenue)
    df["eng_ocf_to_net_income"] = _safe_divide(
        df["Net Cash from Operating Activities"], net_income)
    df["eng_revenue_growth_qoq"] = _safe_divide(revenue, grouped["Revenue"].shift(1)) - 1
    df["eng_revenue_growth_yoy"] = _safe_divide(revenue, grouped["Revenue"].shift(4)) - 1
    df["eng_net_income_growth_qoq"] = _safe_divide(
        net_income, grouped["Net Income"].shift(1)) - 1
    df["eng_revenue_roll4_mean"] = grouped["Revenue"].transform(
        lambda s: s.rolling(4, min_periods=1).mean())
    df["eng_revenue_vs_roll4_mean"] = _safe_divide(revenue, df["eng_revenue_roll4_mean"])
    df["eng_revenue_growth_roll4_mean"] = df.groupby("Ticker", sort=False)[
        "eng_revenue_growth_qoq"].transform(lambda s: s.rolling(4, min_periods=1).mean())
    df["eng_net_margin_roll4_std"] = df.groupby("Ticker", sort=False)[
        "eng_net_margin"].transform(lambda s: s.rolling(4, min_periods=2).std())
    df["eng_earnings_volatility_roll4"] = grouped["Net Income"].transform(
        lambda s: s.rolling(4, min_periods=2).std())

    engineered = [c for c in df.columns if c.startswith("eng_")]
    df[engineered] = df[engineered].replace([np.inf, -np.inf], np.nan)
    return df.sort_index()


def build_ml_features(master: pd.DataFrame) -> pd.DataFrame:
    """Return identifiers/cutoff metadata plus headline and candidate features.

    Identifiers are retained for grouping/audit only and must not be passed to
    a model as predictive features. Size Category and provisional sentiment are
    deliberately absent.
    """
    enriched = add_engineered_features(master)
    engineered = [c for c in enriched.columns if c.startswith("eng_")]
    metadata = [
        "row_key", "Ticker", "SimFinId", "Macro Quarter", "Report Date",
        "Publish Date", "Restated Date", "forecast_cutoff_date",
        "feature_available_date", "macro_available_date",
        "is_point_in_time_reliable", "is_restated", "quality_flags",
        "Type (Tech/Manufacturing/Semiconductor)",
    ]
    columns = metadata + HEADLINE_X + engineered
    # Fiscal Year/Period are in both metadata-adjacent headline X and source;
    # keep one copy while preserving order.
    columns = list(dict.fromkeys(columns))
    return enriched[columns].copy()


def feature_columns(features: pd.DataFrame) -> list[str]:
    """Predictive columns only; excludes identifiers and audit metadata."""
    return [c for c in features.columns if c in HEADLINE_X or c.startswith("eng_")]
