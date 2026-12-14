import React, { useState } from 'react';
import { Zap, RefreshCw, AlertCircle, Info } from 'lucide-react';
import { runImpactAssessment } from '../services/api';

interface ImpactTabProps {
  selectedTicker: string;
}

const DIMENSIONS: Array<{ key: string; label: string; unit: string }> = [
  { key: 'revenue_impact_pct', label: 'Revenue', unit: '%' },
  { key: 'ebitda_impact_pct', label: 'EBITDA', unit: '%' },
  { key: 'profitability_impact_pp', label: 'Profitability', unit: 'pp' },
  { key: 'cost_impact_pct', label: 'Costs', unit: '%' },
  { key: 'cash_flow_impact_pct', label: 'Cash Flow', unit: '%' },
  { key: 'market_share_impact_pp', label: 'Market Share', unit: 'pp' },
];

export const ImpactTab: React.FC<ImpactTabProps> = ({ selectedTicker }) => {
  const [result, setResult] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [includeSample, setIncludeSample] = useState(false);

  const handleRun = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await runImpactAssessment(selectedTicker, includeSample);
      setResult(res);
    } catch (err: any) {
      setResult(null);
      setError(err?.response?.data?.detail || err?.message || 'Impact assessment failed');
    } finally {
      setLoading(false);
    }
  };

  const agg = result?.aggregate_impact || {};

  return (
    <div className="space-y-8 p-8 max-w-6xl mx-auto">
      <div className="clay-card p-6 flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-amber-100 text-amber-700 flex items-center justify-center">
            <Zap className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-xl font-black text-slate-800">Impact Assessment Engine (FR-024–027)</h2>
            <p className="text-xs text-slate-500">
              Quantifies how stored external events affect {selectedTicker}: revenue, EBITDA,
              profitability, costs, cash flow and market share, with confidence per event.
              Sample seed events are excluded unless you opt in.
            </p>
          </div>
        </div>
        <div className="flex items-center gap-3">
          <label className="flex items-center gap-2 text-xs font-bold text-slate-600">
            <input
              type="checkbox"
              checked={includeSample}
              onChange={(e) => setIncludeSample(e.target.checked)}
            />
            Include sample events
          </label>
          <button
            onClick={handleRun}
            disabled={loading}
            className="clay-btn clay-btn-primary py-2 px-4 text-xs font-bold flex items-center gap-2"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
            {loading ? 'Assessing…' : `Assess ${selectedTicker}`}
          </button>
        </div>
      </div>

      {error && (
        <div className="clay-card p-4 flex items-center gap-3 text-rose-700 text-sm font-bold">
          <AlertCircle className="w-5 h-5" /> {error}
        </div>
      )}

      {result && (
        <>
          <div className="clay-card p-6">
            <p className="text-sm text-slate-700 font-semibold">{result.summary}</p>
            <p className="text-xs text-slate-500 mt-2">
              Stance: <b>{result.stance}</b> · Events assessed: <b>{result.events_assessed}</b> ·
              Overall confidence: <b>{Number(result.overall_confidence ?? 0).toFixed(2)}</b>
              {result.baseline_metrics_period && <> · Baseline period: <b>{result.baseline_metrics_period}</b></>}
            </p>
          </div>

          <div className="grid grid-cols-2 md:grid-cols-3 gap-4">
            {DIMENSIONS.map((dim) => {
              const value = Number(agg[dim.key] ?? 0);
              const positive = dim.key === 'cost_impact_pct' ? value < 0 : value > 0;
              return (
                <div key={dim.key} className="clay-card p-5">
                  <p className="text-[11px] font-bold text-slate-400 uppercase tracking-wider">{dim.label}</p>
                  <p className={`text-2xl font-black ${value === 0 ? 'text-slate-600' : positive ? 'text-emerald-600' : 'text-rose-600'}`}>
                    {value >= 0 ? '+' : ''}{value.toFixed(2)}{dim.unit}
                  </p>
                </div>
              );
            })}
          </div>

          <div className="clay-card p-6">
            <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider mb-4">Per-Event Assessment</h3>
            {result.event_assessments?.length ? (
              <div className="space-y-4">
                {result.event_assessments.map((ev: any) => (
                  <div key={ev.event_id} className="border border-slate-200 rounded-2xl p-4 bg-white/50">
                    <div className="flex flex-wrap items-center gap-2 mb-1">
                      <span className="font-bold text-slate-800 text-sm">{ev.title}</span>
                      <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-indigo-100 text-indigo-700">{ev.impact_category}</span>
                      <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-amber-100 text-amber-700">{ev.severity}</span>
                      <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-slate-100 text-slate-600">
                        confidence {Number(ev.confidence).toFixed(2)}
                      </span>
                    </div>
                    <p className="text-xs text-slate-500">{ev.relationship}</p>
                    <p className="text-xs text-slate-600 mt-2 font-semibold">
                      Revenue {ev.revenue_impact_pct >= 0 ? '+' : ''}{ev.revenue_impact_pct}% ·
                      EBITDA {ev.ebitda_impact_pct >= 0 ? '+' : ''}{ev.ebitda_impact_pct}% ·
                      Costs {ev.cost_impact_pct >= 0 ? '+' : ''}{ev.cost_impact_pct}% ·
                      Cash flow {ev.cash_flow_impact_pct >= 0 ? '+' : ''}{ev.cash_flow_impact_pct}%
                      {ev.source && <> · Source: {ev.source}</>}
                    </p>
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-sm text-slate-500">
                No eligible events stored yet. Sync live news in Market Intelligence first.
              </p>
            )}
          </div>

          <div className="clay-card p-6">
            <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider mb-3 flex items-center gap-2">
              <Info className="w-4 h-4" /> Assumptions
            </h3>
            <ul className="list-disc pl-5 space-y-1 text-xs text-slate-500">
              {(result.assumptions || []).map((a: string, i: number) => (
                <li key={i}>{a}</li>
              ))}
            </ul>
          </div>
        </>
      )}
    </div>
  );
};
