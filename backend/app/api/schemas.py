from datetime import datetime, date
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field, field_validator

from backend.app.security import is_safe_http_url, normalize_ticker


def _validate_ticker_field(v: str) -> str:
    return normalize_ticker(v)


def _validate_optional_url(v: Optional[str]) -> Optional[str]:
    if v is None or not str(v).strip():
        return None
    cleaned = str(v).strip()
    if not is_safe_http_url(cleaned):
        raise ValueError("source_url must be a valid http:// or https:// URL.")
    return cleaned


# ============================================================================
# Authentication & Session Schemas
# ============================================================================

class AuthRegisterRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=8, max_length=128)
    email: Optional[str] = Field(None, max_length=254)
    role: Optional[str] = Field(None, description="viewer, analyst, or admin (bootstrap user defaults to admin; subsequent users default to analyst)")


class AuthLoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class AuthUserResponse(BaseModel):
    id: int
    username: str
    email: Optional[str] = None
    role: str
    is_active: bool
    created_at: datetime
    last_login_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class AuthTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_minutes: int
    user: AuthUserResponse


class AuthStatusResponse(BaseModel):
    auth_required: bool
    authenticated: bool
    user: Optional[AuthUserResponse] = None
    bootstrap_available: bool = False

class CompanyResponse(BaseModel):
    id: int
    ticker: str
    name: str
    sector: Optional[str] = None
    industry: Optional[str] = None
    country: Optional[str] = None
    currency: Optional[str] = "USD"
    years_of_data_available: int
    has_five_year_history: bool
    latest_fiscal_year: Optional[int] = None
    latest_fiscal_period: Optional[str] = None
    last_synced_at: Optional[datetime] = None
    auto_sync_enabled: bool

    class Config:
        from_attributes = True


# ============================================================================
# Consolidated Endpoint Request Schemas
# ============================================================================

class ImpactAssessmentRequest(BaseModel):
    ticker: str = Field(..., description="Target company ticker")
    include_sample: bool = False
    max_events: int = Field(50, ge=1, le=200)

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    ticker: Optional[str] = None
    language: Optional[str] = Field(None, max_length=32)

    @field_validator("ticker")
    @classmethod
    def _opt_ticker(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not str(v).strip():
            return None
        return normalize_ticker(v)


class RepairRequest(BaseModel):
    apply: bool = False
    index: bool = False
    sec_tickers: List[str] = Field(default_factory=list, max_length=25)

    @field_validator("sec_tickers")
    @classmethod
    def _norm_sec_tickers(cls, v: List[str]) -> List[str]:
        return [normalize_ticker(t) for t in v]


class EvidenceAgentRequest(BaseModel):
    query: Optional[str] = Field(None, max_length=2000)
    features: Optional[Dict[str, Any]] = None


class Phase3PredictionRequest(BaseModel):
    features: Dict[str, Any]


class WatchlistRequest(BaseModel):
    ticker: str
    note: Optional[str] = Field(None, max_length=500)

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)


class HoldingRequest(BaseModel):
    ticker: str
    weight_pct: float = Field(..., gt=0.0, le=100.0)

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)

class PredictionExplainRequest(BaseModel):
    ticker: str = Field(..., description="Target ticker symbol (e.g. AAPL, TSLA)")
    forecast_type: str = Field("REVENUE", description="REVENUE, EBITDA, PROFIT, CASH_FLOW, DEMAND")
    horizon: str = Field("ANNUAL", description="QUARTERLY, ANNUAL, THREE_YEAR, FIVE_YEAR")

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)

class ShapFeatureItem(BaseModel):
    feature: str
    display_name: str
    feature_value: float
    shap_value: float
    absolute_importance: float
    directional_influence: str
    impact_description: str

class TraceabilityCitationItem(BaseModel):
    document_id: Any = None
    document_title: str
    document_type: str
    fiscal_period: Optional[str] = None
    page_number: Optional[int] = None
    chunk_index: Optional[int] = None
    sha256_hash: Optional[str] = None
    excerpt: str
    provenance_status: str
    verification_status: Optional[str] = None
    attribution_weight: float

class PredictionExplainResponse(BaseModel):
    explain_id: str
    ticker: str
    target_type: str
    forecast_type: str
    horizon: str
    base_value: float
    top_driver: str
    feature_importance: List[ShapFeatureItem]
    narrative_explanation: str
    traceability_sources: List[TraceabilityCitationItem]
    confidence_score: float
    created_at: str

class RecommendationDriverItem(BaseModel):
    pillar: str
    key_driver: str
    driver_value: str
    directional_weight: str
    weight_pct: float
    rationale: str

class RecommendationExplainResponse(BaseModel):
    explain_id: str
    ticker: str
    target_type: str
    key_drivers: List[RecommendationDriverItem]
    narrative_explanation: str
    traceability_sources: List[TraceabilityCitationItem]
    confidence_score: float
    created_at: str

class TraceabilityMapResponse(BaseModel):
    ticker: str
    total_documents: int
    citations: List[TraceabilityCitationItem]

class PredictionRunRequest(BaseModel):
    ticker: str
    forecast_type: str = "REVENUE"  # REVENUE, EBITDA, PROFIT, CASH_FLOW, DEMAND
    horizon: str = "ANNUAL"         # QUARTERLY, ANNUAL, THREE_YEAR, FIVE_YEAR

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)

class ModelPerformance(BaseModel):
    model: str
    rmse: Optional[float] = None
    mae: Optional[float] = None
    mape: Optional[float] = None
    status: str
    is_best: Optional[bool] = False
    holdout_points: Optional[int] = None
    # How many samples the model's MAPE was trained on (evidence bar for
    # "best": >= 3 training samples and >= 2 holdout points). Without this
    # the API silently drops the field and the frontend cannot show why a
    # model was not eligible to win.
    training_samples: Optional[int] = None
    degenerate: Optional[bool] = False
    selection_note: Optional[str] = None
    # RandomForest only: the model's average error in the same units as its
    # prediction (percentage points), so the frontend can show the error
    # bar next to the number instead of a bare -46.43%.
    error_bar_pct_points: Optional[float] = None

class PredictionRunResponse(BaseModel):
    run_id: str
    ticker: str
    forecast_type: str
    horizon: str
    best_model: Optional[str] = None
    best_mape: Optional[float] = None
    models: List[ModelPerformance]
    ml_profit_forecast: Optional[dict] = None
    selection_notes: List[str] = []
    historical: List[dict]
    forecasts: dict
    status: str

class RetrainRequest(BaseModel):
    ticker: str

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)

class PredictionHistoryItem(BaseModel):
    run_id: str
    ticker: str
    forecast_type: str
    horizon: str
    best_model: Optional[str] = None
    best_mape: Optional[float] = None
    status: str
    created_at: datetime

    class Config:
        from_attributes = True


# ============================================================================
# Scenario Analysis Schemas
# ============================================================================

class ScenarioRunRequest(BaseModel):
    ticker: str = Field(..., description="Target ticker symbol (e.g. AAPL, TSLA)")
    scenario_type: str = Field(..., description="CURRENCY_FLUCTUATION, TARIFF_INCREASE, INTEREST_RATE_CHANGE, SUPPLY_CHAIN_DISRUPTION, MARKET_DOWNTURN")
    parameters: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Scenario-specific shock parameters")

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)

class MonteCarloRequest(BaseModel):
    ticker: str
    quarters: int = Field(12, ge=1, le=40)
    paths: int = Field(10000, ge=100, le=50000)
    shock_revenue_pct: float = Field(0.0, ge=-0.95, le=2.0)
    seed: int = 42

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)


class MetricShockItem(BaseModel):
    baseline: float
    delta: float
    post_scenario: float
    change_pct: float

class QuantitativeImpactSummary(BaseModel):
    revenue: MetricShockItem
    ebitda: MetricShockItem
    net_profit: MetricShockItem
    operating_cash_flow: MetricShockItem
    free_cash_flow: MetricShockItem
    eps: MetricShockItem
    overall_impact_severity: str

class RiskMitigationItem(BaseModel):
    horizon: str
    action: str

class ScenarioRunResponse(BaseModel):
    run_id: str
    ticker: str
    scenario_type: str
    scenario_name: str
    parameters: Dict[str, Any]
    baseline: Dict[str, Any]
    impacts: QuantitativeImpactSummary
    narrative_analysis: str
    risk_mitigations: List[RiskMitigationItem]
    confidence_score: float
    created_at: str
    status: str

class ScenarioHistoryItem(BaseModel):
    run_id: str
    ticker: str
    scenario_type: str
    scenario_name: str
    parameters: Dict[str, Any]
    impacts: Dict[str, Any]
    confidence_score: float
    created_at: str
    status: str


# ============================================================================
# Recommendation Generation Schemas
# ============================================================================

class RecommendationGenerateRequest(BaseModel):
    ticker: str = Field(..., description="Target company ticker, e.g. AAPL, TSLA, TCS")
    parameters: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Optional strategic focus constraints")

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)

class RecommendationItem(BaseModel):
    id: str
    category: str
    category_name: str
    title: str
    priority: str
    priority_score: float
    priority_rank: int
    timeframe: str
    expected_impact: str
    action_steps: List[str]
    supporting_metrics: Dict[str, Any]
    justification: str

class RecommendationReportResponse(BaseModel):
    report_id: str
    ticker: str
    title: str
    executive_summary: str
    recommendations: List[RecommendationItem]
    total_recommendations: int
    top_priority_category: str
    methodology: str
    confidence_score: float
    created_at: str
    status: str

class RecommendationHistoryItem(BaseModel):
    report_id: str
    ticker: str
    title: str
    total_recommendations: int
    top_priority_category: Optional[str] = None
    confidence_score: float
    created_at: str
    status: str

class IngestHistoryRequest(BaseModel):
    ticker: str = Field(..., description="Stock ticker symbol, e.g. AAPL, MSFT, TSLA")
    minimum_years: int = Field(5, ge=1, le=20, description="Minimum historical years to ingest")

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)

class StructuredMetricItem(BaseModel):
    id: int
    fiscal_period: str
    period_end_date: str
    year: int
    # 10 Core Metrics:
    revenue: Optional[float] = None
    ebitda: Optional[float] = None
    ebit: Optional[float] = None
    net_profit: Optional[float] = None
    operating_margin: Optional[float] = None
    operating_cash_flow: Optional[float] = None
    free_cash_flow: Optional[float] = None
    debt_ratio: Optional[float] = None
    debt_to_equity: Optional[float] = None
    eps: Optional[float] = None
    roe: Optional[float] = None
    roa: Optional[float] = None
    # Auxiliary indicators:
    gross_margin: Optional[float] = None
    current_ratio: Optional[float] = None
    source: Optional[str] = None
    updated_at: Optional[str] = None

class DocumentItem(BaseModel):
    id: int
    ticker: str
    doc_type: str
    title: str
    fiscal_period: Optional[str] = None
    file_name: str
    file_size_bytes: int
    mime_type: str
    content_snippet: Optional[str] = None
    text_length: int
    metadata_json: Optional[str] = None
    uploaded_at: datetime

    class Config:
        from_attributes = True


# ============================================================================
# Consolidated Endpoint Request Schemas
# ============================================================================

class ImpactAssessmentRequest(BaseModel):
    ticker: str = Field(..., description="Target company ticker")
    include_sample: bool = False
    max_events: int = Field(50, ge=1, le=200)

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    ticker: Optional[str] = None
    language: Optional[str] = Field(None, max_length=32)

    @field_validator("ticker")
    @classmethod
    def _opt_ticker(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not str(v).strip():
            return None
        return normalize_ticker(v)


class RepairRequest(BaseModel):
    apply: bool = False
    index: bool = False
    sec_tickers: List[str] = Field(default_factory=list, max_length=25)

    @field_validator("sec_tickers")
    @classmethod
    def _norm_sec_tickers(cls, v: List[str]) -> List[str]:
        return [normalize_ticker(t) for t in v]


class EvidenceAgentRequest(BaseModel):
    query: Optional[str] = Field(None, max_length=2000)
    features: Optional[Dict[str, Any]] = None


class Phase3PredictionRequest(BaseModel):
    features: Dict[str, Any]


class WatchlistRequest(BaseModel):
    ticker: str
    note: Optional[str] = Field(None, max_length=500)

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)


class HoldingRequest(BaseModel):
    ticker: str
    weight_pct: float = Field(..., gt=0.0, le=100.0)

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)

class UpdateLogItem(BaseModel):
    id: int
    ticker: Optional[str] = None
    event_type: str
    status: str
    report_type_detected: Optional[str] = None
    fiscal_period_detected: Optional[str] = None
    details: str
    created_at: datetime

    class Config:
        from_attributes = True


# ============================================================================
# Consolidated Endpoint Request Schemas
# ============================================================================

class ImpactAssessmentRequest(BaseModel):
    ticker: str = Field(..., description="Target company ticker")
    include_sample: bool = False
    max_events: int = Field(50, ge=1, le=200)

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    ticker: Optional[str] = None
    language: Optional[str] = Field(None, max_length=32)

    @field_validator("ticker")
    @classmethod
    def _opt_ticker(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not str(v).strip():
            return None
        return normalize_ticker(v)


class RepairRequest(BaseModel):
    apply: bool = False
    index: bool = False
    sec_tickers: List[str] = Field(default_factory=list, max_length=25)

    @field_validator("sec_tickers")
    @classmethod
    def _norm_sec_tickers(cls, v: List[str]) -> List[str]:
        return [normalize_ticker(t) for t in v]


class EvidenceAgentRequest(BaseModel):
    query: Optional[str] = Field(None, max_length=2000)
    features: Optional[Dict[str, Any]] = None


class Phase3PredictionRequest(BaseModel):
    features: Dict[str, Any]


class WatchlistRequest(BaseModel):
    ticker: str
    note: Optional[str] = Field(None, max_length=500)

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)


class HoldingRequest(BaseModel):
    ticker: str
    weight_pct: float = Field(..., gt=0.0, le=100.0)

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)

class SchedulerStatusResponse(BaseModel):
    scheduler_active: bool
    poll_interval_minutes: int
    last_check_timestamp: Optional[str] = None
    next_scheduled_run: Optional[str] = None
    monitored_companies_count: int
    recent_audit_logs: List[Dict[str, Any]]

# ============================================================================
# to Market Intelligence Schemas
# ============================================================================

class EconomicIndicatorItem(BaseModel):
    id: int
    category: str
    name: str
    symbol: str
    current_value: float
    previous_value: Optional[float] = None
    unit: str
    change_24h: Optional[float] = 0.0
    change_pct_24h: Optional[float] = 0.0
    frequency: str
    source: str
    historical_sparkline: Optional[str] = None
    last_updated: datetime

    class Config:
        from_attributes = True


# ============================================================================
# Consolidated Endpoint Request Schemas
# ============================================================================

class ImpactAssessmentRequest(BaseModel):
    ticker: str = Field(..., description="Target company ticker")
    include_sample: bool = False
    max_events: int = Field(50, ge=1, le=200)

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    ticker: Optional[str] = None
    language: Optional[str] = Field(None, max_length=32)

    @field_validator("ticker")
    @classmethod
    def _opt_ticker(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not str(v).strip():
            return None
        return normalize_ticker(v)


class RepairRequest(BaseModel):
    apply: bool = False
    index: bool = False
    sec_tickers: List[str] = Field(default_factory=list, max_length=25)

    @field_validator("sec_tickers")
    @classmethod
    def _norm_sec_tickers(cls, v: List[str]) -> List[str]:
        return [normalize_ticker(t) for t in v]


class EvidenceAgentRequest(BaseModel):
    query: Optional[str] = Field(None, max_length=2000)
    features: Optional[Dict[str, Any]] = None


class Phase3PredictionRequest(BaseModel):
    features: Dict[str, Any]


class WatchlistRequest(BaseModel):
    ticker: str
    note: Optional[str] = Field(None, max_length=500)

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)


class HoldingRequest(BaseModel):
    ticker: str
    weight_pct: float = Field(..., gt=0.0, le=100.0)

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)

class MarketEventItem(BaseModel):
    id: int
    title: str
    summary: str
    event_type: str
    impact_category: str
    severity: str
    sentiment: str
    sentiment_score: Optional[float] = None
    sentiment_method: Optional[str] = None
    confidence_score: float
    source: str
    source_url: Optional[str] = None
    affected_sectors: Optional[str] = "[]"
    affected_tickers: Optional[str] = "[]"
    event_date: datetime
    created_at: datetime

    class Config:
        from_attributes = True


# ============================================================================
# Consolidated Endpoint Request Schemas
# ============================================================================

class ImpactAssessmentRequest(BaseModel):
    ticker: str = Field(..., description="Target company ticker")
    include_sample: bool = False
    max_events: int = Field(50, ge=1, le=200)

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    ticker: Optional[str] = None
    language: Optional[str] = Field(None, max_length=32)

    @field_validator("ticker")
    @classmethod
    def _opt_ticker(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not str(v).strip():
            return None
        return normalize_ticker(v)


class RepairRequest(BaseModel):
    apply: bool = False
    index: bool = False
    sec_tickers: List[str] = Field(default_factory=list, max_length=25)

    @field_validator("sec_tickers")
    @classmethod
    def _norm_sec_tickers(cls, v: List[str]) -> List[str]:
        return [normalize_ticker(t) for t in v]


class EvidenceAgentRequest(BaseModel):
    query: Optional[str] = Field(None, max_length=2000)
    features: Optional[Dict[str, Any]] = None


class Phase3PredictionRequest(BaseModel):
    features: Dict[str, Any]


class WatchlistRequest(BaseModel):
    ticker: str
    note: Optional[str] = Field(None, max_length=500)

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)


class HoldingRequest(BaseModel):
    ticker: str
    weight_pct: float = Field(..., gt=0.0, le=100.0)

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)

class CreateMarketEventRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=300)
    summary: str = Field(..., min_length=1, max_length=5000)
    event_type: str = Field(..., description="TARIFF_CHANGE, TRADE_RESTRICTION, SANCTION, IMPORT_EXPORT_CURB, TAX_POLICY, GOVERNMENT_REGULATION, NEWS_ARTICLE, MARKET_REPORT")
    impact_category: Optional[str] = Field(None, description="FINANCIAL, REGULATORY, POLITICAL, ENVIRONMENTAL, SUPPLY_CHAIN, COMPETITIVE (leave empty for auto-classification)")
    severity: Optional[str] = "MEDIUM"
    sentiment: Optional[str] = "NEUTRAL"
    source: Optional[str] = Field("Intelligence Network", max_length=200)
    source_url: Optional[str] = None
    affected_sectors: Optional[List[str]] = []
    affected_tickers: Optional[List[str]] = []

    _validate_source_url = field_validator("source_url")(_validate_optional_url)

class ClassifyEventRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=10000, description="Headline, policy draft, news article, or regulatory memo")

class ClassifyEventResponse(BaseModel):
    title: str
    summary: str
    detected_event_type: str
    impact_category: str
    impact_description: str
    confidence_score: float
    severity: str
    sentiment: str
    affected_sectors: List[str]
    affected_tickers: List[str]
    suggested_actions: List[str]

class MarketIntelligenceDashboardResponse(BaseModel):
    total_indicators_tracked: int
    categories_breakdown: Dict[str, int]
    total_events: int
    impact_category_distribution: Dict[str, int]
    severity_distribution: Dict[str, int]
    latest_critical_events: List[MarketEventItem]
    continuous_collection_active: bool

# ============================================================================
# to Knowledge Management & RAG Schemas
# ============================================================================

def _require_ticker_scope(value: str) -> str:
    """RAG search/recommend must name one company.

    Missing, blank or "ALL" tickers are rejected (HTTP 422) rather
    than widening the search across companies; unscoped
    cross-company search was removed (2026-12-16 decision 2). The
    services fail closed the same way for non-API callers.
    """
    cleaned = value.strip().upper() if isinstance(value, str) else ""
    if not cleaned or cleaned == "ALL":
        raise ValueError(
            "ticker is required: unscoped cross-company search is "
            "not available; pass one company ticker (e.g. AAPL)")
    return cleaned


class RAGSearchRequest(BaseModel):
    query: str = Field(..., description="Semantic search query or question")
    ticker: str = Field(..., description="Company ticker scope (required, e.g. AAPL)")

    _validate_ticker = field_validator("ticker")(_require_ticker_scope)
    doc_type: Optional[str] = Field(None, description="Filter by document type (e.g. EARNINGS_CALL_TRANSCRIPT, BALANCE_SHEET)")
    fiscal_period: Optional[str] = Field(None, description="Filter by fiscal period (e.g. 2024-FY, 2024-Q4)")
    industry: Optional[str] = Field(None, description="Filter by company industry")
    geography: Optional[str] = Field(None, description="Filter by geography/country")
    min_confidence: Optional[float] = Field(None, ge=0.0, le=1.0, description="Minimum metadata confidence score (0.0 - 1.0)")
    min_similarity: Optional[float] = Field(0.35, ge=0.0, le=1.0, description="Minimum cosine similarity threshold (default 0.35)")
    top_k: Optional[int] = Field(5, ge=1, le=50, description="Maximum number of distinct evidence passages")

class EvidenceItem(BaseModel):
    chunk_id: int
    document_id: int
    title: str
    file_name: str
    ticker: str
    doc_type: str
    fiscal_period: Optional[str] = None
    chunk_index: int
    text: str
    similarity_score: float
    bm25_score: Optional[float] = None
    vector_rank: Optional[int] = None
    bm25_rank: Optional[int] = None
    metadata: Dict[str, Any]

class RAGSearchResponse(BaseModel):
    query: str
    results_count: int
    distinct_documents_count: int
    evidence: List[EvidenceItem]
    # Set when a search fails closed (e.g. no ticker scope).
    reason: Optional[str] = None

class CitationItem(BaseModel):
    citation_id: str
    # chunk_id is additive alongside chunk_index (existing consumers
    # keep working); it identifies the exact cited chunk row.
    chunk_id: Optional[int] = None
    document_id: int
    title: str
    file_name: str
    ticker: str
    doc_type: str
    fiscal_period: Optional[str] = None
    chunk_index: int
    similarity_score: float
    confidence_score: float
    excerpt: str
    # Topical-support verification (see rag_service.citation_support):
    # only support-verified citations are attached to grounded answers.
    support_verified: Optional[bool] = None
    support_coverage: Optional[float] = None
    support_matched_terms: List[str] = []

class RAGRecommendRequest(BaseModel):
    query: str = Field(..., description="Financial question or analysis prompt to evaluate")
    ticker: str = Field(..., description="Target company ticker (required, e.g. AAPL)")

    _validate_ticker = field_validator("ticker")(_require_ticker_scope)
    doc_type: Optional[str] = Field(None, description="Target document type filter")
    fiscal_period: Optional[str] = Field(None, description="Target fiscal period filter")
    industry: Optional[str] = Field(None, description="Target industry filter")
    geography: Optional[str] = Field(None, description="Target geography filter")
    min_confidence: Optional[float] = Field(None, ge=0.0, le=1.0, description="Minimum metadata confidence score (0.0 - 1.0)")
    min_similarity: Optional[float] = Field(0.68, ge=0.0, le=1.0, description="Citation/grounding similarity threshold applied after search-floor retrieval (default 0.68)")
    top_k: Optional[int] = Field(5, ge=1, le=50, description="Maximum evidence items to synthesize (matches /rag/search depth)")

class RAGRecommendResponse(BaseModel):
    status: str
    query: str
    target_ticker: Optional[str] = None
    recommendation: str
    key_findings: List[str]
    grounded: bool
    citations: List[CitationItem]
    evidence_count: int
    unverified_citation_count: int = 0
    dropped_citation_count: int = 0
    average_similarity: float
    insufficient_evidence_reason: Optional[str] = None

class RAGStatusResponse(BaseModel):
    status: str
    embedding_model: str
    vector_dimension: int
    total_documents_count: int
    eligible_documents_count: int = 0
    indexed_documents_count: int
    unindexed_document_ids: List[int] = []
    quarantined_documents_count: int = 0
    sample_documents_count: int = 0
    total_chunks_stored: int
    indexed_tickers: List[str]
    persistence_type: str

class RAGIndexDetailItem(BaseModel):
    status: str
    document_id: int
    ticker: Optional[str] = None
    title: Optional[str] = None
    chunks_count: Optional[int] = 0
    message: Optional[str] = None
    error: Optional[str] = None

class RAGIndexAllResponse(BaseModel):
    status: str
    message: str
    total_documents: int
    newly_indexed: int
    unchanged_count: int
    skipped_count: int
    failed_count: int
    total_chunks_stored: int
    details: List[RAGIndexDetailItem]

# ============================================================================
# Multi-Agent Orchestration Schemas
# ============================================================================

class AgentMetadataItem(BaseModel):
    agent_id: str
    name: str
    role: str
    description: str
    version: str
    capabilities: List[str]

class AgentRunRequest(BaseModel):
    ticker: str = Field(..., description="Target company ticker, e.g. AAPL, TSLA, TCS")
    parameters: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Optional custom parameters for the agent")

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)

class AgentResultResponse(BaseModel):
    agent_id: str
    agent_name: str
    status: str
    confidence_score: float
    execution_time_ms: int
    summary: str
    data: Dict[str, Any]
    key_insights: List[str]
    error: Optional[str] = None

class OrchestrationRunRequest(BaseModel):
    ticker: str = Field(..., description="Target ticker symbol to orchestrate across all specialized agents")
    parameters: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Optional parameters for the orchestrated run")

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)

class OrchestrationRunResponse(BaseModel):
    run_id: str
    ticker: str
    status: str
    consensus_stance: str
    conviction_score: float
    total_execution_ms: int
    timestamp: str
    executive_summary: str
    agent_findings: Dict[str, Any]
    consensus: Optional[Dict[str, Any]] = None
    telemetry: Optional[Dict[str, Any]] = None
    abstained: Optional[bool] = None
    phase1_parallel_ms: Optional[int] = None
    inter_agent_messages: List[Dict[str, Any]]
    orchestrator_metadata: Dict[str, Any]

class OrchestrationHistoryItem(BaseModel):
    id: int
    run_id: str
    ticker: str
    status: str
    consensus_stance: str
    confidence_score: float
    executive_summary: str
    total_execution_ms: int
    created_at: datetime
    completed_at: Optional[datetime] = None

    class Config:
        from_attributes = True


# ============================================================================
# Consolidated Endpoint Request Schemas
# ============================================================================

class ImpactAssessmentRequest(BaseModel):
    ticker: str = Field(..., description="Target company ticker")
    include_sample: bool = False
    max_events: int = Field(50, ge=1, le=200)

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    ticker: Optional[str] = None
    language: Optional[str] = Field(None, max_length=32)

    @field_validator("ticker")
    @classmethod
    def _opt_ticker(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not str(v).strip():
            return None
        return normalize_ticker(v)


class RepairRequest(BaseModel):
    apply: bool = False
    index: bool = False
    sec_tickers: List[str] = Field(default_factory=list, max_length=25)

    @field_validator("sec_tickers")
    @classmethod
    def _norm_sec_tickers(cls, v: List[str]) -> List[str]:
        return [normalize_ticker(t) for t in v]


class EvidenceAgentRequest(BaseModel):
    query: Optional[str] = Field(None, max_length=2000)
    features: Optional[Dict[str, Any]] = None


class Phase3PredictionRequest(BaseModel):
    features: Dict[str, Any]


class WatchlistRequest(BaseModel):
    ticker: str
    note: Optional[str] = Field(None, max_length=500)

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)


class HoldingRequest(BaseModel):
    ticker: str
    weight_pct: float = Field(..., gt=0.0, le=100.0)

    _validate_ticker = field_validator("ticker")(_validate_ticker_field)
