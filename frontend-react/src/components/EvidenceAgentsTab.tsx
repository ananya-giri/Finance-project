import React, { useState } from 'react';
import { AlertTriangle, CheckCircle2, ExternalLink, Loader2, Play, ShieldCheck } from 'lucide-react';
import { runEvidenceAgents } from '../services/api';

interface EvidenceAgent {
  agent: string;
  status: string;
  signal: number | null;
  evidence_quality: number;
  data_completeness: number;
  prediction_uncertainty: number | null;
  data_freshness: string | null;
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
}

const label = (value: string) => value.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
const pct = (value: number | null) => value === null ? 'Not quantified' : `${Math.round(value * 100)}%`;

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
  const [query, setQuery] = useState(`${selectedTicker} earnings risks outlook`);
  const [run, setRun] = useState<EvidenceRun | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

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

  const stance = run?.recommendation?.results?.stance;
  const abstained = stance === 'INSUFFICIENT_EVIDENCE';

  return (
    <div className="max-w-7xl mx-auto px-6 py-8 space-y-6">
      <section className="clay-card p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h2 className="text-2xl font-black text-slate-800 flex items-center gap-2">
              <ShieldCheck className="w-6 h-6 text-indigo-600" /> Evidence-Weighted Agents
            </h2>
            <p className="text-sm text-slate-500 mt-1 max-w-3xl">
              Nine agents report signal, evidence quality, completeness, uncertainty, freshness,
              provenance and limitations separately. The recommendation abstains when evidence is insufficient.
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
            {loading ? 'Running agents…' : 'Run evidence check'}
          </button>
        </div>
        {!run && !error && !loading && (
          <p className="text-sm text-slate-500 mt-4">No run yet. Nothing is shown until the backend returns real evidence.</p>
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
              <div>
                <p className="text-xs font-bold uppercase tracking-wider text-slate-500">Recommendation consensus</p>
                <h3 className="text-3xl font-black text-slate-800 mt-1">{label(String(stance || 'Unavailable'))}</h3>
                <p className="text-sm text-slate-600 mt-2">
                  {abstained
                    ? 'FinIntel is abstaining because directional evidence is insufficient. This is a valid result, not a hidden BUY/HOLD.'
                    : 'Evidence-weighted signal only. This is decision support, not investment advice.'}
                </p>
              </div>
              <div className="text-right text-xs text-slate-500">
                <p>Run {run.run_id}</p>
                <p>Status {run.status} · {(run.execution_ms / 1000).toFixed(1)}s</p>
                <p>Schema validation {Object.keys(run.validation_errors || {}).length ? 'errors found' : 'passed'}</p>
              </div>
            </div>
          </section>

          <section className="grid md:grid-cols-2 xl:grid-cols-3 gap-4">
            {run.agents.map((agent) => (
              <article key={agent.agent} className="clay-card p-5 space-y-4">
                <div className="flex items-start justify-between gap-3">
                  <h3 className="font-black text-slate-800">{label(agent.agent)}</h3>
                  <span className={`text-[11px] font-bold px-2 py-1 rounded-full ${agent.status === 'ok' ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-700'}`}>
                    {label(agent.status)}
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-3 text-xs">
                  <div><span className="text-slate-400 font-semibold">Signal</span><p className="font-bold text-slate-700">{agent.signal === null ? 'Not directional' : agent.signal.toFixed(2)}</p></div>
                  <div><span className="text-slate-400 font-semibold">Uncertainty</span><p className="font-bold text-slate-700">{pct(agent.prediction_uncertainty)}</p></div>
                  <div className="col-span-2"><span className="text-slate-400 font-semibold">Freshness</span><p className="font-bold text-slate-700">{agent.data_freshness || 'Not available'}</p></div>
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
            ))}
          </section>
        </>
      )}
    </div>
  );
};
