"""
Comprehensive Verification Suite: FR-028 to FR-044
Verifies all functional requirements across:
  - 2.6 Predictive Analytics (FR-028, FR-029, FR-030, FR-031, FR-032, FR-033)
  - 2.7 Scenario Analysis (FR-034, FR-035, FR-036)
  - 2.8 Recommendation Generation (FR-037, FR-038, FR-039, FR-040)
  - 2.9 Explainable AI & SHAP (FR-041, FR-042, FR-043, FR-044)
"""

import datetime
import shutil
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.database import Base, get_db
from backend.app.services.prediction_engine import PredictionEngine
from backend.app.services.scenario_analysis import ScenarioAnalysisEngine
from backend.app.services.recommendation_service import RecommendationService
from backend.app.services.explainability_engine import ExplainabilityEngine


@contextmanager
def isolated_test_context():
    """Temp copy of the production DB — this verifier never writes to data/fintech.db.
    (The old version called init_db() + SessionLocal() on production, which is
    how the tracked DB accumulated its prediction/scenario runs.)"""
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_db_path = Path(temp_dir) / "temp_fintech.db"
        prod_db = PROJECT_ROOT / "data" / "fintech.db"
        if prod_db.exists():
            shutil.copy2(prod_db, temp_db_path)
        test_engine = create_engine(
            f"sqlite:///{temp_db_path}", connect_args={"check_same_thread": False}
        )
        Base.metadata.create_all(bind=test_engine)
        TestSession = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
        test_db = TestSession()
        from backend.app.models.company import Company
        from backend.app.models.structured_metrics import StructuredMetric
        from backend.app.models.unstructured_doc import UnstructuredDocument

        if not test_db.query(Company).filter(Company.ticker == "AAPL").first():
            comp = Company(
                ticker="AAPL",
                name="Apple Inc.",
                sector="Technology",
                industry="Consumer Electronics",
                country="United States",
                years_of_data_available=5,
                has_five_year_history=True,
                latest_fiscal_year=2025,
                latest_fiscal_period="2025-FY",
            )
            test_db.add(comp)
            test_db.flush()
            for yr in range(2020, 2026):
                test_db.add(
                    StructuredMetric(
                        company_id=comp.id,
                        ticker="AAPL",
                        period_type="ANNUAL",
                        fiscal_period=f"{yr}-FY",
                        period_end_date=datetime.date(yr, 9, 30),
                        revenue=274e9 + (yr - 2020) * 24e9,
                        ebitda=77e9 + (yr - 2020) * 12e9,
                        ebit=66e9 + (yr - 2020) * 11e9,
                        net_profit=57e9 + (yr - 2020) * 9e9,
                        operating_margin=0.28 + (yr - 2020) * 0.005,
                        operating_cash_flow=80e9 + (yr - 2020) * 8e9,
                        free_cash_flow=73e9 + (yr - 2020) * 7e9,
                        debt_ratio=0.32,
                        eps=3.28 + (yr - 2020) * 0.65,
                        roe=0.35,
                        roa=0.18,
                    )
                )
            for q_idx, (yr, q, m, d) in enumerate([
                (2023, 1, 12, 31), (2023, 2, 3, 31), (2023, 3, 6, 30), (2023, 4, 9, 30),
                (2024, 1, 12, 31), (2024, 2, 3, 31), (2024, 3, 6, 30), (2024, 4, 9, 30),
                (2025, 1, 12, 31), (2025, 2, 3, 31), (2025, 3, 6, 30), (2025, 4, 9, 30),
            ]):
                q_yr = yr - 1 if m == 12 else yr
                test_db.add(
                    StructuredMetric(
                        company_id=comp.id,
                        ticker="AAPL",
                        period_type="QUARTERLY",
                        fiscal_period=f"{yr}-Q{q}",
                        period_end_date=datetime.date(q_yr, m, d),
                        revenue=85e9 + q_idx * 2e9,
                        ebitda=25e9 + q_idx * 0.6e9,
                        ebit=22e9 + q_idx * 0.5e9,
                        net_profit=19e9 + q_idx * 0.4e9,
                        operating_margin=0.28,
                        operating_cash_flow=24e9 + q_idx * 0.5e9,
                        free_cash_flow=21e9 + q_idx * 0.4e9,
                        debt_ratio=0.32,
                        eps=1.40 + q_idx * 0.04,
                        roe=0.35,
                        roa=0.18,
                    )
                )
            test_db.add(
                UnstructuredDocument(
                    company_id=comp.id,
                    ticker="AAPL",
                    doc_type="ANNUAL_REPORT",
                    title="Apple Inc. FY2025 Form 10-K",
                    fiscal_period="2025-FY",
                    file_name="aapl_2025_10k.txt",
                    file_path="/tmp/aapl_2025_10k.txt",
                    file_size_bytes=512,
                    mime_type="text/plain",
                    content_snippet="Apple Form 10-K FY2025: Strong services margin expansion and supply chain resilience.",
                    text_length=85,
                    metadata_json='{"verification_status": "VERIFIED", "content_hash": "a1b2c3d4e5f60718293a4b5c6d7e8f901234567890abcdef1234567890abcdef"}',
                )
            )
            test_db.commit()
        try:
            yield test_db
        finally:
            test_db.close()
            test_engine.dispose()


def run_tests():
    with isolated_test_context() as db:
        return _run_tests(db)


def _run_tests(db):
    from fastapi.testclient import TestClient
    from backend.app.main import app

    # Section 5's API checks run against the SAME temp DB.
    app.dependency_overrides[get_db] = lambda: db
    print("=" * 70)
    print("FININTEL PLATFORM AUDIT: FR-028 TO FR-044 VERIFICATION SUITE")
    print("=" * 70)

    client = TestClient(app)
    ticker = "AAPL"

    # -------------------------------------------------------------
    # 1. Section 2.6: Predictive Analytics (FR-028 to FR-033)
    # -------------------------------------------------------------
    print("\n[+] 1. AUDITING PREDICTIVE ANALYTICS (FR-028 to FR-033)...")

    # FR-029 & FR-030 & FR-031 & FR-032
    metrics_to_test = ["REVENUE", "EBITDA", "PROFIT", "CASH_FLOW", "DEMAND"]
    horizons_to_test = ["QUARTERLY", "ANNUAL", "THREE_YEAR", "FIVE_YEAR"]

    pred_res = PredictionEngine.run_prediction(db, ticker, "REVENUE", "ANNUAL")
    assert "best_model" in pred_res, "FR-032: Missing best_model selection"
    assert "best_mape" in pred_res, "FR-032: Missing best_mape comparison"
    assert len(pred_res["models"]) >= 4, f"FR-031: Expected at least 4 ML models, got {len(pred_res['models'])}"
    print(f"  [OK] FR-028/031/032: Evaluated models {[m['model'] for m in pred_res['models']]} -> Best: {pred_res['best_model']} (MAPE: {pred_res['best_mape']}%)")

    # Verify DEMAND forecast (FR-029) and QUARTERLY horizon (FR-030)
    demand_res = PredictionEngine.run_prediction(db, ticker, "DEMAND", "QUARTERLY")
    assert len(demand_res["forecasts"][demand_res["best_model"]]) == 4, "FR-030: Expected 4 quarters for QUARTERLY"
    print(f"  [OK] FR-029/030: DEMAND QUARTERLY forecast generated 4 forward periods: {[f['period'] for f in demand_res['forecasts'][demand_res['best_model']] ]}")

    # FR-033: Periodic Retraining
    retrain_res = PredictionEngine.retrain_models(db, ticker)
    assert len(retrain_res["models_retrained"]) >= 5, "FR-033: Retraining did not cover all 5 metrics"
    print(f"  [OK] FR-033: Periodic retraining executed for {len(retrain_res['models_retrained'])} metrics at {retrain_res['retrained_at']}")

    # -------------------------------------------------------------
    # 2. Section 2.7: Scenario Analysis (FR-034 to FR-036)
    # -------------------------------------------------------------
    print("\n[+] 2. AUDITING SCENARIO ANALYSIS (FR-034 to FR-036)...")
    sc_types = [
        ("CURRENCY_FLUCTUATION", {"change_pct": -12.5, "currency_pair": "USD/EUR"}),
        ("TARIFF_INCREASE", {"tariff_rate_pct": 20.0, "affected_regions": ["China", "EU"]}),
        ("INTEREST_RATE_CHANGE", {"rate_change_bps": 150}),
        ("SUPPLY_CHAIN_DISRUPTION", {"severity": "HIGH", "duration_months": 6}),
        ("MARKET_DOWNTURN", {"downturn_severity_pct": -20.0})
    ]

    for stype, sparams in sc_types:
        sc = ScenarioAnalysisEngine.run_scenario(db, ticker, stype, sparams)
        assert "impacts" in sc, f"FR-036: Missing quantitative impacts for {stype}"
        assert "revenue" in sc["impacts"] and "net_profit" in sc["impacts"], "FR-036: Missing metric shock breakdown"
        assert len(sc["narrative_analysis"]) > 100, "FR-036: Missing narrative synthesis"
        assert len(sc["risk_mitigations"]) >= 3, "FR-036: Missing risk mitigations"
        print(f"  [OK] FR-034/035/036: {stype} -> Rev: {sc['impacts']['revenue']['change_pct']:+.2f}%, Net Profit: {sc['impacts']['net_profit']['change_pct']:+.2f}%, Severity: {sc['impacts']['overall_impact_severity']}")

    # -------------------------------------------------------------
    # 3. Section 2.8: Recommendation Generation (FR-037 to FR-040)
    # -------------------------------------------------------------
    print("\n[+] 3. AUDITING RECOMMENDATION GENERATION (FR-037 to FR-040)...")
    rec_res = RecommendationService.generate_recommendations(db, ticker)
    recs = rec_res["recommendations"]

    assert len(recs) == 6, f"FR-038: Expected exactly 6 pillars, got {len(recs)}"
    expected_categories = {
        "COST_OPTIMIZATION", "INVESTMENT_PRIORITIZATION", "RISK_MITIGATION",
        "MARKET_EXPANSION", "PRICING_STRATEGIES", "CAPITAL_ALLOCATION"
    }
    actual_categories = {r["category"] for r in recs}
    assert actual_categories == expected_categories, f"FR-038: Missing categories: {expected_categories - actual_categories}"
    print(f"  [OK] FR-037/038: All 6 required categories present: {list(actual_categories)}")

    # Check ranking (FR-039)
    scores = [r["priority_score"] for r in recs]
    assert scores == sorted(scores, reverse=True), "FR-039: Recommendations not ranked by priority score descending"
    ranks = [r["priority_rank"] for r in recs]
    assert ranks == list(range(1, 7)), "FR-039: Priority ranks 1 to 6 mismatch"
    print(f"  [OK] FR-039: Properly ranked 1 to 6 (Top priority: {recs[0]['category_name']}, score {recs[0]['priority_score']}/100)")

    # Check justifications (FR-040)
    for r in recs:
        assert len(r["justification"]) > 50, f"FR-040: Missing justification for {r['category']}"
    print("  [OK] FR-040: All recommendations substantiated with financial justifications")

    # -------------------------------------------------------------
    # 4. Section 2.9: Explainable AI & SHAP (FR-041 to FR-044)
    # -------------------------------------------------------------
    print("\n[+] 4. AUDITING EXPLAINABLE AI & SHAP (FR-041 to FR-044)...")
    # FR-041 & FR-043: SHAP Feature Importance
    shap_res = ExplainabilityEngine.explain_prediction(db, ticker, "REVENUE", "ANNUAL")
    assert len(shap_res["feature_importance"]) == 7, f"FR-043: Expected 7 SHAP features, got {len(shap_res['feature_importance'])}"
    assert "base_value" in shap_res, "FR-043: Missing SHAP base value E[f(x)]"
    assert len(shap_res["narrative_explanation"]) > 100, "FR-041: Missing prediction narrative explainability"
    print(f"  [OK] FR-041/043: SHAP feature importance computed: Top driver: {shap_res['top_driver']} (Base Value: ${shap_res['base_value']:,.0f})")

    # FR-042: Key drivers influencing recommendations
    rec_exp = ExplainabilityEngine.explain_recommendations(db, ticker)
    assert len(rec_exp["key_drivers"]) == 6, f"FR-042: Expected 6 pillar drivers, got {len(rec_exp['key_drivers'])}"
    print(f"  [OK] FR-042: Identified 6 decision drivers with directional weights (Primary: {rec_exp['key_drivers'][1]['key_driver']})")

    # FR-044: Source Document Traceability
    citations = shap_res["traceability_sources"]
    assert len(citations) > 0, "FR-044: Missing document traceability citations"
    assert "sha256_hash" in citations[0], "FR-044: Missing SHA-256 chunk hash"
    assert "document_title" in citations[0], "FR-044: Missing document title"
    # Honesty check: no citation may claim verified/audited provenance
    # without a real hash. The NO_VERIFIED_SOURCE marker carries none.
    for c in citations:
        status = str(c.get("provenance_status", ""))
        if status.startswith("VERIFIED") or status.startswith("AUDITED"):
            assert c.get("sha256_hash"), f"FR-044: {status} citation without a hash"
            assert c["sha256_hash"] != "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", (
                "FR-044: citation carries the SHA-256 of the empty string"
            )
    first_hash = citations[0].get("sha256_hash")
    print(f"  [OK] FR-044: Traceability across {len(citations)} citation(s) "
          f"(first SHA-256: {first_hash[:16] if first_hash else 'none — no verified source'}...)")

    # -------------------------------------------------------------
    # 5. API Endpoints Live Check (Authenticated Admin Session)
    # -------------------------------------------------------------
    print("\n[+] 5. AUDITING FASTAPI ROUTE INTERFACES...")
    from backend.app.models.user import User
    from backend.app.security import create_user_session, hash_password

    verify_user = db.query(User).filter(User.username == "verify-admin").first()
    if not verify_user:
        verify_user = User(
            username="verify-admin",
            password_hash=hash_password("VerifyPass123!"),
            role="admin",
            is_active=True,
        )
        db.add(verify_user)
        db.commit()
        db.refresh(verify_user)
    token, _ = create_user_session(db, verify_user)
    auth_headers = {"Authorization": f"Bearer {token}"}

    routes = [
        ("POST", "/api/predictions/run", {"ticker": "AAPL", "forecast_type": "REVENUE", "horizon": "ANNUAL"}),
        ("GET", "/api/predictions/AAPL", None),
        ("POST", "/api/scenarios/run", {"ticker": "AAPL", "scenario_type": "MARKET_DOWNTURN", "parameters": {"downturn_severity_pct": -15}}),
        ("GET", "/api/scenarios/types", None),
        ("POST", "/api/recommendations/generate", {"ticker": "AAPL"}),
        ("GET", "/api/recommendations/AAPL", None),
        ("POST", "/api/explainability/prediction", {"ticker": "AAPL", "forecast_type": "REVENUE"}),
        ("POST", "/api/explainability/recommendation", {"ticker": "AAPL"}),
        ("GET", "/api/explainability/traceability/AAPL", None),
    ]

    for method, path, body in routes:
        if method == "POST":
            res = client.post(path, json=body, headers=auth_headers)
        else:
            res = client.get(path, headers=auth_headers)
        assert res.status_code == 200, f"Route {path} failed with {res.status_code}: {res.text}"
        print(f"  [OK] {method:4} {path:36} -> 200 OK")

    print("\n" + "=" * 70)
    print("ALL FUNCTIONAL REQUIREMENTS FR-028 THROUGH FR-044 SUCCESSFULLY VERIFIED!")
    print("=" * 70)
    app.dependency_overrides.pop(get_db, None)

if __name__ == "__main__":
    run_tests()
