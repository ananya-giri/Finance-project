export type TabId = 
  | 'dashboard'
  | 'ingest'
  | 'documents'
  | 'metrics'
  | 'scheduler'
  | 'market-intelligence'
  | 'rag'
  | 'orchestration'
  | 'predictions'
  | 'scenarios'
  | 'recommendations'
  | 'explainability'
  | 'impact'
  | 'chat'
  | 'portfolio'
  | 'evidence-agents';

export interface Company {
  id: number;
  ticker: string;
  name?: string;
  sector?: string;
  industry?: string;
  country?: string;
  currency?: string;
  years_of_data_available?: number;
  has_five_year_history?: boolean;
  latest_fiscal_year?: number;
  latest_fiscal_period?: string;
  last_synced_at?: string;
  auto_sync_enabled?: boolean;
  data_points_count?: number;
  earliest_date?: string;
  latest_date?: string;
}

export interface DocumentItem {
  id: number;
  ticker?: string;
  title?: string;
  fiscal_period?: string;
  file_name: string;
  doc_type?: string;
  uploaded_at?: string;
  upload_timestamp?: string;
  chunk_count?: number;
  file_hash?: string;
  content_snippet?: string;
  metadata_json?: string;
  snippet?: string;
}

export interface MetricItem {
  id: number;
  ticker: string;
  period_type: string;
  period_end: string;
  revenue?: number;
  ebitda?: number;
  net_income?: number;
  free_cash_flow?: number;
  eps?: number;
}

export interface EconomicIndicator {
  id: number;
  indicator_name: string;
  country: string;
  current_value: number;
  unit: string;
  category: string;
  last_updated: string;
}

export interface GeopoliticalEvent {
  id: number;
  title: string;
  region: string;
  impact_level: string;
  sentiment_score: number;
  created_at: string;
}

export interface PredictionResult {
  run_id?: number;
  ticker: string;
  target_type: string;
  horizon: string;
  best_model: string;
  models?: Record<string, {
    rmse?: number;
    mape?: number;
    r2?: number;
    forecast?: number[];
  }>;
  forecast_dates?: string[];
  results?: any;
}

export interface MetricShockItem {
  baseline: number;
  delta: number;
  post_scenario: number;
  change_pct: number;
}

export interface ScenarioResult {
  run_id: string;
  ticker: string;
  scenario_type: string;
  scenario_name: string;
  parameters: Record<string, any>;
  baseline: Record<string, any>;
  impacts: {
    revenue: MetricShockItem;
    ebitda: MetricShockItem;
    net_profit: MetricShockItem;
    operating_cash_flow: MetricShockItem;
    free_cash_flow: MetricShockItem;
    eps: MetricShockItem;
    overall_impact_severity: string;
  };
  narrative_analysis: string;
  risk_mitigations: Array<{ horizon: string; action: string }>;
  confidence_score: number;
  created_at: string;
  status: string;
}

export interface RecommendationReport {
  report_id?: number;
  ticker: string;
  generated_at?: string;
  recommendations: Array<{
    id?: string;
    category: string;
    title: string;
    description: string;
    priority_score: number;
    priority_level: 'HIGH' | 'MEDIUM' | 'LOW';
    justification: string;
    impact_estimate?: string;
    timeline?: string;
  }>;
}

export interface ExplainabilityData {
  ticker: string;
  target_type?: string;
  model_name?: string;
  feature_importance?: Array<{ feature: string; importance: number }>;
  key_drivers?: Array<{ name: string; impact: string; value: number }>;
  shap_summary?: any;
  traceability_sources?: Array<{
    document_name: string;
    file_hash: string;
    relevance_score: number;
    snippet: string;
  }>;
}
