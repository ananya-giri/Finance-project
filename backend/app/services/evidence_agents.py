"""Roadmap Phase 4 evidence-weighted multi-agent supervisor.

Wraps live connectors, RAG, Phase 3 ML, financial health, scenario stress,
and SHAP explainability in strict contracts. Separates evidence quality, data
completeness, freshness, and prediction uncertainty; detects inter-agent
disagreement; benchmarks against equal-weight aggregation; and reliably emits
INSUFFICIENT_EVIDENCE when abstention gates trigger.
"""
from __future__ import annotations

import csv
import json
import math
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from backend.app.services.data_integration import (
    FREDConnector,
    GDELTConnector,
    MarketPriceConnector,
    SECConnector,
)
from backend.app.services.decision_engine import (
    aggregate_evidence,
    assess_freshness,
    clamp,
    combine_freshness,
    compute_run_telemetry,
    detect_disagreement,
    evaluate_abstention,
)
from backend.app.services.phase3_inference import phase3_model_status, predict_phase3

SCHEMA_VERSION = "evidence-agent-v1"
ALLOWED_STATUSES = {"ok", "incomplete", "unavailable", "failed", "insufficient_evidence"}
CORE_SEC_CONCEPTS = (
    "Revenue",
    "NetIncome",
    "GrossProfit",
    "OperatingIncome",
    "Assets",
    "Liabilities",
    "Equity",
    "OperatingCashFlow",
    "CurrentAssets",
    "CurrentLiabilities",
)
ROOT = Path(__file__).resolve().parents[3]


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def agent_output(
    agent: str,
    ticker: str,
    status: str,
    *,
    signal: float | None = None,
    evidence_quality: float = 0.0,
    completeness: float = 0.0,
    uncertainty: float | None = None,
    freshness: str | None = None,
    sources: list[dict] | None = None,
    results: dict | None = None,
    limitations: list[str] | None = None,
    error: str | None = None,
    execution_time_ms: int = 0,
) -> dict:
    status_norm = str(status).lower().strip()
    if status_norm in {"failed", "unavailable"}:
        signal = None
        evidence_quality = 0.0
    if status_norm == "failed" and not error:
        error = "unspecified agent failure"
    return {
        "schema_version": SCHEMA_VERSION,
        "agent": agent,
        "ticker": ticker.upper(),
        "status": status_norm,
        "signal": round(clamp(signal, -1.0, 1.0), 4) if signal is not None else None,
        "evidence_quality": round(clamp(evidence_quality), 4),
        "data_completeness": round(clamp(completeness), 4),
        "prediction_uncertainty": round(clamp(uncertainty), 4) if uncertainty is not None else None,
        "data_freshness": freshness,
        "source_references": sources or [],
        "results": results or {},
        "limitations": limitations or [],
        "error": error,
        "execution_time_ms": max(0, int(execution_time_ms)),
        "completed_at": now(),
    }


def validate_agent_output(payload: dict) -> list[str]:
    required = [
        "schema_version",
        "agent",
        "ticker",
        "status",
        "signal",
        "evidence_quality",
        "data_completeness",
        "prediction_uncertainty",
        "data_freshness",
        "source_references",
        "results",
        "limitations",
        "error",
        "execution_time_ms",
        "completed_at",
    ]
    errors = [f"missing:{field}" for field in required if field not in payload]
    if payload.get("schema_version") != SCHEMA_VERSION:
        errors.append("schema_version_mismatch")
    status = payload.get("status")
    if status not in ALLOWED_STATUSES:
        errors.append(f"invalid:status:{status}")
    for field in ["evidence_quality", "data_completeness"]:
        value = payload.get(field)
        if not isinstance(value, (int, float)) or not 0 <= value <= 1:
            errors.append(f"invalid:{field}")
    uncertainty = payload.get("prediction_uncertainty")
    if uncertainty is not None and (not isinstance(uncertainty, (int, float)) or not 0 <= uncertainty <= 1):
        errors.append("invalid:prediction_uncertainty")
    signal = payload.get("signal")
    if signal is not None and (not isinstance(signal, (int, float)) or not -1 <= signal <= 1):
        errors.append("invalid:signal")
    exec_ms = payload.get("execution_time_ms")
    if not isinstance(exec_ms, (int, float)) or exec_ms < 0:
        errors.append("invalid:execution_time_ms")
    if status in {"failed", "unavailable"}:
        if signal is not None:
            errors.append(f"invariant:{status}_must_have_null_signal")
        if payload.get("evidence_quality", 0.0) != 0.0:
            errors.append(f"invariant:{status}_must_have_zero_quality")
    if status == "failed" and not payload.get("error"):
        errors.append("invariant:failed_must_have_error")
    stance = (payload.get("results") or {}).get("stance")
    if stance == "INSUFFICIENT_EVIDENCE" and (signal is not None or status != "insufficient_evidence"):
        errors.append("invariant:abstention_must_emit_null_signal_and_insufficient_status")
    return errors


def _timed_execute(
    agent_name: str,
    ticker: str,
    fn: Callable[[], dict],
) -> dict:
    started = time.perf_counter()
    try:
        out = fn()
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        if isinstance(out, dict):
            out["execution_time_ms"] = max(0, elapsed_ms)
            return out
        return agent_output(
            agent_name,
            ticker,
            "failed",
            completeness=0.0,
            uncertainty=1.0,
            error="agent returned non-dict payload",
            execution_time_ms=elapsed_ms,
        )
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return agent_output(
            agent_name,
            ticker,
            "failed",
            completeness=0.0,
            uncertainty=1.0,
            error=str(exc),
            limitations=[f"Agent raised unhandled error: {exc}"],
            execution_time_ms=elapsed_ms,
        )


class EvidenceSupervisor:
    def __init__(
        self,
        sec=None,
        fred=None,
        gdelt=None,
        rag_search: Callable | None = None,
        market=None,
        timeout_seconds: float = 45.0,
        reference_time: datetime | None = None,
    ):
        self.sec = sec or SECConnector()
        self.fred = fred or FREDConnector()
        self.gdelt = gdelt or GDELTConnector()
        self.market = market or MarketPriceConnector()
        self.rag_search = rag_search if rag_search is not None else self._default_rag_search
        self.timeout_seconds = timeout_seconds
        self.reference_time = reference_time

    @staticmethod
    def _default_rag_search(ticker: str, query: str) -> dict:
        from backend.app.database import SessionLocal
        from backend.app.services.rag_service import RAGService

        db = SessionLocal()
        try:
            result = RAGService.search_evidence(db=db, query=query, ticker=ticker, top_k=5)
            citations = []
            for item in result.get("evidence", []):
                meta = item.get("metadata") or {}
                citations.append({
                    "document_id": item.get("document_id"),
                    "ticker": item.get("ticker", ticker),
                    "title": item.get("document_title") or item.get("title") or item.get("file_name"),
                    "snippet": item.get("chunk_text") or item.get("text") or item.get("snippet"),
                    "similarity": item.get("similarity_score") or item.get("similarity"),
                    "verification_status": meta.get("verification_status"),
                    "date": meta.get("date"),
                    "source_url": item.get("source_url", ""),
                })
            return {"citations": citations, "results_count": result.get("results_count", len(citations))}
        finally:
            db.close()

    def financial_data_agent(self, ticker: str, reference_time: datetime | None = None) -> dict:
        ref = reference_time or self.reference_time
        try:
            facts = self.sec.company_facts(ticker, limit_per_concept=4)
        except Exception as exc:
            return agent_output(
                "financial_data",
                ticker,
                "failed",
                uncertainty=1.0,
                error=f"SEC company_facts error: {exc}",
                limitations=["SEC Company Facts request failed"],
            )
        if not isinstance(facts, dict) or facts.get("status") != "ok":
            return agent_output(
                "financial_data",
                ticker,
                "unavailable",
                uncertainty=1.0,
                limitations=["SEC Company Facts unavailable"],
                error=str(facts),
            )

        submissions: dict[str, Any] = {"status": "unavailable", "filings": []}
        sub_note = None
        try:
            sub_res = self.sec.submissions(ticker, limit=5)
            if isinstance(sub_res, dict):
                submissions = sub_res
        except Exception as exc:
            sub_note = f"SEC submissions call failed: {exc}"

        concepts = facts.get("concepts", {})
        total_concepts = max(1, len(concepts))
        present = sum(1 for values in concepts.values() if values)
        if present == 0:
            return agent_output(
                "financial_data",
                ticker,
                "unavailable",
                completeness=0.0,
                uncertainty=1.0,
                limitations=["SEC Company Facts returned zero populated concepts"],
                error="empty SEC concepts",
            )

        present_core = sum(1 for c in CORE_SEC_CONCEPTS if concepts.get(c))
        core_cov = present_core / len(CORE_SEC_CONCEPTS)
        concept_cov = present / total_concepts
        avg_depth = sum(min(4, len(v)) for v in concepts.values() if v) / present
        depth_cov = avg_depth / 4.0
        completeness = 0.50 * core_cov + 0.30 * concept_cov + 0.20 * depth_cov

        sources = []
        dates = []
        prov_valid = 0
        for values in concepts.values():
            if not values:
                continue
            latest_item = values[0]
            prov = latest_item.get("provenance")
            if isinstance(prov, dict):
                sources.append(prov)
                if prov.get("source") and prov.get("retrieved_at"):
                    prov_valid += 1
            dates.append(latest_item.get("filed_date") or latest_item.get("period_end"))

        freshness = max(filter(None, dates), default=None)
        freshness_info = assess_freshness(freshness, category="financial_filing", reference_time=ref)
        prov_ratio = prov_valid / present
        sub_ok = submissions.get("status") == "ok" and len(submissions.get("filings", [])) > 0
        entity_ok = bool(facts.get("entity_name"))

        base_quality = (
            0.70
            + 0.15 * prov_ratio
            + 0.08 * (1.0 if sub_ok else 0.0)
            + 0.05 * (1.0 if entity_ok else 0.0)
        )
        evidence_quality = base_quality * (0.40 + 0.60 * freshness_info["score"])
        uncertainty = clamp(1.0 - evidence_quality * (0.5 + 0.5 * completeness), 0.05, 0.95)

        status = "incomplete" if (completeness < 0.45 or core_cov < 0.50) else "ok"
        limitations = ["SEC values may include restatements; filed_date is availability evidence"]
        if status == "incomplete":
            limitations.append(
                f"Incomplete SEC fundamentals: {present_core}/{len(CORE_SEC_CONCEPTS)} core concepts "
                f"and {present}/{total_concepts} total concepts present"
            )
        if freshness_info["stale"]:
            limitations.append(
                f"Stale SEC filing data ({freshness_info['age_days']} days old); quality discounted"
            )
        if sub_note:
            limitations.append(sub_note)

        return agent_output(
            "financial_data",
            ticker,
            status,
            evidence_quality=evidence_quality,
            completeness=completeness,
            uncertainty=uncertainty,
            freshness=freshness,
            sources=sources,
            results={
                "entity_name": facts.get("entity_name"),
                "concepts": concepts,
                "recent_filings": submissions.get("filings", []),
                "freshness_details": freshness_info,
                "quality_breakdown": {
                    "base_authority_and_provenance": round(base_quality, 4),
                    "freshness_multiplier": round(0.40 + 0.60 * freshness_info["score"], 4),
                    "provenance_validity_ratio": round(prov_ratio, 4),
                    "submissions_corroborated": sub_ok,
                },
                "completeness_breakdown": {
                    "core_concepts_present": present_core,
                    "core_concepts_expected": len(CORE_SEC_CONCEPTS),
                    "total_concepts_present": present,
                    "total_concepts_expected": total_concepts,
                    "avg_period_depth": round(avg_depth, 2),
                },
            },
            limitations=limitations,
        )

    def market_data_agent(self, ticker: str, reference_time: datetime | None = None) -> dict:
        ref = reference_time or self.reference_time
        series: dict[str, Any] = {}
        sources = []
        component_completeness: dict[str, float] = {}
        component_quality: dict[str, float] = {}
        component_freshness: list[dict[str, Any]] = []
        errors: list[str] = []

        for series_id in ["FEDFUNDS", "CPIAUCSL", "SP500"]:
            try:
                result = self.fred.observations(series_id, limit=3)
            except Exception as exc:
                result = {"status": "failed", "reason": str(exc), "observations": []}
                errors.append(f"FRED {series_id}: {exc}")
            series[series_id] = result
            obs = [o for o in (result.get("observations") or []) if o.get("value") is not None]
            if result.get("status") == "ok" and obs:
                comp_c = min(1.0, len(obs) / 3.0)
                method = str(result.get("method") or "")
                prov = obs[0].get("provenance") if isinstance(obs[0], dict) else None
                if isinstance(prov, dict):
                    sources.append(prov)
                src_label = str((prov or {}).get("source", "")).lower()
                is_csv_fallback = "csv" in method.lower() or "fredgraph" in src_label
                base_q = 0.82 if is_csv_fallback else 0.95
                f_val = result.get("freshness") or obs[0].get("date")
                f_info = assess_freshness(f_val, category="macro", reference_time=ref)
                component_freshness.append(f_info)
                component_completeness[series_id] = round(comp_c, 4)
                component_quality[series_id] = round(base_q * (0.35 + 0.65 * f_info["score"]), 4)
            else:
                component_completeness[series_id] = 0.0
                component_quality[series_id] = 0.0

        try:
            prices = self.market.daily_prices(ticker, limit=30)
        except Exception as exc:
            prices = {"status": "failed", "ticker": ticker.upper(), "prices": [], "reason": str(exc)}
            errors.append(f"Market prices: {exc}")

        price_rows = prices.get("prices") or []
        if prices.get("status") == "ok" and price_rows:
            comp_c = min(1.0, len(price_rows) / 20.0)
            prov = price_rows[0].get("provenance") if isinstance(price_rows[0], dict) else None
            if isinstance(prov, dict):
                sources.append(prov)
            f_val = prices.get("freshness") or price_rows[0].get("date")
            f_info = assess_freshness(f_val, category="market_price", reference_time=ref)
            component_freshness.append(f_info)
            component_completeness["daily_prices"] = round(comp_c, 4)
            component_quality["daily_prices"] = round(0.65 * (0.35 + 0.65 * f_info["score"]), 4)
        else:
            component_completeness["daily_prices"] = 0.0
            component_quality["daily_prices"] = 0.0

        active = [k for k, c in component_completeness.items() if c > 0]
        if not active:
            status = "failed" if len(errors) == 4 else "unavailable"
            return agent_output(
                "market_data",
                ticker,
                status,
                completeness=0.0,
                uncertainty=1.0,
                error="; ".join(errors) if errors else "All market and macro feeds unavailable",
                limitations=["All FRED macro series and market price feeds unavailable"],
            )

        completeness = sum(component_completeness.values()) / 4.0
        weighted_q_num = sum(component_quality[k] * (0.5 + 0.5 * component_completeness[k]) for k in active)
        weighted_q_den = sum(0.5 + 0.5 * component_completeness[k] for k in active)
        evidence_quality = weighted_q_num / max(1e-9, weighted_q_den)
        agg_freshness = combine_freshness(component_freshness, category="market_price")
        uncertainty = clamp(1.0 - evidence_quality * (0.5 + 0.5 * completeness), 0.08, 0.95)

        status = "incomplete" if (len(active) < 3 or completeness < 0.45) else "ok"
        limitations = ["Stooq prices are research/demo data, not a licensed institutional feed"]
        if status == "incomplete":
            missing = [k for k, c in component_completeness.items() if c == 0]
            limitations.append(
                f"Incomplete market coverage ({len(active)}/4 feeds active; missing: {', '.join(missing) or 'short history'})"
            )
        if agg_freshness["stale"]:
            limitations.append(f"Stale market/macro observations detected (max age {agg_freshness['age_days']} days)")
        if errors:
            limitations.extend(errors)

        return agent_output(
            "market_data",
            ticker,
            status,
            evidence_quality=evidence_quality,
            completeness=completeness,
            uncertainty=uncertainty,
            freshness=agg_freshness.get("timestamp"),
            sources=sources,
            results={
                "series": series,
                "daily_prices": prices,
                "freshness_details": agg_freshness,
                "quality_breakdown": component_quality,
                "completeness_breakdown": component_completeness,
            },
            limitations=limitations,
        )

    def news_event_agent(
        self,
        ticker: str,
        query: str | None = None,
        reference_time: datetime | None = None,
    ) -> dict:
        ref = reference_time or self.reference_time
        try:
            result = self.gdelt.search(query or f"{ticker} earnings", limit=10, timespan="7d")
        except Exception as exc:
            return agent_output(
                "news_event",
                ticker,
                "failed",
                uncertainty=1.0,
                error=f"GDELT connector exception: {exc}",
                limitations=["News connector failed; no fabricated events returned"],
            )
        if not isinstance(result, dict) or result.get("status") != "ok":
            return agent_output(
                "news_event",
                ticker,
                "unavailable",
                uncertainty=1.0,
                limitations=result.get("limitations", []) if isinstance(result, dict) else ["GDELT unavailable"],
                error=result.get("reason") if isinstance(result, dict) else str(result),
            )
        articles = result.get("articles") or []
        if not articles:
            return agent_output(
                "news_event",
                ticker,
                "insufficient_evidence",
                evidence_quality=0.0,
                completeness=0.0,
                uncertainty=0.95,
                freshness=result.get("freshness"),
                results={"articles": [], "freshness_details": assess_freshness(None, "news", ref)},
                limitations=["No matching GDELT articles returned for query"],
            )

        count_cov = min(1.0, len(articles) / 10.0)
        field_cov = sum(
            1 for a in articles if a.get("title") and a.get("url") and a.get("published_at")
        ) / len(articles)
        completeness = 0.70 * count_cov + 0.30 * field_cov

        domains = {a.get("domain") for a in articles if a.get("domain")}
        diversity = min(1.0, len(domains) / min(5, max(1, len(articles))))
        freshness_val = result.get("freshness") or articles[0].get("published_at")
        freshness_info = assess_freshness(freshness_val, category="news", reference_time=ref)
        # GDELT is discovery-only and capped at 0.55 maximum evidence quality.
        evidence_quality = 0.55 * (0.45 + 0.35 * diversity + 0.20 * field_cov) * (0.35 + 0.65 * freshness_info["score"])
        uncertainty = clamp(1.0 - evidence_quality * completeness, 0.45, 0.95)
        status = "incomplete" if completeness < 0.40 else "ok"

        limitations = ["GDELT is discovery only; sentiment/event classification not inferred from headlines alone"]
        if freshness_info["stale"]:
            limitations.append(f"Stale news discovery ({freshness_info['age_days']} days old); quality discounted")

        return agent_output(
            "news_event",
            ticker,
            status,
            evidence_quality=evidence_quality,
            completeness=completeness,
            uncertainty=uncertainty,
            freshness=freshness_val,
            sources=[a["provenance"] for a in articles[:5] if isinstance(a.get("provenance"), dict)],
            results={
                "articles": articles,
                "freshness_details": freshness_info,
                "quality_breakdown": {
                    "discovery_ceiling": 0.55,
                    "domain_diversity": round(diversity, 4),
                    "metadata_validity": round(field_cov, 4),
                    "freshness_score": freshness_info["score"],
                },
                "completeness_breakdown": {
                    "article_count": len(articles),
                    "target_count": 10,
                    "field_completeness": round(field_cov, 4),
                },
            },
            limitations=limitations,
        )

    def document_rag_agent(
        self,
        ticker: str,
        query: str | None = None,
        reference_time: datetime | None = None,
    ) -> dict:
        ref = reference_time or self.reference_time
        if self.rag_search is None:
            return agent_output(
                "document_rag",
                ticker,
                "unavailable",
                uncertainty=1.0,
                limitations=["RAG search callable not supplied to supervisor; existing RAG endpoint remains separate"],
            )
        try:
            result = self.rag_search(ticker, query or f"{ticker} risks revenue outlook")
        except Exception as exc:
            return agent_output(
                "document_rag",
                ticker,
                "failed",
                uncertainty=1.0,
                error=f"RAG search failed: {exc}",
                limitations=["Document RAG retrieval raised an exception"],
            )
        citations = result.get("citations", []) if isinstance(result, dict) else []
        if not citations:
            return agent_output(
                "document_rag",
                ticker,
                "insufficient_evidence",
                evidence_quality=0.0,
                completeness=0.0,
                uncertainty=0.95,
                results={"citations": [], "freshness_details": assess_freshness(None, "document_rag", ref)},
                limitations=["No matching verified document citations found for ticker"],
            )

        count_cov = min(1.0, len(citations) / 5.0)
        distinct_docs = len({c.get("document_id") for c in citations if c.get("document_id") is not None})
        doc_cov = min(1.0, distinct_docs / 2.0) if distinct_docs else 0.30
        completeness = 0.65 * count_cov + 0.35 * doc_cov

        sims = [float(c["similarity"]) for c in citations if isinstance(c.get("similarity"), (int, float))]
        mean_sim = sum(clamp(s) for s in sims) / len(sims) if sims else 0.60
        ticker_match = sum(1 for c in citations if str(c.get("ticker", ticker)).upper() == ticker.upper()) / len(citations)
        verified_scores = []
        for c in citations:
            v_status = str(c.get("verification_status") or "VERIFIED").upper()
            if v_status.startswith("QUARANTINED") or v_status == "SAMPLE":
                verified_scores.append(0.0)
            elif v_status == "UNVERIFIED_UPLOAD":
                verified_scores.append(0.75)
            else:
                verified_scores.append(1.0)
        verification_factor = sum(verified_scores) / len(verified_scores)

        dates = [str(c.get("date")) for c in citations if c.get("date")]
        freshness_val = max(dates, default=None)
        freshness_info = assess_freshness(freshness_val, category="document_rag", reference_time=ref)

        base_quality = (0.30 + 0.45 * mean_sim + 0.15 * ticker_match) * verification_factor
        evidence_quality = clamp(base_quality * (0.45 + 0.55 * freshness_info["score"]), 0.0, 0.90)
        uncertainty = clamp(1.0 - evidence_quality * (0.5 + 0.5 * completeness), 0.15, 0.95)
        status = "incomplete" if (completeness < 0.40 or mean_sim < 0.35) else "ok"

        limitations = ["Citation entailment is not independently verified"]
        if freshness_info["stale"]:
            limitations.append(f"Stale document evidence ({freshness_info['age_days']} days old)")

        return agent_output(
            "document_rag",
            ticker,
            status,
            evidence_quality=evidence_quality,
            completeness=completeness,
            uncertainty=uncertainty,
            freshness=freshness_val,
            sources=[
                {
                    "source": "FinIntel RAG",
                    "source_id": str(c.get("document_id", "")),
                    "source_url": c.get("source_url", ""),
                    "retrieved_at": now(),
                    "connector_version": SCHEMA_VERSION,
                }
                for c in citations
            ],
            results={
                "citations": citations,
                "freshness_details": freshness_info,
                "quality_breakdown": {
                    "mean_similarity": round(mean_sim, 4),
                    "ticker_isolation_ratio": round(ticker_match, 4),
                    "verification_factor": round(verification_factor, 4),
                    "freshness_score": freshness_info["score"],
                },
                "completeness_breakdown": {
                    "citations_count": len(citations),
                    "distinct_documents": distinct_docs,
                },
            },
            limitations=limitations,
        )

    def build_live_features(
        self,
        ticker: str,
        reference_time: datetime | None = None,
    ) -> tuple[dict, dict]:
        """Build the 47-feature ML row from latest SEC facts + FRED macro."""
        ref = reference_time or self.reference_time
        facts = self.sec.company_facts(ticker, limit_per_concept=8)
        concepts = facts.get("concepts", {}) if isinstance(facts, dict) and facts.get("status") == "ok" else {}

        def latest(name, offset=0):
            values = concepts.get(name) or []
            return values[offset].get("value") if len(values) > offset else None

        def fiscal_period():
            values = concepts.get("Revenue") or concepts.get("NetIncome") or []
            if not values:
                return None
            fp = str(values[0].get("fiscal_period") or "")
            return {"Q1": "Q1", "Q2": "Q2", "Q3": "Q3", "FY": "Q4"}.get(fp, fp or None)

        sec_dates = [
            v[0].get("filed_date") or v[0].get("period_end")
            for v in concepts.values()
            if v
        ]
        sec_freshness = max(filter(None, sec_dates), default=None)

        macro = {}
        fred_dates = []
        for series_id in ["FEDFUNDS", "CPIAUCSL", "SP500"]:
            try:
                result = self.fred.observations(series_id, limit=13)
            except Exception:
                result = {"observations": []}
            obs = result.get("observations", [])
            macro[series_id] = obs[0].get("value") if obs else None
            if result.get("freshness"):
                fred_dates.append(result["freshness"])
            elif obs and obs[0].get("date"):
                fred_dates.append(obs[0]["date"])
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
        sec_f = assess_freshness(sec_freshness, category="financial_filing", reference_time=ref)
        fred_f = assess_freshness(max(fred_dates, default=None), category="macro", reference_time=ref)
        combined_f = combine_freshness(
            [f for f in (sec_f if sec_freshness else None, fred_f if fred_dates else None) if f],
            category="financial_filing",
        )
        return features, {
            "present": present,
            "total": len(features),
            "completeness": present / max(1, len(features)),
            "entity_name": facts.get("entity_name") if isinstance(facts, dict) else None,
            "freshness": combined_f.get("timestamp"),
            "freshness_details": combined_f,
        }

    def ml_forecasting_agent(
        self,
        ticker: str,
        features: dict | None = None,
        reference_time: datetime | None = None,
    ) -> dict:
        ref = reference_time or self.reference_time
        status = phase3_model_status()
        if features is not None:
            present = sum(1 for v in features.values() if v is not None)
            feature_meta = {
                "present": present,
                "total": max(47, len(features)),
                "completeness": min(1.0, present / 47.0),
                "freshness": None,
                "freshness_details": assess_freshness(
                    features.get("as_of_date") or features.get("freshness"),
                    category="financial_filing",
                    reference_time=ref,
                )
                if (features.get("as_of_date") or features.get("freshness"))
                else {"timestamp": None, "age_days": None, "status": "fresh", "score": 0.85, "category": "ml_model", "stale": False},
            }
        else:
            try:
                features, feature_meta = self.build_live_features(ticker, reference_time=ref)
            except Exception as exc:
                return agent_output(
                    "ml_forecasting",
                    ticker,
                    "failed",
                    completeness=0.0,
                    uncertainty=1.0,
                    results={"model_status": status},
                    error=str(exc),
                    limitations=["Live SEC/FRED feature construction failed"],
                )

        if feature_meta["completeness"] < 0.35:
            return agent_output(
                "ml_forecasting",
                ticker,
                "insufficient_evidence",
                evidence_quality=0.0,
                completeness=feature_meta["completeness"],
                uncertainty=1.0,
                freshness=feature_meta.get("freshness"),
                results={"model_status": status, "feature_meta": feature_meta},
                limitations=["Too few live SEC/FRED features (<35%) to run candidate ML honestly"],
            )

        try:
            growth = predict_phase3("profit_growth", features)
            profit_up = predict_phase3("profit_up", features)
        except Exception as exc:
            return agent_output(
                "ml_forecasting",
                ticker,
                "failed",
                completeness=feature_meta["completeness"],
                uncertainty=1.0,
                freshness=feature_meta.get("freshness"),
                results={"model_status": status, "feature_meta": feature_meta},
                error=f"Phase 3 inference raised error: {exc}",
                limitations=["ML inference failed"],
            )

        growth_ok = isinstance(growth, dict) and growth.get("status") == "ok"
        up_ok = isinstance(profit_up, dict) and profit_up.get("status") == "ok"
        if not growth_ok and not up_ok:
            reason = (
                (growth or {}).get("reason")
                or (profit_up or {}).get("reason")
                or "Phase 3 artifacts unavailable"
            )
            return agent_output(
                "ml_forecasting",
                ticker,
                "unavailable",
                evidence_quality=0.0,
                completeness=0.0,
                uncertainty=1.0,
                freshness=feature_meta.get("freshness"),
                results={
                    "profit_growth": growth,
                    "profit_up": profit_up,
                    "model_status": status,
                    "feature_meta": feature_meta,
                },
                error=reason,
                limitations=["Candidate ML model artifacts unavailable; no synthetic forecast returned"],
            )

        signal = None
        if up_ok:
            signal = clamp((float(profit_up["probability"]) - 0.5) * 2.0, -1.0, 1.0)
        elif growth_ok:
            signal = math.tanh(float(growth["prediction"]) / 1.5)

        interval = None
        if growth_ok:
            interval = {
                "lower": growth["prediction"] - 1.431,
                "upper": growth["prediction"] + 1.431,
                "basis": "validation MAE band; not calibrated coverage",
            }

        model_cov = (0.5 if growth_ok else 0.0) + (0.5 if up_ok else 0.0)
        completeness = 0.60 * feature_meta["completeness"] + 0.40 * model_cov
        freshness_info = feature_meta.get("freshness_details") or assess_freshness(
            feature_meta.get("freshness"), category="financial_filing", reference_time=ref
        )
        # Candidate models carry a ceiling of 0.72 until promoted to production.
        evidence_quality = (
            0.72
            * (0.50 + 0.50 * feature_meta["completeness"])
            * model_cov
            * (0.40 + 0.60 * freshness_info["score"])
        )
        prob_ambiguity = (
            1.0 - abs(float(profit_up["probability"]) - 0.5) * 2.0
            if up_ok else 0.5
        )
        uncertainty = clamp(
            0.30
            + 0.25 * (1.0 - feature_meta["completeness"])
            + 0.25 * (1.0 - model_cov)
            + 0.20 * prob_ambiguity,
            0.25,
            0.95,
        )

        agent_status = "incomplete" if (not growth_ok or not up_ok or feature_meta["completeness"] < 0.55) else "ok"
        limitations = [
            "Candidate artifacts only",
            "Uncertainty band is validation MAE, not calibrated interval",
            "Level forecasts excluded because persistence wins",
            "Live feature row uses latest SEC facts and may differ from training panel timing",
        ]
        if agent_status == "incomplete":
            limitations.append(
                f"Incomplete ML inputs/models (features {feature_meta['present']}/{feature_meta['total']}, "
                f"models active {int(model_cov * 2)}/2)"
            )
        if freshness_info.get("stale"):
            limitations.append(f"Underlying SEC/FRED inputs are stale ({freshness_info.get('age_days')} days old)")

        return agent_output(
            "ml_forecasting",
            ticker,
            agent_status,
            signal=signal,
            evidence_quality=evidence_quality,
            completeness=completeness,
            uncertainty=uncertainty,
            freshness=feature_meta.get("freshness"),
            results={
                "profit_growth": growth,
                "profit_up": profit_up,
                "feature_meta": feature_meta,
                "uncertainty_band": interval,
                "freshness_details": freshness_info,
                "quality_breakdown": {
                    "candidate_ceiling": 0.72,
                    "model_coverage": model_cov,
                    "feature_completeness": round(feature_meta["completeness"], 4),
                    "freshness_score": freshness_info["score"],
                },
            },
            limitations=limitations,
        )

    def financial_health_agent(
        self,
        ticker: str,
        financial: dict | None = None,
        reference_time: datetime | None = None,
    ) -> dict:
        ref = reference_time or self.reference_time
        if not financial or financial.get("status") in {"failed", "unavailable"}:
            upstream_status = (financial or {}).get("status", "missing")
            return agent_output(
                "financial_health",
                ticker,
                "unavailable",
                evidence_quality=0.0,
                completeness=0.0,
                uncertainty=1.0,
                error=f"upstream_{upstream_status}: financial_data",
                limitations=[f"Cannot assess financial health because financial_data is {upstream_status}"],
            )

        concepts = financial.get("results", {}).get("concepts", {})

        def latest(name):
            values = concepts.get(name) or []
            return values[0].get("value") if values else None

        revenue, net_income = latest("Revenue"), latest("NetIncome")
        assets, liabilities, equity = latest("Assets"), latest("Liabilities"), latest("Equity")
        current_assets, current_liabilities = latest("CurrentAssets"), latest("CurrentLiabilities")
        ocf = latest("OperatingCashFlow")

        ratios = {
            "net_margin": net_income / revenue if (net_income is not None and revenue) else None,
            "debt_to_equity": liabilities / equity if (liabilities is not None and equity) else None,
            "roa": net_income / assets if (net_income is not None and assets) else None,
            "ocf_to_net_income": ocf / net_income if (ocf is not None and net_income) else None,
            "current_ratio": current_assets / current_liabilities if (current_assets is not None and current_liabilities) else None,
        }
        present = sum(1 for v in ratios.values() if v is not None)
        if present == 0:
            return agent_output(
                "financial_health",
                ticker,
                "insufficient_evidence",
                evidence_quality=0.0,
                completeness=0.0,
                uncertainty=1.0,
                freshness=financial.get("data_freshness"),
                sources=financial.get("source_references", []),
                results={"ratios": ratios},
                limitations=["No financial health ratios could be derived from SEC concepts"],
            )

        completeness = present / len(ratios)
        components: list[tuple[float, float]] = []
        if ratios["net_margin"] is not None:
            components.append((clamp(ratios["net_margin"] * 3.5, -1.0, 1.0), 0.35))
        if ratios["roa"] is not None:
            components.append((clamp(ratios["roa"] * 6.0, -1.0, 1.0), 0.25))
        if ratios["debt_to_equity"] is not None:
            components.append((clamp((1.2 - ratios["debt_to_equity"]) / 1.2, -1.0, 1.0), 0.20))
        if ratios["ocf_to_net_income"] is not None:
            components.append((clamp((ratios["ocf_to_net_income"] - 0.5) / 1.0, -1.0, 1.0), 0.10))
        if ratios["current_ratio"] is not None:
            components.append((clamp((ratios["current_ratio"] - 1.2) / 1.0, -1.0, 1.0), 0.10))

        signal = sum(val * w for val, w in components) / sum(w for _, w in components)

        upstream_q = float(financial.get("evidence_quality", 0.0))
        freshness_info = (financial.get("results") or {}).get("freshness_details") or assess_freshness(
            financial.get("data_freshness"), category="financial_filing", reference_time=ref
        )
        evidence_quality = min(
            upstream_q,
            upstream_q * (0.60 + 0.40 * completeness) * (0.50 + 0.50 * freshness_info["score"]),
        )
        uncertainty = clamp(1.0 - evidence_quality * (0.5 + 0.5 * completeness), 0.10, 0.95)
        status = "incomplete" if (completeness < 0.50 or financial.get("status") == "incomplete") else "ok"

        limitations = ["Latest reported values only; trend and sector-relative health not yet included"]
        if status == "incomplete":
            limitations.append(f"Partial ratio coverage ({present}/{len(ratios)}) or incomplete upstream SEC data")
        if freshness_info.get("stale"):
            limitations.append(f"Health ratios rely on stale SEC filings ({freshness_info.get('age_days')} days old)")

        return agent_output(
            "financial_health",
            ticker,
            status,
            signal=signal,
            evidence_quality=evidence_quality,
            completeness=completeness,
            uncertainty=uncertainty,
            freshness=financial.get("data_freshness"),
            sources=financial.get("source_references", []),
            results={
                "ratios": ratios,
                "freshness_details": freshness_info,
                "source_group": "sec_fundamentals",
                "quality_breakdown": {
                    "upstream_financial_quality": round(upstream_q, 4),
                    "ratio_completeness_factor": round(0.60 + 0.40 * completeness, 4),
                    "freshness_score": freshness_info["score"],
                },
            },
            limitations=limitations,
        )

    def scenario_risk_agent(
        self,
        ticker: str,
        health: dict | None = None,
        forecast: dict | None = None,
        market: dict | None = None,
        reference_time: datetime | None = None,
    ) -> dict:
        ref = reference_time or self.reference_time
        health_usable = health is not None and health.get("status") in {"ok", "incomplete"} and health.get("signal") is not None
        fc_usable = forecast is not None and forecast.get("status") in {"ok", "incomplete"} and forecast.get("signal") is not None
        market_usable = market is not None and market.get("status") in {"ok", "incomplete"}

        upstream_sources: list[str] = []
        base_parts: list[tuple[float, float, float]] = []  # (signal, quality, weight)
        freshness_parts: list[dict[str, Any]] = []

        if health_usable and health:
            upstream_sources.append("financial_health")
            base_parts.append((float(health["signal"]), float(health["evidence_quality"]), 0.50))
            if (health.get("results") or {}).get("freshness_details"):
                freshness_parts.append(health["results"]["freshness_details"])
        if fc_usable and forecast:
            upstream_sources.append("ml_forecasting")
            base_parts.append((float(forecast["signal"]), float(forecast["evidence_quality"]), 0.50))
            if (forecast.get("results") or {}).get("freshness_details"):
                freshness_parts.append(forecast["results"]["freshness_details"])
        if market_usable and market and (market.get("results") or {}).get("freshness_details"):
            freshness_parts.append(market["results"]["freshness_details"])

        if not base_parts:
            all_unavailable = all(
                dep is None or dep.get("status") in {"failed", "unavailable"}
                for dep in (health, forecast)
            )
            return agent_output(
                "scenario_risk",
                ticker,
                "unavailable" if all_unavailable else "insufficient_evidence",
                evidence_quality=0.0,
                completeness=0.0,
                uncertainty=1.0,
                error="upstream_unavailable: neither financial_health nor ml_forecasting provided a usable signal"
                if all_unavailable else None,
                results={"scenarios": {}},
                limitations=[
                    "Scenario stress requires at least one usable health or forecast baseline",
                    "Scenario shocks are documented assumptions, not causal estimates",
                ],
            )

        total_w = sum(w for _, _, w in base_parts)
        base_signal = sum(s * w for s, _, w in base_parts) / total_w
        upstream_quality = sum(q * w for _, q, w in base_parts) / total_w

        # Extract optional rate and leverage sensitivity modifiers.
        debt_to_equity = ((health or {}).get("results") or {}).get("ratios", {}).get("debt_to_equity")
        leverage_penalty = 0.08 if isinstance(debt_to_equity, (int, float)) and debt_to_equity > 1.5 else 0.0
        fed_obs = (((market or {}).get("results") or {}).get("series") or {}).get("FEDFUNDS", {}).get("observations") or []
        fed_rate = fed_obs[0].get("value") if fed_obs else None
        rate_penalty = 0.05 if isinstance(fed_rate, (int, float)) and fed_rate > 4.5 else 0.0

        rev_shock_sig = clamp(base_signal - (0.30 + leverage_penalty), -1.0, 1.0)
        rate_shock_sig = clamp(base_signal - (0.15 + rate_penalty + leverage_penalty), -1.0, 1.0)
        margin_shock_sig = clamp(base_signal - 0.25, -1.0, 1.0)

        scenarios = {
            "base": {"assumption": "No shock (weighted baseline)", "signal": round(base_signal, 4)},
            "revenue_decline_10pct": {
                "assumption": "Revenue -10%, margins unchanged + leverage stress",
                "signal": round(rev_shock_sig, 4),
            },
            "rate_shock_100bp": {
                "assumption": "Interest rates +100bp",
                "signal": round(rate_shock_sig, 4),
            },
            "margin_compression_300bp": {
                "assumption": "Operating margin -300bp",
                "signal": round(margin_shock_sig, 4),
            },
            "negative_event": {
                "assumption": "Material negative event, unquantified",
                "signal": None,
            },
        }

        # Risk-adjusted expected scenario signal (distinct from raw upstream signal).
        scenario_signal = clamp(
            0.55 * base_signal + 0.20 * rev_shock_sig + 0.15 * rate_shock_sig + 0.10 * margin_shock_sig,
            -1.0,
            1.0,
        )
        completeness = (
            (0.40 if health_usable else 0.0)
            + (0.40 if fc_usable else 0.0)
            + (0.20 if market_usable else 0.0)
        )
        freshness_info = combine_freshness(freshness_parts, category="default")
        # Scenarios are assumption-based, so discount upstream quality by 0.70.
        evidence_quality = upstream_quality * 0.70 * (0.60 + 0.40 * completeness) * (0.50 + 0.50 * freshness_info["score"])
        uncertainty = clamp(0.42 + 0.35 * (1.0 - completeness) + 0.15 * (1.0 - freshness_info["score"]), 0.35, 0.92)
        status = "incomplete" if completeness < 0.50 else "ok"

        limitations = [
            "Scenario shocks are documented assumptions, not causal estimates",
            "Monte Carlo requires validated company history parameters",
        ]
        if status == "incomplete":
            limitations.append(f"Partial scenario baseline ({', '.join(upstream_sources)} only)")

        return agent_output(
            "scenario_risk",
            ticker,
            status,
            signal=scenario_signal,
            evidence_quality=evidence_quality,
            completeness=completeness,
            uncertainty=uncertainty,
            freshness=freshness_info.get("timestamp"),
            results={
                "scenarios": scenarios,
                "upstream_directional_sources": upstream_sources,
                "independence_factor": 0.60,
                "freshness_details": freshness_info,
                "quality_breakdown": {
                    "upstream_weighted_quality": round(upstream_quality, 4),
                    "assumption_discount": 0.70,
                    "completeness": round(completeness, 4),
                },
            },
            limitations=limitations,
        )

    def explainability_agent(
        self,
        ticker: str,
        forecast: dict | None = None,
        reference_time: datetime | None = None,
    ) -> dict:
        ref = reference_time or self.reference_time
        path = ROOT / "ml" / "phase3_results" / "shap_profit_growth_importance.csv"
        meta_path = ROOT / "ml" / "phase3_results" / "run_metadata.json"
        if not path.exists():
            return agent_output(
                "explainability",
                ticker,
                "unavailable",
                evidence_quality=0.0,
                completeness=0.0,
                uncertainty=1.0,
                error="shap_profit_growth_importance.csv missing",
                limitations=["Global SHAP importance file is missing"],
            )

        top = []
        with path.open() as handle:
            top = list(csv.DictReader(handle))[:10]

        if not top:
            return agent_output(
                "explainability",
                ticker,
                "unavailable",
                evidence_quality=0.0,
                completeness=0.0,
                uncertainty=1.0,
                error="shap_profit_growth_importance.csv empty",
                limitations=["Global SHAP importance file contains no features"],
            )

        artifact_date = None
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text())
                ver = str(meta.get("dataset_version") or "")
                if "_" in ver:
                    artifact_date = ver.split("_", 1)[1]
            except Exception:
                artifact_date = None
        freshness_info = assess_freshness(artifact_date, category="ml_model", reference_time=ref)

        shap_cov = min(1.0, len(top) / 10.0)
        ml_aligned = bool(forecast and forecast.get("status") in {"ok", "incomplete"})
        completeness = 0.70 * shap_cov + 0.30 * (1.0 if ml_aligned else 0.0)
        evidence_quality = (0.55 * shap_cov + 0.20 * (1.0 if ml_aligned else 0.0)) * (
            0.45 + 0.55 * freshness_info["score"]
        )
        uncertainty = clamp(1.0 - evidence_quality, 0.20, 0.90)

        limitations = ["Global SHAP importance, not a company-specific causal explanation"]
        if not ml_aligned:
            limitations.append("Live ML forecast unavailable; global SHAP ranking only")

        return agent_output(
            "explainability",
            ticker,
            "ok",
            evidence_quality=evidence_quality,
            completeness=completeness,
            uncertainty=uncertainty,
            freshness=artifact_date,
            results={
                "global_shap_top_features": top,
                "ml_forecast_aligned": ml_aligned,
                "freshness_details": freshness_info,
            },
            limitations=limitations,
        )

    def recommendation_agent(
        self,
        ticker: str,
        outputs: list[dict],
        reference_time: datetime | None = None,
    ) -> dict:
        ref = reference_time or self.reference_time
        agg = aggregate_evidence(outputs, reference_time=ref)
        disagreement = detect_disagreement(agg)
        abstention = evaluate_abstention(outputs, agg, disagreement)

        non_rec = [o for o in outputs if o.get("agent") != "recommendation_consensus"]
        overall_completeness = sum(clamp(o.get("data_completeness", 0.0)) for o in non_rec) / max(1, len(non_rec))
        overall_quality = (
            agg["weighted_quality"]
            if agg["usable_count"] > 0
            else sum(clamp(o.get("evidence_quality", 0.0)) for o in non_rec) / max(1, len(non_rec))
        )

        equal_weight_comparison = {
            "evidence_weighted_signal": agg["weighted_signal"],
            "equal_weight_signal": agg["equal_weight_signal"],
            "signal_delta": agg["signal_delta_vs_equal"],
            "effective_agent_count": agg["effective_agent_count"],
            "evidence_weights": agg["per_agent_weights"],
            "equal_weights": agg["equal_weights"],
        }

        usable_freshness = combine_freshness(
            [
                (o.get("results") or {}).get("freshness_details")
                for o in outputs
                if o.get("agent") in set(agg["usable_agents"])
            ],
            category="default",
        )

        if abstention["abstain"]:
            return agent_output(
                "recommendation_consensus",
                ticker,
                "insufficient_evidence",
                signal=None,
                evidence_quality=overall_quality,
                completeness=overall_completeness,
                uncertainty=max(0.85, agg["weighted_uncertainty"]),
                freshness=usable_freshness.get("timestamp"),
                results={
                    "stance": "INSUFFICIENT_EVIDENCE",
                    "abstained": True,
                    "abstention_gates": abstention["gates_triggered"],
                    "abstention_reasons": abstention["reasons"],
                    "raw_weighted_signal": agg["weighted_signal"],
                    "equal_weight_comparison": equal_weight_comparison,
                    "disagreement_metrics": disagreement,
                    "disagreement_range": disagreement["raw_range"],
                    "usable_agents": agg["usable_agents"],
                    "independent_source_groups": agg["independent_groups"],
                    "freshness_details": usable_freshness,
                },
                limitations=[
                    "Abstaining with INSUFFICIENT_EVIDENCE: " + "; ".join(abstention["reasons"]),
                    "Evidence-weighted signal only; not investment advice",
                ],
            )

        signal = float(agg["weighted_signal"])
        stance = "BUY" if signal > 0.35 else "SELL" if signal < -0.35 else "HOLD"
        uncertainty = clamp(
            0.20 + 0.45 * agg["weighted_uncertainty"] + 0.35 * disagreement["disagreement_score"],
            0.10,
            0.90,
        )
        return agent_output(
            "recommendation_consensus",
            ticker,
            "ok",
            signal=signal,
            evidence_quality=overall_quality,
            completeness=overall_completeness,
            uncertainty=uncertainty,
            freshness=usable_freshness.get("timestamp"),
            results={
                "stance": stance,
                "abstained": False,
                "abstention_gates": [],
                "abstention_reasons": [],
                "equal_weight_comparison": equal_weight_comparison,
                "disagreement_metrics": disagreement,
                "disagreement_range": disagreement["raw_range"],
                "usable_agents": agg["usable_agents"],
                "independent_source_groups": agg["independent_groups"],
                "freshness_details": usable_freshness,
            },
            limitations=[
                "Evidence-weighted signal only; not investment advice",
                "No licensed price/backtest evidence included",
            ],
        )

    def run(
        self,
        ticker: str,
        query: str | None = None,
        features: dict | None = None,
        reference_time: datetime | None = None,
    ) -> dict:
        ref = reference_time or self.reference_time
        started = time.perf_counter()
        run_id = f"evidence_{uuid.uuid4().hex[:12]}"

        tasks: dict[str, Callable[[], dict]] = {
            "financial_data": lambda: self.financial_data_agent(ticker, reference_time=ref),
            "market_data": lambda: self.market_data_agent(ticker, reference_time=ref),
            "news_event": lambda: self.news_event_agent(ticker, query, reference_time=ref),
            "document_rag": lambda: self.document_rag_agent(ticker, query, reference_time=ref),
            "ml_forecasting": lambda: self.ml_forecasting_agent(ticker, features, reference_time=ref),
        }
        outputs: dict[str, dict] = {}
        parallel_started = time.perf_counter()
        pool = ThreadPoolExecutor(max_workers=len(tasks))
        try:
            futures = {pool.submit(_timed_execute, name, ticker, fn): name for name, fn in tasks.items()}
            for future, name in futures.items():
                try:
                    outputs[name] = future.result(timeout=self.timeout_seconds)
                except FutureTimeout:
                    outputs[name] = agent_output(
                        name,
                        ticker,
                        "failed",
                        completeness=0.0,
                        uncertainty=1.0,
                        error="timeout",
                        limitations=["Agent timed out; other agents continued"],
                        execution_time_ms=int(self.timeout_seconds * 1000),
                    )
                except Exception as exc:
                    outputs[name] = agent_output(
                        name,
                        ticker,
                        "failed",
                        completeness=0.0,
                        uncertainty=1.0,
                        error=str(exc),
                    )
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        parallel_ms = int((time.perf_counter() - parallel_started) * 1000)

        outputs["financial_health"] = _timed_execute(
            "financial_health",
            ticker,
            lambda: self.financial_health_agent(ticker, outputs.get("financial_data"), reference_time=ref),
        )
        outputs["scenario_risk"] = _timed_execute(
            "scenario_risk",
            ticker,
            lambda: self.scenario_risk_agent(
                ticker,
                outputs.get("financial_health"),
                outputs.get("ml_forecasting"),
                outputs.get("market_data"),
                reference_time=ref,
            ),
        )
        outputs["explainability"] = _timed_execute(
            "explainability",
            ticker,
            lambda: self.explainability_agent(ticker, outputs.get("ml_forecasting"), reference_time=ref),
        )

        ordered = [
            outputs[name]
            for name in [
                "financial_data",
                "market_data",
                "news_event",
                "document_rag",
                "ml_forecasting",
                "financial_health",
                "scenario_risk",
                "explainability",
            ]
        ]
        recommendation = _timed_execute(
            "recommendation_consensus",
            ticker,
            lambda: self.recommendation_agent(ticker, ordered, reference_time=ref),
        )
        ordered.append(recommendation)

        validation = {o["agent"]: validate_agent_output(o) for o in ordered}
        total_ms = int((time.perf_counter() - started) * 1000)
        telemetry = compute_run_telemetry(
            ordered,
            validation,
            parallel_stage_ms=parallel_ms,
            total_execution_ms=total_ms,
            reference_time=ref,
        )

        non_ok = any(o["status"] != "ok" for o in ordered)
        all_failed = all(o["status"] in {"failed", "unavailable"} for o in ordered[:-1])
        run_status = "failed" if all_failed else ("partial" if non_ok else "completed")

        payload = {
            "run_id": run_id,
            "ticker": ticker.upper(),
            "schema_version": SCHEMA_VERSION,
            "status": run_status,
            "execution_ms": total_ms,
            "agents": ordered,
            "recommendation": recommendation,
            "validation_errors": {k: v for k, v in validation.items() if v},
            "telemetry": telemetry,
        }
        return payload


def persist_evidence_run(db: Any, run_payload: dict[str, Any]) -> bool:
    """Persist an EvidenceSupervisor run and per-agent traces to the database."""
    if db is None:
        return False
    from backend.app.models.multi_agent import AgentExecutionTrace, OrchestrationRun

    try:
        rec = run_payload.get("recommendation") or {}
        rec_res = rec.get("results") or {}
        telemetry = run_payload.get("telemetry") or {}
        schema_val = telemetry.get("schema_validity") or {}
        eq = telemetry.get("evidence_quality") or {}
        dc = telemetry.get("data_completeness") or {}
        disagree = rec_res.get("disagreement_metrics") or {}
        stance = str(rec_res.get("stance") or "INSUFFICIENT_EVIDENCE")
        abstained = bool(rec_res.get("abstained") or stance == "INSUFFICIENT_EVIDENCE")

        run_row = OrchestrationRun(
            run_id=run_payload["run_id"],
            ticker=run_payload["ticker"],
            status=str(run_payload["status"]).upper(),
            run_mode="evidence_weighted",
            consensus_stance=stance,
            confidence_score=float(rec.get("evidence_quality") or 0.0),
            success_rate=float(telemetry.get("success_rate") or 0.0),
            schema_validity_rate=float(schema_val.get("validity_rate") or 0.0),
            mean_evidence_quality=float(eq.get("mean_all") or 0.0),
            mean_completeness=float(dc.get("mean_all") or 0.0),
            disagreement_score=float(disagree.get("disagreement_score") or 0.0),
            abstained=abstained,
            executive_summary=(
                f"Evidence-weighted run for {run_payload['ticker']}: stance {stance}, "
                f"success_rate {telemetry.get('success_rate', 0.0):.0%}, "
                f"schema_validity {schema_val.get('validity_rate', 0.0):.0%}, "
                f"mean_quality {eq.get('mean_all', 0.0):.2f}."
            ),
            full_dossier_json=json.dumps(run_payload, default=str),
            total_execution_ms=int(run_payload.get("execution_ms") or 0),
            created_at=datetime.utcnow(),
            completed_at=datetime.utcnow(),
        )
        db.add(run_row)
        per_agent_valid = schema_val.get("per_agent") or {}
        for agent_out in run_payload.get("agents", []):
            name = agent_out.get("agent", "unknown")
            db.add(
                AgentExecutionTrace(
                    run_id=run_payload["run_id"],
                    agent_id=name,
                    agent_name=name.replace("_", " ").title(),
                    status=str(agent_out.get("status") or "failed").upper(),
                    confidence_score=float(agent_out.get("evidence_quality") or 0.0),
                    evidence_quality=float(agent_out.get("evidence_quality") or 0.0),
                    data_completeness=float(agent_out.get("data_completeness") or 0.0),
                    data_freshness=str(agent_out.get("data_freshness")) if agent_out.get("data_freshness") else None,
                    schema_valid=bool(per_agent_valid.get(name, True)),
                    execution_time_ms=int(agent_out.get("execution_time_ms") or 0),
                    input_context_json=json.dumps({"ticker": run_payload["ticker"]}),
                    output_data_json=json.dumps(agent_out.get("results") or {}, default=str),
                    error_message=agent_out.get("error"),
                    created_at=datetime.utcnow(),
                )
            )
        db.commit()
        return True
    except Exception:
        db.rollback()
        return False


def get_agent_telemetry_summary(db: Any, limit: int = 50) -> dict[str, Any]:
    """Aggregate execution time, success rate, schema validity, and evidence quality across runs."""
    from backend.app.models.multi_agent import AgentExecutionTrace, OrchestrationRun

    runs = (
        db.query(OrchestrationRun)
        .order_by(OrchestrationRun.created_at.desc())
        .limit(limit)
        .all()
    )
    run_ids = [r.run_id for r in runs]
    traces = (
        db.query(AgentExecutionTrace).filter(AgentExecutionTrace.run_id.in_(run_ids)).all()
        if run_ids else []
    )

    per_agent_stats: dict[str, dict[str, Any]] = {}
    for t in traces:
        bucket = per_agent_stats.setdefault(
            t.agent_id,
            {
                "runs": 0,
                "successes": 0,
                "schema_valid_count": 0,
                "exec_times_ms": [],
                "qualities": [],
                "completeness_vals": [],
            },
        )
        bucket["runs"] += 1
        if str(t.status).upper() in {"OK", "COMPLETED"}:
            bucket["successes"] += 1
        if t.schema_valid is not False:
            bucket["schema_valid_count"] += 1
        bucket["exec_times_ms"].append(int(t.execution_time_ms or 0))
        if t.evidence_quality is not None:
            bucket["qualities"].append(float(t.evidence_quality))
        if t.data_completeness is not None:
            bucket["completeness_vals"].append(float(t.data_completeness))

    agents_summary = {}
    for agent_id, stats in per_agent_stats.items():
        n = max(1, stats["runs"])
        agents_summary[agent_id] = {
            "runs": stats["runs"],
            "success_rate": round(stats["successes"] / n, 4),
            "schema_validity_rate": round(stats["schema_valid_count"] / n, 4),
            "avg_execution_ms": round(sum(stats["exec_times_ms"]) / n, 2),
            "mean_evidence_quality": round(sum(stats["qualities"]) / len(stats["qualities"]), 4)
            if stats["qualities"] else None,
            "mean_completeness": round(sum(stats["completeness_vals"]) / len(stats["completeness_vals"]), 4)
            if stats["completeness_vals"] else None,
        }

    total_runs = len(runs)
    return {
        "total_runs": total_runs,
        "avg_execution_ms": round(sum(r.total_execution_ms for r in runs) / max(1, total_runs), 2)
        if total_runs else 0.0,
        "mean_success_rate": round(
            sum(r.success_rate for r in runs if r.success_rate is not None)
            / max(1, sum(1 for r in runs if r.success_rate is not None)),
            4,
        ) if any(r.success_rate is not None for r in runs) else None,
        "mean_schema_validity_rate": round(
            sum(r.schema_validity_rate for r in runs if r.schema_validity_rate is not None)
            / max(1, sum(1 for r in runs if r.schema_validity_rate is not None)),
            4,
        ) if any(r.schema_validity_rate is not None for r in runs) else None,
        "mean_evidence_quality": round(
            sum(r.mean_evidence_quality for r in runs if r.mean_evidence_quality is not None)
            / max(1, sum(1 for r in runs if r.mean_evidence_quality is not None)),
            4,
        ) if any(r.mean_evidence_quality is not None for r in runs) else None,
        "abstention_rate": round(
            sum(1 for r in runs if r.abstained or r.consensus_stance == "INSUFFICIENT_EVIDENCE") / max(1, total_runs),
            4,
        ) if total_runs else 0.0,
        "per_agent": agents_summary,
    }
