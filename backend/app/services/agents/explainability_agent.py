import logging
from typing import Dict, Any, List, Optional
from backend.app.services.agents.base_agent import BaseAgent, AgentContext, AgentResult, evidence_confidence
from backend.app.services.performance_advisory import POSTURE_THRESHOLDS

logger = logging.getLogger("explainability_agent")

class ExplainabilityAgent(BaseAgent):
    """
    Explainability Agent
    Provides transparent causal reasoning, factor contribution weighting,
    counter-factual trigger analysis, and evidentiary provenance behind strategic recommendations.
    """
    agent_id: str = "EXPLAINABILITY"
    name: str = "Explainability Agent"
    role: str = "Strategic Reasoning & Decision Attribution Specialist"
    description: str = "Decomposes strategic recommendations into transparent factor contributions, step-by-step causal chains, and counterfactual sensitivity thresholds."
    version: str = "2.0.0"
    capabilities: List[str] = [
        "Multi-Factor Strategic Attribution Decomposition",
        "Step-by-Step Causal Reasoning Chain Generation",
        "Counterfactual Trigger & Threshold Analysis ('What Would Change this Verdict')",
        "Signal Divergence & Conflicting Evidence Arbitration Audit",
        "End-to-End Evidentiary Provenance Tracing"
    ]

    def execute(self, context: AgentContext) -> AgentResult:
        """Phase 7: exact attribution + computed counterfactuals.

        Attribution uses the recommendation agent's actual component
        scores and weights, so contributions sum to the conviction index
        (faithfulness gap reported). Counterfactuals are computed from
        stance thresholds, not templated text. Missing inputs are stated
        as unavailable, never defaulted.
        """
        ticker = context.ticker
        fin_data = context.get_shared("financial_analysis", {})
        econ_data = context.get_shared("economic_intelligence", {})
        geo_data = context.get_shared("geopolitical_risk", {})
        ind_data = context.get_shared("industry_intelligence", {})
        fc_data = context.get_shared("forecasting", {})
        recom_data = context.get_shared("recommendation", {})

        stance = recom_data.get("performance_posture") or recom_data.get("strategic_stance", "STABILIZE_AND_OPTIMIZE")
        abstained = bool(recom_data.get("abstained")) or stance == "INSUFFICIENT_EVIDENCE"
        conviction = recom_data.get("conviction_index")
        components = recom_data.get("component_scores", {})
        weights = {
            "financial_performance": 0.30,
            "industry_competitiveness": 0.20,
            "forward_projections": 0.20,
            "macroeconomic_climate": 0.15,
            "geopolitical_safety": 0.15,
        }
        present_weight = sum(w for k, w in weights.items() if components.get(k) is not None)
        norm_factor = (1.0 / present_weight) if (0 < present_weight < 1.0 - 1e-6) else 1.0
        labels = {
            "financial_performance": "Historical Financial Performance",
            "industry_competitiveness": "Industry Dynamics & Competitive Moat",
            "forward_projections": "Future Financial Projections",
            "macroeconomic_climate": "Macroeconomic Climate",
            "geopolitical_safety": "Geopolitical Safety",
        }
        factor_attribution = []
        total_contribution = 0.0
        for key, weight in weights.items():
            eff_weight = weight * norm_factor
            score = components.get(key)
            contribution = round(score * eff_weight, 2) if score is not None else None
            if contribution is not None:
                total_contribution += contribution
            factor_attribution.append({
                "factor_name": labels[key],
                "component": key,
                "weight_pct": round(eff_weight * 100, 1),
                "score": score,
                "contribution_pts": contribution,
                "directional_influence": (
                    "UNAVAILABLE" if score is None
                    else "POSITIVE" if score >= 60
                    else "NEGATIVE" if score < 45
                    else "NEUTRAL"
                ),
                "impact_summary": (
                    f"Score unavailable; excluded from attribution."
                    if score is None else
                    f"Score {score:.1f}/100 x {eff_weight:.0%} weight = "
                    f"{contribution:+.1f} pts of conviction."
                ),
                "sensitivity_per_10pts": round(eff_weight * 10, 2),
            })
        factor_attribution.sort(
            key=lambda f: f["contribution_pts"] if f["contribution_pts"] is not None else -1,
            reverse=True,
        )
        faithfulness_gap = (
            round(abs(total_contribution - conviction), 3)
            if (conviction is not None and not abstained and present_weight > 0) else None
        )

        # Computed counterfactuals from corporate performance posture thresholds.
        thresholds = [(thr, name) for thr, name, _ in POSTURE_THRESHOLDS]
        counterfactual_triggers = []
        if conviction is not None and not abstained:
            above = [(thr, name) for thr, name in thresholds if thr > conviction]
            below = [(thr, name) for thr, name in thresholds if thr <= conviction]
            targets = []
            if above:
                targets.append((min(above), "UPGRADE"))
            if len(below) > 1:
                targets.append((below[1], "DOWNGRADE"))
            for (threshold, target_stance), direction in targets:
                delta_conviction = threshold - conviction
                per_factor = {}
                for key, weight in weights.items():
                    score = components.get(key)
                    if score is None:
                        continue
                    needed = delta_conviction / weight
                    feasible = 0 <= score + needed <= 100
                    per_factor[key] = {
                        "score_change_needed": round(needed, 1),
                        "feasible_alone": feasible,
                    }
                counterfactual_triggers.append({
                    "target_direction": f"{direction}_TO_{target_stance}",
                    "threshold_conviction": threshold,
                    "conviction_change_needed": round(delta_conviction, 2),
                    "per_factor_score_change": per_factor,
                    "rationale": (
                        f"Conviction must move {delta_conviction:+.1f} pts to reach "
                        f"{target_stance}; per-factor changes show what a single "
                        f"factor would need to move alone."
                    ),
                })

        def fmt(value, suffix=""):
            return f"{value:.1f}{suffix}" if isinstance(value, (int, float)) else "unavailable"

        metrics = fin_data.get("metrics_summary", {})
        key_metrics = econ_data.get("key_metrics", {})
        geo_risk = geo_data.get("geopolitical_risk_index")
        moat = ind_data.get("competitive_moat", {})
        base_cagr = fc_data.get("scenarios", {}).get("base_case", {}).get("assumed_growth_cagr_pct")
        causal_chain = [
            {"step": 1, "phase": "Empirical Baseline Verification",
             "reasoning": (
                 f"Historical statements for {ticker}: latest operating margin "
                 f"{fmt(metrics.get('latest_operating_margin_pct'), '%')}, ROE "
                 f"{fmt(metrics.get('latest_roe_pct'), '%')}, financial score "
                 f"{fmt(components.get('financial_performance'))}/100.")},
            {"step": 2, "phase": "Macro & Systemic Risk Discounting",
             "reasoning": (
                 f"Macro score {fmt(components.get('macroeconomic_climate'))}/100; "
                 f"10Y yield {fmt(key_metrics.get('treasury_10y_yield_pct'), '%')}, "
                 f"fed funds {fmt(key_metrics.get('fed_funds_rate_pct'), '%')} "
                 f"(unavailable values are stated, not defaulted).")},
            {"step": 3, "phase": "Geopolitical Hazard Screening",
             "reasoning": (
                 f"Geopolitical Risk Index {fmt(geo_risk)}/100 from "
                 f"{geo_data.get('total_geopolitical_events', 'unavailable')} real events; "
                 f"safety component {fmt(components.get('geopolitical_safety'))}/100.")},
            {"step": 4, "phase": "Industry & Moat Validation",
             "reasoning": (
                 f"Sector proxy {fmt(ind_data.get('sector_growth_proxy_pct'), '%')} "
                 f"(ETF 1-year change), moat {moat.get('rating', 'unavailable')} "
                 f"({fmt(moat.get('score'))}/100 heuristic), industry score "
                 f"{fmt(components.get('industry_competitiveness'))}/100.")},
            {"step": 5, "phase": "Performance Posture & Mitigation Synthesis",
             "reasoning": (
                 f"Base-case growth {fmt(base_cagr, '%')}; weighted performance index "
                 f"{fmt(conviction)}/100 yields posture '{stance.replace('_', ' ')}'. "
                 f"Attribution sums to {total_contribution:.1f} pts "
                 f"(faithfulness gap {faithfulness_gap}).")},
        ]

        evidentiary_sources = [
            {"source_type": "Structured Financial Statements", "count": fin_data.get("periods_analyzed"), "verified": bool(fin_data)},
            {"source_type": "Live Macroeconomic Indicators", "count": econ_data.get("total_indicators_monitored"), "verified": bool(econ_data)},
            {"source_type": "Geopolitical & Trade Intelligence Events", "count": geo_data.get("total_geopolitical_events"), "verified": bool(geo_data)},
            {"source_type": "Scenario Projection Models", "count": len(fc_data.get("scenarios", {})) or None, "verified": bool(fc_data)},
        ]

        top = factor_attribution[0] if factor_attribution else {}
        insights = [
            f"Primary Driver: {top.get('factor_name')} contributes {top.get('contribution_pts')} pts.",
            f"Attribution faithfulness gap: {faithfulness_gap} pts (contributions sum to performance index).",
            f"Performance posture '{stance.replace('_', ' ')}' at index {fmt(conviction)}/100; "
            f"{len(counterfactual_triggers)} computed counterfactual threshold(s).",
        ]
        summary_text = (
            f"Explainability Agent decomposed {ticker}'s '{stance.replace('_', ' ')}' "
            f"performance index ({fmt(conviction)}/100) into exact factor contributions "
            f"(gap {faithfulness_gap} pts) with computed posture-shift counterfactuals."
        )
        data_payload = {
            "ticker": ticker,
            "strategic_stance": stance,
            "performance_posture": stance,
            "conviction_score": conviction,
            "factor_attribution": factor_attribution,
            "attribution_total_pts": round(total_contribution, 2),
            "faithfulness_gap_pts": faithfulness_gap,
            "causal_chain": causal_chain,
            "counterfactual_triggers": counterfactual_triggers,
            "evidentiary_sources": evidentiary_sources,
        }
        context.set_shared("explainability", data_payload)
        upstream_present = sum(
            1 for k in (
                "financial_analysis", "economic_intelligence",
                "geopolitical_risk", "industry_intelligence",
                "forecasting", "recommendation",
            )
            if context.get_shared(k)
        )
        completeness = round(upstream_present / 6.0, 4)
        quality = round(0.45 + 0.50 * completeness, 4) if recom_data else 0.0
        return AgentResult(
            agent_id=self.agent_id,
            agent_name=self.name,
            status="INCOMPLETE" if upstream_present < 3 else "COMPLETED",
            confidence_score=evidence_confidence(upstream_present, 6),
            evidence_quality=quality,
            data_completeness=completeness,
            data_freshness=(recom_data.get("freshness_details") or {}).get("timestamp"),
            confidence_basis=f"{upstream_present}/6 upstream agent outputs available for attribution",
            summary=summary_text,
            data=data_payload,
            key_insights=insights,
        )
