import axios from 'axios';

const api = axios.create({
  baseURL: '',
  headers: {
    'Content-Type': 'application/json',
  },
});

export const fetchHealth = async () => (await api.get('/api/health')).data;
export const fetchCompanies = async () => (await api.get('/api/companies')).data;
export const fetchDocuments = async () => (await api.get('/api/documents')).data;

export const uploadDocument = async (
  file: File,
  meta: { ticker: string; doc_type: string; title?: string; fiscal_period?: string; period_type?: string }
) => {
  const formData = new FormData();
  formData.append('file', file);
  formData.append('ticker', meta.ticker);
  formData.append('doc_type', meta.doc_type);
  if (meta.title) formData.append('title', meta.title);
  if (meta.fiscal_period) formData.append('fiscal_period', meta.fiscal_period);
  formData.append('period_type', meta.period_type || 'ANNUAL');
  return (await api.post('/api/documents/upload', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })).data;
};

export const ingestHistoricalData = async (data: {
  ticker: string;
  minimum_years?: number;
}) => (await api.post('/api/companies/ingest-historical', data)).data;

export const fetchMetrics = async (ticker: string, periodType: string = 'quarterly') =>
  (await api.get(`/api/metrics/${ticker}?period_type=${periodType}`)).data;

export const fetchMetricsSummary = async (ticker: string) =>
  (await api.get(`/api/metrics/${ticker}/summary`)).data;

export const fetchSchedulerStatus = async () => (await api.get('/api/scheduler/status')).data;
export const fetchSchedulerLogs = async (limit: number = 20) =>
  (await api.get(`/api/scheduler/logs?limit=${limit}`)).data;
export const triggerSchedulerCheck = async () => (await api.post('/api/scheduler/check-now')).data;
export const simulateNewReport = async (ticker: string, reportType: string) =>
  (await api.post(`/api/scheduler/simulate-new-report?ticker=${ticker}&report_type=${reportType}`)).data;

export const fetchMarketOverview = async () => (await api.get('/api/market-intelligence/overview')).data;
export const fetchMarketIndicators = async (category?: string) =>
  (await api.get(category ? `/api/market-intelligence/indicators?category=${category}` : '/api/market-intelligence/indicators')).data;
export const syncMarketIndicators = async () => (await api.post('/api/market-intelligence/indicators/sync')).data;
export const fetchMarketEvents = async () => (await api.get('/api/market-intelligence/events?limit=50')).data;
export const syncMarketNews = async () => (await api.post('/api/market-intelligence/news/sync')).data;
export const fetchImpactMatrix = async () => (await api.get('/api/market-intelligence/impact-matrix')).data;

export const fetchRagStatus = async () => (await api.get('/api/rag/status')).data;
// Ticker scope is required: unscoped cross-company RAG search is not available.
export const ragSearch = async (query: string, ticker: string, top_k: number = 5) =>
  (await api.post('/api/rag/search', { query, ticker, top_k })).data;
export const ragRepair = async (apply: boolean, index: boolean, sec_tickers: string[] = []) =>
  (await api.post('/api/rag/repair', { apply, index, sec_tickers })).data;
export const ragRecommend = async (query: string, ticker: string) =>
  (await api.post('/api/rag/recommend', { query, ticker })).data;
export const ragIndexAll = async () => (await api.post('/api/rag/index-all')).data;

export const fetchAgents = async () => (await api.get('/api/agents')).data;
export const runAgent = async (agentId: string, payload: any) =>
  (await api.post(`/api/agents/${agentId}/run`, payload)).data;
export const runOrchestration = async (payload: { ticker: string; goals?: string[] }) =>
  (await api.post('/api/orchestration/run', payload)).data;
export const fetchLatestOrchestration = async (ticker: string) =>
  (await api.get(`/api/orchestration/latest/${encodeURIComponent(ticker)}`)).data;
export const fetchOrchestrationRuns = async () => (await api.get('/api/orchestration/runs')).data;

export const runPrediction = async (payload: {
  ticker: string;
  forecast_type: string;
  horizon: string;
}) => (await api.post('/api/predictions/run', payload)).data;

export const retrainPredictions = async (ticker: string) =>
  (await api.post(`/api/predictions/retrain/${ticker}`)).data;

export const fetchPredictionHistory = async (ticker: string) =>
  (await api.get(`/api/predictions/${ticker}`)).data;

export const fetchScenarioTypes = async () => (await api.get('/api/scenarios/types')).data;
export const runMonteCarlo = async (payload: { ticker: string; quarters?: number; paths?: number; shock_revenue_pct?: number }) =>
  (await api.post('/api/scenarios/monte-carlo', payload)).data;
export const runScenario = async (payload: {
  ticker: string;
  scenario_type: string;
  parameters: Record<string, any>;
}) => (await api.post('/api/scenarios/run', payload)).data;

export const fetchScenarioHistory = async (ticker: string) =>
  (await api.get(`/api/scenarios/${ticker}`)).data;

export const fetchScenarioDetail = async (runId: string) =>
  (await api.get(`/api/scenarios/run/${runId}`)).data;

export const generateRecommendations = async (payload: {
  ticker: string;
  focus_areas?: string[];
}) => (await api.post('/api/recommendations/generate', payload)).data;

export const fetchRecommendations = async (ticker: string) =>
  (await api.get(`/api/recommendations/${ticker}`)).data;

export const explainPrediction = async (payload: {
  ticker: string;
  forecast_type: string;
  horizon: string;
}) => (await api.post('/api/explainability/prediction', payload)).data;

export const explainRecommendation = async (payload: {
  ticker: string;
  forecast_type?: string;
  horizon?: string;
}) => (await api.post('/api/explainability/recommendation', payload)).data;

export const explainMlForecast = async (ticker: string) =>
  (await api.get(`/api/explainability/ml-forecast/${ticker}`)).data;
export const getMlForecast = async (ticker: string) =>
  (await api.get(`/api/predictions/ml-forecast/${ticker}`)).data;

export const runImpactAssessment = async (
  ticker: string,
  include_sample: boolean = false,
  refresh_live: boolean = true
) => (await api.post('/api/impact-assessment/run', { ticker, include_sample, refresh_live })).data;
export const fetchImpactHistory = async (ticker?: string) =>
  (await api.get(ticker ? `/api/impact-assessment/history?ticker=${ticker}` : '/api/impact-assessment/history')).data;

export const chatAsk = async (message: string, ticker?: string, language?: string) =>
  (await api.post('/api/chat', { message, ticker, language })).data;
export const fetchChatLanguages = async () => (await api.get('/api/chat/languages')).data;

export const fetchCrewAiStatus = async () => (await api.get('/api/crewai/status')).data;

export const fetchTraceability = async (ticker: string) =>
  (await api.get(`/api/explainability/traceability/${ticker}`)).data;
export const fetchSentiment = async (ticker: string) =>
  (await api.get(`/api/market-intelligence/sentiment/${ticker}`)).data;
export const explainPhase2 = async (model: string, ticker: string) =>
  (await api.get(`/api/explainability/phase2/${model}/${ticker}`)).data;
export const fetchWatchlist = async () => (await api.get('/api/watchlist')).data;
export const addWatchlist = async (ticker: string, note?: string) =>
  (await api.post('/api/watchlist', { ticker, note })).data;
export const removeWatchlist = async (ticker: string) =>
  (await api.delete(`/api/watchlist/${ticker}`)).data;
export const fetchPortfolio = async () => (await api.get('/api/portfolio')).data;
export const addHolding = async (ticker: string, weight_pct: number) =>
  (await api.post('/api/portfolio/holdings', { ticker, weight_pct })).data;
export const removeHolding = async (ticker: string) =>
  (await api.delete(`/api/portfolio/holdings/${ticker}`)).data;
export const compareCompanies = async (tickers: string) =>
  (await api.get(`/api/compare?tickers=${encodeURIComponent(tickers)}`)).data;
export const fetchReport = async (ticker: string) =>
  (await api.get(`/api/reports/${ticker}`)).data;

export const runEvidenceAgents = async (ticker: string, query?: string) =>
  (await api.post(`/api/agents/evidence-weighted/${ticker}`, { query })).data;
export const fetchAgentTelemetry = async () =>
  (await api.get('/api/agents/telemetry')).data;
export const fetchDataIntegrationStatus = async () =>
  (await api.get('/api/data-integration/status')).data;
export const exportMultiAgentReportJsonUrl = (runId: string) =>
  `/api/reports/multi-agent/${encodeURIComponent(runId)}/json`;
export const exportMultiAgentReportPdfUrl = (runId: string) =>
  `/api/reports/multi-agent/${encodeURIComponent(runId)}/pdf`;
