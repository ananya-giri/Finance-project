import React, { useEffect, useState } from 'react';
import { runPrediction, retrainPredictions, getMlForecast } from '../services/api';
import { LineChart, Play, RefreshCw, Award, CheckCircle, BarChart2 } from 'lucide-react';
import {
  LineChart as RechartsLineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  Legend
} from 'recharts';

interface PredictionsTabProps {
  selectedTicker: string;
}

export const PredictionsTab: React.FC<PredictionsTabProps> = ({ selectedTicker }) => {
  const [targetType, setTargetType] = useState('revenue');
  const [horizon, setHorizon] = useState('annual');
  const [loading, setLoading] = useState(false);
  const [retraining, setRetraining] = useState(false);
  const [result, setResult] = useState<any>(null);
  const [msg, setMsg] = useState<string | null>(null);

  const targets = [
    { id: 'revenue', label: 'Revenue' },
    { id: 'ebitda', label: 'EBITDA' },
    { id: 'profit', label: 'Profit (Net Income)' },
    { id: 'cash_flow', label: 'Free Cash Flow' },
    { id: 'demand', label: 'Demand Index' },
  ];

  const horizons = [
    { id: 'quarterly', label: 'Quarterly (Q+1 to Q+4)' },
    { id: 'annual', label: 'Annual (1 Year)' },
    { id: 'three_year', label: '3-Year Horizon' },
    { id: 'five_year', label: '5-Year Horizon' },
  ];

  const handleRun = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setMsg(null);

    try {
      const res = await runPrediction({
        ticker: selectedTicker,
        forecast_type: targetType.toUpperCase(),
        horizon: horizon.toUpperCase(),
      });
      setResult(res);
    } catch (err: any) {
      setResult(null);
      setMsg(err?.response?.data?.detail || err?.message || 'Prediction failed — backend unavailable or insufficient data.');
    } finally {
      setLoading(false);
    }
  };

  const handleRetrain = async () => {
    setRetraining(true);
    try {
      await retrainPredictions(selectedTicker);
      setMsg(`Periodic model retraining (FR-033) successfully triggered for ${selectedTicker}.`);
    } catch (err: any) {
      setMsg(err?.response?.data?.detail || err?.message || `Retraining failed for ${selectedTicker}.`);
    } finally {
      setRetraining(false);
    }
  };

  const [mlForecast, setMlForecast] = useState<any>(null);
  useEffect(() => {
    let cancelled = false;
    getMlForecast(selectedTicker)
      .then((res) => { if (!cancelled) setMlForecast(res); })
      .catch(() => { if (!cancelled) setMlForecast(null); });
    return () => { cancelled = true; };
  }, [selectedTicker]);

  return (
    <div className="space-y-8 p-8 max-w-6xl mx-auto">
      <div className="clay-card p-6 flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-cyan-100 text-cyan-700 flex items-center justify-center">
            <LineChart className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-xl font-black text-slate-800">Predictive Analytics & Forecasting (FR-028–033)</h2>
            <p className="text-xs text-slate-500">
              Multi-model comparison (Prophet, ARIMA, XGBoost/GBR, Linear Regression) with auto-selection by RMSE/R².
            </p>
          </div>
        </div>

        <button
          onClick={handleRetrain}
          disabled={retraining}
          className="clay-btn clay-btn-secondary py-2 px-4 text-xs font-bold"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${retraining ? 'animate-spin' : ''}`} />
          Retrain All Models (FR-033)
        </button>
      </div>

      {msg && (
        <div className="p-4 rounded-2xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs flex items-center gap-2">
          <CheckCircle className="w-4 h-4 text-emerald-600 shrink-0" />
          <span>{msg}</span>
        </div>
      )}

      {/* Control Panel Card */}
      <div className="clay-card p-6">
        <form onSubmit={handleRun} className="space-y-6">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
            {/* Target Selector */}
            <div>
              <label className="block text-xs font-bold text-slate-600 uppercase mb-2">
                1. Target Metric (FR-029)
              </label>
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                {targets.map((t) => (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => setTargetType(t.id)}
                    className={`p-2.5 rounded-xl text-xs font-bold border transition-all text-left ${
                      targetType === t.id
                        ? 'bg-indigo-600 text-white border-indigo-600 shadow-md'
                        : 'bg-white/60 text-slate-700 border-slate-200 hover:bg-white'
                    }`}
                  >
                    {t.label}
                  </button>
                ))}
              </div>
            </div>

            {/* Horizon Selector */}
            <div>
              <label className="block text-xs font-bold text-slate-600 uppercase mb-2">
                2. Forecast Horizon (FR-030)
              </label>
              <div className="grid grid-cols-2 gap-2">
                {horizons.map((h) => (
                  <button
                    key={h.id}
                    type="button"
                    onClick={() => setHorizon(h.id)}
                    className={`p-2.5 rounded-xl text-xs font-bold border transition-all text-left ${
                      horizon === h.id
                        ? 'bg-cyan-600 text-white border-cyan-600 shadow-md'
                        : 'bg-white/60 text-slate-700 border-slate-200 hover:bg-white'
                    }`}
                  >
                    {h.label}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <button
            type="submit"
            disabled={loading}
            className="w-full clay-btn clay-btn-primary py-3 font-bold text-sm"
          >
            {loading ? (
              <>
                <RefreshCw className="w-4 h-4 animate-spin" /> Training & Evaluating 4 Models...
              </>
            ) : (
              <>
                <Play className="w-4 h-4" /> Run Multi-Model Forecast (FR-028 & FR-031)
              </>
            )}
          </button>
        </form>
      </div>

      {/* ML profit-growth forecast: intervals + historical performance (Phase 2) */}
      <div className="clay-card p-6">
        <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider mb-3">
          ML Profit-Growth Forecast — {selectedTicker}
        </h3>
        {!mlForecast ? (
          <p className="text-xs text-slate-500">ML forecast unavailable (backend offline or no data).</p>
        ) : mlForecast.available ? (
          <div className="text-xs text-slate-700 space-y-2">
            <p>
              Predicted next-quarter net income growth ({mlForecast.predicts_quarter}):{' '}
              <strong>{mlForecast.predicted_net_income_growth_pct}%</strong> ({mlForecast.direction}),
              reliability {mlForecast.reliability}, confidence {mlForecast.confidence}.
            </p>
            {mlForecast.prediction_intervals?.['80'] && (
              <p>
                80% range: {mlForecast.prediction_intervals['80'].lower_pct}% to{' '}
                {mlForecast.prediction_intervals['80'].upper_pct}% · 95% range:{' '}
                {mlForecast.prediction_intervals['95']?.lower_pct}% to{' '}
                {mlForecast.prediction_intervals['95']?.upper_pct}% (from past forecast errors; wide
                because quarterly profit growth is volatile).
              </p>
            )}
          </div>
        ) : (
          <p className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-xl p-3">
            {mlForecast.reason || 'Forecast unavailable.'}
          </p>
        )}
        {mlForecast?.historical_performance && (
          <p className="text-[11px] text-slate-500 mt-3">
            Historical performance (walk-forward, 2022–2025): {mlForecast.historical_performance}
          </p>
        )}
      </div>

      {/* Model Benchmark Comparison Table (FR-032) — real run results only */}
      <div className="clay-card p-6">
        <div className="flex items-center justify-between mb-4">
          <div className="flex items-center gap-2">
            <Award className="w-5 h-5 text-amber-500" />
            <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider">
              Automatic Model Benchmark & Best Selection (FR-032)
            </h3>
          </div>
          <span className="clay-badge bg-emerald-100 text-emerald-800 text-xs">
            Best Selected: {result?.best_model ? String(result.best_model).toUpperCase() : '— run a forecast —'}
          </span>
        </div>
        {!result?.models?.length ? (
          <p className="text-xs text-slate-500">
            No forecast run yet. Results here come only from a real backend run — nothing is pre-filled.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-200 text-slate-400 font-bold uppercase tracking-wider">
                  <th className="pb-2.5">Model</th>
                  <th className="pb-2.5">RMSE</th>
                  <th className="pb-2.5">MAPE (%)</th>
                  <th className="pb-2.5">Holdout points</th>
                  <th className="pb-2.5">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {result.models.map((m: any) => (
                  <tr key={m.model} className={m.is_best ? 'bg-emerald-50/40 font-bold' : ''}>
                    <td className="py-3 text-slate-800">{m.model}{m.is_best ? ' — best' : ''}</td>
                    <td className="py-3 text-slate-700">{m.rmse != null ? Number(m.rmse).toExponential(2) : '—'}</td>
                    <td className="py-3 text-slate-700">{m.mape != null ? `${Number(m.mape).toFixed(1)}%` : '—'}</td>
                    <td className="py-3 text-slate-700">{m.holdout_points ?? '—'}</td>
                    <td className="py-3 text-slate-500">{m.status}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

    </div>
  );
};
