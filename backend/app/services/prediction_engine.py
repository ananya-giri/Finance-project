import uuid
import json
import logging
import numpy as np
import pandas as pd
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional, Tuple
from sqlalchemy.orm import Session

logger = logging.getLogger("prediction_engine")

from backend.app.models.structured_metrics import StructuredMetric
from backend.app.models.company import Company
from backend.app.models.predictions import PredictionRun, ModelRegistry

# Metric field mapping
METRIC_FIELDS = {
    "REVENUE": "revenue",
    "EBITDA": "ebitda",
    "PROFIT": "net_profit",
    "CASH_FLOW": "operating_cash_flow",
    "DEMAND": "revenue"  # Demand proxy = revenue growth
}

# Horizon → number of future periods
HORIZON_PERIODS = {
    "QUARTERLY": 4,
    "ANNUAL": 1,
    "THREE_YEAR": 3,
    "FIVE_YEAR": 5
}

class PredictionEngine:

    @staticmethod
    def _get_historical_data(db: Session, ticker: str, metric_field: str, period_type: str = "ANNUAL") -> pd.DataFrame:
        """Fetch and prepare historical time series data."""
        from sqlalchemy import asc
        company = db.query(Company).filter(Company.ticker == ticker.upper()).first()
        if not company:
            raise ValueError(f"Company {ticker} not found. Please ingest data first.")

        metrics = db.query(StructuredMetric).filter(
            StructuredMetric.company_id == company.id,
            StructuredMetric.period_type == period_type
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
            StructuredMetric.period_type == period_type
        ).order_by(asc(StructuredMetric.period_end_date)).all()

        if len(metrics) < 3 and period_type == "QUARTERLY":
            metrics = db.query(StructuredMetric).filter(
                StructuredMetric.company_id == company.id,
                StructuredMetric.period_type == "ANNUAL"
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
        """Run Prophet model and return forecasts + metrics.
        When is_quarterly=True, returns 4 future quarters with proper 'Q1 YYYY' labels.
        If the Prophet library is not installed in this environment the model
        is reported UNAVAILABLE (mape None) instead of a fake FAILED row
        with MAPE 999999 — a missing library is not a measured error.
        """
        try:
            from prophet import Prophet
        except ImportError:
            return [], {"rmse": None, "mae": None, "mape": None,
                        "error": "Prophet library is not installed in this environment",
                        "unavailable": True, "holdout_points": 0, "training_samples": 0}
        try:
            model = Prophet(yearly_seasonality=True, weekly_seasonality=False, daily_seasonality=False, interval_width=0.95)
            train_df = df[["ds", "y"]].copy()
            model.fit(train_df)

            # For quarterly use QE freq, for annual use YE
            freq = "QE" if is_quarterly else "YE"
            future = model.make_future_dataframe(periods=future_periods, freq=freq)
            forecast = model.predict(future)

            # Cross-validation metrics (simple holdout)
            if len(df) >= 4:
                train = train_df.iloc[:-2]
                test = train_df.iloc[-2:]
                m2 = Prophet(yearly_seasonality=True, weekly_seasonality=False, daily_seasonality=False)
                m2.fit(train)
                pred = m2.predict(pd.DataFrame({"ds": test["ds"]}))
                y_true = test["y"].values
                y_pred = pred["yhat"].values
                rmse = float(np.sqrt(np.mean((y_true - y_pred) ** 2)))
                mae = float(np.mean(np.abs(y_true - y_pred)))
                mape = float(np.mean(np.abs((y_true - y_pred) / (y_true + 1e-8))) * 100)
            else:
                rmse, mae, mape = 0.0, 0.0, 0.0

            future_forecast = forecast.tail(future_periods)
            forecasts = []
            for _, row in future_forecast.iterrows():
                if is_quarterly:
                    period_label = PredictionEngine._make_quarter_label(row["ds"])
                else:
                    period_label = str(row["ds"].year)
                forecasts.append({
                    "period": period_label,
                    "value": float(row["yhat"]),
                    "lower": float(row["yhat_lower"]),
                    "upper": float(row["yhat_upper"])
                })

            return forecasts, {"rmse": rmse, "mae": mae, "mape": mape,
                               "holdout_points": 2 if len(df) >= 4 else 0,
                               "training_samples": len(df) - 2 if len(df) >= 4 else len(df)}
        except Exception as e:
            return [], {"rmse": None, "mae": None, "mape": None, "error": str(e),
                        "holdout_points": 0, "training_samples": 0}

    @staticmethod
    def _run_arima(df: pd.DataFrame, future_periods: int, is_quarterly: bool = False) -> Tuple[List[Dict], Dict]:
        """Run ARIMA model.
        If statsmodels is not installed the model is reported UNAVAILABLE
        (mape None) instead of a fake FAILED row with MAPE 999999.
        """
        try:
            from statsmodels.tsa.arima.model import ARIMA
        except ImportError:
            return [], {"rmse": None, "mae": None, "mape": None,
                        "error": "statsmodels is not installed in this environment",
                        "unavailable": True, "holdout_points": 0, "training_samples": 0}
        try:
            y = df["y"].values

            # Fit ARIMA(1,1,1)
            model = ARIMA(y, order=(1, 1, 1))
            fitted = model.fit()

            # Forecast. statsmodels >= 0.14 returns plain ndarrays (not
            # Series/DataFrames) from get_forecast(), so index with [i],
            # not .iloc[i] — the old .iloc call raised AttributeError and
            # made ARIMA fail on every run.
            forecast_obj = fitted.get_forecast(steps=future_periods)
            forecast_result = np.asarray(forecast_obj.predicted_mean)
            conf_int = np.asarray(forecast_obj.conf_int())

            # Metrics via holdout
            if len(y) >= 4:
                train_y = y[:-2]
                test_y = y[-2:]
                m2 = ARIMA(train_y, order=(1, 1, 1)).fit()
                pred = m2.forecast(steps=2)
                rmse = float(np.sqrt(np.mean((test_y - pred) ** 2)))
                mae = float(np.mean(np.abs(test_y - pred)))
                mape = float(np.mean(np.abs((test_y - pred) / (test_y + 1e-8))) * 100)
            else:
                rmse, mae, mape = 0.0, 0.0, 0.0

            last_dt = df["ds"].iloc[-1]
            forecasts = []
            for i in range(future_periods):
                if is_quarterly:
                    # Advance by quarter steps from last date
                    next_dt = last_dt + pd.DateOffset(months=3 * (i + 1))
                    period_label = PredictionEngine._make_quarter_label(next_dt)
                else:
                    period_label = str(last_dt.year + i + 1)
                forecasts.append({
                    "period": period_label,
                    "value": float(forecast_result[i]),
                    "lower": float(conf_int[i, 0]),
                    "upper": float(conf_int[i, 1])
                })

            return forecasts, {"rmse": rmse, "mae": mae, "mape": mape,
                               "holdout_points": 2 if len(y) >= 4 else 0,
                               "training_samples": len(y) - 2 if len(y) >= 4 else len(y)}
        except Exception as e:
            return [], {"rmse": None, "mae": None, "mape": None, "error": str(e),
                        "holdout_points": 0, "training_samples": 0}

    @staticmethod
    def _run_xgboost(df: pd.DataFrame, future_periods: int, is_quarterly: bool = False) -> Tuple[List[Dict], Dict]:
        """Run XGBoost regression with lag features."""
        try:
            try:
                import xgboost as xgb
                model_cls = lambda: xgb.XGBRegressor(n_estimators=100, learning_rate=0.1, max_depth=3, random_state=42)
            except ImportError:
                from sklearn.ensemble import GradientBoostingRegressor
                model_cls = lambda: GradientBoostingRegressor(n_estimators=100, learning_rate=0.1, max_depth=3, random_state=42)

            y = df["y"].values
            n = len(y)

            # Create lag features
            X, Y = [], []
            lag = min(3, n - 1)
            for i in range(lag, n):
                X.append(y[i-lag:i])
                Y.append(y[i])
            X, Y = np.array(X), np.array(Y)

            if len(X) < 2:
                return [], {"rmse": None, "mae": None, "mape": None,
                            "error": "insufficient data: lag features need at least 2 rows",
                            "holdout_points": 0, "training_samples": 0}

            # Holdout split
            split = max(1, len(X) - 2)
            X_train, X_test = X[:split], X[split:]
            Y_train, Y_test = Y[:split], Y[split:]

            model = model_cls()
            model.fit(X_train, Y_train)

            if len(X_test) > 0:
                pred = model.predict(X_test)
                rmse = float(np.sqrt(np.mean((Y_test - pred) ** 2)))
                mae = float(np.mean(np.abs(Y_test - pred)))
                mape = float(np.mean(np.abs((Y_test - pred) / (Y_test + 1e-8))) * 100)
            else:
                rmse, mae, mape = 0.0, 0.0, 0.0

            # Generate future forecasts
            last_window = list(y[-lag:])
            forecasts = []
            last_dt = df["ds"].iloc[-1]
            last_year = last_dt.year
            for i in range(future_periods):
                x_input = np.array([last_window[-lag:]])
                pred_val = float(model.predict(x_input)[0])
                if is_quarterly:
                    next_dt = last_dt + pd.DateOffset(months=3 * (i + 1))
                    period_label = PredictionEngine._make_quarter_label(next_dt)
                else:
                    period_label = str(last_year + i + 1)
                forecasts.append({
                    "period": period_label,
                    "value": pred_val,
                    "lower": pred_val * 0.9,
                    "upper": pred_val * 1.1
                })
                last_window.append(pred_val)

            return forecasts, {"rmse": rmse, "mae": mae, "mape": mape,
                               "holdout_points": len(X_test),
                               "training_samples": len(X_train)}
        except Exception as e:
            return [], {"rmse": None, "mae": None, "mape": None, "error": str(e),
                        "holdout_points": 0, "training_samples": 0}

    @staticmethod
    def _run_linear(df: pd.DataFrame, future_periods: int, is_quarterly: bool = False) -> Tuple[List[Dict], Dict]:
        """Run Linear Regression as baseline model (uses sklearn when installed, else numpy OLS)."""
        try:
            y = df["y"].values.astype(float)
            n = len(y)
            x_idx = np.arange(n, dtype=float)

            try:
                from sklearn.linear_model import LinearRegression

                def _fit_predict(x_tr, y_tr, x_te):
                    m = LinearRegression()
                    m.fit(x_tr.reshape(-1, 1), y_tr)
                    return m.predict(x_te.reshape(-1, 1))
            except ImportError:
                def _fit_predict(x_tr, y_tr, x_te):
                    slope, intercept = np.polyfit(x_tr, y_tr, 1)
                    return slope * x_te + intercept

            # Holdout
            if n >= 4:
                pred = _fit_predict(x_idx[:-2], y[:-2], x_idx[-2:])
                rmse = float(np.sqrt(np.mean((y[-2:] - pred) ** 2)))
                mae = float(np.mean(np.abs(y[-2:] - pred)))
                mape = float(np.mean(np.abs((y[-2:] - pred) / (y[-2:] + 1e-8))) * 100)
            else:
                rmse, mae, mape = 0.0, 0.0, 0.0

            x_fut = np.arange(n, n + future_periods, dtype=float)
            fut_preds = _fit_predict(x_idx, y, x_fut)

            last_dt = df["ds"].iloc[-1]
            last_year = last_dt.year
            forecasts = []
            for i in range(future_periods):
                pred_val = float(fut_preds[i])
                if is_quarterly:
                    next_dt = last_dt + pd.DateOffset(months=3 * (i + 1))
                    period_label = PredictionEngine._make_quarter_label(next_dt)
                else:
                    period_label = str(last_year + i + 1)
                forecasts.append({
                    "period": period_label,
                    "value": pred_val,
                    "lower": pred_val * 0.85,
                    "upper": pred_val * 1.15
                })

            return forecasts, {"rmse": rmse, "mae": mae, "mape": mape,
                               "holdout_points": 2 if n >= 4 else 0,
                               "training_samples": n - 2 if n >= 4 else n}
        except Exception as e:
            return [], {"rmse": None, "mae": None, "mape": None, "error": str(e),
                        "holdout_points": 0, "training_samples": 0}

    @classmethod
    def run_prediction(cls, db: Session, ticker: str, forecast_type: str, horizon: str) -> Dict[str, Any]:
        """Main entry point: run all models, compare, store results .
        DEMAND type uses revenue growth rate as proxy.
        QUARTERLY horizon returns 4 future quarters with 'Q1 YYYY' labels.
        """
        run_id = str(uuid.uuid4())[:16]
        forecast_type_upper = forecast_type.upper()
        horizon_upper = horizon.upper()
        future_periods = HORIZON_PERIODS.get(horizon_upper, 1)
        is_quarterly = (horizon_upper == "QUARTERLY")

        # DEMAND type uses demand index series (base 100)
        period_type = "QUARTERLY" if is_quarterly else "ANNUAL"
        if forecast_type_upper == "DEMAND":
            df = cls._get_demand_data(db, ticker, period_type)
            historical = [
                {
                    "period": PredictionEngine._make_quarter_label(row["ds"]) if is_quarterly else str(row["ds"].year),
                    "value": round(float(row["y"]), 2),
                    "unit": "Demand Index (Base 100)"
                }
                for _, row in df.iterrows()
            ]
        else:
            metric_field = METRIC_FIELDS.get(forecast_type_upper, "revenue")
            # Fetch quarterly data when horizon is QUARTERLY
            try:
                df = cls._get_historical_data(db, ticker, metric_field, period_type)
            except ValueError:
                # Fallback to ANNUAL if quarterly data insufficient
                df = cls._get_historical_data(db, ticker, metric_field, "ANNUAL")
                is_quarterly = False

            historical = [
                {
                    "period": PredictionEngine._make_quarter_label(row["ds"]) if is_quarterly else str(row["ds"].year),
                    "value": float(row["y"])
                }
                for _, row in df.iterrows()
            ]

        # Run all models — pass is_quarterly flag for proper labels
        models_data = []
        all_forecasts = {}

        for model_name, run_fn in [
            ("Prophet", cls._run_prophet),
            ("ARIMA", cls._run_arima),
            ("XGBoost", cls._run_xgboost),
            ("Linear", cls._run_linear)
        ]:
            forecasts, metrics = run_fn(df, future_periods, is_quarterly)
            # A model whose library is missing is UNAVAILABLE, not FAILED,
            # and its error metrics stay None — a missing library is not a
            # measured 999999% error.
            status = (
                "UNAVAILABLE" if metrics.get("unavailable")
                else ("SUCCESS" if forecasts else "FAILED")
            )
            def _num(v):
                return round(v, 2) if isinstance(v, (int, float)) else None
            model_result = {
                "model": model_name,
                "rmse": _num(metrics.get("rmse")),
                "mae": _num(metrics.get("mae")),
                "mape": _num(metrics.get("mape")),
                "holdout_points": metrics.get("holdout_points", 0),
                "training_samples": metrics.get("training_samples", 0),
                "status": status,
                "error": metrics.get("error"),
                "is_best": False,
                "degenerate": False,
            }
            models_data.append(model_result)
            all_forecasts[model_name] = forecasts

        # RandomForest profit model (, trained on 47,692 quarterly
        # records): for PROFIT + QUARTERLY it is the one-quarter-ahead
        # profit forecast, shown alongside the time-series models so the
        # Forecasting Agent and /predictions agree on next-quarter profit.
        # It is NOT ranked by holdout MAPE — it predicts a growth rate,
        # not a level, and only forecasts one quarter ahead.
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
                    "model": "RandomForest",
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
                    "selection_note": (
                        "1-quarter model; not ranked by holdout MAPE. "
                        f"Average error ±{err_bar} points — a rough direction, "
                        "not a precise number"
                    ),
                })
                all_forecasts["RandomForest"] = [{
                    "period": cls._make_quarter_label(next_dt),
                    "value": next_ni,
                    "lower": next_ni * 0.85,
                    "upper": next_ni * 1.15,
                }]

        # Auto-select best model by MAPE, skipping degenerate
        # forecasts: a model that predicts the same flat value for every
        # future period while history varies (e.g. an XGBoost trained on
        # 2 lag samples) must not win on a 1-point holdout MAPE.
        hist_range = float(df["y"].max() - df["y"].min()) if len(df) else 0.0
        selection_notes = []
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
                    f"{m['model']} excluded from best selection: constant "
                    f"forecast {vals[0]:,.2f} across {len(vals)} periods "
                    "while history varies"
                )
        successful = [m for m in models_data if m["status"] == "SUCCESS"]
        # A model may only win "best" when its MAPE was actually measured on
        # enough evidence: at least 3 training samples and at least 2 holdout
        # points. Without this, an XGBoost trained on ONE lag sample wins an
        # ANNUAL forecast on a 1-point holdout by predicting last year's
        # value (e.g. $391B for 2026 — below the actual 2025 revenue).
        eligible = []
        for m in successful:
            if m.get("degenerate") or m.get("mape") is None:
                continue
            if m.get("holdout_points", 0) < 2 or m.get("training_samples", 0) < 3:
                selection_notes.append(
                    f"{m['model']} not eligible for best: trained on "
                    f"{m.get('training_samples', 0)} sample(s) with "
                    f"{m.get('holdout_points', 0)} holdout point(s) — needs at "
                    "least 3 training samples and 2 holdout points"
                )
                continue
            eligible.append(m)
        if eligible:
            best_model = min(eligible, key=lambda m: m["mape"])
        else:
            ranked = [m for m in successful if m.get("mape") is not None]
            best_model = min(ranked, key=lambda m: m["mape"]) if ranked else (
                successful[0] if successful else models_data[0]
            )
            selection_notes.append(
                "No model met the evidence bar for best selection — best chosen "
                "by MAPE anyway; treat with caution"
            )
        best_model["is_best"] = True
        if best_model.get("holdout_points", 0) < 2:
            selection_notes.append(
                f"Best model {best_model['model']} holdout has only "
                f"{best_model.get('holdout_points', 0)} point(s) — treat its MAPE as indicative"
            )
        # A poor best MAPE is a finding, not a display bug: say why, so a
        # 40-50% MAPE does not read as a broken model.
        if best_model.get("mape") is not None and best_model["mape"] > 20:
            if is_quarterly:
                selection_notes.append(
                    f"Best MAPE is {best_model['mape']:.1f}% — quarterly data is "
                    "strongly seasonal (the December holiday quarter is far above "
                    "the rest) and these trend models do not model seasonality, "
                    "so quarterly forecasts are rough. Annual forecasts fit far better."
                )
            else:
                selection_notes.append(
                    f"Best MAPE is {best_model['mape']:.1f}% — even the best model "
                    "fits this series poorly, so treat the forecast as rough."
                )

        # Store in DB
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
            status="COMPLETED"
        )
        db.add(run)

        # Update model registry
        for m in models_data:
            reg = ModelRegistry(
                ticker=ticker.upper(),
                forecast_type=forecast_type_upper,
                model_name=m["model"],
                rmse=m["rmse"],
                mae=m["mae"],
                mape=m["mape"],
                is_best=(m["model"] == best_model["model"]),
                data_points_used=len(df)
            )
            db.add(reg)

        db.commit()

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
            "status": "COMPLETED"
        }

    @classmethod
    def retrain_models(cls, db: Session, ticker: str) -> Dict[str, Any]:
        """Retrain prediction models for a ticker with latest data.
        Updates retrained_at on existing PredictionRun rows and logs to DB.
        """
        retrained_at = datetime.utcnow()
        results = []
        forecast_types = ["REVENUE", "EBITDA", "PROFIT", "CASH_FLOW", "DEMAND"]

        for ft in forecast_types:
            try:
                result = cls.run_prediction(db, ticker, ft, "ANNUAL")
                results.append({"forecast_type": ft, "status": "RETRAINED", "best_model": result["best_model"]})
            except Exception as e:
                results.append({"forecast_type": ft, "status": "FAILED", "error": str(e)})

        # Update retrained_at on all existing PredictionRun rows for this ticker
        try:
            existing_runs = db.query(PredictionRun).filter(
                PredictionRun.ticker == ticker.upper()
            ).all()
            for run in existing_runs:
                run.retrained_at = retrained_at
                run.is_retrained = True
            db.commit()
        except Exception as e:
            db.rollback()

        return {
            "ticker": ticker.upper(),
            "models_retrained": results,
            "retrained_at": retrained_at.isoformat(),
            "runs_updated": len(existing_runs) if 'existing_runs' in dir() else 0
        }
