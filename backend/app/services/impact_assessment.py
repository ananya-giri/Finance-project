"""FR-024–FR-027: Impact Assessment Engine.

Assesses stored external events (FR-007–FR-009) against one company and
quantifies the expected direction and size of impact on revenue, EBITDA,
profitability, costs, cash flow and market share, with a confidence score
per event and in aggregate.

Honesty note: the channel coefficients below are transparent, documented
priors chosen by the developers — they are NOT learned causal effects.
Phase 5 replaces them with historically estimated relationships. Every
result carries its assumptions so the numbers are never read as measured
facts. Sample/seed events are excluded unless explicitly requested.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from backend.app.models.company import Company
from backend.app.models.impact_assessment import ImpactAssessmentRun
from backend.app.models.market_intelligence import MarketIntelligenceEvent
from backend.app.models.structured_metrics import StructuredMetric

logger = logging.getLogger("impact_assessment")

# Revenue-scale anchor magnitude (%) by event severity.
SEVERITY_MAGNITUDE_PCT = {"LOW": 0.5, "MEDIUM": 1.5, "HIGH": 3.5, "CRITICAL": 7.0}

# Channel multipliers per FR-009 impact category:
# (revenue, ebitda, profitability_pp, costs, cash_flow, market_share_pp)
CHANNELS = {
    "FINANCIAL": (0.6, 0.8, 0.5, 0.2, 0.9, 0.1),
    "REGULATORY": (0.5, 0.7, 0.6, 1.0, 0.6, 0.3),
    "POLITICAL": (0.8, 0.9, 0.7, 0.8, 0.7, 0.4),
    "ENVIRONMENTAL": (0.4, 0.6, 0.5, 1.1, 0.8, 0.2),
    "SUPPLY_CHAIN": (1.0, 1.1, 0.9, 1.2, 1.0, 0.6),
    "COMPETITIVE": (1.0, 0.8, 0.8, 0.3, 0.7, 1.2),
}
DIMENSIONS = (
    "revenue_impact_pct",
    "ebitda_impact_pct",
    "profitability_impact_pp",
    "cost_impact_pct",
    "cash_flow_impact_pct",
    "market_share_impact_pp",
)
# Categories where a negative event raises costs (and a positive one lowers them).
COST_INVERSE_CATEGORIES = {"REGULATORY", "ENVIRONMENTAL", "SUPPLY_CHAIN", "POLITICAL"}
AGGREGATE_CAPS = {
    "revenue_impact_pct": 25.0,
    "ebitda_impact_pct": 35.0,
    "profitability_impact_pp": 10.0,
    "cost_impact_pct": 30.0,
    "cash_flow_impact_pct": 35.0,
    "market_share_impact_pp": 5.0,
}


def _json_list(value: Optional[str]) -> List[str]:
    try:
        parsed = json.loads(value or "[]")
        return [str(v) for v in parsed] if isinstance(parsed, list) else []
    except Exception:
        return []


def _latest_metrics(db: Session, company_id: int) -> Optional[StructuredMetric]:
    for period_type in ("ANNUAL", "QUARTERLY"):
        row = (
            db.query(StructuredMetric)
            .filter(
                StructuredMetric.company_id == company_id,
                StructuredMetric.period_type == period_type,
            )
            .order_by(StructuredMetric.period_end_date.desc())
            .first()
        )
        if row:
            return row
    return None


def _relevance(event: MarketIntelligenceEvent, company: Company) -> Dict[str, Any]:
    tickers = [t.upper() for t in _json_list(event.affected_tickers)]
    sectors = [s.lower() for s in _json_list(event.affected_sectors)]
    company_terms = {
        (company.sector or "").lower(),
        (company.industry or "").lower(),
    }
    if company.ticker.upper() in tickers:
        return {"score": 1.0, "basis": "company explicitly named in event"}
    if sectors and any(s and (s in company_terms or any(s in term or term in s for term in company_terms if term)) for s in sectors):
        return {"score": 0.7, "basis": "sector/industry match"}
    if not tickers and not sectors:
        return {"score": 0.4, "basis": "generic macro event (no ticker/sector tags)"}
    return {"score": 0.25, "basis": "no direct ticker/sector match; spillover only"}


def assess_event(event: MarketIntelligenceEvent, company: Company, metrics: Optional[StructuredMetric]) -> Dict[str, Any]:
    severity = (event.severity or "MEDIUM").upper()
    magnitude = SEVERITY_MAGNITUDE_PCT.get(severity, 1.5)
    sentiment = (event.sentiment or "NEUTRAL").upper()
    direction = 1.0 if sentiment == "POSITIVE" else (-1.0 if sentiment == "NEGATIVE" else 0.0)
    category = (event.impact_category or "FINANCIAL").upper()
    channels = CHANNELS.get(category, CHANNELS["FINANCIAL"])
    relevance = _relevance(event, company)

    # Company exposure adjustments from real stored metrics.
    leverage_factor = 1.0
    margin_buffer = 1.0
    if metrics is not None:
        if metrics.debt_ratio is not None:
            leverage_factor = 1.0 + max(0.0, min(float(metrics.debt_ratio), 1.0)) * 0.5
        if metrics.operating_margin is not None:
            margin_buffer = 1.0 - max(0.0, min(float(metrics.operating_margin), 0.5)) * 0.6

    base = direction * magnitude * relevance["score"]
    impacts = {}
    for dimension, multiplier in zip(DIMENSIONS, channels):
        value = base * multiplier
        if dimension == "cost_impact_pct" and category in COST_INVERSE_CATEGORIES:
            value = -value
        if dimension in {"cash_flow_impact_pct", "profitability_impact_pp"}:
            value *= leverage_factor
        if dimension == "profitability_impact_pp" and value < 0:
            value *= margin_buffer
        impacts[dimension] = round(value, 3)

    data_completeness = 0.6 if metrics is None else 1.0
    confidence = float(event.confidence_score or 0.5) * (0.5 + 0.5 * relevance["score"]) * data_completeness
    confidence = round(max(0.05, min(confidence, 0.9)), 3)

    return {
        "event_id": event.id,
        "title": event.title,
        "event_type": event.event_type,
        "impact_category": category,
        "severity": severity,
        "sentiment": sentiment,
        "source": event.source,
        "source_url": event.source_url,
        "event_date": event.event_date.isoformat() if event.event_date else None,
        "relevance": relevance,
        "direction": "positive" if direction > 0 else ("negative" if direction < 0 else "neutral"),
        **impacts,
        "confidence": confidence,
        "relationship": (
            f"{category.title()} event ({severity.lower()} severity, {sentiment.lower()}) "
            f"affects {company.ticker} via {relevance['basis']}; "
            f"estimated revenue impact {impacts['revenue_impact_pct']:+.2f}%, "
            f"EBITDA {impacts['ebitda_impact_pct']:+.2f}%, "
            f"costs {impacts['cost_impact_pct']:+.2f}%."
        ),
    }


class ImpactAssessmentService:
    """FR-024–FR-027 service entry points."""

    @staticmethod
    def assess_company(
        db: Session,
        ticker: str,
        include_sample: bool = False,
        max_events: int = 50,
        persist: bool = True,
    ) -> Dict[str, Any]:
        ticker = (ticker or "").upper().strip()
        company = db.query(Company).filter(Company.ticker == ticker).first()
        if not company:
            return {"status": "NOT_FOUND", "ticker": ticker, "message": f"ticker {ticker} not found"}

        query = db.query(MarketIntelligenceEvent).order_by(
            MarketIntelligenceEvent.event_date.desc()
        )
        if not include_sample:
            query = query.filter(MarketIntelligenceEvent.source != "SAMPLE_SEED")
        events = query.limit(max_events).all()
        metrics = _latest_metrics(db, company.id)

        assessments = [assess_event(event, company, metrics) for event in events]

        aggregate: Dict[str, float] = {}
        for dimension in DIMENSIONS:
            total = sum(a[dimension] for a in assessments)
            cap = AGGREGATE_CAPS[dimension]
            aggregate[dimension] = round(max(-cap, min(total, cap)), 3)

        if assessments:
            weights = [a["confidence"] for a in assessments]
            overall_confidence = round(
                sum(w * w for w in weights) / max(sum(weights), 1e-9), 3
            )
        else:
            overall_confidence = 0.0

        # Absolute estimates from the latest stored metrics, when available.
        absolute: Dict[str, Optional[float]] = {}
        if metrics is not None:
            if metrics.revenue is not None:
                absolute["revenue_impact_usd"] = round(
                    metrics.revenue * aggregate["revenue_impact_pct"] / 100.0, 2
                )
                operating_costs = None
                if metrics.ebit is not None:
                    operating_costs = metrics.revenue - metrics.ebit
                absolute["cost_impact_usd"] = (
                    round(operating_costs * aggregate["cost_impact_pct"] / 100.0, 2)
                    if operating_costs
                    else None
                )
            if metrics.ebitda is not None:
                absolute["ebitda_impact_usd"] = round(
                    metrics.ebitda * aggregate["ebitda_impact_pct"] / 100.0, 2
                )
            if metrics.operating_cash_flow is not None:
                absolute["cash_flow_impact_usd"] = round(
                    metrics.operating_cash_flow * aggregate["cash_flow_impact_pct"] / 100.0, 2
                )

        net = aggregate["revenue_impact_pct"] + aggregate["ebitda_impact_pct"]
        stance = "NET_POSITIVE" if net > 0.5 else ("NET_NEGATIVE" if net < -0.5 else "BROADLY_NEUTRAL")
        summary = (
            f"{len(assessments)} external event(s) assessed for {ticker}: {stance}. "
            f"Aggregate estimated impact — revenue {aggregate['revenue_impact_pct']:+.2f}%, "
            f"EBITDA {aggregate['ebitda_impact_pct']:+.2f}%, "
            f"profitability {aggregate['profitability_impact_pp']:+.2f} pp, "
            f"costs {aggregate['cost_impact_pct']:+.2f}%, "
            f"cash flow {aggregate['cash_flow_impact_pct']:+.2f}%, "
            f"market share {aggregate['market_share_impact_pp']:+.2f} pp. "
            f"Overall confidence {overall_confidence:.2f}."
        )
        if not assessments:
            summary = (
                f"No eligible external events stored for {ticker}. "
                "Collect live news/events first; sample seed events are excluded by default."
            )

        result = {
            "status": "COMPLETED",
            "ticker": ticker,
            "company_name": company.name,
            "sector": company.sector,
            "events_assessed": len(assessments),
            "include_sample": include_sample,
            "stance": stance,
            "aggregate_impact": aggregate,
            "absolute_estimates": absolute,
            "overall_confidence": overall_confidence,
            "summary": summary,
            "event_assessments": assessments,
            "baseline_metrics_period": metrics.fiscal_period if metrics else None,
            "assumptions": [
                "Severity anchors: LOW 0.5%, MEDIUM 1.5%, HIGH 3.5%, CRITICAL 7% revenue-scale magnitude.",
                "Category channel coefficients are transparent developer priors, not learned causal effects (Phase 5 estimates them from history).",
                "Relevance: named ticker 1.0, sector match 0.7, generic macro 0.4, spillover 0.25.",
                "Leverage (debt ratio) amplifies cash-flow/profitability impact; operating margin buffers negative profitability impact.",
                "Aggregate impacts are capped to avoid implausible sums; sample seed events excluded unless requested.",
            ],
            "fr_coverage": ["FR-024", "FR-025", "FR-026", "FR-027"],
        }

        if persist:
            run = ImpactAssessmentRun(
                company_id=company.id,
                ticker=ticker,
                status="COMPLETED",
                events_assessed=len(assessments),
                net_revenue_impact_pct=aggregate["revenue_impact_pct"],
                net_ebitda_impact_pct=aggregate["ebitda_impact_pct"],
                net_profitability_impact_pp=aggregate["profitability_impact_pp"],
                net_cost_impact_pct=aggregate["cost_impact_pct"],
                net_cash_flow_impact_pct=aggregate["cash_flow_impact_pct"],
                net_market_share_impact_pp=aggregate["market_share_impact_pp"],
                overall_confidence=overall_confidence,
                summary=summary,
                result_json=json.dumps(result),
            )
            db.add(run)
            db.commit()
            db.refresh(run)
            result["run_id"] = run.id
            result["created_at"] = run.created_at.isoformat() if run.created_at else None
        return result

    @staticmethod
    def history(db: Session, ticker: Optional[str] = None, limit: int = 20) -> List[Dict[str, Any]]:
        query = db.query(ImpactAssessmentRun).order_by(ImpactAssessmentRun.created_at.desc())
        if ticker:
            query = query.filter(ImpactAssessmentRun.ticker == ticker.upper())
        return [
            {
                "run_id": run.id,
                "ticker": run.ticker,
                "status": run.status,
                "events_assessed": run.events_assessed,
                "net_revenue_impact_pct": run.net_revenue_impact_pct,
                "net_ebitda_impact_pct": run.net_ebitda_impact_pct,
                "overall_confidence": run.overall_confidence,
                "summary": run.summary,
                "created_at": run.created_at.isoformat() if run.created_at else None,
            }
            for run in query.limit(limit).all()
        ]
