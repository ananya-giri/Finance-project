from typing import Any, Dict, List, Optional
from datetime import date
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Query
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.models.company import Company
from backend.app.models.unstructured_doc import UnstructuredDocument
from backend.app.models.update_log import UpdateLog
from backend.app.models.structured_metrics import StructuredMetric
from backend.app.models.market_intelligence import EconomicIndicator, MarketIntelligenceEvent
from backend.app.models.multi_agent import OrchestrationRun, AgentExecutionTrace
from backend.app.models.predictions import PredictionRun, ModelRegistry
from backend.app.models.scenario import ScenarioRun
from backend.app.models.recommendations import StrategicRecommendationReport
from backend.app.models.explainability import ExplainabilityRun
from backend.app.api.schemas import (
    CompanyResponse,
    IngestHistoryRequest,
    StructuredMetricItem,
    DocumentItem,
    UpdateLogItem,
    SchedulerStatusResponse,
    EconomicIndicatorItem,
    MarketEventItem,
    CreateMarketEventRequest,
    ClassifyEventRequest,
    ClassifyEventResponse,
    MarketIntelligenceDashboardResponse,
    RAGSearchRequest,
    RAGSearchResponse,
    RAGRecommendRequest,
    RAGRecommendResponse,
    RAGStatusResponse,
    RAGIndexAllResponse,
    AgentMetadataItem,
    AgentRunRequest,
    AgentResultResponse,
    OrchestrationRunRequest,
    OrchestrationRunResponse,
    OrchestrationHistoryItem,
    PredictionRunRequest,
    PredictionRunResponse,
    RetrainRequest,
    PredictionHistoryItem,
    ScenarioRunRequest,
    ScenarioRunResponse,
    MonteCarloRequest,
    ScenarioHistoryItem,
    RecommendationGenerateRequest,
    RecommendationReportResponse,
    RecommendationHistoryItem,
    PredictionExplainRequest,
    PredictionExplainResponse,
    RecommendationExplainResponse,
    TraceabilityMapResponse
)
from backend.app.services.historical_ingestion import HistoricalIngestionService
from backend.app.services.document_ingestion import DocumentIngestionService, SUPPORTED_DOC_TYPES
from backend.app.services.metrics_engine import MetricsEngine
from backend.app.services.scheduler_service import SchedulerService
from backend.app.services.market_intelligence import MarketIntelligenceService
from backend.app.services.rag_service import RAGService
from backend.app.services.agents import AgentRegistry, AgentContext, OrchestratorAgent
from backend.app.services.prediction_engine import PredictionEngine
from backend.app.services.scenario_analysis import ScenarioAnalysisEngine
from backend.app.services.recommendation_service import RecommendationService
from backend.app.services.explainability_engine import ExplainabilityEngine
import json


router = APIRouter(prefix="/api", tags=["financial-engine"])

@router.get("/ready")
def readiness_check(db: Session = Depends(get_db)):
    """Roadmap Phase 6 readiness: report degraded components honestly."""
    from sqlalchemy import text
    from backend.app.config import BASE_DIR, SCHEDULER_ENABLED
    from backend.app.services.data_integration import connector_status
    from backend.app.services.phase3_inference import phase3_model_status
    try:
        db.execute(text("SELECT 1"))
        database = "ok"
    except Exception as exc:
        database = f"unavailable: {exc}"
    phase3 = phase3_model_status()
    frontend_dist = BASE_DIR / "frontend-react" / "dist" / "index.html"
    components = {
        "database": database,
        "phase3_candidate_models": phase3.get("status"),
        "data_connectors": connector_status(),
        "frontend_build": "present" if frontend_dist.exists() else "missing",
        "scheduler_enabled": SCHEDULER_ENABLED,
    }
    ready = database == "ok"
    return {"status": "ready" if ready else "not_ready", "components": components}


@router.get("/health")
def health_check():
    """Liveness probe with the platform capability list."""
    return {
        "status": "healthy",
        "service": "FinIntel Financial Intelligence Platform",
        "capabilities": [
            "company-data", "documents", "metrics", "monitoring",
            "market-intelligence", "knowledge-base-rag", "multi-agent",
            "impact-assessment", "forecasting", "scenarios",
            "recommendations", "explainability", "multilingual-chat",
            "portfolio", "watchlist", "comparison", "reports",
        ],
    }



# ============================================================================
# 5-Year Historical Financial Data Management
# ============================================================================

@router.get("/companies", response_model=List[CompanyResponse])
def get_companies(db: Session = Depends(get_db)):
    """List all tracked companies and their 5-year history completeness status."""
    return db.query(Company).order_by(Company.ticker.asc()).all()

@router.post("/companies/ingest-historical")
def ingest_historical_data(req: IngestHistoryRequest, db: Session = Depends(get_db)):
    """
    Ingest historical financial data of companies for a minimum of 5 years.
    Automatically fetches Income Statements, Balance Sheets, Cash Flows,
    calculates all 10 metrics, and verifies 5-year history.
    """
    try:
        result = HistoricalIngestionService.ingest_company_history(
            db=db,
            ticker_symbol=req.ticker,
            minimum_years=req.minimum_years
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to ingest historical data: {str(e)}")

# ============================================================================
# Document & Statement Ingestion Hub (All 7 Supported Types)
# ============================================================================

@router.get("/documents/supported-types")
def get_supported_doc_types():
    """Returns the list of 7 supported document types supported."""
    return SUPPORTED_DOC_TYPES

@router.post("/documents/upload")
async def upload_document(
    ticker: str = Form(...),
    doc_type: str = Form(..., description="INCOME_STATEMENT, BALANCE_SHEET, CASH_FLOW, ANNUAL_REPORT, QUARTERLY_REPORT, INVESTOR_PRESENTATION, EARNINGS_CALL_TRANSCRIPT"),
    title: Optional[str] = Form(None),
    fiscal_period: Optional[str] = Form(None),
    period_type: str = Form("ANNUAL"),
    period_date: Optional[str] = Form(None),
    file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    """
    Ingest Income Statements, Balance Sheets, Cash Flow Statements,
    Annual Reports, Quarterly Reports, Investor Presentations, and Earnings Call Transcripts.
    """
    try:
        file_bytes = await file.read()
        p_date = date.fromisoformat(period_date) if period_date else None

        result = DocumentIngestionService.ingest_document(
            db=db,
            ticker=ticker,
            doc_type=doc_type,
            title=title or file.filename,
            file_bytes=file_bytes,
            original_filename=file.filename,
            fiscal_period=fiscal_period,
            period_type=period_type,
            period_date=p_date
        )
        return result
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Document ingestion failed: {str(e)}")

@router.get("/documents", response_model=List[DocumentItem])
def list_documents(
    ticker: Optional[str] = None,
    doc_type: Optional[str] = None,
    db: Session = Depends(get_db)
):
    """List ingested documents with metadata and extracted text snippets."""
    query = db.query(UnstructuredDocument)
    if ticker:
        query = query.filter(UnstructuredDocument.ticker == ticker.upper())
    if doc_type:
        query = query.filter(UnstructuredDocument.doc_type == doc_type.upper())
    return query.order_by(UnstructuredDocument.uploaded_at.desc()).all()

# ============================================================================
# Structured Financial Metrics Engine (All 10 Core Metrics)
# ============================================================================

@router.get("/metrics/{ticker}", response_model=List[StructuredMetricItem])
def get_company_metrics(
    ticker: str,
    period_type: str = Query("ANNUAL", description="ANNUAL or QUARTERLY"),
    db: Session = Depends(get_db)
):
    """
    Retrieves stored structured financial metrics:
    - Revenue
    - EBITDA
    - EBIT
    - Net Profit
    - Operating Margin
    - Cash Flow (Operating & Free Cash Flow)
    - Debt Ratio (Debt-to-Assets, Debt-to-Equity)
    - EPS
    - ROE
    - ROA
    """
    timeline = MetricsEngine.get_metrics_timeline(db, ticker, period_type.upper())
    if not timeline:
        # Check if company exists; if so but no metrics, return empty
        comp = db.query(Company).filter(Company.ticker == ticker.upper()).first()
        if not comp:
            raise HTTPException(status_code=404, detail=f"Company {ticker} not found. Please ingest first.")
    return timeline

@router.get("/metrics/{ticker}/summary")
def get_metrics_summary(ticker: str, db: Session = Depends(get_db)):
    """Executive high-level summary of financial health and 5-year growth rates."""
    comp = db.query(Company).filter(Company.ticker == ticker.upper()).first()
    if not comp:
        raise HTTPException(status_code=404, detail=f"Company {ticker} not found.")

    annual_metrics = db.query(StructuredMetric).filter(
        StructuredMetric.company_id == comp.id,
        StructuredMetric.period_type == "ANNUAL"
    ).order_by(StructuredMetric.period_end_date.asc()).all()

    if not annual_metrics:
        return {"ticker": comp.ticker, "summary": "No historical annual data ingested yet."}

    latest = annual_metrics[-1]
    oldest = annual_metrics[0]
    years_span = max(1, len(annual_metrics) - 1)

    cagr_revenue = None
    if oldest.revenue and latest.revenue and oldest.revenue > 0 and latest.revenue > 0:
        cagr_revenue = round(((latest.revenue / oldest.revenue) ** (1 / years_span) - 1) * 100, 2)

    return {
        "ticker": comp.ticker,
        "company_name": comp.name,
        "sector": comp.sector,
        "industry": comp.industry,
        "years_covered": len(annual_metrics),
        "has_five_year_history": comp.has_five_year_history,
        "period_range": f"{oldest.fiscal_period} to {latest.fiscal_period}",
        "latest_metrics": {
            "period": latest.fiscal_period,
            "revenue": latest.revenue,
            "ebitda": latest.ebitda,
            "ebit": latest.ebit,
            "net_profit": latest.net_profit,
            "operating_margin_pct": round(latest.operating_margin * 100, 2) if latest.operating_margin is not None else None,
            "operating_cash_flow": latest.operating_cash_flow,
            "free_cash_flow": latest.free_cash_flow,
            "debt_ratio": latest.debt_ratio,
            "eps": latest.eps,
            "roe_pct": round(latest.roe * 100, 2) if latest.roe is not None else None,
            "roa_pct": round(latest.roa * 100, 2) if latest.roa is not None else None
        },
        "revenue_5yr_cagr_pct": cagr_revenue,
        "status": "HEALTHY" if (latest.operating_margin or 0) > 0.15 else "MODERATE"
    }

# ============================================================================
# Automated Report Monitoring & Scheduler
# ============================================================================

@router.get("/scheduler/status", response_model=SchedulerStatusResponse)
def get_scheduler_status():
    """Returns current status of automated report watcher and audit summary."""
    return SchedulerService.get_status()

@router.post("/scheduler/check-now")
def trigger_immediate_check(ticker: Optional[str] = None, db: Session = Depends(get_db)):
    """Immediately checks for newly available reports across tracked companies."""
    results = SchedulerService.run_update_check(db, ticker)
    return {"status": "SUCCESS", "message": "Manual check completed", "results": results}

@router.post("/scheduler/simulate-new-report")
def simulate_new_report(ticker: str, report_type: str = "QUARTERLY_REPORT_10Q", quarter: Optional[str] = None, db: Session = Depends(get_db)):
    """
    Simulates a new quarterly or annual filing publication
    to test automated detection, ingestion, and metric recalculation.
    """
    return SchedulerService.simulate_new_report_release(db, ticker, report_type, quarter)

@router.post("/scheduler/interval")
def set_scheduler_interval(minutes: int = Query(..., ge=1, le=1440)):
    """Configure automated polling interval in minutes."""
    SchedulerService.set_interval(minutes)
    return {"status": "SUCCESS", "poll_interval_minutes": minutes}

@router.get("/scheduler/logs", response_model=List[UpdateLogItem])
def get_update_logs(limit: int = 50, db: Session = Depends(get_db)):
    """Audit log of automated checks, new reports detected, and metrics updates."""
    return db.query(UpdateLog).order_by(UpdateLog.created_at.desc()).limit(limit).all()

# ============================================================================
# External Market Intelligence Collection
# ============================================================================

@router.get("/market-intelligence/sentiment-status")
def sentiment_status_endpoint():
    """Phase 3: FinBERT availability (labelled lexicon fallback otherwise)."""
    from backend.app.services.sentiment_service import finbert_status

    return finbert_status()


@router.get("/market-intelligence/sentiment/{ticker}")
def ticker_sentiment_endpoint(ticker: str, db: Session = Depends(get_db)):
    """Phase 3: aggregate FinBERT news sentiment for a ticker."""
    from backend.app.services.sentiment_service import ticker_sentiment

    return ticker_sentiment(db, ticker)


@router.get("/market-intelligence/overview", response_model=MarketIntelligenceDashboardResponse)
def get_market_intelligence_overview(db: Session = Depends(get_db)):
    """
    Overview scorecard for Section 2.2:
    Indicators count, categories breakdown, events distribution across impact categories.
    """
    return MarketIntelligenceService.get_dashboard_summary(db)

@router.get("/market-intelligence/indicators", response_model=List[EconomicIndicatorItem])
def get_economic_indicators(
    category: Optional[str] = Query(None, description="EXCHANGE_RATE, INFLATION_RATE, INTEREST_RATE, COMMODITY_PRICE, STOCK_INDEX, INDUSTRY_GROWTH"),
    db: Session = Depends(get_db)
):
    """
    Retrieves external economic indicators across all 6 core categories.
    """
    # Seed indicators if empty
    count = db.query(EconomicIndicator).count()
    if count == 0:
        MarketIntelligenceService.collect_all_indicators(db)

    query = db.query(EconomicIndicator)
    if category and category.upper() != "ALL":
        query = query.filter(EconomicIndicator.category == category.upper())
    return query.order_by(EconomicIndicator.category.asc(), EconomicIndicator.name.asc()).all()

@router.post("/market-intelligence/indicators/sync")
def sync_economic_indicators(db: Session = Depends(get_db)):
    """
    Triggers continuous / live collection of external economic indicators.
    """
    res = MarketIntelligenceService.collect_all_indicators(db)
    return res

@router.get("/market-intelligence/events", response_model=List[MarketEventItem])
def get_market_events(
    impact_category: Optional[str] = Query(None, description="FINANCIAL, REGULATORY, POLITICAL, ENVIRONMENTAL, SUPPLY_CHAIN, COMPETITIVE"),
    event_type: Optional[str] = Query(None, description="TARIFF_CHANGE, TRADE_RESTRICTION, SANCTION, IMPORT_EXPORT_CURB, TAX_POLICY, GOVERNMENT_REGULATION, NEWS_ARTICLE, MARKET_REPORT"),
    severity: Optional[str] = Query(None, description="CRITICAL, HIGH, MEDIUM, LOW"),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db)
):
    """
    , Retrieves geopolitical/regulatory events, news, and market reports
    filtered by impact category and event type.
    """
    MarketIntelligenceService.seed_initial_events_if_empty(db)
    query = db.query(MarketIntelligenceEvent)

    if impact_category and impact_category.upper() != "ALL":
        query = query.filter(MarketIntelligenceEvent.impact_category == impact_category.upper())
    if event_type and event_type.upper() != "ALL":
        query = query.filter(MarketIntelligenceEvent.event_type == event_type.upper())
    if severity and severity.upper() != "ALL":
        query = query.filter(MarketIntelligenceEvent.severity == severity.upper())

    return query.order_by(MarketIntelligenceEvent.event_date.desc()).limit(limit).all()

@router.post("/market-intelligence/events", response_model=MarketEventItem)
def create_market_event(req: CreateMarketEventRequest, db: Session = Depends(get_db)):
    """
    Ingests a new geopolitical, regulatory, or market intelligence event.
    Automatically applies classification if impact_category is omitted.
    """
    import json
    from datetime import datetime

    impact_cat = req.impact_category
    sev = req.severity
    sent = req.sentiment
    conf = 0.88
    sectors = req.affected_sectors or []
    tickers = req.affected_tickers or []

    # If category not provided, auto-classify using engine
    if not impact_cat:
        classified = MarketIntelligenceService.classify_external_event(f"{req.title}. {req.summary}")
        impact_cat = classified["impact_category"]
        sev = classified["severity"]
        sent = classified["sentiment"]
        conf = classified["confidence_score"]
        if not sectors:
            sectors = classified["affected_sectors"]
        if not tickers:
            tickers = classified["affected_tickers"]

    new_event = MarketIntelligenceEvent(
        title=req.title,
        summary=req.summary,
        event_type=req.event_type.upper(),
        impact_category=impact_cat.upper(),
        severity=sev.upper(),
        sentiment=sent.upper(),
        confidence_score=conf,
        source=req.source or "Intelligence Network",
        source_url=req.source_url,
        affected_sectors=json.dumps(sectors),
        affected_tickers=json.dumps(tickers),
        event_date=datetime.utcnow()
    )
    db.add(new_event)
    db.commit()
    db.refresh(new_event)
    return new_event

@router.post("/market-intelligence/classify", response_model=ClassifyEventResponse)
def classify_market_event(req: ClassifyEventRequest):
    """
    Live NLP & Heuristic Event Impact Classifier.
    Analyzes any text input and classifies it into:
    - FINANCIAL
    - REGULATORY
    - POLITICAL
    - ENVIRONMENTAL
    - SUPPLY_CHAIN
    - COMPETITIVE
    Returns detected event type, severity, sentiment, affected sectors, and suggested actions.
    """
    if not req.text.strip():
        raise HTTPException(status_code=400, detail="Text cannot be empty.")
    return MarketIntelligenceService.classify_external_event(req.text)

@router.get("/market-intelligence/news", response_model=List[MarketEventItem])
def get_market_news_and_reports(
    limit: int = Query(30, ge=1, le=100),
    db: Session = Depends(get_db)
):
    """
    Retrieves relevant financial news articles and analytical market reports.
    """
    MarketIntelligenceService.seed_initial_events_if_empty(db)
    query = db.query(MarketIntelligenceEvent).filter(
        MarketIntelligenceEvent.event_type.in_(["NEWS_ARTICLE", "MARKET_REPORT"])
    )
    return query.order_by(MarketIntelligenceEvent.event_date.desc()).limit(limit).all()

@router.post("/market-intelligence/news/sync")
def sync_market_news(db: Session = Depends(get_db)):
    """
    Triggers live collection of recent market news and analytical reports.
    """
    count = MarketIntelligenceService.collect_live_market_news(db)
    return {"status": "SUCCESS", "articles_collected": count}

@router.get("/market-intelligence/impact-matrix")
def get_impact_matrix(db: Session = Depends(get_db)):
    """
    Generates an impact category distribution matrix across severities.
    """
    MarketIntelligenceService.seed_initial_events_if_empty(db)
    events = db.query(MarketIntelligenceEvent).all()
    categories = ["FINANCIAL", "REGULATORY", "POLITICAL", "ENVIRONMENTAL", "SUPPLY_CHAIN", "COMPETITIVE"]
    matrix = {cat: {"CRITICAL": 0, "HIGH": 0, "MEDIUM": 0, "LOW": 0, "TOTAL": 0} for cat in categories}

    for ev in events:
        cat = ev.impact_category
        sev = ev.severity
        if cat in matrix and sev in matrix[cat]:
            matrix[cat][sev] += 1
            matrix[cat]["TOTAL"] += 1

    return matrix

# ============================================================================
# Knowledge Management and RAG
# ============================================================================

@router.get("/rag/status", response_model=RAGStatusResponse)
def get_rag_status(db: Session = Depends(get_db)):
    """
    Returns persistent vector storage status, chunk counts,
    and verified embedding model specifications (BAAI/bge-small-en-v1.5).
    """
    return RAGService.get_rag_status(db)

@router.post("/rag/index/{document_id}")
def index_document(document_id: int, force: bool = Query(False), db: Session = Depends(get_db)):
    """
    Explicitly trigger persistent vector indexing for a document.
    Calculates SHA-256 hashes and guarantees idempotency.
    """
    try:
        return RAGService.index_document(db=db, document_id=document_id, force=force)
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Indexing failed: {str(e)}")

@router.post("/rag/index-all", response_model=RAGIndexAllResponse)
def index_all_documents(force: bool = Query(False), db: Session = Depends(get_db)):
    """
    Indexes / synchronizes all unstructured documents in the knowledge base.
    Guarantees idempotency via SHA-256 content hashing to avoid duplicate chunks.
    """
    try:
        return RAGService.index_all_unindexed(db=db, force=force)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Backfill indexing failed: {str(e)}")

@router.post("/rag/search", response_model=RAGSearchResponse)
def search_semantic_evidence(req: RAGSearchRequest, db: Session = Depends(get_db)):
    """
    Semantic Evidence Retrieval.
    - Symmetrically computes query vector via BAAI/bge-small-en-v1.5 (384 dimensions).
    - Ticker scope is required: missing/blank/"ALL" is rejected (422);
      unscoped cross-company search is not available.
    - Filters by ticker, doc_type, fiscal_period, industry, geography, and confidence score.
    - Ranks by cosine similarity and suppresses near-duplicates.
    - Preserves verifiable provenance and source attribution.
    """
    try:
        return RAGService.search_evidence(
            db=db,
            query=req.query,
            ticker=req.ticker,
            doc_type=req.doc_type,
            fiscal_period=req.fiscal_period,
            industry=req.industry,
            geography=req.geography,
            min_confidence=req.min_confidence,
            min_similarity=req.min_similarity or 0.35,
            top_k=req.top_k or 5
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Semantic retrieval failed: {str(e)}")

@router.post("/rag/recommend", response_model=RAGRecommendResponse)
def generate_grounded_recommendation(req: RAGRecommendRequest, db: Session = Depends(get_db)):
    """
    Grounded Financial Recommendations & RAG Synthesis.
    - Ticker scope is required: missing/blank/"ALL" is rejected (422);
      unscoped cross-company search is not available.
    - Synthesizes actionable recommendations strictly grounded in retrieved evidence.
    - References verifiable citations [Citation 1, Citation 2, ...].
    - Guardrail against hallucinations: Returns explicit INSUFFICIENT_EVIDENCE if no
      verified evidence passes the relevance threshold.
    """
    try:
        return RAGService.generate_grounded_recommendation(
            db=db,
            query=req.query,
            ticker=req.ticker,
            doc_type=req.doc_type,
            fiscal_period=req.fiscal_period,
            industry=req.industry,
            geography=req.geography,
            min_confidence=req.min_confidence,
            min_similarity=req.min_similarity if req.min_similarity is not None else 0.68,
            top_k=req.top_k or 5
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Recommendation synthesis failed: {str(e)}")


# ============================================================================
# Multi-Agent Orchestration
# ============================================================================

@router.get("/agents", response_model=List[AgentMetadataItem])
def list_agents():
    """
    The platform shall support multiple specialized AI agents.
    Returns the metadata, capabilities, roles, and status of all registered agents:
    - Financial Analysis Agent
    - Economic Intelligence Agent
    - Geopolitical Risk Agent
    - Industry Intelligence Agent
    - Forecasting Agent
    - Recommendation Agent
    - Explainability Agent
    - Orchestrator Agent
    """
    return AgentRegistry.list_agents()

@router.get("/agents/telemetry")
def agents_telemetry_endpoint(limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db)):
    """Aggregated agent execution time, success rate, schema validity, and evidence quality."""
    from backend.app.services.evidence_agents import get_agent_telemetry_summary

    return get_agent_telemetry_summary(db, limit=limit)

@router.get("/agents/{agent_id}", response_model=AgentMetadataItem)
def get_agent_details(agent_id: str):
    """Retrieve metadata and capabilities for a specific specialized agent."""
    agent = AgentRegistry.get_agent(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail=f"Specialized agent '{agent_id}' not found.")
    return agent.get_metadata()

@router.post("/agents/{agent_id}/run", response_model=AgentResultResponse)
def run_individual_agent(agent_id: str, req: AgentRunRequest, db: Session = Depends(get_db)):
    """
    to Executes an individual specialized AI agent on demand.
    Allows ad-hoc analytical deep dives for a company ticker.
    """
    agent = AgentRegistry.get_agent(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail=f"Specialized agent '{agent_id}' not found.")

    ctx = AgentContext(ticker=req.ticker, db=db, parameters=req.parameters or {})
    result = agent.run(ctx)
    return AgentResultResponse(
        agent_id=result.agent_id,
        agent_name=result.agent_name,
        status=result.status,
        confidence_score=result.confidence_score,
        execution_time_ms=result.execution_time_ms,
        summary=result.summary,
        data=result.data,
        key_insights=result.key_insights,
        error=result.error
    )

@router.post("/orchestration/run", response_model=OrchestrationRunResponse)
def run_orchestration(req: OrchestrationRunRequest, db: Session = Depends(get_db)):
    """
    The Orchestrator Agent shall coordinate all agents.
    Coordinates parallel data discovery, forward forecasting, strategic recommendation formulation,
    and transparent causal explainability.
    """
    orchestrator = AgentRegistry.get_agent("ORCHESTRATOR") or OrchestratorAgent()
    ctx = AgentContext(ticker=req.ticker, db=db, parameters=req.parameters or {})

    result = orchestrator.run(ctx)
    if result.status == "FAILED":
        raise HTTPException(status_code=500, detail=f"Multi-agent orchestration failed: {result.error}")

    dossier = result.data
    return OrchestrationRunResponse(
        run_id=dossier.get("run_id", "unknown"),
        ticker=dossier.get("ticker", req.ticker),
        status=dossier.get("status", "COMPLETED"),
        consensus_stance=dossier.get("consensus_stance", "INSUFFICIENT_EVIDENCE"),
        performance_posture=dossier.get("performance_posture") or dossier.get("consensus_stance", "INSUFFICIENT_EVIDENCE"),
        conviction_score=dossier.get("conviction_score", 0.0),
        total_execution_ms=dossier.get("total_execution_ms", 0),
        timestamp=dossier.get("timestamp", ""),
        executive_summary=dossier.get("executive_summary", ""),
        agent_findings=dossier.get("agent_findings", {}),
        consensus=dossier.get("consensus"),
        telemetry=dossier.get("telemetry"),
        abstained=dossier.get("abstained"),
        phase1_parallel_ms=dossier.get("phase1_parallel_ms"),
        rag_pipeline=dossier.get("rag_pipeline"),
        context_handoffs=dossier.get("context_handoffs", []),
        scored_risks=dossier.get("scored_risks", []),
        performance_recommendations=dossier.get("performance_recommendations", []),
        report_artifacts=dossier.get("report_artifacts"),
        report_preview=dossier.get("report_preview"),
        inter_agent_messages=dossier.get("inter_agent_messages", []),
        orchestrator_metadata=dossier.get("orchestrator_metadata", {})
    )

@router.get("/orchestration/runs", response_model=List[OrchestrationHistoryItem])
def get_orchestration_history(
    ticker: Optional[str] = Query(None, description="Optional filter by ticker symbol"),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db)
):
    """Returns chronological audit logs and dossiers of previous multi-agent orchestration runs."""
    q = db.query(OrchestrationRun)
    if ticker:
        q = q.filter(OrchestrationRun.ticker == ticker.upper().strip())
    runs = q.order_by(OrchestrationRun.created_at.desc()).limit(limit).all()
    return runs

@router.get("/orchestration/runs/{run_id}")
def get_orchestration_run_detail(run_id: str, db: Session = Depends(get_db)):
    """Retrieves full serialized multi-agent dossier and granular agent execution traces for a run ID."""
    run = db.query(OrchestrationRun).filter(OrchestrationRun.run_id == run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail=f"Orchestration run '{run_id}' not found.")

    traces = db.query(AgentExecutionTrace).filter(AgentExecutionTrace.run_id == run_id).all()

    parsed_dossier = {}
    if run.full_dossier_json:
        try:
            parsed_dossier = json.loads(run.full_dossier_json)
        except Exception:
            parsed_dossier = {"raw": run.full_dossier_json}

    return {
        "run_id": run.run_id,
        "ticker": run.ticker,
        "status": run.status,
        "consensus_stance": run.consensus_stance,
        "confidence_score": run.confidence_score,
        "executive_summary": run.executive_summary,
        "total_execution_ms": run.total_execution_ms,
        "created_at": run.created_at,
        "dossier": parsed_dossier,
        "traces": [
            {
                "agent_id": t.agent_id,
                "agent_name": t.agent_name,
                "status": t.status,
                "confidence_score": t.confidence_score,
                "execution_time_ms": t.execution_time_ms,
                "error_message": t.error_message,
                "created_at": t.created_at
            }
            for t in traces
        ]
    }

@router.get("/crewai/status")
def crewai_status_endpoint():
    """CrewAI/Gemini readiness: dependencies + API key, without making calls."""
    from backend.app.services.crewai_orchestrator import crewai_status
    return crewai_status()


@router.post("/crewai/run")
def run_crewai_analysis(req: OrchestrationRunRequest, db: Session = Depends(get_db)):
    """
    LLM-narrated financial analysis using CrewAI + LangChain + Gemini.

    This is NOT the multi-agent system: those requirements
    are implemented by the deterministic hand-rolled agents behind
    POST /orchestration/run, which remain the system of record (stance,
    conviction and dossier). This endpoint adds an LLM narrative on top:
    its forecasting tool reads the same PredictionEngine forecasts as
    /predictions, and the deterministic result is attached below for
    comparison. Do not present the LLM text as the outcome.

    Requires GOOGLE_API_KEY to be set in backend/.env
    """
    from backend.app.services.crewai_orchestrator import CrewAIUnavailable, FinancialCrewOrchestrator
    try:
        orchestrator = FinancialCrewOrchestrator()
    except CrewAIUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))
    result = orchestrator.run_analysis(ticker=req.ticker, db=db)
    # Attach the deterministic system-of-record result so the two answers
    # sit side by side with clear labels instead of silently disagreeing.
    try:
        latest = (
            db.query(OrchestrationRun)
            .filter(OrchestrationRun.ticker == req.ticker.upper().strip())
            .order_by(OrchestrationRun.created_at.desc())
            .first()
        )
        if latest is not None:
            result["deterministic_stance"] = latest.consensus_stance
            result["deterministic_conviction"] = latest.confidence_score
            result["deterministic_run_id"] = latest.run_id
        else:
            result["deterministic_stance"] = None
            result["deterministic_conviction"] = None
            result["deterministic_run_id"] = None
        result["scope_note"] = (
            "LLM narration; the deterministic result "
            "(deterministic_stance / deterministic_conviction) is the system of record."
        )
    except Exception:
        pass
    return result


@router.get("/orchestration/latest/{ticker}")
def get_latest_orchestration_for_ticker(ticker: str, db: Session = Depends(get_db)):
    """Retrieves the latest available multi-agent dossier for a specific company."""
    t_clean = ticker.upper().strip()
    run = (
        db.query(OrchestrationRun)
        .filter(OrchestrationRun.ticker == t_clean)
        .order_by(OrchestrationRun.created_at.desc())
        .first()
    )
    if not run:
        return {"status": "NO_PREVIOUS_RUN", "ticker": t_clean, "dossier": None}

    parsed_dossier = {}
    if run.full_dossier_json:
        try:
            parsed_dossier = json.loads(run.full_dossier_json)
        except Exception:
            pass

    return {
        "status": "FOUND",
        "run_id": run.run_id,
        "ticker": run.ticker,
        "consensus_stance": run.consensus_stance,
        "confidence_score": run.confidence_score,
        "created_at": run.created_at,
        "dossier": parsed_dossier
    }


# ============================================================================
# Predictive Analytics
# ============================================================================

@router.post("/predictions/run", response_model=PredictionRunResponse)
def run_prediction_endpoint(req: PredictionRunRequest, db: Session = Depends(get_db)):
    """
    Predict future business performance.
    REVENUE, EBITDA, PROFIT, CASH_FLOW, DEMAND forecasts.
    Horizons: QUARTERLY, ANNUAL, THREE_YEAR, FIVE_YEAR.
    Multiple ML forecasting models (Prophet, ARIMA, XGBoost, Linear).
    Automatic model comparison by MAPE & RMSE.
    """
    try:
        result = PredictionEngine.run_prediction(
            db=db,
            ticker=req.ticker,
            forecast_type=req.forecast_type,
            horizon=req.horizon
        )
        return result
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Prediction run failed: {str(e)}")

@router.get("/predictions/{ticker}", response_model=List[PredictionHistoryItem])
def get_prediction_history(ticker: str, limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    """Lists past ML prediction runs for a company ticker."""
    runs = (
        db.query(PredictionRun)
        .filter(PredictionRun.ticker == ticker.upper())
        .order_by(PredictionRun.created_at.desc())
        .limit(limit)
        .all()
    )
    return runs

@router.get("/predictions/run/{run_id}")
def get_prediction_run_detail(run_id: str, db: Session = Depends(get_db)):
    """Retrieves full model comparison, historical points, and multi-model forecast curves."""
    run = db.query(PredictionRun).filter(PredictionRun.run_id == run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail=f"Prediction run '{run_id}' not found.")
    return {
        "run_id": run.run_id,
        "ticker": run.ticker,
        "forecast_type": run.forecast_type,
        "horizon": run.horizon,
        "best_model": run.best_model,
        "best_mape": run.best_mape,
        "models": json.loads(run.models_json),
        "historical": json.loads(run.historical_json),
        "forecasts": json.loads(run.forecasts_json),
        "status": run.status,
        "created_at": run.created_at.isoformat(),
        "is_retrained": run.is_retrained,
        "retrained_at": run.retrained_at.isoformat() if run.retrained_at else None
    }

@router.post("/predictions/retrain/{ticker}")
def retrain_models_endpoint(ticker: str, db: Session = Depends(get_db)):
    """
    Retrains prediction models across all metrics using latest financial data.
    Updates model registry and logs audit timestamps.
    """
    try:
        return PredictionEngine.retrain_models(db=db, ticker=ticker)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Model retraining failed: {str(e)}")


# ============================================================================
# Scenario Analysis
# ============================================================================

@router.get("/scenarios/types")
def get_scenario_types():
    """
    Lists all 5 supported what-if simulation types with parameter schemas:
    - CURRENCY_FLUCTUATION
    - TARIFF_INCREASE
    - INTEREST_RATE_CHANGE
    - SUPPLY_CHAIN_DISRUPTION
    - MARKET_DOWNTURN
    """
    return ScenarioAnalysisEngine.get_supported_types()

@router.post("/scenarios/run", response_model=ScenarioRunResponse)
def run_scenario_endpoint(req: ScenarioRunRequest, db: Session = Depends(get_db)):
    """
    What-If Analysis Engine.
    Simulates currency fluctuations, tariffs, interest rates, supply chain, market downturns.
    Estimates quantitative financial impact (Revenue, EBITDA, Profit, Cash Flow, EPS).
    Uses ChromaDB RAG and LangChain / Google LLM for strategic narrative synthesis.
    """
    try:
        return ScenarioAnalysisEngine.run_scenario(
            db=db,
            ticker=req.ticker,
            scenario_type=req.scenario_type,
            parameters=req.parameters
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Scenario analysis failed: {str(e)}")

@router.post("/scenarios/monte-carlo")
def monte_carlo_endpoint(req: MonteCarloRequest, db: Session = Depends(get_db)):
    """Phase 5: Monte Carlo revenue/profit simulation with percentiles."""
    from backend.app.services.monte_carlo import monte_carlo

    return monte_carlo(
        db, req.ticker, quarters=req.quarters, paths=req.paths,
        shock_revenue_pct=req.shock_revenue_pct, seed=req.seed,
    )


@router.get("/scenarios/{ticker}", response_model=List[ScenarioHistoryItem])
def list_company_scenarios(ticker: str, limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    """Lists historical what-if simulations executed for a company ticker."""
    return ScenarioAnalysisEngine.list_scenarios(db=db, ticker=ticker, limit=limit)

@router.get("/scenarios/run/{run_id}")
def get_scenario_run_detail(run_id: str, db: Session = Depends(get_db)):
    """Granular quantitative shock matrix and LLM narrative for a specific scenario simulation."""
    res = ScenarioAnalysisEngine.get_scenario(db=db, run_id=run_id)
    if not res:
        raise HTTPException(status_code=404, detail=f"Scenario run '{run_id}' not found.")
    return res


# ============================================================================
# Recommendation Generation
# ============================================================================

@router.post("/recommendations/generate", response_model=RecommendationReportResponse)
def generate_recommendations_endpoint(req: RecommendationGenerateRequest, db: Session = Depends(get_db)):
    """
    The platform shall generate strategic recommendations.
    Comprehensive 6-Pillar recommendations:
      - Cost Optimization
      - Investment Prioritization
      - Risk Mitigation
      - Market Expansion
      - Pricing Strategies
      - Capital Allocation
    Ranked by priority score (High, Medium, Low / 0-100).
    Data-grounded financial justifications powered by LangChain + ChromaDB RAG.
    """
    try:
        return RecommendationService.generate_recommendations(
            db=db,
            ticker=req.ticker,
            context_params=req.parameters
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Strategic recommendation generation failed: {str(e)}")

@router.get("/recommendations/{ticker}", response_model=List[RecommendationHistoryItem])
def list_company_recommendations(ticker: str, limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    """List chronological strategic recommendation dossiers for a company."""
    return RecommendationService.list_reports(db=db, ticker=ticker, limit=limit)

@router.get("/recommendations/report/{report_id}")
def get_recommendation_report_detail(report_id: str, db: Session = Depends(get_db)):
    """to Retrieves full strategic blueprint, executive summary, and 6-pillar action items."""
    report = RecommendationService.get_report(db=db, report_id=report_id)
    if not report:
        raise HTTPException(status_code=404, detail=f"Recommendation report '{report_id}' not found.")
    return report

@router.get("/recommendations/latest/{ticker}")
def get_latest_recommendation_endpoint(ticker: str, db: Session = Depends(get_db)):
    """Retrieves the most recent strategic recommendations for a company."""
    report = RecommendationService.get_latest_report(db=db, ticker=ticker)
    if not report:
        return {"status": "NO_PREVIOUS_REPORT", "ticker": ticker.upper(), "report": None}
    return {"status": "FOUND", "report": report}


# ============================================================================
# Explainable AI & SHAP Attribution
# ============================================================================

@router.post("/explainability/prediction", response_model=PredictionExplainResponse)
def explain_prediction_endpoint(req: PredictionExplainRequest, db: Session = Depends(get_db)):
    """
    The system shall provide explainability for predictions.
    The system shall support SHAP-based feature importance explanations.
    The system shall provide traceability to source documents.
    Computes exact TreeExplainer / LinearExplainer SHAP values across 7 macro/financial features.
    """
    try:
        return ExplainabilityEngine.explain_prediction(
            db=db,
            ticker=req.ticker,
            forecast_type=req.forecast_type,
            horizon=req.horizon
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Prediction explainability failed: {str(e)}")

@router.post("/explainability/recommendation", response_model=RecommendationExplainResponse)
def explain_recommendations_endpoint(req: PredictionExplainRequest, db: Session = Depends(get_db)):
    """
    The system shall identify key drivers influencing recommendations.
    The system shall provide traceability to source documents.
    Decomposes decision weights, financial thresholds, and primary SEC source citations.
    """
    try:
        return ExplainabilityEngine.explain_recommendations(db=db, ticker=req.ticker)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Recommendation explainability failed: {str(e)}")

@router.get("/explainability/traceability/{ticker}", response_model=TraceabilityMapResponse)
def get_source_traceability_endpoint(ticker: str, db: Session = Depends(get_db)):
    """
    The system shall provide traceability to source documents.
    Returns verifiable primary source filings, extracted excerpts, page numbers, and SHA-256 hashes.
    """
    try:
        citations = ExplainabilityEngine._find_traceability_citations(db=db, ticker=ticker, topic="ALL")
        return {
            "ticker": ticker.upper(),
            "total_documents": len(citations),
            "citations": citations
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Traceability audit failed: {str(e)}")

@router.get("/explainability/history/{ticker}")
def list_explainability_history(ticker: str, limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    """Lists past explainability audits and SHAP runs."""
    runs = (
        db.query(ExplainabilityRun)
        .filter(ExplainabilityRun.ticker == ticker.upper())
        .order_by(ExplainabilityRun.created_at.desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "explain_id": r.explain_id,
            "ticker": r.ticker,
            "target_type": r.target_type,
            "target_id": r.target_id,
            "key_drivers": json.loads(r.key_drivers_json) if r.key_drivers_json else [],
            "confidence_score": r.confidence_score,
            "created_at": r.created_at.isoformat()
        }
        for r in runs
    ]





# ============================================================================
# to Impact Assessment Engine
# ============================================================================

from pydantic import BaseModel as _BaseModel


class ImpactAssessmentRequest(_BaseModel):
    ticker: str
    include_sample: bool = False
    max_events: int = 50
    refresh_live: bool = True


@router.post("/impact-assessment/run")
def run_impact_assessment(req: ImpactAssessmentRequest, db: Session = Depends(get_db)):
    """
    Collects optional live multi-source web events (SEC EDGAR, GDELT DOC 2.0,
    Yahoo Finance RSS), filters off-target noise, and quantifies company-specific
    impact across financial dimensions with temporal decay, FinBERT polarity,
    cluster damping, and tanh saturation.
    """
    from backend.app.services.impact_assessment import ImpactAssessmentService

    result = ImpactAssessmentService.assess_company(
        db,
        req.ticker,
        include_sample=req.include_sample,
        max_events=req.max_events,
        refresh_live=req.refresh_live,
    )
    if result.get("status") == "NOT_FOUND":
        raise HTTPException(status_code=404, detail=result.get("message", "ticker not found"))
    return result


@router.get("/impact-assessment/history")
def impact_assessment_history(
    ticker: Optional[str] = None,
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    from backend.app.services.impact_assessment import ImpactAssessmentService

    return ImpactAssessmentService.history(db, ticker=ticker, limit=limit)


# ============================================================================
# to Multilingual Chat
# ============================================================================

class ChatRequest(_BaseModel):
    message: str
    ticker: Optional[str] = None
    language: Optional[str] = None


@router.get("/chat/languages")
def chat_languages():
    """languages the chat can detect and answer in."""
    from backend.app.services.chat_service import ChatService

    return ChatService.supported_languages()


@router.post("/chat")
def chat_ask(req: ChatRequest, db: Session = Depends(get_db)):
    """
    Ask a financial question in your own language and get a
    grounded answer in the same language.
    """
    from backend.app.services.chat_service import ChatService

    if not req.message.strip():
        raise HTTPException(status_code=400, detail="message must not be empty")
    return ChatService.ask(db, req.message, ticker=req.ticker, language=req.language)


# ============================================================================
# Core Reliability: production-data repair + production-model SHAP
# ============================================================================

class RepairRequest(_BaseModel):
    apply: bool = False
    index: bool = False
    sec_tickers: List[str] = []


@router.post("/rag/repair")
def rag_repair(req: RepairRequest, db: Session = Depends(get_db)):
    """
    Quarantine mislabelled/duplicate/sample documents, label seeded demo
    events, optionally index eligible documents and ingest SEC filings.
    Dry-run by default (apply=false).
    """
    from backend.app.services.repair_service import run_repair

    return run_repair(
        db,
        apply=req.apply,
        index=req.index,
        sec_tickers=[t.upper() for t in req.sec_tickers],
    )


@router.get("/predictions/ml-forecast/{ticker}")
def ml_forecast_endpoint(ticker: str, db: Session = Depends(get_db)):
    """Phase 2: ML profit-growth forecast with prediction intervals,
    historical walk-forward performance and OOD reliability."""
    from backend.app.services.ml_forecast import predict_next_quarter_profit_growth

    return predict_next_quarter_profit_growth(db, ticker)


@router.get("/predictions/phase2/{model}/{ticker}")
def phase2_forecast_endpoint(model: str, ticker: str, db: Session = Depends(get_db)):
    """Phase 2 models: revenue_growth | profit_up | distress."""
    from backend.app.services.phase2_forecasts import phase2_forecast

    return phase2_forecast(db, ticker, model)


@router.get("/data-integration/status")
def data_integration_status_endpoint():
    from backend.app.services.data_integration import connector_status
    return connector_status()


@router.get("/data-integration/sec/{ticker}/submissions")
def sec_submissions_endpoint(ticker: str, limit: int = 20):
    from backend.app.services.data_integration import SECConnector
    return SECConnector().submissions(ticker, limit=limit)


@router.get("/data-integration/sec/{ticker}/company-facts")
def sec_company_facts_endpoint(ticker: str, limit_per_concept: int = 12):
    from backend.app.services.data_integration import SECConnector
    return SECConnector().company_facts(ticker, limit_per_concept=limit_per_concept)


@router.get("/data-integration/fred/{series_id}")
def fred_endpoint(series_id: str, limit: int = 24):
    from backend.app.services.data_integration import FREDConnector
    return FREDConnector().observations(series_id, limit=limit)


@router.get("/data-integration/gdelt")
def gdelt_endpoint(query: str, limit: int = 20, timespan: str = "7d"):
    from backend.app.services.data_integration import GDELTConnector
    return GDELTConnector().search(query, limit=limit, timespan=timespan)


class EvidenceAgentRequest(_BaseModel):
    query: Optional[str] = None
    features: Optional[dict] = None


@router.post("/agents/evidence-weighted/{ticker}")
def evidence_weighted_agents_endpoint(
    ticker: str,
    req: EvidenceAgentRequest,
    db: Session = Depends(get_db),
):
    """Roadmap Phase 4 evidence-weighted supervisor with RAG context handoffs,
    scored risks, performance improvement recommendations, and JSON/PDF reporting.
    """
    from backend.app.services.evidence_agents import EvidenceSupervisor, persist_evidence_run

    try:
        rag_status = RAGService.get_rag_status(db)
    except Exception:
        rag_status = None
    result = EvidenceSupervisor(db=db).run(ticker, query=req.query, features=req.features, rag_status=rag_status)
    persist_evidence_run(db, result)
    return result


class Phase3PredictionRequest(_BaseModel):
    features: dict


@router.get("/predictions/phase3/status")
def phase3_status_endpoint():
    """Phase 3 candidate model artifact status; not a production replacement."""
    from backend.app.services.phase3_inference import phase3_model_status

    return phase3_model_status()


@router.post("/predictions/phase3/{target}")
def phase3_prediction_endpoint(target: str, req: Phase3PredictionRequest):
    """Predict with a versioned Phase 3 candidate artifact from feature values."""
    from backend.app.services.phase3_inference import predict_phase3

    return predict_phase3(target, req.features)


@router.get("/explainability/ml-forecast/{ticker}")
def explain_ml_forecast_endpoint(ticker: str, db: Session = Depends(get_db)):
    """
    SHAP explanation of the actual production RandomForest profit
    forecast (not the 7-feature reference model). Returns unavailable
    honestly when the model file is missing or inputs are severely OOD.
    """
    from backend.app.services.ml_forecast import explain_ml_forecast

    return explain_ml_forecast(db, ticker)


@router.get("/explainability/phase2/{model}/{ticker}")
def explain_phase2_endpoint(model: str, ticker: str, db: Session = Depends(get_db)):
    """Phase 7: SHAP explanation of a Phase 2 model (revenue_growth,
    profit_up, distress). Suppressed honestly when inputs are severe OOD."""
    from backend.app.services.phase2_forecasts import explain_phase2

    return explain_phase2(db, ticker, model)


# ============================================================================
# Phase 9: Watchlist, Portfolio, Comparison, Automated Reports
# ============================================================================

class WatchlistRequest(_BaseModel):
    ticker: str
    note: Optional[str] = None


class HoldingRequest(_BaseModel):
    ticker: str
    weight_pct: float


@router.get("/watchlist")
def watchlist_endpoint(db: Session = Depends(get_db)):
    from backend.app.services.portfolio_service import watchlist_list

    return {"items": watchlist_list(db)}


@router.post("/watchlist")
def watchlist_add_endpoint(req: WatchlistRequest, db: Session = Depends(get_db)):
    from backend.app.services.portfolio_service import watchlist_add

    return watchlist_add(db, req.ticker, req.note)


@router.delete("/watchlist/{ticker}")
def watchlist_remove_endpoint(ticker: str, db: Session = Depends(get_db)):
    from backend.app.services.portfolio_service import watchlist_remove

    return watchlist_remove(db, ticker)


@router.get("/portfolio")
def portfolio_endpoint(db: Session = Depends(get_db)):
    from backend.app.services.portfolio_service import portfolio_summary

    return portfolio_summary(db)


@router.post("/portfolio/holdings")
def holding_upsert_endpoint(req: HoldingRequest, db: Session = Depends(get_db)):
    from backend.app.services.portfolio_service import holding_upsert

    return holding_upsert(db, req.ticker, req.weight_pct)


@router.delete("/portfolio/holdings/{ticker}")
def holding_remove_endpoint(ticker: str, db: Session = Depends(get_db)):
    from backend.app.services.portfolio_service import holding_remove

    return holding_remove(db, ticker)


@router.get("/compare")
def compare_endpoint(tickers: str, db: Session = Depends(get_db)):
    """Compare up to 6 tickers, comma-separated."""
    from backend.app.services.portfolio_service import compare_companies

    return compare_companies(db, [t for t in tickers.split(",") if t.strip()])


@router.get("/reports/{ticker}")
def report_endpoint(ticker: str, db: Session = Depends(get_db)):
    """Automated markdown report aggregating verified signals."""
    from backend.app.services.portfolio_service import generate_report

    return generate_report(db, ticker)


def _load_run_report_json(run_id: str, db: Session) -> Dict[str, Any]:
    from backend.app.services.reporting_service import build_json_report

    run = db.query(OrchestrationRun).filter(OrchestrationRun.run_id == run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail=f"Multi-agent run '{run_id}' not found.")
    try:
        dossier = json.loads(run.full_dossier_json)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Stored run dossier unreadable: {exc}") from exc
    return build_json_report(dossier)


@router.get("/reports/multi-agent/{run_id}/json")
def export_multi_agent_report_json(run_id: str, db: Session = Depends(get_db)):
    """Download structured JSON Corporate Financial Risk & Performance Improvement Report."""
    from fastapi.responses import Response

    report_json = _load_run_report_json(run_id, db)
    ticker = report_json.get("report_metadata", {}).get("ticker", "REPORT")
    payload = json.dumps(report_json, indent=2, default=str)
    return Response(
        content=payload,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="FinIntel_{ticker}_{run_id}.json"'},
    )


@router.get("/reports/multi-agent/{run_id}/pdf")
def export_multi_agent_report_pdf(run_id: str, db: Session = Depends(get_db)):
    """Download formatted PDF Corporate Financial Risk & Performance Improvement Report."""
    from fastapi.responses import Response
    from backend.app.services.reporting_service import build_pdf_report

    report_json = _load_run_report_json(run_id, db)
    ticker = report_json.get("report_metadata", {}).get("ticker", "REPORT")
    pdf_bytes = build_pdf_report(report_json)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="FinIntel_{ticker}_{run_id}.pdf"'},
    )
