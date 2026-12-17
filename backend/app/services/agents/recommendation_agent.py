import logging
import math
from typing import Dict, Any, List, Optional
from backend.app.services.agents.base_agent import BaseAgent, AgentContext, AgentResult, evidence_confidence
from backend.app.services.decision_engine import combine_freshness, detect_disagreement
from backend.app.services.performance_advisory import (
    build_performance_recommendations,
    build_scored_risks,
    map_score_to_posture,
)
from backend.app.services.rag_service import RAGService

logger = logging.getLogger("recommendation_agent")

_DOMAIN_WEIGHTS = {
    "financial_performance": 0.30,
    "macroeconomic_climate": 0.15,
    "geopolitical_safety": 0.15,
    "industry_competitiveness": 0.20,
    "forward_projections": 0.20,
}

_DOMAIN_AGENT_KEY = {
    "financial_performance": "FINANCIAL_ANALYSIS",
    "macroeconomic_climate": "ECONOMIC_INTELLIGENCE",
    "geopolitical_safety": "GEOPOLITICAL_RISK",
    "industry_competitiveness": "INDUSTRY_INTELLIGENCE",
    "forward_projections": "FORECASTING",
}


class RecommendationAgent(BaseAgent):
    """
    Recommendation Agent
    Synthesizes intelligence from the Financial Analysis, Economic Intelligence,
    Geopolitical Risk, Industry Intelligence, and Forecasting agents using
    evidence quality, completeness, freshness, and disagreement checks, and
    abstains with INSUFFICIENT_EVIDENCE when evidence is missing or conflicting.
    """
    agent_id: str = "RECOMMENDATION"
    name: str = "Performance & Mitigation Agent"
    role: str = "Corporate Financial Performance & Risk Mitigation Advisor"
    description: str = "Synthesizes multi-agent risk and financial telemetry plus RAG filing context to formulate corporate financial performance improvement and risk mitigation roadmaps (no buy/sell/hold trading calls)."
    version: str = "3.0.0"
    capabilities: List[str] = [
        "Scored Enterprise Risk & Financial Gap Synthesis",
        "Evidence-Weighted Aggregation vs Equal-Weight Benchmarking",
        "Corporate Performance Improvement Recommendations (Margin, Leverage, Cash Flow, ROIC)",
        "Operational Supply Chain & Macro Risk Mitigation Roadmap",
        "Disagreement Detection & Reliable INSUFFICIENT_EVIDENCE Abstention",
    ]

    def execute(self, context: AgentContext) -> AgentResult:
        ticker = context.ticker
        db = context.db

        fin_data = context.get_shared("financial_analysis") or {}
        econ_data = context.get_shared("economic_intelligence") or {}
        geo_data = context.get_shared("geopolitical_risk") or {}
        ind_data = context.get_shared("industry_intelligence") or {}
        fc_data = context.get_shared("forecasting") or {}
        agent_meta = context.get_shared("_agent_results") or {}

        # Extract real component scores only (never fabricate missing scores with optimistic defaults).
        fin_score = (fin_data.get("scorecard") or {}).get("composite_financial_score")
        macro_score = econ_data.get("macro_health_score")
        geo_risk_idx = geo_data.get("geopolitical_risk_index")
        geo_safety_score = max(0.0, 100.0 - float(geo_risk_idx)) if geo_risk_idx is not None else None
        ind_score = ind_data.get("industry_health_score")
        base_cagr = ((fc_data.get("scenarios") or {}).get("base_case") or {}).get("assumed_growth_cagr_pct")
        fc_score = min(100.0, max(20.0, 50.0 + (float(base_cagr) * 3.5))) if base_cagr is not None else None

        raw_scores: Dict[str, Optional[float]] = {
            "financial_performance": float(fin_score) if fin_score is not None else None,
            "macroeconomic_climate": float(macro_score) if macro_score is not None else None,
            "geopolitical_safety": float(geo_safety_score) if geo_safety_score is not None else None,
            "industry_competitiveness": float(ind_score) if ind_score is not None else None,
            "forward_projections": float(fc_score) if fc_score is not None else None,
        }

        shared_map = {
            "financial_performance": fin_data,
            "macroeconomic_climate": econ_data,
            "geopolitical_safety": geo_data,
            "industry_competitiveness": ind_data,
            "forward_projections": fc_data,
        }

        # Build evidence-weighted items across available upstream domains.
        weighted_items: List[Dict[str, Any]] = []
        freshness_parts: List[Dict[str, Any]] = []
        missing_domains: List[str] = []
        for comp_name, score_val in raw_scores.items():
            meta = agent_meta.get(_DOMAIN_AGENT_KEY[comp_name]) or {}
            meta_status = str(meta.get("status") or ("COMPLETED" if score_val is not None else "UNAVAILABLE")).upper()
            if score_val is None or meta_status in {"FAILED", "UNAVAILABLE", "INSUFFICIENT_EVIDENCE"}:
                missing_domains.append(comp_name)
                continue

            q = float(meta.get("evidence_quality", 0.85))
            c = float(meta.get("data_completeness", 0.85))
            f_details = meta.get("freshness_details") or (shared_map[comp_name].get("freshness_details")) or {}
            f_score = float(f_details.get("score", 0.85))
            if f_details:
                freshness_parts.append(f_details)
            rel = 0.50 if meta_status == "INCOMPLETE" else 1.0
            eff_w = _DOMAIN_WEIGHTS[comp_name] * max(0.05, q) * max(0.05, c) * max(0.10, f_score) * rel
            sig = max(-1.0, min(1.0, (score_val - 50.0) / 50.0))
            weighted_items.append({
                "agent": _DOMAIN_AGENT_KEY[comp_name],
                "component": comp_name,
                "score": score_val,
                "signal": sig,
                "evidence_quality": q,
                "data_completeness": c,
                "freshness_score": f_score,
                "status": meta_status.lower(),
                "raw_weight": eff_w,
                "domain_weight": _DOMAIN_WEIGHTS[comp_name],
            })

        # Check for RAG document evidence passed via shared memory or direct RAG QA lookup
        rag_evidence_list: List[Dict[str, Any]] = list(context.get_shared("rag_evidence") or [])
        if not rag_evidence_list and db is not None:
            try:
                rag_res = RAGService.search_evidence(
                    db=db,
                    query=f"{ticker} financial performance margin cost optimization risk mitigation",
                    ticker=ticker,
                    top_k=3
                )
                rag_evidence_list = rag_res.get("evidence") or []
                if rag_evidence_list:
                    context.set_shared("rag_evidence", rag_evidence_list)
            except Exception:
                pass

        rag_citation = None
        if rag_evidence_list:
            top_chunk = rag_evidence_list[0]
            rag_citation = {
                "document_title": top_chunk.get("title"),
                "doc_type": top_chunk.get("doc_type"),
                "provenance": f"Chunk {top_chunk.get('chunk_index', 0)} / Period: {top_chunk.get('fiscal_period', 'N/A')}",
                "verification_status": (top_chunk.get("metadata") or {}).get("verification_status"),
                "similarity_score": top_chunk.get("similarity_score"),
                "snippet": (top_chunk.get("text") or "")[:160] + "..."
            }

        agg_freshness = combine_freshness(freshness_parts, category="default")

        total_eff_w = sum(it["raw_weight"] for it in weighted_items)
        if total_eff_w > 0:
            for it in weighted_items:
                it["normalized_weight"] = it["raw_weight"] / total_eff_w
                it["equal_weight"] = 1.0 / len(weighted_items)
        disagreement_metrics = detect_disagreement({"items": weighted_items})

        # Determine whether evidence is sufficient to issue a stance.
        abstention_reasons: List[str] = []
        if len(weighted_items) < 2:
            abstention_reasons.append(
                f"Only {len(weighted_items)} usable specialist domain(s); at least 2 required."
            )
        if raw_scores["financial_performance"] is None and raw_scores["forward_projections"] is None:
            abstention_reasons.append(
                "Both fundamental financial analysis and forward projections are unavailable."
            )
        mean_q = sum(it["evidence_quality"] for it in weighted_items) / len(weighted_items) if weighted_items else 0.0
        mean_c = sum(it["data_completeness"] for it in weighted_items) / len(weighted_items) if weighted_items else 0.0
        if weighted_items and mean_q < 0.35:
            abstention_reasons.append(f"Mean upstream evidence quality too low ({mean_q:.2f} < 0.35).")
        if weighted_items and mean_c < 0.30:
            abstention_reasons.append(f"Mean upstream data completeness too low ({mean_c:.2f} < 0.30).")
        if weighted_items and freshness_parts and agg_freshness["score"] < 0.40:
            abstention_reasons.append(f"Upstream evidence is critically stale (freshness {agg_freshness['score']:.2f}).")
        if len(weighted_items) >= 2 and (
            disagreement_metrics["disagreement_score"] >= 0.68
            or (disagreement_metrics["weighted_std"] > 0.58 and disagreement_metrics["opposing_polarity_conflict"] > 0.50)
        ):
            abstention_reasons.append(
                f"Severe inter-agent disagreement (score {disagreement_metrics['disagreement_score']:.2f}, "
                f"weighted std {disagreement_metrics['weighted_std']:.2f})."
            )

        equal_weight_signal = (
            round(sum(it["signal"] for it in weighted_items) / len(weighted_items), 4)
            if weighted_items else None
        )
        weighted_signal = (
            round(sum(it["signal"] * it["normalized_weight"] for it in weighted_items), 4)
            if (weighted_items and total_eff_w > 0) else None
        )

        # Standard domain-weight score over available components (preserving faithfulness for Explainability).
        if not abstention_reasons and weighted_items:
            avail_domain_w = sum(it["domain_weight"] for it in weighted_items)
            # If all 5 domains present, avail_domain_w == 1.0 (matches legacy formula); otherwise renormalize cleanly.
            conviction_index = round(
                sum(it["score"] * (it["domain_weight"] / avail_domain_w) for it in weighted_items),
                1,
            )
            stance, stance_narrative = map_score_to_posture(conviction_index)
            abstained = False
            agent_status = "INCOMPLETE" if missing_domains else "COMPLETED"
        else:
            stance = "INSUFFICIENT_EVIDENCE"
            conviction_index = 0.0
            stance_narrative = (
                "Insufficient or conflicting evidence across specialist agents to issue corporate performance recommendations: "
                + "; ".join(abstention_reasons)
            )
            abstained = True
            agent_status = "INSUFFICIENT_EVIDENCE"

        fin_ms = fin_data.get("metrics_summary") or {}
        econ_km = econ_data.get("key_metrics") or {}
        econ_sens = econ_data.get("sensitivities") or {}
        moat_info = ind_data.get("competitive_moat") or {}
        ml_fc = fc_data.get("ml_profit_forecast") or {}
        ml_prob = ml_fc.get("probability_profit_up") if isinstance(ml_fc, dict) else None

        scored_risks = build_scored_risks(
            operating_margin_pct=fin_ms.get("latest_operating_margin_pct"),
            margin_change_bps=fin_ms.get("margin_change_bps"),
            debt_to_equity=fin_ms.get("latest_debt_to_equity"),
            debt_ratio_pct=fin_ms.get("latest_debt_ratio_pct"),
            fcf_conversion_pct=fin_ms.get("fcf_conversion_pct"),
            macro_health_score=macro_score,
            fed_funds_rate_pct=econ_km.get("fed_funds_rate_pct"),
            geopolitical_risk_index=geo_risk_idx,
            base_cagr_pct=base_cagr,
            ml_profit_up_prob=ml_prob,
        )

        performance_recommendations = build_performance_recommendations(
            ticker=ticker,
            abstained=abstained,
            abstention_reasons=abstention_reasons,
            operating_margin_pct=fin_ms.get("latest_operating_margin_pct"),
            margin_change_bps=fin_ms.get("margin_change_bps"),
            roe_pct=fin_ms.get("latest_roe_pct"),
            debt_to_equity=fin_ms.get("latest_debt_to_equity"),
            debt_ratio_pct=fin_ms.get("latest_debt_ratio_pct"),
            fcf_conversion_pct=fin_ms.get("fcf_conversion_pct"),
            revenue_cagr_pct=fin_ms.get("revenue_cagr_pct"),
            fed_funds_rate_pct=econ_km.get("fed_funds_rate_pct"),
            headline_cpi_pct=econ_km.get("headline_cpi_pct"),
            fx_headwind=econ_sens.get("fx_dollar_strength_impact"),
            geopolitical_risk_index=geo_risk_idx,
            moat_rating=moat_info.get("rating"),
            base_cagr_pct=base_cagr,
            ml_profit_up_prob=ml_prob,
            rag_citations=rag_evidence_list,
        )

        capital_allocation = [] if abstained else [
            {
                "priority": rec["priority"],
                "category": rec["lever"],
                "action": rec["action_steps"][0] if rec.get("action_steps") else rec["title"],
                "target_kpi": rec["target_kpi"],
                "priority_score": rec["priority_score"],
            }
            for rec in performance_recommendations[:4]
        ]

        phased_horizons = {} if abstained else {
            "tactical_0_6m": [
                rec["title"] + f" — {rec['target_kpi']}"
                for rec in performance_recommendations
                if "0–6" in rec.get("timeline", "") or "0–12" in rec.get("timeline", "")
            ][:3],
            "strategic_12_24m": [
                rec["title"] + f" — {rec['target_kpi']}"
                for rec in performance_recommendations
                if "18" in rec.get("timeline", "") or "24" in rec.get("timeline", "")
            ][:3],
            "structural_3_5y": [
                "Reinforce high-ROIC operational moats and track recurring cash conversion against quarterly benchmarks.",
                "Institutionalize multi-region supplier resilience and automated financial risk telemetry.",
            ],
        }

        if abstained:
            insights = [
                f"Performance advisory abstained: INSUFFICIENT_EVIDENCE ({len(abstention_reasons)} gate(s) triggered).",
                *[f"Abstention reason: {r}" for r in abstention_reasons],
            ]
            summary_text = (
                f"Performance & Mitigation Agent abstained for {ticker} with INSUFFICIENT_EVIDENCE "
                f"because: {'; '.join(abstention_reasons)}"
            )
        else:
            cagr_txt = f"{base_cagr:.1f}%" if base_cagr is not None else "unavailable"
            top_rec = performance_recommendations[0] if performance_recommendations else {}
            insights = [
                f"Corporate Performance Posture: {stance.replace('_', ' ')} (Health Index: {conviction_index}/100).",
                f"Core Assessment: {stance_narrative}",
                f"Top Performance Improvement Lever: {top_rec.get('title', 'Cost & Margin Optimization')} ({top_rec.get('current_baseline', '')}).",
                f"Scored Risk Highlights: {sum(1 for r in scored_risks if r['severity'] in {'HIGH', 'CRITICAL'})} elevated risk vector(s) identified across operational, balance-sheet, and external domains.",
                f"Forward Baseline: Projected 3-year revenue CAGR of {cagr_txt} informs reinvestment vs mitigation pacing.",
            ]
            summary_text = (
                f"Performance & Mitigation Agent synthesized telemetry across {len(weighted_items)}/5 specialist domains for {ticker}. "
                f"Corporate Performance Posture is '{stance.replace('_', ' ')}' (Health Index: {conviction_index}/100), "
                f"yielding {len(performance_recommendations)} prioritized performance-improvement and risk-mitigation recommendations."
            )

        data_payload = {
            "ticker": ticker,
            "strategic_stance": stance,
            "performance_posture": stance,
            "abstained": abstained,
            "abstention_reasons": abstention_reasons,
            "missing_domains": missing_domains,
            "conviction_index": conviction_index,
            "core_rationale": stance_narrative,
            "scored_risks": scored_risks,
            "performance_recommendations": performance_recommendations,
            "capital_allocation": capital_allocation,
            "phased_horizons": phased_horizons,
            "grounded_document_citation": rag_citation,
            "rag_citations_used": len(rag_evidence_list),
            "component_scores": raw_scores,
            "disagreement_metrics": disagreement_metrics,
            "equal_weight_comparison": {
                "evidence_weighted_signal": weighted_signal,
                "equal_weight_signal": equal_weight_signal,
                "signal_delta": round(weighted_signal - equal_weight_signal, 4)
                if (weighted_signal is not None and equal_weight_signal is not None) else None,
            },
            "freshness_details": agg_freshness,
        }

        context.set_shared("recommendation", data_payload)

        overall_completeness = round(len(weighted_items) / 5.0, 4)
        overall_quality = round(mean_q * (0.5 + 0.5 * (1.0 if rag_citation else 0.85)), 4) if weighted_items else 0.0
        conf = (
            0.0 if abstained
            else evidence_confidence(
                len(weighted_items),
                5,
                quality=(mean_q if weighted_items else 0.5) * (1.0 if rag_citation else 0.9),
            )
        )

        return AgentResult(
            agent_id=self.agent_id,
            agent_name=self.name,
            status=agent_status,
            confidence_score=conf,
            evidence_quality=overall_quality,
            data_completeness=overall_completeness,
            data_freshness=agg_freshness.get("timestamp"),
            freshness_details=agg_freshness,
            signal=None if abstained else weighted_signal,
            limitations=abstention_reasons if abstained else (
                [f"Missing domains excluded from synthesis: {', '.join(missing_domains)}"] if missing_domains else []
            ),
            confidence_basis=(
                f"abstained ({'; '.join(abstention_reasons)})"
                if abstained else
                f"{len(weighted_items)}/5 upstream domains available; "
                + ("grounded document citation found" if rag_citation else "no grounded citation")
            ),
            summary=summary_text,
            data=data_payload,
            key_insights=insights
        )
