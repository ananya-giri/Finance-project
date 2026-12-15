"""Target construction and split helpers for FinIntel Phase 1."""
from __future__ import annotations

import numpy as np
import pandas as pd

from data_cleaning import ORANGE_Y


def build_ml_targets(master: pd.DataFrame) -> pd.DataFrame:
    """Preserve original orange targets and add timing/derived labels.

    The current loss label is named honestly. It is not financial distress.
    Dividend amount/payer labels are separated for a standalone experiment.
    """
    df = master.sort_values(["Ticker", "Macro Quarter"]).copy()
    grouped = df.groupby("Ticker", sort=False)
    macro = pd.PeriodIndex(df["Macro Quarter"].astype(str), freq="Q")
    next_macro = pd.PeriodIndex(grouped["Macro Quarter"].shift(-1).astype(str), freq="Q")
    gap_quarters = next_macro.asi8 - macro.asi8
    one_quarter_gap = gap_quarters == 1

    df["target_period"] = (macro + 1).strftime("%Y-Q%q")
    df["target_available_date"] = grouped["Publish Date"].shift(-1)
    df.loc[~one_quarter_gap, "target_available_date"] = pd.NaT
    df["target_next_row_gap_quarters"] = np.where(
        grouped["Macro Quarter"].shift(-1).notna(), gap_quarters, np.nan)
    df["next_quarter_loss"] = np.where(
        df["Y_NetIncome_nextQ"].notna(), (df["Y_NetIncome_nextQ"] < 0).astype(float), np.nan)
    df["dividend_payer_nextQ"] = np.where(
        df["Y_DividendsPaid_nextQ"].notna(),
        (df["Y_DividendsPaid_nextQ"].abs() > 0).astype(float), np.nan)
    df["Y_DividendsPaid_abs_nextQ"] = df["Y_DividendsPaid_nextQ"].abs()

    columns = [
        "row_key", "Ticker", "SimFinId", "Macro Quarter", "target_period",
        "forecast_cutoff_date", "target_available_date",
        "target_next_row_gap_quarters", "is_point_in_time_reliable",
        "quality_flags",
    ] + ORANGE_Y + [
        "next_quarter_loss", "dividend_payer_nextQ", "Y_DividendsPaid_abs_nextQ",
    ]
    return df[columns].sort_index().copy()


def fold_capped_target(train_target: pd.Series, values: pd.Series,
                       lower_q: float = 0.01, upper_q: float = 0.99) -> tuple[pd.Series, float, float]:
    """Cap using thresholds learned from the training fold only."""
    clean = train_target.replace([np.inf, -np.inf], np.nan).dropna()
    if clean.empty:
        raise ValueError("Cannot learn cap thresholds from an empty training target")
    lower, upper = clean.quantile([lower_q, upper_q]).tolist()
    return values.clip(lower, upper), float(lower), float(upper)


def purged_time_split(frame: pd.DataFrame, train_end: str, test_start: str,
                      test_end: str | None = None, purge_quarters: int = 1):
    """Split by feature period while purging label-overlap quarters.

    Training rows whose target period reaches the test window are removed.
    With next-quarter targets, purge_quarters=1 removes the final training
    feature quarter before test_start.
    """
    macro = pd.PeriodIndex(frame["Macro Quarter"].astype(str), freq="Q")
    target = pd.PeriodIndex(frame["target_period"].astype(str), freq="Q")
    train_end_p = pd.Period(train_end, freq="Q")
    test_start_p = pd.Period(test_start, freq="Q")
    effective_train_end = min(train_end_p, test_start_p - 1 - purge_quarters)
    train_mask = (macro <= effective_train_end) & (target < test_start_p)
    test_mask = macro >= test_start_p
    if test_end:
        test_mask &= macro <= pd.Period(test_end, freq="Q")
    return frame.loc[train_mask].copy(), frame.loc[test_mask].copy()


def company_heldout_split(frame: pd.DataFrame, heldout_fraction: float = 0.2,
                          seed: int = 42):
    """Deterministic ticker-held-out split; ticker is grouping metadata only."""
    tickers = np.array(sorted(frame["Ticker"].dropna().unique()))
    rng = np.random.RandomState(seed)
    rng.shuffle(tickers)
    heldout = set(tickers[: int(round(len(tickers) * heldout_fraction))])
    return (frame.loc[~frame["Ticker"].isin(heldout)].copy(),
            frame.loc[frame["Ticker"].isin(heldout)].copy(), heldout)
