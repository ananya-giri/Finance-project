import React, { useEffect, useState } from 'react';
import {
  addHolding,
  addWatchlist,
  compareCompanies,
  fetchPortfolio,
  fetchReport,
  fetchWatchlist,
  removeHolding,
  removeWatchlist,
} from '../services/api';
import { Briefcase, FileText, Plus, Trash2 } from 'lucide-react';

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
  const [compareInput, setCompareInput] = useState('AAPL,TSLA');
  const [error, setError] = useState<string | null>(null);

  const load = async () => {
    try {
      const [wl, pf] = await Promise.all([fetchWatchlist(), fetchPortfolio()]);
      setWatchlist(wl.items || []);
      setPortfolio(pf);
    } catch {
      setError('Could not load portfolio data from the backend.');
    }
  };

  useEffect(() => {
    let active = true;
    Promise.all([fetchWatchlist(), fetchPortfolio()])
      .then(([wl, pf]) => {
        if (!active) return;
        setWatchlist(wl.items || []);
        setPortfolio(pf);
      })
      .catch(() => {
        if (active) setError('Could not load portfolio data from the backend.');
      });
    return () => { active = false; };
  }, []);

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
              setError(null);
              try {
                const res = await addWatchlist(tickerInput);
                if (res?.available === false && res?.reason) {
                  setError(res.reason);
                } else {
                  load();
                }
              } catch (err: any) {
                setError(err?.response?.data?.detail || err?.message || 'Could not add ticker to watchlist.');
              }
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
              setError(null);
              try {
                const res = await addHolding(tickerInput, weightInput);
                if (res?.available === false && res?.reason) {
                  setError(res.reason);
                } else {
                  load();
                }
              } catch (err: any) {
                setError(err?.response?.data?.detail || err?.message || 'Could not update holding weight.');
              }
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
                  <strong>{item.ticker}</strong> · stance {item.stance || 'no run yet'} ·
                  conviction {item.conviction != null ? `${(item.conviction * 100).toFixed(1)}%` : 'unavailable'} ·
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
                    <strong>{h.ticker}</strong> {h.weight_pct}% · stance {h.stance || 'no run yet'} ·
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

      <div className="clay-card p-6">
        <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider mb-3">
          Company Comparison
        </h3>
        <div className="flex gap-2 mb-4">
          <input
            value={compareInput}
            onChange={(e) => setCompareInput(e.target.value.toUpperCase())}
            className="rounded-lg border border-slate-200 px-3 py-2 text-xs w-56"
            placeholder="AAPL,TSLA,MSFT"
          />
          <button
            type="button"
            className="clay-btn clay-btn-primary py-2 px-4 text-xs font-bold"
            onClick={async () => {
              setError(null);
              try {
                setComparison(await compareCompanies(compareInput));
              } catch (err: any) {
                setError(err?.response?.data?.detail || err?.message || 'Comparison request failed.');
              }
            }}
          >
            Compare
          </button>
        </div>
        {comparison?.companies && (
          <div className="overflow-x-auto">
            <table className="text-xs text-slate-700 w-full">
              <thead>
                <tr className="text-left text-slate-400">
                  <th className="py-1 pr-3">Ticker</th>
                  <th className="py-1 pr-3">Revenue</th>
                  <th className="py-1 pr-3">Net profit</th>
                  <th className="py-1 pr-3">Op. margin</th>
                  <th className="py-1 pr-3">Stance</th>
                  <th className="py-1">Sentiment</th>
                </tr>
              </thead>
              <tbody>
                {comparison.companies.map((c: any) => (
                  <tr key={c.ticker} className="border-t border-slate-100">
                    <td className="py-1.5 pr-3 font-bold">{c.ticker}</td>
                    <td className="py-1.5 pr-3">{c.revenue != null ? `$${(c.revenue / 1e9).toFixed(1)}B` : 'unavailable'}</td>
                    <td className="py-1.5 pr-3">{c.net_profit != null ? `$${(c.net_profit / 1e9).toFixed(1)}B` : 'unavailable'}</td>
                    <td className="py-1.5 pr-3">{fmt(c.operating_margin, 3)}</td>
                    <td className="py-1.5 pr-3">{c.stance || 'no run yet'}</td>
                    <td className="py-1.5">{fmt(c.sentiment_mean, 3)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="text-[11px] text-slate-500 mt-2">{comparison.note}</p>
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
            setError(null);
            try {
              const res = await fetchReport(selectedTicker);
              setReport(res.markdown || res.reason || 'Report unavailable.');
            } catch (err: any) {
              setError(err?.response?.data?.detail || err?.message || 'Report generation failed.');
            }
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
