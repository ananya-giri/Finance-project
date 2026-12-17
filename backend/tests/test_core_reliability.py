"""Core Reliability regression tests (Phase 1 + missing FRs).

Run from repo root:
    python -m unittest backend.tests.test_core_reliability -v

Uses an isolated in-memory database and a deterministic fake embedder;
never touches the production DB or downloads models.
"""

import hashlib
import io
import json
import math
import os
import tempfile
import unittest
import zipfile
from datetime import date, datetime

import numpy as np
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.database import Base
from backend.app.models import (  # noqa: F401  (register tables)
    company,
    document_chunk,
    explainability,
    financial_statement,
    impact_assessment,
    market_intelligence,
    multi_agent,
    predictions,
    recommendations,
    scenario,
    structured_metrics,
    unstructured_doc,
    update_log,
)
from backend.app.models.company import Company
from backend.app.models.market_intelligence import MarketIntelligenceEvent
from backend.app.models.structured_metrics import StructuredMetric
from backend.app.services import rag_service
from backend.app.services.chat_service import ChatService, detect_language
from backend.app.services.document_ingestion import DocumentIngestionService
from backend.app.services.impact_assessment import ImpactAssessmentService
from backend.app.services.ml_forecast import ood_report
from backend.app.services.rag_service import RAGService
from backend.app.services.repair_service import repair_seeded_events
from backend.app.services.scheduler_service import SchedulerService


class FakeEmbedder:
    """Deterministic bag-of-words embedder with the production dimension."""

    def embed(self, texts):
        for text in texts:
            vec = np.zeros(384, dtype=float)
            for word in str(text).lower().split():
                idx = int(hashlib.sha256(word.encode()).hexdigest(), 16) % 384
                vec[idx] += 1.0
            norm = np.linalg.norm(vec)
            yield vec / norm if norm else vec


def make_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine)()


def add_company(db, ticker="AAPL", name="Apple Inc.", sector="Technology"):
    comp = Company(ticker=ticker, name=name, sector=sector, industry="Consumer Electronics")
    db.add(comp)
    db.commit()
    db.refresh(comp)
    metric = StructuredMetric(
        company_id=comp.id,
        ticker=ticker,
        period_type="ANNUAL",
        fiscal_period="2025-FY",
        period_end_date=date(2025, 9, 27),
        revenue=400_000_000_000.0,
        ebitda=140_000_000_000.0,
        ebit=120_000_000_000.0,
        net_profit=100_000_000_000.0,
        operating_margin=0.30,
        operating_cash_flow=110_000_000_000.0,
        free_cash_flow=100_000_000_000.0,
        debt_ratio=0.30,
        eps=6.50,
    )
    db.add(metric)
    db.commit()
    return comp


class CoreReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.db = make_session()
        self._orig_embedder = rag_service.get_embedding_model
        rag_service.get_embedding_model = lambda: FakeEmbedder()
        self._orig_chroma_disable = os.environ.get("FININTEL_CHROMA_DISABLE")
        os.environ["FININTEL_CHROMA_DISABLE"] = "1"

    def tearDown(self):
        rag_service.get_embedding_model = self._orig_embedder
        if self._orig_chroma_disable is None:
            os.environ.pop("FININTEL_CHROMA_DISABLE", None)
        else:
            os.environ["FININTEL_CHROMA_DISABLE"] = self._orig_chroma_disable
        self.db.close()

    def ingest(self, ticker, text, filename="filing.txt", title="Filing"):
        return DocumentIngestionService.ingest_document(
            db=self.db,
            ticker=ticker,
            doc_type="ANNUAL_REPORT",
            title=title,
            file_bytes=text.encode(),
            original_filename=filename,
            fiscal_period="2025-FY",
        )

    def test_mismatched_document_quarantined_and_never_searchable(self):
        add_company(self.db)
        result = self.ingest(
            "AAPL",
            "Company: Apex Financial Systems Inc. (APEX)\nRevenue grew strongly this quarter.",
            title="Apple Q4 Earnings Call",
        )
        self.assertEqual(result["verification_status"], "QUARANTINED_MISMATCH")
        self.assertEqual(result["chunks_indexed"], 0)
        search = RAGService.search_evidence(
            self.db, query="revenue grew", ticker="AAPL", min_similarity=0.0
        )
        self.assertEqual(search["evidence"], [])

    def test_cross_ticker_isolation(self):
        add_company(self.db, "AAPL", "Apple Inc.")
        add_company(self.db, "TSLA", "Tesla Inc.", sector="Automotive")
        self.ingest("AAPL", "Company: Apple Inc. (AAPL)\niphone services revenue margin expansion outlook")
        self.ingest("TSLA", "Company: Tesla Inc. (TSLA)\nvehicle deliveries battery energy storage outlook")
        search = RAGService.search_evidence(
            self.db, query="revenue margin outlook", ticker="AAPL", min_similarity=0.0
        )
        self.assertTrue(search["evidence"])
        self.assertTrue(all(e["ticker"] == "AAPL" for e in search["evidence"]))

    def test_duplicate_upload_returns_existing(self):
        add_company(self.db)
        text = "Company: Apple Inc. (AAPL)\nannual report revenue profit cash flow"
        first = self.ingest("AAPL", text)
        second = self.ingest("AAPL", text)
        self.assertEqual(second["status"], "DUPLICATE")
        self.assertEqual(second["document_id"], first["document_id"])

    def test_rag_status_honest_empty_then_ready(self):
        add_company(self.db)
        status = RAGService.get_rag_status(self.db)
        self.assertEqual(status["status"], "EMPTY")
        self.assertEqual(status["total_chunks_stored"], 0)
        self.ingest("AAPL", "Company: Apple Inc. (AAPL)\nannual report revenue profit")
        status = RAGService.get_rag_status(self.db)
        self.assertEqual(status["status"], "READY")
        self.assertGreater(status["total_chunks_stored"], 0)

    def test_impact_assessment_quantified_and_sample_excluded(self):
        add_company(self.db)
        self.db.add_all(
            [
                MarketIntelligenceEvent(
                    title="Tariff increase on electronics",
                    summary="New tariffs raise component costs.",
                    event_type="TARIFF_CHANGE",
                    impact_category="SUPPLY_CHAIN",
                    severity="HIGH",
                    sentiment="NEGATIVE",
                    confidence_score=0.85,
                    source="Reuters",
                    affected_sectors=json.dumps(["Technology"]),
                    affected_tickers=json.dumps(["AAPL"]),
                    event_date=datetime.utcnow(),
                ),
                MarketIntelligenceEvent(
                    title="Seeded demo event",
                    summary="Demo only.",
                    event_type="NEWS_ARTICLE",
                    impact_category="FINANCIAL",
                    severity="CRITICAL",
                    sentiment="POSITIVE",
                    confidence_score=0.5,
                    source="SAMPLE_SEED",
                    affected_sectors="[]",
                    affected_tickers=json.dumps(["AAPL"]),
                    event_date=datetime.utcnow(),
                ),
            ]
        )
        self.db.commit()
        result = ImpactAssessmentService.assess_company(self.db, "AAPL")
        self.assertEqual(result["events_assessed"], 1)
        agg = result["aggregate_impact"]
        self.assertLess(agg["revenue_impact_pct"], 0)
        self.assertGreater(agg["cost_impact_pct"], 0)  # supply-chain costs rise
        self.assertGreater(result["overall_confidence"], 0)
        self.assertIn("revenue_impact_usd", result["absolute_estimates"])
        self.assertIn("methodology", result)
        self.assertIn("confidence_intervals", result)

    def test_impact_assessment_filters_offtarget_and_damps_clusters(self):
        from datetime import timedelta
        add_company(self.db)
        # 1 off-target JPM banking sanction + 3 correlated negative AAPL supply-chain events (1 stale)
        self.db.add_all(
            [
                MarketIntelligenceEvent(
                    title="OFAC banking sanction on JPMorgan Chase",
                    summary="Cross-border banking penalty targeting JPM.",
                    event_type="SANCTION",
                    impact_category="FINANCIAL",
                    severity="CRITICAL",
                    sentiment="NEGATIVE",
                    confidence_score=0.9,
                    source="Reuters",
                    affected_sectors=json.dumps(["Financials", "Banking"]),
                    affected_tickers=json.dumps(["JPM"]),
                    event_date=datetime.utcnow(),
                ),
                MarketIntelligenceEvent(
                    title="Apple supplier disruption alert",
                    summary="Foxconn shipment delay hits Apple hardware output.",
                    event_type="SUPPLY_CHAIN",
                    impact_category="SUPPLY_CHAIN",
                    severity="HIGH",
                    sentiment="NEGATIVE",
                    sentiment_score=0.15,
                    confidence_score=0.9,
                    source="Reuters",
                    affected_sectors=json.dumps(["Technology"]),
                    affected_tickers=json.dumps(["AAPL"]),
                    event_date=datetime.utcnow(),
                ),
                MarketIntelligenceEvent(
                    title="Apple chip packaging bottleneck",
                    summary="TSMC packaging constraint weighs on Apple volume.",
                    event_type="SUPPLY_CHAIN",
                    impact_category="SUPPLY_CHAIN",
                    severity="HIGH",
                    sentiment="NEGATIVE",
                    sentiment_score=0.20,
                    confidence_score=0.85,
                    source="Yahoo Finance RSS",
                    affected_sectors=json.dumps(["Technology"]),
                    affected_tickers=json.dumps(["AAPL"]),
                    event_date=datetime.utcnow() - timedelta(days=5),
                ),
                MarketIntelligenceEvent(
                    title="Older electronics logistics bottleneck",
                    summary="Older port delay affecting Technology shipments.",
                    event_type="SUPPLY_CHAIN",
                    impact_category="SUPPLY_CHAIN",
                    severity="HIGH",
                    sentiment="NEGATIVE",
                    sentiment_score=0.25,
                    confidence_score=0.75,
                    source="GDELT DOC API",
                    affected_sectors=json.dumps(["Technology"]),
                    affected_tickers=json.dumps([]),
                    event_date=datetime.utcnow() - timedelta(days=45),
                ),
            ]
        )
        self.db.commit()
        res = ImpactAssessmentService.assess_company(self.db, "AAPL", refresh_live=False)
        # Off-target JPM sanction excluded (zero spillover hallucination)
        self.assertEqual(res["events_filtered_unrelated"], 1)
        self.assertEqual(res["events_assessed"], 3)
        # Cluster damping + tanh saturation yields strictly smaller magnitude than naive linear sum
        linear_rev_sum = sum(abs(e["revenue_impact_pct"]) for e in res["event_assessments"])
        self.assertLess(abs(res["aggregate_impact"]["revenue_impact_pct"]), linear_rev_sum)
        # Older event has lower temporal decay than fresh event
        decays = {e["title"]: e["temporal_decay"] for e in res["event_assessments"]}
        self.assertGreater(
            decays["Apple supplier disruption alert"],
            decays["Older electronics logistics bottleneck"],
        )

    def test_pptx_status_report_extraction_and_indexing(self):
        add_company(self.db)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(
                "ppt/slides/slide1.xml",
                '<?xml version="1.0" encoding="UTF-8"?><p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Company: Apple Inc. (AAPL) Q4 Status Report: Operating margin improved and supply chain diversification underway.</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>',
            )
        res = DocumentIngestionService.ingest_document(
            db=self.db,
            ticker="AAPL",
            doc_type="STATUS_REPORT",
            title="AAPL Q4 Status Deck",
            file_bytes=buf.getvalue(),
            original_filename="aapl_status.pptx",
            fiscal_period="2025-Q4",
        )
        self.assertEqual(res["status"], "SUCCESS")
        self.assertGreater(res["chunks_indexed"], 0)
        search = RAGService.search_evidence(
            self.db, query="supply chain margin", ticker="AAPL", min_similarity=0.0
        )
        self.assertTrue(search["evidence"])
        self.assertIn("Status Report", search["evidence"][0]["text"])

    def test_chat_answers_in_same_language(self):
        add_company(self.db)
        hindi = ChatService.ask(self.db, "AAPL की आय और मुनाफा कैसा है?")
        self.assertEqual(hindi["language"], "hi")
        self.assertIn("आय", hindi["answer"])
        spanish = ChatService.ask(self.db, "¿Cuáles son los ingresos y el beneficio de AAPL?")
        self.assertEqual(spanish["language"], "es")
        self.assertIn("ingresos", spanish["answer"].lower())
        self.assertEqual(detect_language("What is the revenue of AAPL?"), "en")

    def test_ood_severe_suppression(self):
        features = {"Share market index": 7182.78, "Inflation Rate (%)": 2.4,
                    "Interest Rate (%)": 4.3, "Market Sentiment (0-1)": 0.5}
        report = ood_report(features)
        self.assertTrue(report["severe"])
        self.assertEqual(report["reliability"], "UNRELIABLE_OOD")

    def test_scheduler_simulate_is_dry_run(self):
        comp = add_company(self.db)
        before = self.db.query(StructuredMetric).count()
        result = SchedulerService.simulate_new_report_release(self.db, "AAPL")
        after = self.db.query(StructuredMetric).count()
        self.assertEqual(result["status"], "DRY_RUN")
        self.assertFalse(result["persisted"])
        self.assertEqual(before, after)
        self.assertEqual(comp.latest_fiscal_period, None)

    def test_repair_relabels_seeded_events(self):
        self.db.add(
            MarketIntelligenceEvent(
                title="US Section 301 EV and Semiconductor Tariff Restructuring",
                summary="seed",
                event_type="TARIFF_CHANGE",
                impact_category="SUPPLY_CHAIN",
                severity="CRITICAL",
                sentiment="NEGATIVE",
                confidence_score=0.92,
                source="Office of the US Trade Representative (USTR)",
                affected_sectors="[]",
                affected_tickers="[]",
                event_date=datetime.utcnow(),
            )
        )
        self.db.commit()
        result = repair_seeded_events(self.db, apply=True)
        self.assertEqual(len(result["relabelled_event_ids"]), 1)
        event = self.db.query(MarketIntelligenceEvent).first()
        self.assertEqual(event.source, "SAMPLE_SEED")
        self.assertLessEqual(event.confidence_score, 0.5)

    def test_crewai_status_reports_missing_key(self):
        from backend.app.services import crewai_orchestrator

        original = crewai_orchestrator.GOOGLE_API_KEY
        try:
            crewai_orchestrator.GOOGLE_API_KEY = ""
            status = crewai_orchestrator.crewai_status()
            self.assertFalse(status["ready"])
            self.assertIn("guidance", status)
        finally:
            crewai_orchestrator.GOOGLE_API_KEY = original


if __name__ == "__main__":
    unittest.main()


class Phase3SentimentTests(unittest.TestCase):
    def test_lexicon_fallback_is_labelled(self):
        from backend.app.services.sentiment_service import _lexicon_one

        result = _lexicon_one("Record profit growth beats expectations")
        self.assertEqual(result["method"], "lexicon_fallback")
        self.assertEqual(result["label"], "POSITIVE")

    def test_ticker_sentiment_excludes_sample_and_reports_empty(self):
        from backend.app.services.sentiment_service import ticker_sentiment

        db = make_session()
        result = ticker_sentiment(db, "AAPL")
        self.assertFalse(result["available"])
        self.assertEqual(result["events"], 0)


class Phase4AgentTests(unittest.TestCase):
    def test_evidence_confidence_scales_with_coverage(self):
        from backend.app.services.agents.base_agent import evidence_confidence

        self.assertLess(evidence_confidence(1, 5), evidence_confidence(5, 5))
        self.assertLess(evidence_confidence(5, 5, quality=0.5), evidence_confidence(5, 5))

    def test_consensus_penalises_disagreement_and_failure(self):
        from backend.app.services.agents.base_agent import AgentResult
        from backend.app.services.agents.orchestrator_agent import _consensus

        def result(agent_id, score, status="COMPLETED"):
            return AgentResult(
                agent_id=agent_id, agent_name=agent_id, status=status,
                confidence_score=0.9,
                data={"scorecard": {"composite_financial_score": score}},
            )

        agree = _consensus([result("A", 80), result("B", 82)], 0.8)
        disagree = _consensus([result("A", 95), result("B", 5)], 0.8)
        failed = _consensus([result("A", 80), result("B", 82, "FAILED")], 0.8)
        self.assertLess(disagree["adjusted_confidence"], agree["adjusted_confidence"])
        self.assertLess(failed["adjusted_confidence"], agree["adjusted_confidence"])
        self.assertEqual(failed["failed_agents"], ["B"])


class Phase5MonteCarloTests(unittest.TestCase):
    def test_monte_carlo_seeded_reproducible_and_ordered(self):
        from backend.app.services.monte_carlo import monte_carlo

        db = make_session()
        add_company(db)
        # Quarterly history for the simulation.
        from datetime import date as _date

        comp = db.query(Company).filter(Company.ticker == "AAPL").first()
        for i, rev in enumerate([90e9, 95e9, 92e9, 100e9, 104e9, 101e9]):
            db.add(StructuredMetric(
                company_id=comp.id, ticker="AAPL", period_type="QUARTERLY",
                fiscal_period=f"2025-Q{i + 1}", period_end_date=_date(2025, 3 + i, 28),
                revenue=rev, operating_margin=0.30,
            ))
        db.commit()
        first = monte_carlo(db, "AAPL", quarters=12, paths=2000, seed=42)
        second = monte_carlo(db, "AAPL", quarters=12, paths=2000, seed=42)
        self.assertTrue(first["available"])
        self.assertEqual(first["final_revenue_percentiles"], second["final_revenue_percentiles"])
        pct = first["final_revenue_percentiles"]
        self.assertLess(pct["p5"], pct["p50"])
        self.assertLess(pct["p50"], pct["p95"])
        shocked = monte_carlo(db, "AAPL", quarters=12, paths=2000, seed=42, shock_revenue_pct=-20)
        self.assertLess(shocked["final_revenue_percentiles"]["p50"], pct["p50"])


class Phase6HybridRagTests(unittest.TestCase):
    def test_bm25_and_rrf_rank_keyword_match_first(self):
        from types import SimpleNamespace

        from backend.app.services.rag_service import _apply_hybrid_ranking, _bm25_scores

        def item(text, sim):
            return {
                "chunk": SimpleNamespace(chunk_text=text),
                "meta": {"verification_status": "VERIFIED"},
                "similarity": sim,
                "rank_score": sim,
            }

        items = [
            item("general business overview and outlook", 0.80),
            item("deferred revenue deferred revenue obligations", 0.60),
            item("cash position and liquidity", 0.70),
        ]
        scores = _bm25_scores(items, ["deferred", "revenue"])
        self.assertEqual(max(range(3), key=lambda i: scores[i]), 1)
        _apply_hybrid_ranking(items, ["deferred", "revenue"])
        self.assertIn("bm25_rank", items[0])
        # Keyword-strong chunk must rise above the weakest vector match.
        order = [it["chunk"].chunk_text[:12] for it in items]
        self.assertLess(order.index("deferred rev"), order.index("cash positio"))


class Phase7ExplainabilityTests(unittest.TestCase):
    def test_attribution_sums_and_counterfactual_computed(self):
        from backend.app.services.agents.base_agent import AgentContext
        from backend.app.services.agents.explainability_agent import ExplainabilityAgent

        context = AgentContext(ticker="AAPL", db=None)
        context.set_shared("recommendation", {
            "strategic_stance": "OPTIMIZE_AND_GROW",
            "performance_posture": "OPTIMIZE_AND_GROW",
            "conviction_index": 73.8,
            "component_scores": {
                "financial_performance": 84.1,
                "macroeconomic_climate": 68.0,
                "geopolitical_safety": 51.0,
                "industry_competitiveness": 79.0,
                "forward_projections": 74.7,
            },
        })
        result = ExplainabilityAgent().execute(context)
        self.assertLess(result.data["faithfulness_gap_pts"], 0.15)
        triggers = result.data["counterfactual_triggers"]
        self.assertTrue(any(t["target_direction"] == "UPGRADE_TO_SCALE_AND_REINVEST" for t in triggers))
        upgrade = next(t for t in triggers if t["target_direction"] == "UPGRADE_TO_SCALE_AND_REINVEST")
        self.assertAlmostEqual(upgrade["conviction_change_needed"], 6.2, places=1)
        # No invented margin/ROE defaults in causal text.
        text = " ".join(step["reasoning"] for step in result.data["causal_chain"])
        self.assertIn("unavailable", text)


class Phase9PortfolioTests(unittest.TestCase):
    def test_watchlist_portfolio_and_comparison(self):
        from backend.app.models.portfolio import PortfolioHolding, WatchlistItem
        from backend.app.services.portfolio_service import (
            compare_companies,
            holding_upsert,
            portfolio_summary,
            watchlist_add,
            watchlist_list,
            watchlist_remove,
        )

        db = make_session()
        # Register portfolio tables in the in-memory DB.
        WatchlistItem.__table__.create(db.get_bind(), checkfirst=True)
        PortfolioHolding.__table__.create(db.get_bind(), checkfirst=True)
        add_company(db)
        self.assertTrue(watchlist_add(db, "aapl")["available"])
        self.assertTrue(watchlist_add(db, "AAPL").get("already_present"))
        self.assertEqual(len(watchlist_list(db)), 1)
        self.assertTrue(holding_upsert(db, "AAPL", 60)["available"])
        self.assertTrue(holding_upsert(db, "TSLA", 40)["available"])
        summary = portfolio_summary(db)
        self.assertTrue(summary["weights_sum_to_100"])
        self.assertAlmostEqual(summary["concentration_hhi"], 0.52, places=2)
        comparison = compare_companies(db, ["AAPL", "ZZZZ"])
        self.assertEqual(comparison["companies"][1]["name"], None)
        self.assertTrue(watchlist_remove(db, "AAPL")["available"])


class Phase10PredictionEngineTests(unittest.TestCase):
    def test_multi_model_walk_forward_seasonal_quarterly_and_annual(self):
        from backend.app.models.predictions import ModelRegistry, PredictionRun
        from backend.app.services.prediction_engine import PredictionEngine

        db = make_session()
        PredictionRun.__table__.create(db.get_bind(), checkfirst=True)
        ModelRegistry.__table__.create(db.get_bind(), checkfirst=True)
        company = add_company(db)
        # Add 5 more annual points (total 6 including 2025-FY from add_company) + 8 strongly seasonal quarterly points (Q4 spikes)
        for yr, rev in [(2020, 274e9), (2021, 365e9), (2022, 394e9), (2023, 383e9), (2024, 391e9)]:
            db.add(StructuredMetric(
                company_id=company.id, ticker="AAPL", period_type="ANNUAL",
                fiscal_period=f"{yr}-FY", period_end_date=date(yr, 9, 30),
                revenue=rev, ebitda=rev * 0.34, net_profit=rev * 0.26, operating_cash_flow=rev * 0.29,
            ))
        q_series = [
            (2024, 4, 12, 124e9), (2025, 1, 3, 95e9), (2025, 2, 6, 94e9), (2025, 3, 9, 102e9),
            (2025, 4, 12, 143e9), (2026, 1, 3, 109e9), (2026, 2, 6, 108e9), (2026, 3, 9, 114e9),
        ]
        for yr, q, mo, rev in q_series:
            db.add(StructuredMetric(
                company_id=company.id, ticker="AAPL", period_type="QUARTERLY",
                fiscal_period=f"{yr}-Q{q}", period_end_date=date(yr, mo, 28),
                revenue=rev, ebitda=rev * 0.34, net_profit=rev * 0.26, operating_cash_flow=rev * 0.29,
            ))
        db.commit()

        ann = PredictionEngine.run_prediction(db, "AAPL", "REVENUE", "ANNUAL")
        self.assertEqual(ann["status"], "COMPLETED")
        self.assertEqual(len(ann["models"]), 5)
        self.assertTrue(all(m["status"] == "SUCCESS" for m in ann["models"]))
        self.assertIn("methodology", ann)

        qtr = PredictionEngine.run_prediction(db, "AAPL", "REVENUE", "QUARTERLY")
        self.assertEqual(len(qtr["models"]), 5)
        self.assertTrue(all(m["status"] == "SUCCESS" for m in qtr["models"]))
        best_q = next(m for m in qtr["models"] if m["is_best"])
        self.assertIsNotNone(best_q["theil_u"])
        self.assertLess(best_q["theil_u"], 1.0)
        q4_2026 = qtr["forecasts"][qtr["best_model"]][0]
        q1_2027 = qtr["forecasts"][qtr["best_model"]][1]
        self.assertGreater(q4_2026["value"], q1_2027["value"])
        self.assertLess(q4_2026["lower"], q4_2026["value"])
        self.assertGreater(q4_2026["upper"], q4_2026["value"])
