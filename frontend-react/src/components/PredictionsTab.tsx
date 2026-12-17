import React, { useEffect, useState } from 'react';
import { runPrediction, retrainPredictions, getMlForecast } from '../services/api';
import { LineChart, Play, RefreshCw, Award, CheckCircle, ShieldCheck, TrendingUp } from 'lucide-react';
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

const formatMetricValue = (val: number | null | undefined, isDemand: boolean): string => {
  if (val == null || Number.isNaN(Number(val))) return '—';
  const num = Number(val);
  if (isDemand) return num.toFixed(1);
  const sign = num < 0 ? '-' : '';
  const abs = Math.abs(num);
  if (abs >= 1e9) return `${sign}$${(abs / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${sign}$${(abs / 1e6).toFixed(1)}M`;
  return `${sign}$${abs.toLocaleString(undefined, { maximumFractionDigits: 1 })}`;
};

const toChartScale = (val: number | null | undefined, isDemand: boolean): number | null => {
  if (val == null || Number.isNaN(Number(val))) return null;
  return isDemand ? Number(Number(val).toFixed(2)) : Number((Number(val) / 1e9).toFixed(2));
};

export const PredictionsTab: React.FC<PredictionsTabProps> = ({ selectedTicker }) => {
  const [targetType, setTargetType] = useState('revenue');
  const [horizon, setHorizon] = useState('annual');
  const [loading, setLoading] = useState(false);
  const [retraining, setRetraining] = useState(false);
  const [rawResult, setRawResult] = useState<any>(null);
  const [msgState, setMsgState] = useState<{ ticker: string; text: string } | null>(null);
  const [mlForecast, setMlForecast] = useState<any>(null);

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

  useEffect(() => {
    let cancelled = false;
    getMlForecast(selectedTicker)
      .then((res) => { if (!cancelled) setMlForecast(res); })
      .catch(() => { if (!cancelled) setMlForecast(null); });
    return () => { cancelled = true; };
  }, [selectedTicker]);

  const handleRun = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setMsgState(null);

    try {
      const res = await runPrediction({
        ticker: selectedTicker,
        forecast_type: targetType.toUpperCase(),
        horizon: horizon.toUpperCase(),
      });
      setRawResult(res);
    } catch (err: any) {
      setRawResult(null);
      setMsgState({
        ticker: selectedTicker,
        text: err?.response?.data?.detail || err?.message || 'Prediction failed — insufficient data.',
      });
    } finally {
      setLoading(false);
    }
  };

  const handleRetrain = async () => {
    setRetraining(true);
    try {
      await retrainPredictions(selectedTicker);
      setMsgState({
        ticker: selectedTicker,
        text: `Walk-forward retraining completed across all 5 targets for ${selectedTicker}.`,
      });
    } catch (err: any) {
      setMsgState({
        ticker: selectedTicker,
        text: err?.response?.data?.detail || err?.message || `Retraining failed for ${selectedTicker}.`,
      });
    } finally {
      setRetraining(false);
    }
  };

  const result = rawResult?.ticker === selectedTicker ? rawResult : null;
  const msg = msgState?.ticker === selectedTicker ? msgState.text : null;
  const isDemand = result?.forecast_type === 'DEMAND';
  const bestName = result?.best_model;
  const bestForecasts: any[] = (bestName && result?.forecasts?.[bestName]) || [];

  // Build unified Historical + Forward Trajectory dataset for Recharts.
  const chartData: any[] = [];
  if (result?.historical?.length) {
    result.historical.forEach((h: any, idx: number) => {
      const isLastHist = idx === result.historical.length - 1;
      const scaled = toChartScale(h.value, isDemand);
      chartData.push({
        period: h.period,
        actual: scaled,
        // Stitch forecast line cleanly onto the final actual point without changing stored values.
        forecast: isLastHist ? scaled : null,
        lower95: isLastHist ? scaled : null,
        upper95: isLastHist ? scaled : null,
      });
    });
    bestForecasts.forEach((f: any) => {
      chartData.push({
        period: f.period,
        actual: null,
        forecast: toChartScale(f.value, isDemand),
        lower95: toChartScale(f.lower, isDemand),
        upper95: toChartScale(f.upper, isDemand),
      });
    });
  }

  const lastHistValue = result?.historical?.length
    ? Number(result.historical[result.historical.length - 1].value)
    : null;

  return (
    <div className="space-y-8 p-8 max-w-6xl mx-auto">
      <div className="clay-card p-6 flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-cyan-100 text-cyan-700 flex items-center justify-center">
            <LineChart className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-xl font-black text-slate-800">Predictive Analytics &amp; Forecasting</h2>
            <p className="text-xs text-slate-500">
              5-model walk-forward benchmark (Seasonal-Fourier Ridge, Holt-Winters ETS, Growth GradientBoosting, Damped LogLinear, Trimmed Stacked Ensemble).
            </p>
          </div>
        </div>

        <button
          onClick={handleRetrain}
          disabled={retraining}
          className="clay-btn clay-btn-secondary py-2 px-4 text-xs font-bold"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${retraining ? 'animate-spin' : ''}`} />
          Retrain All Models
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
            <div>
              <label className="block text-xs font-bold text-slate-600 uppercase mb-2">
                1. Target Metric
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

            <div>
              <label className="block text-xs font-bold text-slate-600 uppercase mb-2">
                2. Forecast Horizon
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
                <RefreshCw className="w-4 h-4 animate-spin" /> Running Walk-Forward Cross-Validation Across 5 Models...
              </>
            ) : (
              <>
                <Play className="w-4 h-4" /> Run Multi-Model Forecast ({selectedTicker})
              </>
            )}
          </button>
        </form>
      </div>

      {/* Interactive Forecast Trajectory & Conformal 95% Interval Chart */}
      {chartData.length > 0 && (
        <div className="clay-card p-6 space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider flex items-center gap-2">
                <TrendingUp className="w-4 h-4 text-indigo-600" />
                {selectedTicker} {result.forecast_type} Trajectory ({result.horizon})
              </h3>
              <p className="text-[11px] text-slate-500">
                Historical actuals vs <b>{bestName}</b> forecast with conformal horizon-scaled 95% bounds ({isDemand ? 'Demand Index' : '$ Billions'}).
              </p>
            </div>
            {result.best_mape != null && (
              <span className="text-xs font-bold px-3 py-1 rounded-full bg-indigo-50 text-indigo-700 border border-indigo-200">
                Walk-Forward MAPE: {Number(result.best_mape).toFixed(2)}%
              </span>
            )}
          </div>

          <div className="h-80 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <RechartsLineChart data={chartData} margin={{ top: 10, right: 25, left: 5, bottom: 5 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="period" stroke="#64748b" fontSize={12} tickLine={false} />
                <YAxis stroke="#64748b" fontSize={12} tickLine={false} unit={isDemand ? '' : 'B'} />
                <Tooltip
                  formatter={(value: any) =>
                    value == null ? ['—', ''] : [isDemand ? `${value}` : `$${value}B`, '']
                  }
                />
                <Legend />
                <Line
                  type="monotone"
                  dataKey="actual"
                  stroke="#0f172a"
                  strokeWidth={3}
                  dot={{ r: 4 }}
                  name={`Historical (${isDemand ? 'Index' : '$B'})`}
                />
                <Line
                  type="monotone"
                  dataKey="forecast"
                  stroke="#6366f1"
                  strokeWidth={3}
                  strokeDasharray="6 3"
                  dot={{ r: 5 }}
                  name={`Forecast — ${bestName}`}
                />
                <Line
                  type="monotone"
                  dataKey="upper95"
                  stroke="#10b981"
                  strokeWidth={1.5}
                  strokeDasharray="3 3"
                  dot={false}
                  name="95% Upper Bound"
                />
                <Line
                  type="monotone"
                  dataKey="lower95"
                  stroke="#f43f5e"
                  strokeWidth={1.5}
                  strokeDasharray="3 3"
                  dot={false}
                  name="95% Lower Bound"
                />
              </RechartsLineChart>
            </ResponsiveContainer>
          </div>

          {bestForecasts.length > 0 && (
            <div className="overflow-x-auto pt-2">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-200 text-slate-400 font-bold uppercase text-[10px]">
                    <th className="py-2 pr-3">Forecast Period</th>
                    <th className="py-2 pr-3">Projected Value ({bestName})</th>
                    <th className="py-2 pr-3">95% Lower Bound</th>
                    <th className="py-2 pr-3">95% Upper Bound</th>
                    <th className="py-2">Change vs Last Actual</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {bestForecasts.map((f: any) => {
                    const deltaPct =
                      lastHistValue && lastHistValue !== 0
                        ? ((Number(f.value) - lastHistValue) / Math.abs(lastHistValue)) * 100
                        : null;
                    return (
                      <tr key={f.period}>
                        <td className="py-2 pr-3 font-bold text-slate-800">{f.period}</td>
                        <td className="py-2 pr-3 font-black text-indigo-700">
                          {formatMetricValue(f.value, isDemand)}
                        </td>
                        <td className="py-2 pr-3 text-slate-600">{formatMetricValue(f.lower, isDemand)}</td>
                        <td className="py-2 pr-3 text-slate-600">{formatMetricValue(f.upper, isDemand)}</td>
                        <td className={`py-2 font-bold ${deltaPct != null && deltaPct >= 0 ? 'text-emerald-600' : 'text-rose-600'}`}>
                          {deltaPct != null ? `${deltaPct >= 0 ? '+' : ''}${deltaPct.toFixed(1)}%` : '—'}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* Model Benchmark Comparison Table */}
      <div className="clay-card p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Award className="w-5 h-5 text-amber-500" />
            <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider">
              Walk-Forward Cross-Validation Benchmark &amp; Best Model Selection
            </h3>
          </div>
          <span className="clay-badge bg-emerald-100 text-emerald-800 text-xs">
            Best Selected: {bestName || '— run a forecast —'}
          </span>
        </div>

        {!result?.models?.length ? (
          <p className="text-xs text-slate-500">
            Click <b>Run Multi-Model Forecast</b> above to evaluate all 5 forecasting architectures using expanding-window walk-forward validation.
          </p>
        ) : (
          <div className="space-y-4">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-200 text-slate-400 font-bold uppercase text-[10px] tracking-wider">
                    <th className="pb-2.5 pr-3">Model Architecture</th>
                    <th className="pb-2.5 pr-3">RMSE</th>
                    <th className="pb-2.5 pr-3">MAE</th>
                    <th className="pb-2.5 pr-3">MAPE (%)</th>
                    <th className="pb-2.5 pr-3">Theil U₂</th>
                    <th className="pb-2.5 pr-3">OOS R²</th>
                    <th className="pb-2.5 pr-3">Dir. Acc</th>
                    <th className="pb-2.5 pr-3">Ens. Wt</th>
                    <th className="pb-2.5 pr-3">CV Folds</th>
                    <th className="pb-2.5">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {result.models.map((m: any) => (
                    <tr key={m.model} className={m.is_best ? 'bg-emerald-50/50 font-bold' : ''}>
                      <td className="py-3 pr-3">
                        <div className="text-slate-800 font-bold">
                          {m.model}
                          {m.is_best && (
                            <span className="ml-2 text-[10px] px-2 py-0.5 rounded-full bg-emerald-600 text-white">
                              BEST
                            </span>
                          )}
                        </div>
                        {m.model_family && (
                          <div className="text-[10px] font-normal text-slate-500">{m.model_family}</div>
                        )}
                      </td>
                      <td className="py-3 pr-3 text-slate-700">{formatMetricValue(m.rmse, isDemand)}</td>
                      <td className="py-3 pr-3 text-slate-700">{formatMetricValue(m.mae, isDemand)}</td>
                      <td className="py-3 pr-3 text-slate-800 font-semibold">
                        {m.mape != null ? `${Number(m.mape).toFixed(2)}%` : '—'}
                      </td>
                      <td className="py-3 pr-3">
                        {m.theil_u != null ? (
                          <span
                            className={`px-2 py-0.5 rounded text-[10px] font-bold ${
                              Number(m.theil_u) < 1.0
                                ? 'bg-emerald-100 text-emerald-800'
                                : 'bg-amber-100 text-amber-800'
                            }`}
                          >
                            {Number(m.theil_u).toFixed(2)}
                          </span>
                        ) : (
                          '—'
                        )}
                      </td>
                      <td className="py-3 pr-3 text-slate-700">
                        {m.r2_score != null ? Number(m.r2_score).toFixed(2) : '—'}
                      </td>
                      <td className="py-3 pr-3 text-slate-700">
                        {m.directional_accuracy != null ? `${Number(m.directional_accuracy).toFixed(0)}%` : '—'}
                      </td>
                      <td className="py-3 pr-3 text-slate-600">
                        {m.ensemble_weight != null ? `${(Number(m.ensemble_weight) * 100).toFixed(0)}%` : '—'}
                      </td>
                      <td className="py-3 pr-3 text-slate-700">{m.holdout_points ?? '—'}</td>
                      <td className="py-3 text-emerald-700 font-semibold">{m.status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {result.selection_notes?.length > 0 && (
              <ul className="list-disc pl-5 text-[11px] text-slate-600 space-y-1">
                {result.selection_notes.map((n: string, i: number) => (
                  <li key={i}>{n}</li>
                ))}
              </ul>
            )}

            {result.methodology && (
              <div className="rounded-xl bg-slate-900 text-cyan-300 font-mono text-[11px] p-4 space-y-1 overflow-x-auto">
                <div className="flex items-center gap-1.5 text-white font-sans font-bold text-xs mb-1">
                  <ShieldCheck className="w-4 h-4 text-emerald-400" /> Research Paper Methodology Summary
                </div>
                <p>CV Scheme:   {result.methodology.cv_scheme}</p>
                <p>Stacking:    {result.methodology.ensemble_rule}</p>
                <p>Uncertainty: {result.methodology.uncertainty_band}</p>
                <p>Skill Ratio: {result.methodology.benchmark_ratio}</p>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Phase 1 Cross-Sectional Panel Model (Honest OOD Guard) */}
      <div className="clay-card p-6">
        <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider mb-3">
          Cross-Sectional Panel Profit-Growth Model (OOD Gate) — {selectedTicker}
        </h3>
        {!mlForecast ? (
          <p className="text-xs text-slate-500">ML panel check unavailable (no quarterly statements or offline).</p>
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
                {mlForecast.prediction_intervals['95']?.upper_pct}%
              </p>
            )}
          </div>
        ) : (
          <p className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-xl p-3">
            {mlForecast.reason || 'Panel forecast abstained under OOD safety guard.'}
          </p>
        )}
        {mlForecast?.historical_performance && (
          <p className="text-[11px] text-slate-500 mt-3">
            Historical walk-forward validation (47,692 panel records, 2022–2025): {mlForecast.historical_performance}
          </p>
        )}
      </div>
    </div>
  );
};
