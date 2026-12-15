import unittest
from concurrent.futures import ThreadPoolExecutor
from backend.app.services.data_integration import MarketPriceConnector
from backend.app.services.evidence_agents import EvidenceSupervisor
from backend.tests.test_evidence_agents import FakeFRED, FakeGDELT, FakeMarket, FakeSEC

class ChecklistCompletionTests(unittest.TestCase):
    def test_market_price_connector_parses_stooq_csv(self):
        connector=MarketPriceConnector(text_fetcher=lambda url,**kw:"Date,Open,High,Low,Close,Volume\n2024-01-02,1,2,0.5,1.5,1000\n")
        result=connector.daily_prices("AAPL")
        self.assertEqual(result["status"],"ok")
        self.assertEqual(result["prices"][0]["close"],1.5)
        self.assertIn("not a licensed",result["limitations"][0])

    def test_rag_isolation_and_concurrent_tickers(self):
        def rag(ticker,query):
            return {"citations":[{"document_id":1,"ticker":ticker,"source_url":"u"}]}
        supervisor=EvidenceSupervisor(sec=FakeSEC(),fred=FakeFRED(),gdelt=FakeGDELT(),market=FakeMarket(),rag_search=rag)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda t: supervisor.run(t),["AAPL","MSFT"]))
        for result in results:
            self.assertEqual(result["validation_errors"],{})
            rag_agent=[a for a in result["agents"] if a["agent"]=="document_rag"][0]
            self.assertEqual(rag_agent["results"]["citations"][0]["ticker"],result["ticker"])

    def test_live_feature_builder_completeness(self):
        supervisor=EvidenceSupervisor(sec=FakeSEC(),fred=FakeFRED(),gdelt=FakeGDELT(),market=FakeMarket(),rag_search=lambda t,q:{"citations":[]})
        features,meta=supervisor.build_live_features("AAPL")
        self.assertEqual(meta["total"],47)
        self.assertGreater(meta["completeness"],0.35)
        self.assertEqual(features["Revenue"],100)

if __name__=="__main__": unittest.main()
