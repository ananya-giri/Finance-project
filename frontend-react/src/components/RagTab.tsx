import React, { useState, useEffect, useCallback } from 'react';
import { fetchRagStatus, ragSearch, ragRecommend, ragIndexAll } from '../services/api';
import { BrainCircuit, Search, Sparkles, RefreshCw, BookmarkCheck, FileText, AlertCircle } from 'lucide-react';

interface RagTabProps {
  selectedTicker: string;
}

export const RagTab: React.FC<RagTabProps> = ({ selectedTicker }) => {
  const [query, setQuery] = useState('What are the key drivers of operating margin expansion and supply risks?');
  const [status, setStatus] = useState<any>(null);
  const [searching, setSearching] = useState(false);
  const [results, setResults] = useState<any[]>([]);
  const [answer, setAnswer] = useState<string | null>(null);
  const [insufficientReason, setInsufficientReason] = useState<string | null>(null);
  const [indexing, setIndexing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    fetchRagStatus()
      .then((res) => { if (active) setStatus(res); })
      .catch(() => { if (active) setStatus(null); });
    return () => { active = false; };
  }, []);

  const refreshStatus = useCallback(async () => {
    try {
      const res = await fetchRagStatus();
      setStatus(res);
    } catch {
      setStatus(null);
    }
  }, []);

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!query.trim()) return;
    setSearching(true);
    setAnswer(null);
    setInsufficientReason(null);
    setError(null);

    try {
      const [sRes, aRes] = await Promise.all([
        ragSearch(query, selectedTicker),
        ragRecommend(query, selectedTicker).catch(() => null),
      ]);
      setResults(
        (sRes?.evidence || []).map((ev: any) => ({
          file_name: ev.title || ev.file_name,
          similarity: ev.similarity_score,
          snippet: ev.text,
          verification: ev.metadata?.verification_status,
          content_hash: ev.metadata?.content_hash || ev.metadata?.sha256_hash || null,
        }))
      );
      if (aRes?.insufficient_evidence_reason) {
        setInsufficientReason(aRes.insufficient_evidence_reason);
      }
      setAnswer(
        aRes?.recommendation ||
          (sRes?.evidence?.length
            ? 'Evidence found below. Grounded recommendation unavailable for this query.'
            : `No indexed evidence for ${selectedTicker} on this query. Upload/ingest a filing and index it first (Documents tab), or run RAG repair.`)
      );
    } catch (err: any) {
      setError(err?.response?.data?.detail || err?.message || 'Semantic search request failed.');
    } finally {
      setSearching(false);
    }
  };

  const handleIndexAll = async () => {
    setIndexing(true);
    setError(null);
    try {
      await ragIndexAll();
      await refreshStatus();
    } catch (err: any) {
      setError(err?.response?.data?.detail || err?.message || 'Index rebuild failed.');
    } finally {
      setIndexing(false);
    }
  };

  return (
    <div className="space-y-8 p-8 max-w-6xl mx-auto">
      <div className="clay-card p-6 flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-violet-100 text-violet-700 flex items-center justify-center">
            <BrainCircuit className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-xl font-black text-slate-800">Knowledge Base & Semantic RAG</h2>
            <p className="text-xs text-slate-500">
              Hybrid BM25 + vector search over verified documents, with citation-grounded answers.
              {status && ` (${status.indexed_documents_count}/${status.eligible_documents_count} eligible docs · ${status.total_chunks_stored} chunks)`}
            </p>
          </div>
        </div>

        <button
          onClick={handleIndexAll}
          disabled={indexing}
          className="clay-btn clay-btn-secondary py-2 px-4 text-xs font-bold"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${indexing ? 'animate-spin' : ''}`} />
          Rebuild Search Index
        </button>
      </div>

      {error && (
        <div className="clay-card p-4 flex items-center gap-2 text-xs text-rose-700">
          <AlertCircle className="w-4 h-4 shrink-0" /> {error}
        </div>
      )}

      {/* Query Search Card */}
      <div className="clay-card p-6">
        <form onSubmit={handleSearch} className="space-y-4">
          <div>
            <label className="block text-xs font-bold text-slate-600 mb-2">
              Semantic Query for {selectedTicker} (Search over 10-K, 10-Q & Transcripts)
            </label>
            <div className="relative">
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Ask any financial or strategic question..."
                className="w-full clay-input pl-11 pr-36 py-3 text-sm font-medium"
                required
              />
              <Search className="w-5 h-5 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2" />
              <button
                type="submit"
                disabled={searching}
                className="absolute right-2 top-1/2 -translate-y-1/2 clay-btn clay-btn-primary py-1.5 px-4 text-xs font-bold"
              >
                {searching ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5" />}
                Retrieve & Synthesize
              </button>
            </div>
          </div>
        </form>
      </div>

      {/* Answer & Evidence Section */}
      {answer && (
        <div className="clay-card p-6 border-l-4 border-indigo-500 bg-gradient-to-br from-indigo-50/40 to-white">
          <div className="flex items-center gap-2 mb-3 text-indigo-700 font-bold text-sm">
            <Sparkles className="w-4 h-4" /> Grounded Synthesis
          </div>
          <p className="text-sm text-slate-700 leading-relaxed font-medium">{answer}</p>
          {insufficientReason && (
            <p className="text-xs text-amber-700 mt-2 font-semibold">{insufficientReason}</p>
          )}
        </div>
      )}

      {/* Retrieved Documents */}
      {results.length > 0 && (
        <div className="clay-card p-6">
          <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider mb-4 flex items-center gap-2">
            <BookmarkCheck className="w-4 h-4 text-emerald-600" />
            Retrieved Source Chunks & Traceability
          </h3>

          <div className="space-y-4">
            {results.map((r, idx) => (
              <div key={idx} className="clay-card-inset p-4 space-y-2">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2 font-bold text-xs text-slate-800">
                    <FileText className="w-4 h-4 text-indigo-500" />
                    <span>{r.file_name}</span>
                  </div>
                  <span className="clay-badge bg-emerald-100 text-emerald-800 text-[10px]">
                    Cosine Similarity: {r.similarity != null ? `${(Number(r.similarity) * 100).toFixed(1)}%` : 'N/A'}
                  </span>
                </div>
                <p className="text-xs text-slate-600 italic bg-white/50 p-2.5 rounded-xl border border-slate-200/60">
                  "{r.snippet}"
                </p>
                <div className="text-[10px] text-slate-400 font-mono flex items-center gap-1">
                  <span>SHA-256: {r.content_hash || 'Not recorded'}</span>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
