"""Validation and benchmark script for Ritwapriya's Multi-Agent Architecture
and Decision Engine requirements.

Runs controlled validation scenarios (conflicting signals, missing agents,
stale data, API failures, and evidence-weighted vs equal-weight aggregation)
and prints full per-agent quality/completeness/freshness/telemetry results.

Run:
    python backend/verify_evidence_decision_engine.py
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.services.decision_engine import benchmark_aggregation_methods
from backend.app.services.evidence_agents import EvidenceSupervisor, agent_output
from backend.tests.test_multi_agent_decision_engine import (
    FakeFREDConfigurable,
    FakeGDELTConfigurable,
    FakeMarketConfigurable,
    FakeSECConfigurable,
    REF_NOW,
)


def main() -> None:
    print("=" * 72)
    print("  MULTI-AGENT ARCHITECTURE & DECISION ENGINE VALIDATION SUITE")
    print("=" * 72)

    # 1. Clean high-quality run with mocked ML predictions
    sup_clean = EvidenceSupervisor(
        sec=FakeSECConfigurable(),
        fred=FakeFREDConfigurable(method="FRED API"),
        gdelt=FakeGDELTConfigurable(status="ok", count=8),
        market=FakeMarketConfigurable(count=25),
        rag_search=lambda t, q: {
            "citations": [
                {"document_id": 1, "ticker": t, "similarity": 0.89, "verification_status": "VERIFIED", "date": "2026-11-15"},
                {"document_id": 2, "ticker": t, "similarity": 0.82, "verification_status": "VERIFIED", "date": "2026-11-10"},
            ]
        },
        reference_time=REF_NOW,
    )
    with patch(
        "backend.app.services.evidence_agents.predict_phase3",
        side_effect=lambda tgt, _f: {"status": "ok", "probability": 0.78} if tgt == "profit_up" else {"status": "ok", "prediction": 0.14},
    ):
        clean_run = sup_clean.run("AAPL")

    print("\n[1] Clean Fresh Multi-Agent Run (AAPL):")
    print(f"  Stance: {clean_run['recommendation']['results']['stance']} | Status: {clean_run['status']}")
    print(f"  Telemetry: {clean_run['telemetry']}")
    assert clean_run["validation_errors"] == {}
    assert clean_run["recommendation"]["results"]["stance"] == "SCALE_AND_REINVEST"

    # 2. Equal-weight vs Evidence-weighted benchmark
    scenarios = [
        {
            "name": "stale_outlier_vs_fresh_consensus",
            "expected_signal": 0.65,
            "reference_time": REF_NOW,
            "outputs": [
                agent_output("financial_health", "AAPL", "ok", signal=0.70, evidence_quality=0.92, completeness=1.0, uncertainty=0.15, freshness="2026-12-01"),
                agent_output("ml_forecasting", "AAPL", "ok", signal=0.60, evidence_quality=0.72, completeness=0.90, uncertainty=0.32, freshness="2026-12-01"),
                agent_output("news_event", "AAPL", "incomplete", signal=-0.90, evidence_quality=0.20, completeness=0.25, uncertainty=0.88, freshness="2025-01-01"),
            ],
        },
        {
            "name": "noisy_high_uncertainty_ml_vs_fundamentals",
            "expected_signal": -0.55,
            "reference_time": REF_NOW,
            "outputs": [
                agent_output("financial_health", "XYZ", "ok", signal=-0.65, evidence_quality=0.94, completeness=1.0, uncertainty=0.15, freshness="2026-12-01"),
                agent_output("document_rag", "XYZ", "ok", signal=-0.50, evidence_quality=0.85, completeness=0.90, uncertainty=0.20, freshness="2026-12-01"),
                agent_output("ml_forecasting", "XYZ", "incomplete", signal=0.75, evidence_quality=0.30, completeness=0.40, uncertainty=0.85, freshness="2025-06-01"),
            ],
        },
        {
            "name": "stale_macro_vs_fresh_sec",
            "expected_signal": 0.50,
            "reference_time": REF_NOW,
            "outputs": [
                agent_output("financial_health", "MSFT", "ok", signal=0.55, evidence_quality=0.90, completeness=1.0, uncertainty=0.15, freshness="2026-12-05"),
                agent_output("document_rag", "MSFT", "ok", signal=0.45, evidence_quality=0.84, completeness=0.85, uncertainty=0.25, freshness="2026-12-01"),
                agent_output("market_data", "MSFT", "incomplete", signal=-0.80, evidence_quality=0.28, completeness=0.25, uncertainty=0.75, freshness="2024-06-01"),
            ],
        },
    ]
    bench = benchmark_aggregation_methods(scenarios)
    print("\n[2] Evidence-Weighted vs Equal-Weight Benchmark:")
    print(f"  Evidence-Weighted -> MAE: {bench['evidence_weighted']['mae']}, RMSE: {bench['evidence_weighted']['rmse']}, DirAcc: {bench['evidence_weighted']['directional_accuracy']}")
    print(f"  Equal-Weight      -> MAE: {bench['equal_weight']['mae']}, RMSE: {bench['equal_weight']['rmse']}, DirAcc: {bench['equal_weight']['directional_accuracy']}")
    assert bench["evidence_weighted"]["mae"] < bench["equal_weight"]["mae"]

    # 3. Conflicting signals -> INSUFFICIENT_EVIDENCE
    with patch(
        "backend.app.services.evidence_agents.predict_phase3",
        side_effect=lambda tgt, _f: {"status": "ok", "probability": 0.10} if tgt == "profit_up" else {"status": "ok", "prediction": -0.35},
    ):
        conflict_run = sup_clean.run("AAPL")
    print("\n[3] Conflicting Signals Scenario:")
    print(f"  Stance: {conflict_run['recommendation']['results']['stance']} | Reasons: {conflict_run['recommendation']['results']['abstention_reasons']}")
    assert conflict_run["recommendation"]["results"]["stance"] == "INSUFFICIENT_EVIDENCE"

    # 4. Stale data -> INSUFFICIENT_EVIDENCE
    sup_stale = EvidenceSupervisor(
        sec=FakeSECConfigurable(filed_date="2024-01-15"),
        fred=FakeFREDConfigurable(obs_date="2024-01-01"),
        gdelt=FakeGDELTConfigurable(status="ok", pub_date="20240101T000000Z"),
        market=FakeMarketConfigurable(price_date="2024-01-02"),
        rag_search=lambda t, q: {"citations": []},
        reference_time=REF_NOW,
    )
    with patch("backend.app.services.evidence_agents.predict_phase3", return_value={"status": "ok", "probability": 0.72, "prediction": 0.1}):
        stale_run = sup_stale.run("AAPL")
    print("\n[4] Stale Data Scenario:")
    print(f"  Stance: {stale_run['recommendation']['results']['stance']} | Gates: {stale_run['recommendation']['results']['abstention_gates']}")
    assert stale_run["recommendation"]["results"]["stance"] == "INSUFFICIENT_EVIDENCE"

    # 5. API failures & missing agents -> INSUFFICIENT_EVIDENCE
    sup_fail = EvidenceSupervisor(
        sec=FakeSECConfigurable(fail=True),
        fred=FakeFREDConfigurable(fail_all=True),
        gdelt=FakeGDELTConfigurable(fail=True),
        market=FakeMarketConfigurable(fail=True),
        rag_search=None,
        reference_time=REF_NOW,
    )
    fail_run = sup_fail.run("AAPL")
    print("\n[5] API Failure & Missing Agents Scenario:")
    print(f"  Stance: {fail_run['recommendation']['results']['stance']} | Status: {fail_run['status']} | SchemaValid: {fail_run['telemetry']['schema_validity']['all_valid']}")
    assert fail_run["recommendation"]["results"]["stance"] == "INSUFFICIENT_EVIDENCE"
    assert fail_run["telemetry"]["schema_validity"]["all_valid"]

    print("\nALL VALIDATION SCENARIOS PASSED SUCCESSFULLY.")


if __name__ == "__main__":
    main()
