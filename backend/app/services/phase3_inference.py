"""Isolated inference for Phase 3 candidate model artifacts.

These artifacts do not replace the existing production forecast path until a
separate production-promotion decision is approved.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ARTIFACT_DIR = ROOT / "backend" / "models" / "phase3"
ALLOWED_TARGETS = {
    "net_income", "profit_growth", "revenue", "gross_profit",
    "operating_income", "revenue_growth", "profit_up",
}
_cache: dict[str, dict[str, Any]] = {}


def artifact_dir() -> Path:
    return Path(os.getenv("FININTEL_PHASE3_MODEL_DIR", DEFAULT_ARTIFACT_DIR))


def _metadata() -> dict:
    path = artifact_dir() / "metadata.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text())


def _load(target: str) -> dict[str, Any] | None:
    if target not in ALLOWED_TARGETS:
        return None
    if target in _cache:
        return _cache[target]
    metadata = _metadata().get(target)
    if not metadata:
        return None
    path = (artifact_dir() / metadata["artifact"]).resolve()
    root_resolved = artifact_dir().resolve()
    if root_resolved != path and root_resolved not in path.parents:
        return {"error": "invalid_artifact_path"}
    if not path.exists():
        return None
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != metadata.get("sha256"):
        return {"error": "artifact_checksum_mismatch"}
    try:
        import joblib
    except ImportError:
        return {"error": "joblib_not_installed"}
    # Candidate pipelines pickle custom transformers from ml/preprocessing.py.
    ml_dir = str(ROOT / "ml")
    if ml_dir not in sys.path:
        sys.path.insert(0, ml_dir)
    payload = joblib.load(path)
    payload["metadata"] = metadata
    _cache[target] = payload
    return payload


def phase3_model_status() -> dict:
    metadata = _metadata()
    return {
        "status": "available" if metadata else "unavailable",
        "production_replacement": False,
        "models": {
            target: {
                "model": values.get("model"),
                "dataset_version": values.get("dataset_version"),
                "training_target_max": values.get("training_target_max"),
                "calibration": values.get("calibration"),
            }
            for target, values in metadata.items()
        },
    }


def predict_phase3(target: str, features: dict[str, Any]) -> dict:
    if target not in ALLOWED_TARGETS:
        return {"status": "invalid_target", "allowed_targets": sorted(ALLOWED_TARGETS)}
    payload = _load(target)
    if payload is None:
        return {"status": "unavailable", "target": target,
                "reason": "Phase 3 artifact or metadata is missing"}
    if payload.get("error"):
        return {"status": "unavailable", "target": target, "reason": payload["error"]}
    required = payload["features"]
    missing = [name for name in required if name not in features]
    frame = pd.DataFrame([{name: features.get(name) for name in required}])
    pipeline = payload["pipeline"]
    limitations = [
        "Candidate artifact; not yet promoted to production",
        "Restated training values may not be point-in-time",
        "No prediction interval is attached to this Phase 3 endpoint yet",
    ]
    if payload["kind"] == "classification":
        raw_probability = float(pipeline.predict_proba(frame)[0, 1])
        calibrator = payload.get("calibrator")
        if calibrator is not None:
            # Serve the Platt-calibrated probability the reported Brier/F1
            # were computed with; keep the raw value visible alongside.
            probability = float(calibrator.predict_proba([[raw_probability]])[0, 1])
            result = {"probability": probability,
                      "probability_raw": raw_probability,
                      "calibrated": True,
                      "calibration": payload.get("calibration")}
        else:
            # Pre-fix artifact: say so instead of presenting the raw
            # probability as if it were the calibrated one.
            result = {"probability": raw_probability,
                      "probability_raw": raw_probability,
                      "calibrated": False,
                      "calibration": None}
            limitations.append(
                "Artifact predates calibrator persistence; probability is "
                "uncalibrated and does not match reported calibrated metrics")
    else:
        raw = float(pipeline.predict(frame)[0])
        if payload["kind"] == "level":
            cap = payload["metadata"].get("cap")
            if cap:
                lower = math.copysign(math.log1p(abs(cap[0])), cap[0])
                upper = math.copysign(math.log1p(abs(cap[1])), cap[1])
                raw = min(max(raw, lower), upper)
            prediction = math.copysign(math.expm1(abs(raw)), raw)
        else:
            prediction = raw
        result = {"prediction": prediction}
    return {
        "status": "ok", "target": target, **result,
        "model": payload["metadata"].get("model"),
        "dataset_version": payload["metadata"].get("dataset_version"),
        "training_target_max": payload["metadata"].get("training_target_max"),
        "missing_features_imputed": missing,
        "production_replacement": False,
        "limitations": limitations,
    }
