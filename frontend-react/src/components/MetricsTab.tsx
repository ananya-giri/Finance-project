import React, { useState, useEffect, useCallback } from 'react';
import { fetchMetrics, fetchMetricsSummary } from '../services/api';
import { TrendingUp, DollarSign, BarChart2, PieChart, Activity, RefreshCw } from 'lucide-react';
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  Legend
} from 'recharts';

interface MetricsTabProps {
  selectedTicker: string;
}

const formatCompactUsd = (val: number | null | undefined): string => {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return 'Unavailable';
  const num = Number(val);
  const sign = num < 0 ? '-' : '';
  const abs = Math.abs(num);
  if (abs >= 1e9) return `${sign}$${(abs / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${sign}$${(abs / 1e6).toFixed(2)}M`;
  return `${sign}$${abs.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
};

const toBillions = (val: number | null | undefined): number | null => {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return null;
  return Number((Number(val) / 1e9).toFixed(3));
};

const normalizeMetricRows = (mRes: any): any[] => {
  const rows = Array.isArray(mRes) ? [...mRes] : [...(mRes?.metrics || [])];
  rows.sort((a: any, b: any) =>
    String(a.period_end_date || '').localeCompare(String(b.period_end_date || ''))
  );
  return rows;
};

export const MetricsTab: React.FC<MetricsTabProps> = ({ selectedTicker }) => {
  const [periodType, setPeriodType] = useState<'annual' | 'quarterly'>('annual');
  const [metrics, setMetrics] = useState<any[]>([]);
  const [summary, setSummary] = useState<any>(null);
  const [loading, setLoading] = useState(false);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [mRes, sRes] = await Promise.all([
        fetchMetrics(selectedTicker, periodType).catch(() => []),
        fetchMetricsSummary(selectedTicker).catch(() => null),
      ]);
      setMetrics(normalizeMetricRows(mRes));
      setSummary(sRes);
    } catch {
      setMetrics([]);
      setSummary(null);
    } finally {
      setLoading(false);
    }
  }, [selectedTicker, periodType]);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      fetchMetrics(selectedTicker, periodType).catch(() => []),
      fetchMetricsSummary(selectedTicker).catch(() => null),
    ]).then(([mRes, sRes]) => {
      if (cancelled) return;
      setMetrics(normalizeMetricRows(mRes));
      setSummary(sRes);
    });
    return () => {
      cancelled = true;
    };
  }, [selectedTicker, periodType]);

  const latestAnnual = summary?.latest_metrics || null;
  const latestFromRows = metrics.length > 0 ? metrics[metrics.length - 1] : null;
  const activeLatest =
    periodType === 'quarterly' && latestFromRows ? latestFromRows : latestAnnual || latestFromRows;
  const activePeriodLabel =
    periodType === 'quarterly' && !latestFromRows && latestAnnual
      ? `${latestAnnual.period || 'Annual'} (Annual fallback — no quarterly rows)`
      : activeLatest?.period || activeLatest?.fiscal_period || activeLatest?.period_end_date || 'no stored period';

  const chartData = metrics.map((m: any) => ({
    period_label: m.fiscal_period || m.period_end_date,
    period_end_date: m.period_end_date,
    revenue_b: toBillions(m.revenue),
    ebitda_b: toBillions(m.ebitda),
    net_profit_b: toBillions(m.net_profit),
  }));

  return (
    <div className="space-y-8 p-8 max-w-6xl mx-auto">
      <div className="clay-card p-6 flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-teal-100 text-teal-700 flex items-center justify-center">
            <TrendingUp className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-xl font-black text-slate-800">Financial Metrics &amp; Statements</h2>
            <p className="text-xs text-slate-500">
              Timestamps, Revenue, EBITDA, Net Income, Free Cash Flow, and EPS for {selectedTicker}
              {summary?.period_range ? ` · ${summary.period_range}` : ''}
              {summary?.revenue_5yr_cagr_pct != null
                ? ` · 5Y Rev CAGR: ${summary.revenue_5yr_cagr_pct}%`
                : ''}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-3">
          <div className="clay-card-inset p-1 flex items-center gap-1">
            <button
              onClick={() => setPeriodType('quarterly')}
              className={`px-3 py-1 rounded-xl text-xs font-bold transition-all ${
                periodType === 'quarterly'
                  ? 'bg-white text-indigo-700 shadow-sm'
                  : 'text-slate-500 hover:text-slate-800'
              }`}
            >
              Quarterly
            </button>
            <button
              onClick={() => setPeriodType('annual')}
              className={`px-3 py-1 rounded-xl text-xs font-bold transition-all ${
                periodType === 'annual'
                  ? 'bg-white text-indigo-700 shadow-sm'
                  : 'text-slate-500 hover:text-slate-800'
              }`}
            >
              Annual
            </button>
          </div>

          <button onClick={loadData} className="clay-btn clay-btn-secondary p-2.5" aria-label="Refresh metrics">
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {/* Metric Cards Grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-6">
        <div className="clay-card p-5">
          <div className="flex items-center justify-between">
            <p className="text-xs font-bold text-slate-400 uppercase">Latest Revenue</p>
            <DollarSign className="w-4 h-4 text-indigo-500" />
          </div>
          <h3 className="text-2xl font-black text-slate-800 mt-1">
            {formatCompactUsd(activeLatest?.revenue)}
          </h3>
          <p className="text-[11px] font-semibold text-emerald-600 mt-1">{activePeriodLabel}</p>
        </div>

        <div className="clay-card p-5">
          <div className="flex items-center justify-between">
            <p className="text-xs font-bold text-slate-400 uppercase">EBITDA</p>
            <BarChart2 className="w-4 h-4 text-cyan-500" />
          </div>
          <h3 className="text-2xl font-black text-slate-800 mt-1">
            {formatCompactUsd(activeLatest?.ebitda)}
          </h3>
          <p className="text-[11px] font-semibold text-emerald-600 mt-1">{activePeriodLabel}</p>
        </div>

        <div className="clay-card p-5">
          <div className="flex items-center justify-between">
            <p className="text-xs font-bold text-slate-400 uppercase">Net Income</p>
            <PieChart className="w-4 h-4 text-purple-500" />
          </div>
          <h3 className="text-2xl font-black text-slate-800 mt-1">
            {formatCompactUsd(activeLatest?.net_profit)}
          </h3>
          <p className="text-[11px] font-semibold text-indigo-600 mt-1">{activePeriodLabel}</p>
        </div>

        <div className="clay-card p-5">
          <div className="flex items-center justify-between">
            <p className="text-xs font-bold text-slate-400 uppercase">Free Cash Flow</p>
            <Activity className="w-4 h-4 text-emerald-500" />
          </div>
          <h3 className="text-2xl font-black text-slate-800 mt-1">
            {formatCompactUsd(activeLatest?.free_cash_flow)}
          </h3>
          <p className="text-[11px] font-semibold text-emerald-600 mt-1">{activePeriodLabel}</p>
        </div>
      </div>

      {/* Bar Chart Visualization */}
      <div className="clay-card p-6">
        <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider mb-6">
          Multi-Metric Statement Comparison ({selectedTicker} · {periodType.toUpperCase()})
        </h3>
        {chartData.length > 0 ? (
          <div className="h-80 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={chartData} margin={{ top: 20, right: 30, left: 0, bottom: 5 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="period_label" stroke="#94a3b8" fontSize={12} tickLine={false} />
                <YAxis stroke="#94a3b8" fontSize={12} tickLine={false} unit="B" />
                <Tooltip
                  formatter={(value: any) => (value == null ? ['Unavailable', ''] : [`$${value}B`, ''])}
                  contentStyle={{
                    backgroundColor: '#ffffff',
                    borderRadius: '16px',
                    boxShadow: '0 10px 25px rgba(0,0,0,0.1)',
                    border: 'none',
                    fontWeight: 'bold',
                  }}
                />
                <Legend wrapperStyle={{ paddingTop: '15px' }} />
                <Bar dataKey="revenue_b" fill="#6366f1" radius={[8, 8, 0, 0]} name="Revenue ($B)" />
                <Bar dataKey="ebitda_b" fill="#06b6d4" radius={[8, 8, 0, 0]} name="EBITDA ($B)" />
                <Bar dataKey="net_profit_b" fill="#a855f7" radius={[8, 8, 0, 0]} name="Net Income ($B)" />
              </BarChart>
            </ResponsiveContainer>
          </div>
        ) : (
          <div className="rounded-2xl border border-dashed border-slate-200 bg-slate-50/70 p-8 text-center space-y-3">
            <p className="text-sm font-bold text-slate-700">
              No {periodType} statement periods stored for {selectedTicker}.
            </p>
            <p className="text-xs text-slate-500 max-w-xl mx-auto">
              {periodType === 'quarterly'
                ? `${selectedTicker} currently has Annual records only in the database (AAPL and TSLA have 7 quarterly periods each). Switch to Annual below, or ingest a Yahoo Finance ticker with quarterly statements (e.g. TCS.NS for NSE India) via Ingest Data.`
                : `No annual periods stored yet for ${selectedTicker}. Run historical ingestion on the Ingest Data tab.`}
            </p>
            {periodType === 'quarterly' && (
              <button
                type="button"
                onClick={() => setPeriodType('annual')}
                className="clay-btn clay-btn-primary py-2 px-4 text-xs font-bold"
              >
                Switch to Annual Statements
              </button>
            )}
          </div>
        )}
      </div>

      {/* Stored Period Table */}
      {metrics.length > 0 && (
        <div className="clay-card p-6 overflow-x-auto">
          <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider mb-4">
            Stored Financial History ({selectedTicker})
          </h3>
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-slate-200 text-slate-500 uppercase text-[10px]">
                <th className="py-2 pr-3">Period</th>
                <th className="py-2 pr-3">Period End</th>
                <th className="py-2 pr-3">Revenue</th>
                <th className="py-2 pr-3">EBITDA</th>
                <th className="py-2 pr-3">Net Income</th>
                <th className="py-2 pr-3">Op Margin</th>
                <th className="py-2 pr-3">Free Cash Flow</th>
                <th className="py-2 pr-3">Debt Ratio</th>
                <th className="py-2 pr-3">ROE</th>
                <th className="py-2">EPS</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {[...metrics].reverse().map((m: any) => (
                <tr key={m.id || m.fiscal_period} className="hover:bg-slate-50/60">
                  <td className="py-2.5 pr-3 font-bold text-slate-800">{m.fiscal_period}</td>
                  <td className="py-2.5 pr-3 text-slate-500">{m.period_end_date}</td>
                  <td className="py-2.5 pr-3 font-semibold text-slate-800">{formatCompactUsd(m.revenue)}</td>
                  <td className="py-2.5 pr-3 text-slate-700">{formatCompactUsd(m.ebitda)}</td>
                  <td className="py-2.5 pr-3 text-slate-700">{formatCompactUsd(m.net_profit)}</td>
                  <td className="py-2.5 pr-3 text-slate-700">
                    {m.operating_margin != null ? `${(m.operating_margin * 100).toFixed(1)}%` : 'Unavailable'}
                  </td>
                  <td className="py-2.5 pr-3 text-slate-700">{formatCompactUsd(m.free_cash_flow)}</td>
                  <td className="py-2.5 pr-3 text-slate-700">
                    {m.debt_ratio != null ? `${(m.debt_ratio * 100).toFixed(1)}%` : 'Unavailable'}
                  </td>
                  <td className="py-2.5 pr-3 text-slate-700">
                    {m.roe != null ? `${(m.roe * 100).toFixed(1)}%` : 'Unavailable'}
                  </td>
                  <td className="py-2.5 font-semibold text-slate-800">
                    {m.eps != null ? `$${Number(m.eps).toFixed(2)}` : 'Unavailable'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
