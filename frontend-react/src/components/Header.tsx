import React, { useState } from 'react';
import type { TabId } from '../types';
import { LogOut, Menu, Search, Sparkles, UserCheck } from 'lucide-react';

interface HeaderProps {
  currentTab: TabId;
  selectedTicker: string;
  onTickerChange: (ticker: string) => void;
  availableTickers: string[];
  onQuickIngest: () => void;
  onOpenMobileNav?: () => void;
  authUser?: { username: string; role: string } | null;
  onLogout?: () => void;
}

export const Header: React.FC<HeaderProps> = ({
  currentTab,
  selectedTicker,
  onTickerChange,
  availableTickers,
  onQuickIngest,
  onOpenMobileNav,
  authUser,
  onLogout,
}) => {
  const [searchTerm, setSearchTerm] = useState('');
  const [jumpNotice, setJumpNotice] = useState<string | null>(null);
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
    <header className="px-4 md:px-8 py-4 md:py-5 border-b border-white/60 bg-[#eef2f7]/80 backdrop-blur-md sticky top-0 z-20 flex flex-wrap items-center justify-between gap-3">
      <div className="flex items-center gap-3">
        {onOpenMobileNav && (
          <button
            type="button"
            onClick={onOpenMobileNav}
            className="md:hidden p-2 rounded-xl bg-white/80 border border-slate-200 text-slate-700"
            aria-label="Open navigation menu"
          >
            <Menu className="w-5 h-5" />
          </button>
        )}
        <div>
          <h1 className="text-xl md:text-2xl font-black text-slate-800 tracking-tight">{current.title}</h1>
          <p className="text-xs font-medium text-slate-500 mt-0.5">{current.subtitle}</p>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-3 md:gap-4">
        {/* Ticker Selector */}
        <div className="flex items-center gap-2">
          <span className="text-xs font-bold text-slate-500 uppercase hidden sm:inline">Active Ticker:</span>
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
              setJumpNotice(null);
            } else {
              setJumpNotice(`"${q}" not ingested yet`);
            }
          }}
        >
          <Search className="w-4 h-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={searchTerm}
            onChange={(e) => {
              setSearchTerm(e.target.value);
              if (jumpNotice) setJumpNotice(null);
            }}
            placeholder="Jump to ticker (e.g. AAPL)..."
            className="clay-input pl-9 pr-4 py-1.5 text-xs w-44 md:w-48 focus:w-56 transition-all"
          />
          {jumpNotice && (
            <span className="absolute left-0 top-full mt-1 text-[10px] font-bold text-amber-700 bg-amber-50 border border-amber-200 px-2 py-0.5 rounded-lg whitespace-nowrap">
              {jumpNotice}
            </span>
          )}
        </form>

        {/* Quick Ingest Button */}
        <button
          onClick={onQuickIngest}
          className="clay-btn clay-btn-primary py-2 px-4 text-xs font-bold"
        >
          <Sparkles className="w-3.5 h-3.5" />
          Quick Ingest
        </button>

        {authUser && (
          <div className="flex items-center gap-2 pl-2 border-l border-slate-300/70">
            <span className="clay-badge bg-indigo-50 text-indigo-700 border border-indigo-200 text-[11px] flex items-center gap-1">
              <UserCheck className="w-3 h-3" /> {authUser.username} ({authUser.role})
            </span>
            {onLogout && (
              <button
                type="button"
                onClick={onLogout}
                title="Sign out"
                className="clay-btn clay-btn-secondary py-1.5 px-2.5 text-xs font-bold text-rose-600"
              >
                <LogOut className="w-3.5 h-3.5" />
              </button>
            )}
          </div>
        )}
      </div>
    </header>
  );
};
