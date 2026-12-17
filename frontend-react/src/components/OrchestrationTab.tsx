import React, { useEffect, useState } from 'react';
import { fetchLatestOrchestration, runOrchestration } from '../services/api';
import { Bot, Play, CheckCircle2, RefreshCw, AlertTriangle, Terminal, ArrowRight, Layers } from 'lucide-react';
import { RagAgenticPipelineView } from './RagAgenticPipelineView';

interface OrchestrationTabProps {
  selectedTicker: string;
}

const AGENT_LABELS: Record<string, string> = {
  financial_analysis: 'Financial Analysis',
  economic_intelligence: 'Economic Intelligence',
  geopolitical_risk: 'Geopolitical Risk',
  industry_intelligence: 'Industry Intelligence',
  forecasting: 'Forecasting',
  recommendation: 'Performance & Mitigation',
  explainability: 'Explainability',
};

/**
 * Phase 8: real orchestration results. The previous version displayed
 * simulated log lines with invented numbers and discarded the API
 * response; this shows the actual run: stance, adjusted conviction,
 * consensus disagreement, per-agent status/confidence/basis.
 */
export const OrchestrationTab: React.FC<OrchestrationTabProps> = ({ selectedTicker }) => {
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchLatestOrchestration(selectedTicker)
      .then((res) => {
        if (cancelled) return;
        setError(null);
        if (res?.status === 'FOUND' && res?.dossier?.context_handoffs?.length > 0) {
          setResult(res.dossier);
        } else {
          setResult(null);
        }
      })
      .catch(() => {
        if (!cancelled) setResult(null);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedTicker]);

  const handleRun = async () => {
    setRunning(true);
    setError(null);
    try {
      setResult(await runOrchestration({ ticker: selectedTicker }));
    } catch (err: any) {
      setError(err?.response?.data?.detail || 'Orchestration run failed.');
      setResult(null);
    } finally {
      setRunning(false);
    }
  };

  const findings = result?.agent_findings || {};
  const consensus = result?.consensus;

  return (
    <div className="space-y-8 p-8 max-w-6xl mx-auto">
      <div className="clay-card p-6 flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-orange-100 text-orange-700 flex items-center justify-center">
            <Bot className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-xl font-black text-slate-800">Multi-Agent RAG &amp; Performance Hub</h2>
            <p className="text-xs text-slate-500">
              RAG QA retrieval + seven specialist agents passing context step-by-step to score enterprise
              risks and recommend corporate financial performance improvements (no buy/sell/hold calls).
            </p>
          </div>
        </div>
        <button
          onClick={handleRun}
          disabled={running}
          className="clay-btn clay-btn-primary py-2.5 px-5 text-xs font-bold"
        >
          {running ? (
            <>
              <RefreshCw className="w-4 h-4 animate-spin" /> Running agents…
            </>
          ) : (
            <>
              <Play className="w-4 h-4" /> Run Agents on {selectedTicker}
            </>
          )}
        </button>
      </div>

      {error && (
        <div className="clay-card p-4 flex items-center gap-2 text-xs text-rose-700">
          <AlertTriangle className="w-4 h-4" /> {error}
        </div>
      )}

      {result ? (
        <>
          <div className="clay-card p-6">
            <div className="flex flex-wrap items-center gap-4 mb-3">
              <span className="text-2xl font-black text-slate-800">
                {(result.performance_posture || result.consensus_stance)?.replace(/_/g, ' ')}
              </span>
              <span className="clay-badge bg-indigo-100 text-indigo-800">
                evidence-adjusted health index {result.conviction_score?.toFixed(1)}%
              </span>
              <span className="clay-badge bg-slate-100 text-slate-700">{result.status}</span>
              <span className="text-xs text-slate-500">
                total {result.total_execution_ms}ms
                {result.phase1_parallel_ms != null
                  ? ` · parallel phase ${result.phase1_parallel_ms}ms`
                  : ''}
              </span>
            </div>
            <p className="text-xs text-slate-700">{result.executive_summary}</p>
            {consensus && (
              <p className="text-xs text-slate-600 mt-2">
                Consensus: weighted signal {consensus.weighted_mean_signal}, disagreement{' '}
                {consensus.disagreement}, mean agent confidence{' '}
                {(consensus.mean_agent_confidence * 100).toFixed(0)}%, base health index{' '}
                {(consensus.base_confidence * 100).toFixed(1)}% → adjusted{' '}
                {(consensus.adjusted_confidence * 100).toFixed(1)}%.
                {consensus.failed_agents?.length > 0
                  ? ` Failed: ${consensus.failed_agents.join(', ')}.`
                  : ' No agent failures.'}
              </p>
            )}
          </div>

          <RagAgenticPipelineView
            mode="orchestrator"
            runId={result.run_id}
            ticker={result.ticker}
            ragPipeline={result.rag_pipeline}
            contextHandoffs={result.context_handoffs || []}
            scoredRisks={result.scored_risks || findings?.recommendation?.data?.scored_risks || []}
            performanceRecommendations={
              result.performance_recommendations ||
              findings?.recommendation?.data?.performance_recommendations ||
              []
            }
            reportArtifacts={result.report_artifacts}
            abstained={Boolean(result.abstained)}
            abstentionReasons={findings?.recommendation?.data?.abstention_reasons || []}
          />

          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5">
            {Object.entries(findings).map(([key, finding]: [string, any]) => (
              <div key={key} className="clay-card p-4">
                <div className="flex items-center justify-between mb-2">
                  <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-indigo-100 text-indigo-700">
                    {AGENT_LABELS[key] || key}
                  </span>
                  {finding.status === 'COMPLETED' ? (
                    <CheckCircle2 className="w-4 h-4 text-emerald-500" />
                  ) : (
                    <AlertTriangle className="w-4 h-4 text-amber-500" />
                  )}
                </div>
                <p className="text-xs font-bold text-slate-800">
                  {finding.status} · confidence {(finding.confidence_score * 100).toFixed(0)}% ·{' '}
                  {finding.execution_time_ms}ms
                </p>
                {(finding.evidence_quality !== undefined || finding.data_completeness !== undefined) && (
                  <p className="text-[11px] text-slate-500 mt-0.5">
                    Quality {((finding.evidence_quality ?? 0) * 100).toFixed(0)}% · Completeness {((finding.data_completeness ?? 0) * 100).toFixed(0)}%
                    {finding.data_freshness ? ` · Freshness ${finding.data_freshness}` : ''}
                  </p>
                )}
                {finding.confidence_basis && (
                  <p className="text-[11px] text-slate-500 mt-1">{finding.confidence_basis}</p>
                )}
                <p className="text-[11px] text-slate-600 mt-2 leading-snug">
                  {finding.summary}
                </p>
              </div>
            ))}
          </div>

          <div className="clay-card p-6 bg-slate-900 text-slate-100 border border-slate-800">
            <div className="flex items-center gap-2 mb-4 border-b border-slate-800 pb-3">
              <Terminal className="w-4 h-4 text-indigo-400" />
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-300">
                Inter-Agent Messages
              </h3>
            </div>
            <div className="font-mono text-xs space-y-2 max-h-56 overflow-y-auto pr-2 text-slate-300">
              {(result.inter_agent_messages || []).map((msg: any, idx: number) => (
                <div key={idx} className="flex items-start gap-2">
                  <span className="text-indigo-400 shrink-0">›</span>
                  <span>
                    [{msg.from_agent || msg.sender || 'agent'} → {msg.to_agent || msg.recipient || 'orchestrator'}]{' '}
                    {msg.message || msg.content || ''}
                  </span>
                </div>
              ))}
              {(!result.inter_agent_messages || result.inter_agent_messages.length === 0) && (
                <p className="text-slate-500 italic">No inter-agent messages in this run.</p>
              )}
            </div>
          </div>
        </>
      ) : (
        !error && (
          <div className="clay-card p-6 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h3 className="text-sm font-black text-slate-800 flex items-center gap-2">
                  <Layers className="w-4 h-4 text-indigo-600" />
                  RAG + Agentic Context-Passing Pipeline Blueprint ({selectedTicker})
                </h3>
                <p className="text-xs text-slate-500 mt-0.5">
                  Click <b>Run Agents on {selectedTicker}</b> above to execute the live pipeline and inspect passed context payloads.
                </p>
              </div>
              <button
                onClick={handleRun}
                disabled={running}
                className="clay-btn clay-btn-primary py-2 px-4 text-xs font-bold"
              >
                <Play className="w-3.5 h-3.5" /> Run Now
              </button>
            </div>
            <div className="flex flex-wrap items-center gap-2 text-xs">
              {[
                'RAG QA Tool (ChromaDB + SQLite)',
                'Status & Financial Health',
                'Market, Macro & Geo Info',
                'Forecasting & Risk Scoring',
                'Performance & Mitigation Agent',
                'Explainability + JSON/PDF Report',
              ].map((stage, i, arr) => (
                <React.Fragment key={stage}>
                  <span className="px-3 py-1.5 rounded-xl bg-white border border-slate-200 font-bold text-slate-700 shadow-sm">
                    {stage}
                  </span>
                  {i < arr.length - 1 && <ArrowRight className="w-3.5 h-3.5 text-indigo-500" />}
                </React.Fragment>
              ))}
            </div>
          </div>
        )
      )}
    </div>
  );
};
