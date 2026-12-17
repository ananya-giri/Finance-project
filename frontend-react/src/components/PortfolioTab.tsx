import React, { useEffect, useState, useCallback } from 'react';
import {
  addHolding,
  addWatchlist,
  compareCompanies,
  fetchPortfolio,
  fetchReport,
  fetchWatchlist,
  removeHolding,
  removeWatchlist,
  runOrchestration,
  syncMarketNews,
} from '../services/api';
import { Briefcase, FileText, Plus, RefreshCw, Sparkles, Trash2 } from 'lucide-react';
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  Legend,
} from 'recharts';

const formatUsdCompact = (value: number | null | undefined): string => {
  if (value == null || Number.isNaN(Number(value))) return 'unavailable';
  const num = Number(value);
  const sign = num < 0 ? '-' : '';
  const abs = Math.abs(num);
  if (abs >= 1e9) return `${sign}$${(abs / 1e9).toFixed(1)}B`;
  if (abs >= 1e6) return `${sign}$${(abs / 1e6).toFixed(1)}M`;
  return `${sign}$${abs.toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
};

const formatPct = (value: number | null | undefined): string =>
  value == null || Number.isNaN(Number(value)) ? 'unavailable' : `${(Number(value) * 100).toFixed(1)}%`;

interface PortfolioTabProps {
  selectedTicker: string;
}

/**
 * Watchlist, portfolio holdings with concentration and
 * weighted signals, company comparison, automated report.
 * Missing signals are shown as unavailable, never filled in.
 */
export const PortfolioTab: React.FC<PortfolioTabProps> = ({ selectedTicker }) => {
  const [watchlist, setWatchlist] = useState<any[]>([]);
  const [portfolio, setPortfolio] = useState<any>(null);
  const [comparison, setComparison] = useState<any>(null);
  const [report, setReport] = useState<string | null>(null);
  const [tickerInput, setTickerInput] = useState(selectedTicker);
  const [weightInput, setWeightInput] = useState(25);
  const [compareInput, setCompareInput] = useState('AAPL,TSLA,TCS');
  const [comparing, setComparing] = useState(false);
  const [syncingCompare, setSyncingCompare] = useState(false);
  const [compareNotice, setCompareNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [wl, pf, cmp] = await Promise.all([
        fetchWatchlist(),
        fetchPortfolio(),
        compareCompanies('AAPL,TSLA,TCS').catch(() => null),
      ]);
      setWatchlist(wl.items || []);
      setPortfolio(pf);
      if (cmp) setComparison(cmp);
    } catch {
      setError('Could not load portfolio data from the backend.');
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      fetchWatchlist(),
      fetchPortfolio(),
      compareCompanies('AAPL,TSLA,TCS').catch(() => null),
    ])
      .then(([wl, pf, cmp]) => {
        if (cancelled) return;
        setWatchlist(wl.items || []);
        setPortfolio(pf);
        if (cmp) setComparison(cmp);
      })
      .catch(() => {
        if (!cancelled) setError('Could not load portfolio data from the backend.');
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleCompare = async () => {
    setComparing(true);
    setCompareNotice(null);
    setError(null);
    try {
      const res = await compareCompanies(compareInput);
      setComparison(res);
    } catch (err: any) {
      setError(err?.response?.data?.detail || err?.message || 'Company comparison failed.');
    } finally {
      setComparing(false);
    }
  };

  const handleSyncMissingSignals = async () => {
    if (!comparison?.companies?.length) return;
    setSyncingCompare(true);
    setCompareNotice(null);
    try {
      const needNews = comparison.companies.some((c: any) => c.sentiment_mean == null);
      const missingRuns = comparison.companies.filter((c: any) => c.ingested && !c.stance);
      const tasks: Promise<any>[] = [];
      if (needNews) {
        tasks.push(syncMarketNews().catch(() => null));
      }
      for (const comp of missingRuns) {
        tasks.push(runOrchestration({ ticker: comp.ticker }).catch(() => null));
      }
      if (tasks.length > 0) {
        await Promise.all(tasks);
      }
      const updated = await compareCompanies(compareInput);
      setComparison(updated);
      setCompareNotice(
        `Refreshed comparison${missingRuns.length ? ` (ran agents for ${missingRuns.map((m: any) => m.ticker).join(', ')})` : ''}${needNews ? ' & synced live news sentiment' : ''}.`
      );
    } catch (err: any) {
      setCompareNotice(err?.response?.data?.detail || err?.message || 'Could not refresh missing signals.');
    } finally {
      setSyncingCompare(false);
    }
  };

  const fmt = (value: any, digits = 2) =>
    value == null ? 'unavailable' : Number(value).toFixed(digits);

  return (
    <div className="space-y-8 p-8 max-w-6xl mx-auto">
      <div className="clay-card p-6 flex items-center gap-3">
        <div className="w-10 h-10 rounded-xl bg-teal-100 text-teal-700 flex items-center justify-center">
          <Briefcase className="w-5 h-5" />
        </div>
        <div>
          <h2 className="text-xl font-black text-slate-800">Portfolio, Watchlist & Reports</h2>
          <p className="text-xs text-slate-500">
            Weighted signals and concentration from real holdings; comparison and automated
            reports aggregate verified system signals only.
          </p>
        </div>
      </div>
      {error && <p className="text-xs text-rose-600">{error}</p>}

      <div className="clay-card p-6">
        <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider mb-3">Watchlist</h3>
        <div className="flex flex-wrap gap-2 mb-4">
          <input
            value={tickerInput}
            onChange={(e) => setTickerInput(e.target.value.toUpperCase())}
            className="rounded-lg border border-slate-200 px-3 py-2 text-xs w-32"
            placeholder="Ticker"
          />
          <button
            type="button"
            className="clay-btn clay-btn-primary py-2 px-4 text-xs font-bold"
            onClick={async () => {
              await addWatchlist(tickerInput);
              load();
            }}
          >
            <Plus className="w-3 h-3" /> Add to watchlist
          </button>
          <input
            type="number"
            value={weightInput}
            onChange={(e) => setWeightInput(Number(e.target.value))}
            className="rounded-lg border border-slate-200 px-3 py-2 text-xs w-24"
            placeholder="Weight %"
          />
          <button
            type="button"
            className="clay-btn clay-btn-secondary py-2 px-4 text-xs font-bold"
            onClick={async () => {
              await addHolding(tickerInput, weightInput);
              load();
            }}
          >
            Set holding weight %
          </button>
        </div>
        {watchlist.length === 0 ? (
          <p className="text-xs text-slate-500">Watchlist is empty.</p>
        ) : (
          <ul className="space-y-2">
            {watchlist.map((item) => (
              <li key={item.id} className="flex items-center justify-between text-xs text-slate-700">
                <span>
                  <strong>{item.ticker}</strong> · posture {item.stance?.replace(/_/g, ' ') || 'no run yet'} ·
                  score {item.conviction != null ? `${(item.conviction * 100).toFixed(1)}%` : 'unavailable'} ·
                  sentiment {fmt(item.sentiment_mean, 3)} ({item.sentiment_events} events)
                </span>
                <button
                  type="button"
                  onClick={async () => {
                    await removeWatchlist(item.ticker);
                    load();
                  }}
                  className="text-rose-500"
                  aria-label={`Remove ${item.ticker}`}
                >
                  <Trash2 className="w-4 h-4" />
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="clay-card p-6">
        <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider mb-3">Portfolio</h3>
        {portfolio?.available ? (
          <div className="text-xs text-slate-700 space-y-2">
            <p>
              Total weight {portfolio.total_weight_pct}% (
              {portfolio.weights_sum_to_100 ? 'sums to 100' : 'does not sum to 100 — shares normalized'}
              ) · concentration HHI {portfolio.concentration_hhi} ({portfolio.concentration_label}) ·
              weighted sentiment {fmt(portfolio.weighted_sentiment_mean, 3)} · weighted conviction{' '}
              {portfolio.weighted_conviction != null
                ? `${(portfolio.weighted_conviction * 100).toFixed(1)}%`
                : 'unavailable'}
            </p>
            <p className="text-slate-500">{portfolio.coverage_note}</p>
            <ul className="space-y-1">
              {portfolio.holdings.map((h: any) => (
                <li key={h.ticker} className="flex items-center justify-between">
                  <span>
                    <strong>{h.ticker}</strong> {h.weight_pct}% · posture {h.stance?.replace(/_/g, ' ') || 'no run yet'} ·
                    sentiment {fmt(h.sentiment_mean, 3)}
                  </span>
                  <button
                    type="button"
                    onClick={async () => {
                      await removeHolding(h.ticker);
                      load();
                    }}
                    className="text-rose-500"
                    aria-label={`Remove holding ${h.ticker}`}
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <p className="text-xs text-slate-500">{portfolio?.reason || 'No holdings yet.'}</p>
        )}
      </div>

      <div className="clay-card p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider">
              Company Comparison
            </h3>
            <p className="text-[11px] text-slate-500">
              Side-by-side stored financials, margins, capital efficiency, performance posture, and news sentiment.
            </p>
          </div>
          {comparison?.companies?.some((c: any) => (c.ingested && !c.stance) || c.sentiment_mean == null) && (
            <button
              type="button"
              onClick={handleSyncMissingSignals}
              disabled={syncingCompare || comparing}
              className="clay-btn clay-btn-secondary py-2 px-3.5 text-xs font-bold inline-flex items-center gap-1.5"
            >
              <Sparkles className={`w-3.5 h-3.5 text-indigo-600 ${syncingCompare ? 'animate-spin' : ''}`} />
              {syncingCompare ? 'Running Agents & Syncing News...' : 'Run Missing Agents & Sync News'}
            </button>
          )}
        </div>

        <div className="flex flex-wrap gap-2">
          <input
            value={compareInput}
            onChange={(e) => setCompareInput(e.target.value.toUpperCase())}
            className="rounded-lg border border-slate-200 px-3 py-2 text-xs w-64 font-semibold"
            placeholder="AAPL,TSLA,TCS"
          />
          <button
            type="button"
            disabled={comparing || syncingCompare}
            className="clay-btn clay-btn-primary py-2 px-4 text-xs font-bold inline-flex items-center gap-1.5"
            onClick={handleCompare}
          >
            <RefreshCw className={`w-3.5 h-3.5 ${comparing ? 'animate-spin' : ''}`} />
            {comparing ? 'Comparing...' : 'Compare'}
          </button>
        </div>

        {compareNotice && (
          <p className="text-xs font-semibold text-indigo-700 bg-indigo-50/80 border border-indigo-200 rounded-xl px-3 py-2">
            {compareNotice}
          </p>
        )}

        {comparison?.companies && (
          <div className="space-y-6">
            <div className="overflow-x-auto">
              <table className="text-xs text-slate-700 w-full">
                <thead>
                  <tr className="text-left text-slate-400 border-b border-slate-200 text-[10px] uppercase">
                    <th className="py-2 pr-3">Company</th>
                    <th className="py-2 pr-3">Period</th>
                    <th className="py-2 pr-3">Revenue</th>
                    <th className="py-2 pr-3">EBITDA</th>
                    <th className="py-2 pr-3">Net Profit</th>
                    <th className="py-2 pr-3">Free Cash Flow</th>
                    <th className="py-2 pr-3">Op. Margin</th>
                    <th className="py-2 pr-3">ROE</th>
                    <th className="py-2 pr-3">Debt Ratio</th>
                    <th className="py-2 pr-3">Performance Posture</th>
                    <th className="py-2">Sentiment</th>
                  </tr>
                </thead>
                <tbody>
                  {comparison.companies.map((c: any) => (
                    <tr key={c.ticker} className="border-t border-slate-100 hover:bg-slate-50/60">
                      <td className="py-2.5 pr-3">
                        <div className="font-black text-slate-900">{c.ticker}</div>
                        <div className="text-[10px] text-slate-500 truncate max-w-[140px]">
                          {c.name || (c.ingested ? c.ticker : 'Not ingested')}
                        </div>
                      </td>
                      <td className="py-2.5 pr-3 text-slate-600 font-semibold">
                        {c.latest_annual_period || (c.ingested ? 'unavailable' : 'not ingested')}
                      </td>
                      <td className="py-2.5 pr-3 font-semibold">{formatUsdCompact(c.revenue)}</td>
                      <td className="py-2.5 pr-3">{formatUsdCompact(c.ebitda)}</td>
                      <td className="py-2.5 pr-3">{formatUsdCompact(c.net_profit)}</td>
                      <td className="py-2.5 pr-3">{formatUsdCompact(c.free_cash_flow)}</td>
                      <td className="py-2.5 pr-3 font-semibold">{formatPct(c.operating_margin)}</td>
                      <td className="py-2.5 pr-3">{formatPct(c.roe)}</td>
                      <td className="py-2.5 pr-3">{formatPct(c.debt_ratio)}</td>
                      <td className="py-2.5 pr-3">
                        {c.stance ? (
                          <span className="inline-block px-2 py-0.5 rounded-full text-[10px] font-bold bg-indigo-50 text-indigo-700 border border-indigo-200">
                            {c.stance.replace(/_/g, ' ')}
                            {c.conviction != null ? ` (${(c.conviction * 100).toFixed(0)}%)` : ''}
                          </span>
                        ) : (
                          <span className="text-slate-400">no run yet</span>
                        )}
                      </td>
                      <td className="py-2.5">
                        {c.sentiment_mean != null ? (
                          <span className="font-semibold text-slate-800">
                            {Number(c.sentiment_mean).toFixed(2)} ({c.sentiment_events} news)
                          </span>
                        ) : (
                          <span className="text-slate-400">no live news</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {comparison.companies.some((c: any) => c.revenue != null || c.net_profit != null) && (
              <div className="h-64 w-full pt-2">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={comparison.companies.map((c: any) => ({
                      ticker: c.ticker,
                      revenue_b: c.revenue != null ? Number((c.revenue / 1e9).toFixed(2)) : 0,
                      ebitda_b: c.ebitda != null ? Number((c.ebitda / 1e9).toFixed(2)) : 0,
                      net_profit_b: c.net_profit != null ? Number((c.net_profit / 1e9).toFixed(2)) : 0,
                      fcf_b: c.free_cash_flow != null ? Number((c.free_cash_flow / 1e9).toFixed(2)) : 0,
                    }))}
                    margin={{ top: 10, right: 20, left: 0, bottom: 5 }}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                    <XAxis dataKey="ticker" stroke="#64748b" fontSize={12} tickLine={false} />
                    <YAxis stroke="#64748b" fontSize={12} tickLine={false} unit="B" />
                    <Tooltip formatter={(value: any) => [`$${value}B`, '']} />
                    <Legend />
                    <Bar dataKey="revenue_b" fill="#6366f1" radius={[6, 6, 0, 0]} name="Revenue ($B)" />
                    <Bar dataKey="ebitda_b" fill="#06b6d4" radius={[6, 6, 0, 0]} name="EBITDA ($B)" />
                    <Bar dataKey="net_profit_b" fill="#a855f7" radius={[6, 6, 0, 0]} name="Net Profit ($B)" />
                    <Bar dataKey="fcf_b" fill="#10b981" radius={[6, 6, 0, 0]} name="Free Cash Flow ($B)" />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}

            <p className="text-[11px] text-slate-500">{comparison.note}</p>
          </div>
        )}
      </div>

      <div className="clay-card p-6">
        <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider mb-3">
          Automated Report
        </h3>
        <button
          type="button"
          className="clay-btn clay-btn-primary py-2 px-4 text-xs font-bold mb-4"
          onClick={async () => {
            const res = await fetchReport(selectedTicker);
            setReport(res.markdown || res.reason || 'Report unavailable.');
          }}
        >
          <FileText className="w-3 h-3" /> Generate report for {selectedTicker}
        </button>
        {report && (
          <pre className="text-[11px] text-slate-700 whitespace-pre-wrap bg-slate-50 rounded-xl p-4 max-h-96 overflow-y-auto">
            {report}
          </pre>
        )}
      </div>
    </div>
  );
};
