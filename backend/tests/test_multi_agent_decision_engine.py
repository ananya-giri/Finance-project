"""Comprehensive validation tests for multi-agent quality, freshness,
evidence-weighted vs equal-weight aggregation, failure/incomplete handling,
disagreement detection, telemetry persistence, and INSUFFICIENT_EVIDENCE abstention.

Run:
    python -m unittest backend.tests.test_multi_agent_decision_engine -v
"""
from __future__ import annotations

import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.database import Base
from backend.app.models import company, market_intelligence, multi_agent, structured_metrics  # noqa: F401
from backend.app.models.company import Company
from backend.app.models.market_intelligence import EconomicIndicator, MarketIntelligenceEvent
from backend.app.models.multi_agent import AgentExecutionTrace, OrchestrationRun
from backend.app.models.structured_metrics import StructuredMetric
from backend.app.services.agents.base_agent import AgentContext, AgentResult, validate_agent_result
from backend.app.services.agents.orchestrator_agent import OrchestratorAgent
from backend.app.services.decision_engine import (
    aggregate_evidence,
    assess_freshness,
    benchmark_aggregation_methods,
    detect_disagreement,
    equal_weight_aggregation,
    evaluate_abstention,
)
from backend.app.services.evidence_agents import (
    EvidenceSupervisor,
    agent_output,
    get_agent_telemetry_summary,
    persist_evidence_run,
    validate_agent_output,
)

REF_NOW = datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)


def _prov(source: str, source_id: str) -> dict:
    return {
        "source": source,
        "source_id": source_id,
        "source_url": f"https://example.com/{source_id}",
        "retrieved_at": REF_NOW.isoformat(),
        "connector_version": "test-v1",
    }


class FakeSECConfigurable:
    def __init__(self, *, filed_date="2026-11-01", concepts=None, fail=False, partial=False):
        self.filed_date = filed_date
        self.concepts = concepts
        self.fail = fail
        self.partial = partial

    def company_facts(self, ticker, limit_per_concept=4):
        if self.fail:
            raise RuntimeError("SEC EDGAR 503 Service Unavailable")
        if self.concepts is not None:
            return {"status": "ok", "entity_name": "Test Corp", "concepts": self.concepts}

        def rec(vals):
            return [
                {"value": v, "filed_date": self.filed_date, "period_end": self.filed_date, "provenance": _prov("SEC", ticker)}
                for v in vals
            ]

        if self.partial:
            return {
                "status": "ok",
                "entity_name": "Partial Corp",
                "concepts": {
                    "Revenue": rec([100]),
                    "NetIncome": [],
                    "Assets": [],
                    "Liabilities": [],
                    "Equity": [],
                    "OperatingCashFlow": [],
                    "GrossProfit": [],
                    "OperatingIncome": [],
                    "CurrentAssets": [],
                    "CurrentLiabilities": [],
                },
            }

        return {
            "status": "ok",
            "entity_name": "Apple Inc.",
            "concepts": {
                "Revenue": rec([400, 380, 360, 340]),
                "NetIncome": rec([100, 90, 85, 80]),
                "Assets": rec([350, 340, 330, 320]),
                "Liabilities": rec([150, 155, 160, 165]),
                "Equity": rec([200, 185, 170, 155]),
                "OperatingCashFlow": rec([115, 105, 95, 90]),
                "GrossProfit": rec([180, 170, 160, 150]),
                "OperatingIncome": rec([125, 115, 105, 95]),
                "CurrentAssets": rec([140, 130, 125, 120]),
                "CurrentLiabilities": rec([100, 95, 90, 88]),
                "CostOfRevenue": rec([220, 210, 200, 190]),
                "PretaxIncome": rec([120, 110, 100, 90]),
            },
        }

    def submissions(self, ticker, limit=5):
        if self.fail:
            raise RuntimeError("SEC submissions unavailable")
        return {"status": "ok", "filings": [{"form": "10-K", "filing_date": self.filed_date}]}


class FakeFREDConfigurable:
    def __init__(self, *, obs_date="2026-12-01", method="FRED API", fail_series=None, fail_all=False):
        self.obs_date = obs_date
        self.method = method
        self.fail_series = set(fail_series or [])
        self.fail_all = fail_all

    def observations(self, series_id, limit=3):
        if self.fail_all or series_id in self.fail_series:
            raise RuntimeError(f"FRED {series_id} timeout")
        vals = {"FEDFUNDS": 4.25, "CPIAUCSL": 315.0, "SP500": 5950.0}
        obs = [
            {"date": self.obs_date, "value": vals.get(series_id, 1.0), "provenance": _prov(self.method, series_id)}
            for _ in range(min(limit, 3))
        ]
        if series_id == "CPIAUCSL" and limit >= 13:
            obs = [{"date": self.obs_date, "value": 315.0, "provenance": _prov(self.method, series_id)}] * 12 + [
                {"date": "2025-12-01", "value": 307.0, "provenance": _prov(self.method, series_id)}
            ]
        return {"status": "ok", "method": self.method, "freshness": self.obs_date, "observations": obs}


class FakeMarketConfigurable:
    def __init__(self, *, price_date="2026-12-14", count=25, fail=False):
        self.price_date = price_date
        self.count = count
        self.fail = fail

    def daily_prices(self, ticker, limit=30):
        if self.fail:
            raise RuntimeError("Stooq connection error")
        prices = [
            {"date": self.price_date, "close": 195.0 - i * 0.2, "provenance": _prov("Stooq daily CSV", ticker)}
            for i in range(min(limit, self.count))
        ]
        return {"status": "ok" if prices else "unavailable", "freshness": self.price_date if prices else None, "prices": prices}


class FakeGDELTConfigurable:
    def __init__(self, *, status="unavailable", pub_date="20261214T100000Z", count=6, fail=False):
        self.status = status
        self.pub_date = pub_date
        self.count = count
        self.fail = fail

    def search(self, query, limit=10, timespan="7d"):
        if self.fail:
            raise RuntimeError("GDELT HTTP 500")
        if self.status != "ok":
            return {"status": "unavailable", "reason": "rate limited", "limitations": ["no fabricated events"]}
        articles = [
            {
                "title": f"News {i}",
                "url": f"https://domain{i}.com/a",
                "domain": f"domain{i % 4}.com",
                "published_at": self.pub_date,
                "provenance": _prov("GDELT DOC API", str(i)),
            }
            for i in range(self.count)
        ]
        return {"status": "ok", "freshness": self.pub_date if articles else None, "articles": articles}


class MultiAgentDecisionEngineTests(unittest.TestCase):
    def test_per_agent_quality_and_completeness_calculations(self):
        def fake_rag(ticker, query):
            return {
                "citations": [
                    {"document_id": 1, "ticker": ticker, "similarity": 0.88, "verification_status": "VERIFIED", "date": "2026-11-15"},
                    {"document_id": 2, "ticker": ticker, "similarity": 0.81, "verification_status": "VERIFIED", "date": "2026-10-30"},
                    {"document_id": 2, "ticker": ticker, "similarity": 0.77, "verification_status": "VERIFIED", "date": "2026-10-30"},
                ]
            }

        def fake_predict(target, features):
            if target == "profit_up":
                return {"status": "ok", "probability": 0.78}
            return {"status": "ok", "prediction": 0.14}

        sup = EvidenceSupervisor(
            sec=FakeSECConfigurable(),
            fred=FakeFREDConfigurable(method="FRED API"),
            gdelt=FakeGDELTConfigurable(status="ok", count=8),
            market=FakeMarketConfigurable(count=25),
            rag_search=fake_rag,
            reference_time=REF_NOW,
        )
        with patch("backend.app.services.evidence_agents.predict_phase3", side_effect=fake_predict):
            run = sup.run("AAPL")

        self.assertEqual(run["validation_errors"], {})
        by_agent = {a["agent"]: a for a in run["agents"]}

        # Every agent has explicit quality, completeness, timing, and schema validation
        for name, payload in by_agent.items():
            self.assertEqual(validate_agent_output(payload), [], f"Schema errors for {name}")
            self.assertGreaterEqual(payload["execution_time_ms"], 0)

        self.assertGreater(by_agent["financial_data"]["evidence_quality"], 0.85)
        self.assertGreater(by_agent["financial_data"]["data_completeness"], 0.75)
        self.assertIn("quality_breakdown", by_agent["financial_data"]["results"])
        self.assertIn("completeness_breakdown", by_agent["financial_data"]["results"])

        # GDELT is capped at <= 0.55 discovery ceiling
        self.assertLessEqual(by_agent["news_event"]["evidence_quality"], 0.55)
        self.assertGreater(by_agent["news_event"]["data_completeness"], 0.7)

        # Document RAG reflects similarity & verification
        self.assertGreater(by_agent["document_rag"]["evidence_quality"], 0.65)
        self.assertGreater(by_agent["document_rag"]["data_completeness"], 0.65)

        # Market data differentiates FRED API vs Stooq quality
        q_bd = by_agent["market_data"]["results"]["quality_breakdown"]
        self.assertGreater(q_bd["FEDFUNDS"], q_bd["daily_prices"])

        # ML forecasting and financial health both emit grounded directional signals
        self.assertEqual(by_agent["ml_forecasting"]["status"], "ok")
        self.assertGreater(by_agent["ml_forecasting"]["signal"], 0.4)
        self.assertEqual(by_agent["financial_health"]["status"], "ok")
        self.assertGreater(by_agent["financial_health"]["signal"], 0.3)

        # Recommendation completes with SCALE_AND_REINVEST (no stock Buy/Sell/Hold stances)
        self.assertEqual(run["recommendation"]["results"]["stance"], "SCALE_AND_REINVEST")
        self.assertEqual(run["recommendation"]["results"]["performance_posture"], "SCALE_AND_REINVEST")
        self.assertFalse(run["recommendation"]["results"]["abstained"])
        self.assertGreaterEqual(len(run["context_handoffs"]), 6)
        self.assertGreater(len(run["scored_risks"]), 0)
        self.assertGreater(len(run["performance_recommendations"]), 0)
        self.assertIn("rag_pipeline", run)
        self.assertIn("report_artifacts", run)

    def test_freshness_aware_decay_and_stale_data_abstention(self):
        fresh_news = assess_freshness("2026-12-14T12:00:00Z", category="news", reference_time=REF_NOW)
        aging_news = assess_freshness("2026-12-10T12:00:00Z", category="news", reference_time=REF_NOW)
        stale_news = assess_freshness("2026-10-01T12:00:00Z", category="news", reference_time=REF_NOW)
        self.assertEqual(fresh_news["status"], "fresh")
        self.assertEqual(aging_news["status"], "aging")
        self.assertEqual(stale_news["status"], "stale")
        self.assertGreater(fresh_news["score"], aging_news["score"])
        self.assertGreater(aging_news["score"], stale_news["score"])

        # Stale SEC filings (2024) + stale macro (2024) in late 2026 -> quality discounted and supervisor abstains
        sup_stale = EvidenceSupervisor(
            sec=FakeSECConfigurable(filed_date="2024-01-15"),
            fred=FakeFREDConfigurable(obs_date="2024-01-01"),
            gdelt=FakeGDELTConfigurable(status="ok", pub_date="20240101T000000Z"),
            market=FakeMarketConfigurable(price_date="2024-01-02"),
            rag_search=lambda t, q: {"citations": [{"document_id": 1, "ticker": t, "similarity": 0.85, "date": "2024-01-01"}]},
            reference_time=REF_NOW,
        )
        with patch("backend.app.services.evidence_agents.predict_phase3", return_value={"status": "ok", "probability": 0.72, "prediction": 0.1}):
            stale_run = sup_stale.run("AAPL")

        self.assertEqual(stale_run["validation_errors"], {})
        stale_rec = stale_run["recommendation"]
        self.assertEqual(stale_rec["results"]["stance"], "INSUFFICIENT_EVIDENCE")
        self.assertIn("stale_evidence", stale_rec["results"]["abstention_gates"])
        self.assertIsNone(stale_rec["signal"])

    def test_evidence_aggregation_beats_equal_weight_across_scenarios(self):
        # Single-scenario outlier test: 2 fresh high-quality bullish vs 1 stale low-quality incomplete bearish
        outputs = [
            agent_output(
                "financial_health", "AAPL", "ok",
                signal=0.70, evidence_quality=0.92, completeness=1.0, uncertainty=0.15,
                freshness="2026-12-01",
            ),
            agent_output(
                "ml_forecasting", "AAPL", "ok",
                signal=0.60, evidence_quality=0.72, completeness=0.90, uncertainty=0.32,
                freshness="2026-12-01",
            ),
            agent_output(
                "news_event", "AAPL", "incomplete",
                signal=-0.90, evidence_quality=0.20, completeness=0.25, uncertainty=0.88,
                freshness="2025-01-01",
            ),
        ]
        agg = aggregate_evidence(outputs, reference_time=REF_NOW)
        eq = equal_weight_aggregation(outputs)
        # Equal weight is dragged down to (0.7 + 0.6 - 0.9)/3 = 0.133 (false HOLD)
        self.assertLess(eq["signal"], 0.20)
        # Evidence-weighted suppresses the stale low-quality incomplete outlier and remains > 0.55
        self.assertGreater(agg["weighted_signal"], 0.55)
        self.assertLess(agg["per_agent_weights"]["news_event"], 0.05)

        # Multi-scenario quantitative benchmark comparing MAE, RMSE, and directional accuracy
        scenarios = [
            {
                "name": "stale_outlier_bull_case",
                "expected_signal": 0.65,
                "reference_time": REF_NOW,
                "outputs": outputs,
            },
            {
                "name": "noisy_high_uncertainty_ml_vs_strong_fundamentals",
                "expected_signal": -0.55,
                "reference_time": REF_NOW,
                "outputs": [
                    agent_output("financial_health", "XYZ", "ok", signal=-0.65, evidence_quality=0.94, completeness=1.0, uncertainty=0.15, freshness="2026-12-01"),
                    agent_output("document_rag", "XYZ", "ok", signal=-0.50, evidence_quality=0.85, completeness=0.90, uncertainty=0.20, freshness="2026-12-01"),
                    agent_output("ml_forecasting", "XYZ", "incomplete", signal=0.75, evidence_quality=0.30, completeness=0.40, uncertainty=0.85, freshness="2025-06-01"),
                ],
            },
            {
                "name": "derived_redundancy_damping",
                "expected_signal": 0.45,
                "reference_time": REF_NOW,
                "outputs": [
                    agent_output("financial_health", "ABC", "ok", signal=0.65, evidence_quality=0.90, completeness=1.0, uncertainty=0.15, freshness="2026-12-01"),
                    agent_output("ml_forecasting", "ABC", "ok", signal=-0.10, evidence_quality=0.70, completeness=0.80, uncertainty=0.45, freshness="2026-12-01"),
                    agent_output(
                        "scenario_risk", "ABC", "ok", signal=-0.15, evidence_quality=0.55, completeness=0.80, uncertainty=0.55,
                        freshness="2026-12-01", results={"upstream_directional_sources": ["ml_forecasting"], "independence_factor": 0.60},
                    ),
                ],
            },
            {
                "name": "stale_macro_lag_vs_fresh_sec_and_rag",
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
        self.assertEqual(bench["scenario_count"], 4)
        self.assertLess(bench["evidence_weighted"]["mae"], bench["equal_weight"]["mae"])
        self.assertLess(bench["evidence_weighted"]["rmse"], bench["equal_weight"]["rmse"])
        self.assertGreaterEqual(
            bench["evidence_weighted"]["directional_accuracy"],
            bench["equal_weight"]["directional_accuracy"],
        )

    def test_conflicting_signals_trigger_disagreement_and_abstention(self):
        # Strong opposing high-weight agents -> severe disagreement -> INSUFFICIENT_EVIDENCE
        def fake_predict_bear(target, features):
            if target == "profit_up":
                return {"status": "ok", "probability": 0.12}  # signal = -0.76
            return {"status": "ok", "prediction": -0.35}

        sup = EvidenceSupervisor(
            sec=FakeSECConfigurable(),  # strong net_margin 100/400 = 0.25 -> bullish health signal ~ +0.62
            fred=FakeFREDConfigurable(),
            gdelt=FakeGDELTConfigurable(status="unavailable"),
            market=FakeMarketConfigurable(),
            rag_search=lambda t, q: {"citations": []},
            reference_time=REF_NOW,
        )
        with patch("backend.app.services.evidence_agents.predict_phase3", side_effect=fake_predict_bear):
            run = sup.run("AAPL")

        rec = run["recommendation"]
        self.assertEqual(rec["results"]["stance"], "INSUFFICIENT_EVIDENCE")
        self.assertIn("severe_disagreement", rec["results"]["abstention_gates"])
        self.assertGreater(rec["results"]["disagreement_metrics"]["disagreement_score"], 0.65)
        self.assertIsNone(rec["signal"])

    def test_unavailable_failed_and_incomplete_agents_and_timeout_isolation(self):
        # Test timeout + API failure + partial SEC concepts
        class SlowGDELT(FakeGDELTConfigurable):
            def search(self, query, limit=10, timespan="7d"):
                time.sleep(0.35)
                return super().search(query, limit, timespan)

        sup = EvidenceSupervisor(
            sec=FakeSECConfigurable(partial=True),  # only Revenue -> incomplete financial_data
            fred=FakeFREDConfigurable(fail_series={"CPIAUCSL", "SP500"}),  # partial FRED
            gdelt=SlowGDELT(status="ok"),
            market=FakeMarketConfigurable(fail=True),
            rag_search=lambda t, q: (_ for _ in ()).throw(RuntimeError("RAG store offline")),
            timeout_seconds=0.10,
            reference_time=REF_NOW,
        )
        run = sup.run("AAPL")
        self.assertEqual(run["validation_errors"], {})
        by_agent = {a["agent"]: a for a in run["agents"]}

        self.assertEqual(by_agent["financial_data"]["status"], "incomplete")
        self.assertEqual(by_agent["market_data"]["status"], "incomplete")
        self.assertEqual(by_agent["news_event"]["status"], "failed")
        self.assertEqual(by_agent["news_event"]["error"], "timeout")
        self.assertEqual(by_agent["news_event"]["evidence_quality"], 0.0)
        self.assertIsNone(by_agent["news_event"]["signal"])
        self.assertEqual(by_agent["document_rag"]["status"], "failed")
        self.assertEqual(run["recommendation"]["results"]["stance"], "INSUFFICIENT_EVIDENCE")

        # Test complete SEC failure propagating to financial_health & scenario_risk
        sup_sec_down = EvidenceSupervisor(
            sec=FakeSECConfigurable(fail=True),
            fred=FakeFREDConfigurable(fail_all=True),
            gdelt=FakeGDELTConfigurable(fail=True),
            market=FakeMarketConfigurable(fail=True),
            rag_search=None,
            reference_time=REF_NOW,
        )
        run_down = sup_sec_down.run("AAPL")
        self.assertEqual(run_down["validation_errors"], {})
        down_by_agent = {a["agent"]: a for a in run_down["agents"]}
        self.assertEqual(down_by_agent["financial_data"]["status"], "failed")
        self.assertEqual(down_by_agent["financial_health"]["status"], "unavailable")
        self.assertEqual(down_by_agent["financial_health"]["evidence_quality"], 0.0)
        self.assertEqual(down_by_agent["scenario_risk"]["status"], "unavailable")
        self.assertEqual(run_down["recommendation"]["results"]["stance"], "INSUFFICIENT_EVIDENCE")

    def test_scenario_risk_does_not_bypass_two_independent_sources_gate(self):
        # Only ML forecasting runs + derived scenario_risk (no financial_health) -> 1 independent group -> must abstain!
        outputs = [
            agent_output("financial_data", "AAPL", "unavailable", evidence_quality=0.0, completeness=0.0),
            agent_output("financial_health", "AAPL", "unavailable", evidence_quality=0.0, completeness=0.0),
            agent_output(
                "ml_forecasting", "AAPL", "ok",
                signal=0.60, evidence_quality=0.70, completeness=0.80, uncertainty=0.35,
                freshness="2026-12-01",
            ),
            agent_output(
                "scenario_risk", "AAPL", "incomplete",
                signal=0.45, evidence_quality=0.42, completeness=0.40, uncertainty=0.55,
                freshness="2026-12-01",
                results={"upstream_directional_sources": ["ml_forecasting"], "independence_factor": 0.60},
            ),
        ]
        agg = aggregate_evidence(outputs, reference_time=REF_NOW)
        disagree = detect_disagreement(agg)
        abst = evaluate_abstention(outputs, agg, disagree)
        self.assertTrue(abst["abstain"])
        self.assertIn("insufficient_independent_sources", abst["gates_triggered"])

    def test_telemetry_recording_and_db_persistence(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=engine)
        db = sessionmaker(bind=engine)()
        try:
            sup = EvidenceSupervisor(
                sec=FakeSECConfigurable(),
                fred=FakeFREDConfigurable(),
                gdelt=FakeGDELTConfigurable(status="unavailable"),
                market=FakeMarketConfigurable(),
                rag_search=lambda t, q: {"citations": []},
                reference_time=REF_NOW,
            )
            run = sup.run("AAPL")
            telemetry = run["telemetry"]
            self.assertIn("success_rate", telemetry)
            self.assertIn("schema_validity", telemetry)
            self.assertTrue(telemetry["schema_validity"]["all_valid"])
            self.assertEqual(telemetry["schema_validity"]["validity_rate"], 1.0)
            self.assertIn("agent_execution_ms", telemetry)
            self.assertEqual(len(telemetry["agent_execution_ms"]), 9)
            self.assertIn("evidence_quality", telemetry)

            persisted = persist_evidence_run(db, run)
            self.assertTrue(persisted)
            saved_run = db.query(OrchestrationRun).filter(OrchestrationRun.run_id == run["run_id"]).first()
            self.assertIsNotNone(saved_run)
            self.assertEqual(saved_run.run_mode, "evidence_weighted")
            self.assertAlmostEqual(saved_run.schema_validity_rate, 1.0)
            traces = db.query(AgentExecutionTrace).filter(AgentExecutionTrace.run_id == run["run_id"]).all()
            self.assertEqual(len(traces), 9)

            summary = get_agent_telemetry_summary(db)
            self.assertEqual(summary["total_runs"], 1)
            self.assertEqual(summary["mean_schema_validity_rate"], 1.0)
            self.assertIn("financial_data", summary["per_agent"])
        finally:
            db.close()
            engine.dispose()

    def test_orchestrator_abstains_on_missing_data_and_validates_contracts(self):
        engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(bind=engine)
        db = sessionmaker(bind=engine)()
        try:
            # Missing ticker with zero indicators/events must NOT fabricate HOLD/BUY from defaults!
            ctx = AgentContext(ticker="MISSING", db=db)
            res = OrchestratorAgent().run(ctx)
            self.assertEqual(res.data["consensus_stance"], "INSUFFICIENT_EVIDENCE")
            self.assertTrue(res.data["abstained"])
            self.assertEqual(res.data["conviction_score"], 0.0)
            self.assertIn("telemetry", res.data)
            self.assertEqual(res.data["telemetry"]["schema_validity_rate"], 1.0)
            for finding in res.data["agent_findings"].values():
                self.assertEqual(validate_agent_result(finding), [])

            # Now seed valid fresh AAPL data and verify Orchestrator completes with BUY
            comp = Company(ticker="AAPL", name="Apple Inc.", sector="Technology", industry="Consumer Electronics")
            db.add(comp)
            db.flush()
            for yr, rev, np_val in [(2022, 360e9, 90e9), (2023, 383e9, 97e9), (2024, 391e9, 100e9), (2025, 420e9, 110e9), (2026, 450e9, 120e9)]:
                db.add(StructuredMetric(
                    company_id=comp.id, ticker="AAPL", period_type="ANNUAL",
                    fiscal_period=f"{yr}-FY", period_end_date=datetime(yr, 9, 28).date(),
                    revenue=rev, ebitda=rev * 0.35, ebit=rev * 0.31, net_profit=np_val,
                    operating_margin=0.31, gross_margin=0.45, operating_cash_flow=np_val * 1.1,
                    free_cash_flow=np_val * 1.0, debt_ratio=0.30, debt_to_equity=0.60, roe=0.90, roa=0.25, eps=6.5,
                ))
            db.add_all([
                EconomicIndicator(category="INTEREST_RATE", name="Fed Funds", symbol="FEDFUNDS", current_value=3.25, unit="%", frequency="MONTHLY", source="FRED", last_updated=datetime.utcnow()),
                EconomicIndicator(category="INFLATION_RATE", name="Headline CPI", symbol="CPIAUCSL", current_value=2.2, unit="%", frequency="MONTHLY", source="FRED", last_updated=datetime.utcnow()),
                EconomicIndicator(category="INDUSTRY_GROWTH", name="Tech ETF", symbol="GROWTH-TECH", current_value=14.0, unit="%", frequency="DAILY", source="ETF", last_updated=datetime.utcnow()),
                MarketIntelligenceEvent(title="Routine trade update", summary="Minor rule", event_type="GOVERNMENT_REGULATION", impact_category="REGULATORY", severity="LOW", sentiment="NEUTRAL", confidence_score=0.8, source="Reuters", event_date=datetime.utcnow()),
            ])
            db.commit()

            ok_res = OrchestratorAgent().run(AgentContext(ticker="AAPL", db=db))
            self.assertIn(
                ok_res.data["consensus_stance"],
                {"SCALE_AND_REINVEST", "OPTIMIZE_AND_GROW", "STABILIZE_AND_OPTIMIZE"},
            )
            self.assertNotIn(ok_res.data["consensus_stance"], {"BUY", "STRONG_BUY", "HOLD", "SELL", "REDUCE", "RISK_OFF"})
            self.assertFalse(ok_res.data["abstained"])
            self.assertEqual(ok_res.data["telemetry"]["schema_validity_rate"], 1.0)
            self.assertGreaterEqual(len(ok_res.data["context_handoffs"]), 6)
            self.assertGreater(len(ok_res.data["scored_risks"]), 0)
            self.assertGreater(len(ok_res.data["performance_recommendations"]), 0)

            from backend.app.services.reporting_service import build_json_report, build_pdf_report
            json_rep = build_json_report(ok_res.data)
            self.assertEqual(json_rep["report_metadata"]["ticker"], "AAPL")
            self.assertTrue(json_rep["inter_agent_context_handoffs"])
            pdf_bytes = build_pdf_report(json_rep)
            self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
        finally:
            db.close()
            engine.dispose()

    def test_fastapi_orchestration_and_report_export_endpoints(self):
        import os
        from fastapi.testclient import TestClient
        from backend.app.database import get_db
        from backend.app.main import app

        engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(bind=engine)
        TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

        def override_db():
            s = TestingSessionLocal()
            try:
                yield s
            finally:
                s.close()

        db = TestingSessionLocal()
        orig_chroma = os.environ.get("FININTEL_CHROMA_DISABLE")
        os.environ["FININTEL_CHROMA_DISABLE"] = "1"
        app.dependency_overrides[get_db] = override_db
        try:
            comp = Company(ticker="AAPL", name="Apple Inc.", sector="Technology", industry="Consumer Electronics")
            db.add(comp)
            db.flush()
            for yr, rev, np_val in [(2022, 360e9, 90e9), (2023, 383e9, 97e9), (2024, 391e9, 100e9), (2025, 420e9, 110e9), (2026, 450e9, 120e9)]:
                db.add(StructuredMetric(
                    company_id=comp.id, ticker="AAPL", period_type="ANNUAL",
                    fiscal_period=f"{yr}-FY", period_end_date=datetime(yr, 9, 28).date(),
                    revenue=rev, ebitda=rev * 0.35, ebit=rev * 0.31, net_profit=np_val,
                    operating_margin=0.31, gross_margin=0.45, operating_cash_flow=np_val * 1.1,
                    free_cash_flow=np_val * 1.0, debt_ratio=0.30, debt_to_equity=0.60, roe=0.90, roa=0.25, eps=6.5,
                ))
            db.add_all([
                EconomicIndicator(category="INTEREST_RATE", name="Fed Funds", symbol="FEDFUNDS", current_value=4.25, unit="%", frequency="MONTHLY", source="FRED", last_updated=datetime.utcnow()),
                EconomicIndicator(category="INFLATION_RATE", name="Headline CPI", symbol="CPIAUCSL", current_value=2.4, unit="%", frequency="MONTHLY", source="FRED", last_updated=datetime.utcnow()),
                EconomicIndicator(category="INDUSTRY_GROWTH", name="Tech ETF", symbol="GROWTH-TECH", current_value=14.0, unit="%", frequency="DAILY", source="ETF", last_updated=datetime.utcnow()),
                MarketIntelligenceEvent(title="Routine trade update", summary="Minor rule", event_type="GOVERNMENT_REGULATION", impact_category="REGULATORY", severity="LOW", sentiment="NEUTRAL", confidence_score=0.8, source="Reuters", event_date=datetime.utcnow()),
            ])
            db.commit()

            client = TestClient(app)
            r_orch = client.post("/api/orchestration/run", json={"ticker": "AAPL"})
            self.assertEqual(r_orch.status_code, 200, r_orch.text)
            payload = r_orch.json()
            self.assertNotIn(payload["performance_posture"], {"BUY", "STRONG_BUY", "HOLD", "SELL", "REDUCE", "RISK_OFF"})
            self.assertGreaterEqual(len(payload["context_handoffs"]), 6)
            self.assertGreater(len(payload["scored_risks"]), 0)
            self.assertGreater(len(payload["performance_recommendations"]), 0)

            run_id = payload["run_id"]
            r_json = client.get(f"/api/reports/multi-agent/{run_id}/json")
            self.assertEqual(r_json.status_code, 200, r_json.text)
            self.assertEqual(r_json.json()["report_metadata"]["run_id"], run_id)

            r_pdf = client.get(f"/api/reports/multi-agent/{run_id}/pdf")
            self.assertEqual(r_pdf.status_code, 200, r_pdf.text)
            self.assertTrue(r_pdf.content.startswith(b"%PDF-"))

            r_rag = client.get("/api/rag/status")
            self.assertEqual(r_rag.status_code, 200, r_rag.text)
            self.assertIn("chroma_db", r_rag.json())
        finally:
            app.dependency_overrides.clear()
            if orig_chroma is None:
                os.environ.pop("FININTEL_CHROMA_DISABLE", None)
            else:
                os.environ["FININTEL_CHROMA_DISABLE"] = orig_chroma
            db.close()
            engine.dispose()

    def test_evidence_supervisor_succeeds_without_phase3_pkl_and_for_non_sec_tickers(self):
        """Regression test: when Phase 3 .pkl artifacts are missing (or ticker is non-SEC like TCS),
        market_data + document_rag + stored financial fallback still allow honest multi-source consensus.
        """
        engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(bind=engine)
        db = sessionmaker(bind=engine)()
        try:
            comp = Company(ticker="TCS", name="Tata Consultancy Services", sector="Technology", industry="IT Services")
            db.add(comp)
            db.flush()
            db.add(StructuredMetric(
                company_id=comp.id, ticker="TCS", period_type="ANNUAL",
                fiscal_period="2026-FY", period_end_date=datetime(2026, 3, 31).date(),
                revenue=30e9, ebitda=8e9, ebit=7.2e9, net_profit=5.5e9,
                operating_margin=0.24, gross_margin=0.40, operating_cash_flow=6.0e9,
                free_cash_flow=5.4e9, debt_ratio=0.15, debt_to_equity=0.20, roe=0.45, roa=0.25,
                current_ratio=2.1, eps=1.5, source="YFINANCE",
            ))
            db.commit()

            comp_infy = Company(ticker="INFY", name="Infosys Limited", sector="Technology", country="India")
            db.add(comp_infy)
            db.flush()
            db.add(StructuredMetric(
                company_id=comp_infy.id, ticker="INFY", period_type="ANNUAL",
                fiscal_period="2025-FY", period_end_date=datetime(2025, 12, 31).date(),
                revenue=100e9, ebitda=28e9, ebit=25e9, net_profit=20e9,
                operating_margin=0.25, gross_margin=0.40, operating_cash_flow=21e9,
                free_cash_flow=19e9, debt_ratio=0.20, debt_to_equity=0.375, roe=0.25, roa=0.1333,
                current_ratio=None, eps=None, source="SEC_EDGAR_HISTORICAL_INGESTION",
            ))
            db.commit()

            class NotFoundSEC:
                def company_facts(self, ticker, limit_per_concept=4):
                    return {"status": "not_found", "ticker": ticker}
                def submissions(self, ticker, limit=5):
                    return {"status": "not_found", "ticker": ticker}

            # Case 1: Non-SEC ticker (TCS) with stored financials + live macro/market -> completes without abstaining
            sup_tcs = EvidenceSupervisor(
                sec=NotFoundSEC(),
                fred=FakeFREDConfigurable(method="FRED API"),
                gdelt=FakeGDELTConfigurable(status="unavailable"),
                market=FakeMarketConfigurable(count=25),
                rag_search=lambda t, q: {"citations": []},
                reference_time=REF_NOW,
                db=db,
            )
            with patch("backend.app.services.evidence_agents.predict_phase3", return_value={"status": "unavailable", "reason": "Phase 3 artifact or metadata is missing"}):
                run_tcs = sup_tcs.run("TCS")

            self.assertEqual(run_tcs["validation_errors"], {})
            self.assertFalse(run_tcs["recommendation"]["results"]["abstained"])
            self.assertNotIn(run_tcs["recommendation"]["results"]["performance_posture"], {"BUY", "SELL", "HOLD", "INSUFFICIENT_EVIDENCE"})
            self.assertGreater(len(run_tcs["performance_recommendations"]), 0)

            # Case 1b: Non-SEC ticker with 349-day-old prior FY annual metrics (2025-12-31 vs REF_NOW 2026-12-15) must not collapse eff_n
            with patch("backend.app.services.evidence_agents.predict_phase3", return_value={"status": "unavailable", "reason": "Phase 3 artifact or metadata is missing"}):
                run_infy = sup_tcs.run("INFY")
            self.assertEqual(run_infy["validation_errors"], {})
            self.assertFalse(run_infy["recommendation"]["results"]["abstained"])
            self.assertGreaterEqual(run_infy["recommendation"]["results"]["equal_weight_comparison"]["effective_agent_count"], 1.45)

            # Case 2: US SEC ticker (AAPL) with 10-K RAG text citations + missing Phase 3 .pkl -> 3 independent source groups
            sup_aapl = EvidenceSupervisor(
                sec=FakeSECConfigurable(),
                fred=FakeFREDConfigurable(method="FRED API"),
                gdelt=FakeGDELTConfigurable(status="unavailable"),
                market=FakeMarketConfigurable(count=25),
                rag_search=lambda t, q: {
                    "citations": [
                        {
                            "document_id": 5,
                            "ticker": "AAPL",
                            "title": "Apple Inc. 10-K",
                            "similarity": 0.85,
                            "verification_status": "VERIFIED",
                            "date": "2026-11-03",
                            "snippet": "Apple recorded strong operating margin expansion, record services revenue growth, and solid cash flow.",
                        }
                    ]
                },
                reference_time=REF_NOW,
                db=db,
            )
            with patch("backend.app.services.evidence_agents.predict_phase3", return_value={"status": "unavailable", "reason": "Phase 3 artifact or metadata is missing"}):
                run_aapl = sup_aapl.run("AAPL")

            self.assertEqual(run_aapl["validation_errors"], {})
            self.assertFalse(run_aapl["recommendation"]["results"]["abstained"])
            self.assertGreaterEqual(len(run_aapl["recommendation"]["results"]["independent_source_groups"]), 3)
            self.assertGreater(len(run_aapl["scored_risks"]), 0)
            self.assertGreater(len(run_aapl["performance_recommendations"]), 0)
        finally:
            db.close()
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
