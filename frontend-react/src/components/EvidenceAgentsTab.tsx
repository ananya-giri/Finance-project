import React, { useState } from 'react';
import { AlertTriangle, ArrowRight, CheckCircle2, Clock, ExternalLink, Loader2, Play, ShieldCheck } from 'lucide-react';
import { runEvidenceAgents } from '../services/api';
import { RagAgenticPipelineView } from './RagAgenticPipelineView';

interface EvidenceAgent {
  agent: string;
  status: string;
  signal: number | null;
  evidence_quality: number;
  data_completeness: number;
  prediction_uncertainty: number | null;
  data_freshness: string | null;
  execution_time_ms?: number;
  source_references: Array<{ source?: string; source_url?: string; retrieved_at?: string }>;
  limitations: string[];
  error: string | null;
  results?: Record<string, any>;
}

interface EvidenceRun {
  run_id: string;
  ticker: string;
  status: string;
  execution_ms: number;
  agents: EvidenceAgent[];
  recommendation: EvidenceAgent;
  validation_errors: Record<string, string[]>;
  telemetry?: {
    total_execution_ms: number;
    parallel_stage_ms: number;
    success_rate: number;
    usable_rate: number;
    schema_validity?: { validity_rate: number; valid_count: number; total_count: number };
    evidence_quality?: { mean_all: number; mean_usable: number };
    data_completeness?: { mean_all: number };
    freshness?: { mean_score: number; stale_agents: string[] };
  };
  rag_pipeline?: any;
  context_handoffs?: any[];
  scored_risks?: any[];
  performance_recommendations?: any[];
  report_artifacts?: { json_url?: string; pdf_url?: string };
}

const label = (value: string) => value.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
const pct = (value: number | null | undefined) =>
  value === null || value === undefined ? 'Not quantified' : `${Math.round(value * 100)}%`;

const statusBadgeClass = (status: string) => {
  switch (status) {
    case 'ok':
      return 'bg-emerald-50 text-emerald-700';
    case 'incomplete':
      return 'bg-sky-50 text-sky-700';
    case 'failed':
      return 'bg-rose-50 text-rose-700';
    default:
      return 'bg-amber-50 text-amber-700';
  }
};

function MetricBar({ title, value }: { title: string; value: number }) {
  return (
    <div>
      <div className="flex justify-between text-[11px] font-semibold text-slate-500">
        <span>{title}</span><span>{pct(value)}</span>
      </div>
      <div className="h-1.5 rounded-full bg-slate-200 overflow-hidden">
        <div className="h-full rounded-full bg-indigo-500" style={{ width: `${Math.max(0, Math.min(100, value * 100))}%` }} />
      </div>
    </div>
  );
}

export const EvidenceAgentsTab: React.FC<{ selectedTicker: string }> = ({ selectedTicker }) => {
  const [prevTicker, setPrevTicker] = useState(selectedTicker);
  const [query, setQuery] = useState(`${selectedTicker} earnings risks outlook`);
  const [run, setRun] = useState<EvidenceRun | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (selectedTicker !== prevTicker) {
    setPrevTicker(selectedTicker);
    setQuery(`${selectedTicker} earnings risks outlook`);
    setRun(null);
    setError(null);
  }

  const execute = async () => {
    setLoading(true);
    setError(null);
    try {
      setRun(await runEvidenceAgents(selectedTicker, query));
    } catch (err: any) {
      setRun(null);
      setError(err?.response?.data?.detail || err?.message || 'Evidence agents unavailable');
    } finally {
      setLoading(false);
    }
  };

  const recResults = run?.recommendation?.results || {};
  const posture = recResults.performance_posture || recResults.stance;
  const abstained = posture === 'INSUFFICIENT_EVIDENCE';
  const eqComp = recResults.equal_weight_comparison;
  const disagreement = recResults.disagreement_metrics;
  const abstentionReasons: string[] = recResults.abstention_reasons || [];
  const telemetry = run?.telemetry;

  return (
    <div className="max-w-7xl mx-auto px-6 py-8 space-y-6">
      <section className="clay-card p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h2 className="text-2xl font-black text-slate-800 flex items-center gap-2">
              <ShieldCheck className="w-6 h-6 text-indigo-600" /> Evidence-Weighted RAG + Agentic Pipeline
            </h2>
            <p className="text-sm text-slate-500 mt-1 max-w-3xl">
              RAG retrieval + nine strict-contract agents pass context step-by-step to score enterprise
              risks and recommend how the company can improve financial performance (no buy/sell/hold stock
              calls). Abstains with INSUFFICIENT_EVIDENCE when inputs are missing, stale, or conflicting.
            </p>
          </div>
          <span className="text-xs font-bold px-3 py-1.5 rounded-full bg-indigo-50 text-indigo-700">{selectedTicker}</span>
        </div>
        <div className="flex flex-col md:flex-row gap-3 mt-5">
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            className="flex-1 rounded-xl border border-slate-200 bg-white px-4 py-3 text-sm outline-none focus:border-indigo-400"
            placeholder="Evidence query"
          />
          <button
            onClick={execute}
            disabled={loading}
            className="inline-flex items-center justify-center gap-2 rounded-xl bg-indigo-600 px-5 py-3 text-sm font-bold text-white disabled:opacity-60"
          >
            {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Play className="w-4 h-4" />}
            {loading ? 'Running RAG + Agents…' : 'Run RAG + Evidence Agents'}
          </button>
        </div>
        {!run && !error && !loading && (
          <div className="mt-4 rounded-2xl bg-slate-50 border border-slate-200 p-4 space-y-2.5">
            <p className="text-xs font-bold text-slate-700">
              Pipeline Preview (click &ldquo;Run RAG + Evidence Agents&rdquo; above to inspect live context handoffs):
            </p>
            <div className="flex flex-wrap items-center gap-2 text-[11px]">
              {[
                'RAG Store -> document_rag (RAG QA Tool)',
                'SEC -> financial_health',
                'FRED/Stooq + SEC -> ml_forecasting',
                'All + RAG -> scenario_risk (Scoring)',
                'ML -> explainability (SHAP)',
                'Mitigation & Performance Posture',
                'Reporting Agent (JSON & PDF)',
              ].map((stepLabel, idx, arr) => (
                <React.Fragment key={stepLabel}>
                  <span className="px-2.5 py-1 rounded-lg bg-white border border-slate-200 font-semibold text-slate-700">
                    {stepLabel}
                  </span>
                  {idx < arr.length - 1 && <ArrowRight className="w-3 h-3 text-indigo-500" />}
                </React.Fragment>
              ))}
            </div>
          </div>
        )}
        {error && (
          <div className="mt-4 rounded-xl bg-rose-50 border border-rose-200 p-4 text-sm text-rose-700 flex gap-2">
            <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" /> {error}
          </div>
        )}
      </section>

      {run && (
        <>
          <section className={`rounded-3xl border p-6 ${abstained ? 'bg-amber-50 border-amber-200' : 'bg-emerald-50 border-emerald-200'}`}>
            <div className="flex flex-wrap justify-between gap-4">
              <div className="space-y-2 max-w-3xl">
                <p className="text-xs font-bold uppercase tracking-wider text-slate-500">Corporate Financial Performance Posture</p>
                <h3 className="text-3xl font-black text-slate-800">{label(String(posture || 'Unavailable'))}</h3>
                <p className="text-sm text-slate-600">
                  {abstained
                    ? 'FinIntel is abstaining because directional evidence is insufficient, stale, or strongly conflicting.'
                    : recResults.posture_rationale ||
                      'Evidence-weighted corporate performance & risk-mitigation advisory (not stock buy/sell/hold advice).'}
                </p>
                {abstained && abstentionReasons.length > 0 && (
                  <ul className="text-xs text-amber-800 space-y-1 list-disc pl-4">
                    {abstentionReasons.map((reason) => <li key={reason}>{reason}</li>)}
                  </ul>
                )}
              </div>
              <div className="text-right text-xs text-slate-600 space-y-1">
                <p className="font-semibold">Run {run.run_id}</p>
                <p>Status {run.status} · {(run.execution_ms / 1000).toFixed(2)}s</p>
                <p>Schema validation {Object.keys(run.validation_errors || {}).length ? 'errors found' : 'passed'}</p>
                {telemetry && (
                  <>
                    <p>Success rate {pct(telemetry.success_rate)} · Schema valid {pct(telemetry.schema_validity?.validity_rate)}</p>
                    <p>Mean quality {pct(telemetry.evidence_quality?.mean_all)} · Completeness {pct(telemetry.data_completeness?.mean_all)}</p>
                  </>
                )}
              </div>
            </div>

            {(eqComp || disagreement) && (
              <div className="mt-4 pt-4 border-t border-slate-200/70 grid md:grid-cols-3 gap-4 text-xs text-slate-700">
                <div>
                  <span className="text-slate-500 font-semibold">Evidence-Weighted Signal</span>
                  <p className="font-bold">{eqComp?.evidence_weighted_signal != null ? eqComp.evidence_weighted_signal.toFixed(3) : 'Abstained'}</p>
                </div>
                <div>
                  <span className="text-slate-500 font-semibold">Equal-Weight Baseline</span>
                  <p className="font-bold">{eqComp?.equal_weight_signal != null ? eqComp.equal_weight_signal.toFixed(3) : 'N/A'}</p>
                </div>
                <div>
                  <span className="text-slate-500 font-semibold">Disagreement ({disagreement?.severity || 'none'})</span>
                  <p className="font-bold">
                    score {disagreement?.disagreement_score != null ? disagreement.disagreement_score.toFixed(2) : '0.00'} ·
                    std {disagreement?.weighted_std != null ? disagreement.weighted_std.toFixed(2) : '0.00'}
                  </p>
                </div>
              </div>
            )}
          </section>

          <RagAgenticPipelineView
            mode="evidence"
            runId={run.run_id}
            ticker={run.ticker}
            ragPipeline={run.rag_pipeline}
            contextHandoffs={run.context_handoffs || []}
            scoredRisks={run.scored_risks || recResults.scored_risks || []}
            performanceRecommendations={
              run.performance_recommendations || recResults.performance_recommendations || []
            }
            reportArtifacts={run.report_artifacts}
            abstained={abstained}
            abstentionReasons={abstentionReasons}
          />

          <section className="grid md:grid-cols-2 xl:grid-cols-3 gap-4">
            {run.agents.map((agent) => {
              const fDetails = agent.results?.freshness_details;
              return (
                <article key={agent.agent} className="clay-card p-5 space-y-4">
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <h3 className="font-black text-slate-800">{label(agent.agent)}</h3>
                      {agent.execution_time_ms !== undefined && (
                        <span className="inline-flex items-center gap-1 text-[10px] text-slate-400">
                          <Clock className="w-3 h-3" /> {agent.execution_time_ms}ms
                        </span>
                      )}
                    </div>
                    <span className={`text-[11px] font-bold px-2 py-1 rounded-full ${statusBadgeClass(agent.status)}`}>
                      {label(agent.status)}
                    </span>
                  </div>
                  <div className="grid grid-cols-2 gap-3 text-xs">
                    <div><span className="text-slate-400 font-semibold">Signal</span><p className="font-bold text-slate-700">{agent.signal === null ? 'Not directional' : agent.signal.toFixed(2)}</p></div>
                    <div><span className="text-slate-400 font-semibold">Uncertainty</span><p className="font-bold text-slate-700">{pct(agent.prediction_uncertainty)}</p></div>
                    <div className="col-span-2">
                      <span className="text-slate-400 font-semibold">Freshness</span>
                      <p className="font-bold text-slate-700">
                        {agent.data_freshness || 'Not available'}
                        {fDetails?.status ? ` (${label(fDetails.status)}${fDetails.age_days != null ? ` · ${Math.round(fDetails.age_days)}d` : ''})` : ''}
                      </p>
                    </div>
                  </div>
                  <MetricBar title="Evidence quality" value={agent.evidence_quality} />
                  <MetricBar title="Data completeness" value={agent.data_completeness} />
                  {agent.error && <p className="text-xs text-rose-600 break-words">{agent.error}</p>}
                  {!!agent.limitations?.length && (
                    <ul className="text-xs text-slate-500 space-y-1 list-disc pl-4">
                      {agent.limitations.map((item) => <li key={item}>{item}</li>)}
                    </ul>
                  )}
                  {!!agent.source_references?.length && (
                    <div className="space-y-1">
                      {agent.source_references.slice(0, 3).map((source, index) => (
                        source.source_url ? (
                          <a key={`${source.source_url}-${index}`} href={source.source_url} target="_blank" rel="noreferrer"
                             className="flex items-center gap-1 text-xs font-semibold text-indigo-600 hover:underline">
                            {source.source || 'Source'} <ExternalLink className="w-3 h-3" />
                          </a>
                        ) : <p key={index} className="text-xs text-slate-500">{source.source}</p>
                      ))}
                    </div>
                  )}
                  {agent.status === 'ok' && <p className="text-[11px] text-emerald-600 flex items-center gap-1"><CheckCircle2 className="w-3 h-3" /> Evidence returned by backend</p>}
                </article>
              );
            })}
          </section>
        </>
      )}
    </div>
  );
};
