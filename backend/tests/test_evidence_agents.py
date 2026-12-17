import unittest
from backend.app.services.evidence_agents import EvidenceSupervisor, validate_agent_output

class FakeSEC:
    def company_facts(self,ticker,limit_per_concept=4):
        def rec(v): return [{"value":v,"filed_date":"2024-11-01","provenance":{"source":"SEC","source_id":"x","source_url":"u","retrieved_at":"t","connector_version":"v"}}]
        return {"status":"ok","entity_name":"Apple","concepts":{"Revenue":rec(100),"NetIncome":rec(20),"Assets":rec(200),"Liabilities":rec(50),"Equity":rec(150),"OperatingCashFlow":rec(25),"GrossProfit":rec(40),"OperatingIncome":rec(30),"CurrentAssets":rec(80),"CurrentLiabilities":rec(40),"CostOfRevenue":rec(60)}}
    def submissions(self,ticker,limit=5): return {"status":"ok","filings":[]}
class FakeFRED:
    def observations(self,series_id,limit=3):
        return {"status":"ok","freshness":"2024-01-01","observations":[{"date":"2024-01-01","value":1,"provenance":{"source":"FRED","source_id":series_id,"source_url":"u","retrieved_at":"t","connector_version":"v"}}]}
class FakeMarket:
    def daily_prices(self,ticker,limit=30):
        return {"status":"ok","freshness":"2024-01-02","prices":[{"date":"2024-01-02","close":100,"provenance":{"source":"Stooq","source_id":ticker,"source_url":"u","retrieved_at":"t","connector_version":"v"}}],"limitations":[]}
class FakeGDELT:
    def search(self,query,limit=10,timespan="7d"):
        return {"status":"unavailable","reason":"rate limited","limitations":["no fabricated events"]}

class EvidenceAgentTests(unittest.TestCase):
    def test_supervisor_contracts_and_abstention_without_features(self):
        result=EvidenceSupervisor(sec=FakeSEC(),fred=FakeFRED(),gdelt=FakeGDELT(),market=FakeMarket(),rag_search=lambda ticker,query: {"citations":[]}).run("AAPL")
        self.assertEqual(len(result["agents"]),9)
        self.assertEqual(result["validation_errors"],{})
        for output in result["agents"]:
            self.assertEqual(validate_agent_output(output),[])
        self.assertIn(result["recommendation"]["results"]["stance"],
                      {"INSUFFICIENT_EVIDENCE", "SCALE_AND_REINVEST", "OPTIMIZE_AND_STABILIZE", "RISK_MITIGATION_PRIORITY"})
        news=[a for a in result["agents"] if a["agent"]=="news_event"][0]
        self.assertEqual(news["status"],"unavailable")

if __name__=="__main__": unittest.main()
