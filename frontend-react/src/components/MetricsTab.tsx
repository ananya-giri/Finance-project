import React, { useState, useEffect, useCallback } from 'react';
import { fetchMetrics, fetchMetricsSummary } from '../services/api';
import { TrendingUp, DollarSign, BarChart2, PieChart, Activity, RefreshCw, AlertCircle } from 'lucide-react';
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

export const MetricsTab: React.FC<MetricsTabProps> = ({ selectedTicker }) => {
  const [periodType, setPeriodType] = useState('quarterly');
  const [metrics, setMetrics] = useState<any[]>([]);
  const [summary, setSummary] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [mRes, sRes] = await Promise.all([
        fetchMetrics(selectedTicker, periodType),
        fetchMetricsSummary(selectedTicker).catch(() => null),
      ]);
      setMetrics(Array.isArray(mRes) ? mRes : mRes?.metrics || []);
      setSummary(sRes);
    } catch (err: any) {
      setMetrics([]);
      setSummary(null);
      setError(err?.response?.data?.detail || err?.message || `Metrics unavailable for ${selectedTicker}.`);
    } finally {
      setLoading(false);
    }
  }, [selectedTicker, periodType]);

  useEffect(() => {
    let active = true;
    Promise.all([
      fetchMetrics(selectedTicker, periodType),
      fetchMetricsSummary(selectedTicker).catch(() => null),
    ])
      .then(([mRes, sRes]) => {
        if (!active) return;
        setError(null);
        setMetrics(Array.isArray(mRes) ? mRes : mRes?.metrics || []);
        setSummary(sRes);
      })
      .catch((err: any) => {
        if (!active) return;
        setMetrics([]);
        setSummary(null);
        setError(err?.response?.data?.detail || err?.message || `Metrics unavailable for ${selectedTicker}.`);
      });
    return () => { active = false; };
  }, [selectedTicker, periodType]);

  const chartData = metrics.map((m: any) => ({
    period: m.fiscal_period || String(m.period_end_date || '').slice(0, 10),
    revenueB: m.revenue != null ? Number((m.revenue / 1e9).toFixed(2)) : null,
    ebitdaB: m.ebitda != null ? Number((m.ebitda / 1e9).toFixed(2)) : null,
    netProfitB: m.net_profit != null ? Number((m.net_profit / 1e9).toFixed(2)) : null,
  }));
  const latest = summary?.latest_metrics || {};

  return (
    <div className="space-y-8 p-8 max-w-6xl mx-auto">
      <div className="clay-card p-6 flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-teal-100 text-teal-700 flex items-center justify-center">
            <TrendingUp className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-xl font-black text-slate-800">Financial Metrics & Statements</h2>
            <p className="text-xs text-slate-500">
              Timestamps, Revenue, EBITDA, Net Income, Free Cash Flow, and EPS for {selectedTicker}.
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

          <button onClick={loadData} className="clay-btn clay-btn-secondary p-2.5">
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {error && (
        <div className="clay-card p-4 flex items-center gap-2 text-xs text-rose-700">
          <AlertCircle className="w-4 h-4 shrink-0" /> {error}
        </div>
      )}

      {/* Metric Cards Grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-6">
        <div className="clay-card p-5">
          <div className="flex items-center justify-between">
            <p className="text-xs font-bold text-slate-400 uppercase">Latest Revenue</p>
            <DollarSign className="w-4 h-4 text-indigo-500" />
          </div>
          <h3 className="text-2xl font-black text-slate-800 mt-1">
            {latest.revenue != null ? `$${(latest.revenue / 1e9).toFixed(2)}B` : 'unavailable'}
          </h3>
          <p className="text-[11px] font-semibold text-emerald-600 mt-1">
            {latest.period ? `Period: ${latest.period}` : 'latest stored period'}
          </p>
        </div>

        <div className="clay-card p-5">
          <div className="flex items-center justify-between">
            <p className="text-xs font-bold text-slate-400 uppercase">EBITDA</p>
            <BarChart2 className="w-4 h-4 text-cyan-500" />
          </div>
          <h3 className="text-2xl font-black text-slate-800 mt-1">
            {latest.ebitda != null ? `$${(latest.ebitda / 1e9).toFixed(2)}B` : 'unavailable'}
          </h3>
          <p className="text-[11px] font-semibold text-emerald-600 mt-1">
            {latest.period ? `Period: ${latest.period}` : 'latest stored period'}
          </p>
        </div>

        <div className="clay-card p-5">
          <div className="flex items-center justify-between">
            <p className="text-xs font-bold text-slate-400 uppercase">Net Income</p>
            <PieChart className="w-4 h-4 text-purple-500" />
          </div>
          <h3 className="text-2xl font-black text-slate-800 mt-1">
            {latest.net_profit != null ? `$${(latest.net_profit / 1e9).toFixed(2)}B` : 'unavailable'}
          </h3>
          <p className="text-[11px] font-semibold text-indigo-600 mt-1">
            {latest.period ? `Period: ${latest.period}` : 'latest stored period'}
          </p>
        </div>

        <div className="clay-card p-5">
          <div className="flex items-center justify-between">
            <p className="text-xs font-bold text-slate-400 uppercase">Free Cash Flow</p>
            <Activity className="w-4 h-4 text-emerald-500" />
          </div>
          <h3 className="text-2xl font-black text-slate-800 mt-1">
            {latest.free_cash_flow != null ? `$${(latest.free_cash_flow / 1e9).toFixed(2)}B` : 'unavailable'}
          </h3>
          <p className="text-[11px] font-semibold text-emerald-600 mt-1">
            {latest.period ? `Period: ${latest.period}` : 'latest stored period'}
          </p>
        </div>
      </div>

      {/* Bar Chart Visualization */}
      <div className="clay-card p-6">
        <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider mb-6">
          Multi-Metric Statement Comparison ({selectedTicker})
        </h3>
        {chartData.length === 0 ? (
          <p className="text-xs text-slate-500 py-8 text-center">
            No {periodType} metrics stored for {selectedTicker}.
          </p>
        ) : (
        <div className="h-80 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={chartData} margin={{ top: 20, right: 30, left: 0, bottom: 5 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis dataKey="period" stroke="#94a3b8" fontSize={12} tickLine={false} />
              <YAxis stroke="#94a3b8" fontSize={12} tickLine={false} />
              <Tooltip
                contentStyle={{
                  backgroundColor: '#ffffff',
                  borderRadius: '16px',
                  boxShadow: '0 10px 25px rgba(0,0,0,0.1)',
                  border: 'none',
                  fontWeight: 'bold',
                }}
              />
              <Legend wrapperStyle={{ paddingTop: '15px' }} />
              <Bar dataKey="revenueB" fill="#6366f1" radius={[8, 8, 0, 0]} name="Revenue ($B)" />
              <Bar dataKey="ebitdaB" fill="#06b6d4" radius={[8, 8, 0, 0]} name="EBITDA ($B)" />
              <Bar dataKey="netProfitB" fill="#a855f7" radius={[8, 8, 0, 0]} name="Net Profit ($B)" />
            </BarChart>
          </ResponsiveContainer>
        </div>
        )}
      </div>
    </div>
  );
};
