"""
(Step 4, 2026-11-26): Machine-learning profit forecast.

Loads the trained RandomForest (backend/models/finance_best_model.pkl —
local file, never committed; see .gitignore) and predicts next-quarter
Net Income growth from the company's latest quarterly numbers in the
project database.

What the model is (verified 2026-11-26, steps 1-3):
- Trained on 47,692 quarterly records (2020-Q2 to 2025-Q4); target =
  next-quarter Net Income growth, capped to -20.36 ... +17.33.
- On the test years (2024-Q1 onward): average error 1.478, direction
  right 59.9% of the time. The signal is real but weak — use this
  forecast ALONGSIDE the deterministic scenarios, never instead of them.
- Top drivers: the company's own Net Income, pre-tax profit, operating
  profit and operating cash flow. The sentiment input barely matters.

What this service does:
- Builds the model's 32 inputs from the database: the latest quarterly
  financial statements (income / balance / cash-flow), macro indicators
  (US CPI, Fed funds, S&P 500), the company sector, and a trailing size
  band from the company's own quarterly revenue history.
- Inputs the database does not hold are left blank; the model's own
  built-in step fills them with the training average. The sentiment
  input has no source in this database, so it is set to a neutral 0.5.
- Never crashes the caller: any problem returns {"available": False,
  "reason": ...} and the Forecasting Agent falls back to its
  deterministic scenarios.
- Phase 1 (2026-12-14): live inputs are checked against the full training
  distribution (feature_ranges.json). Severely out-of-distribution inputs
  suppress the prediction instead of presenting an extrapolation as a
  forecast, and explain_ml_forecast() runs SHAP on this actual production
  pipeline (not a reference model).
"""

import hashlib
import json
import logging
import os
import pickle
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger("ml_forecast")

# Verified on the test years (steps 2-3, 2026-11-26). Shown with every
# prediction so nobody mistakes a weak signal for a precise forecast.
MODEL_INFO = {
    "model": "RandomForest (300 trees), trained on 47,692 quarterly records",
    "target": "Next-quarter Net Income growth (capped to -20.36 ... +17.33)",
    "test_average_error": 1.478,
    "test_direction_right_pct": 59.9,
    "note": (
        "Weak signal: on past data the model beats guessing 'no change' by "
        "only about 1% and explains about 6% of profit growth. Treat the "
        "prediction as a rough direction, not a precise number."
    ),
}

# Training ranges for the three macro inputs, measured on the training file
# (Financial_Performance_Final_ML_Ready.xlsx, 47,692 rows, 2020-Q2 to
# 2025-Q4). A live input outside its range means the model is extrapolating
# — it is flagged on the prediction so the number is never read as a
# confident forecast. (Verified 2026-11-26: the S&P 500 input 7,722.6 is
# above the training max 5,907, which is part of why the AAPL forecast is
# a rough direction, not a precise number.)
TRAINING_MACRO_RANGES = {
    "Inflation Rate (%)": (1.045, 8.583),
    "Interest Rate (%)": (0.07, 5.33),
    "Share market index": (3320.0, 5907.0),
}

# Exact training column names — the saved model expects these.
NUMERIC_FEATURES = [
    "Inflation Rate (%)", "Interest Rate (%)", "Share market index",
    "Shares (Basic)", "Cash, Cash Equivalents & Short Term Investments",
    "Accounts & Notes Receivable", "Inventories", "Total Current Assets",
    "Property, Plant & Equipment, Net", "Total Assets",
    "Total Current Liabilities", "Long Term Debt", "Total Liabilities",
    "Total Equity", "Net Cash from Operating Activities",
    "Net Cash from Investing Activities", "Net Cash from Financing Activities",
    "Revenue", "Cost of Revenue", "Gross Profit", "Operating Expenses",
    "Selling, General & Administrative", "Research & Development",
    "Operating Income (Loss)", "Interest Expense, Net",
    "Pretax Income (Loss)", "Income Tax (Expense) Benefit, Net",
    "Net Income", "Market Sentiment (0-1)",
]
CATEGORICAL_FEATURES = [
    "Type (Tech/Manufacturing/Semiconductor)",
    "Size_Trailing (leakage-fixed)",
]
FEATURE_COLUMNS = NUMERIC_FEATURES + CATEGORICAL_FEATURES

# yfinance statement key -> model feature (latest quarterly statements).
_INCOME_MAP = {
    "Total Revenue": "Revenue",
    "Cost Of Revenue": "Cost of Revenue",
    "Gross Profit": "Gross Profit",
    "Operating Expense": "Operating Expenses",
    "Operating Income": "Operating Income (Loss)",
    "Net Income": "Net Income",
    "Pretax Income": "Pretax Income (Loss)",
    "Tax Provision": "Income Tax (Expense) Benefit, Net",
    "Research And Development": "Research & Development",
    "Selling General And Administration": "Selling, General & Administrative",
    "Basic Average Shares": "Shares (Basic)",
}
_BALANCE_MAP = {
    "Cash Cash Equivalents And Short Term Investments": "Cash, Cash Equivalents & Short Term Investments",
    "Accounts Receivable": "Accounts & Notes Receivable",
    "Inventory": "Inventories",
    "Current Assets": "Total Current Assets",
    "Net PPE": "Property, Plant & Equipment, Net",
    "Total Assets": "Total Assets",
    "Current Liabilities": "Total Current Liabilities",
    "Long Term Debt": "Long Term Debt",
    "Total Liabilities Net Minority Interest": "Total Liabilities",
    "Stockholders Equity": "Total Equity",
}
_CASHFLOW_MAP = {
    "Operating Cash Flow": "Net Cash from Operating Activities",
    "Investing Cash Flow": "Net Cash from Investing Activities",
    "Financing Cash Flow": "Net Cash from Financing Activities",
}

_MODEL = None
_MODEL_ERROR = None


def _model_path() -> Path:
    from backend.app import config

    repo_root = Path(__file__).resolve().parents[3]
    models_root = (repo_root / "backend" / "models").resolve()
    env_path = os.environ.get("FINANCE_MODEL_PATH")
    if env_path:
        candidate = Path(env_path).resolve()
        if not config.ALLOW_EXTERNAL_MODEL_PATH and models_root not in candidate.parents:
            raise ValueError(
                "FINANCE_MODEL_PATH must reside inside backend/models unless FININTEL_ALLOW_EXTERNAL_MODEL_PATH=true."
            )
        return candidate
    return models_root / "finance_best_model.pkl"


def _expected_model_sha256(path: Path) -> Optional[str]:
    env_sha = os.environ.get("FINANCE_MODEL_SHA256", "").strip().lower()
    if env_sha:
        return env_sha
    checksums_path = path.parent / "model_checksums.json"
    if checksums_path.exists():
        try:
            data = json.loads(checksums_path.read_text(encoding="utf-8"))
            entry = data.get(path.name)
            if isinstance(entry, str) and entry.strip():
                return entry.strip().lower()
        except Exception:
            pass
    return None


def _load_model():
    """Lazy-load the saved model once per process; remember failures."""
    global _MODEL, _MODEL_ERROR
    if _MODEL is not None or _MODEL_ERROR is not None:
        return _MODEL
    try:
        path = _model_path()
    except ValueError as exc:
        _MODEL_ERROR = str(exc)
        logger.warning("[ML] %s", _MODEL_ERROR)
        return None
    if not path.exists():
        _MODEL_ERROR = f"model file not found: {path}"
        logger.warning("[ML] %s", _MODEL_ERROR)
        return None
    expected_sha = _expected_model_sha256(path)
    if expected_sha:
        actual_sha = hashlib.sha256(path.read_bytes()).hexdigest().lower()
        if actual_sha != expected_sha:
            _MODEL_ERROR = f"model checksum mismatch for {path.name}"
            logger.error("[ML] %s", _MODEL_ERROR)
            return None
    try:
        import sklearn  # noqa: F401  (unpickling needs it installed)
    except ImportError:
        _MODEL_ERROR = "scikit-learn is not installed (see requirements.txt)"
        logger.warning("[ML] %s", _MODEL_ERROR)
        return None
    try:
        with open(path, "rb") as f:
            _MODEL = pickle.load(f)
        logger.info("[ML] Loaded model from %s", path)
    except Exception as exc:
        _MODEL_ERROR = f"could not load model file: {exc}"
        logger.warning("[ML] %s", _MODEL_ERROR)
        return None
    return _MODEL


def _statement_json(db, company_id: int, stype: str, fiscal_period: str) -> Dict[str, Any]:
    """Latest quarterly statement of one type for one fiscal period."""
    from backend.app.models.financial_statement import FinancialStatement

    row = (
        db.query(FinancialStatement)
        .filter(
            FinancialStatement.company_id == company_id,
            FinancialStatement.statement_type == stype,
            FinancialStatement.period_type == "QUARTERLY",
            FinancialStatement.fiscal_period == fiscal_period,
        )
        .order_by(FinancialStatement.fiscal_date.desc())
        .first()
    )
    if not row or not row.raw_data_json:
        return {}
    try:
        data = json.loads(row.raw_data_json)
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def _macro(db, symbol: str) -> Optional[float]:
    from backend.app.models.market_intelligence import EconomicIndicator

    row = db.query(EconomicIndicator).filter(EconomicIndicator.symbol == symbol).first()
    return float(row.current_value) if row and row.current_value is not None else None


def _type_from_sector(sector: Optional[str], industry: Optional[str]) -> str:
    text = f"{sector or ''} {industry or ''}".lower()
    if "semiconductor" in text:
        return "Semiconductor"
    if "technology" in text or "telecom" in text:
        return "Tech"
    if ("industrial" in text or "basic material" in text) and "service" not in text:
        return "Manufacturing"
    if (sector or "").strip():
        return "Other"
    return "Unknown"


def _size_trailing(db, company_id: int) -> str:
    """Size band from the trailing average of quarterly Revenue."""
    from backend.app.models.structured_metrics import StructuredMetric

    rows = (
        db.query(StructuredMetric)
        .filter(
            StructuredMetric.company_id == company_id,
            StructuredMetric.period_type == "QUARTERLY",
        )
        .order_by(StructuredMetric.period_end_date.asc())
        .all()
    )
    revenues = [r.revenue for r in rows if r.revenue is not None]
    if not revenues:
        return "Unknown"
    mean_revenue = sum(revenues) / len(revenues)
    if mean_revenue < 100_000_000:
        return "Small"
    if mean_revenue < 1_000_000_000:
        return "Medium"
    return "Large"


def _next_quarter(fiscal_period: str) -> str:
    """'2026-Q2' -> '2026-Q3' (plain label for the predicted quarter)."""
    try:
        year, q = fiscal_period.split("-Q")
        q = int(q)
        if q < 4:
            return f"{year}-Q{q + 1}"
        return f"{int(year) + 1}-Q1"
    except (ValueError, AttributeError):
        return "next quarter"



# ---------------------------------------------------------------------------
# Out-of-distribution detection (Phase 1)
# Training ranges for all 29 numeric features, computed 2026-12-14 over the
# 47,692-row training dataset (ml/run_dividends_corrected.py).
# ---------------------------------------------------------------------------

_FEATURE_RANGES = None


def _feature_ranges() -> Dict[str, Any]:
    global _FEATURE_RANGES
    if _FEATURE_RANGES is None:
        path = Path(__file__).with_name("feature_ranges.json")
        try:
            _FEATURE_RANGES = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("[ML] feature_ranges.json unavailable: %s", exc)
            _FEATURE_RANGES = {}
    return _FEATURE_RANGES


def ood_report(features: Dict[str, Any]) -> Dict[str, Any]:
    """Compare live inputs with the training distribution.

    Hard OOD = outside [min, max]; soft OOD = outside [p1, p99].
    Severe (prediction suppressed) when a macro input is more than 10% of
    its training span beyond the range, any input is more than 100% of its
    span beyond the range, at least 3 inputs are hard-OOD, or more than 10
    numeric inputs are missing.
    """
    ranges = _feature_ranges()
    hard, soft = [], []
    severe_reasons = []
    macro = set(TRAINING_MACRO_RANGES)
    for name in NUMERIC_FEATURES:
        value = features.get(name)
        stats = ranges.get(name)
        if value is None or not stats:
            continue
        lo, hi = float(stats["min"]), float(stats["max"])
        p1, p99 = float(stats["p1"]), float(stats["p99"])
        span = max(hi - lo, 1e-9)
        if value < lo or value > hi:
            excess = (lo - value) if value < lo else (value - hi)
            excess_pct = excess / span * 100.0
            hard.append(
                {
                    "feature": name,
                    "value": value,
                    "training_min": lo,
                    "training_max": hi,
                    "excess_pct_of_span": round(excess_pct, 1),
                }
            )
            if name in macro and excess_pct > 10.0:
                severe_reasons.append(
                    f"macro input {name}={value} is {excess_pct:.0f}% of its training "
                    f"span beyond the training range [{lo}, {hi}]"
                )
            if excess_pct > 100.0:
                severe_reasons.append(
                    f"input {name}={value} is {excess_pct:.0f}% of its training span "
                    f"beyond the training range [{lo}, {hi}]"
                )
        elif value < p1 or value > p99:
            soft.append(
                {"feature": name, "value": value, "training_p1": p1, "training_p99": p99}
            )
    missing = [c for c in NUMERIC_FEATURES if features.get(c) is None]
    if len(hard) >= 3:
        severe_reasons.append(f"{len(hard)} inputs are outside their training ranges")
    if len(missing) > 10:
        severe_reasons.append(f"{len(missing)} of {len(NUMERIC_FEATURES)} numeric inputs are missing")
    return {
        "hard_out_of_range": hard,
        "soft_out_of_range": soft,
        "missing_inputs": missing,
        "severe": bool(severe_reasons),
        "severe_reasons": severe_reasons,
        "reliability": "UNRELIABLE_OOD" if severe_reasons else ("CAUTION_OOD" if hard or soft else "IN_DISTRIBUTION"),
    }


def build_feature_row(db, ticker: str) -> Dict[str, Any]:
    """Build the model's 31 input features for a ticker from the database.

    Returns {"ok": True, "features": {...}, "based_on_quarter": ...} or
    {"ok": False, "reason": ...}. Never fabricates financial values;
    missing inputs stay None for the pipeline's imputer and are reported.
    """
    from backend.app.models.company import Company
    from backend.app.models.structured_metrics import StructuredMetric

    ticker = (ticker or "").upper().strip()
    company = db.query(Company).filter(Company.ticker == ticker).first()
    if not company:
        return {"ok": False, "reason": f"ticker {ticker} not found in the database"}

    latest = (
        db.query(StructuredMetric)
        .filter(
            StructuredMetric.company_id == company.id,
            StructuredMetric.period_type == "QUARTERLY",
        )
        .order_by(StructuredMetric.period_end_date.desc())
        .first()
    )
    if not latest:
        return {"ok": False, "reason": f"no quarterly data for {ticker}"}
    fiscal_period = latest.fiscal_period

    income = _statement_json(db, company.id, "INCOME_STATEMENT", fiscal_period)
    balance = _statement_json(db, company.id, "BALANCE_SHEET", fiscal_period)
    cashflow = _statement_json(db, company.id, "CASH_FLOW", fiscal_period)

    features: Dict[str, Any] = {c: None for c in FEATURE_COLUMNS}
    features["Inflation Rate (%)"] = _macro(db, "CPI-US-HEADLINE")
    features["Interest Rate (%)"] = _macro(db, "RATE-FEDFUNDS")
    features["Share market index"] = _macro(db, "^GSPC")

    for source, mapping in ((income, _INCOME_MAP), (balance, _BALANCE_MAP), (cashflow, _CASHFLOW_MAP)):
        for key, feature in mapping.items():
            value = source.get(key)
            if value is not None:
                try:
                    features[feature] = float(value)
                except (TypeError, ValueError):
                    pass

    if features["Revenue"] is None and latest.revenue is not None:
        features["Revenue"] = float(latest.revenue)
    if features["Net Income"] is None and latest.net_profit is not None:
        features["Net Income"] = float(latest.net_profit)
    if features["Operating Income (Loss)"] is None and latest.ebit is not None:
        features["Operating Income (Loss)"] = float(latest.ebit)
    if features["Net Cash from Operating Activities"] is None and latest.operating_cash_flow is not None:
        features["Net Cash from Operating Activities"] = float(latest.operating_cash_flow)
    if (
        features["Gross Profit"] is None
        and latest.gross_margin is not None
        and features["Revenue"] is not None
    ):
        features["Gross Profit"] = float(latest.gross_margin) * float(features["Revenue"])

    # Phase 3: real FinBERT news sentiment when recent news exists;
    # otherwise neutral 0.5, disclosed in the response note.
    sentiment_value, sentiment_source = 0.5, "neutral placeholder (no recent news)"
    try:
        from backend.app.services.sentiment_service import ticker_sentiment

        aggregate = ticker_sentiment(db, ticker)
        if aggregate.get("available"):
            sentiment_value = float(aggregate["mean_score_0_1"])
            sentiment_source = (
                f"FinBERT mean of {aggregate['events']} news events "
                f"(last {aggregate['window_days']} days)"
            )
    except Exception:
        pass
    features["Market Sentiment (0-1)"] = sentiment_value
    features["Type (Tech/Manufacturing/Semiconductor)"] = _type_from_sector(
        company.sector, company.industry
    )
    features["Size_Trailing (leakage-fixed)"] = _size_trailing(db, company.id)

    from_db = sum(1 for c in FEATURE_COLUMNS if features[c] is not None) - 1
    return {
        "ok": True,
        "ticker": ticker,
        "company_name": company.name,
        "based_on_quarter": fiscal_period,
        "features": features,
        "inputs_from_database": from_db,
        "inputs_filled_in": len(FEATURE_COLUMNS) - from_db - 1,
        "inputs_total": len(FEATURE_COLUMNS),
        "sentiment_source": sentiment_source,
    }


def predict_next_quarter_profit_growth(db, ticker: str) -> Dict[str, Any]:
    """Predict next-quarter Net Income growth for one ticker.

    Returns {"available": True, ...} with the prediction, or
    {"available": False, "reason": ...} when the model cannot run or the
    live inputs are severely out-of-distribution (prediction suppressed
    rather than presented as reliable). Never raises.
    """
    ticker = (ticker or "").upper().strip()
    try:
        built = build_feature_row(db, ticker)
        if not built["ok"]:
            return {"available": False, "reason": built["reason"]}
        features = built["features"]
        report = ood_report(features)

        base = {
            "ticker": ticker,
            "based_on_quarter": built["based_on_quarter"],
            "predicts_quarter": _next_quarter(built["based_on_quarter"]),
            "ood_report": report,
            "reliability": report["reliability"],
            "inputs_out_of_training_range": [
                f"{h['feature']} {h['value']} (training range {h['training_min']}–{h['training_max']})"
                for h in report["hard_out_of_range"]
            ],
            "inputs_from_database": built["inputs_from_database"],
            "inputs_filled_in": built["inputs_filled_in"],
            "inputs_total": built["inputs_total"],
            "missing_inputs": report["missing_inputs"],
            "sentiment_note": f"Market Sentiment input: {built.get('sentiment_source', 'neutral 0.5')}.",
            "model": dict(MODEL_INFO),
            "historical_performance": _historical_performance(),
        }

        if report["severe"]:
            return {
                **base,
                "available": False,
                "suppressed": True,
                "confidence": "unreliable",
                "reason": (
                    "Prediction suppressed: live inputs are out of the training "
                    "distribution (" + "; ".join(report["severe_reasons"]) + "). "
                    "Use the deterministic scenarios until inputs return to range "
                    "or the model is retrained on recent data."
                ),
            }

        model = _load_model()
        if model is None:
            return {**base, "available": False, "reason": _MODEL_ERROR or "model unavailable"}

        try:
            import pandas as pd

            row = pd.DataFrame([features], columns=FEATURE_COLUMNS)
            prediction = float(model.predict(row)[0])
        except Exception as exc:
            logger.warning("[ML] Prediction failed for %s: %s", ticker, exc)
            return {**base, "available": False, "reason": f"prediction failed: {exc}"}

        intervals = _prediction_intervals(prediction)
        return {
            **base,
            "available": True,
            "suppressed": False,
            "predicted_net_income_growth_pct": round(prediction * 100.0, 2),
            "direction": "up" if prediction > 0 else "down",
            "error_bar_pct_points": round(MODEL_INFO["test_average_error"] * 100.0, 1),
            "prediction_intervals": intervals,
            "confidence": "low",
        }
    except Exception as exc:
        logger.exception("[ML] Unexpected error for %s: %s", ticker, exc)
        return {"available": False, "reason": f"unexpected error: {exc}"}



# Phase 2 (2026-12-14): prediction intervals + historical performance.
# Offsets/coverage come from ml/phase2_forecasting.py walk-forward residuals
# and live in forecast_intervals.json next to this module. Missing file ->
# intervals reported unavailable, never invented.
_INTERVALS_CACHE = None


def _load_interval_config():
    global _INTERVALS_CACHE
    if _INTERVALS_CACHE is None:
        import json
        from pathlib import Path

        path = Path(__file__).with_name("forecast_intervals.json")
        try:
            _INTERVALS_CACHE = json.loads(path.read_text())
        except Exception:
            _INTERVALS_CACHE = {}
    return _INTERVALS_CACHE


def _prediction_intervals(prediction: float):
    config = _load_interval_config()
    intervals = {}
    for level in ("80", "95"):
        entry = config.get("intervals", {}).get(level)
        if entry:
            intervals[level] = {
                "lower_pct": round((prediction + entry["lower_offset"]) * 100.0, 1),
                "upper_pct": round((prediction + entry["upper_offset"]) * 100.0, 1),
                "empirical_coverage": entry.get("empirical_coverage"),
                "note": (
                    "Range from past forecast errors (walk-forward). "
                    "Wide because quarterly profit growth is volatile."
                ),
            }
    return intervals or None


def _historical_performance():
    config = _load_interval_config()
    return config.get("historical_performance")


def explain_ml_forecast(db, ticker: str, top_n: int = 10) -> Dict[str, Any]:
    """SHAP explanation of the actual production RandomForest pipeline.

    Transforms the live feature row through the pipeline preprocessor, runs
    TreeExplainer on the RandomForest, and groups one-hot categorical
    contributions back to their original features. Returns unavailable
    honestly when the model file is missing or inputs are severely OOD.
    """
    ticker = (ticker or "").upper().strip()
    try:
        built = build_feature_row(db, ticker)
        if not built["ok"]:
            return {"available": False, "reason": built["reason"]}
        features = built["features"]
        report = ood_report(features)
        if report["severe"]:
            return {
                "available": False,
                "suppressed": True,
                "reliability": report["reliability"],
                "ood_report": report,
                "reason": (
                    "No SHAP explanation: the production prediction itself is "
                    "suppressed as out-of-distribution ("
                    + "; ".join(report["severe_reasons"]) + ")."
                ),
            }

        model = _load_model()
        if model is None:
            return {"available": False, "reason": _MODEL_ERROR or "model unavailable"}

        import numpy as np
        import pandas as pd
        import shap

        row = pd.DataFrame([features], columns=FEATURE_COLUMNS)
        prediction = float(model.predict(row)[0])

        steps = getattr(model, "named_steps", None)
        if not steps or len(steps) < 2:
            return {"available": False, "reason": "production model is not a preprocessing+estimator pipeline"}
        preprocessor = list(steps.values())[0]
        estimator = list(steps.values())[-1]

        transformed = preprocessor.transform(row)
        if hasattr(transformed, "toarray"):
            transformed = transformed.toarray()
        transformed = np.asarray(transformed, dtype=float)

        try:
            transformed_names = list(preprocessor.get_feature_names_out())
        except Exception:
            transformed_names = [f"feature_{i}" for i in range(transformed.shape[1])]

        explainer = shap.TreeExplainer(estimator)
        shap_values = explainer.shap_values(transformed)
        if isinstance(shap_values, list):
            shap_values = shap_values[0]
        shap_values = np.asarray(shap_values, dtype=float)
        if shap_values.ndim == 3:
            shap_values = shap_values[:, :, 0]
        values = shap_values[0]
        expected = explainer.expected_value
        if isinstance(expected, (list, np.ndarray)):
            expected = float(np.asarray(expected).ravel()[0])
        else:
            expected = float(expected)

        # Group transformed columns back to original features.
        grouped: Dict[str, float] = {}
        for name, value in zip(transformed_names, values):
            original = name
            for candidate in FEATURE_COLUMNS:
                if name == candidate or name.endswith("__" + candidate) or name.startswith(candidate + "_"):
                    original = candidate
                    break
            else:
                # One-hot names look like "categorical__Type (...)_Tech".
                for candidate in CATEGORICAL_FEATURES:
                    if candidate in name:
                        original = candidate
                        break
                else:
                    original = name.split("__")[-1]
            grouped[original] = grouped.get(original, 0.0) + float(value)

        contributions = [
            {
                "feature": feature,
                "value": features.get(feature),
                "shap_value": round(contribution, 6),
                "shap_pct_points": round(contribution * 100.0, 2),
                "direction": "increases" if contribution > 0 else "decreases",
            }
            for feature, contribution in sorted(
                grouped.items(), key=lambda item: abs(item[1]), reverse=True
            )
        ]
        return {
            "available": True,
            "ticker": ticker,
            "based_on_quarter": built["based_on_quarter"],
            "predicts_quarter": _next_quarter(built["based_on_quarter"]),
            "model_explained": "Production RandomForest pipeline (finance_best_model.pkl)",
            "predicted_net_income_growth_pct": round(prediction * 100.0, 2),
            "base_value_pct": round(expected * 100.0, 2),
            "contributions": contributions,
            "top_contributors": contributions[:top_n],
            "ood_report": report,
            "reliability": report["reliability"],
            "note": (
                "SHAP values are in net-income-growth units; base value plus "
                "all contributions equals the prediction."
            ),
        }
    except Exception as exc:
        logger.exception("[ML] SHAP explanation failed for %s: %s", ticker, exc)
        return {"available": False, "reason": f"SHAP explanation failed: {exc}"}
