import React, { useState, useEffect, useCallback } from 'react';
import {
  fetchMarketIndicators,
  syncMarketIndicators,
  fetchMarketEvents,
  syncMarketNews,
  fetchImpactMatrix
} from '../services/api';
import { Globe, RefreshCw, TrendingUp, AlertTriangle, Newspaper, ShieldCheck } from 'lucide-react';

export const MarketIntelligenceTab: React.FC = () => {
  const [indicators, setIndicators] = useState<any[]>([]);
  const [events, setEvents] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [matrix, setMatrix] = useState<Record<string, Record<string, number>> | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [iRes, eRes, mRes] = await Promise.all([
        fetchMarketIndicators(),
        fetchMarketEvents(),
        fetchImpactMatrix(),
      ]);
      setIndicators(Array.isArray(iRes) ? iRes : iRes?.indicators || []);
      setEvents(Array.isArray(eRes) ? eRes : eRes?.events || []);
      setMatrix(mRes || null);
    } catch (err: any) {
      setError(err?.response?.data?.detail || err?.message || 'Failed to load market intelligence feeds.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    Promise.all([
      fetchMarketIndicators(),
      fetchMarketEvents(),
      fetchImpactMatrix(),
    ])
      .then(([iRes, eRes, mRes]) => {
        if (!active) return;
        setError(null);
        setIndicators(Array.isArray(iRes) ? iRes : iRes?.indicators || []);
        setEvents(Array.isArray(eRes) ? eRes : eRes?.events || []);
        setMatrix(mRes || null);
      })
      .catch((err: any) => {
        if (!active) return;
        setError(err?.response?.data?.detail || err?.message || 'Failed to load market intelligence feeds.');
      });
    return () => { active = false; };
  }, []);

  const handleSyncAll = async () => {
    setSyncing(true);
    setError(null);
    try {
      await Promise.all([
        syncMarketIndicators(),
        syncMarketNews(),
      ]);
      await loadData();
    } catch (err: any) {
      setError(err?.response?.data?.detail || err?.message || 'Feed sync failed.');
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
            <h2 className="text-xl font-black text-slate-800">Market Intelligence & Indicators</h2>
            <p className="text-xs text-slate-500">
              Macroeconomic indicators, geopolitical risk tracking, sentiment classification, and category severity matrix.
            </p>
          </div>
        </div>

        <button
          onClick={handleSyncAll}
          disabled={syncing || loading}
          className="clay-btn clay-btn-primary py-2 px-4 text-xs font-bold"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${syncing ? 'animate-spin' : ''}`} />
          {syncing ? 'Syncing Feeds...' : 'Sync Live Indicators & News'}
        </button>
      </div>

      {error && (
        <div className="clay-card p-4 flex items-center gap-2 text-xs text-rose-700">
          <AlertTriangle className="w-4 h-4 shrink-0" /> {error}
        </div>
      )}

      {/* Live Economic Indicators Grid */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6">
        {indicators.length > 0 ? (
          indicators.slice(0, 8).map((ind) => {
            const chg = Number(ind.change_pct_24h ?? ind.change_24h ?? 0);
            return (
              <div key={ind.id ?? ind.symbol} className="clay-card p-5">
                <div className="flex justify-between items-center text-xs font-bold text-slate-400">
                  <span className="truncate pr-2">{String(ind.name || ind.symbol).toUpperCase()}</span>
                  <TrendingUp className="w-4 h-4 text-indigo-500 shrink-0" />
                </div>
                <h3 className="text-2xl font-black text-slate-800 mt-1">
                  {ind.current_value != null ? `${Number(ind.current_value).toFixed(2)} ${ind.unit || ''}` : 'N/A'}
                </h3>
                <p className={`text-[11px] font-semibold mt-1 ${chg > 0 ? 'text-emerald-600' : chg < 0 ? 'text-rose-600' : 'text-slate-500'}`}>
                  {ind.source} · {ind.category} {ind.change_pct_24h != null ? `(${chg >= 0 ? '+' : ''}${chg.toFixed(2)}%)` : ''}
                </p>
              </div>
            );
          })
        ) : (
          <div className="clay-card p-6 col-span-full text-xs text-slate-500">
            {loading ? 'Loading macroeconomic indicators...' : 'No economic indicators stored yet. Click Sync Live Indicators & News.'}
          </div>
        )}
      </div>

      {/* Geopolitical & Sentiment Table */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-8">
        <div className="clay-card p-6">
          <div className="flex items-center gap-2 mb-4">
            <Newspaper className="w-4 h-4 text-indigo-600" />
            <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider">
              Geopolitical & Policy Events
            </h3>
          </div>

          <div className="space-y-3 max-h-[28rem] overflow-y-auto pr-1">
            {events.length > 0 ? (
              events.map((ev, idx) => (
                <div key={ev.id ?? idx} className="clay-card-inset p-3.5 flex justify-between items-start gap-3">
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

        {/* Category & Severity Risk Matrix */}
        <div className="clay-card p-6">
          <div className="flex items-center gap-2 mb-4">
            <ShieldCheck className="w-4 h-4 text-indigo-600" />
            <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider">
              Category & Severity Distribution Matrix
            </h3>
          </div>

          {matrix ? (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-200 text-slate-400 font-bold uppercase tracking-wider">
                    <th className="pb-2">Category</th>
                    <th className="pb-2 text-rose-600">Crit</th>
                    <th className="pb-2 text-amber-600">High</th>
                    <th className="pb-2">Med</th>
                    <th className="pb-2">Low</th>
                    <th className="pb-2">Total</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {Object.entries(matrix).map(([cat, counts]) => (
                    <tr key={cat}>
                      <td className="py-2 font-bold text-slate-700">{cat}</td>
                      <td className="py-2 font-semibold text-rose-700">{counts.CRITICAL ?? 0}</td>
                      <td className="py-2 font-semibold text-amber-700">{counts.HIGH ?? 0}</td>
                      <td className="py-2 text-slate-600">{counts.MEDIUM ?? 0}</td>
                      <td className="py-2 text-slate-600">{counts.LOW ?? 0}</td>
                      <td className="py-2 font-bold text-indigo-700">{counts.TOTAL ?? 0}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="text-xs text-slate-500">
              Distribution matrix unavailable. See the Impact Assessment tab for per-company event impact.
            </p>
          )}
        </div>
      </div>
    </div>
  );
};
