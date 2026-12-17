from datetime import datetime
# pyrefly: ignore[missing-import]
from sqlalchemy import Column, Integer, String, Float, Text, DateTime, Boolean
from backend.app.database import Base

class OrchestrationRun(Base):
    """
    Multi-Agent Orchestration Run Record.
    Stores the full execution trace, consensus stance, telemetry, and synthesized multi-agent dossier.
    """
    __tablename__ = "orchestration_runs"

    id = Column(Integer, primary_key=True, index=True)
    run_id = Column(String(64), unique=True, index=True, nullable=False)
    ticker = Column(String(20), index=True, nullable=False)
    status = Column(String(30), nullable=False, default="COMPLETED") # PENDING, RUNNING, COMPLETED, PARTIAL, FAILED
    run_mode = Column(String(40), nullable=True, default="orchestrator_v2")

    # Corporate Financial Performance Posture: SCALE_AND_REINVEST, OPTIMIZE_AND_GROW,
    # STABILIZE_AND_OPTIMIZE, DELEVERAGE_AND_MITIGATE, LIQUIDITY_AND_TURNAROUND,
    # RISK_MITIGATION_PRIORITY, OPTIMIZE_AND_STABILIZE, INSUFFICIENT_EVIDENCE
    consensus_stance = Column(String(40), nullable=False, default="INSUFFICIENT_EVIDENCE")
    confidence_score = Column(Float, nullable=False, default=0.85)
    success_rate = Column(Float, nullable=True)
    schema_validity_rate = Column(Float, nullable=True)
    mean_evidence_quality = Column(Float, nullable=True)
    mean_completeness = Column(Float, nullable=True)
    disagreement_score = Column(Float, nullable=True)
    abstained = Column(Boolean, nullable=True, default=False)

    executive_summary = Column(Text, nullable=False)
    full_dossier_json = Column(Text, nullable=False) # Complete JSON serialization of all agent outputs

    total_execution_ms = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    completed_at = Column(DateTime, default=datetime.utcnow)


class AgentExecutionTrace(Base):
    """
    Granular execution trace for individual specialized agents.
    Tracks execution status, timing, parameters, confidence, quality, completeness, schema validity, and output payload.
    """
    __tablename__ = "agent_execution_traces"

    id = Column(Integer, primary_key=True, index=True)
    run_id = Column(String(64), index=True, nullable=False)

    agent_id = Column(String(50), nullable=False, index=True)
    agent_name = Column(String(100), nullable=False)

    status = Column(String(30), nullable=False, default="COMPLETED") # COMPLETED, INCOMPLETE, UNAVAILABLE, FAILED, INSUFFICIENT_EVIDENCE
    confidence_score = Column(Float, nullable=False, default=0.85)
    evidence_quality = Column(Float, nullable=True)
    data_completeness = Column(Float, nullable=True)
    data_freshness = Column(String(64), nullable=True)
    schema_valid = Column(Boolean, nullable=True, default=True)
    execution_time_ms = Column(Integer, nullable=False, default=0)

    input_context_json = Column(Text, nullable=True)
    output_data_json = Column(Text, nullable=True)
    error_message = Column(Text, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
