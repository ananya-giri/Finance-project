import unittest

from backend.app.services.data_integration import FREDConnector, GDELTConnector, SECConnector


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


if __name__ == "__main__":
    unittest.main()
