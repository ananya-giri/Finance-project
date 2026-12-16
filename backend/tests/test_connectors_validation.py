"""Connector / ingestion validation tests (Subham workstream item 8, 2026-12-16).

Fixture/mock verification only: no live provider calls, no production DB.
Pins the honesty contract: provider failure, timeout, 429, empty or
malformed payloads return explicit unavailable states and never fabricate
articles, prices, observations, metadata or dates.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd
import requests
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.database import Base
from backend.app.models import (  # noqa: F401  (register tables)
    company,
    financial_statement,
    market_intelligence,
    structured_metrics,
    update_log,
)
from backend.app.models.company import Company
from backend.app.models.financial_statement import FinancialStatement
from backend.app.models.market_intelligence import EconomicIndicator, MarketIntelligenceEvent
from backend.app.models.update_log import UpdateLog
from backend.app.services import data_integration as di
from backend.app.services import historical_ingestion as hi
from backend.app.services import market_intelligence as mi
from backend.app.services import repair_service as rs


def make_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine)()


class FakeResponse:
    def __init__(self, status_code=200, payload=None, text="", json_error=False):
        self.status_code = status_code
        self._payload = payload
        self.text = text
        self._json_error = json_error

    def json(self):
        if self._json_error:
            raise ValueError("No JSON object could be decoded")
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error", response=self)


class FakeSession:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def get(self, url, headers=None, timeout=None):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class FetchLayerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        patcher = mock.patch.object(di, "CACHE_DIR", Path(self.tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_429_is_not_retried_and_api_key_is_redacted(self):
        session = FakeSession([FakeResponse(429), FakeResponse(200, {"ok": True})])
        with self.assertRaises(RuntimeError) as ctx:
            di.fetch_json("https://api.example.test/x?api_key=SECRET123&y=1",
                          session=session, retries=3)
        self.assertEqual(session.calls, 1)
        self.assertIn("429", str(ctx.exception))
        self.assertNotIn("SECRET123", str(ctx.exception))

    def test_404_is_not_retried(self):
        session = FakeSession([FakeResponse(404), FakeResponse(200, {})])
        with self.assertRaises(RuntimeError):
            di.fetch_text("https://stooq.example.test/q", session=session, retries=3)
        self.assertEqual(session.calls, 1)

    def test_timeout_retries_then_raises(self):
        session = FakeSession([requests.Timeout("slow")] * 3)
        with mock.patch.object(di.time, "sleep", lambda *_: None):
            with self.assertRaises(RuntimeError):
                di.fetch_json("https://api.example.test/x", session=session, retries=3)
        self.assertEqual(session.calls, 3)

    def test_500_then_success(self):
        session = FakeSession([FakeResponse(500), FakeResponse(200, {"ok": 1})])
        with mock.patch.object(di.time, "sleep", lambda *_: None):
            self.assertEqual(
                di.fetch_json("https://api.example.test/x", session=session), {"ok": 1})

    def test_malformed_json_is_not_retried(self):
        session = FakeSession([FakeResponse(200, json_error=True),
                               FakeResponse(200, {"ok": 1})])
        with self.assertRaises(RuntimeError) as ctx:
            di.fetch_json("https://api.example.test/x", session=session, retries=3)
        self.assertEqual(session.calls, 1)
        self.assertIn("malformed", str(ctx.exception))

    def test_cache_hit_reports_original_retrieval_time(self):
        session = FakeSession([FakeResponse(200, {"v": 1})])
        value, retrieved_at, from_cache = di.fetch_json_with_meta(
            "https://api.example.test/cached", session=session)
        self.assertFalse(from_cache)
        # Second call must not touch the network and must report the
        # original retrieval time, not "now".
        value2, retrieved_at2, from_cache2 = di.fetch_json_with_meta(
            "https://api.example.test/cached", session=FakeSession([]))
        self.assertTrue(from_cache2)
        self.assertEqual(retrieved_at, retrieved_at2)
        self.assertEqual(value, value2)


def sec_fetcher(submissions=None, facts=None, tickers=None):
    def fetch(url, **kwargs):
        if "company_tickers" in url:
            return tickers if tickers is not None else {
                "0": {"ticker": "AAPL", "cik_str": 320193}}
        if "submissions" in url:
            return submissions
        return facts
    return fetch


class SECConnectorTests(unittest.TestCase):
    def test_fetcher_failure_is_unavailable_not_exception(self):
        def boom(url, **kwargs):
            raise RuntimeError("GET failed: HTTP 429 (not retried)")
        result = di.SECConnector(boom).company_facts("AAPL")
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["concepts"], {})
        result = di.SECConnector(boom).submissions("AAPL")
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["filings"], [])

    def test_malformed_payloads_are_unavailable(self):
        result = di.SECConnector(sec_fetcher(facts={"nope": 1})).company_facts("AAPL")
        self.assertEqual(result["status"], "unavailable")
        result = di.SECConnector(sec_fetcher(submissions=["not", "a", "dict"])).submissions("AAPL")
        self.assertEqual(result["status"], "unavailable")

    def test_submissions_short_columns_and_as_of_cutoff(self):
        submissions = {"name": "Apple Inc.", "filings": {"recent": {
            "accessionNumber": ["0000320193-24-000123", "0000320193-23-000106"],
            "form": ["10-K"],  # shorter than accessionNumber: must not crash
            "filingDate": ["2024-11-01", "2023-11-03"],
            "reportDate": ["2024-09-28", "2023-09-30"],
            "primaryDocument": ["a.htm"],
        }}}
        result = di.SECConnector(sec_fetcher(submissions=submissions)).submissions("AAPL")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(result["filings"]), 2)
        self.assertIsNone(result["filings"][1]["form"])
        cut = di.SECConnector(sec_fetcher(submissions=submissions)).submissions(
            "AAPL", as_of="2024-01-01")
        self.assertEqual([f["filing_date"] for f in cut["filings"]], ["2023-11-03"])

    def _facts(self):
        # Same FY2021 period reported in the 2021 10-K and again as a
        # comparative in the 2022 10-K, plus a quarter and a YTD value.
        revenue = [
            {"start": "2020-09-27", "end": "2021-09-25", "val": 365817000000,
             "fy": 2021, "fp": "FY", "form": "10-K", "filed": "2021-10-29",
             "accn": "0000320193-21-000105"},
            {"start": "2020-09-27", "end": "2021-09-25", "val": 365817000000,
             "fy": 2022, "fp": "FY", "form": "10-K", "filed": "2022-10-28",
             "accn": "0000320193-22-000108"},
            {"start": "2026-03-29", "end": "2026-06-27", "val": 109417000000,
             "fy": 2026, "fp": "Q3", "form": "10-Q", "filed": "2026-07-31",
             "accn": "q3"},
            {"start": "2025-09-28", "end": "2026-06-27", "val": 364357000000,
             "fy": 2026, "fp": "Q3", "form": "10-Q", "filed": "2026-07-31",
             "accn": "q3"},
            {"start": "2999-01-01", "end": "2999-12-31", "val": 1,
             "fy": 2999, "fp": "FY", "form": "10-K", "filed": "2999-01-01",
             "accn": "future"},
            {"start": "2020-09-27", "end": "2021-09-25", "val": "not-a-number",
             "fy": 2021, "fp": "FY", "form": "10-K", "filed": "2021-10-29",
             "accn": "bad"},
        ]
        return {"entityName": "Apple Inc.", "facts": {"us-gaap": {
            "RevenueFromContractWithCustomerExcludingAssessedTax":
                {"units": {"USD": revenue}},
            "Assets": {"units": {"USD": [
                {"end": "2026-06-27", "val": 383266000000, "fy": 2026,
                 "fp": "Q3", "form": "10-Q", "filed": "2026-07-31",
                 "accn": "q3"}]}},
        }}}

    def test_company_facts_dedupes_and_labels_durations(self):
        result = di.SECConnector(sec_fetcher(facts=self._facts())).company_facts("AAPL")
        self.assertEqual(result["status"], "ok")
        records = result["concepts"]["Revenue"]
        fy2021 = [r for r in records if r["period_end"] == "2021-09-25"]
        self.assertEqual(len(fy2021), 1)  # comparative deduplicated
        self.assertEqual(fy2021[0]["value"], 365817000000)
        self.assertEqual(fy2021[0]["period_start"], "2020-09-27")
        self.assertEqual(fy2021[0]["period_kind"], "annual")
        self.assertEqual(fy2021[0]["accession_number"], "0000320193-22-000108")
        kinds = {(r["period_end"], r["period_kind"]) for r in records}
        self.assertIn(("2026-06-27", "quarter"), kinds)
        self.assertIn(("2026-06-27", "year_to_date"), kinds)
        self.assertFalse(any(r["period_end"] == "2999-12-31" for r in records))
        self.assertEqual(result["concepts"]["Assets"][0]["period_kind"], "instant")
        self.assertGreaterEqual(result["dropped_malformed_records"], 1)

    def test_company_facts_as_of_keeps_version_public_at_cutoff(self):
        result = di.SECConnector(sec_fetcher(facts=self._facts())).company_facts(
            "AAPL", as_of="2022-01-01")
        records = result["concepts"]["Revenue"]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["accession_number"], "0000320193-21-000105")
        self.assertEqual(records[0]["filed_date"], "2021-10-29")


class FREDConnectorTests(unittest.TestCase):
    def test_missing_key_csv_fallback_labelled_and_missing_kept_missing(self):
        csv_text = ("observation_date,FEDFUNDS\n2026-09-01,3.75\n"
                    "2026-10-01,.\n2026-11-01,3.88\n2999-01-01,9.99\n")
        with mock.patch.dict(os.environ, {}, clear=True):
            result = di.FREDConnector(
                text_fetcher=lambda url, **kw: csv_text).observations("FEDFUNDS")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["method"], "fredgraph CSV fallback")
        self.assertEqual([(o["date"], o["value"]) for o in result["observations"]],
                         [("2026-11-01", 3.88), ("2026-10-01", None),
                          ("2026-09-01", 3.75)])
        self.assertIn("no API key", result["observations"][0]["provenance"]["source"])

    def test_empty_and_malformed_csv_are_unavailable(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            empty = di.FREDConnector(
                text_fetcher=lambda url, **kw: "observation_date,FEDFUNDS\n"
            ).observations("FEDFUNDS")
            malformed = di.FREDConnector(
                text_fetcher=lambda url, **kw: "observation_date,FEDFUNDS\n2026-11-01,abc\n"
            ).observations("FEDFUNDS")
        self.assertEqual(empty["status"], "unavailable")
        self.assertEqual(empty["observations"], [])
        self.assertEqual(malformed["status"], "unavailable")
        self.assertEqual(malformed["dropped_malformed_records"], 1)

    def test_limit_zero_does_not_return_everything(self):
        rows = "\n".join(f"2026-{m:02d}-01,{m}.0" for m in range(1, 13))
        with mock.patch.dict(os.environ, {}, clear=True):
            result = di.FREDConnector(
                text_fetcher=lambda url, **kw: f"observation_date,FEDFUNDS\n{rows}\n"
            ).observations("FEDFUNDS", limit=0)
        self.assertEqual(len(result["observations"]), 1)

    def test_api_key_failure_does_not_silently_fall_back_or_leak_key(self):
        def json_boom(url, **kwargs):
            raise RuntimeError("GET https://api.stlouisfed.org/x?api_key=REDACTED "
                               "failed with HTTP 429 (not retried)")

        def text_must_not_be_called(url, **kwargs):
            raise AssertionError("CSV fallback must not mask an API failure")

        with mock.patch.dict(os.environ, {"FRED_API_KEY": "SECRET123"}):
            result = di.FREDConnector(json_fetcher=json_boom,
                                      text_fetcher=text_must_not_be_called
                                      ).observations("FEDFUNDS")
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["method"], "FRED API")
        self.assertNotIn("SECRET123", result["reason"])


class GDELTConnectorTests(unittest.TestCase):
    def test_provider_failure_returns_no_fabricated_articles(self):
        def boom(url, **kwargs):
            raise RuntimeError("GET failed with HTTP 429 (not retried)")
        result = di.GDELTConnector(boom).search("Apple earnings")
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["articles"], [])

    def test_malformed_payload_is_unavailable(self):
        result = di.GDELTConnector(lambda url, **kw: {"articles": "nope"}).search("x")
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["articles"], [])

    def test_empty_future_and_duplicate_articles(self):
        payload = {"articles": [
            {"title": "Real", "url": "https://example.com/a",
             "domain": "example.com", "seendate": "20261215T120000Z"},
            {"title": "Dupe", "url": "https://example.com/a",
             "domain": "example.com", "seendate": "20261215T120000Z"},
            {"title": "Future", "url": "https://example.com/b",
             "domain": "example.com", "seendate": "29990101T000000Z"},
            {"title": None, "url": "https://example.com/c"},
        ]}
        result = di.GDELTConnector(lambda url, **kw: payload).search("Apple")
        self.assertEqual(result["status"], "ok")
        self.assertEqual([a["title"] for a in result["articles"]], ["Real"])
        empty = di.GDELTConnector(lambda url, **kw: {"articles": []}).search("Apple")
        self.assertEqual(empty["status"], "ok")
        self.assertEqual(empty["articles"], [])
        self.assertTrue(any("No matching" in note for note in empty["limitations"]))


class StooqConnectorTests(unittest.TestCase):
    def test_failure_and_all_malformed_are_unavailable(self):
        def boom(url, **kwargs):
            raise RuntimeError("GET failed with HTTP 404 (not retried)")
        result = di.MarketPriceConnector(text_fetcher=boom).daily_prices("AAPL")
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["prices"], [])
        result = di.MarketPriceConnector(
            text_fetcher=lambda url, **kw: "No data\n").daily_prices("AAPL")
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["prices"], [])

    def test_malformed_rows_dropped_and_counted_future_dropped(self):
        csv_text = ("Date,Open,High,Low,Close,Volume\n"
                    "2026-12-15,1,2,0.5,1.5,1000\n"
                    "2026-12-14,bad,2,0.5,1.4,900\n"
                    "2999-01-01,1,2,0.5,9.9,1000\n")
        result = di.MarketPriceConnector(
            text_fetcher=lambda url, **kw: csv_text).daily_prices("AAPL", limit=0)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(result["prices"]), 1)
        self.assertEqual(result["prices"][0]["date"], "2026-12-15")
        self.assertEqual(result["dropped_malformed_records"], 1)


class ConnectorStatusTests(unittest.TestCase):
    def test_configured_is_not_claimed_live_verified(self):
        status = di.connector_status()
        for entry in status["connectors"].values():
            self.assertFalse(entry["live_verified_by_this_endpoint"])


class FakeYFTicker:
    def __init__(self, info=None, frames=None, info_error=None):
        self._info = info or {}
        self._frames = frames or {}
        self._info_error = info_error

    @property
    def info(self):
        if self._info_error:
            raise self._info_error
        return self._info

    def __getattr__(self, name):
        return self._frames.get(name, pd.DataFrame())


class HistoricalIngestionTests(unittest.TestCase):
    def test_total_provider_failure_creates_nothing_and_reports_unavailable(self):
        db = make_session()
        fake = FakeYFTicker(info_error=RuntimeError("429 Too Many Requests"))
        with mock.patch.object(hi.yf, "Ticker", return_value=fake):
            result = hi.HistoricalIngestionService.ingest_company_history(db, "ZZZZ")
        self.assertEqual(result["status"], "UNAVAILABLE")
        self.assertEqual(result["statements_ingested"], 0)
        self.assertIsNone(db.query(Company).filter_by(ticker="ZZZZ").first())
        log = db.query(UpdateLog).one()
        self.assertEqual(log.status, "UNAVAILABLE")

    def test_failure_preserves_existing_company_metadata(self):
        db = make_session()
        db.add(Company(ticker="TCS", name="Tata Consultancy Services",
                       sector="Technology", industry="IT Services",
                       country="India", currency="INR"))
        db.commit()
        fake = FakeYFTicker(info_error=RuntimeError("429"))
        with mock.patch.object(hi.yf, "Ticker", return_value=fake):
            result = hi.HistoricalIngestionService.ingest_company_history(db, "TCS")
        self.assertEqual(result["status"], "UNAVAILABLE")
        company = db.query(Company).filter_by(ticker="TCS").one()
        self.assertEqual(company.name, "Tata Consultancy Services")
        self.assertEqual(company.country, "India")
        self.assertEqual(company.currency, "INR")

    def test_missing_info_stores_no_invented_metadata(self):
        db = make_session()
        frame = pd.DataFrame(
            {"2025-09-30": [100.0, 20.0]},
            index=["Total Revenue", "Net Income"])
        frame.columns = pd.to_datetime(frame.columns)
        fake = FakeYFTicker(info={}, frames={"income_stmt": frame})
        with mock.patch.object(hi.yf, "Ticker", return_value=fake):
            result = hi.HistoricalIngestionService.ingest_company_history(db, "ZZZZ")
        self.assertEqual(result["status"], "SUCCESS")
        company = db.query(Company).filter_by(ticker="ZZZZ").one()
        self.assertEqual(company.name, "ZZZZ")  # identifier, not "ZZZZ Corp"
        self.assertIsNone(company.sector)
        self.assertIsNone(company.industry)
        self.assertIsNone(company.country)
        self.assertIsNone(company.currency)
        statement = db.query(FinancialStatement).one()
        self.assertEqual(statement.source, "YFINANCE")
        self.assertIsNone(statement.currency)


class MarketIntelligenceTests(unittest.TestCase):
    def test_fred_yoy_aligns_by_date_not_row_offset(self):
        # 2025-11 missing: row-offset YoY would compare 2026-11 against
        # 2025-10; date-aligned YoY must use the latest month with a prior.
        rows = ["observation_date,CPIAUCSL"]
        values = {}
        for year in (2024, 2025, 2026):
            for month in range(1, 13):
                if (year, month) > (2026, 11):
                    continue
                values[(year, month)] = 100.0 + (year - 2024) * 12 + month
        del values[(2025, 11)]
        for (year, month), value in sorted(values.items()):
            rows.append(f"{year}-{month:02d}-01,{value}")
        response = FakeResponse(200, text="\n".join(rows))
        with mock.patch("requests.get", return_value=response):
            result = mi.MarketIntelligenceService._fred_value("CPIAUCSL", "yoy")
        # Latest computable YoY is 2026-10 vs 2025-10.
        expected = round((values[(2026, 10)] / values[(2025, 10)] - 1) * 100, 4)
        self.assertEqual(result[0], expected)
        self.assertEqual(result[3], "2026-10-01")

    def test_classify_no_match_is_unclassified_with_zero_confidence(self):
        with mock.patch(
                "backend.app.services.sentiment_service.analyse_one",
                return_value={"label": "NEUTRAL", "score_0_1": 0.5,
                              "method": "lexicon_fallback", "confidence": 0.5}):
            result = mi.MarketIntelligenceService.classify_external_event(
                "The quarterly picnic was pleasant.")
        self.assertEqual(result["impact_category"], "UNCLASSIFIED")
        self.assertEqual(result["confidence_score"], 0.0)
        self.assertEqual(result["confidence_method"],
                         "keyword_count_heuristic_uncalibrated")

    def test_seed_events_have_no_invented_date_or_confidence(self):
        db = make_session()
        with mock.patch.object(mi, "ALLOW_SAMPLE_EVENTS", True):
            mi.MarketIntelligenceService.seed_initial_events_if_empty(db)
        events = db.query(MarketIntelligenceEvent).all()
        self.assertTrue(events)
        for event in events:
            self.assertEqual(event.source, "SAMPLE_SEED")
            self.assertIsNone(event.event_date)
            self.assertEqual(event.confidence_score, 0.0)

    def test_rss_items_without_pubdate_are_skipped_not_dated_now(self):
        db = make_session()
        rss = """<?xml version="1.0"?><rss><channel>
        <item><title>No date story</title><link>https://example.com/1</link></item>
        <item><title>Future story</title><link>https://example.com/2</link>
        <pubDate>Wed, 01 Jan 2999 00:00:00 GMT</pubDate></item>
        </channel></rss>"""
        with mock.patch("requests.get",
                        return_value=FakeResponse(200, text=rss)) as get:
            get.return_value.content = rss.encode()
            collected = mi.MarketIntelligenceService.collect_live_market_news(db)
        self.assertEqual(collected, 0)
        self.assertEqual(db.query(MarketIntelligenceEvent).count(), 0)

    def test_collect_indicators_no_invented_change_values(self):
        db = make_session()
        service = mi.MarketIntelligenceService
        with mock.patch.object(service, "_fred_value",
                               return_value=(3.88, 3.88, [3.88], "2026-11-01")), \
                mock.patch.object(service, "_yfinance_batch", side_effect=[
                    {"^GSPC": (100.0, 90.0, [90.0, 100.0], [90.0, 100.0],
                               "2026-12-15")},
                    {"XLK": (50.0, 49.0, [49.0, 50.0], [40.0, 50.0],
                             "2026-12-15")},
                ]):
            result = service.collect_all_indicators(db)
        self.assertEqual(result["status"], "PARTIAL")
        self.assertIn("CPI-EU-HICP", result["indicators_unavailable"])
        self.assertIn("RATE-ECB", result["indicators_unavailable"])
        fred = db.query(EconomicIndicator).filter_by(symbol="RATE-FEDFUNDS").one()
        self.assertIsNone(fred.change_24h)  # monthly value, not a 24h move
        self.assertIn("obs 2026-11-01", fred.source)
        proxy = db.query(EconomicIndicator).filter_by(symbol="GROWTH-TECH").one()
        self.assertEqual(proxy.current_value, 25.0)
        self.assertIsNone(proxy.previous_value)
        self.assertIsNone(proxy.change_24h)
        self.assertIn("proxy", proxy.source)


class RepairServiceTests(unittest.TestCase):
    def test_unparseable_report_date_is_not_replaced_with_today(self):
        db = make_session()
        submissions = {"filings": {"recent": {
            "form": ["10-K"], "accessionNumber": ["0000320193-24-000123"],
            "filingDate": ["2024-11-01"], "reportDate": ["not-a-date"],
            "primaryDocument": ["aapl.htm"]}}}
        responses = [FakeResponse(200, payload=submissions),
                     FakeResponse(200, text="<html>filing</html>")]
        with mock.patch.object(rs.requests, "get", side_effect=responses):
            result = rs.ingest_latest_sec_filing(db, "AAPL")
        self.assertEqual(result["status"], "FAILED")
        self.assertIn("report date", result["message"])


if __name__ == "__main__":
    unittest.main()
