import os
import tempfile
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.database import Base
from backend.app.models.company import Company
from backend.app.models.market_intelligence import MarketIntelligenceEvent
from backend.app.services.data_integration import FREDConnector, GDELTConnector, SECConnector
from backend.app.services.market_intelligence import MarketIntelligenceService


class DataIntegrationTests(unittest.TestCase):
    def test_sec_submissions_provenance(self):
        def fetch(url, **kwargs):
            if "company_tickers" in url:
                return {"0": {"ticker": "AAPL", "cik_str": 320193}}
            return {"name": "Apple Inc.", "filings": {"recent": {
                "accessionNumber": ["0000320193-24-000123"],
                "form": ["10-K"], "filingDate": ["2024-11-01"],
                "reportDate": ["2024-09-28"], "primaryDocument": ["aapl.htm"],
            }}}
        result = SECConnector(fetch).submissions("AAPL")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["filings"][0]["form"], "10-K")
        self.assertIn("retrieved_at", result["filings"][0]["provenance"])

    def test_sec_company_facts_extracts_concepts(self):
        def fetch(url, **kwargs):
            if "company_tickers" in url:
                return {"0": {"ticker": "AAPL", "cik_str": 320193}}
            return {"entityName": "Apple Inc.", "facts": {"us-gaap": {
                "NetIncomeLoss": {"units": {"USD": [{
                    "val": 123, "end": "2024-09-28", "fy": 2024, "fp": "FY",
                    "form": "10-K", "filed": "2024-11-01", "accn": "abc",
                }]}},
            }}}
        result = SECConnector(fetch).company_facts("AAPL")
        self.assertEqual(result["concepts"]["NetIncome"][0]["value"], 123)
        self.assertEqual(result["concepts"]["NetIncome"][0]["currency"], "USD")

    def test_fred_csv_fallback_is_labelled(self):
        connector = FREDConnector(text_fetcher=lambda url, **kw: "observation_date,FEDFUNDS\n2024-01-01,5.33\n")
        result = connector.observations("FEDFUNDS")
        self.assertEqual(result["method"], "fredgraph CSV fallback")
        self.assertEqual(result["observations"][0]["value"], 5.33)

    def test_gdelt_articles_carry_provenance(self):
        connector = GDELTConnector(lambda url, **kw: {"articles": [{
            "title": "Apple event", "url": "https://example.com/a",
            "domain": "example.com", "seendate": "20241215T120000Z",
        }]})
        result = connector.search("Apple")
        self.assertEqual(result["articles"][0]["provenance"]["source"], "GDELT DOC API")
        self.assertIn("Discovery source only", result["limitations"][0])

    def test_market_intelligence_fred_batch_and_rss_sync_dedup(self):
        csv_body = "observation_date,VAL\n" + "\n".join(
            f"2025-{m:02d}-01,{100 + m}" for m in range(1, 13)
        ) + "\n2026-01-01,115\n2026-02-01,116\n"
        rss_body = (
            b"<rss><channel>"
            b"<item><title>Apple launches new chip</title><description>Supply chain expansion</description><link>https://example.com/1</link></item>"
            b"<item><title>Apple launches new chip</title><description>Duplicate headline</description><link>https://example.com/dup</link></item>"
            b"</channel></rss>"
        )

        class FakeResp:
            def __init__(self, text=None, content=b""):
                self.text = text or ""
                self.content = content

            def raise_for_status(self):
                return None

        def fake_get(url, **kwargs):
            if "fred.stlouisfed.org" in url:
                return FakeResp(text=csv_body)
            return FakeResp(content=rss_body)

        with patch("requests.get", side_effect=fake_get):
            fred = MarketIntelligenceService._fred_batch(MarketIntelligenceService.FRED_SERIES)
            self.assertEqual(set(fred.keys()), {"CPI-US-HEADLINE", "CPI-US-CORE", "RATE-FEDFUNDS"})

            with tempfile.TemporaryDirectory() as tmp:
                eng = create_engine(
                    f"sqlite:///{os.path.join(tmp, 'mi.db')}",
                    connect_args={"check_same_thread": False},
                )
                Base.metadata.create_all(eng)
                db = sessionmaker(bind=eng)()
                try:
                    db.add(Company(ticker="AAPL", name="Apple Inc.", sector="Technology"))
                    db.commit()
                    collected = MarketIntelligenceService.collect_live_market_news(db)
                    self.assertEqual(collected, 1)
                    rows = db.query(MarketIntelligenceEvent).all()
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0].source, "Yahoo Finance RSS")
                finally:
                    db.close()
                    eng.dispose()


if __name__ == "__main__":
    unittest.main()
