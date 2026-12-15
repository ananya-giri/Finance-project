import logging
from typing import Dict, Any, List, Optional
from backend.app.services.agents.base_agent import (
    BaseAgent, AgentContext, AgentResult, evidence_confidence,
)
from backend.app.services.decision_engine import assess_freshness, combine_freshness
from backend.app.models.company import Company
from backend.app.models.market_intelligence import EconomicIndicator
from backend.app.models.structured_metrics import StructuredMetric

logger = logging.getLogger("industry_intelligence_agent")

# Sector -> industry-growth proxy symbol (sector ETF 1-year change, Phase 1).
_SECTOR_PROXY = [
    (("semiconductor",), "GROWTH-SEMICONDUCTOR"),
    (("tech", "software", "consumer electronics"), "GROWTH-TECH"),
    (("energy", "renewable", "solar"), "GROWTH-CLEAN-ENERGY"),
    (("health", "pharma", "biotech"), "GROWTH-HEALTHCARE"),
    (("financ", "bank", "insurance"), "GROWTH-FINTECH"),
]


class IndustryIntelligenceAgent(BaseAgent):
    """
    Industry Intelligence Agent (Phase 4: data-driven).

    Sector growth comes from the stored sector-ETF proxy indicator (1-year
    price change, labelled a proxy — not industry revenue CAGR). Moat is a
    disclosed heuristic from the company's own margins/ROE/FCF margin.
    Missing inputs lower confidence and are reported, never replaced with
    hardcoded sector assumptions.
    """
    agent_id: str = "INDUSTRY_INTELLIGENCE"
    name: str = "Industry Intelligence Agent"
    role: str = "Industry Dynamics & Competitive Moat Specialist"
    description: str = "Evaluates sector growth proxy, competitive moat heuristic from company financials, and lifecycle phase."
    version: str = "2.0.0"
    capabilities: List[str] = [
        "Sector Growth Proxy Assessment (sector ETF 1-year change)",
        "Moat Heuristic from Margins/ROE/FCF Margin (disclosed formula)",
        "Industry Lifecycle Classification from proxy growth",
        "Evidence-based confidence",
    ]

    def execute(self, context: AgentContext) -> AgentResult:
        ticker = context.ticker
        db = context.db

        company = db.query(Company).filter(Company.ticker == ticker).first()
        sector = company.sector if (company and company.sector) else None
        industry = company.industry if (company and company.industry) else None
        sector_text = f"{sector or ''} {industry or ''}".lower()

        proxy_symbol = next(
            (symbol for keys, symbol in _SECTOR_PROXY if any(k in sector_text for k in keys)),
            None,
        )
        proxy = None
        if proxy_symbol:
            proxy = (
                db.query(EconomicIndicator)
                .filter(EconomicIndicator.symbol == proxy_symbol)
                .first()
            )
        proxy_growth_pct = float(proxy.current_value) if proxy and proxy.current_value is not None else None
        proxy_stale = bool(proxy and "stale" in (proxy.source or ""))

        latest = None
        if company:
            latest = (
                db.query(StructuredMetric)
                .filter(StructuredMetric.company_id == company.id)
                .order_by(StructuredMetric.period_end_date.desc())
                .first()
            )

        # Moat heuristic (disclosed): gross margin, operating margin, ROE,
        # FCF margin each contribute up to 25 points.
        moat_inputs = {}
        if latest:
            if latest.gross_margin is not None:
                moat_inputs["gross_margin"] = min(25.0, max(0.0, latest.gross_margin * 50.0))
            if latest.operating_margin is not None:
                moat_inputs["operating_margin"] = min(25.0, max(0.0, latest.operating_margin * 62.5))
            if latest.roe is not None:
                moat_inputs["roe"] = min(25.0, max(0.0, latest.roe * 62.5))
            if latest.free_cash_flow is not None and latest.revenue:
                moat_inputs["fcf_margin"] = min(
                    25.0, max(0.0, (latest.free_cash_flow / latest.revenue) * 100.0)
                )
        moat_score = round(sum(moat_inputs.values()), 1) if moat_inputs else None
        if moat_score is None:
            moat_rating = "UNRATED_NO_DATA"
        elif moat_score >= 70:
            moat_rating = "WIDE"
        elif moat_score >= 45:
            moat_rating = "NARROW"
        else:
            moat_rating = "NONE_EVIDENT"

        if proxy_growth_pct is None:
            lifecycle = "UNKNOWN_NO_PROXY"
        elif proxy_growth_pct >= 15:
            lifecycle = "EXPANDING_GROWTH"
        elif proxy_growth_pct >= 0:
            lifecycle = "MATURE_COMPOUNDING"
        else:
            lifecycle = "CONTRACTING"

        health_parts = []
        if proxy_growth_pct is not None:
            health_parts.append(min(100.0, max(0.0, 50.0 + proxy_growth_pct * 1.5)))
        if moat_score is not None:
            health_parts.append(moat_score)
        industry_health_score = (
            round(sum(health_parts) / len(health_parts), 1) if health_parts else None
        )

        present = sum([
            proxy_growth_pct is not None,
            moat_score is not None,
            sector is not None,
        ])
        data_completeness = round(present / 3.0, 4)
        freshness_parts = []
        if proxy and proxy.last_updated:
            freshness_parts.append(assess_freshness(proxy.last_updated, category="market_price"))
        if latest and latest.period_end_date:
            freshness_parts.append(assess_freshness(latest.period_end_date, category="financial_filing"))
        freshness_info = combine_freshness(freshness_parts, category="market_price")
        quality_factor = (0.65 if proxy_stale else 1.0) * (0.45 + 0.55 * freshness_info["score"])
        evidence_quality = round((0.40 + 0.60 * (len(moat_inputs) / 4.0)) * quality_factor, 4) if (proxy_growth_pct is not None or moat_score is not None) else 0.0
        confidence = evidence_confidence(present, 3, quality=evidence_quality if evidence_quality > 0 else 0.3)
        if proxy_growth_pct is None and moat_score is None:
            agent_status = "UNAVAILABLE"
        elif present < 2:
            agent_status = "INCOMPLETE"
        else:
            agent_status = "COMPLETED"
        directional_signal = (
            max(-1.0, min(1.0, (industry_health_score - 50.0) / 50.0))
            if industry_health_score is not None else None
        )
        limitations = []
        if proxy is None:
            limitations.append("Sector ETF growth proxy unavailable.")
        if moat_score is None:
            limitations.append("Company financials missing for moat heuristic.")
        if freshness_info.get("stale"):
            limitations.append(f"Industry proxy or company metrics are stale ({freshness_info.get('age_days')} days).")
        basis = (
            f"{present}/3 evidence inputs present "
            f"(sector proxy {'stale' if proxy_stale else 'live' if proxy else 'missing'}, "
            f"moat inputs {len(moat_inputs)}/4, freshness {freshness_info['status']})"
        )

        insights = [
            f"Sector / Industry: {sector or 'unknown'} / {industry or 'unknown'}.",
            (
                f"Sector growth proxy ({proxy_symbol} ETF 1-year change): {proxy_growth_pct:.1f}% "
                f"— a market proxy, not industry revenue CAGR."
                if proxy_growth_pct is not None
                else "No sector growth proxy available for this sector; growth not estimated."
            ),
            (
                f"Competitive Moat: {moat_rating} (heuristic score {moat_score}/100 from "
                f"{', '.join(moat_inputs) or 'no inputs'})."
            ),
            f"Industry Lifecycle: {lifecycle.replace('_', ' ').title()}.",
        ]
        summary_text = (
            f"Industry Intelligence for {ticker} ({sector or 'unknown sector'}): "
            f"proxy growth {proxy_growth_pct if proxy_growth_pct is not None else 'unavailable'}"
            f"{'%' if proxy_growth_pct is not None else ''}, moat {moat_rating}"
            f"{f' ({moat_score}/100)' if moat_score is not None else ''}, "
            f"health {industry_health_score if industry_health_score is not None else 'unavailable'}/100."
        )
        data_payload = {
            "ticker": ticker,
            "sector": sector,
            "industry": industry,
            "sector_growth_proxy_pct": proxy_growth_pct,
            "sector_growth_proxy_symbol": proxy_symbol,
            "sector_growth_proxy_note": "Sector ETF 1-year price change; not industry revenue CAGR.",
            "estimated_industry_cagr_pct": None,
            "lifecycle_phase": lifecycle,
            "competitive_moat": {
                "rating": moat_rating,
                "score": moat_score,
                "heuristic_inputs": moat_inputs,
                "formula": "gross margin, operating margin, ROE, FCF margin; up to 25 pts each",
            },
            "industry_health_score": industry_health_score,
        }
        data_payload["freshness_details"] = freshness_info
        context.set_shared("industry_intelligence", data_payload)
        return AgentResult(
            agent_id=self.agent_id,
            agent_name=self.name,
            status=agent_status,
            confidence_score=confidence,
            evidence_quality=evidence_quality,
            data_completeness=data_completeness,
            data_freshness=freshness_info.get("timestamp"),
            freshness_details=freshness_info,
            signal=directional_signal,
            limitations=limitations,
            confidence_basis=basis,
            summary=summary_text,
            data=data_payload,
            key_insights=insights,
        )
