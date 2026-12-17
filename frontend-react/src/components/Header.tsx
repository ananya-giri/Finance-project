import React, { useState } from 'react';
import type { TabId } from '../types';
import { Search, Sparkles } from 'lucide-react';

interface HeaderProps {
  currentTab: TabId;
  selectedTicker: string;
  onTickerChange: (ticker: string) => void;
  availableTickers: string[];
  onQuickIngest: () => void;
}

export const Header: React.FC<HeaderProps> = ({
  currentTab,
  selectedTicker,
  onTickerChange,
  availableTickers,
  onQuickIngest,
}) => {
  const [searchTerm, setSearchTerm] = useState('');
  const titles: Record<TabId, { title: string; subtitle: string }> = {
    dashboard: { title: 'Executive Dashboard', subtitle: 'Real-time financial indicators and agent orchestration summary' },
    ingest: { title: 'Historical Ingestion', subtitle: 'Ingest 5-year OHLCV and volume market data via Yahoo Finance' },
    documents: { title: 'Document Upload & Parsing', subtitle: 'Multi-modal document store with SHA-256 integrity and chunking' },
    metrics: { title: 'Financial Metrics', subtitle: 'Quarterly and annual financial statement metrics and trends' },
    scheduler: { title: 'Automated Monitoring', subtitle: 'Scheduled ingestion, indicator sync and monitoring' },
    'market-intelligence': { title: 'Market Intelligence', subtitle: 'Macro-economic indicators, geopolitical sentiment, and risk heatmaps' },
    rag: { title: 'Knowledge Base & RAG', subtitle: 'Hybrid keyword + vector retrieval with cited evidence' },
    'evidence-agents': { title: 'Evidence-Weighted Agents', subtitle: 'Provenance, freshness, uncertainty, disagreement and abstention' },
    orchestration: { title: 'Legacy Multi-Agent Hub', subtitle: 'Seven specialist agents, parallel analysis, consensus and disagreement' },
    predictions: { title: 'Predictive Analytics', subtitle: 'Multi-horizon forecasts: Prophet, ARIMA, XGBoost & Linear Regression' },
    scenarios: { title: 'Scenario Analysis', subtitle: 'Macro shock simulation (Tariffs, Currency, Rates, Supply Chain, Downturn)' },
    recommendations: { title: 'Strategic Recommendations', subtitle: 'Ranked strategic guidance across six pillars, with evidence and justification' },
    explainability: { title: 'Explainable AI & SHAP', subtitle: 'SHAP feature attribution, key driver ranking, and source document traceability' },
    impact: { title: 'Impact Assessment', subtitle: 'Quantified external-event impact on revenue, EBITDA, costs, cash flow and market share' },
    chat: { title: 'Multilingual Chat', subtitle: 'Ask in your language; grounded answers in the same language, with voice' },
    portfolio: { title: 'Portfolio, Watchlist & Reports', subtitle: 'Weighted signals, concentration, comparison and automated reports' },
  };

  const current = titles[currentTab] || { title: 'FinIntel', subtitle: 'Financial Intelligence' };

  return (
    <header className="px-8 py-5 border-b border-white/60 bg-[#eef2f7]/80 backdrop-blur-md sticky top-0 z-20 flex items-center justify-between">
      <div>
        <h1 className="text-2xl font-black text-slate-800 tracking-tight">{current.title}</h1>
        <p className="text-xs font-medium text-slate-500 mt-0.5">{current.subtitle}</p>
      </div>

      <div className="flex items-center gap-4">
        {/* Ticker Selector */}
        <div className="flex items-center gap-2">
          <span className="text-xs font-bold text-slate-500 uppercase">Active Ticker:</span>
          <select
            value={selectedTicker}
            onChange={(e) => onTickerChange(e.target.value)}
            className="clay-input py-1.5 px-3 font-bold text-indigo-700 text-sm cursor-pointer"
          >
            {availableTickers.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </div>

        {/* Global Ticker Quick-Jump */}
        <form
          className="relative"
          onSubmit={(e) => {
            e.preventDefault();
            const q = searchTerm.trim().toUpperCase();
            if (!q) return;
            const match = availableTickers.find((t) => t.toUpperCase() === q)
              || availableTickers.find((t) => t.toUpperCase().includes(q));
            if (match) {
              onTickerChange(match);
              setSearchTerm('');
            }
          }}
        >
          <Search className="w-4 h-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            placeholder="Jump to ticker (e.g. AAPL)..."
            className="clay-input pl-9 pr-4 py-1.5 text-xs w-48 focus:w-60 transition-all"
          />
        </form>

        {/* Quick Ingest Button */}
        <button
          onClick={onQuickIngest}
          className="clay-btn clay-btn-primary py-2 px-4 text-xs font-bold"
        >
          <Sparkles className="w-3.5 h-3.5" />
          Quick Ingest
        </button>
      </div>
    </header>
  );
};
