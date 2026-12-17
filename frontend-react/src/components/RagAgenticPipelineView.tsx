import React, { useState } from 'react';
import {
  ArrowDown,
  ArrowRight,
  Bot,
  BrainCircuit,
  Database,
  Download,
  FileJson,
  FileSpreadsheet,
  FileText,
  Layers,
  ShieldAlert,
  Sparkles,
  TrendingUp,
} from 'lucide-react';

export interface ContextHandoffItem {
  step: number;
  phase: string;
  from_agent: string;
  to_agent: string;
  context_artifact: string;
  summary: string;
  fields_passed?: string[];
  payload_preview?: Record<string, any>;
  rag_citations_count?: number;
  status?: string;
  timestamp?: string;
}

export interface ScoredRiskItem {
  risk_id: string;
  risk_name: string;
  category: string;
  score_0_100: number | null;
  severity: string;
  metric_basis: string;
  source_agent: string;
}

export interface PerformanceRecItem {
  id: string;
  priority_rank?: number;
  lever: string;
  title: string;
  priority: string;
  priority_score: number;
  risk_addressed: string;
  target_kpi: string;
  current_baseline: string;
  action_steps?: string[];
  expected_financial_impact: string;
  timeline: string;
  evidence_sources?: string[];
}

interface RagAgenticPipelineViewProps {
  mode: 'evidence' | 'orchestrator';
  runId: string;
  ticker: string;
  ragPipeline?: any;
  contextHandoffs?: ContextHandoffItem[];
  scoredRisks?: ScoredRiskItem[];
  performanceRecommendations?: PerformanceRecItem[];
  reportArtifacts?: { json_url?: string; pdf_url?: string };
  abstained?: boolean;
  abstentionReasons?: string[];
}

const handoffStatusStyle = (status?: string) => {
  const s = (status || '').toUpperCase();
  if (s === 'DELIVERED' || s === 'READY' || s === 'OK' || s === 'COMPLETED') {
    return 'bg-emerald-100 text-emerald-800 border-emerald-200';
  }
  if (s === 'ABSTAINED' || s === 'INCOMPLETE' || s === 'EMPTY') {
    return 'bg-amber-100 text-amber-800 border-amber-200';
  }
  return 'bg-slate-100 text-slate-700 border-slate-200';
};

const riskSeverityStyle = (severity: string) => {
  switch ((severity || '').toUpperCase()) {
    case 'CRITICAL':
      return { badge: 'bg-rose-100 text-rose-800', bar: 'bg-rose-500' };
    case 'HIGH':
      return { badge: 'bg-orange-100 text-orange-800', bar: 'bg-orange-500' };
    case 'MODERATE':
      return { badge: 'bg-amber-100 text-amber-800', bar: 'bg-amber-500' };
    case 'LOW':
      return { badge: 'bg-emerald-100 text-emerald-800', bar: 'bg-emerald-500' };
    default:
      return { badge: 'bg-slate-100 text-slate-600', bar: 'bg-slate-300' };
  }
};

export const RagAgenticPipelineView: React.FC<RagAgenticPipelineViewProps> = ({
  mode,
  runId,
  ticker,
  ragPipeline,
  contextHandoffs = [],
  scoredRisks = [],
  performanceRecommendations = [],
  reportArtifacts,
  abstained,
  abstentionReasons = [],
}) => {
  const [selectedStep, setSelectedStep] = useState<number>(1);

  const activeHandoff =
    contextHandoffs.find((h) => h.step === selectedStep) || contextHandoffs[0] || null;

  const jsonUrl = reportArtifacts?.json_url || `/api/reports/multi-agent/${runId}/json`;
  const pdfUrl = reportArtifacts?.pdf_url || `/api/reports/multi-agent/${runId}/pdf`;

  const citations: any[] = ragPipeline?.citations || [];

  return (
    <div className="space-y-6">
      {/* Architecture Diagram: Layer 1 (RAG) + Layer 2 (Agentic Context Handoffs) */}
      <section className="clay-card p-6 space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="text-lg font-black text-slate-800 flex items-center gap-2">
              <Layers className="w-5 h-5 text-indigo-600" />
              RAG + Agentic Context-Passing Architecture
            </h3>
            <p className="text-xs text-slate-500 mt-0.5">
              Live execution flow showing knowledge retrieval from ChromaDB/SQLite into specialist
              agents, intermediate context artifacts passed step-by-step, and JSON/PDF report output.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <a
              href={jsonUrl}
              target="_blank"
              rel="noreferrer"
              className="clay-btn clay-btn-secondary py-2 px-3.5 text-xs font-bold inline-flex items-center gap-1.5"
            >
              <FileJson className="w-3.5 h-3.5 text-indigo-600" /> Export JSON Report
            </a>
            <a
              href={pdfUrl}
              target="_blank"
              rel="noreferrer"
              className="clay-btn clay-btn-primary py-2 px-3.5 text-xs font-bold inline-flex items-center gap-1.5"
            >
              <Download className="w-3.5 h-3.5" /> Download PDF Report
            </a>
          </div>
        </div>

        {/* TIER 1: RAG LAYER */}
        <div className="rounded-2xl border-2 border-amber-300/80 bg-gradient-to-br from-amber-50/60 to-white p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-lg bg-amber-500 text-white text-xs font-black tracking-wide uppercase">
              <BrainCircuit className="w-3.5 h-3.5" /> RAG Layer — Knowledge &amp; Evidence Store
            </span>
            <span className="text-[11px] font-semibold text-slate-600">
              {ragPipeline?.persistence_type || 'Hybrid SQLite (BM25 + BGE-small) + ChromaDB'} · Status:{' '}
              <b className="text-amber-800">{ragPipeline?.status || 'READY'}</b>
            </span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-5 gap-2 items-center text-xs">
            <div className="rounded-xl bg-white border border-amber-200 p-3 shadow-sm">
              <div className="flex items-center gap-1.5 font-bold text-slate-800">
                <FileText className="w-4 h-4 text-amber-600 shrink-0" />
                <span>Filings + Status Reports</span>
              </div>
              <p className="text-[11px] text-slate-500 mt-1">
                10-K/Q, Transcripts &amp; PPTX Status Reports ({ragPipeline?.total_documents_count ?? 0} docs)
              </p>
            </div>

            <div className="flex items-center gap-2">
              <ArrowRight className="w-4 h-4 text-amber-500 hidden md:block shrink-0" />
              <div className="rounded-xl bg-white border border-amber-200 p-3 shadow-sm flex-1">
                <p className="font-bold text-slate-800">Extract &amp; Verify</p>
                <p className="text-[11px] text-slate-500 mt-1">
                  Ticker isolation &amp; quarantine guard
                </p>
              </div>
            </div>

            <div className="flex items-center gap-2">
              <ArrowRight className="w-4 h-4 text-amber-500 hidden md:block shrink-0" />
              <div className="rounded-xl bg-white border border-amber-200 p-3 shadow-sm flex-1">
                <p className="font-bold text-slate-800">Create Chunks</p>
                <p className="text-[11px] text-slate-500 mt-1">
                  Sentence-aware 700 chars / 120 overlap
                </p>
              </div>
            </div>

            <div className="flex items-center gap-2">
              <ArrowRight className="w-4 h-4 text-amber-500 hidden md:block shrink-0" />
              <div className="rounded-xl bg-white border border-amber-200 p-3 shadow-sm flex-1">
                <p className="font-bold text-slate-800">Create Embeddings</p>
                <p className="text-[11px] text-slate-500 mt-1 truncate">
                  {ragPipeline?.embedding_model || 'BAAI/bge-small-en-v1.5'}
                </p>
              </div>
            </div>

            <div className="flex items-center gap-2">
              <ArrowRight className="w-4 h-4 text-amber-500 hidden md:block shrink-0" />
              <div className="rounded-xl bg-white border border-amber-300 p-3 shadow-sm flex-1">
                <div className="flex items-center gap-1.5 font-bold text-slate-800">
                  <Database className="w-4 h-4 text-amber-600 shrink-0" />
                  <span>ChromaDB + SQLite</span>
                </div>
                <p className="text-[11px] text-slate-500 mt-1">
                  {ragPipeline?.total_chunks_stored ?? 0} chunks · Chroma{' '}
                  {ragPipeline?.chroma_db?.financial_documents_count ?? 'synced'}
                </p>
              </div>
            </div>
          </div>

          <div className="flex items-center justify-center pt-1">
            <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-amber-100 border border-amber-300 text-[11px] font-bold text-amber-900">
              <ArrowDown className="w-3.5 h-3.5 text-amber-700" />
              RAG QA Tool retrieves {ragPipeline?.retrieved_citations_count ?? citations.length} citation(s) for{' '}
              {ticker} and passes context into Agentic Layer
            </div>
          </div>
        </div>

        {/* TIER 2: AGENTIC CONTEXT-PASSING LAYER */}
        <div className="rounded-2xl border-2 border-indigo-200 bg-gradient-to-br from-indigo-50/40 to-white p-4 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-lg bg-indigo-600 text-white text-xs font-black tracking-wide uppercase">
              <Bot className="w-3.5 h-3.5" /> Agentic Layer — Live Inter-Agent Context Handoffs ({mode})
            </span>
            <span className="text-[11px] text-slate-500 font-semibold">
              Click any handoff card below to inspect the exact context payload passed between agents
            </span>
          </div>

          {contextHandoffs.length > 0 ? (
            <>
              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-3">
                {contextHandoffs.map((h) => {
                  const isSelected = activeHandoff?.step === h.step;
                  return (
                    <button
                      type="button"
                      key={h.step}
                      onClick={() => setSelectedStep(h.step)}
                      className={`text-left rounded-xl p-3 border transition-all ${
                        isSelected
                          ? 'bg-white border-indigo-500 ring-2 ring-indigo-200 shadow-md'
                          : 'bg-white/80 border-slate-200 hover:border-indigo-300'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2 mb-1.5">
                        <span className="text-[10px] font-black uppercase tracking-wider text-indigo-700">
                          Step {h.step} · {h.phase}
                        </span>
                        <span
                          className={`text-[10px] font-bold px-2 py-0.5 rounded-full border ${handoffStatusStyle(
                            h.status
                          )}`}
                        >
                          {h.status || 'DELIVERED'}
                        </span>
                      </div>
                      <p className="text-xs font-bold text-slate-800 leading-snug">
                        {h.from_agent}
                      </p>
                      <div className="flex items-center gap-1 text-[11px] font-bold text-indigo-600 my-1">
                        <ArrowRight className="w-3 h-3 shrink-0" />
                        <span className="truncate">{h.to_agent}</span>
                      </div>
                      <span className="inline-block text-[10px] font-mono bg-slate-100 text-slate-700 px-2 py-0.5 rounded">
                        ctx: {h.context_artifact}
                      </span>
                    </button>
                  );
                })}
              </div>

              {activeHandoff && (
                <div className="rounded-xl bg-slate-900 text-slate-100 p-4 border border-slate-800 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2">
                    <div className="text-xs font-bold flex items-center gap-2">
                      <Sparkles className="w-4 h-4 text-amber-400" />
                      <span>
                        Context Handoff #{activeHandoff.step}:{' '}
                        <span className="text-indigo-300">{activeHandoff.from_agent}</span> →{' '}
                        <span className="text-emerald-300">{activeHandoff.to_agent}</span>
                      </span>
                    </div>
                    <span className="text-[11px] font-mono text-slate-400">
                      Artifact: {activeHandoff.context_artifact}
                    </span>
                  </div>
                  <p className="text-xs text-slate-300">{activeHandoff.summary}</p>
                  {activeHandoff.fields_passed && activeHandoff.fields_passed.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      <span className="text-[11px] text-slate-400 mr-1">Fields passed:</span>
                      {activeHandoff.fields_passed.map((field) => (
                        <span
                          key={field}
                          className="text-[10px] font-mono px-2 py-0.5 rounded bg-indigo-950 text-indigo-200 border border-indigo-800"
                        >
                          {field}
                        </span>
                      ))}
                    </div>
                  )}
                  <pre className="text-[11px] font-mono bg-slate-950/90 text-emerald-300 p-3 rounded-lg overflow-x-auto max-h-40">
                    {JSON.stringify(activeHandoff.payload_preview || {}, null, 2)}
                  </pre>
                </div>
              )}
            </>
          ) : (
            <p className="text-xs text-slate-500">No context handoffs recorded for this run.</p>
          )}

          {citations.length > 0 && (
            <div className="rounded-xl bg-white border border-amber-200/80 p-3 space-y-2">
              <p className="text-[11px] font-bold uppercase tracking-wider text-amber-800">
                RAG QA Citations Passed to Downstream Agents ({citations.length})
              </p>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                {citations.slice(0, 4).map((c, idx) => (
                  <div key={idx} className="text-xs bg-amber-50/50 border border-amber-100 rounded-lg p-2.5">
                    <div className="flex items-center justify-between font-bold text-slate-800">
                      <span className="truncate">{c.title || c.document_title || 'Indexed Filing'}</span>
                      <span className="text-[10px] text-amber-800">
                        sim {Number(c.similarity ?? c.similarity_score ?? 0).toFixed(2)}
                      </span>
                    </div>
                    <p className="text-[11px] text-slate-600 mt-1 line-clamp-2">
                      {c.snippet || c.text || 'Verified passage'}
                    </p>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </section>

      {/* SCORED RISK MATRIX */}
      {scoredRisks.length > 0 && (
        <section className="clay-card p-6 space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <h3 className="text-base font-black text-slate-800 flex items-center gap-2">
                <ShieldAlert className="w-5 h-5 text-orange-600" />
                Scoring Agent — Quantitative Risk Matrix
              </h3>
              <p className="text-xs text-slate-500">
                Enterprise financial, balance-sheet, macro, and external risks scored 0–100 from observed indicators.
              </p>
            </div>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {scoredRisks.map((risk) => {
              const tone = riskSeverityStyle(risk.severity);
              const val = risk.score_0_100;
              return (
                <div key={risk.risk_id} className="clay-card-inset p-4 space-y-2 bg-white/60">
                  <div className="flex items-start justify-between gap-2">
                    <h4 className="text-xs font-black text-slate-800">{risk.risk_name}</h4>
                    <span className={`text-[10px] font-bold px-2 py-0.5 rounded-full shrink-0 ${tone.badge}`}>
                      {risk.severity}
                    </span>
                  </div>
                  <div className="flex items-center justify-between text-[11px] text-slate-600">
                    <span>{risk.category}</span>
                    <span className="font-bold">
                      {val != null ? `${val.toFixed(1)} / 100` : 'Unavailable'}
                    </span>
                  </div>
                  <div className="h-1.5 rounded-full bg-slate-200 overflow-hidden">
                    <div
                      className={`h-full rounded-full ${tone.bar}`}
                      style={{ width: `${val != null ? Math.max(4, Math.min(100, val)) : 0}%` }}
                    />
                  </div>
                  <p className="text-[11px] text-slate-500">{risk.metric_basis}</p>
                </div>
              );
            })}
          </div>
        </section>
      )}

      {/* PERFORMANCE IMPROVEMENT & RISK MITIGATION RECOMMENDATIONS */}
      <section className="clay-card p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-base font-black text-slate-800 flex items-center gap-2">
              <TrendingUp className="w-5 h-5 text-emerald-600" />
              Mitigation &amp; Performance Agent — How {ticker} Can Improve Financial Performance
            </h3>
            <p className="text-xs text-slate-500">
              Actionable operational, margin, balance-sheet, and risk-mitigation levers grounded in company
              metrics and RAG evidence (no stock buy/sell/hold recommendations).
            </p>
          </div>
          <span className="text-[11px] font-bold px-3 py-1 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200">
            Corporate Advisory Scope
          </span>
        </div>

        {abstained ? (
          <div className="rounded-2xl bg-amber-50 border border-amber-200 p-4 text-xs text-amber-900 space-y-1">
            <p className="font-bold">
              Performance recommendations abstained (INSUFFICIENT_EVIDENCE).
            </p>
            {abstentionReasons.length > 0 && (
              <ul className="list-disc pl-4 space-y-0.5">
                {abstentionReasons.map((r) => (
                  <li key={r}>{r}</li>
                ))}
              </ul>
            )}
          </div>
        ) : performanceRecommendations.length > 0 ? (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {performanceRecommendations.map((rec) => (
              <div
                key={rec.id}
                className="rounded-2xl border border-slate-200 bg-white p-4 space-y-2.5 shadow-sm"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[10px] font-bold uppercase tracking-wider px-2.5 py-0.5 rounded-full bg-indigo-50 text-indigo-700 border border-indigo-200">
                    #{rec.priority_rank || ''} {rec.lever}
                  </span>
                  <span
                    className={`text-[10px] font-bold px-2.5 py-0.5 rounded-full ${
                      rec.priority === 'CRITICAL'
                        ? 'bg-rose-100 text-rose-800'
                        : rec.priority === 'HIGH'
                        ? 'bg-amber-100 text-amber-800'
                        : 'bg-emerald-100 text-emerald-800'
                    }`}
                  >
                    {rec.priority} · {rec.priority_score}
                  </span>
                </div>
                <h4 className="text-sm font-black text-slate-800">{rec.title}</h4>
                <div className="text-[11px] text-slate-600 space-y-1">
                  <p>
                    <b>Baseline:</b> {rec.current_baseline}
                  </p>
                  <p>
                    <b>Target KPI:</b> {rec.target_kpi} · <b>Horizon:</b> {rec.timeline}
                  </p>
                </div>
                {rec.action_steps && rec.action_steps.length > 0 && (
                  <ul className="text-[11px] text-slate-700 space-y-1 list-disc pl-4 bg-slate-50 rounded-xl p-2.5">
                    {rec.action_steps.map((step, i) => (
                      <li key={i}>{step}</li>
                    ))}
                  </ul>
                )}
                <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-[11px] text-slate-500">
                  <span className="text-emerald-700 font-semibold">{rec.expected_financial_impact}</span>
                  {rec.evidence_sources && rec.evidence_sources.length > 0 && (
                    <span className="inline-flex items-center gap-1 text-[10px] text-indigo-600">
                      <FileSpreadsheet className="w-3 h-3" /> {rec.evidence_sources.join(' · ')}
                    </span>
                  )}
                </div>
              </div>
            ))}
          </div>
        ) : (
          <p className="text-xs text-slate-500">
            No performance improvement directives generated for this run.
          </p>
        )}
      </section>
    </div>
  );
};
