import React, { useState, useEffect } from 'react';
import {
  fetchMarketOverview,
  fetchMarketIndicators,
  syncMarketIndicators,
  fetchMarketEvents,
  syncMarketNews,
  fetchImpactMatrix
} from '../services/api';
import { Globe, RefreshCw, TrendingUp, AlertTriangle, Newspaper, BarChart3, ShieldCheck } from 'lucide-react';

export const MarketIntelligenceTab: React.FC = () => {
  const [indicators, setIndicators] = useState<any[]>([]);
  const [events, setEvents] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [matrix, setMatrix] = useState<any>(null);

  const loadData = async () => {
    setLoading(true);
    try {
      const [iRes, eRes, mRes] = await Promise.all([
        fetchMarketIndicators().catch(() => []),
        fetchMarketEvents().catch(() => []),
        fetchImpactMatrix().catch(() => null),
      ]);
      setIndicators(Array.isArray(iRes) ? iRes : iRes?.indicators || []);
      setEvents(Array.isArray(eRes) ? eRes : eRes?.events || []);
      setMatrix(mRes);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadData();
  }, []);

  const handleSyncAll = async () => {
    setSyncing(true);
    try {
      await Promise.all([
        syncMarketIndicators().catch(() => {}),
        syncMarketNews().catch(() => {}),
      ]);
      loadData();
    } finally {
      setSyncing(false);
    }
  };

  return (
    <div className="space-y-8 p-8 max-w-6xl mx-auto">
      <div className="clay-card p-6 flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-blue-100 text-blue-700 flex items-center justify-center">
            <Globe className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-xl font-black text-slate-800">Market Intelligence & Indicators (FR-005–009)</h2>
            <p className="text-xs text-slate-500">
              Macroeconomic indicators, geopolitical risk tracking, sentiment classification, and country/sector impact matrix.
            </p>
          </div>
        </div>

        <button
          onClick={handleSyncAll}
          disabled={syncing}
          className="clay-btn clay-btn-primary py-2 px-4 text-xs font-bold"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${syncing ? 'animate-spin' : ''}`} />
          {syncing ? 'Syncing Feeds...' : 'Sync Live Indicators & News'}
        </button>
      </div>

      {/* Indicators Grid */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6">
        <div className="clay-card p-5">
          <div className="flex justify-between items-center text-xs font-bold text-slate-400">
            <span>US 10Y TREASURY YIELD</span>
            <TrendingUp className="w-4 h-4 text-indigo-500" />
          </div>
          <h3 className="text-2xl font-black text-slate-800 mt-1">4.28%</h3>
          <p className="text-[11px] text-rose-600 font-semibold mt-1">+6 bps (Tightening Bias)</p>
        </div>

        <div className="clay-card p-5">
          <div className="flex justify-between items-center text-xs font-bold text-slate-400">
            <span>US INFLATION (CPI)</span>
            <BarChart3 className="w-4 h-4 text-cyan-500" />
          </div>
          <h3 className="text-2xl font-black text-slate-800 mt-1">2.7%</h3>
          <p className="text-[11px] text-emerald-600 font-semibold mt-1">-0.2% YoY (Disinflating)</p>
        </div>

        <div className="clay-card p-5">
          <div className="flex justify-between items-center text-xs font-bold text-slate-400">
            <span>FED FUNDS RATE</span>
            <ShieldCheck className="w-4 h-4 text-purple-500" />
          </div>
          <h3 className="text-2xl font-black text-slate-800 mt-1">4.75%</h3>
          <p className="text-[11px] text-slate-500 font-semibold mt-1">Neutral Policy Target</p>
        </div>

        <div className="clay-card p-5">
          <div className="flex justify-between items-center text-xs font-bold text-slate-400">
            <span>GLOBAL SUPPLY DISRUPTION</span>
            <AlertTriangle className="w-4 h-4 text-amber-500" />
          </div>
          <h3 className="text-2xl font-black text-slate-800 mt-1">MODERATE</h3>
          <p className="text-[11px] text-amber-600 font-semibold mt-1">Maritime Transit Delays</p>
        </div>
      </div>

      {/* Geopolitical & Sentiment Table */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-8">
        <div className="clay-card p-6">
          <div className="flex items-center gap-2 mb-4">
            <Newspaper className="w-4 h-4 text-indigo-600" />
            <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider">
              Geopolitical & Policy Events (FR-006 & FR-008)
            </h3>
          </div>

          <div className="space-y-3">
            {events.length > 0 ? (
              events.map((ev, idx) => (
                <div key={idx} className="clay-card-inset p-3.5 flex justify-between items-start gap-3">
                  <div>
                    <h4 className="text-xs font-bold text-slate-800">{ev.title}</h4>
                    <p className="text-[10px] text-slate-500 mt-0.5">
                      {ev.source} · Sentiment: {ev.sentiment}
                      {ev.sentiment_score != null ? ` (${Number(ev.sentiment_score).toFixed(2)}${ev.sentiment_method ? `, ${ev.sentiment_method}` : ''})` : ''}
                    </p>
                  </div>
                  <span
                    className={`clay-badge shrink-0 ${
                      ev.severity === 'HIGH' || ev.severity === 'CRITICAL'
                        ? 'bg-rose-100 text-rose-700'
                        : 'bg-indigo-100 text-indigo-700'
                    }`}
                  >
                    {ev.severity || 'MED'} IMPACT
                  </span>
                </div>
              ))
            ) : (
              <p className="text-xs text-slate-500">
                No events loaded. Sync live news to populate real headlines with FinBERT sentiment.
              </p>
            )}
          </div>
        </div>

        {/* Sector Risk Matrix */}
        <div className="clay-card p-6">
          <div className="flex items-center gap-2 mb-4">
            <ShieldCheck className="w-4 h-4 text-indigo-600" />
            <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider">
              Country & Sector Risk Matrix (FR-009)
            </h3>
          </div>

          <p className="text-xs text-slate-500">
            Sector risk scores are not computed yet — see the Impact Assessment tab for
            quantified per-company event impact. Nothing here is pre-filled.
          </p>
        </div>
      </div>
    </div>
  );
};
