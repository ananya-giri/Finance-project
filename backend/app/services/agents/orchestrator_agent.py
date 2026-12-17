import time
import json
import uuid
import math
import logging
from datetime import datetime
from typing import Dict, Any, List, Optional
from sqlalchemy.orm import Session

from backend.app.services.agents.base_agent import (
    BaseAgent,
    AgentContext,
    AgentResult,
    AgentRegistry,
    validate_agent_result,
)
from backend.app.services.agents.financial_analysis_agent import FinancialAnalysisAgent
from backend.app.services.agents.economic_intelligence_agent import EconomicIntelligenceAgent
from backend.app.services.agents.geopolitical_risk_agent import GeopoliticalRiskAgent
from backend.app.services.agents.industry_intelligence_agent import IndustryIntelligenceAgent
from backend.app.services.agents.forecasting_agent import ForecastingAgent
from backend.app.services.agents.recommendation_agent import RecommendationAgent
from backend.app.services.agents.explainability_agent import ExplainabilityAgent
from backend.app.services.decision_engine import detect_disagreement
from backend.app.services.performance_advisory import make_handoff, posture_to_signal
from backend.app.services.rag_service import RAGService
from backend.app.services.reporting_service import build_json_report
from backend.app.models.multi_agent import OrchestrationRun, AgentExecutionTrace

logger = logging.getLogger("orchestrator_agent")


def _run_with_timeout(agent: BaseAgent, context: AgentContext, timeout_s: float) -> AgentResult:
    """Execute a single sequential agent with timeout and exception isolation."""
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(agent.run, context)
        try:
            return future.result(timeout=timeout_s)
        except FutureTimeout:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            return AgentResult(
                agent_id=agent.agent_id,
                agent_name=agent.name,
                status="FAILED",
                confidence_score=0.0,
                evidence_quality=0.0,
                data_completeness=0.0,
                signal=None,
                execution_time_ms=elapsed_ms,
                summary=f"Agent timed out after {timeout_s:.0f}s.",
                error="timeout",
                confidence_basis="timeout — no evidence produced",
            )
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            return AgentResult(
                agent_id=agent.agent_id,
                agent_name=agent.name,
                status="FAILED",
                confidence_score=0.0,
                evidence_quality=0.0,
                data_completeness=0.0,
                signal=None,
                execution_time_ms=elapsed_ms,
                summary=f"Agent failed: {exc}",
                error=str(exc),
                confidence_basis="failure — no evidence produced",
            )


class OrchestratorAgent(BaseAgent):
    """
    Orchestrator Agent
    Coordinates all specialized AI agents in a phased, dependency-driven workflow.
    Enforces quality/completeness/freshness tracking, handles failed/unavailable/incomplete
    agents, computes evidence-weighted vs equal-weight consensus, records run telemetry,
    and produces reliable INSUFFICIENT_EVIDENCE responses when required.
    """
    agent_id: str = "ORCHESTRATOR"
    name: str = "Multi-Agent Orchestrator Agent"
    role: str = "Master System Coordinator & Consensus Arbiter"
    description: str = "Coordinates multi-phase parallel dispatch, forward forecasting, strategic recommendation formulation, and explainability attribution across all specialized agents."
    version: str = "2.0.0"
    capabilities: List[str] = [
        "Phased Multi-Agent Workflow Coordination & Dependency Management",
        "Inter-Agent Shared Memory Bus & Signal Arbitration",
        "Persistent Run Trace & Audit Telemetry Logging",
        "Consensus Stance Derivation & Reliable INSUFFICIENT_EVIDENCE Abstention",
        "Single-Agent and Full-Pipeline Orchestration Modes"
    ]

    def execute(self, context: AgentContext) -> AgentResult:
        ticker = context.ticker
        db = context.db
        run_id = context.run_id or f"run_{uuid.uuid4().hex[:12]}"
        start_time = time.perf_counter()

        logger.info(f"=== [ORCHESTRATOR] Initiating Multi-Agent Workflow for {ticker} (Run: {run_id}) ===")

        traces: List[Dict[str, Any]] = []
        message_bus: List[Dict[str, Any]] = []
        context_handoffs: List[Dict[str, Any]] = []

        def log_message(sender: str, recipient: str, msg: str):
            message_bus.append({
                "timestamp": datetime.utcnow().isoformat(),
                "sender": sender,
                "recipient": recipient,
                "message": msg
            })

        def record_handoff(
            *,
            phase: str,
            from_agent: str,
            to_agent: str,
            context_artifact: str,
            summary: str,
            fields_passed: List[str],
            payload_preview: Dict[str, Any],
            rag_citations_count: int = 0,
            status: str = "DELIVERED",
        ):
            handoff = make_handoff(
                step=len(context_handoffs) + 1,
                phase=phase,
                from_agent=from_agent,
                to_agent=to_agent,
                context_artifact=context_artifact,
                summary=summary,
                fields_passed=fields_passed,
                payload_preview=payload_preview,
                rag_citations_count=rag_citations_count,
                status=status,
            )
            context_handoffs.append(handoff)
            log_message(from_agent, to_agent, f"[{context_artifact}] {summary}")

        log_message("Orchestrator", "System", f"Initialized RAG + Agentic workflow for ticker '{ticker}' (Run ID: {run_id}).")

        # PHASE 0: RAG QA Tool Retrieval from Vector Store (ChromaDB + SQLite Hybrid Index)
        rag_evidence_list: List[Dict[str, Any]] = []
        rag_status_info: Dict[str, Any] = {}
        rag_query = f"{ticker} financial performance risks margin cost optimization supply chain"
        if db is not None:
            try:
                rag_status_info = RAGService.get_rag_status(db)
            except Exception:
                rag_status_info = {}
            try:
                rag_res = RAGService.search_evidence(db=db, query=rag_query, ticker=ticker, top_k=4)
                rag_evidence_list = rag_res.get("evidence") or []
            except Exception as rag_exc:
                logger.warning(f"[ORCHESTRATOR] RAG QA lookup skipped for {ticker}: {rag_exc}")
        context.set_shared("rag_evidence", rag_evidence_list)
        rag_pipeline = {
            "status": rag_status_info.get("status", "UNAVAILABLE" if db is None else "EMPTY"),
            "embedding_model": rag_status_info.get("embedding_model", "BAAI/bge-small-en-v1.5"),
            "persistence_type": rag_status_info.get("persistence_type", "Hybrid SQLite + ChromaDB"),
            "total_documents_count": rag_status_info.get("total_documents_count", 0),
            "indexed_documents_count": rag_status_info.get("indexed_documents_count", 0),
            "total_chunks_stored": rag_status_info.get("total_chunks_stored", 0),
            "chroma_db": rag_status_info.get("chroma_db", {}),
            "query": rag_query,
            "retrieved_citations_count": len(rag_evidence_list),
            "citations": [
                {
                    "document_id": ev.get("document_id"),
                    "title": ev.get("title"),
                    "doc_type": ev.get("doc_type"),
                    "fiscal_period": ev.get("fiscal_period"),
                    "similarity_score": ev.get("similarity_score"),
                    "verification_status": (ev.get("metadata") or {}).get("verification_status"),
                    "snippet": (ev.get("text") or "")[:180],
                }
                for ev in rag_evidence_list
            ],
        }
        record_handoff(
            phase="RAG Retrieval",
            from_agent="RAG QA Tool (ChromaDB + Hybrid Index)",
            to_agent="Specialist & Mitigation Agents",
            context_artifact="rag_evidence",
            summary=(
                f"Retrieved {len(rag_evidence_list)} verified filing chunk(s) for '{ticker}'."
                if rag_evidence_list else
                f"No verified document chunks matched '{ticker}'; downstream agents notified of empty RAG context."
            ),
            fields_passed=["citations", "similarity_scores", "verification_status", "snippets"],
            payload_preview={
                "citations_count": len(rag_evidence_list),
                "top_titles": [c["title"] for c in rag_pipeline["citations"][:3]],
                "index_status": rag_pipeline["status"],
            },
            rag_citations_count=len(rag_evidence_list),
            status="DELIVERED" if rag_evidence_list else "EMPTY",
        )

        # PHASE 1: Parallel Fundamental & Environmental Gathering
        log_message("Orchestrator", "Phase 1 Agents", "Dispatching Phase 1: Status/financial health, macro monitoring, geopolitical risk, and industry intelligence.")

        fin_agent = AgentRegistry.get_agent("FINANCIAL_ANALYSIS") or FinancialAnalysisAgent()
        econ_agent = AgentRegistry.get_agent("ECONOMIC_INTELLIGENCE") or EconomicIntelligenceAgent()
        geo_agent = AgentRegistry.get_agent("GEOPOLITICAL_RISK") or GeopoliticalRiskAgent()
        ind_agent = AgentRegistry.get_agent("INDUSTRY_INTELLIGENCE") or IndustryIntelligenceAgent()

        phase1_start = time.perf_counter()
        phase1_results = _run_parallel(
            [fin_agent, econ_agent, geo_agent, ind_agent], context
        )
        phase1_ms = int((time.perf_counter() - phase1_start) * 1000)
        res_fin, res_econ, res_geo, res_ind = phase1_results

        agent_meta_bus: Dict[str, Any] = {}
        for res in phase1_results:
            res_dict = res.to_dict()
            traces.append(res_dict)
            agent_meta_bus[res.agent_id] = {
                "status": res.status,
                "evidence_quality": res.evidence_quality,
                "data_completeness": res.data_completeness,
                "freshness_details": res.freshness_details,
                "signal": res.signal,
            }
        context.set_shared("_agent_results", agent_meta_bus)

        fin_ms = res_fin.data.get("metrics_summary") or {}
        fin_sc = res_fin.data.get("scorecard") or {}
        record_handoff(
            phase="Phase 1 -> Phase 2",
            from_agent=fin_agent.name,
            to_agent="Forecasting & Scoring Agent",
            context_artifact="financial_analysis",
            summary=f"Passed financial baseline ({res_fin.status}, composite {fin_sc.get('composite_financial_score', 'N/A')}/100, margin {fin_ms.get('latest_operating_margin_pct', 'N/A')}%).",
            fields_passed=["latest_revenue", "latest_operating_margin_pct", "revenue_cagr_pct", "latest_debt_to_equity", "scorecard"],
            payload_preview={
                "composite_score": fin_sc.get("composite_financial_score"),
                "operating_margin_pct": fin_ms.get("latest_operating_margin_pct"),
                "revenue_cagr_pct": fin_ms.get("revenue_cagr_pct"),
                "verdict": res_fin.data.get("verdict"),
            },
            status="DELIVERED" if res_fin.status in {"COMPLETED", "INCOMPLETE"} else res_fin.status,
        )
        record_handoff(
            phase="Phase 1 -> Phase 2",
            from_agent=econ_agent.name,
            to_agent="Forecasting & Mitigation Agents",
            context_artifact="economic_intelligence",
            summary=f"Passed macro regime '{res_econ.data.get('macro_regime', 'N/A')}' (Macro Health {res_econ.data.get('macro_health_score', 'N/A')}/100).",
            fields_passed=["macro_regime", "macro_health_score", "key_metrics", "sensitivities"],
            payload_preview={
                "macro_regime": res_econ.data.get("macro_regime"),
                "macro_health_score": res_econ.data.get("macro_health_score"),
                "fed_funds_rate_pct": (res_econ.data.get("key_metrics") or {}).get("fed_funds_rate_pct"),
            },
            status="DELIVERED" if res_econ.status in {"COMPLETED", "INCOMPLETE"} else res_econ.status,
        )
        record_handoff(
            phase="Phase 1 -> Phase 3",
            from_agent=geo_agent.name,
            to_agent="Performance & Mitigation Agent",
            context_artifact="geopolitical_risk",
            summary=f"Passed geopolitical risk profile (GRI {res_geo.data.get('geopolitical_risk_index', 'N/A')}/100, {res_geo.data.get('risk_level', 'N/A')}).",
            fields_passed=["geopolitical_risk_index", "risk_level", "resilience_rating", "top_risk_events"],
            payload_preview={
                "gri": res_geo.data.get("geopolitical_risk_index"),
                "risk_level": res_geo.data.get("risk_level"),
                "events": res_geo.data.get("total_geopolitical_events"),
            },
            status="DELIVERED" if res_geo.status in {"COMPLETED", "INCOMPLETE"} else res_geo.status,
        )
        record_handoff(
            phase="Phase 1 -> Phase 2",
            from_agent=ind_agent.name,
            to_agent="Forecasting & Mitigation Agents",
            context_artifact="industry_intelligence",
            summary=f"Passed sector proxy & moat context (Moat {res_ind.data.get('competitive_moat', {}).get('rating', 'N/A')}, Sector Proxy {res_ind.data.get('sector_growth_proxy_pct', 'N/A')}%).",
            fields_passed=["sector_growth_proxy_pct", "competitive_moat", "lifecycle_phase", "industry_health_score"],
            payload_preview={
                "moat_rating": (res_ind.data.get("competitive_moat") or {}).get("rating"),
                "industry_health_score": res_ind.data.get("industry_health_score"),
                "sector_growth_proxy_pct": res_ind.data.get("sector_growth_proxy_pct"),
            },
            status="DELIVERED" if res_ind.status in {"COMPLETED", "INCOMPLETE"} else res_ind.status,
        )
        log_message("Orchestrator", "Phase 1 Agents", f"Phase 1 parallel wall time {phase1_ms}ms (sum of agent times {sum(r.execution_time_ms for r in phase1_results)}ms).")

        # PHASE 2: Predictive Forecasting & Multi-Scenario Projections
        fc_agent = AgentRegistry.get_agent("FORECASTING") or ForecastingAgent()
        res_fc = _run_with_timeout(fc_agent, context, _AGENT_TIMEOUT_S)
        traces.append(res_fc.to_dict())
        agent_meta_bus[res_fc.agent_id] = {
            "status": res_fc.status,
            "evidence_quality": res_fc.evidence_quality,
            "data_completeness": res_fc.data_completeness,
            "freshness_details": res_fc.freshness_details,
            "signal": res_fc.signal,
        }
        context.set_shared("_agent_results", agent_meta_bus)
        base_cagr_val = res_fc.data.get("scenarios", {}).get("base_case", {}).get("assumed_growth_cagr_pct")
        record_handoff(
            phase="Phase 2 -> Phase 3",
            from_agent=fc_agent.name,
            to_agent="Performance & Mitigation Agent",
            context_artifact="forecasting",
            summary=f"Passed 3-yr Bull/Base/Bear projections & ML profit signal ({res_fc.status}, Base CAGR {base_cagr_val}%).",
            fields_passed=["scenarios", "baseline_metrics", "ml_profit_forecast", "sensitivity_analysis"],
            payload_preview={
                "base_3y_cagr_pct": base_cagr_val,
                "ml_available": (res_fc.data.get("ml_profit_forecast") or {}).get("available"),
            },
            rag_citations_count=len(rag_evidence_list),
            status="DELIVERED" if res_fc.status in {"COMPLETED", "INCOMPLETE"} else res_fc.status,
        )

        # PHASE 3: Corporate Performance Improvement & Mitigation Synthesis
        recom_agent = AgentRegistry.get_agent("RECOMMENDATION") or RecommendationAgent()
        res_recom = _run_with_timeout(recom_agent, context, _AGENT_TIMEOUT_S)
        traces.append(res_recom.to_dict())
        scored_risks = res_recom.data.get("scored_risks") or []
        perf_recs = res_recom.data.get("performance_recommendations") or []
        posture_val = res_recom.data.get("performance_posture") or res_recom.data.get("strategic_stance", "N/A")
        record_handoff(
            phase="Phase 3 -> Phase 4",
            from_agent=recom_agent.name,
            to_agent="Explainability Agent",
            context_artifact="recommendation",
            summary=f"Passed scored risks ({len(scored_risks)}) & performance recommendations ({len(perf_recs)}) with posture {posture_val}.",
            fields_passed=["performance_posture", "conviction_index", "component_scores", "scored_risks", "performance_recommendations"],
            payload_preview={
                "performance_posture": posture_val,
                "health_index": res_recom.data.get("conviction_index"),
                "recommendations_count": len(perf_recs),
                "scored_risks_count": len(scored_risks),
            },
            rag_citations_count=res_recom.data.get("rag_citations_used", 0),
            status="DELIVERED" if res_recom.status in {"COMPLETED", "INCOMPLETE"} else res_recom.status,
        )

        # PHASE 4: Transparency & Explainability Attribution
        exp_agent = AgentRegistry.get_agent("EXPLAINABILITY") or ExplainabilityAgent()
        res_exp = _run_with_timeout(exp_agent, context, _AGENT_TIMEOUT_S)
        traces.append(res_exp.to_dict())
        record_handoff(
            phase="Phase 4 -> Phase 5",
            from_agent=exp_agent.name,
            to_agent="Reporting Agent (JSON & PDF)",
            context_artifact="explainability",
            summary=f"Passed exact factor attribution (gap {res_exp.data.get('faithfulness_gap_pts')} pts) & {len(res_exp.data.get('counterfactual_triggers') or [])} posture counterfactual(s).",
            fields_passed=["factor_attribution", "causal_chain", "counterfactual_triggers", "faithfulness_gap_pts"],
            payload_preview={
                "faithfulness_gap_pts": res_exp.data.get("faithfulness_gap_pts"),
                "counterfactuals_count": len(res_exp.data.get("counterfactual_triggers") or []),
            },
            status="DELIVERED" if res_exp.status in {"COMPLETED", "INCOMPLETE"} else res_exp.status,
        )

        # PHASE 5: Consensus Arbitration & Telemetry Assembly
        total_time_ms = int((time.perf_counter() - start_time) * 1000)
        all_results = [res_fin, res_econ, res_geo, res_ind, res_fc, res_recom, res_exp]
        base_confidence = (res_recom.data.get("conviction_index") or 0.0) / 100.0
        consensus = _consensus(all_results, base_confidence)

        recom_abstained = bool(res_recom.data.get("abstained")) or posture_val == "INSUFFICIENT_EVIDENCE"
        abstained = recom_abstained or consensus["abstained"]
        if abstained:
            consensus_stance = "INSUFFICIENT_EVIDENCE"
            confidence = 0.0
        else:
            consensus_stance = res_recom.data.get("performance_posture") or res_recom.data.get("strategic_stance", "STABILIZE_AND_OPTIMIZE")
            confidence = consensus["adjusted_confidence"]

        any_degraded = bool(
            consensus["failed_agents"]
            or consensus["unavailable_agents"]
            or consensus["incomplete_agents"]
            or abstained
        )
        run_status = "PARTIAL" if any_degraded else "COMPLETED"

        completed_count = sum(1 for r in all_results if r.status == "COMPLETED")
        success_rate = round(completed_count / len(all_results), 4)
        valid_count = sum(1 for t in traces if t.get("schema_valid", True))
        schema_validity_rate = round(valid_count / max(1, len(traces)), 4)
        mean_quality = round(sum(r.evidence_quality for r in all_results) / len(all_results), 4)
        mean_completeness = round(sum(r.data_completeness for r in all_results) / len(all_results), 4)

        telemetry = {
            "total_execution_ms": total_time_ms,
            "phase1_parallel_ms": phase1_ms,
            "agent_execution_ms": {r.agent_id: r.execution_time_ms for r in all_results},
            "success_rate": success_rate,
            "schema_validity_rate": schema_validity_rate,
            "mean_evidence_quality": mean_quality,
            "mean_completeness": mean_completeness,
            "status_counts": {
                "COMPLETED": completed_count,
                "INCOMPLETE": len(consensus["incomplete_agents"]),
                "UNAVAILABLE": len(consensus["unavailable_agents"]),
                "FAILED": len(consensus["failed_agents"]),
                "INSUFFICIENT_EVIDENCE": sum(1 for r in all_results if r.status == "INSUFFICIENT_EVIDENCE"),
            },
        }

        executive_summary = (
            f"RAG + Multi-Agent Orchestration completed for {ticker} in {total_time_ms}ms across 7 specialist agents and RAG QA retrieval. "
            f"Corporate Performance Posture is '{consensus_stance.replace('_', ' ')}' with an evidence-adjusted score of {confidence*100:.1f}%. "
            f"Financial score: {res_fin.data.get('scorecard', {}).get('composite_financial_score', 'unavailable')}/100, "
            f"geopolitical risk GRI: {res_geo.data.get('geopolitical_risk_index', 'unavailable')}/100, "
            f"projected Base 3-year Revenue CAGR: "
            f"{res_fc.data.get('scenarios', {}).get('base_case', {}).get('assumed_growth_cagr_pct', 'unavailable')}%. "
            f"Agent disagreement {consensus['disagreement']:.2f}, "
            f"{len(consensus['failed_agents'])} failed, {len(consensus['unavailable_agents'])} unavailable, "
            f"{len(consensus['incomplete_agents'])} incomplete."
        )

        report_artifacts = {
            "json_url": f"/api/reports/multi-agent/{run_id}/json",
            "pdf_url": f"/api/reports/multi-agent/{run_id}/pdf",
            "formats": ["JSON", "PDF"],
            "status": "READY",
        }
        record_handoff(
            phase="Phase 5 (Reporting)",
            from_agent="Reporting Agent",
            to_agent="Risk & Performance Report (JSON & PDF)",
            context_artifact="final_report",
            summary=f"Compiled downloadable JSON & PDF Risk & Performance Improvement Report for {ticker} ({consensus_stance}).",
            fields_passed=["scored_risks", "performance_recommendations", "context_handoffs", "rag_pipeline", "explainability"],
            payload_preview=report_artifacts,
            rag_citations_count=len(rag_evidence_list),
            status="READY",
        )

        dossier_payload = {
            "run_id": run_id,
            "ticker": ticker,
            "status": run_status,
            "consensus": consensus,
            "telemetry": telemetry,
            "phase1_parallel_ms": phase1_ms,
            "consensus_stance": consensus_stance,
            "performance_posture": consensus_stance,
            "abstained": abstained,
            "conviction_score": round(confidence * 100.0, 1),
            "total_execution_ms": total_time_ms,
            "timestamp": datetime.utcnow().isoformat(),
            "executive_summary": executive_summary,
            "rag_pipeline": rag_pipeline,
            "context_handoffs": context_handoffs,
            "scored_risks": scored_risks,
            "performance_recommendations": perf_recs,
            "report_artifacts": report_artifacts,
            "agent_findings": {
                "financial_analysis": res_fin.to_dict(),
                "economic_intelligence": res_econ.to_dict(),
                "geopolitical_risk": res_geo.to_dict(),
                "industry_intelligence": res_ind.to_dict(),
                "forecasting": res_fc.to_dict(),
                "recommendation": res_recom.to_dict(),
                "explainability": res_exp.to_dict()
            },
            "inter_agent_messages": message_bus,
            "orchestrator_metadata": self.get_metadata()
        }
        dossier_payload["report_preview"] = build_json_report(dossier_payload)

        if db is not None:
            try:
                dossier_json_str = json.dumps(dossier_payload)
                run_record = OrchestrationRun(
                    run_id=run_id,
                    ticker=ticker,
                    status=run_status,
                    run_mode="orchestrator_v2",
                    consensus_stance=consensus_stance,
                    confidence_score=confidence,
                    success_rate=success_rate,
                    schema_validity_rate=schema_validity_rate,
                    mean_evidence_quality=mean_quality,
                    mean_completeness=mean_completeness,
                    disagreement_score=consensus["disagreement"],
                    abstained=abstained,
                    executive_summary=executive_summary,
                    full_dossier_json=dossier_json_str,
                    total_execution_ms=total_time_ms,
                    created_at=datetime.utcnow(),
                    completed_at=datetime.utcnow()
                )
                db.add(run_record)

                for t in traces:
                    trace_record = AgentExecutionTrace(
                        run_id=run_id,
                        agent_id=t.get("agent_id", "UNKNOWN"),
                        agent_name=t.get("agent_name", "Unknown Agent"),
                        status=t.get("status", "COMPLETED"),
                        confidence_score=t.get("confidence_score", 0.0),
                        evidence_quality=t.get("evidence_quality", 0.0),
                        data_completeness=t.get("data_completeness", 0.0),
                        data_freshness=t.get("data_freshness"),
                        schema_valid=bool(t.get("schema_valid", True)),
                        execution_time_ms=t.get("execution_time_ms", 0),
                        input_context_json=json.dumps({"ticker": ticker}),
                        output_data_json=json.dumps(t.get("data", {})),
                        error_message=t.get("error"),
                        created_at=datetime.utcnow()
                    )
                    db.add(trace_record)

                db.commit()
                logger.info(f"[ORCHESTRATOR] Persisted Run {run_id} to database successfully.")
            except Exception as pe:
                db.rollback()
                logger.warning(f"[ORCHESTRATOR] Failed to persist orchestration run to DB (non-fatal): {pe}")

        return AgentResult(
            agent_id=self.agent_id,
            agent_name=self.name,
            status=run_status,
            confidence_score=confidence,
            evidence_quality=mean_quality,
            data_completeness=mean_completeness,
            confidence_basis=consensus["basis"],
            execution_time_ms=total_time_ms,
            summary=executive_summary,
            data=dossier_payload,
            key_insights=[
                f"Consensus Stance: {consensus_stance.replace('_', ' ')} (Conviction: {confidence*100:.1f}%).",
                f"Multi-Agent Execution: {completed_count}/7 completed in {total_time_ms}ms (Phase 1 parallel {phase1_ms}ms).",
                f"Inter-Agent Disagreement: {consensus['disagreement']:.2f} (confidence-weighted signal spread).",
                f"Telemetry: success rate {success_rate:.0%}, schema validity {schema_validity_rate:.0%}, mean quality {mean_quality:.2f}.",
            ]
        )


_AGENT_TIMEOUT_S = 30.0


def _run_parallel(agents, context):
    """Run independent agents concurrently with isolated DB sessions."""
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
    from sqlalchemy.orm import sessionmaker

    bind = context.db.get_bind() if context.db is not None else None
    LocalSession = sessionmaker(autocommit=False, autoflush=False, bind=bind) if bind is not None else None

    def _one(agent):
        if LocalSession is None:
            agent_context = AgentContext(
                ticker=context.ticker,
                db=None,
                parameters=dict(context.parameters),
                shared_memory=context.shared_memory,
                run_id=context.run_id,
            )
            return agent.run(agent_context)
        session = LocalSession()
        try:
            agent_context = AgentContext(
                ticker=context.ticker,
                db=session,
                parameters=dict(context.parameters),
                shared_memory=context.shared_memory,
                run_id=context.run_id,
            )
            return agent.run(agent_context)
        finally:
            session.close()

    results = [None] * len(agents)
    with ThreadPoolExecutor(max_workers=len(agents)) as pool:
        futures = {pool.submit(_one, agent): i for i, agent in enumerate(agents)}
        for future, index in futures.items():
            agent = agents[index]
            try:
                results[index] = future.result(timeout=_AGENT_TIMEOUT_S)
            except FutureTimeout:
                results[index] = AgentResult(
                    agent_id=agent.agent_id,
                    agent_name=agent.name,
                    status="FAILED",
                    confidence_score=0.0,
                    evidence_quality=0.0,
                    data_completeness=0.0,
                    signal=None,
                    summary=f"Agent timed out after {_AGENT_TIMEOUT_S:.0f}s; other agents continued.",
                    error="timeout",
                    confidence_basis="timeout — no evidence produced",
                )
            except Exception as exc:
                results[index] = AgentResult(
                    agent_id=agent.agent_id,
                    agent_name=agent.name,
                    status="FAILED",
                    confidence_score=0.0,
                    evidence_quality=0.0,
                    data_completeness=0.0,
                    signal=None,
                    summary=f"Agent failed: {exc}",
                    error=str(exc),
                    confidence_basis="failure — no evidence produced",
                )
    return results


def _agent_signal(result) -> Optional[float]:
    """Directional signal in [-1, 1] from an agent result, or None."""
    if getattr(result, "status", None) in {"FAILED", "UNAVAILABLE", "INSUFFICIENT_EVIDENCE"}:
        return None
    if getattr(result, "signal", None) is not None:
        return max(-1.0, min(1.0, float(result.signal)))
    data = result.data or {}
    score = (data.get("scorecard") or {}).get("composite_financial_score")
    if score is not None:
        return max(-1.0, min(1.0, (float(score) - 50.0) / 50.0))
    gri = data.get("geopolitical_risk_index")
    if gri is not None:
        return max(-1.0, min(1.0, (50.0 - float(gri)) / 50.0))
    health = data.get("industry_health_score")
    if health is not None:
        return max(-1.0, min(1.0, (float(health) - 50.0) / 50.0))
    cagr = ((data.get("scenarios") or {}).get("base_case") or {}).get("assumed_growth_cagr_pct")
    if cagr is not None:
        return max(-1.0, min(1.0, float(cagr) / 15.0))
    stance = data.get("performance_posture") or data.get("strategic_stance")
    if stance:
        return posture_to_signal(stance)
    regime = str(data.get("macro_regime", "")).upper()
    if regime and regime != "UNAVAILABLE":
        if any(w in regime for w in ("EXPANSION", "GROWTH", "BULL", "EASING")):
            return 0.4
        if any(w in regime for w in ("CONTRACTION", "RECESSION", "BEAR", "TIGHTENING", "STAGFLATION")):
            return -0.4
        return 0.0
    return None


def _consensus(results, base_confidence: float) -> Dict[str, Any]:
    """Evidence-weighted consensus with disagreement, freshness, and failure penalties."""
    signals = []
    failed = []
    unavailable = []
    incomplete = []
    weighted_items = []

    for result in results:
        status = getattr(result, "status", "COMPLETED")
        if status == "FAILED":
            failed.append(result.agent_id)
            continue
        if status == "UNAVAILABLE":
            unavailable.append(result.agent_id)
            continue
        if status == "INCOMPLETE":
            incomplete.append(result.agent_id)
        if status == "INSUFFICIENT_EVIDENCE":
            continue

        signal = _agent_signal(result)
        if signal is not None:
            q = float(getattr(result, "evidence_quality", result.confidence_score))
            c = float(getattr(result, "data_completeness", 1.0))
            f_details = getattr(result, "freshness_details", None) or {}
            f_score = float(f_details.get("score", 0.90))
            rel = 0.5 if status == "INCOMPLETE" else 1.0
            eff_w = max(0.05, result.confidence_score * max(0.1, q) * max(0.1, c) * max(0.1, f_score) * rel)
            signals.append({
                "agent_id": result.agent_id,
                "signal": round(signal, 3),
                "confidence": result.confidence_score,
                "evidence_quality": round(q, 3),
                "data_completeness": round(c, 3),
                "freshness_score": round(f_score, 3),
                "weight": round(eff_w, 4),
            })
            weighted_items.append({
                "agent": result.agent_id,
                "signal": signal,
                "raw_weight": eff_w,
            })

    if signals:
        weights = [s["weight"] for s in signals]
        w_sum = sum(weights)
        mean = sum(s["signal"] * w for s, w in zip(signals, weights)) / w_sum
        eq_mean = sum(s["signal"] for s in signals) / len(signals)
        variance = sum(w * (s["signal"] - mean) ** 2 for s, w in zip(signals, weights)) / w_sum
        disagreement = round(math.sqrt(variance), 3)
        for item, w in zip(weighted_items, weights):
            item["normalized_weight"] = w / w_sum
        disagreement_detail = detect_disagreement({"items": weighted_items})
    else:
        mean, eq_mean, disagreement = 0.0, 0.0, 1.0
        disagreement_detail = detect_disagreement({"items": []})

    mean_confidence = (
        sum(r.confidence_score for r in results) / len(results) if results else 0.0
    )
    mean_quality = (
        sum(float(getattr(r, "evidence_quality", r.confidence_score)) for r in results) / len(results)
        if results else 0.0
    )
    adjusted = base_confidence
    adjusted *= 0.5 + 0.5 * mean_confidence
    adjusted *= 1.0 - 0.35 * min(1.0, disagreement)
    adjusted *= max(0.10, 1.0 - 0.12 * (len(failed) + 0.6 * len(unavailable)))
    adjusted *= max(0.25, 1.0 - 0.05 * len(incomplete))
    adjusted = round(max(0.05, min(0.95, adjusted)), 4)

    abstention_reasons = []
    if len(signals) < 2:
        abstention_reasons.append(f"Fewer than 2 directional agent signals ({len(signals)}).")
    if results and len(failed) >= max(2, math.ceil(len(results) * 0.5)):
        abstention_reasons.append(f"Excessive agent failures ({len(failed)}/{len(results)}).")
    if len(signals) >= 2 and (
        disagreement_detail["disagreement_score"] >= 0.68
        or (disagreement_detail["weighted_std"] > 0.58 and disagreement_detail["opposing_polarity_conflict"] > 0.50)
    ):
        abstention_reasons.append(
            f"Severe signal conflict (disagreement score {disagreement_detail['disagreement_score']:.2f})."
        )

    return {
        "signals": signals,
        "weighted_mean_signal": round(mean, 3),
        "equal_weight_mean_signal": round(eq_mean, 3),
        "disagreement": disagreement,
        "disagreement_metrics": disagreement_detail,
        "mean_agent_confidence": round(mean_confidence, 4),
        "mean_evidence_quality": round(mean_quality, 4),
        "failed_agents": failed,
        "unavailable_agents": unavailable,
        "incomplete_agents": incomplete,
        "abstained": bool(abstention_reasons),
        "abstention_reasons": abstention_reasons,
        "base_confidence": round(base_confidence, 4),
        "adjusted_confidence": adjusted,
        "basis": (
            f"base {base_confidence:.2f} x evidence-quality x (1-0.35xdisagreement "
            f"{disagreement}) x failure/unavailable penalty ({len(failed)} failed, {len(unavailable)} unavailable)"
        ),
    }


def register_all_agents():
    """Initializes and registers all specialized AI agents into the central AgentRegistry."""
    AgentRegistry.register(FinancialAnalysisAgent())
    AgentRegistry.register(EconomicIntelligenceAgent())
    AgentRegistry.register(GeopoliticalRiskAgent())
    AgentRegistry.register(IndustryIntelligenceAgent())
    AgentRegistry.register(ForecastingAgent())
    AgentRegistry.register(RecommendationAgent())
    AgentRegistry.register(ExplainabilityAgent())
    AgentRegistry.register(OrchestratorAgent())
    logger.info("All 8 specialized AI agents successfully registered in AgentRegistry.")


register_all_agents()
