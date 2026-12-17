import React, { useEffect, useState } from 'react';
import type { Company, DocumentItem } from '../types';
import {
  fetchCrewAiStatus,
  fetchMetrics,
  fetchOrchestrationRuns,
  fetchRagStatus,
  fetchSentiment,
  getMlForecast,
} from '../services/api';
import {
  TrendingUp,
  FileText,
  Clock,
  Layers,
  Sparkles,
  ArrowUpRight,
  ShieldAlert,
  Bot,
} from 'lucide-react';
import {
  AreaChart,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
} from 'recharts';

interface DashboardTabProps {
  companies: Company[];
  documents: DocumentItem[];
  selectedTicker: string;
  schedulerActive: boolean;
  onNavigate: (tab: any) => void;
}

/**
 * Phase 8: live overview. Every number comes from the API; unavailable
 * values are stated as such. No sample chart data, no invented status.
 */
export const DashboardTab: React.FC<DashboardTabProps> = ({
  companies,
  documents,
  selectedTicker,
  schedulerActive,
  onNavigate,
}) => {
  const activeCompany = companies.find((c) => c.ticker === selectedTicker) || companies[0];
  const [trend, setTrend] = useState<any[]>([]);
  const [ragStatus, setRagStatus] = useState<any>(null);
  const [sentiment, setSentiment] = useState<any>(null);
  const [mlForecast, setMlForecast] = useState<any>(null);
  const [latestRun, setLatestRun] = useState<any>(null);
  const [crewAi, setCrewAi] = useState<any>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const [metrics, rag, sent, ml, runs, crew] = await Promise.allSettled([
          fetchMetrics(selectedTicker, 'annual'),
          fetchRagStatus(),
          fetchSentiment(selectedTicker),
          getMlForecast(selectedTicker),
          fetchOrchestrationRuns(),
          fetchCrewAiStatus(),
        ]);
        if (cancelled) return;
        if (metrics.status === 'fulfilled' && Array.isArray(metrics.value)) {
          setTrend(
            metrics.value
              .filter((m: any) => m.revenue)
              .map((m: any) => ({
                name: m.fiscal_period || String(m.period_end_date || '').slice(0, 4),
                revenue: m.revenue / 1e9,
                profit: m.net_profit != null ? m.net_profit / 1e9 : null,
              })),
          );
        }
        if (rag.status === 'fulfilled') setRagStatus(rag.value);
        if (sent.status === 'fulfilled') setSentiment(sent.value);
        if (ml.status === 'fulfilled') setMlForecast(ml.value);
        if (runs.status === 'fulfilled' && Array.isArray(runs.value)) {
          setLatestRun(runs.value.find((r: any) => r.ticker === selectedTicker) || runs.value[0] || null);
        }
        if (crew.status === 'fulfilled') setCrewAi(crew.value);
      } catch (err) {
        if (!cancelled) setLoadError('Could not load live status from the backend.');
      }
    };
    load();
    return () => {
      cancelled = true;
    };
  }, [selectedTicker]);

  const stats = [
    {
      label: 'Tracked Companies',
      value: companies.length.toString(),
      sub: companies.map((c) => c.ticker).join(', ') || 'none ingested',
      icon: Layers,
      color: 'from-blue-500 to-indigo-600',
    },
    {
      label: 'RAG Index',
      value: ragStatus ? `${ragStatus.total_chunks_stored ?? '—'} chunks` : 'loading…',
      sub: ragStatus
        ? `status ${ragStatus.status} · ${ragStatus.indexed_documents_count ?? 0} indexed doc(s)`
        : 'checking index',
      icon: FileText,
      color: 'from-violet-500 to-purple-600',
    },
    {
      label: 'Scheduler Engine',
      value: schedulerActive ? 'Running' : 'Off',
      sub: schedulerActive ? 'auto-monitoring on' : 'enable FININTEL_SCHEDULER_ENABLED',
      icon: Clock,
      color: 'from-emerald-500 to-teal-600',
    },
    {
      label: 'Latest Performance Posture',
      value: latestRun ? `${latestRun.consensus_stance?.replace(/_/g, ' ')}` : 'none yet',
      sub: latestRun
        ? `${latestRun.ticker} · health/quality ${((latestRun.confidence_score ?? 0) * 100).toFixed(1)}% · ${latestRun.status}`
        : 'run RAG + agents to populate',
      icon: Bot,
      color: 'from-amber-500 to-orange-600',
    },
  ];

  return (
    <div className="space-y-8 p-8">
      <div className="clay-card p-8 bg-gradient-to-br from-[#f8faff] to-[#eef3fb] border border-white">
        <div className="flex flex-col md:flex-row justify-between items-start md:items-center gap-6">
          <div>
            <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-indigo-50 border border-indigo-200 text-indigo-700 text-xs font-bold mb-3 shadow-sm">
              <Sparkles className="w-3.5 h-3.5" /> Enterprise Financial Intelligence Engine
            </div>
            <h2 className="text-3xl font-black text-slate-800 tracking-tight">
              {activeCompany?.name || activeCompany?.ticker || 'FinIntel'} Platform Overview
            </h2>
            <p className="text-slate-500 text-sm mt-1 max-w-2xl">
              Live status for {selectedTicker}: grounded multi-agent analysis, FinBERT news
              sentiment, hybrid RAG evidence and SHAP-explained forecasts. Unavailable values
              are stated, never invented.
            </p>
            {loadError && <p className="text-xs text-rose-600 mt-2">{loadError}</p>}
          </div>
          <div className="flex items-center gap-3">
            <button onClick={() => onNavigate('predictions')} className="clay-btn clay-btn-primary text-xs">
              Run ML Forecast
              <ArrowUpRight className="w-4 h-4" />
            </button>
            <button onClick={() => onNavigate('scenarios')} className="clay-btn clay-btn-secondary text-xs">
              Simulate Shock
            </button>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-6">
        {stats.map((s, idx) => {
          const Icon = s.icon;
          return (
            <div key={idx} className="clay-card p-6 flex items-center gap-4">
              <div className={`w-14 h-14 rounded-2xl bg-gradient-to-tr ${s.color} text-white flex items-center justify-center shrink-0 shadow-[4px_4px_10px_rgba(0,0,0,0.15)]`}>
                <Icon className="w-7 h-7" />
              </div>
              <div>
                <p className="text-xs font-bold text-slate-400 uppercase tracking-wider">{s.label}</p>
                <h3 className="text-2xl font-black text-slate-800 tracking-tight mt-0.5">{s.value}</h3>
                <p className="text-[11px] font-semibold text-indigo-600 mt-0.5">{s.sub}</p>
              </div>
            </div>
          );
        })}
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
        <div className="clay-card p-6">
          <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider mb-2">
            News Sentiment (FinBERT)
          </h3>
          {sentiment?.available ? (
            <p className="text-xs text-slate-700">
              Mean score {sentiment.mean_score_0_1?.toFixed(3)} over{' '}
              {sentiment.events} events ({sentiment.window_days} days):{' '}
              {sentiment.positive} positive, {sentiment.negative} negative,{' '}
              {sentiment.neutral} neutral.
            </p>
          ) : (
            <p className="text-xs text-slate-500">
              {sentiment?.reason || 'No recent scored news for this ticker.'}
            </p>
          )}
        </div>
        <div className="clay-card p-6">
          <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider mb-2">
            ML Profit Forecast
          </h3>
          {mlForecast?.suppressed ? (
            <p className="text-xs text-amber-700">
              Suppressed: live inputs are out of the training distribution. No number is
              shown rather than an unreliable one.
            </p>
          ) : mlForecast?.predicted_growth_pct != null ? (
            <p className="text-xs text-slate-700">
              Predicted next-quarter profit growth {mlForecast.predicted_net_income_growth_pct.toFixed(1)}%.
            </p>
          ) : (
            <p className="text-xs text-slate-500">
              {mlForecast?.reason || 'Forecast unavailable.'}
            </p>
          )}
        </div>
        <div className="clay-card p-6">
          <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider mb-2">
            CrewAI / Gemini
          </h3>
          <p className="text-xs text-slate-700">
            {crewAi
              ? crewAi.status === 'READY'
                ? 'Configured and ready.'
                : `Not configured (${(crewAi.missing_packages || []).join(', ') || 'API key missing'}). Deterministic agents remain fully functional.`
              : 'Checking configuration…'}
          </p>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
        <div className="clay-card p-6 lg:col-span-2">
          <div className="flex items-center justify-between mb-6">
            <div>
              <h3 className="text-lg font-bold text-slate-800">Annual Revenue & Profit</h3>
              <p className="text-xs text-slate-500">
                Stored annual statements for {selectedTicker} ($ billions, actuals only)
              </p>
            </div>
            <span className="clay-badge bg-emerald-100 text-emerald-800">
              <TrendingUp className="w-3 h-3 mr-1" /> {trend.length} periods
            </span>
          </div>
          {trend.length > 0 ? (
            <div className="h-72 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={trend} margin={{ top: 10, right: 20, left: -10, bottom: 0 }}>
                  <defs>
                    <linearGradient id="colorRev" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#6366f1" stopOpacity={0.4} />
                      <stop offset="95%" stopColor="#6366f1" stopOpacity={0.0} />
                    </linearGradient>
                    <linearGradient id="colorProfit" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#06b6d4" stopOpacity={0.3} />
                      <stop offset="95%" stopColor="#06b6d4" stopOpacity={0.0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="name" stroke="#94a3b8" fontSize={12} tickLine={false} />
                  <YAxis stroke="#94a3b8" fontSize={12} tickLine={false} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: '#ffffff',
                      borderRadius: '16px',
                      boxShadow: '0 10px 25px rgba(0,0,0,0.1)',
                      border: 'none',
                      fontWeight: 'bold',
                    }}
                  />
                  <Area type="monotone" dataKey="revenue" stroke="#6366f1" strokeWidth={3} fillOpacity={1} fill="url(#colorRev)" name="Revenue" />
                  <Area type="monotone" dataKey="profit" stroke="#06b6d4" strokeWidth={2.5} fillOpacity={1} fill="url(#colorProfit)" name="Net Profit" />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <p className="text-xs text-slate-500">
              No annual statements stored for {selectedTicker} yet. Ingest historical data to
              populate this chart.
            </p>
          )}
        </div>

        <div className="clay-card p-6 flex flex-col justify-between">
          <div>
            <h3 className="text-lg font-bold text-slate-800 mb-1">Decision Launchpad</h3>
            <p className="text-xs text-slate-500 mb-5">Access high-impact intelligence workflows</p>
            <div className="space-y-3">
              {[
                { tab: 'evidence-agents', title: 'RAG + Evidence Agents', desc: 'Context handoffs, risk scoring, performance levers & JSON/PDF export' },
                { tab: 'orchestration', title: 'Multi-Agent RAG Hub', desc: 'Specialist agents, RAG context passing, disagreement & attribution' },
                { tab: 'recommendations', title: 'Performance Improvement', desc: 'How the company can improve financial performance & mitigate risks' },
                { tab: 'scenarios', title: 'Shocks & Monte Carlo', desc: 'What-if scenarios with simulation percentiles' },
                { tab: 'explainability', title: 'SHAP Explainability', desc: 'Exact attribution and posture-shift counterfactuals' },
              ].map((item) => (
                <button
                  key={item.tab}
                  onClick={() => onNavigate(item.tab)}
                  className="w-full clay-card-inset p-3.5 flex items-center justify-between text-left hover:scale-[1.01] transition-transform"
                >
                  <div className="flex items-center gap-3">
                    <div className="w-9 h-9 rounded-xl bg-indigo-100 text-indigo-700 flex items-center justify-center font-bold text-xs">
                      {item.title.charAt(0)}
                    </div>
                    <div>
                      <h4 className="text-xs font-bold text-slate-800">{item.title}</h4>
                      <p className="text-[10px] text-slate-500">{item.desc}</p>
                    </div>
                  </div>
                  <ArrowUpRight className="w-4 h-4 text-slate-400" />
                </button>
              ))}
            </div>
          </div>
          <div className="pt-4 border-t border-slate-200/60 mt-4 flex items-center gap-2 text-xs text-amber-700 bg-amber-50/80 p-2.5 rounded-xl border border-amber-200/60">
            <ShieldAlert className="w-4 h-4 shrink-0 text-amber-600" />
            <span>
              {documents.length} document(s) stored; quarantined/sample documents are excluded
              from evidence.
            </span>
          </div>
        </div>
      </div>
    </div>
  );
};
