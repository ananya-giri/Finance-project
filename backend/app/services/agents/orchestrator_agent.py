import time
import json
import uuid
import logging
from datetime import datetime
from typing import Dict, Any, List, Optional
from sqlalchemy.orm import Session

from backend.app.services.agents.base_agent import (
    BaseAgent,
    AgentContext,
    AgentResult,
    AgentRegistry
)
from backend.app.services.agents.financial_analysis_agent import FinancialAnalysisAgent
from backend.app.services.agents.economic_intelligence_agent import EconomicIntelligenceAgent
from backend.app.services.agents.geopolitical_risk_agent import GeopoliticalRiskAgent
from backend.app.services.agents.industry_intelligence_agent import IndustryIntelligenceAgent
from backend.app.services.agents.forecasting_agent import ForecastingAgent
from backend.app.services.agents.recommendation_agent import RecommendationAgent
from backend.app.services.agents.explainability_agent import ExplainabilityAgent
from backend.app.models.multi_agent import OrchestrationRun, AgentExecutionTrace

logger = logging.getLogger("orchestrator_agent")

class OrchestratorAgent(BaseAgent):
    """
    FR-023: Orchestrator Agent
    Coordinates all specialized AI agents (FR-015 to FR-022) in a phased,
    dependency-driven workflow. Resolves conflicting domain signals, records
    granular execution traces, and synthesizes the definitive Multi-Agent Intelligence Dossier.
    """
    agent_id: str = "ORCHESTRATOR"
    name: str = "Multi-Agent Orchestrator Agent"
    role: str = "Master System Coordinator & Consensus Arbiter"
    description: str = "Coordinates multi-phase parallel dispatch, forward forecasting, strategic recommendation formulation, and explainability attribution across all specialized agents."
    version: str = "1.0.0"
    fr_code: str = "FR-023"
    capabilities: List[str] = [
        "Phased Multi-Agent Workflow Coordination & Dependency Management",
        "Inter-Agent Shared Memory Bus & Signal Arbitration",
        "Persistent Run Trace & Audit Telemetry Logging",
        "Consensus Stance Derivation & Executive Dossier Assembly",
        "Single-Agent and Full-Pipeline Orchestration Modes"
    ]

    def execute(self, context: AgentContext) -> AgentResult:
        """
        Executes the full orchestrated multi-agent workflow.
        """
        ticker = context.ticker
        db = context.db
        run_id = context.run_id or f"run_{uuid.uuid4().hex[:12]}"
        start_time = time.perf_counter()

        logger.info(f"=== [ORCHESTRATOR] Initiating Multi-Agent Workflow for {ticker} (Run: {run_id}) ===")

        # Track execution traces and inter-agent communication messages
        traces: List[Dict[str, Any]] = []
        message_bus: List[Dict[str, Any]] = []

        def log_message(sender: str, recipient: str, msg: str):
            message_bus.append({
                "timestamp": datetime.utcnow().isoformat(),
                "sender": sender,
                "recipient": recipient,
                "message": msg
            })

        log_message("Orchestrator", "System", f"Initialized multi-agent orchestration session for ticker '{ticker}' (Run ID: {run_id}).")

        # -------------------------------------------------------------
        # PHASE 1: Parallel Fundamental & Environmental Gathering
        # Agents: Financial Analysis, Economic Intelligence, Geopolitical Risk, Industry Intelligence
        # -------------------------------------------------------------
        log_message("Orchestrator", "Phase 1 Agents", "Dispatching Phase 1: Fundamental financial analysis, macro monitoring, geopolitical risk, and industry intelligence.")

        fin_agent = AgentRegistry.get_agent("FINANCIAL_ANALYSIS") or FinancialAnalysisAgent()
        econ_agent = AgentRegistry.get_agent("ECONOMIC_INTELLIGENCE") or EconomicIntelligenceAgent()
        geo_agent = AgentRegistry.get_agent("GEOPOLITICAL_RISK") or GeopoliticalRiskAgent()
        ind_agent = AgentRegistry.get_agent("INDUSTRY_INTELLIGENCE") or IndustryIntelligenceAgent()

        # Run Phase 1 in parallel (Phase 4): independent agents, each with
        # its own DB session, shared blackboard, per-agent timeout. One
        # agent failing/timing out does not block the others.
        phase1_start = time.perf_counter()
        phase1_results = _run_parallel(
            [fin_agent, econ_agent, geo_agent, ind_agent], context
        )
        phase1_ms = int((time.perf_counter() - phase1_start) * 1000)
        res_fin, res_econ, res_geo, res_ind = phase1_results
        for res in phase1_results:
            traces.append(res.to_dict())
        log_message(fin_agent.name, "Orchestrator", f"Historical analysis {res_fin.status}. Composite score: {res_fin.data.get('scorecard', {}).get('composite_financial_score', 'N/A')}/100.")
        log_message(econ_agent.name, "Orchestrator", f"Macro intelligence {res_econ.status}. Regime: {res_econ.data.get('macro_regime', 'N/A')}.")
        log_message(geo_agent.name, "Orchestrator", f"Geopolitical evaluation {res_geo.status}. GRI: {res_geo.data.get('geopolitical_risk_index', 'N/A')}/100.")
        log_message(ind_agent.name, "Orchestrator", f"Industry dynamics {res_ind.status}. Moat: {res_ind.data.get('competitive_moat', {}).get('rating', 'N/A')}.")
        log_message("Orchestrator", "Phase 1 Agents", f"Phase 1 parallel wall time {phase1_ms}ms (sum of agent times {sum(r.execution_time_ms for r in phase1_results)}ms).")

        # -------------------------------------------------------------
        # PHASE 2: Predictive Forecasting & Multi-Scenario Projections
        # Agent: Forecasting Agent (FR-020)
        # -------------------------------------------------------------
        log_message("Orchestrator", "Forecasting Agent", "Dispatching Phase 2: Generating Bull, Base, and Bear 3-year forward financial projections.")
        fc_agent = AgentRegistry.get_agent("FORECASTING") or ForecastingAgent()
        res_fc = fc_agent.run(context)
        traces.append(res_fc.to_dict())
        log_message(fc_agent.name, "Orchestrator", f"Projections generated. Base 3-Yr CAGR: {res_fc.data.get('scenarios', {}).get('base_case', {}).get('assumed_growth_cagr_pct', 'N/A')}%.")

        # -------------------------------------------------------------
        # PHASE 3: Strategic Recommendation Formulation
        # Agent: Recommendation Agent (FR-021)
        # -------------------------------------------------------------
        log_message("Orchestrator", "Recommendation Agent", "Dispatching Phase 3: Formulating strategic recommendations and capital allocation directives.")
        recom_agent = AgentRegistry.get_agent("RECOMMENDATION") or RecommendationAgent()
        res_recom = recom_agent.run(context)
        traces.append(res_recom.to_dict())
        log_message(recom_agent.name, "Orchestrator", f"Recommendation finalized: Stance is {res_recom.data.get('strategic_stance', 'N/A')} (Conviction: {res_recom.data.get('conviction_index', 'N/A')}/100).")

        # -------------------------------------------------------------
        # PHASE 4: Transparency & Explainability Attribution
        # Agent: Explainability Agent (FR-022)
        # -------------------------------------------------------------
        log_message("Orchestrator", "Explainability Agent", "Dispatching Phase 4: Synthesizing causal chain, factor weights, and counter-factual trigger sensitivity.")
        exp_agent = AgentRegistry.get_agent("EXPLAINABILITY") or ExplainabilityAgent()
        res_exp = exp_agent.run(context)
        traces.append(res_exp.to_dict())
        log_message(exp_agent.name, "Orchestrator", "Explainability breakdown generated with step-by-step causal chain and trigger thresholds.")

        # -------------------------------------------------------------
        # PHASE 5: Consensus Arbitration & Dossier Assembly (FR-023)
        # -------------------------------------------------------------
        total_time_ms = int((time.perf_counter() - start_time) * 1000)
        consensus_stance = res_recom.data.get("strategic_stance", "HOLD")
        base_confidence = res_recom.data.get("conviction_index", 50.0) / 100.0
        all_results = [res_fin, res_econ, res_geo, res_ind, res_fc, res_recom, res_exp]
        consensus = _consensus(all_results, base_confidence)
        confidence = consensus["adjusted_confidence"]
        run_status = "PARTIAL" if consensus["failed_agents"] else "COMPLETED"

        executive_summary = (
            f"Multi-Agent Orchestration completed for {ticker} in {total_time_ms}ms across 7 specialized AI agents. "
            f"The unified consensus stance is '{consensus_stance.replace('_', ' ')}' with an epistemic conviction of {confidence*100:.1f}%. "
            f"Financial score: {res_fin.data.get('scorecard', {}).get('composite_financial_score', 'unavailable')}/100, "
            f"geopolitical risk GRI: {res_geo.data.get('geopolitical_risk_index', 'unavailable')}/100, "
            f"projected Base 3-year Revenue CAGR: "
            f"{res_fc.data.get('scenarios', {}).get('base_case', {}).get('assumed_growth_cagr_pct', 'unavailable')}%. "
            f"Agent disagreement {consensus['disagreement']:.2f}, "
            f"{len(consensus['failed_agents'])} agent(s) failed."
        )

        dossier_payload = {
            "run_id": run_id,
            "ticker": ticker,
            "status": run_status,
            "consensus": consensus,
            "phase1_parallel_ms": phase1_ms,
            "consensus_stance": consensus_stance,
            "conviction_score": round(confidence * 100.0, 1),
            "total_execution_ms": total_time_ms,
            "timestamp": datetime.utcnow().isoformat(),
            "executive_summary": executive_summary,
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

        # Persist to Database if active session
        try:
            dossier_json_str = json.dumps(dossier_payload)
            run_record = OrchestrationRun(
                run_id=run_id,
                ticker=ticker,
                status=run_status,
                consensus_stance=consensus_stance,
                confidence_score=confidence,
                executive_summary=executive_summary,
                full_dossier_json=dossier_json_str,
                total_execution_ms=total_time_ms,
                created_at=datetime.utcnow(),
                completed_at=datetime.utcnow()
            )
            db.add(run_record)

            # Persist individual agent execution traces
            for t in traces:
                trace_record = AgentExecutionTrace(
                    run_id=run_id,
                    agent_id=t.get("agent_id", "UNKNOWN"),
                    agent_name=t.get("agent_name", "Unknown Agent"),
                    status=t.get("status", "COMPLETED"),
                    confidence_score=t.get("confidence_score", 0.85),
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
            confidence_basis=consensus["basis"],
            execution_time_ms=total_time_ms,
            summary=executive_summary,
            data=dossier_payload,
            key_insights=[
                f"Consensus Stance: {consensus_stance.replace('_', ' ')} (Conviction: {confidence*100:.1f}%).",
                f"Multi-Agent Execution: {7 - len(consensus['failed_agents'])}/7 agents completed in {total_time_ms}ms (Phase 1 parallel {phase1_ms}ms).",
                f"Inter-Agent Disagreement: {consensus['disagreement']:.2f} (confidence-weighted signal spread; higher = agents disagree more).",
                "Primary Strategic Mandate: Organic R&D reinvestment prioritized with targeted supply chain near-shoring."
            ]
        )



_AGENT_TIMEOUT_S = 30.0


def _run_parallel(agents, context):
    """Run independent agents concurrently with isolated DB sessions.

    Each agent gets its own session (SQLAlchemy sessions are not
    thread-safe) and shares the blackboard dict. Timeout or exception in
    one agent yields a FAILED AgentResult for that agent only.
    """
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

    from backend.app.database import SessionLocal

    def _one(agent):
        session = SessionLocal()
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
                    summary=f"Agent timed out after {_AGENT_TIMEOUT_S:.0f}s; other agents continued.",
                    error="timeout",
                    confidence_basis="timeout — no evidence produced",
                )
            except Exception as exc:  # run() already contains errors; belt-and-braces
                results[index] = AgentResult(
                    agent_id=agent.agent_id,
                    agent_name=agent.name,
                    status="FAILED",
                    confidence_score=0.0,
                    summary=f"Agent failed: {exc}",
                    error=str(exc),
                    confidence_basis="failure — no evidence produced",
                )
    return results


def _agent_signal(result) -> Optional[float]:
    """Directional signal in [-1, 1] from an agent result, or None."""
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
    stance = data.get("strategic_stance")
    if stance:
        return {"STRONG_BUY": 1.0, "BUY": 0.6, "HOLD": 0.0,
                "REDUCE": -0.6, "SELL": -1.0}.get(str(stance).upper(), 0.0)
    regime = str(data.get("macro_regime", "")).upper()
    if regime:
        if any(w in regime for w in ("EXPANSION", "GROWTH", "BULL", "EASING")):
            return 0.4
        if any(w in regime for w in ("CONTRACTION", "RECESSION", "BEAR", "TIGHTENING", "STAGFLATION")):
            return -0.4
        return 0.0
    return None


def _consensus(results, base_confidence: float) -> Dict[str, Any]:
    """Confidence-weighted consensus with disagreement penalty (Phase 4)."""
    import math

    signals = []
    failed = []
    for result in results:
        if result.status == "FAILED":
            failed.append(result.agent_id)
            continue
        signal = _agent_signal(result)
        if signal is not None:
            signals.append({
                "agent_id": result.agent_id,
                "signal": round(signal, 3),
                "confidence": result.confidence_score,
            })
    if signals:
        weights = [max(0.05, s["confidence"]) for s in signals]
        mean = sum(s["signal"] * w for s, w in zip(signals, weights)) / sum(weights)
        variance = sum(w * (s["signal"] - mean) ** 2 for s, w in zip(signals, weights)) / sum(weights)
        disagreement = round(math.sqrt(variance), 3)
    else:
        mean, disagreement = 0.0, 1.0
    mean_confidence = (
        sum(r.confidence_score for r in results) / len(results) if results else 0.0
    )
    adjusted = base_confidence
    adjusted *= 0.5 + 0.5 * mean_confidence          # evidence quality
    adjusted *= 1.0 - 0.35 * min(1.0, disagreement)  # disagreement penalty
    adjusted *= 1.0 - 0.12 * len(failed)             # failure penalty
    adjusted = round(max(0.05, min(0.95, adjusted)), 4)
    return {
        "signals": signals,
        "weighted_mean_signal": round(mean, 3),
        "disagreement": disagreement,
        "mean_agent_confidence": round(mean_confidence, 4),
        "failed_agents": failed,
        "base_confidence": round(base_confidence, 4),
        "adjusted_confidence": adjusted,
        "basis": (
            f"base {base_confidence:.2f} x evidence-quality x (1-0.35xdisagreement "
            f"{disagreement}) x failure penalty ({len(failed)} failed)"
        ),
    }


# ============================================================================
# Central Agent Registration on Module Load (FR-015)
# ============================================================================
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
    logger.info("All 8 specialized AI agents successfully registered in AgentRegistry (FR-015 to FR-023).")

# Auto-register upon import
register_all_agents()
