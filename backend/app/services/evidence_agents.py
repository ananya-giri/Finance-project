"""Roadmap Phase 4 evidence-weighted multi-agent supervisor.

This layer wraps real connectors/services in strict contracts. It does not
replace the legacy orchestrator yet. Confidence, evidence quality, data
completeness and prediction uncertainty are separate fields; recommendation
may abstain when evidence is insufficient.
"""
from __future__ import annotations

import csv
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from backend.app.services.data_integration import FREDConnector, GDELTConnector, MarketPriceConnector, SECConnector
from backend.app.services.phase3_inference import phase3_model_status, predict_phase3

SCHEMA_VERSION = "evidence-agent-v1"
ROOT = Path(__file__).resolve().parents[3]


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def agent_output(agent: str, ticker: str, status: str, *, signal: float | None = None,
                 evidence_quality: float = 0.0, completeness: float = 0.0,
                 uncertainty: float | None = None, freshness: str | None = None,
                 sources: list[dict] | None = None, results: dict | None = None,
                 limitations: list[str] | None = None, error: str | None = None) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "agent": agent,
        "ticker": ticker.upper(),
        "status": status,
        "signal": signal,  # -1 bearish .. +1 bullish, None when not directional
        "evidence_quality": round(max(0.0, min(1.0, evidence_quality)), 4),
        "data_completeness": round(max(0.0, min(1.0, completeness)), 4),
        "prediction_uncertainty": uncertainty,
        "data_freshness": freshness,
        "source_references": sources or [],
        "results": results or {},
        "limitations": limitations or [],
        "error": error,
        "completed_at": now(),
    }


def validate_agent_output(payload: dict) -> list[str]:
    required = ["schema_version", "agent", "ticker", "status", "signal",
                "evidence_quality", "data_completeness", "prediction_uncertainty",
                "data_freshness", "source_references", "results", "limitations",
                "error", "completed_at"]
    errors = [f"missing:{field}" for field in required if field not in payload]
    if payload.get("schema_version") != SCHEMA_VERSION:
        errors.append("schema_version_mismatch")
    for field in ["evidence_quality", "data_completeness"]:
        value = payload.get(field)
        if not isinstance(value, (int, float)) or not 0 <= value <= 1:
            errors.append(f"invalid:{field}")
    signal = payload.get("signal")
    if signal is not None and not -1 <= signal <= 1:
        errors.append("invalid:signal")
    return errors


class EvidenceSupervisor:
    def __init__(self, sec=None, fred=None, gdelt=None, rag_search: Callable | None = None,
                 market=None, timeout_seconds: float = 45.0):
        self.sec = sec or SECConnector()
        self.fred = fred or FREDConnector()
        self.gdelt = gdelt or GDELTConnector()
        self.market = market or MarketPriceConnector()
        self.rag_search = rag_search or self._default_rag_search
        self.timeout_seconds = timeout_seconds

    @staticmethod
    def _default_rag_search(ticker: str, query: str) -> dict:
        from backend.app.database import SessionLocal
        from backend.app.services.rag_service import RAGService
        db = SessionLocal()
        try:
            result = RAGService.search_evidence(db=db, query=query, ticker=ticker, top_k=5)
            citations = []
            for item in result.get("evidence", []):
                citations.append({
                    "document_id": item.get("document_id"),
                    "ticker": item.get("ticker", ticker),
                    "title": item.get("document_title") or item.get("file_name"),
                    "snippet": item.get("chunk_text") or item.get("snippet"),
                    "similarity": item.get("similarity_score") or item.get("similarity"),
                    "source_url": item.get("source_url", ""),
                })
            return {"citations": citations, "results_count": result.get("results_count", len(citations))}
        finally:
            db.close()

    def financial_data_agent(self, ticker: str) -> dict:
        facts = self.sec.company_facts(ticker, limit_per_concept=4)
        submissions = self.sec.submissions(ticker, limit=5)
        if facts.get("status") != "ok":
            return agent_output("financial_data", ticker, "unavailable",
                                limitations=["SEC Company Facts unavailable"], error=str(facts))
        concepts = facts.get("concepts", {})
        present = sum(1 for values in concepts.values() if values)
        sources = []
        freshness = None
        for values in concepts.values():
            if values:
                sources.append(values[0]["provenance"])
                freshness = max(filter(None, [freshness, values[0].get("filed_date")]), default=None)
        return agent_output(
            "financial_data", ticker, "ok", evidence_quality=0.95,
            completeness=present / max(1, len(concepts)), freshness=freshness,
            sources=sources,
            results={"entity_name": facts.get("entity_name"), "concepts": concepts,
                     "recent_filings": submissions.get("filings", [])},
            limitations=["SEC values may include restatements; filed_date is availability evidence"])

    def market_data_agent(self, ticker: str) -> dict:
        series = {}
        sources = []
        freshness = None
        for series_id in ["FEDFUNDS", "CPIAUCSL", "SP500"]:
            result = self.fred.observations(series_id, limit=3)
            series[series_id] = result
            if result.get("observations"):
                sources.append(result["observations"][0]["provenance"])
                freshness = max(filter(None, [freshness, result.get("freshness")]), default=None)
        prices = self.market.daily_prices(ticker, limit=30)
        if prices.get("prices"):
            sources.append(prices["prices"][0]["provenance"])
            freshness = max(filter(None, [freshness, prices.get("freshness")]), default=None)
        available = sum(1 for r in series.values() if r.get("status") == "ok") + (1 if prices.get("status") == "ok" else 0)
        return agent_output(
            "market_data", ticker, "ok" if available else "unavailable",
            evidence_quality=0.9 if available else 0.0,
            completeness=available / 4, freshness=freshness, sources=sources,
            results={"series": series, "daily_prices": prices},
            limitations=["Stooq prices are research/demo data, not a licensed institutional feed"])

    def news_event_agent(self, ticker: str, query: str | None = None) -> dict:
        result = self.gdelt.search(query or f"{ticker} earnings", limit=10, timespan="7d")
        if result.get("status") != "ok":
            return agent_output("news_event", ticker, "unavailable",
                                limitations=result.get("limitations", []),
                                error=result.get("reason"))
        articles = result.get("articles", [])
        return agent_output(
            "news_event", ticker, "ok", evidence_quality=0.45,
            completeness=min(1.0, len(articles) / 10), freshness=result.get("freshness"),
            sources=[a["provenance"] for a in articles[:5]],
            results={"articles": articles},
            limitations=["GDELT is discovery only; sentiment/event classification not inferred from headlines alone"])

    def document_rag_agent(self, ticker: str, query: str | None = None) -> dict:
        if self.rag_search is None:
            return agent_output(
                "document_rag", ticker, "unavailable",
                limitations=["RAG search callable not supplied to supervisor; existing RAG endpoint remains separate"])
        result = self.rag_search(ticker, query or f"{ticker} risks revenue outlook")
        citations = result.get("citations", []) if isinstance(result, dict) else []
        return agent_output(
            "document_rag", ticker, "ok" if citations else "insufficient_evidence",
            evidence_quality=0.8 if citations else 0.2,
            completeness=min(1.0, len(citations) / 5),
            sources=[{"source": "FinIntel RAG", "source_id": str(c.get("document_id", "")),
                      "source_url": c.get("source_url", ""), "retrieved_at": now(),
                      "connector_version": SCHEMA_VERSION} for c in citations],
            results={"citations": citations},
            limitations=["Citation entailment is not independently verified"])

    def build_live_features(self, ticker: str) -> tuple[dict, dict]:
        """Build the 47-feature ML row from latest SEC facts + FRED macro."""
        facts = self.sec.company_facts(ticker, limit_per_concept=8)
        concepts = facts.get("concepts", {}) if facts.get("status") == "ok" else {}
        def latest(name, offset=0):
            values = concepts.get(name) or []
            return values[offset].get("value") if len(values) > offset else None
        def fiscal_period():
            values = concepts.get("Revenue") or concepts.get("NetIncome") or []
            if not values:
                return None
            fp = str(values[0].get("fiscal_period") or "")
            return {"Q1": "Q1", "Q2": "Q2", "Q3": "Q3", "FY": "Q4"}.get(fp, fp or None)
        macro = {}
        for series_id in ["FEDFUNDS", "CPIAUCSL", "SP500"]:
            result = self.fred.observations(series_id, limit=13)
            obs = result.get("observations", [])
            macro[series_id] = obs[0].get("value") if obs else None
            if series_id == "CPIAUCSL" and len(obs) > 12 and obs[12].get("value"):
                macro["inflation"] = (obs[0]["value"] / obs[12]["value"] - 1) * 100
        revenue, net_income = latest("Revenue"), latest("NetIncome")
        gross, operating = latest("GrossProfit"), latest("OperatingIncome")
        assets, liabilities, equity = latest("Assets"), latest("Liabilities"), latest("Equity")
        current_assets, current_liabilities = latest("CurrentAssets"), latest("CurrentLiabilities")
        ocf = latest("OperatingCashFlow")
        prev_revenue, prev_net = latest("Revenue", 1), latest("NetIncome", 1)
        features = {
            "Fiscal Period": fiscal_period(),
            "Inflation Rate (%)": macro.get("inflation"),
            "Interest Rate (%)": macro.get("FEDFUNDS"),
            "Share market index": macro.get("SP500"),
            "Total Current Assets": current_assets,
            "Total Noncurrent Assets": latest("NoncurrentAssets"),
            "Total Current Liabilities": current_liabilities,
            "Total Noncurrent Liabilities": latest("NoncurrentLiabilities"),
            "Total Equity": equity,
            "Net Cash from Operating Activities": ocf,
            "Net Cash from Acquisitions & Divestitures": None,
            "Net Cash from Investing Activities": latest("InvestingCashFlow"),
            "Dividends Paid": latest("DividendsPaid"),
            "Size_Trailing (leakage-fixed)": revenue,
            "Revenue": revenue,
            "Cost of Revenue": latest("CostOfRevenue"),
            "Gross Profit": gross,
            "Operating Expenses": latest("OperatingExpenses"),
            "Selling, General & Administrative": latest("SellingGeneralAdministrative"),
            "Research & Development": latest("ResearchDevelopment"),
            "Operating Income (Loss)": operating,
            "Non-Operating Income (Loss)": latest("NonOperatingIncome"),
            "Interest Expense, Net": latest("InterestExpense"),
            "Pretax Income (Loss), Adj.": latest("PretaxIncome"),
            "Abnormal Gains (Losses)": None,
            "Pretax Income (Loss)": latest("PretaxIncome"),
            "Income Tax (Expense) Benefit, Net": latest("IncomeTax"),
            "Income (Loss) from Continuing Operations": latest("ContinuingOperations"),
            "Net Income": net_income,
            "Net Income (Common)": net_income,
            "eng_current_ratio": current_assets / current_liabilities if current_assets and current_liabilities else None,
            "eng_debt_to_equity": liabilities / equity if liabilities and equity else None,
            "eng_gross_margin": gross / revenue if gross is not None and revenue else None,
            "eng_operating_margin": operating / revenue if operating is not None and revenue else None,
            "eng_net_margin": net_income / revenue if net_income is not None and revenue else None,
            "eng_roa": net_income / assets if net_income is not None and assets else None,
            "eng_roe": net_income / equity if net_income is not None and equity else None,
            "eng_ocf_margin": ocf / revenue if ocf is not None and revenue else None,
            "eng_ocf_to_net_income": ocf / net_income if ocf is not None and net_income else None,
            "eng_revenue_growth_qoq": revenue / prev_revenue - 1 if revenue and prev_revenue else None,
            "eng_revenue_growth_yoy": None,
            "eng_net_income_growth_qoq": net_income / prev_net - 1 if net_income is not None and prev_net else None,
            "eng_revenue_rolling4_mean": revenue,
            "eng_revenue_vs_rolling4": 0.0 if revenue else None,
            "eng_revenue_growth_rolling_mean": revenue / prev_revenue - 1 if revenue and prev_revenue else None,
            "eng_net_margin_rolling_std": None,
            "eng_earnings_volatility": None,
        }
        present = sum(1 for v in features.values() if v is not None)
        return features, {"present": present, "total": len(features),
                          "completeness": present / max(1, len(features)),
                          "entity_name": facts.get("entity_name")}

    def ml_forecasting_agent(self, ticker: str, features: dict | None = None) -> dict:
        status = phase3_model_status()
        feature_meta = {"present": len(features or {}), "total": 47, "completeness": 1.0 if features else 0.0}
        if not features:
            try:
                features, feature_meta = self.build_live_features(ticker)
            except Exception as exc:
                return agent_output("ml_forecasting", ticker, "unavailable",
                                    evidence_quality=0.5, completeness=0.0,
                                    results={"model_status": status}, error=str(exc),
                                    limitations=["Live SEC/FRED feature construction failed"])
        if feature_meta["completeness"] < 0.35:
            return agent_output(
                "ml_forecasting", ticker, "insufficient_evidence",
                evidence_quality=0.5, completeness=feature_meta["completeness"],
                results={"model_status": status, "feature_meta": feature_meta},
                limitations=["Too few live SEC/FRED features to run candidate ML honestly"])
        growth = predict_phase3("profit_growth", features)
        profit_up = predict_phase3("profit_up", features)
        signal = None
        if profit_up.get("status") == "ok":
            signal = max(-1.0, min(1.0, (profit_up["probability"] - 0.5) * 2))
        interval = None
        if growth.get("status") == "ok":
            # Validation MAE band, explicitly not a calibrated interval.
            interval = {"lower": growth["prediction"] - 1.431,
                        "upper": growth["prediction"] + 1.431,
                        "basis": "validation MAE band; not calibrated coverage"}
        return agent_output(
            "ml_forecasting", ticker, "ok" if growth.get("status") == "ok" else "unavailable",
            signal=signal, evidence_quality=0.65, completeness=feature_meta["completeness"],
            uncertainty=0.35, results={"profit_growth": growth, "profit_up": profit_up,
                                       "feature_meta": feature_meta,
                                       "uncertainty_band": interval},
            limitations=["Candidate artifacts only", "Uncertainty band is validation MAE, not calibrated interval",
                         "Level forecasts excluded because persistence wins",
                         "Live feature row uses latest SEC facts and may differ from training panel timing"])

    def financial_health_agent(self, ticker: str, financial: dict | None = None) -> dict:
        concepts = (financial or {}).get("results", {}).get("concepts", {})
        def latest(name):
            values = concepts.get(name) or []
            return values[0].get("value") if values else None
        revenue, net_income = latest("Revenue"), latest("NetIncome")
        assets, liabilities, equity = latest("Assets"), latest("Liabilities"), latest("Equity")
        ocf = latest("OperatingCashFlow")
        ratios = {
            "net_margin": net_income / revenue if revenue else None,
            "debt_to_equity": liabilities / equity if equity else None,
            "roa": net_income / assets if assets else None,
            "ocf_to_net_income": ocf / net_income if net_income else None,
        }
        present = sum(1 for v in ratios.values() if v is not None)
        signal = None
        if ratios["net_margin"] is not None:
            signal = max(-1.0, min(1.0, ratios["net_margin"] * 4))
        return agent_output(
            "financial_health", ticker, "ok" if present else "insufficient_evidence",
            signal=signal, evidence_quality=0.9, completeness=present / len(ratios),
            freshness=(financial or {}).get("data_freshness"),
            sources=(financial or {}).get("source_references", []),
            results={"ratios": ratios},
            limitations=["Latest reported values only; trend and sector-relative health not yet included"])

    def scenario_risk_agent(self, ticker: str, health: dict | None = None,
                            forecast: dict | None = None) -> dict:
        signal = (forecast or {}).get("signal")
        scenarios = {
            "base": {"assumption": "No shock", "signal": signal},
            "revenue_decline_10pct": {"assumption": "Revenue -10%, margins unchanged",
                                      "signal": None if signal is None else max(-1.0, signal - 0.3)},
            "rate_shock_100bp": {"assumption": "Interest rates +100bp",
                                 "signal": None if signal is None else max(-1.0, signal - 0.15)},
            "negative_event": {"assumption": "Material negative event, unquantified",
                               "signal": None},
        }
        return agent_output(
            "scenario_risk", ticker, "ok" if signal is not None else "insufficient_evidence",
            signal=signal, evidence_quality=0.4, completeness=0.5 if signal is not None else 0.0,
            uncertainty=0.6, results={"scenarios": scenarios},
            limitations=["Scenario shocks are documented assumptions, not causal estimates",
                         "Monte Carlo requires validated company history parameters"])

    def explainability_agent(self, ticker: str) -> dict:
        path = ROOT / "ml" / "phase3_results" / "shap_profit_growth_importance.csv"
        top = []
        if path.exists():
            with path.open() as handle:
                top = list(csv.DictReader(handle))[:10]
        return agent_output(
            "explainability", ticker, "ok" if top else "unavailable",
            evidence_quality=0.75 if top else 0.0, completeness=1.0 if top else 0.0,
            results={"global_shap_top_features": top},
            limitations=["Global SHAP importance, not a company-specific causal explanation"])

    def recommendation_agent(self, ticker: str, outputs: list[dict]) -> dict:
        usable = [o for o in outputs if o["status"] == "ok" and o["signal"] is not None]
        completeness = sum(o["data_completeness"] for o in outputs) / max(1, len(outputs))
        quality = sum(o["evidence_quality"] for o in outputs) / max(1, len(outputs))
        if len(usable) < 2 or completeness < 0.35 or quality < 0.35:
            return agent_output(
                "recommendation_consensus", ticker, "insufficient_evidence",
                evidence_quality=quality, completeness=completeness, uncertainty=0.9,
                results={"stance": "INSUFFICIENT_EVIDENCE", "usable_agents": [o["agent"] for o in usable]},
                limitations=["Abstaining because directional evidence is insufficient"])
        weights = [o["evidence_quality"] * o["data_completeness"] for o in usable]
        signal = sum(o["signal"] * w for o, w in zip(usable, weights)) / max(sum(weights), 1e-9)
        disagreement = float(max(o["signal"] for o in usable) - min(o["signal"] for o in usable))
        stance = "BUY" if signal > 0.35 else "SELL" if signal < -0.35 else "HOLD"
        if disagreement > 1.2:
            stance = "INSUFFICIENT_EVIDENCE"
        return agent_output(
            "recommendation_consensus", ticker,
            "ok" if stance != "INSUFFICIENT_EVIDENCE" else "insufficient_evidence",
            signal=signal, evidence_quality=quality, completeness=completeness,
            uncertainty=min(1.0, 0.25 + disagreement / 2),
            results={"stance": stance, "disagreement_range": disagreement,
                     "usable_agents": [o["agent"] for o in usable]},
            limitations=["Evidence-weighted signal only; not investment advice",
                         "No licensed price/backtest evidence included"])

    def run(self, ticker: str, query: str | None = None,
            features: dict | None = None) -> dict:
        started = time.perf_counter()
        run_id = f"evidence_{uuid.uuid4().hex[:12]}"
        tasks = {
            "financial_data": lambda: self.financial_data_agent(ticker),
            "market_data": lambda: self.market_data_agent(ticker),
            "news_event": lambda: self.news_event_agent(ticker, query),
            "document_rag": lambda: self.document_rag_agent(ticker, query),
            "ml_forecasting": lambda: self.ml_forecasting_agent(ticker, features),
            "explainability": lambda: self.explainability_agent(ticker),
        }
        outputs: dict[str, dict] = {}
        pool = ThreadPoolExecutor(max_workers=len(tasks))
        try:
            futures = {pool.submit(fn): name for name, fn in tasks.items()}
            for future, name in futures.items():
                try:
                    outputs[name] = future.result(timeout=self.timeout_seconds)
                except FutureTimeout:
                    outputs[name] = agent_output(name, ticker, "failed", error="timeout",
                                                 limitations=["Agent timed out; other agents continued"])
                except Exception as exc:
                    outputs[name] = agent_output(name, ticker, "failed", error=str(exc))
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        outputs["financial_health"] = self.financial_health_agent(ticker, outputs.get("financial_data"))
        outputs["scenario_risk"] = self.scenario_risk_agent(
            ticker, outputs.get("financial_health"), outputs.get("ml_forecasting"))
        ordered = [outputs[name] for name in [
            "financial_data", "market_data", "news_event", "document_rag",
            "ml_forecasting", "financial_health", "scenario_risk", "explainability"]]
        recommendation = self.recommendation_agent(ticker, ordered)
        ordered.append(recommendation)
        validation = {o["agent"]: validate_agent_output(o) for o in ordered}
        return {
            "run_id": run_id, "ticker": ticker.upper(),
            "schema_version": SCHEMA_VERSION,
            "status": "partial" if any(o["status"] != "ok" for o in ordered) else "completed",
            "execution_ms": int((time.perf_counter() - started) * 1000),
            "agents": ordered,
            "recommendation": recommendation,
            "validation_errors": {k: v for k, v in validation.items() if v},
        }
