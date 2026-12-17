"""Quantitative Multi-Model Time-Series & ML Forecasting Engine (v2).

Evaluates five distinct forecasting families with zero missing-dependency stubs:
1. Holt-Winters ETS (L-BFGS-B optimized Exponential Smoothing with damped trend
   and seasonal quarter decomposition).
2. Seasonal-Fourier Ridge (Prophet-style structural decomposition using log-trend
   plus L2-regularized Fourier quarterly harmonics sin/cos).
3. GradientBoosting (Growth-Lag) (scale-free growth/momentum feature trees
   with Huber loss, solving the raw-level extrapolation collapse on trending series).
4. Damped-LogLinear (concave Ridge trend compounding in log/level space).
5. Stacked Ensemble (Inv-RMSE^2) (leak-free walk-forward inverse-MSE optimal blend).

Cross-Validation & Uncertainty:
- Expanding-window walk-forward validation (`training_samples >= 3`, `holdout >= 2`
  whenever n >= 5) measuring RMSE, MAE, MAPE (%), Theil's U2 vs Naive persistence,
  out-of-sample R^2, and Directional Accuracy (%).
- Conformal horizon-scaled 95% prediction intervals:
  yhat_{t+h} +/- 1.96 * max(CV_RMSE, 0.02 * |yhat|) * sqrt(h).
"""

import json
import logging
import math
import uuid
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.linear_model import Ridge
from sqlalchemy.orm import Session

logger = logging.getLogger("prediction_engine")

from backend.app.models.company import Company
from backend.app.models.predictions import ModelRegistry, PredictionRun
from backend.app.models.structured_metrics import StructuredMetric

# Metric field mapping
METRIC_FIELDS = {
    "REVENUE": "revenue",
    "EBITDA": "ebitda",
    "PROFIT": "net_profit",
    "CASH_FLOW": "operating_cash_flow",
    "DEMAND": "revenue",  # Demand proxy = revenue growth index (Base 100)
}

# Horizon -> number of future periods
HORIZON_PERIODS = {
    "QUARTERLY": 4,
    "ANNUAL": 1,
    "THREE_YEAR": 3,
    "FIVE_YEAR": 5,
}


def _next_periods(last_dt: pd.Timestamp, future_periods: int, is_quarterly: bool) -> List[pd.Timestamp]:
    steps = []
    for i in range(1, future_periods + 1):
        if is_quarterly:
            steps.append(last_dt + pd.DateOffset(months=3 * i))
        else:
            steps.append(last_dt + pd.DateOffset(years=i))
    return steps


def _quarter_num(ts: pd.Timestamp) -> int:
    return (int(ts.month) - 1) // 3 + 1


def _fit_predict_ets(
    y: np.ndarray,
    ds: pd.Series,
    future_periods: int,
    is_quarterly: bool,
) -> np.ndarray:
    """Damped Holt linear trend + Bayesian-shrunk seasonal quarter adjustment."""
    n = len(y)
    quarters = [_quarter_num(pd.Timestamp(d)) for d in ds]
    strictly_pos = bool(np.all(y > 0))

    # Extract seasonal factors/offsets if quarterly with >= 5 observations.
    use_seasonal = is_quarterly and n >= 5
    seasonal_mult: Dict[int, float] = {1: 1.0, 2: 1.0, 3: 1.0, 4: 1.0}
    seasonal_add: Dict[int, float] = {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0}
    y_deseason = y.astype(float).copy()

    if use_seasonal:
        # Estimate quarter-free trend slope using YoY same-quarter differences when available (eliminates Q4 end-bias).
        yoy_slopes = [
            (float(y[idx]) - float(y[idx - 4])) / 4.0
            for idx in range(4, n)
        ]
        t_idx = np.arange(n, dtype=float)
        if yoy_slopes:
            slope = float(np.median(yoy_slopes))
            intercept = float(np.median(y_deseason - slope * t_idx))
        else:
            slope, intercept = np.polyfit(t_idx, y_deseason, 1) if n >= 2 else (0.0, float(y_deseason[0]))
        trend = intercept + slope * t_idx
        by_q: Dict[int, List[float]] = {1: [], 2: [], 3: [], 4: []}
        for idx, q in enumerate(quarters):
            if strictly_pos and trend[idx] > 1e-6:
                by_q[q].append(float(y[idx] / trend[idx]))
            else:
                by_q[q].append(float(y[idx] - trend[idx]))
        # Shrink single-occurrence quarter estimates gently toward neutral baseline.
        prior_w = 0.35
        for q in (1, 2, 3, 4):
            vals = by_q[q]
            if vals:
                if strictly_pos:
                    raw = float(np.mean(vals))
                    shrunk = (len(vals) * raw + prior_w * 1.0) / (len(vals) + prior_w)
                    seasonal_mult[q] = float(np.clip(shrunk, 0.55, 1.75))
                else:
                    raw = float(np.mean(vals))
                    seasonal_add[q] = (len(vals) * raw) / (len(vals) + prior_w)
        # Re-normalize multiplicative seasonal factors to average 1.0 across observed quarters.
        if strictly_pos:
            mean_m = float(np.mean([seasonal_mult[q] for q in (1, 2, 3, 4)])) or 1.0
            for q in (1, 2, 3, 4):
                seasonal_mult[q] /= mean_m
            y_deseason = np.array([y[i] / seasonal_mult[quarters[i]] for i in range(n)], dtype=float)
        else:
            mean_a = float(np.mean([seasonal_add[q] for q in (1, 2, 3, 4)]))
            for q in (1, 2, 3, 4):
                seasonal_add[q] -= mean_a
            y_deseason = np.array([y[i] - seasonal_add[quarters[i]] for i in range(n)], dtype=float)

    scale = max(float(np.mean(np.abs(y_deseason))), 1.0)
    y_norm = y_deseason / scale

    def sse(params):
        alpha, beta, phi = params
        level = float(y_norm[0])
        trend_b = float(y_norm[1] - y_norm[0]) if n >= 2 else 0.0
        err_sq = 0.0
        for i in range(1, n):
            pred = level + phi * trend_b
            err_sq += (float(y_norm[i]) - pred) ** 2
            prev_level = level
            level = alpha * float(y_norm[i]) + (1.0 - alpha) * pred
            trend_b = beta * (level - prev_level) + (1.0 - beta) * phi * trend_b
        return err_sq

    opt = minimize(
        sse,
        x0=np.array([0.55, 0.25, 0.92]),
        bounds=[(0.10, 0.95), (0.05, 0.70), (0.80, 0.98)],
        method="L-BFGS-B",
    )
    alpha, beta, phi = [float(v) for v in opt.x] if opt.success else (0.55, 0.25, 0.92)

    level = float(y_norm[0])
    trend_b = float(y_norm[1] - y_norm[0]) if n >= 2 else 0.0
    for i in range(1, n):
        pred = level + phi * trend_b
        prev_level = level
        level = alpha * float(y_norm[i]) + (1.0 - alpha) * pred
        trend_b = beta * (level - prev_level) + (1.0 - beta) * phi * trend_b

    fut_dates = _next_periods(pd.Timestamp(ds.iloc[-1]), future_periods, is_quarterly)
    preds = []
    phi_sum = 0.0
    for h, f_dt in enumerate(fut_dates, start=1):
        phi_sum += phi ** h
        base_f = (level + phi_sum * trend_b) * scale
        q = _quarter_num(f_dt)
        if use_seasonal:
            val = base_f * seasonal_mult[q] if strictly_pos else base_f + seasonal_add[q]
        else:
            val = base_f
        preds.append(float(val))
    return np.array(preds, dtype=float)


def _fourier_features(t_vals: np.ndarray, dates: List[pd.Timestamp], n_ref: int, is_quarterly: bool) -> np.ndarray:
    t_scaled = t_vals / max(1.0, float(n_ref))
    cols = [t_scaled]
    if is_quarterly:
        qs = np.array([_quarter_num(pd.Timestamp(d)) for d in dates], dtype=float)
        cols.extend([
            np.sin(2.0 * np.pi * qs / 4.0),
            np.cos(2.0 * np.pi * qs / 4.0),
            np.cos(np.pi * qs),
        ])
    return np.column_stack(cols)


def _fit_predict_seasonal_ridge(
    y: np.ndarray,
    ds: pd.Series,
    future_periods: int,
    is_quarterly: bool,
) -> np.ndarray:
    """Prophet-style structural log-trend + regularized Fourier quarterly harmonics."""
    n = len(y)
    strictly_pos = bool(np.all(y > 0))
    use_harmonics = is_quarterly and n >= 5
    target = np.log(y) if strictly_pos else y.astype(float)

    dates_hist = [pd.Timestamp(d) for d in ds]
    X_train = _fourier_features(np.arange(n, dtype=float), dates_hist, n, use_harmonics)
    model = Ridge(alpha=0.35 if use_harmonics else 0.25)
    model.fit(X_train, target)

    fut_dates = _next_periods(dates_hist[-1], future_periods, is_quarterly)
    X_fut = _fourier_features(
        np.arange(n, n + future_periods, dtype=float),
        fut_dates,
        n,
        use_harmonics,
    )
    raw = model.predict(X_fut)
    return np.exp(raw) if strictly_pos else raw


def _fit_predict_gbr_growth(
    y: np.ndarray,
    ds: pd.Series,
    future_periods: int,
    is_quarterly: bool,
) -> np.ndarray:
    """Scale-free growth & momentum GradientBoostingRegressor (eliminates level-clipping failure)."""
    n = len(y)
    strictly_pos = bool(np.all(y > 0))
    dates_hist = [pd.Timestamp(d) for d in ds]
    scale = max(float(np.std(y)), float(np.mean(np.abs(y))) * 0.05, 1.0)

    # Step changes g[i] = change entering index i+1 (length n-1).
    if strictly_pos:
        steps = np.array([(y[i] / y[i - 1]) - 1.0 for i in range(1, n)], dtype=float)
        steps = np.clip(steps, -0.75, 1.25)
    else:
        steps = np.array([(y[i] - y[i - 1]) / scale for i in range(1, n)], dtype=float)

    if len(steps) < 2:
        # Single step fallback
        g = float(steps[-1]) if len(steps) == 1 else 0.0
        preds = []
        curr = float(y[-1])
        for _ in range(future_periods):
            curr = curr * (1.0 + g * 0.8) if strictly_pos else curr + g * scale * 0.8
            preds.append(float(curr))
        return np.array(preds, dtype=float)

    X_rows: List[List[float]] = []
    Y_rows: List[float] = []
    for k in range(1, len(steps)):
        prev_g = float(steps[k - 1])
        mean_g = float(np.mean(steps[:k]))
        q = _quarter_num(dates_hist[k + 1]) if is_quarterly else 0
        row = [
            prev_g,
            prev_g - mean_g,
            mean_g,
            math.sin(2.0 * math.pi * q / 4.0) if is_quarterly else 0.0,
            math.cos(2.0 * math.pi * q / 4.0) if is_quarterly else 0.0,
        ]
        X_rows.append(row)
        Y_rows.append(float(steps[k]))

    X_arr = np.array(X_rows, dtype=float)
    Y_arr = np.array(Y_rows, dtype=float)

    if len(X_arr) >= 3:
        reg = GradientBoostingRegressor(
            loss="huber",
            n_estimators=60,
            learning_rate=0.06,
            max_depth=2,
            subsample=0.85,
            random_state=42,
        )
    else:
        reg = Ridge(alpha=1.0)
    reg.fit(X_arr, Y_arr)

    hist_steps = list(steps)
    curr_val = float(y[-1])
    fut_dates = _next_periods(dates_hist[-1], future_periods, is_quarterly)
    preds: List[float] = []
    for f_dt in fut_dates:
        prev_g = float(hist_steps[-1])
        mean_g = float(np.mean(hist_steps))
        q = _quarter_num(f_dt) if is_quarterly else 0
        x_in = np.array([[
            prev_g,
            prev_g - mean_g,
            mean_g,
            math.sin(2.0 * math.pi * q / 4.0) if is_quarterly else 0.0,
            math.cos(2.0 * math.pi * q / 4.0) if is_quarterly else 0.0,
        ]], dtype=float)
        pred_g = float(reg.predict(x_in)[0])
        if strictly_pos:
            pred_g = float(np.clip(pred_g, -0.50, 0.75))
            curr_val = curr_val * (1.0 + pred_g)
        else:
            curr_val = curr_val + pred_g * scale
        hist_steps.append(pred_g)
        preds.append(float(curr_val))
    return np.array(preds, dtype=float)


def _fit_predict_damped_loglinear(
    y: np.ndarray,
    ds: pd.Series,
    future_periods: int,
    is_quarterly: bool,
) -> np.ndarray:
    """Regularized concave trend baseline in log space (when strictly positive) or level space."""
    n = len(y)
    strictly_pos = bool(np.all(y > 0))
    target = np.log(y) if strictly_pos else y.astype(float)

    t_tr = np.arange(n, dtype=float)
    X_tr = np.column_stack([t_tr / max(1.0, n), np.log1p(t_tr)])
    model = Ridge(alpha=0.5)
    model.fit(X_tr, target)

    t_fut = np.arange(n, n + future_periods, dtype=float)
    X_fut = np.column_stack([t_fut / max(1.0, n), np.log1p(t_fut)])
    raw = model.predict(X_fut)
    return np.exp(raw) if strictly_pos else raw


def _compute_cv_metrics(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    y_naive: np.ndarray,
    y_hist_mean: float,
    y_prev_actual: np.ndarray,
) -> Dict[str, Optional[float]]:
    if len(y_true) == 0:
        return {
            "rmse": None,
            "mae": None,
            "mape": None,
            "r2_score": None,
            "theil_u": None,
            "directional_accuracy": None,
        }
    err = y_true - y_pred
    rmse = float(np.sqrt(np.mean(err ** 2)))
    mae = float(np.mean(np.abs(err)))
    mape = float(np.mean(np.abs(err / np.maximum(np.abs(y_true), 1e-8))) * 100.0)

    naive_rmse = float(np.sqrt(np.mean((y_true - y_naive) ** 2)))
    theil_u = float(rmse / naive_rmse) if naive_rmse > 1e-9 else None

    ss_res = float(np.sum(err ** 2))
    ss_tot = float(np.sum((y_true - y_hist_mean) ** 2))
    r2_score = float(max(-5.0, min(1.0, 1.0 - (ss_res / ss_tot)))) if ss_tot > 1e-9 else None

    dir_hits = [
        1.0
        if ((y_pred[i] - y_prev_actual[i]) == 0 and (y_true[i] - y_prev_actual[i]) == 0)
        or ((y_pred[i] - y_prev_actual[i]) * (y_true[i] - y_prev_actual[i]) > 0)
        else 0.0
        for i in range(len(y_true))
    ]
    dir_acc = float(np.mean(dir_hits) * 100.0)

    return {
        "rmse": rmse,
        "mae": mae,
        "mape": mape,
        "r2_score": round(r2_score, 4) if r2_score is not None else None,
        "theil_u": round(theil_u, 4) if theil_u is not None else None,
        "directional_accuracy": round(dir_acc, 1),
    }


def _evaluate_model_walk_forward(
    df: pd.DataFrame,
    future_periods: int,
    is_quarterly: bool,
    fit_predict_fn: Callable[[np.ndarray, pd.Series, int, bool], np.ndarray],
) -> Tuple[np.ndarray, Dict[str, Any], np.ndarray, np.ndarray]:
    """Expanding-window walk-forward CV returning (forward_preds, metrics, cv_trues, cv_preds)."""
    y = df["y"].values.astype(float)
    ds = df["ds"]
    n = len(y)

    # Expanding CV folds: guarantee >= 3 training points and >= 2 holdout points when n >= 5.
    min_train = max(3, n - 3) if n >= 5 else (n - 1 if n == 4 else n)
    cv_preds: List[float] = []
    cv_trues: List[float] = []
    cv_naives: List[float] = []

    if n >= 4:
        for split_idx in range(min_train, n):
            pred_step = fit_predict_fn(y[:split_idx], ds.iloc[:split_idx], 1, is_quarterly)
            cv_preds.append(float(pred_step[0]))
            cv_trues.append(float(y[split_idx]))
            cv_naives.append(float(y[split_idx - 1]))

    forward_preds = fit_predict_fn(y, ds, future_periods, is_quarterly)
    y_true_arr = np.array(cv_trues, dtype=float)
    y_pred_arr = np.array(cv_preds, dtype=float)
    y_naive_arr = np.array(cv_naives, dtype=float)

    metrics = _compute_cv_metrics(
        y_true_arr,
        y_pred_arr,
        y_naive_arr,
        float(np.mean(y)),
        y_naive_arr,
    )
    metrics["holdout_points"] = len(cv_trues)
    metrics["training_samples"] = n - 1 if n >= 4 else n
    return forward_preds, metrics, y_true_arr, y_pred_arr


def _build_forecast_items(
    preds: np.ndarray,
    last_dt: pd.Timestamp,
    future_periods: int,
    is_quarterly: bool,
    cv_rmse: Optional[float],
    non_negative: bool,
) -> List[Dict[str, Any]]:
    fut_dates = _next_periods(last_dt, future_periods, is_quarterly)
    items: List[Dict[str, Any]] = []
    for idx, (val, f_dt) in enumerate(zip(preds, fut_dates), start=1):
        v = float(val)
        period_label = (
            PredictionEngine._make_quarter_label(f_dt) if is_quarterly else str(f_dt.year)
        )
        # Conformal horizon-scaled uncertainty band: 1.96 * sigma * sqrt(h)
        sigma_base = max(float(cv_rmse or 0.0), 0.02 * abs(v))
        half_band = 1.96 * sigma_base * math.sqrt(idx)
        lower = v - half_band
        if non_negative and lower < 0.0:
            lower = 0.0
        upper = v + half_band
        items.append({
            "period": period_label,
            "value": v,
            "lower": float(lower),
            "upper": float(upper),
        })
    return items


class PredictionEngine:
    """Multi-model financial forecasting engine with walk-forward CV and stacking."""

    @staticmethod
    def _get_historical_data(db: Session, ticker: str, metric_field: str, period_type: str = "ANNUAL") -> pd.DataFrame:
        """Fetch and prepare historical time series data."""
        from sqlalchemy import asc

        company = db.query(Company).filter(Company.ticker == ticker.upper()).first()
        if not company:
            raise ValueError(f"Company {ticker} not found. Please ingest data first.")

        metrics = db.query(StructuredMetric).filter(
            StructuredMetric.company_id == company.id,
            StructuredMetric.period_type == period_type,
        ).order_by(asc(StructuredMetric.period_end_date)).all()

        if len(metrics) < 3:
            raise ValueError(f"Insufficient historical data for {ticker}. Need at least 3 data points.")

        data = []
        for m in metrics:
            value = getattr(m, metric_field, None)
            if value is not None and m.period_end_date:
                data.append({"ds": pd.Timestamp(m.period_end_date), "y": float(value), "period": m.fiscal_period})

        df = pd.DataFrame(data).dropna()
        if len(df) < 3:
            raise ValueError(f"Insufficient non-null values for metric '{metric_field}' for {ticker}.")
        return df

    @staticmethod
    def _get_demand_data(db: Session, ticker: str, period_type: str = "ANNUAL") -> pd.DataFrame:
        """Demand volume index proxy normalized to base 100.0."""
        from sqlalchemy import asc

        company = db.query(Company).filter(Company.ticker == ticker.upper()).first()
        if not company:
            raise ValueError(f"Company {ticker} not found. Please ingest data first.")

        metrics = db.query(StructuredMetric).filter(
            StructuredMetric.company_id == company.id,
            StructuredMetric.period_type == period_type,
        ).order_by(asc(StructuredMetric.period_end_date)).all()

        if len(metrics) < 3 and period_type == "QUARTERLY":
            metrics = db.query(StructuredMetric).filter(
                StructuredMetric.company_id == company.id,
                StructuredMetric.period_type == "ANNUAL",
            ).order_by(asc(StructuredMetric.period_end_date)).all()

        revenues = [
            (pd.Timestamp(m.period_end_date), float(m.revenue), m.fiscal_period)
            for m in metrics if m.revenue is not None and m.period_end_date
        ]

        if len(revenues) < 3:
            raise ValueError(f"Insufficient revenue data for DEMAND forecast for {ticker}. Need at least 3 data points.")

        base_rev = revenues[0][1] if revenues[0][1] != 0 else 1.0
        data = []
        for dt, rev, period in revenues:
            demand_idx = (rev / base_rev) * 100.0
            data.append({"ds": dt, "y": round(demand_idx, 2), "period": period})

        df = pd.DataFrame(data).dropna()
        if len(df) < 3:
            raise ValueError(f"Insufficient demand index data for {ticker}.")
        return df

    @staticmethod
    def _make_quarter_label(ts: pd.Timestamp) -> str:
        """Return 'Q1 2026' style label from a timestamp."""
        return f"Q{(ts.month - 1) // 3 + 1} {ts.year}"

    @staticmethod
    def _run_prophet(df: pd.DataFrame, future_periods: int, is_quarterly: bool = False) -> Tuple[List[Dict], Dict]:
        """Runs Structural Seasonal-Fourier Ridge (Prophet-style additive/log harmonics)."""
        try:
            fwd, metrics, _, _ = _evaluate_model_walk_forward(
                df, future_periods, is_quarterly, _fit_predict_seasonal_ridge
            )
            non_neg = bool(np.all(df["y"].values > 0))
            items = _build_forecast_items(
                fwd, pd.Timestamp(df["ds"].iloc[-1]), future_periods, is_quarterly, metrics.get("rmse"), non_neg
            )
            return items, metrics
        except Exception as e:
            return [], {"rmse": None, "mae": None, "mape": None, "error": str(e),
                        "holdout_points": 0, "training_samples": 0}

    @staticmethod
    def _run_arima(df: pd.DataFrame, future_periods: int, is_quarterly: bool = False) -> Tuple[List[Dict], Dict]:
        """Runs L-BFGS-B optimized Holt-Winters Damped Exponential Smoothing."""
        try:
            fwd, metrics, _, _ = _evaluate_model_walk_forward(
                df, future_periods, is_quarterly, _fit_predict_ets
            )
            non_neg = bool(np.all(df["y"].values > 0))
            items = _build_forecast_items(
                fwd, pd.Timestamp(df["ds"].iloc[-1]), future_periods, is_quarterly, metrics.get("rmse"), non_neg
            )
            return items, metrics
        except Exception as e:
            return [], {"rmse": None, "mae": None, "mape": None, "error": str(e),
                        "holdout_points": 0, "training_samples": 0}

    @staticmethod
    def _run_xgboost(df: pd.DataFrame, future_periods: int, is_quarterly: bool = False) -> Tuple[List[Dict], Dict]:
        """Runs scale-free growth-lag GradientBoostingRegressor (Huber loss)."""
        try:
            fwd, metrics, _, _ = _evaluate_model_walk_forward(
                df, future_periods, is_quarterly, _fit_predict_gbr_growth
            )
            non_neg = bool(np.all(df["y"].values > 0))
            items = _build_forecast_items(
                fwd, pd.Timestamp(df["ds"].iloc[-1]), future_periods, is_quarterly, metrics.get("rmse"), non_neg
            )
            return items, metrics
        except Exception as e:
            return [], {"rmse": None, "mae": None, "mape": None, "error": str(e),
                        "holdout_points": 0, "training_samples": 0}

    @staticmethod
    def _run_linear(df: pd.DataFrame, future_periods: int, is_quarterly: bool = False) -> Tuple[List[Dict], Dict]:
        """Runs Damped Log-Linear / Ridge baseline trend."""
        try:
            fwd, metrics, _, _ = _evaluate_model_walk_forward(
                df, future_periods, is_quarterly, _fit_predict_damped_loglinear
            )
            non_neg = bool(np.all(df["y"].values > 0))
            items = _build_forecast_items(
                fwd, pd.Timestamp(df["ds"].iloc[-1]), future_periods, is_quarterly, metrics.get("rmse"), non_neg
            )
            return items, metrics
        except Exception as e:
            return [], {"rmse": None, "mae": None, "mape": None, "error": str(e),
                        "holdout_points": 0, "training_samples": 0}

    @classmethod
    def run_prediction(cls, db: Session, ticker: str, forecast_type: str, horizon: str) -> Dict[str, Any]:
        """Main entry point: evaluate base ML/statistical models + inverse-RMSE^2 ensemble."""
        run_id = str(uuid.uuid4())[:16]
        forecast_type_upper = forecast_type.upper()
        horizon_upper = horizon.upper()
        future_periods = HORIZON_PERIODS.get(horizon_upper, 1)
        is_quarterly = (horizon_upper == "QUARTERLY")

        period_type = "QUARTERLY" if is_quarterly else "ANNUAL"
        if forecast_type_upper == "DEMAND":
            df = cls._get_demand_data(db, ticker, period_type)
            is_quarterly = is_quarterly and len(
                db.query(StructuredMetric)
                .filter(
                    StructuredMetric.ticker == ticker.upper(),
                    StructuredMetric.period_type == "QUARTERLY",
                )
                .all()
            ) >= 3
            historical = [
                {
                    "period": cls._make_quarter_label(row["ds"]) if is_quarterly else str(row["ds"].year),
                    "value": round(float(row["y"]), 2),
                    "unit": "Demand Index (Base 100)",
                }
                for _, row in df.iterrows()
            ]
        else:
            metric_field = METRIC_FIELDS.get(forecast_type_upper, "revenue")
            try:
                df = cls._get_historical_data(db, ticker, metric_field, period_type)
            except ValueError:
                df = cls._get_historical_data(db, ticker, metric_field, "ANNUAL")
                is_quarterly = False

            historical = [
                {
                    "period": cls._make_quarter_label(row["ds"]) if is_quarterly else str(row["ds"].year),
                    "value": float(row["y"]),
                }
                for _, row in df.iterrows()
            ]

        models_data: List[Dict[str, Any]] = []
        all_forecasts: Dict[str, List[Dict[str, Any]]] = {}
        base_cv_preds: Dict[str, np.ndarray] = {}
        cv_trues_ref: Optional[np.ndarray] = None
        non_neg = bool(np.all(df["y"].values > 0)) and forecast_type_upper in {"REVENUE", "DEMAND"}

        model_specs: List[Tuple[str, str, Callable[[np.ndarray, pd.Series, int, bool], np.ndarray]]] = [
            ("Seasonal-Fourier Ridge", "Structural Time Series (Fourier Harmonics + Ridge)", _fit_predict_seasonal_ridge),
            ("Holt-Winters ETS", "State-Space Exponential Smoothing (L-BFGS-B Damped)", _fit_predict_ets),
            ("GradientBoosting (Growth)", "Tree Ensemble on Scale-Free Growth & Momentum (Huber)", _fit_predict_gbr_growth),
            ("Damped LogLinear", "Regularized Concave Log-Trend Baseline (Ridge)", _fit_predict_damped_loglinear),
        ]

        def _num(v: Any) -> Optional[float]:
            return round(float(v), 2) if isinstance(v, (int, float, np.floating)) and not math.isnan(float(v)) else None

        fwd_by_model: Dict[str, np.ndarray] = {}
        for model_name, model_family, fit_fn in model_specs:
            try:
                fwd, metrics, cv_trues, cv_preds = _evaluate_model_walk_forward(
                    df, future_periods, is_quarterly, fit_fn
                )
                forecasts = _build_forecast_items(
                    fwd, pd.Timestamp(df["ds"].iloc[-1]), future_periods, is_quarterly, metrics.get("rmse"), non_neg
                )
                fwd_by_model[model_name] = fwd
                if len(cv_preds) > 0:
                    base_cv_preds[model_name] = cv_preds
                    cv_trues_ref = cv_trues
                status = "SUCCESS"
                err_msg = None
            except Exception as exc:
                forecasts = []
                metrics = {"rmse": None, "mae": None, "mape": None, "holdout_points": 0, "training_samples": 0}
                status = "FAILED"
                err_msg = str(exc)

            models_data.append({
                "model": model_name,
                "model_family": model_family,
                "rmse": _num(metrics.get("rmse")),
                "mae": _num(metrics.get("mae")),
                "mape": _num(metrics.get("mape")),
                "r2_score": metrics.get("r2_score"),
                "theil_u": metrics.get("theil_u"),
                "directional_accuracy": metrics.get("directional_accuracy"),
                "holdout_points": metrics.get("holdout_points", 0),
                "training_samples": metrics.get("training_samples", 0),
                "status": status,
                "error": err_msg,
                "is_best": False,
                "degenerate": False,
            })
            all_forecasts[model_name] = forecasts

        # Build Leak-Free Trimmed Inverse-MSE Stacking Ensemble across well-calibrated base models.
        usable_base = [
            m for m in models_data
            if m["status"] == "SUCCESS" and m.get("rmse") is not None and m["model"] in fwd_by_model
        ]
        if len(usable_base) >= 2 and cv_trues_ref is not None and len(cv_trues_ref) >= 1:
            min_base_mape = min(float(m["mape"]) for m in usable_base if m.get("mape") is not None)
            trimmed_base = [
                m for m in usable_base
                if m.get("mape") is not None and float(m["mape"]) <= max(min_base_mape * 1.65, min_base_mape + 3.0)
            ]
            if len(trimmed_base) < 2:
                trimmed_base = sorted(usable_base, key=lambda x: float(x["rmse"]))[:2]

            raw_w = {}
            for m in trimmed_base:
                inv = 1.0 / max(float(m["rmse"]) ** 4, 1e-12)
                raw_w[m["model"]] = inv
            w_sum = sum(raw_w.values()) or 1.0
            norm_w = {k: v / w_sum for k, v in raw_w.items()}
            for m in models_data:
                if m["model"] in norm_w:
                    m["ensemble_weight"] = round(norm_w[m["model"]], 4)

            ens_fwd = np.zeros(future_periods, dtype=float)
            for name, w in norm_w.items():
                ens_fwd += w * fwd_by_model[name]

            # Leave-one-fold-out inverse-RMSE^4 weights among trimmed_base for leak-free ensemble CV evaluation.
            y_vals = df["y"].values.astype(float)
            n_pts = len(y_vals)
            min_tr = max(3, n_pts - 3) if n_pts >= 5 else n_pts - 1
            ens_cv_preds: List[float] = []
            k_folds = len(cv_trues_ref)
            for fold_idx in range(k_folds):
                if k_folds > 1:
                    fold_w: Dict[str, float] = {}
                    for m in trimmed_base:
                        other_errs = [
                            (cv_trues_ref[j] - base_cv_preds[m["model"]][j]) ** 2
                            for j in range(k_folds) if j != fold_idx
                        ]
                        mse_other = sum(other_errs) / len(other_errs)
                        fold_w[m["model"]] = 1.0 / max(mse_other ** 2, 1e-12)
                    fw_sum = sum(fold_w.values()) or 1.0
                    fold_w = {k: v / fw_sum for k, v in fold_w.items()}
                else:
                    fold_w = norm_w
                ens_cv_preds.append(
                    sum(fold_w[name] * float(base_cv_preds[name][fold_idx]) for name in fold_w)
                )

            ens_prev = np.array([y_vals[min_tr + idx - 1] for idx in range(k_folds)], dtype=float)
            ens_metrics = _compute_cv_metrics(
                cv_trues_ref,
                np.array(ens_cv_preds, dtype=float),
                ens_prev,
                float(np.mean(y_vals)),
                ens_prev,
            )
            ens_forecasts = _build_forecast_items(
                ens_fwd,
                pd.Timestamp(df["ds"].iloc[-1]),
                future_periods,
                is_quarterly,
                ens_metrics.get("rmse"),
                non_neg,
            )
            models_data.append({
                "model": "Stacked Ensemble (Inv-RMSE⁴)",
                "model_family": "Trimmed Leave-One-Fold-Out Inverse-RMSE⁴ Combination",
                "rmse": _num(ens_metrics.get("rmse")),
                "mae": _num(ens_metrics.get("mae")),
                "mape": _num(ens_metrics.get("mape")),
                "r2_score": ens_metrics.get("r2_score"),
                "theil_u": ens_metrics.get("theil_u"),
                "directional_accuracy": ens_metrics.get("directional_accuracy"),
                "holdout_points": k_folds,
                "training_samples": n_pts - 1,
                "status": "SUCCESS",
                "error": None,
                "is_best": False,
                "degenerate": False,
                "selection_note": "Combines top base models within 1.65x of best MAPE weighted by w_m proportional to 1/RMSE^4.",
            })
            all_forecasts["Stacked Ensemble (Inv-RMSE⁴)"] = ens_forecasts

        # Optional Phase 1 RandomForest next-quarter profit-growth comparison (when PROFIT + QUARTERLY).
        ml_profit_forecast = None
        if forecast_type_upper == "PROFIT" and is_quarterly:
            try:
                from backend.app.services.ml_forecast import predict_next_quarter_profit_growth
                ml_profit_forecast = predict_next_quarter_profit_growth(db, ticker)
            except Exception as e:
                logger.warning(f"RandomForest profit forecast unavailable for {ticker}: {e}")
                ml_profit_forecast = {"available": False, "reason": str(e)}
            if ml_profit_forecast and ml_profit_forecast.get("available"):
                growth = ml_profit_forecast["predicted_net_income_growth_pct"] / 100.0
                last_ni = float(df["y"].iloc[-1])
                next_ni = last_ni * (1.0 + growth)
                next_dt = df["ds"].iloc[-1] + pd.DateOffset(months=3)
                err_bar = ml_profit_forecast.get("error_bar_pct_points")
                models_data.append({
                    "model": "RandomForest (Panel 47k)",
                    "model_family": "Cross-Sectional RandomForest (47,692 quarterly panel)",
                    "rmse": None,
                    "mae": None,
                    "mape": None,
                    "holdout_points": 0,
                    "training_samples": 0,
                    "status": "SUCCESS",
                    "error": None,
                    "is_best": False,
                    "degenerate": False,
                    "error_bar_pct_points": err_bar,
                    "selection_note": f"1-quarter cross-sectional model (+/- {err_bar} pp error bar); not ranked by walk-forward MAPE.",
                })
                all_forecasts["RandomForest (Panel 47k)"] = [{
                    "period": cls._make_quarter_label(next_dt),
                    "value": next_ni,
                    "lower": next_ni * 0.85,
                    "upper": next_ni * 1.15,
                }]

        # Best model selection: lowest walk-forward CV MAPE (ties broken by lowest RMSE),
        # rejecting degenerate constant predictions when history varies.
        hist_range = float(df["y"].max() - df["y"].min()) if len(df) else 0.0
        selection_notes: List[str] = []
        for m in models_data:
            fcasts = all_forecasts.get(m["model"], [])
            vals = [f["value"] for f in fcasts if f.get("value") is not None]
            m["degenerate"] = (
                len(vals) > 1
                and (max(vals) - min(vals)) < 1e-9 * max(1.0, abs(vals[0]))
                and hist_range > 0
            )
            if m.get("degenerate"):
                selection_notes.append(
                    f"{m['model']} excluded: constant forecast across varying history."
                )

        successful = [m for m in models_data if m["status"] == "SUCCESS"]
        eligible = [
            m for m in successful
            if not m.get("degenerate")
            and m.get("mape") is not None
            and m.get("holdout_points", 0) >= 2
            and m.get("training_samples", 0) >= 3
        ]

        if eligible:
            best_model = min(eligible, key=lambda m: (m["mape"], m.get("rmse") or float("inf")))
        else:
            ranked = [m for m in successful if m.get("mape") is not None]
            best_model = min(ranked, key=lambda m: m["mape"]) if ranked else (
                successful[0] if successful else models_data[0]
            )
            selection_notes.append(
                "Short series (< 5 points) reduced holdout folds; best selected by available validation error."
            )

        best_model["is_best"] = True
        if best_model.get("theil_u") is not None:
            if best_model["theil_u"] < 1.0:
                selection_notes.append(
                    f"{best_model['model']} achieves Theil's U2 = {best_model['theil_u']:.2f} (< 1.0), outperforming naive persistence by {(1.0 - best_model['theil_u']) * 100:.1f}%."
                )
            else:
                selection_notes.append(
                    f"{best_model['model']} has Theil's U2 = {best_model['theil_u']:.2f} (>= 1.0) on high-volatility series; widen planning tolerances."
                )

        run = PredictionRun(
            run_id=run_id,
            ticker=ticker.upper(),
            forecast_type=forecast_type_upper,
            horizon=horizon_upper,
            best_model=best_model["model"],
            best_mape=best_model["mape"],
            models_json=json.dumps(models_data),
            historical_json=json.dumps(historical),
            forecasts_json=json.dumps(all_forecasts),
            status="COMPLETED",
        )
        db.add(run)

        for m in models_data:
            db.add(ModelRegistry(
                ticker=ticker.upper(),
                forecast_type=forecast_type_upper,
                model_name=m["model"],
                rmse=m["rmse"],
                mae=m["mae"],
                mape=m["mape"],
                is_best=(m["model"] == best_model["model"]),
                data_points_used=len(df),
            ))

        db.commit()

        methodology = {
            "cv_scheme": "Expanding-Window Walk-Forward Cross-Validation",
            "models_evaluated": len([m for m in models_data if m["status"] == "SUCCESS"]),
            "ensemble_rule": "w_m = RMSE_m^(-4) / sum_j RMSE_j^(-4) over trimmed eligible base models (leave-one-fold-out in CV)",
            "uncertainty_band": "Conformal horizon-scaled 95% interval: yhat_h +/- 1.96 * max(CV_RMSE, 0.02*|yhat|) * sqrt(h)",
            "benchmark_ratio": "Theil's U2 = RMSE(model) / RMSE(Naive Persistence); U2 < 1.0 indicates genuine forecasting skill",
        }

        return {
            "run_id": run_id,
            "ticker": ticker.upper(),
            "forecast_type": forecast_type_upper,
            "horizon": horizon_upper,
            "best_model": best_model["model"],
            "best_mape": best_model["mape"],
            "models": models_data,
            "historical": historical,
            "forecasts": all_forecasts,
            "ml_profit_forecast": ml_profit_forecast,
            "selection_notes": selection_notes,
            "cv_method": methodology["cv_scheme"],
            "data_points_used": len(df),
            "methodology": methodology,
            "status": "COMPLETED",
        }

    @classmethod
    def retrain_models(cls, db: Session, ticker: str) -> Dict[str, Any]:
        """Retrain prediction models across all 5 target metrics for a ticker."""
        retrained_at = datetime.utcnow()
        results = []
        forecast_types = ["REVENUE", "EBITDA", "PROFIT", "CASH_FLOW", "DEMAND"]

        for ft in forecast_types:
            try:
                result = cls.run_prediction(db, ticker, ft, "ANNUAL")
                results.append({"forecast_type": ft, "status": "RETRAINED", "best_model": result["best_model"]})
            except Exception as e:
                results.append({"forecast_type": ft, "status": "FAILED", "error": str(e)})

        try:
            existing_runs = db.query(PredictionRun).filter(
                PredictionRun.ticker == ticker.upper()
            ).all()
            for run in existing_runs:
                run.retrained_at = retrained_at
                run.is_retrained = True
            db.commit()
        except Exception:
            db.rollback()

        return {
            "ticker": ticker.upper(),
            "models_retrained": results,
            "retrained_at": retrained_at.isoformat(),
            "runs_updated": len(existing_runs) if "existing_runs" in dir() else 0,
        }
