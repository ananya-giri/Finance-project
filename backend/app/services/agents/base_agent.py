import threading
import time
import logging
from abc import ABC, abstractmethod
from typing import Dict, Any, List, Optional
from sqlalchemy.orm import Session

logger = logging.getLogger("multi_agent")

VALID_AGENT_STATUSES = {"COMPLETED", "INCOMPLETE", "UNAVAILABLE", "FAILED", "INSUFFICIENT_EVIDENCE"}


class AgentContext:
    """
    Shared execution context provided to every specialized AI agent.
    Carries target ticker, database session, input parameters, and shared blackboard memory.
    """
    def __init__(
        self,
        ticker: str,
        db: Session,
        parameters: Optional[Dict[str, Any]] = None,
        shared_memory: Optional[Dict[str, Any]] = None,
        run_id: Optional[str] = None
    ):
        self.ticker = ticker.upper().strip()
        self.db = db
        self.parameters = parameters or {}
        self.shared_memory = shared_memory if shared_memory is not None else {}
        self._lock = threading.Lock()
        self.run_id = run_id or f"run_{int(time.time()*1000)}"

    def get_shared(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self.shared_memory.get(key, default)

    def set_shared(self, key: str, value: Any):
        with self._lock:
            self.shared_memory[key] = value


class AgentResult:
    """
    Standardized result payload returned by every specialized AI agent.
    """
    def __init__(
        self,
        agent_id: str,
        agent_name: str,
        status: str = "COMPLETED",
        confidence_score: float = 0.85,
        execution_time_ms: int = 0,
        summary: str = "",
        data: Optional[Dict[str, Any]] = None,
        key_insights: Optional[List[str]] = None,
        error: Optional[str] = None,
        confidence_basis: Optional[str] = None,
        evidence_quality: Optional[float] = None,
        data_completeness: Optional[float] = None,
        data_freshness: Optional[str] = None,
        freshness_details: Optional[Dict[str, Any]] = None,
        signal: Optional[float] = None,
        limitations: Optional[List[str]] = None,
    ):
        self.agent_id = agent_id
        self.agent_name = agent_name
        self.status = status
        self.confidence_score = confidence_score
        self.execution_time_ms = execution_time_ms
        self.summary = summary
        self.data = data or {}
        self.key_insights = key_insights or []
        self.error = error
        self.confidence_basis = confidence_basis
        if evidence_quality is None:
            self.evidence_quality = 0.0 if status in {"FAILED", "UNAVAILABLE"} else max(0.0, min(1.0, float(confidence_score)))
        else:
            self.evidence_quality = max(0.0, min(1.0, float(evidence_quality)))
        if data_completeness is None:
            self.data_completeness = 0.0 if status in {"FAILED", "UNAVAILABLE"} else 1.0
        else:
            self.data_completeness = max(0.0, min(1.0, float(data_completeness)))
        self.data_freshness = data_freshness
        self.freshness_details = freshness_details
        self.signal = None if status in {"FAILED", "UNAVAILABLE"} else (
            max(-1.0, min(1.0, float(signal))) if signal is not None else None
        )
        self.limitations = limitations or []

    def to_dict(self) -> Dict[str, Any]:
        payload = {
            "agent_id": self.agent_id,
            "agent_name": self.agent_name,
            "status": self.status,
            "confidence_score": round(self.confidence_score, 4),
            "evidence_quality": round(self.evidence_quality, 4),
            "data_completeness": round(self.data_completeness, 4),
            "data_freshness": self.data_freshness,
            "freshness_details": self.freshness_details,
            "signal": round(self.signal, 4) if self.signal is not None else None,
            "execution_time_ms": self.execution_time_ms,
            "summary": self.summary,
            "data": self.data,
            "key_insights": self.key_insights,
            "limitations": self.limitations,
            "error": self.error,
            "confidence_basis": self.confidence_basis,
        }
        payload["schema_valid"] = len(validate_agent_result(payload)) == 0
        return payload


def validate_agent_result(payload: Dict[str, Any]) -> List[str]:
    """Validate structured contract invariants for an AgentResult dictionary."""
    required = [
        "agent_id",
        "agent_name",
        "status",
        "confidence_score",
        "evidence_quality",
        "data_completeness",
        "execution_time_ms",
        "summary",
        "data",
    ]
    errors = [f"missing:{k}" for k in required if k not in payload]
    status = payload.get("status")
    if status not in VALID_AGENT_STATUSES:
        errors.append(f"invalid:status:{status}")
    for key in ("confidence_score", "evidence_quality", "data_completeness"):
        val = payload.get(key)
        if not isinstance(val, (int, float)) or not 0.0 <= val <= 1.0:
            errors.append(f"invalid:{key}")
    sig = payload.get("signal")
    if sig is not None and (not isinstance(sig, (int, float)) or not -1.0 <= sig <= 1.0):
        errors.append("invalid:signal")
    exec_ms = payload.get("execution_time_ms")
    if not isinstance(exec_ms, (int, float)) or exec_ms < 0:
        errors.append("invalid:execution_time_ms")
    if status in {"FAILED", "UNAVAILABLE"} and payload.get("signal") is not None:
        errors.append("invariant:unavailable_or_failed_must_have_null_signal")
    return errors


def evidence_confidence(
    present: float,
    expected: float,
    quality: float = 1.0,
    floor: float = 0.30,
    ceiling: float = 0.95,
) -> float:
    """Phase 4: confidence from evidence coverage x quality, not a constant.

    present/expected = fraction of expected inputs actually available;
    quality in [0,1] discounts stale/sample/unverified inputs.
    """
    coverage = 0.0 if expected <= 0 else max(0.0, min(1.0, present / expected))
    quality = max(0.0, min(1.0, quality))
    return round(floor + (ceiling - floor) * coverage * quality, 4)


class BaseAgent(ABC):
    """
    Abstract Base Class for Specialized AI Agents.
    Defines metadata, capabilities, lifecycle, and standardized execution wrapper.
    """
    agent_id: str = "BASE_AGENT"
    name: str = "Base Agent"
    role: str = "Generic AI Agent"
    description: str = "Base interface for all specialized financial agents"
    version: str = "1.0.0"
    capabilities: List[str] = []

    def get_metadata(self) -> Dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "name": self.name,
            "role": self.role,
            "description": self.description,
            "version": self.version,
            "capabilities": self.capabilities,
        }

    def run(self, context: AgentContext) -> AgentResult:
        """
        Lifecycle execution wrapper with performance timing, error containment, and logging.
        """
        start_time = time.perf_counter()
        logger.info(f"[{self.agent_id}] Starting execution for ticker {context.ticker}...")
        try:
            result = self.execute(context)
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            result.execution_time_ms = elapsed_ms
            logger.info(f"[{self.agent_id}] Completed in {elapsed_ms}ms with status {result.status}")
            return result
        except Exception as e:
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            logger.exception(f"[{self.agent_id}] Execution error: {str(e)}")
            return AgentResult(
                agent_id=self.agent_id,
                agent_name=self.name,
                status="FAILED",
                confidence_score=0.0,
                evidence_quality=0.0,
                data_completeness=0.0,
                signal=None,
                execution_time_ms=elapsed_ms,
                summary=f"Agent encountered an execution failure: {str(e)}",
                error=str(e),
                confidence_basis="execution exception — no evidence produced",
                data={"error_details": str(e)},
            )

    @abstractmethod
    def execute(self, context: AgentContext) -> AgentResult:
        """
        Agent-specific reasoning and quantitative processing logic.
        Must be implemented by subclasses.
        """
        pass


class AgentRegistry:
    """
    Central Registry managing all specialized AI agents.
    Provides introspection, discovery, and dynamic execution.
    """
    _agents: Dict[str, BaseAgent] = {}

    @classmethod
    def register(cls, agent: BaseAgent):
        cls._agents[agent.agent_id] = agent
        logger.info(f"Registered Agent: {agent.agent_id} ({agent.name})")

    @classmethod
    def get_agent(cls, agent_id: str) -> Optional[BaseAgent]:
        return cls._agents.get(agent_id.upper().strip())

    @classmethod
    def list_agents(cls) -> List[Dict[str, Any]]:
        return [agent.get_metadata() for agent in cls._agents.values()]

    @classmethod
    def get_all(cls) -> Dict[str, BaseAgent]:
        return dict(cls._agents)
