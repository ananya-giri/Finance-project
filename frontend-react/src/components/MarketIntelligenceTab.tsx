import React, { useState, useEffect, useCallback } from 'react';
import {
  fetchMarketIndicators,
  syncMarketIndicators,
  fetchMarketEvents,
  syncMarketNews,
  fetchImpactMatrix
} from '../services/api';
import { Globe, RefreshCw, TrendingUp, AlertTriangle, Newspaper, BarChart3, ShieldCheck } from 'lucide-react';

const INDICATOR_CATEGORIES = [
  { id: 'ALL', label: 'All Indicators' },
  { id: 'INTEREST_RATE', label: 'Interest Rates' },
  { id: 'INFLATION_RATE', label: 'Inflation' },
  { id: 'EXCHANGE_RATE', label: 'FX Rates' },
  { id: 'COMMODITY_PRICE', label: 'Commodities' },
  { id: 'STOCK_INDEX', label: 'Equity Indices' },
  { id: 'INDUSTRY_GROWTH', label: 'Sector ETFs' },
];

const formatIndicatorValue = (val: number | null | undefined, unit?: string): string => {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return 'Unavailable';
  const num = Number(val);
  const abs = Math.abs(num);
  const formatted =
    abs >= 1000
      ? num.toLocaleString(undefined, { maximumFractionDigits: 2 })
      : num.toFixed(abs < 10 ? 3 : 2);
  if (!unit) return formatted;
  if (unit === '%' || unit === '% YoY') return `${formatted}${unit === '%' ? '%' : '% YoY'}`;
  if (unit.startsWith('$')) return `$${formatted} ${unit.slice(1)}`;
  return `${formatted} ${unit}`;
};

export const MarketIntelligenceTab: React.FC = () => {
  const [indicators, setIndicators] = useState<any[]>([]);
  const [events, setEvents] = useState<any[]>([]);
  const [matrix, setMatrix] = useState<Record<string, any> | null>(null);
  const [selectedCategory, setSelectedCategory] = useState<string>('ALL');
  const [loading, setLoading] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [syncNotice, setSyncNotice] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [iRes, eRes, mRes] = await Promise.all([
        fetchMarketIndicators().catch(() => []),
        fetchMarketEvents().catch(() => []),
        fetchImpactMatrix().catch(() => null),
      ]);
      setIndicators(Array.isArray(iRes) ? iRes : iRes?.indicators || []);
      setEvents(Array.isArray(eRes) ? eRes : eRes?.events || []);
      setMatrix(mRes && typeof mRes === 'object' ? mRes : null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      fetchMarketIndicators().catch(() => []),
      fetchMarketEvents().catch(() => []),
      fetchImpactMatrix().catch(() => null),
    ]).then(([iRes, eRes, mRes]) => {
      if (cancelled) return;
      setIndicators(Array.isArray(iRes) ? iRes : iRes?.indicators || []);
      setEvents(Array.isArray(eRes) ? eRes : eRes?.events || []);
      setMatrix(mRes && typeof mRes === 'object' ? mRes : null);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleSyncAll = async () => {
    setSyncing(true);
    setSyncNotice(null);
    try {
      const [indRes, newsRes] = await Promise.all([
        syncMarketIndicators().catch((err) => ({ status: 'ERROR', error: err?.message || 'Indicator sync failed' })),
        syncMarketNews().catch((err) => ({ status: 'ERROR', error: err?.message || 'News sync failed' })),
      ]);
      await loadData();
      const indMsg = indRes?.status === 'ERROR'
        ? `Indicators sync failed (${indRes.error})`
        : `Indicators: ${indRes?.indicators_updated ?? 0} updated, ${indRes?.indicators_created ?? 0} created` +
          (indRes?.indicators_unavailable?.length ? `, ${indRes.indicators_unavailable.length} unavailable offline` : '');
      const newsMsg = newsRes?.status === 'ERROR'
        ? `News sync failed (${newsRes.error})`
        : `News: ${newsRes?.articles_collected ?? 0} new headline(s) ingested`;
      setSyncNotice(`${indMsg} · ${newsMsg}`);
    } finally {
      setSyncing(false);
    }
  };

  const findInd = (symbol: string) => indicators.find((i) => i.symbol === symbol);
  const tnx = findInd('^TNX');
  const cpiHeadline = findInd('CPI-US-HEADLINE');
  const cpiCore = findInd('CPI-US-CORE');
  const fedFunds = findInd('RATE-FEDFUNDS');
  const ecbRate = findInd('RATE-ECB');

  const criticalOrHighCount = events.filter(
    (e) => e.severity === 'CRITICAL' || e.severity === 'HIGH'
  ).length;
  const supplyChainCount = matrix?.SUPPLY_CHAIN?.TOTAL ?? 0;

  const filteredIndicators =
    selectedCategory === 'ALL'
      ? indicators
      : indicators.filter((i) => i.category === selectedCategory);

  const matrixRows = matrix ? Object.entries(matrix) : [];

  return (
    <div className="space-y-8 p-8 max-w-6xl mx-auto">
      <div className="clay-card p-6 flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-blue-100 text-blue-700 flex items-center justify-center">
            <Globe className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-xl font-black text-slate-800">Market Intelligence &amp; Indicators</h2>
            <p className="text-xs text-slate-500">
              {indicators.length} tracked macro indicators, {events.length} policy/market events, and live severity impact matrix.
            </p>
          </div>
        </div>

        <button
          onClick={handleSyncAll}
          disabled={syncing || loading}
          className="clay-btn clay-btn-primary py-2 px-4 text-xs font-bold"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${syncing || loading ? 'animate-spin' : ''}`} />
          {syncing ? 'Syncing Feeds...' : 'Sync Live Indicators & News'}
        </button>
      </div>

      {syncNotice && (
        <div className="clay-card p-3.5 bg-indigo-50/70 border border-indigo-200 text-xs font-semibold text-indigo-900">
          {syncNotice}
        </div>
      )}

      {/* Top Live Macro KPI Cards */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6">
        <div className="clay-card p-5">
          <div className="flex justify-between items-center text-xs font-bold text-slate-400">
            <span>US 10Y TREASURY YIELD</span>
            <TrendingUp className="w-4 h-4 text-indigo-500" />
          </div>
          <h3 className="text-2xl font-black text-slate-800 mt-1">
            {tnx ? formatIndicatorValue(tnx.current_value, tnx.unit) : 'Unavailable'}
          </h3>
          <p className="text-[11px] font-semibold text-slate-500 mt-1 truncate">
            {tnx
              ? `${tnx.change_pct_24h >= 0 ? '+' : ''}${Number(tnx.change_pct_24h ?? 0).toFixed(2)}% 24h · ${tnx.source}`
              : 'Not synced'}
          </p>
        </div>

        <div className="clay-card p-5">
          <div className="flex justify-between items-center text-xs font-bold text-slate-400">
            <span>US HEADLINE CPI (YOY)</span>
            <BarChart3 className="w-4 h-4 text-cyan-500" />
          </div>
          <h3 className="text-2xl font-black text-slate-800 mt-1">
            {cpiHeadline ? formatIndicatorValue(cpiHeadline.current_value, cpiHeadline.unit) : 'Unavailable'}
          </h3>
          <p className="text-[11px] font-semibold text-emerald-700 mt-1 truncate">
            {cpiCore
              ? `Core CPI: ${formatIndicatorValue(cpiCore.current_value, cpiCore.unit)} · ${cpiHeadline?.source || ''}`
              : cpiHeadline?.source || 'Not synced'}
          </p>
        </div>

        <div className="clay-card p-5">
          <div className="flex justify-between items-center text-xs font-bold text-slate-400">
            <span>FED FUNDS RATE</span>
            <ShieldCheck className="w-4 h-4 text-purple-500" />
          </div>
          <h3 className="text-2xl font-black text-slate-800 mt-1">
            {fedFunds ? formatIndicatorValue(fedFunds.current_value, fedFunds.unit) : 'Unavailable'}
          </h3>
          <p className="text-[11px] text-slate-500 font-semibold mt-1 truncate">
            {ecbRate
              ? `ECB: ${formatIndicatorValue(ecbRate.current_value, ecbRate.unit)} · ${fedFunds?.source || ''}`
              : fedFunds?.source || 'Not synced'}
          </p>
        </div>

        <div className="clay-card p-5">
          <div className="flex justify-between items-center text-xs font-bold text-slate-400">
            <span>HIGH / CRITICAL RISK EVENTS</span>
            <AlertTriangle className="w-4 h-4 text-amber-500" />
          </div>
          <h3 className="text-2xl font-black text-slate-800 mt-1">
            {criticalOrHighCount} / {events.length}
          </h3>
          <p className="text-[11px] text-amber-700 font-semibold mt-1">
            Supply Chain events: {supplyChainCount} · Total monitored: {events.length}
          </p>
        </div>
      </div>

      {/* Tracked Economic Indicators Explorer */}
      <div className="clay-card p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider">
              Tracked Economic &amp; Market Indicators ({filteredIndicators.length})
            </h3>
            <p className="text-[11px] text-slate-500">
              Live values stored from FRED, CBOE, Forex, Commodities, Global Equity Indices, and Sector ETF proxies.
            </p>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {INDICATOR_CATEGORIES.map((cat) => (
              <button
                key={cat.id}
                type="button"
                onClick={() => setSelectedCategory(cat.id)}
                className={`px-3 py-1 rounded-xl text-[11px] font-bold transition-all ${
                  selectedCategory === cat.id
                    ? 'bg-indigo-600 text-white shadow-sm'
                    : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                }`}
              >
                {cat.label}
              </button>
            ))}
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 max-h-96 overflow-y-auto pr-1">
          {filteredIndicators.map((ind) => {
            const pct = Number(ind.change_pct_24h ?? 0);
            const isStale = String(ind.source || '').toLowerCase().includes('stale');
            return (
              <div key={ind.symbol} className="clay-card-inset p-3.5 bg-white/60 space-y-1">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[10px] font-mono font-bold text-indigo-700 bg-indigo-50 px-1.5 py-0.5 rounded">
                    {ind.symbol}
                  </span>
                  <span
                    className={`text-[10px] font-bold ${
                      pct > 0 ? 'text-emerald-600' : pct < 0 ? 'text-rose-600' : 'text-slate-500'
                    }`}
                  >
                    {pct > 0 ? '+' : ''}
                    {pct.toFixed(2)}%
                  </span>
                </div>
                <p className="text-xs font-bold text-slate-800 truncate" title={ind.name}>
                  {ind.name}
                </p>
                <p className="text-base font-black text-slate-900">
                  {formatIndicatorValue(ind.current_value, ind.unit)}
                </p>
                <p className="text-[10px] text-slate-500 truncate" title={ind.source}>
                  {isStale ? '⚠ ' : ''}
                  {ind.source}
                </p>
              </div>
            );
          })}
        </div>
      </div>

      {/* Geopolitical & Sentiment Events + Live Impact Matrix */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-8">
        <div className="clay-card p-6">
          <div className="flex items-center gap-2 mb-4">
            <Newspaper className="w-4 h-4 text-indigo-600" />
            <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider">
              Geopolitical &amp; Policy Events ({events.length})
            </h3>
          </div>

          <div className="space-y-3 max-h-[28rem] overflow-y-auto pr-1">
            {events.length > 0 ? (
              events.map((ev, idx) => (
                <div key={ev.id || idx} className="clay-card-inset p-3.5 flex justify-between items-start gap-3">
                  <div className="min-w-0">
                    <h4 className="text-xs font-bold text-slate-800">{ev.title}</h4>
                    <p className="text-[10px] text-slate-500 mt-0.5">
                      {ev.impact_category} · {ev.source} · Sentiment: {ev.sentiment}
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
                    {ev.severity || 'MEDIUM'}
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

        {/* Live Impact Matrix */}
        <div className="clay-card p-6 space-y-4">
          <div className="flex items-center gap-2">
            <ShieldCheck className="w-4 h-4 text-indigo-600" />
            <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider">
              Impact Category × Severity Matrix
            </h3>
          </div>

          {matrixRows.length > 0 ? (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-200 text-slate-500 uppercase text-[10px]">
                    <th className="py-2 pr-3">Category</th>
                    <th className="py-2 px-2 text-center text-rose-700">Critical</th>
                    <th className="py-2 px-2 text-center text-orange-700">High</th>
                    <th className="py-2 px-2 text-center text-amber-700">Medium</th>
                    <th className="py-2 px-2 text-center text-slate-500">Low</th>
                    <th className="py-2 pl-2 text-right">Total</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {matrixRows.map(([cat, counts]: [string, any]) => (
                    <tr key={cat} className="hover:bg-slate-50/70">
                      <td className="py-2.5 pr-3 font-bold text-slate-800">{cat.replace(/_/g, ' ')}</td>
                      <td className="py-2.5 px-2 text-center font-bold text-rose-700">{counts?.CRITICAL ?? 0}</td>
                      <td className="py-2.5 px-2 text-center font-semibold text-orange-700">{counts?.HIGH ?? 0}</td>
                      <td className="py-2.5 px-2 text-center text-slate-700">{counts?.MEDIUM ?? 0}</td>
                      <td className="py-2.5 px-2 text-center text-slate-500">{counts?.LOW ?? 0}</td>
                      <td className="py-2.5 pl-2 text-right font-black text-slate-900">{counts?.TOTAL ?? 0}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="text-xs text-slate-500">Impact matrix unavailable — click Sync Live Indicators &amp; News to populate.</p>
          )}
        </div>
      </div>
    </div>
  );
};
