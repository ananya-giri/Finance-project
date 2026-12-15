"""Fold-internal preprocessing for FinIntel models.

Every statistic in this module is learned during ``fit`` on a training fold
only. Validation/test data must only pass through ``transform``.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.base import BaseEstimator, TransformerMixin
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

CATEGORICAL_FEATURES = ["Fiscal Period", "Size_Trailing (leakage-fixed)"]
# Fiscal Year is a time index, not a stable company characteristic. Including
# it as a numeric predictor encourages trend extrapolation into unseen years.
EXCLUDED_FROM_MODEL = {"Fiscal Year"}
MONETARY_FEATURES = {
    "Total Current Assets", "Total Noncurrent Assets",
    "Total Current Liabilities", "Total Noncurrent Liabilities", "Total Equity",
    "Net Cash from Operating Activities",
    "Net Cash from Acquisitions & Divestitures",
    "Net Cash from Investing Activities", "Dividends Paid", "Revenue",
    "Cost of Revenue", "Gross Profit", "Operating Expenses",
    "Selling, General & Administrative", "Research & Development",
    "Operating Income (Loss)", "Non-Operating Income (Loss)",
    "Interest Expense, Net", "Pretax Income (Loss), Adj.",
    "Abnormal Gains (Losses)", "Pretax Income (Loss)",
    "Income Tax (Expense) Benefit, Net",
    "Income (Loss) from Continuing Operations", "Net Income",
    "Net Income (Common)", "eng_revenue_roll4_mean",
    "eng_earnings_volatility_roll4",
}


class TrainQuantileClipper(BaseEstimator, TransformerMixin):
    """Clip each column to quantiles learned from training data only."""

    def __init__(self, lower_q: float = 0.001, upper_q: float = 0.999):
        self.lower_q = lower_q
        self.upper_q = upper_q

    def fit(self, X, y=None):
        values = np.asarray(X, dtype=float)
        self.lower_ = np.nanquantile(values, self.lower_q, axis=0)
        self.upper_ = np.nanquantile(values, self.upper_q, axis=0)
        self.n_features_in_ = values.shape[1]
        return self

    def transform(self, X):
        values = np.asarray(X, dtype=float)
        return np.clip(values, self.lower_, self.upper_)

    def get_feature_names_out(self, input_features=None):
        if input_features is None:
            return np.array([f"x{i}" for i in range(self.n_features_in_)], dtype=object)
        return np.asarray(input_features, dtype=object)


class SignedLog1p(BaseEstimator, TransformerMixin):
    """Compress signed monetary levels while preserving sign and zero."""

    def fit(self, X, y=None):
        self.n_features_in_ = np.asarray(X).shape[1]
        return self

    def transform(self, X):
        values = np.asarray(X, dtype=float)
        return np.sign(values) * np.log1p(np.abs(values))

    def get_feature_names_out(self, input_features=None):
        if input_features is None:
            return np.array([f"x{i}" for i in range(self.n_features_in_)], dtype=object)
        return np.asarray(input_features, dtype=object)


def model_feature_columns(candidate_columns: list[str]) -> list[str]:
    return [c for c in candidate_columns if c not in EXCLUDED_FROM_MODEL]


def build_preprocessor(candidate_columns: list[str], scale_numeric: bool = False):
    """Build a leakage-safe preprocessor for the approved candidate set."""
    columns = model_feature_columns(candidate_columns)
    categorical = [c for c in columns if c in CATEGORICAL_FEATURES]
    numeric = [c for c in columns if c not in categorical]
    monetary = [c for c in numeric if c in MONETARY_FEATURES]
    other_numeric = [c for c in numeric if c not in monetary]

    monetary_steps = [
        ("clip", TrainQuantileClipper()),
        ("signed_log", SignedLog1p()),
        ("imputer", SimpleImputer(strategy="median", add_indicator=True)),
    ]
    other_steps = [
        ("clip", TrainQuantileClipper()),
        ("imputer", SimpleImputer(strategy="median", add_indicator=True)),
    ]
    if scale_numeric:
        monetary_steps.append(("scaler", StandardScaler()))
        other_steps.append(("scaler", StandardScaler()))

    return ColumnTransformer([
        ("monetary", Pipeline(monetary_steps), monetary),
        ("numeric", Pipeline(other_steps), other_numeric),
        ("categorical", Pipeline([
            ("imputer", SimpleImputer(strategy="most_frequent")),
            ("onehot", OneHotEncoder(handle_unknown="ignore")),
        ]), categorical),
    ], remainder="drop")
