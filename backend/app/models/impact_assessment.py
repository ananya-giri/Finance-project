from datetime import datetime

from sqlalchemy import Column, DateTime, Float, ForeignKey, Integer, String, Text

from backend.app.database import Base


class ImpactAssessmentRun(Base):
    """FR-024–FR-027: stored impact assessment of external events on a company."""

    __tablename__ = "impact_assessment_runs"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=True, index=True)
    ticker = Column(String(20), nullable=False, index=True)
    status = Column(String(30), nullable=False, default="COMPLETED")
    events_assessed = Column(Integer, nullable=False, default=0)
    net_revenue_impact_pct = Column(Float, nullable=True)
    net_ebitda_impact_pct = Column(Float, nullable=True)
    net_profitability_impact_pp = Column(Float, nullable=True)
    net_cost_impact_pct = Column(Float, nullable=True)
    net_cash_flow_impact_pct = Column(Float, nullable=True)
    net_market_share_impact_pp = Column(Float, nullable=True)
    overall_confidence = Column(Float, nullable=True)
    summary = Column(Text, nullable=True)
    result_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
