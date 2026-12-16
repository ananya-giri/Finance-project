"""Phase 3 profit-up serving must apply the persisted Platt calibrator."""
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

import joblib
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from backend.app.services import phase3_inference


def _make_artifact(directory: Path, with_calibrator: bool):
    rng = np.random.RandomState(0)
    x = rng.randn(200, 1)
    y = (rng.rand(200) < 1 / (1 + np.exp(-x[:, 0]))).astype(int)
    pipeline = Pipeline([("scaler", StandardScaler()),
                         ("model", LogisticRegression(max_iter=1000))])
    pipeline.fit(x, y)
    payload = {"pipeline": pipeline, "target": "profit_up",
               "kind": "classification", "features": ["eng_net_margin"]}
    if with_calibrator:
        raw = pipeline.predict_proba(x)[:, 1]
        calibrator = LogisticRegression(max_iter=1000)
        calibrator.fit(raw.reshape(-1, 1), y)
        payload["calibrator"] = calibrator
        payload["calibration"] = {"method": "Platt", "calibrator_persisted": True}
    path = directory / "profit_up.joblib"
    joblib.dump(payload, path)
    metadata = {"profit_up": {
        "model": "LogisticRegression", "artifact": "profit_up.joblib",
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "dataset_version": "test", "training_target_max": "2024-Q4",
    }}
    (directory / "metadata.json").write_text(json.dumps(metadata))
    return payload


class Phase3InferenceCalibrationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_env = os.environ.get("FININTEL_PHASE3_MODEL_DIR")
        os.environ["FININTEL_PHASE3_MODEL_DIR"] = self._tmp.name
        phase3_inference._cache.clear()

    def tearDown(self):
        phase3_inference._cache.clear()
        if self._old_env is None:
            os.environ.pop("FININTEL_PHASE3_MODEL_DIR", None)
        else:
            os.environ["FININTEL_PHASE3_MODEL_DIR"] = self._old_env
        self._tmp.cleanup()

    def test_calibrator_applied_when_persisted(self):
        payload = _make_artifact(Path(self._tmp.name), with_calibrator=True)
        result = phase3_inference.predict_phase3(
            "profit_up", {"eng_net_margin": 1.5})
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["calibrated"])
        expected_raw = float(payload["pipeline"].predict_proba([[1.5]])[:, 1][0])
        expected = float(payload["calibrator"].predict_proba([[expected_raw]])[:, 1][0])
        self.assertAlmostEqual(result["probability_raw"], expected_raw)
        self.assertAlmostEqual(result["probability"], expected)

    def test_legacy_artifact_without_calibrator_is_flagged_uncalibrated(self):
        _make_artifact(Path(self._tmp.name), with_calibrator=False)
        result = phase3_inference.predict_phase3(
            "profit_up", {"eng_net_margin": 1.5})
        self.assertEqual(result["status"], "ok")
        self.assertFalse(result["calibrated"])
        self.assertEqual(result["probability"], result["probability_raw"])
        self.assertTrue(any("uncalibrated" in note
                            for note in result["limitations"]))


if __name__ == "__main__":
    unittest.main()
