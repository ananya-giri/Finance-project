import React, { useState } from 'react';
import { generateRecommendations } from '../services/api';
import {
  Lightbulb,
  Sparkles,
  RefreshCw,
  TrendingUp,
  DollarSign,
  Shield,
  Compass,
  Tag,
  Briefcase,
  Clock
} from 'lucide-react';

interface RecommendationsTabProps {
  selectedTicker: string;
}

export const RecommendationsTab: React.FC<RecommendationsTabProps> = ({ selectedTicker }) => {
  const [selectedCategory, setSelectedCategory] = useState<string>('all');
  const [loading, setLoading] = useState(false);
  const [report, setReport] = useState<any>(null);

  const categories = [
    { id: 'all', label: 'All Performance Pillars', icon: Lightbulb },
    { id: 'COST_OPTIMIZATION', label: 'Cost Optimization', icon: DollarSign },
    { id: 'INVESTMENT_PRIORITIZATION', label: 'Investment Prioritization', icon: TrendingUp },
    { id: 'RISK_MITIGATION', label: 'Risk Mitigation', icon: Shield },
    { id: 'MARKET_EXPANSION', label: 'Market Expansion', icon: Compass },
    { id: 'PRICING_STRATEGIES', label: 'Pricing Strategies', icon: Tag },
    { id: 'CAPITAL_ALLOCATION', label: 'Capital Allocation', icon: Briefcase },
  ];

  const [error, setError] = useState<string | null>(null);

  const handleGenerate = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await generateRecommendations({ ticker: selectedTicker });
      setReport(res);
    } catch (err: any) {
      setReport(null);
      setError(err?.response?.data?.detail || err?.message || 'Recommendations request failed.');
    } finally {
      setLoading(false);
    }
  };

  const activeRecs = report?.recommendations || [];
  const filteredRecs =
    selectedCategory === 'all'
      ? activeRecs
      : activeRecs.filter((r: any) => r.category === selectedCategory);

  return (
    <div className="space-y-8 p-8 max-w-6xl mx-auto">
      <div className="clay-card p-6 flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-purple-100 text-purple-700 flex items-center justify-center">
            <Lightbulb className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-xl font-black text-slate-800">Corporate Financial Performance Recommendations</h2>
            <p className="text-xs text-slate-500">
              Actionable ways {selectedTicker} can improve margins, cash conversion, capital efficiency,
              and risk resilience — grounded in stored metrics and RAG evidence (no buy/sell/hold stock calls).
            </p>
          </div>
        </div>

        <button
          onClick={handleGenerate}
          disabled={loading}
          className="clay-btn clay-btn-primary py-2.5 px-5 text-xs font-bold"
        >
          {loading ? (
            <>
              <RefreshCw className="w-4 h-4 animate-spin" /> Synthesizing Recommendations...
            </>
          ) : (
            <>
              <Sparkles className="w-4 h-4" /> Generate New Recommendations
            </>
          )}
        </button>
      </div>

      {/* 6 Category Filter Pills */}
      <div className="flex flex-wrap items-center gap-2">
        {categories.map((c) => {
          const Icon = c.icon;
          const isActive = selectedCategory === c.id;
          return (
            <button
              key={c.id}
              onClick={() => setSelectedCategory(c.id)}
              className={`flex items-center gap-1.5 px-3.5 py-2 rounded-2xl text-xs font-bold transition-all ${
                isActive
                  ? 'bg-purple-600 text-white shadow-md'
                  : 'clay-card-inset text-slate-600 hover:text-slate-900'
              }`}
            >
              <Icon className="w-3.5 h-3.5" />
              {c.label}
            </button>
          );
        })}
      </div>

      {error && (
        <div className="clay-card p-5 text-sm font-semibold text-rose-700">
          Could not generate recommendations: {error}
        </div>
      )}

      {!loading && !error && activeRecs.length === 0 && (
        <div className="clay-card p-8 text-center text-sm text-slate-500">
          No backend recommendations generated yet for {selectedTicker}. Use Generate New Recommendations to request evidence-based output.
        </div>
      )}

      {/* Recommendations Cards Grid */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
        {filteredRecs.map((rec: any, idx: number) => {
          const priority = rec.priority || rec.priority_level || 'MEDIUM';
          const impact = rec.expected_impact || rec.impact_estimate || 'Impact not quantified';
          const horizon = rec.timeframe || rec.timeline || 'Horizon not specified';
          return (
          <div key={rec.id || idx} className="clay-card p-6 flex flex-col justify-between border-t-4 border-purple-500">
            <div>
              <div className="flex items-center justify-between mb-3">
                <span className="text-[11px] font-bold text-purple-700 uppercase tracking-wider bg-purple-50 px-2.5 py-1 rounded-full border border-purple-200">
                  {rec.category_name || rec.category}
                </span>
                <span
                  className={`clay-badge ${
                    priority === 'HIGH' || priority === 'CRITICAL'
                      ? 'bg-rose-100 text-rose-800'
                      : priority === 'MEDIUM'
                      ? 'bg-amber-100 text-amber-800'
                      : 'bg-emerald-100 text-emerald-800'
                  }`}
                >
                  {priority} · Score {rec.priority_score}
                </span>
              </div>

              <h3 className="text-base font-black text-slate-800 mb-2">{rec.title}</h3>
              {rec.description && (
                <p className="text-xs text-slate-600 mb-3 leading-relaxed">{rec.description}</p>
              )}

              {Array.isArray(rec.action_steps) && rec.action_steps.length > 0 && (
                <ul className="text-xs text-slate-700 space-y-1 list-disc pl-4 mb-3">
                  {rec.action_steps.map((step: string, sIdx: number) => (
                    <li key={sIdx}>{step}</li>
                  ))}
                </ul>
              )}

              {/* Justification Box */}
              <div className="clay-card-inset p-3.5 mb-4 text-xs text-slate-700 bg-white/40">
                <p className="font-bold text-indigo-700 text-[11px] mb-1">Grounded Financial Justification:</p>
                <p className="italic text-[11px] leading-relaxed">{rec.justification}</p>
              </div>
            </div>

            <div className="pt-3 border-t border-slate-200/60 flex items-center justify-between gap-2 text-xs">
              <span className="font-bold text-emerald-600 flex items-center gap-1">
                <TrendingUp className="w-3.5 h-3.5 shrink-0" /> {impact}
              </span>
              <span className="text-slate-400 font-semibold flex items-center gap-1 shrink-0">
                <Clock className="w-3.5 h-3.5" /> {horizon}
              </span>
            </div>
          </div>
          );
        })}
      </div>
    </div>
  );
};
