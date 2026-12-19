"""Phase 2 forecast models: revenue growth, profit trend, distress risk.

Walk-forward evidence (ml/phase2_forecasting.py, 2026-12-14):
- Revenue growth HistGB: MAE 0.314, R2 0.191, direction 57.8%.
  Zero-growth guessing has lower MAE (0.275) — disclosed in responses.
- Profit trend classifier: AUC 0.689, accuracy 62.7%.
- Distress (next-quarter net income < 0): AUC 0.932, accuracy 85.8%.
EPS growth was evaluated and rejected (persistence best, direction ~47%).

Model artifacts live in backend/models/phase2_*.pkl (gitignored).
Missing artifact -> available: False, never a fabricated number.
Severe OOD inputs suppress predictions, same rule as the profit model.
"""

import logging
import pickle
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

_MODELS_DIR = Path(__file__).resolve().parents[2] / "models"
_CACHE: Dict[str, Any] = {}

MODEL_INFO = {
    "revenue_growth": {
        "description": "Next-quarter revenue growth (HistGradientBoosting, engineered features)",
        "walk_forward": "MAE 0.314, R2 0.191, direction 57.8% (3 folds, 2022-2025)",
        "baseline_note": "Guessing zero growth has lower MAE (0.275); this model adds direction/R2 signal, not MAE accuracy.",
    },
    "profit_up": {
        "description": "Probability next-quarter net income rises (HistGradientBoosting classifier)",
        "walk_forward": "AUC 0.689, accuracy 62.7% (3 folds, 2022-2025)",
        "baseline_note": "Base rate ~51%; treat as a lean, not a call.",
    },
    "distress": {
        "description": "Probability next-quarter net income is negative (loss/distress risk)",
        "walk_forward": "AUC 0.932, accuracy 85.8% (3 folds, 2022-2025)",
        "baseline_note": "Strongest Phase 2 model; still a probability, not a verdict.",
    },
}


def _load(name: str):
    import hashlib
    import json

    if name not in _CACHE:
        path = (_MODELS_DIR / f"phase2_{name}.pkl").resolve()
        if _MODELS_DIR.resolve() not in path.parents:
            logger.warning("[Phase2] invalid model path for %s", name)
            _CACHE[name] = None
            return None
        try:
            checksums_path = _MODELS_DIR / "model_checksums.json"
            if checksums_path.exists():
                data = json.loads(checksums_path.read_text(encoding="utf-8"))
                expected = data.get(path.name)
                if isinstance(expected, str) and expected.strip():
                    actual = hashlib.sha256(path.read_bytes()).hexdigest().lower()
                    if actual != expected.strip().lower():
                        logger.error("[Phase2] checksum mismatch for %s", path.name)
                        _CACHE[name] = None
                        return None
            with open(path, "rb") as fh:
                _CACHE[name] = pickle.load(fh)
        except Exception as exc:
            logger.warning("[Phase2] model %s unavailable: %s", name, exc)
            _CACHE[name] = None
    return _CACHE[name]


def _div(a, b):
    if a is None or b in (None, 0):
        return None
    return a / b


def _growth(series, lag=1):
    if len(series) <= lag:
        return None
    current, previous = series[-1], series[-1 - lag]
    ratio = _div(current, previous)
    return None if ratio is None else ratio - 1


def build_phase2_feature_row(db, ticker: str) -> Dict[str, Any]:
    """Base 31 features + engineered features from quarterly metric history."""
    from backend.app.models.company import Company
    from backend.app.models.structured_metrics import StructuredMetric
    from backend.app.services.ml_forecast import build_feature_row

    built = build_feature_row(db, ticker)
    if not built["ok"]:
        return built
    features = dict(built["features"])

    company = db.query(Company).filter(Company.ticker == ticker.upper()).first()
    history = (
        db.query(StructuredMetric)
        .filter(
            StructuredMetric.company_id == company.id,
            StructuredMetric.period_type == "QUARTERLY",
        )
        .order_by(StructuredMetric.period_end_date.asc())
        .all()
    )
    rev = [m.revenue for m in history]
    ni = [m.net_profit for m in history]
    eps = [m.eps for m in history]
    fcf = [m.free_cash_flow for m in history]
    latest = history[-1] if history else None

    def clip(value):
        return None if value is None else max(-10.0, min(10.0, value))

    net_margin = _div(ni[-1], rev[-1]) if history else None
    margins = [
        _div(n, r) for n, r in zip(ni, rev) if n is not None and r not in (None, 0)
    ]
    margin_std = None
    if len(margins) >= 2:
        import statistics

        margin_std = statistics.pstdev(margins[-4:])
    rev_growths = [
        g for g in (_growth(rev[: i + 1]) for i in range(len(rev))) if g is not None
    ]
    features.update({
        "eng_rev_growth_qoq": clip(_growth(rev)),
        "eng_rev_growth_yoy": clip(_growth(rev, 4)),
        "eng_ni_growth_qoq": clip(_growth(ni)),
        "eng_net_margin": clip(net_margin),
        "eng_op_margin": clip(latest.operating_margin if latest else None),
        "eng_gross_margin": clip(latest.gross_margin if latest else None),
        "eng_roe": clip(latest.roe if latest else None),
        "eng_roa": clip(latest.roa if latest else None),
        "eng_debt_to_equity": clip(latest.debt_to_equity if latest else None),
        "eng_current_ratio": clip(latest.current_ratio if latest else None),
        "eng_quick_ratio": None,  # inventory split not in metrics table; imputed
        "eng_eps": clip(eps[-1] if eps else None),
        "eng_eps_growth_qoq": clip(_growth(eps)),
        "eng_fcf": fcf[-1] if fcf else None,
        "eng_fcf_growth_qoq": clip(_growth(fcf)),
        "eng_ocf_margin": clip(
            _div(latest.operating_cash_flow, latest.revenue) if latest else None
        ),
        "eng_rev_growth_roll4_mean": clip(
            sum(rev_growths[-4:]) / len(rev_growths[-4:]) if rev_growths else None
        ),
        "eng_net_margin_roll4_std": clip(margin_std),
        "eng_rev_vs_roll4_mean": clip(
            _div(rev[-1], sum(rev[-4:]) / len(rev[-4:]))
            if rev and all(v is not None for v in rev[-4:])
            else None
        ),
    })
    return {"ok": True, "features": features, "based_on_quarter": built["based_on_quarter"]}


def phase2_forecast(db, ticker: str, name: str) -> Dict[str, Any]:
    """Run one Phase 2 model with OOD suppression. Never raises."""
    from backend.app.services.ml_forecast import ood_report

    ticker = (ticker or "").upper().strip()
    info = MODEL_INFO.get(name)
    if info is None:
        return {"available": False, "reason": f"unknown phase2 model {name}"}
    try:
        built = build_phase2_feature_row(db, ticker)
        if not built["ok"]:
            return {"available": False, "reason": built["reason"], "model": info}
        report = ood_report(built["features"])
        base = {
            "ticker": ticker,
            "based_on_quarter": built["based_on_quarter"],
            "reliability": report["reliability"],
            "model": info,
        }
        if report["severe"]:
            return {
                **base,
                "available": False,
                "suppressed": True,
                "reason": (
                    "Prediction suppressed: live inputs are out of the training "
                    "distribution (" + "; ".join(report["severe_reasons"]) + ")."
                ),
            }
        artifact = _load(name)
        if artifact is None:
            return {
                **base,
                "available": False,
                "reason": (
                    f"Model artifact phase2_{name}.pkl not present on this machine. "
                    "Train it with ml/train_phase2_models.py."
                ),
            }
        import pandas as pd

        columns = artifact["numeric"] + artifact["categorical"]
        row = pd.DataFrame(
            [{c: built["features"].get(c) for c in columns}], columns=columns
        )
        pipe = artifact["pipeline"]
        if name == "revenue_growth":
            prediction = float(pipe.predict(row)[0])
            return {
                **base,
                "available": True,
                "suppressed": False,
                "predicted_revenue_growth_pct": round(prediction * 100.0, 2),
                "direction": "up" if prediction > 0 else "down",
            }
        probability = float(pipe.predict_proba(row)[0][1])
        key = "profit_up_probability" if name == "profit_up" else "distress_probability"
        return {
            **base,
            "available": True,
            "suppressed": False,
            key: round(probability, 4),
        }
    except Exception as exc:
        logger.exception("[Phase2] %s forecast failed for %s", name, ticker)
        return {"available": False, "reason": f"unexpected error: {exc}", "model": info}


def explain_phase2(db, ticker: str, name: str, top_n: int = 10) -> Dict[str, Any]:
    """Phase 7: SHAP explanation of a Phase 2 model pipeline.

    Same honesty rules as the forecast: severe OOD or missing artifact
    returns unavailable with reason. Contributions are grouped back to
    original features; base + contributions reconstruct the model output
    (log-odds for classifiers), and the reconstruction gap is reported.
    """
    from backend.app.services.ml_forecast import ood_report

    ticker = (ticker or "").upper().strip()
    info = MODEL_INFO.get(name)
    if info is None:
        return {"available": False, "reason": f"unknown phase2 model {name}"}
    try:
        built = build_phase2_feature_row(db, ticker)
        if not built["ok"]:
            return {"available": False, "reason": built["reason"], "model": info}
        report = ood_report(built["features"])
        if report["severe"]:
            return {
                "available": False,
                "suppressed": True,
                "reason": (
                    "Explanation suppressed: live inputs are out of the training "
                    "distribution (" + "; ".join(report["severe_reasons"]) + ")."
                ),
                "model": info,
            }
        artifact = _load(name)
        if artifact is None:
            return {"available": False, "reason": f"Model artifact phase2_{name}.pkl not present.", "model": info}

        import numpy as np
        import pandas as pd
        import shap

        columns = artifact["numeric"] + artifact["categorical"]
        row = pd.DataFrame(
            [{c: built["features"].get(c) for c in columns}], columns=columns
        )
        pipe = artifact["pipeline"]
        preprocessor = pipe.steps[0][1]
        estimator = pipe.steps[-1][1]
        transformed = preprocessor.transform(row)
        if hasattr(transformed, "toarray"):
            transformed = transformed.toarray()
        feature_names = list(preprocessor.get_feature_names_out())
        explainer = shap.TreeExplainer(estimator)
        shap_values = explainer.shap_values(transformed)
        if isinstance(shap_values, list):  # classifier: positive class
            values = np.asarray(shap_values[-1])[0]
            base_value = float(np.atleast_1d(explainer.expected_value)[-1])
        else:
            values = np.asarray(shap_values)
            if values.ndim == 3:
                values = values[0, :, -1]
                base_value = float(np.atleast_1d(explainer.expected_value)[-1])
            else:
                values = values[0]
                base_value = float(np.atleast_1d(explainer.expected_value)[0])

        grouped: Dict[str, float] = {}
        for feature_name, value in zip(feature_names, values):
            original = feature_name.split("__", 1)[-1]
            for categorical in artifact["categorical"]:
                if original.startswith(categorical):
                    original = categorical
                    break
            grouped[original] = grouped.get(original, 0.0) + float(value)
        contributions = sorted(
            grouped.items(), key=lambda kv: abs(kv[1]), reverse=True
        )[:top_n]
        reconstructed = base_value + sum(grouped.values())
        if name == "revenue_growth":
            model_output = float(pipe.predict(row)[0])
            output_label = "predicted revenue growth (fraction)"
        else:
            model_output = float(estimator.decision_function(transformed)[0]) \
                if hasattr(estimator, "decision_function") else reconstructed
            output_label = "log-odds of positive class"
        return {
            "available": True,
            "ticker": ticker,
            "model_name": name,
            "model": info,
            "based_on_quarter": built["based_on_quarter"],
            "base_value": round(base_value, 6),
            "model_output": round(model_output, 6),
            "output_label": output_label,
            "reconstruction_gap": round(abs(reconstructed - model_output), 6),
            "top_contributions": [
                {"feature": feature, "shap_value": round(value, 6),
                 "input_value": built["features"].get(feature)}
                for feature, value in contributions
            ],
            "note": "SHAP values explain this model's output for this input; they are not causal effects.",
        }
    except Exception as exc:
        logger.exception("[Phase2] SHAP failed for %s/%s", name, ticker)
        return {"available": False, "reason": f"unexpected error: {exc}", "model": info}
