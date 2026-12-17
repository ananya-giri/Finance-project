"""Shared corporate financial performance advisory, risk scoring, and context-handoff helpers.

Replaces stock Buy/Sell/Hold stances with corporate financial health postures,
scored enterprise risk matrices, and actionable performance-improvement & risk-mitigation
recommendations grounded in verified financials, macro/geopolitical data, and RAG evidence.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple


# Score-based corporate performance posture scale (0-100).
# Used by RecommendationAgent, OrchestratorAgent, and ExplainabilityAgent counterfactuals.
POSTURE_THRESHOLDS: List[Tuple[float, str, str]] = [
    (
        80.0,
        "SCALE_AND_REINVEST",
        "Strong financial efficiency, healthy cash generation, and contained external risk; prioritize high-ROIC innovation, productivity scaling, and disciplined capital reinvestment.",
    ),
    (
        68.0,
        "OPTIMIZE_AND_GROW",
        "Solid financial fundamentals with targeted levers to expand operating margins, accelerate cash conversion, and widen competitive moat.",
    ),
    (
        52.0,
        "STABILIZE_AND_OPTIMIZE",
        "Balanced baseline offset by macro, cost, or geopolitical friction; prioritize overhead rationalization, working-capital efficiency, and selective hedging.",
    ),
    (
        40.0,
        "DELEVERAGE_AND_MITIGATE",
        "Elevated leverage, margin compression, or trade/supply exposure; prioritize balance-sheet deleveraging, supplier dual-sourcing, and cost discipline.",
    ),
    (
        0.0,
        "LIQUIDITY_AND_TURNAROUND",
        "Critical financial or systemic stress; prioritize liquidity preservation, debt restructuring, and discretionary capex deferral.",
    ),
]

_POSTURE_SIGNAL_MAP: Dict[str, float] = {
    "SCALE_AND_REINVEST": 0.9,
    "OPTIMIZE_AND_GROW": 0.6,
    "OPTIMIZE_AND_STABILIZE": 0.1,
    "STABILIZE_AND_OPTIMIZE": 0.0,
    "DELEVERAGE_AND_MITIGATE": -0.6,
    "RISK_MITIGATION_PRIORITY": -0.7,
    "LIQUIDITY_AND_TURNAROUND": -1.0,
}


def map_score_to_posture(score: float) -> Tuple[str, str]:
    """Map a 0-100 composite performance score to a corporate posture label and rationale."""
    for threshold, label, narrative in POSTURE_THRESHOLDS:
        if score >= threshold:
            return label, narrative
    _, label, narrative = POSTURE_THRESHOLDS[-1]
    return label, narrative


def map_signal_to_posture(signal: float) -> Tuple[str, str]:
    """Map a [-1, 1] evidence-weighted signal to a corporate performance posture."""
    if signal > 0.35:
        return (
            "SCALE_AND_REINVEST",
            "Evidence-weighted health, growth, and external risk indicators support disciplined reinvestment and operational scaling.",
        )
    if signal < -0.35:
        return (
            "RISK_MITIGATION_PRIORITY",
            "Evidence-weighted financial or macro/external risk indicators warrant prioritized risk mitigation, deleveraging, and cost stabilization.",
        )
    return (
        "OPTIMIZE_AND_STABILIZE",
        "Evidence-weighted signals indicate balanced corporate fundamentals; focus on targeted margin expansion, cash conversion, and risk hedging.",
    )


def posture_to_signal(posture: Optional[str]) -> Optional[float]:
    """Convert a corporate performance posture label into a [-1, 1] consensus signal."""
    if not posture:
        return None
    norm = str(posture).upper().strip()
    if norm == "INSUFFICIENT_EVIDENCE":
        return None
    return _POSTURE_SIGNAL_MAP.get(norm, 0.0)


def make_handoff(
    *,
    step: int,
    phase: str,
    from_agent: str,
    to_agent: str,
    context_artifact: str,
    summary: str,
    fields_passed: Optional[List[str]] = None,
    payload_preview: Optional[Dict[str, Any]] = None,
    rag_citations_count: int = 0,
    status: str = "DELIVERED",
) -> Dict[str, Any]:
    """Create a standardized inter-agent context handoff trace record."""
    return {
        "step": step,
        "phase": phase,
        "from_agent": from_agent,
        "to_agent": to_agent,
        "context_artifact": context_artifact,
        "summary": summary,
        "fields_passed": list(fields_passed or []),
        "payload_preview": payload_preview or {},
        "rag_citations_count": int(rag_citations_count),
        "status": status,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def _severity_from_risk(score: Optional[float]) -> str:
    if score is None:
        return "UNAVAILABLE"
    if score >= 75.0:
        return "CRITICAL"
    if score >= 55.0:
        return "HIGH"
    if score >= 35.0:
        return "MODERATE"
    return "LOW"


def _clamp100(val: float) -> float:
    return round(max(0.0, min(100.0, float(val))), 1)


def build_scored_risks(
    *,
    operating_margin_pct: Optional[float] = None,
    net_margin_pct: Optional[float] = None,
    margin_change_bps: Optional[float] = None,
    debt_to_equity: Optional[float] = None,
    debt_ratio_pct: Optional[float] = None,
    fcf_conversion_pct: Optional[float] = None,
    current_ratio: Optional[float] = None,
    macro_health_score: Optional[float] = None,
    fed_funds_rate_pct: Optional[float] = None,
    geopolitical_risk_index: Optional[float] = None,
    base_cagr_pct: Optional[float] = None,
    ml_profit_up_prob: Optional[float] = None,
    news_risk_score: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Compute a grounded 0-100 risk matrix strictly from observed upstream metrics.

    Each risk category reports UNAVAILABLE when its backing metric is missing rather than
    fabricating a synthetic baseline.
    """
    risks: List[Dict[str, Any]] = []

    # 1. Margin & Profitability Compression Risk
    margin_ref = operating_margin_pct if operating_margin_pct is not None else net_margin_pct
    if margin_ref is not None:
        base = 78.0 - (margin_ref * 1.65)
        if margin_change_bps is not None and margin_change_bps < 0:
            base += min(20.0, abs(margin_change_bps) / 25.0)
        score = _clamp100(base)
        basis = f"Margin {margin_ref:.1f}%" + (
            f" (trend {margin_change_bps:+.0f} bps)" if margin_change_bps is not None else ""
        )
    else:
        score = None
        basis = "Operating/net margin unavailable"
    risks.append({
        "risk_id": "MARGIN_COMPRESSION",
        "risk_name": "Profitability & Margin Compression Risk",
        "category": "OPERATIONAL",
        "score_0_100": score,
        "severity": _severity_from_risk(score),
        "metric_basis": basis,
        "source_agent": "Financial Analysis / Health",
    })

    # 2. Leverage & Debt Service Risk
    if debt_to_equity is not None or debt_ratio_pct is not None:
        de_component = (debt_to_equity * 28.0) if debt_to_equity is not None else (debt_ratio_pct * 0.95)
        rate_adder = max(0.0, (fed_funds_rate_pct - 3.5) * 4.0) if fed_funds_rate_pct is not None else 0.0
        score = _clamp100(12.0 + de_component + rate_adder)
        parts = []
        if debt_to_equity is not None:
            parts.append(f"D/E {debt_to_equity:.2f}x")
        if debt_ratio_pct is not None:
            parts.append(f"Debt ratio {debt_ratio_pct:.1f}%")
        if fed_funds_rate_pct is not None:
            parts.append(f"Fed Funds {fed_funds_rate_pct:.2f}%")
        basis = ", ".join(parts)
    else:
        score = None
        basis = "Balance-sheet leverage metrics unavailable"
    risks.append({
        "risk_id": "LEVERAGE_SOLVENCY",
        "risk_name": "Leverage & Refinancing Risk",
        "category": "BALANCE_SHEET",
        "score_0_100": score,
        "severity": _severity_from_risk(score),
        "metric_basis": basis,
        "source_agent": "Financial & Economic Intelligence",
    })

    # 3. Cash Conversion & Liquidity Risk
    if fcf_conversion_pct is not None or current_ratio is not None:
        parts = []
        subscores = []
        if fcf_conversion_pct is not None:
            subscores.append(_clamp100(95.0 - fcf_conversion_pct * 0.70))
            parts.append(f"FCF conversion {fcf_conversion_pct:.1f}%")
        if current_ratio is not None:
            subscores.append(_clamp100(85.0 - current_ratio * 32.0))
            parts.append(f"Current ratio {current_ratio:.2f}x")
        score = round(sum(subscores) / len(subscores), 1)
        basis = ", ".join(parts)
    else:
        score = None
        basis = "Cash conversion and liquidity ratios unavailable"
    risks.append({
        "risk_id": "CASH_LIQUIDITY",
        "risk_name": "Cash Conversion & Liquidity Risk",
        "category": "CASH_FLOW",
        "score_0_100": score,
        "severity": _severity_from_risk(score),
        "metric_basis": basis,
        "source_agent": "Financial Analysis / Health",
    })

    # 4. Macroeconomic & Rate Regime Risk
    if macro_health_score is not None or fed_funds_rate_pct is not None:
        score = _clamp100(
            100.0 - macro_health_score
            if macro_health_score is not None
            else 25.0 + max(0.0, fed_funds_rate_pct - 2.0) * 10.0
        )
        parts = []
        if macro_health_score is not None:
            parts.append(f"Macro health {macro_health_score:.1f}/100")
        if fed_funds_rate_pct is not None:
            parts.append(f"Fed Funds {fed_funds_rate_pct:.2f}%")
        basis = ", ".join(parts)
    else:
        score = None
        basis = "Macroeconomic indicators unavailable"
    risks.append({
        "risk_id": "MACRO_RATE_HEADWIND",
        "risk_name": "Macroeconomic & Cost-of-Capital Risk",
        "category": "MACROECONOMIC",
        "score_0_100": score,
        "severity": _severity_from_risk(score),
        "metric_basis": basis,
        "source_agent": "Economic / Market Data",
    })

    # 5. Geopolitical / Supply Chain / External Event Risk
    ext_score = geopolitical_risk_index if geopolitical_risk_index is not None else news_risk_score
    if ext_score is not None:
        score = _clamp100(ext_score)
        basis = (
            f"Geopolitical Risk Index {score:.1f}/100"
            if geopolitical_risk_index is not None
            else f"External news/scenario risk index {score:.1f}/100"
        )
    else:
        score = None
        basis = "Geopolitical / external event feed unavailable"
    risks.append({
        "risk_id": "GEOPOLITICAL_SUPPLY_CHAIN",
        "risk_name": "Geopolitical & Supply-Chain Disruption Risk",
        "category": "EXTERNAL_EVENT",
        "score_0_100": score,
        "severity": _severity_from_risk(score),
        "metric_basis": basis,
        "source_agent": "Geopolitical / News & Scenario",
    })

    # 6. Forward Earnings & Growth Downside Risk
    if ml_profit_up_prob is not None or base_cagr_pct is not None:
        sub = []
        parts = []
        if ml_profit_up_prob is not None:
            sub.append(_clamp100((1.0 - ml_profit_up_prob) * 100.0))
            parts.append(f"ML profit-up prob {ml_profit_up_prob * 100:.1f}%")
        if base_cagr_pct is not None:
            sub.append(_clamp100(60.0 - base_cagr_pct * 3.0))
            parts.append(f"Base growth {base_cagr_pct:+.1f}%")
        score = round(sum(sub) / len(sub), 1)
        basis = ", ".join(parts)
    else:
        score = None
        basis = "Forward growth & ML profit projections unavailable"
    risks.append({
        "risk_id": "EARNINGS_GROWTH_DOWNSIDE",
        "risk_name": "Forward Earnings & Growth Downside Risk",
        "category": "FORECAST_RISK",
        "score_0_100": score,
        "severity": _severity_from_risk(score),
        "metric_basis": basis,
        "source_agent": "Forecasting / ML Agent",
    })

    return risks


def build_performance_recommendations(
    *,
    ticker: str,
    abstained: bool = False,
    abstention_reasons: Optional[List[str]] = None,
    operating_margin_pct: Optional[float] = None,
    net_margin_pct: Optional[float] = None,
    margin_change_bps: Optional[float] = None,
    roe_pct: Optional[float] = None,
    debt_to_equity: Optional[float] = None,
    debt_ratio_pct: Optional[float] = None,
    fcf_conversion_pct: Optional[float] = None,
    current_ratio: Optional[float] = None,
    revenue_cagr_pct: Optional[float] = None,
    fed_funds_rate_pct: Optional[float] = None,
    headline_cpi_pct: Optional[float] = None,
    fx_headwind: Optional[str] = None,
    geopolitical_risk_index: Optional[float] = None,
    moat_rating: Optional[str] = None,
    base_cagr_pct: Optional[float] = None,
    ml_profit_up_prob: Optional[float] = None,
    rag_citations: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Generate dynamic, metric-grounded recommendations on how the company can
    improve its financial performance and mitigate scored operational/macro risks.
    """
    if abstained:
        return []

    recs: List[Dict[str, Any]] = []
    citations = rag_citations or []
    top_cite = citations[0] if citations else None
    cite_label = (
        f"{top_cite.get('title') or top_cite.get('document_title') or 'Verified Filing'} "
        f"(sim {float(top_cite.get('similarity') or top_cite.get('similarity_score') or 0):.2f})"
        if top_cite
        else None
    )

    # 1. Operating Margin & Cost Structure Improvement
    margin_val = operating_margin_pct if operating_margin_pct is not None else net_margin_pct
    margin_label = "Operating Margin" if operating_margin_pct is not None else "Net Margin"
    margin_score = 62.0
    if margin_val is not None:
        if margin_val < 15.0:
            margin_score += 24.0
        elif margin_val < 22.0:
            margin_score += 14.0
        if margin_change_bps is not None and margin_change_bps < -50:
            margin_score += 12.0
    if headline_cpi_pct is not None and headline_cpi_pct > 2.8:
        margin_score += 6.0
    margin_score = min(98.0, margin_score)
    recs.append({
        "id": "PERF_MARGIN_COST",
        "lever": "Cost Optimization & Margin Expansion",
        "title": f"Expand {margin_label} via SG&A Discipline & COGS Procurement",
        "priority": "CRITICAL" if margin_score >= 88 else ("HIGH" if margin_score >= 76 else "MEDIUM"),
        "priority_score": round(margin_score, 1),
        "risk_addressed": "Profitability & Margin Compression Risk",
        "target_kpi": f"{margin_label} expansion (+100–200 bps analytical target)",
        "current_baseline": (
            f"{margin_val:.1f}% {margin_label}"
            + (f" ({margin_change_bps:+.0f} bps trend)" if margin_change_bps is not None else "")
            if margin_val is not None
            else "Margin baseline partially reported"
        ),
        "action_steps": [
            "Audit SG&A overhead ratios and automate repetitive back-office/customer operations.",
            "Consolidate tier-1 supplier volume agreements to capture unit-cost procurement rebates.",
            "Sunset or re-price low-margin SKU / service tiers dragging consolidated profitability.",
        ],
        "expected_financial_impact": "Improves operating leverage and buffers earnings against input cost inflation.",
        "timeline": "0–12 months",
        "evidence_sources": [
            s for s in [
                f"Financial metrics ({margin_label})" if margin_val is not None else None,
                f"CPI {headline_cpi_pct:.1f}%" if headline_cpi_pct is not None else None,
                cite_label,
            ] if s
        ],
    })

    # 2. Capital Structure, Deleveraging & Interest Rate Resilience
    lev_score = 56.0
    if debt_to_equity is not None and debt_to_equity > 1.2:
        lev_score += 24.0
    elif debt_to_equity is not None and debt_to_equity > 0.7:
        lev_score += 12.0
    elif debt_ratio_pct is not None and debt_ratio_pct > 45.0:
        lev_score += 16.0
    if fed_funds_rate_pct is not None and fed_funds_rate_pct >= 4.0:
        lev_score += 12.0
    if current_ratio is not None and current_ratio < 1.2:
        lev_score += 14.0
    lev_score = min(98.0, lev_score)
    recs.append({
        "id": "PERF_CAPITAL_DEBT",
        "lever": "Balance Sheet & Debt Service Optimization",
        "title": f"Strengthen {ticker} Capital Structure & Hedge Floating Rate Exposure",
        "priority": "CRITICAL" if lev_score >= 88 else ("HIGH" if lev_score >= 74 else "MEDIUM"),
        "priority_score": round(lev_score, 1),
        "risk_addressed": "Leverage & Refinancing Risk",
        "target_kpi": "Interest coverage resilience & net leverage stability",
        "current_baseline": ", ".join(
            p for p in [
                f"D/E {debt_to_equity:.2f}x" if debt_to_equity is not None else None,
                f"Debt ratio {debt_ratio_pct:.1f}%" if debt_ratio_pct is not None else None,
                f"Current ratio {current_ratio:.2f}x" if current_ratio is not None else None,
                f"Fed Funds {fed_funds_rate_pct:.2f}%" if fed_funds_rate_pct is not None else None,
            ] if p
        ) or "Capital structure telemetry monitored",
        "action_steps": [
            "Prioritize retirement or fixed-rate refinancing of near-term floating-rate debt maturities.",
            "Maintain committed revolving liquidity buffers above 1.25x short-term obligations.",
            "Tie discretionary shareholder distributions strictly to surplus free cash flow after debt service.",
        ],
        "expected_financial_impact": "Reduces interest-expense sensitivity and protects investment-grade credit capacity.",
        "timeline": "0–12 months",
        "evidence_sources": [
            s for s in [
                "Balance sheet leverage ratios" if (debt_to_equity is not None or debt_ratio_pct is not None) else None,
                f"Monetary rate {fed_funds_rate_pct:.2f}%" if fed_funds_rate_pct is not None else None,
            ] if s
        ],
    })

    # 3. Free Cash Flow Conversion & Working Capital Efficiency
    fcf_score = 58.0
    if fcf_conversion_pct is not None:
        if fcf_conversion_pct < 75.0:
            fcf_score += 26.0
        elif fcf_conversion_pct < 95.0:
            fcf_score += 12.0
    if current_ratio is not None and current_ratio < 1.3:
        fcf_score += 10.0
    fcf_score = min(96.0, fcf_score)
    recs.append({
        "id": "PERF_WORKING_CAPITAL",
        "lever": "Working Capital & Cash Conversion",
        "title": "Accelerate Cash Conversion Cycle & Capital Expenditure Discipline",
        "priority": "HIGH" if fcf_score >= 76 else "MEDIUM",
        "priority_score": round(fcf_score, 1),
        "risk_addressed": "Cash Conversion & Liquidity Risk",
        "target_kpi": "Free Cash Flow conversion >= 90% of Net Profit",
        "current_baseline": (
            f"FCF conversion {fcf_conversion_pct:.1f}%"
            if fcf_conversion_pct is not None
            else "Cash conversion baseline monitored"
        ),
        "action_steps": [
            "Compress Days Sales Outstanding (DSO) through milestone billing and automated collections.",
            "Optimize inventory turnover buffers using demand-adjusted safety-stock targets.",
            "Stage non-critical capex behind quarterly ROIC and cash-conversion gates.",
        ],
        "expected_financial_impact": "Unlocks internal operating cash flow to self-fund growth without incremental debt.",
        "timeline": "3–18 months",
        "evidence_sources": [
            f"Cash flow telemetry ({fcf_conversion_pct:.1f}% conversion)"
            if fcf_conversion_pct is not None
            else "Cash flow statement telemetry"
        ],
    })

    # 4. High-ROIC Reinvestment & Revenue Growth Acceleration
    growth_ref = base_cagr_pct if base_cagr_pct is not None else revenue_cagr_pct
    growth_score = 64.0
    if growth_ref is not None and growth_ref < 6.0:
        growth_score += 18.0
    if roe_pct is not None and roe_pct >= 20.0:
        growth_score += 10.0
    if ml_profit_up_prob is not None and ml_profit_up_prob < 0.45:
        growth_score += 8.0
    growth_score = min(96.0, growth_score)
    recs.append({
        "id": "PERF_ROIC_GROWTH",
        "lever": "High-ROIC Innovation & Revenue Mix",
        "title": f"Reallocate Growth Capex Toward High-ROIC Segments & Recurring Mix",
        "priority": "HIGH" if growth_score >= 78 else "MEDIUM",
        "priority_score": round(growth_score, 1),
        "risk_addressed": "Forward Earnings & Growth Downside Risk",
        "target_kpi": "Sustainable top-line CAGR & recurring revenue share expansion",
        "current_baseline": ", ".join(
            p for p in [
                f"Growth {growth_ref:+.1f}%" if growth_ref is not None else None,
                f"ROE {roe_pct:.1f}%" if roe_pct is not None else None,
                f"Moat {moat_rating}" if moat_rating else None,
            ] if p
        ) or "Growth & capital efficiency baseline",
        "action_steps": [
            "Ring-fence R&D budgets for core high-ROIC platforms with defensible switching costs.",
            "Transition transactional customer contracts toward multi-year recurring/subscription tiers.",
            "Enforce 15%+ ROIC hurdle gates on exploratory initiatives and underperforming segments.",
        ],
        "expected_financial_impact": "Improves revenue predictability, gross margin quality, and long-term capital efficiency.",
        "timeline": "6–24 months",
        "evidence_sources": [
            s for s in [
                f"Growth/ROIC metrics (ROE {roe_pct:.1f}%)" if roe_pct is not None else "Historical growth baseline",
                f"ML profit-up probability {ml_profit_up_prob * 100:.0f}%" if ml_profit_up_prob is not None else None,
                cite_label,
            ] if s
        ],
    })

    # 5. Supply Chain, FX & Geopolitical Risk Mitigation
    geo_score = 54.0
    if geopolitical_risk_index is not None:
        geo_score = max(50.0, min(97.0, 32.0 + geopolitical_risk_index * 0.72))
    if fx_headwind and str(fx_headwind).upper() == "HEADWIND":
        geo_score = min(97.0, geo_score + 8.0)
    recs.append({
        "id": "PERF_SUPPLY_GEO_MITIGATION",
        "lever": "Supply-Chain & External Risk Mitigation",
        "title": "Implement Multi-Region Dual Sourcing & Dynamic FX/Tariff Hedging",
        "priority": "CRITICAL" if geo_score >= 82 else ("HIGH" if geo_score >= 68 else "MEDIUM"),
        "priority_score": round(geo_score, 1),
        "risk_addressed": "Geopolitical & Supply-Chain Disruption Risk",
        "target_kpi": "Reduce single-corridor supplier concentration below 30% & hedge FX volatility",
        "current_baseline": ", ".join(
            p for p in [
                f"GRI {geopolitical_risk_index:.1f}/100" if geopolitical_risk_index is not None else None,
                f"FX posture: {fx_headwind}" if fx_headwind else None,
            ] if p
        ) or "External trade & macro risk monitoring",
        "action_steps": [
            "Qualify secondary manufacturing/logistics suppliers across uncorrelated trade corridors.",
            "Deploy rolling 6–12 month FX forward hedges for major non-USD revenue/cost exposures.",
            "Establish tariff pass-through pricing clauses and critical component buffer inventories.",
        ],
        "expected_financial_impact": "Caps gross-margin shock from tariff hikes, shipping disruptions, and currency swings.",
        "timeline": "0–12 months",
        "evidence_sources": [
            s for s in [
                f"Geopolitical Risk Index {geopolitical_risk_index:.1f}/100" if geopolitical_risk_index is not None else None,
                "Macro FX & trade event telemetry",
            ] if s
        ],
    })

    # 6. Filing-Grounded Governance & Disclosure Action (when RAG citations exist)
    if citations:
        excerpt = str(top_cite.get("text") or top_cite.get("snippet") or "")[:180].strip()
        recs.append({
            "id": "PERF_RAG_EVIDENCE_ACTION",
            "lever": "Filing-Grounded Risk Governance (RAG Evidence)",
            "title": f"Address Documented Operational Priorities from {top_cite.get('title') or 'Verified Filings'}",
            "priority": "HIGH",
            "priority_score": 81.0,
            "risk_addressed": "Disclosed Filing & Management Risk Factors",
            "target_kpi": "Quarterly execution tracking against filing risk disclosures",
            "current_baseline": f"Retrieved {len(citations)} relevant passage(s) via RAG QA Tool ({cite_label})",
            "action_steps": [
                f"Align quarterly KPI reviews with disclosed filing context: \"{excerpt}...\"" if excerpt else "Cross-check operational KPIs against latest filing disclosures.",
                "Track management execution milestones on cost, margin, and supply commitments in subsequent status reports.",
            ],
            "expected_financial_impact": "Closes execution gaps between management disclosures and operational performance.",
            "timeline": "0–6 months",
            "evidence_sources": [cite_label] if cite_label else ["RAG QA Tool"],
        })

    recs.sort(key=lambda r: r["priority_score"], reverse=True)
    for idx, rec in enumerate(recs, start=1):
        rec["priority_rank"] = idx
    return recs
