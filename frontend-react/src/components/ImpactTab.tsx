import React, { useState } from 'react';
import { Zap, RefreshCw, AlertCircle, Info, ExternalLink, Globe, ShieldCheck, Filter } from 'lucide-react';
import { runImpactAssessment } from '../services/api';

interface ImpactTabProps {
  selectedTicker: string;
}

const DIMENSIONS: Array<{ key: string; usdKey?: string; label: string; unit: string }> = [
  { key: 'revenue_impact_pct', usdKey: 'revenue_impact_usd', label: 'Revenue', unit: '%' },
  { key: 'ebitda_impact_pct', usdKey: 'ebitda_impact_usd', label: 'EBITDA', unit: '%' },
  { key: 'profitability_impact_pp', label: 'Profitability', unit: 'pp' },
  { key: 'cost_impact_pct', usdKey: 'cost_impact_usd', label: 'Costs', unit: '%' },
  { key: 'cash_flow_impact_pct', usdKey: 'cash_flow_impact_usd', label: 'Cash Flow', unit: '%' },
  { key: 'market_share_impact_pp', label: 'Market Share', unit: 'pp' },
];

const formatUsdSigned = (val: number | null | undefined): string | null => {
  if (val == null || Number.isNaN(Number(val))) return null;
  const num = Number(val);
  const sign = num >= 0 ? '+' : '-';
  const abs = Math.abs(num);
  if (abs >= 1e9) return `${sign}$${(abs / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${sign}$${(abs / 1e6).toFixed(1)}M`;
  return `${sign}$${abs.toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
};

export const ImpactTab: React.FC<ImpactTabProps> = ({ selectedTicker }) => {
  const [rawResult, setRawResult] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [errorState, setErrorState] = useState<{ ticker: string; message: string } | null>(null);
  const [includeSample, setIncludeSample] = useState(false);
  const [refreshLive, setRefreshLive] = useState(true);

  const handleRun = async () => {
    setLoading(true);
    setErrorState(null);
    try {
      const res = await runImpactAssessment(selectedTicker, includeSample, refreshLive);
      setRawResult(res);
    } catch (err: any) {
      setRawResult(null);
      setErrorState({
        ticker: selectedTicker,
        message: err?.response?.data?.detail || err?.message || 'Impact assessment failed',
      });
    } finally {
      setLoading(false);
    }
  };

  const result = rawResult?.ticker === selectedTicker ? rawResult : null;
  const error = errorState?.ticker === selectedTicker ? errorState.message : null;
  const agg = result?.aggregate_impact || {};
  const ci = result?.confidence_intervals || {};
  const absUsd = result?.absolute_estimates || {};
  const liveSources: any[] = result?.live_sources?.sources || [];
  const method = result?.methodology || {};
  const exp = result?.exposure_profile || {};

  return (
    <div className="space-y-8 p-8 max-w-6xl mx-auto">
      <div className="clay-card p-6 flex flex-col lg:flex-row items-start lg:items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-amber-100 text-amber-700 flex items-center justify-center">
            <Zap className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-xl font-black text-slate-800">Impact Assessment Engine</h2>
            <p className="text-xs text-slate-500">
              Queries Yahoo Finance RSS, GDELT DOC 2.0, and SEC EDGAR, filters unrelated noise, and quantifies impact on{' '}
              {selectedTicker} using FinBERT polarity, temporal decay, cluster damping, and tanh saturation.
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-4">
          <label className="flex items-center gap-2 text-xs font-bold text-slate-700">
            <input
              type="checkbox"
              checked={refreshLive}
              onChange={(e) => setRefreshLive(e.target.checked)}
            />
            Fetch live web APIs
          </label>
          <label className="flex items-center gap-2 text-xs font-bold text-slate-500">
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
            {loading ? 'Querying APIs & Assessing…' : `Assess ${selectedTicker}`}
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
          <div className="clay-card p-6 space-y-3">
            <p className="text-sm text-slate-700 font-semibold">{result.summary}</p>
            <div className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
              <span>
                Stance: <b>{result.stance}</b>
              </span>
              <span>·</span>
              <span>
                Events assessed: <b>{result.events_assessed}</b> / {result.events_considered ?? result.events_assessed}
              </span>
              {typeof result.events_filtered_unrelated === 'number' && (
                <>
                  <span>·</span>
                  <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 font-bold text-[11px]">
                    <Filter className="w-3 h-3" /> {result.events_filtered_unrelated} off-target events excluded
                  </span>
                </>
              )}
              <span>·</span>
              <span>
                Overall confidence: <b>{Number(result.overall_confidence ?? 0).toFixed(2)}</b>
              </span>
              {result.baseline_metrics_period && (
                <>
                  <span>·</span>
                  <span>
                    Baseline: <b>{result.baseline_metrics_period}</b>
                  </span>
                </>
              )}
            </div>

            {liveSources.length > 0 && (
              <div className="pt-2 border-t border-slate-100 flex flex-wrap gap-2">
                {liveSources.map((src: any, idx: number) => (
                  <span
                    key={idx}
                    className={`inline-flex items-center gap-1.5 text-[11px] font-bold px-2.5 py-1 rounded-lg border ${
                      src.status === 'ok'
                        ? 'bg-emerald-50 text-emerald-800 border-emerald-200'
                        : 'bg-slate-50 text-slate-600 border-slate-200'
                    }`}
                  >
                    <Globe className="w-3 h-3" />
                    {src.api}: {src.status} ({src.fetched ?? 0} fetched · {src.latency_ms ?? 0} ms)
                  </span>
                ))}
              </div>
            )}
          </div>

          <div className="grid grid-cols-2 md:grid-cols-3 gap-4">
            {DIMENSIONS.map((dim) => {
              const value = Number(agg[dim.key] ?? 0);
              const band = ci[dim.key];
              const usdFormatted = dim.usdKey ? formatUsdSigned(absUsd[dim.usdKey]) : null;
              const positive = dim.key === 'cost_impact_pct' ? value < 0 : value > 0;
              return (
                <div key={dim.key} className="clay-card p-5 space-y-1">
                  <p className="text-[11px] font-bold text-slate-400 uppercase tracking-wider">{dim.label}</p>
                  <p
                    className={`text-2xl font-black ${
                      value === 0 ? 'text-slate-600' : positive ? 'text-emerald-600' : 'text-rose-600'
                    }`}
                  >
                    {value >= 0 ? '+' : ''}
                    {value.toFixed(2)}
                    {dim.unit}
                  </p>
                  {usdFormatted && (
                    <p className="text-xs font-bold text-slate-700">{usdFormatted} baseline impact</p>
                  )}
                  {band && band.half_width > 0 && (
                    <p className="text-[11px] text-slate-500">
                      95% dispersion band: [{band.low >= 0 ? '+' : ''}{band.low}{dim.unit}, {band.high >= 0 ? '+' : ''}{band.high}{dim.unit}]
                    </p>
                  )}
                </div>
              );
            })}
          </div>

          <div className="clay-card p-6">
            <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider mb-4">
              Per-Event Verified Assessment ({result.event_assessments?.length ?? 0})
            </h3>
            {result.event_assessments?.length ? (
              <div className="space-y-4">
                {result.event_assessments.map((ev: any, idx: number) => (
                  <div key={ev.event_id ?? idx} className="border border-slate-200 rounded-2xl p-4 bg-white/50 space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-bold text-slate-800 text-sm">{ev.title}</span>
                        <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-indigo-100 text-indigo-700">
                          {ev.impact_category}
                        </span>
                        <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-amber-100 text-amber-700">
                          {ev.severity}
                        </span>
                        <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-slate-100 text-slate-600">
                          conf {Number(ev.confidence).toFixed(2)}
                        </span>
                      </div>
                      {ev.source_url && (
                        <a
                          href={ev.source_url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 text-[11px] font-bold text-indigo-600 hover:underline"
                        >
                          Verify source <ExternalLink className="w-3 h-3" />
                        </a>
                      )}
                    </div>
                    <p className="text-xs text-slate-500">{ev.relationship}</p>
                    <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-600 font-semibold">
                      <span>
                        Rev {ev.revenue_impact_pct >= 0 ? '+' : ''}{ev.revenue_impact_pct}% ·
                        EBITDA {ev.ebitda_impact_pct >= 0 ? '+' : ''}{ev.ebitda_impact_pct}% ·
                        Costs {ev.cost_impact_pct >= 0 ? '+' : ''}{ev.cost_impact_pct}% ·
                        CF {ev.cash_flow_impact_pct >= 0 ? '+' : ''}{ev.cash_flow_impact_pct}%
                      </span>
                      <span className="text-slate-300">|</span>
                      <span>
                        Source: <b>{ev.source}</b>
                        {ev.sentiment_method && ` (${ev.sentiment_method})`}
                        {ev.age_days != null && ` · ${ev.age_days}d old`}
                        {ev.cluster_weight != null && ` · cluster w=${Number(ev.cluster_weight).toFixed(2)}`}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-sm text-slate-500">
                No verified company or sector events matched {selectedTicker}. Try enabling <b>Fetch live web APIs</b> above to pull Yahoo Finance RSS, GDELT DOC 2.0, and SEC EDGAR disclosures.
              </p>
            )}
          </div>

          <div className="clay-card p-6 space-y-4">
            <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider flex items-center gap-2">
              <ShieldCheck className="w-4 h-4 text-indigo-600" /> Quantitative Model &amp; Thesis Methodology
            </h3>
            {method.aggregation_formula && (
              <div className="rounded-xl bg-slate-900 text-emerald-300 font-mono text-[11px] p-4 space-y-1 overflow-x-auto">
                <p>Aggregation: {method.aggregation_formula}</p>
                <p>Decay:       {method.temporal_decay_formula}</p>
                <p>Polarity:    {method.polarity_formula}</p>
                <p>
                  Exposure:    leverage={exp.leverage_factor ?? 1} · margin_buffer={exp.margin_buffer ?? 1} · cash_buffer={exp.cash_buffer ?? 1} · rate_stress={exp.rate_stress_component ?? 0}
                </p>
              </div>
            )}
            <div>
              <h4 className="text-xs font-bold text-slate-600 uppercase tracking-wider mb-2 flex items-center gap-1.5">
                <Info className="w-3.5 h-3.5" /> Model Assumptions &amp; Provenance Rules
              </h4>
              <ul className="list-disc pl-5 space-y-1 text-xs text-slate-500">
                {(result.assumptions || []).map((a: string, i: number) => (
                  <li key={i}>{a}</li>
                ))}
              </ul>
            </div>
          </div>
        </>
      )}
    </div>
  );
};
