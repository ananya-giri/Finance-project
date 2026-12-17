"""Phase 9: watchlist, portfolio, comparison, automated reports.

Aggregates existing verified signals only: latest orchestration run,
FinBERT sentiment, stored metrics, Phase 2 distress probability.
Missing signals are reported as unavailable, never filled in.
"""

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def _ticker(value: str) -> str:
    return (value or "").upper().strip()


def watchlist_list(db) -> List[Dict[str, Any]]:
    from backend.app.models.portfolio import WatchlistItem

    rows = db.query(WatchlistItem).order_by(WatchlistItem.created_at.asc()).all()
    return [
        {"id": r.id, "ticker": r.ticker, "note": r.note,
         "created_at": r.created_at.isoformat() if r.created_at else None,
         **_signal_snapshot(db, r.ticker)}
        for r in rows
    ]


def watchlist_add(db, ticker: str, note: Optional[str] = None) -> Dict[str, Any]:
    from backend.app.models.portfolio import WatchlistItem

    ticker = _ticker(ticker)
    if not ticker:
        return {"available": False, "reason": "ticker required"}
    existing = db.query(WatchlistItem).filter(WatchlistItem.ticker == ticker).first()
    if existing:
        return {"available": True, "already_present": True, "ticker": ticker}
    db.add(WatchlistItem(ticker=ticker, note=note))
    db.commit()
    return {"available": True, "added": ticker}


def watchlist_remove(db, ticker: str) -> Dict[str, Any]:
    from backend.app.models.portfolio import WatchlistItem

    ticker = _ticker(ticker)
    row = db.query(WatchlistItem).filter(WatchlistItem.ticker == ticker).first()
    if not row:
        return {"available": False, "reason": f"{ticker} not on watchlist"}
    db.delete(row)
    db.commit()
    return {"available": True, "removed": ticker}


def holding_upsert(db, ticker: str, weight_pct: float) -> Dict[str, Any]:
    from backend.app.models.portfolio import PortfolioHolding

    ticker = _ticker(ticker)
    if not ticker or weight_pct is None or not (0 < float(weight_pct) <= 100):
        return {"available": False, "reason": "ticker and weight_pct in (0, 100] required"}
    row = db.query(PortfolioHolding).filter(PortfolioHolding.ticker == ticker).first()
    if row:
        row.weight_pct = float(weight_pct)
    else:
        db.add(PortfolioHolding(ticker=ticker, weight_pct=float(weight_pct)))
    db.commit()
    return {"available": True, "ticker": ticker, "weight_pct": float(weight_pct)}


def holding_remove(db, ticker: str) -> Dict[str, Any]:
    from backend.app.models.portfolio import PortfolioHolding

    ticker = _ticker(ticker)
    row = db.query(PortfolioHolding).filter(PortfolioHolding.ticker == ticker).first()
    if not row:
        return {"available": False, "reason": f"{ticker} not held"}
    db.delete(row)
    db.commit()
    return {"available": True, "removed": ticker}


def _normalize_legacy_stance(stance: Optional[str]) -> Optional[str]:
    if not stance:
        return None
    upper = stance.upper().strip()
    if upper == "INSUFFICIENT_EVIDENCE":
        return upper
    if upper in {"STRONG_BUY", "BUY", "HOLD", "REDUCE", "RISK_OFF", "SELL"}:
        from backend.app.services.performance_advisory import (
            map_signal_to_posture,
        )
        legacy_scores = {
            "STRONG_BUY": 0.65,
            "BUY": 0.35,
            "HOLD": 0.0,
            "REDUCE": -0.35,
            "RISK_OFF": -0.35,
            "SELL": -0.65,
        }
        return map_signal_to_posture(legacy_scores[upper])
    return upper


def _signal_snapshot(db, ticker: str) -> Dict[str, Any]:
    """Latest stance/conviction + sentiment for one ticker."""
    from backend.app.models.multi_agent import OrchestrationRun
    from backend.app.services.sentiment_service import ticker_sentiment

    snapshot: Dict[str, Any] = {"stance": None, "conviction": None,
                                "sentiment_mean": None, "sentiment_events": 0}
    try:
        run = (
            db.query(OrchestrationRun)
            .filter(OrchestrationRun.ticker == ticker)
            .order_by(OrchestrationRun.created_at.desc())
            .first()
        )
        if run:
            snapshot["stance"] = _normalize_legacy_stance(run.consensus_stance)
            snapshot["conviction"] = run.confidence_score
            snapshot["run_status"] = run.status
    except Exception:
        logger.exception("[Portfolio] run lookup failed for %s", ticker)
    try:
        sentiment = ticker_sentiment(db, ticker)
        if sentiment.get("available"):
            snapshot["sentiment_mean"] = sentiment.get("mean_score_0_1")
            snapshot["sentiment_events"] = sentiment.get("events", 0)
    except Exception:
        logger.exception("[Portfolio] sentiment failed for %s", ticker)
    return snapshot


def portfolio_summary(db) -> Dict[str, Any]:
    from backend.app.models.portfolio import PortfolioHolding

    rows = db.query(PortfolioHolding).order_by(PortfolioHolding.weight_pct.desc()).all()
    if not rows:
        return {"available": False, "reason": "no holdings yet", "holdings": []}
    total_weight = sum(r.weight_pct for r in rows)
    holdings = []
    weighted_sentiment, sentiment_weight = 0.0, 0.0
    weighted_conviction, conviction_weight = 0.0, 0.0
    hhi = 0.0
    for row in rows:
        share = row.weight_pct / total_weight if total_weight else 0.0
        hhi += share * share
        snapshot = _signal_snapshot(db, row.ticker)
        if snapshot["sentiment_mean"] is not None:
            weighted_sentiment += share * snapshot["sentiment_mean"]
            sentiment_weight += share
        if snapshot["conviction"] is not None:
            weighted_conviction += share * snapshot["conviction"]
            conviction_weight += share
        holdings.append({
            "ticker": row.ticker,
            "weight_pct": row.weight_pct,
            "normalized_share": round(share, 4),
            **snapshot,
        })
    return {
        "available": True,
        "holdings": holdings,
        "total_weight_pct": round(total_weight, 2),
        "weights_sum_to_100": abs(total_weight - 100.0) < 0.01,
        "concentration_hhi": round(hhi, 4),
        "concentration_label": (
            "highly concentrated" if hhi > 0.25
            else "moderately concentrated" if hhi > 0.15
            else "diversified"
        ),
        "weighted_sentiment_mean": (
            round(weighted_sentiment / sentiment_weight, 4) if sentiment_weight else None
        ),
        "weighted_conviction": (
            round(weighted_conviction / conviction_weight, 4) if conviction_weight else None
        ),
        "coverage_note": (
            f"Sentiment covers {sentiment_weight:.0%} of weight, conviction "
            f"{conviction_weight:.0%}; uncovered holdings have no recent signal."
        ),
    }


def compare_companies(db, tickers: List[str]) -> Dict[str, Any]:
    from backend.app.models.company import Company
    from backend.app.models.structured_metrics import StructuredMetric

    rows = []
    seen = set()
    for raw in tickers[:6]:
        ticker = _ticker(raw)
        if not ticker or ticker in seen:
            continue
        seen.add(ticker)
        company = db.query(Company).filter(Company.ticker == ticker).first()
        latest = None
        if company:
            latest = (
                db.query(StructuredMetric)
                .filter(StructuredMetric.company_id == company.id,
                        StructuredMetric.period_type == "ANNUAL")
                .order_by(StructuredMetric.period_end_date.desc())
                .first()
            )
            if not latest:
                latest = (
                    db.query(StructuredMetric)
                    .filter(StructuredMetric.company_id == company.id)
                    .order_by(StructuredMetric.period_end_date.desc())
                    .first()
                )
        rows.append({
            "ticker": ticker,
            "ingested": company is not None,
            "name": company.name if company else None,
            "sector": company.sector if company else None,
            "latest_annual_period": latest.fiscal_period if latest else None,
            "revenue": latest.revenue if latest else None,
            "ebitda": getattr(latest, "ebitda", None) if latest else None,
            "net_profit": latest.net_profit if latest else None,
            "free_cash_flow": getattr(latest, "free_cash_flow", None) if latest else None,
            "operating_margin": latest.operating_margin if latest else None,
            "roe": getattr(latest, "roe", None) if latest else None,
            "debt_ratio": getattr(latest, "debt_ratio", None) if latest else None,
            "eps": getattr(latest, "eps", None) if latest else None,
            **_signal_snapshot(db, ticker),
        })
    return {"available": True, "companies": rows,
            "note": "Missing values mean no stored data or run yet, not zero."}


def generate_report(db, ticker: str) -> Dict[str, Any]:
    """Automated markdown report aggregating verified signals."""
    from datetime import datetime

    from backend.app.services.impact_assessment import ImpactAssessmentService
    from backend.app.services.monte_carlo import monte_carlo
    from backend.app.services.rag_service import RAGService

    ticker = _ticker(ticker)
    comparison = compare_companies(db, [ticker])["companies"][0]
    snapshot = _signal_snapshot(db, ticker)
    impact = ImpactAssessmentService.assess_company(db, ticker, persist=False)
    simulation = monte_carlo(db, ticker, quarters=12, paths=5000)
    evidence = RAGService.search_evidence(
        db, f"{ticker} risk factors revenue outlook", ticker=ticker, top_k=3
    )

    def fmt(value, suffix=""):
        return f"{value:,.2f}{suffix}" if isinstance(value, (int, float)) else "unavailable"

    lines = [
        f"# FinIntel Automated Report — {ticker}",
        f"Generated {datetime.utcnow().isoformat()}Z from stored data and live signals.",
        "",
        "## Snapshot",
        f"- Company: {comparison.get('name') or 'unavailable'} ({comparison.get('sector') or 'sector unavailable'})",
        f"- Latest annual period: {comparison.get('latest_annual_period') or 'unavailable'}",
        f"- Revenue: {fmt(comparison.get('revenue'))}; net profit: {fmt(comparison.get('net_profit'))}",
        f"- Operating margin: {fmt(comparison.get('operating_margin'))}",
        f"- Latest agent stance: {snapshot.get('stance') or 'no run yet'}"
        + (f" (conviction {snapshot['conviction']:.1%})" if snapshot.get("conviction") is not None else ""),
        f"- FinBERT sentiment mean: {fmt(snapshot.get('sentiment_mean'))} "
        f"over {snapshot.get('sentiment_events', 0)} events",
        "",
        "## Event Impact",
    ]
    if impact.get("aggregate_impact") is not None:
        aggregate = impact.get("aggregate_impact") or {}
        lines.append(
            f"- Events assessed: {impact.get('events_assessed', 'unavailable')}; "
            f"net revenue impact {fmt(aggregate.get('revenue_impact_pct'), '%')}; "
            f"stance {impact.get('stance') or 'unavailable'} "
            f"(coefficients are documented priors, not causal estimates)."
        )
    else:
        lines.append(f"- Unavailable: {impact.get('message', 'no assessed events')}")
    lines += ["", "## Monte Carlo (12 quarters, 5,000 paths)"]
    if simulation.get("available"):
        pct = simulation["final_revenue_percentiles"]
        lines.append(
            f"- Final quarterly revenue p5 {fmt(pct['p5'])}, p50 {fmt(pct['p50'])}, "
            f"p95 {fmt(pct['p95'])}; probability below start "
            f"{simulation['probability_revenue_below_start']:.1%}. "
            "Simulation spread under stated assumptions, not a forecast."
        )
    else:
        lines.append(f"- Unavailable: {simulation.get('reason')}")
    lines += ["", "## Evidence (hybrid RAG)"]
    if evidence.get("evidence"):
        for ev in evidence["evidence"]:
            lines.append(
                f"- [{ev['title']}] chunk {ev['chunk_index']}, similarity "
                f"{ev['similarity_score']}: {ev['text'][:220].strip()}…"
            )
    else:
        lines.append("- No indexed evidence for this ticker.")
    lines += [
        "",
        "## Limits",
        "- ML forecasts may be suppressed when live inputs are out of distribution.",
        "- Impact coefficients and scenario assumptions are disclosed priors.",
        "- This report aggregates system signals; it is not investment advice.",
    ]
    return {"available": True, "ticker": ticker, "markdown": "\n".join(lines)}
