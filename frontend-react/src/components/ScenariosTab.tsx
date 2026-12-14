import React, { useEffect, useState } from 'react';
import { fetchScenarioDetail, fetchScenarioHistory, runScenario, runMonteCarlo } from '../services/api';
import type { MetricShockItem, ScenarioResult } from '../types';
import {
  AlertOctagon,
  Clock,
  FileText,
  GitBranch,
  Play,
  RefreshCw,
  Shield,
  TrendingDown,
  TrendingUp,
} from 'lucide-react';

interface ScenariosTabProps {
  selectedTicker: string;
}

type ScenarioTypeId =
  | 'CURRENCY_FLUCTUATION'
  | 'TARIFF_INCREASE'
  | 'INTEREST_RATE_CHANGE'
  | 'SUPPLY_CHAIN_DISRUPTION'
  | 'MARKET_DOWNTURN';

interface ScenarioHistoryRow {
  run_id: string;
  ticker: string;
  scenario_type: string;
  scenario_name: string;
  parameters: Record<string, any>;
  impacts: Record<string, any>;
  confidence_score: number;
  created_at: string;
  status: string;
}

const SCENARIO_TYPES: Array<{ id: ScenarioTypeId; label: string; fr: string; desc: string }> = [
  { id: 'CURRENCY_FLUCTUATION', label: 'Currency Fluctuations', fr: 'FR-035', desc: 'Exchange rate shifts (FX ± %)' },
  { id: 'TARIFF_INCREASE', label: 'Tariff Increases', fr: 'FR-035', desc: 'Import/export tariff duties shock' },
  { id: 'INTEREST_RATE_CHANGE', label: 'Interest Rate Changes', fr: 'FR-035', desc: 'Central bank rate shifts (bps)' },
  { id: 'SUPPLY_CHAIN_DISRUPTION', label: 'Supply Chain Disruptions', fr: 'FR-035', desc: 'Logistics delay & component shock' },
  { id: 'MARKET_DOWNTURN', label: 'Market Downturns', fr: 'FR-035', desc: 'Macro demand & GDP contraction' },
];

const REGION_OPTIONS = ['China', 'European Union', 'Mexico', 'Canada', 'Taiwan', 'Rest of Asia'];

const SEVERITY_BADGE_STYLES: Record<string, string> = {
  CRITICAL: 'bg-rose-100 text-rose-800 border-rose-300',
  HIGH: 'bg-amber-100 text-amber-800 border-amber-300',
  MODERATE: 'bg-indigo-100 text-indigo-800 border-indigo-300',
  LOW: 'bg-emerald-100 text-emerald-800 border-emerald-300',
};

function formatSignedPct(val?: number | null): string {
  if (val === undefined || val === null || Number.isNaN(val)) return '—';
  return `${val > 0 ? '+' : ''}${val.toFixed(2)}%`;
}

function formatCompactCurrency(val?: number | null, withSign = false): string {
  if (val === undefined || val === null || Number.isNaN(val)) return '—';
  const sign = val < 0 ? '-' : withSign && val > 0 ? '+' : '';
  const abs = Math.abs(val);
  if (abs >= 1e9) return `${sign}$${(abs / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${sign}$${(abs / 1e6).toFixed(2)}M`;
  if (abs >= 1e3) return `${sign}$${(abs / 1e3).toFixed(1)}K`;
  return `${sign}$${abs.toFixed(2)}`;
}

function getImpactTone(val?: number | null): string {
  if (val === undefined || val === null || val === 0) return 'text-slate-700';
  return val > 0 ? 'text-emerald-600' : 'text-rose-600';
}

function renderInlineBold(text: string): React.ReactNode[] {
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  return parts.map((part, idx) => {
    if (part.startsWith('**') && part.endsWith('**')) {
      return (
        <strong key={idx} className="font-bold text-slate-900">
          {part.slice(2, -2)}
        </strong>
      );
    }
    return <React.Fragment key={idx}>{part}</React.Fragment>;
  });
}

export const ScenariosTab: React.FC<ScenariosTabProps> = ({ selectedTicker }) => {
  const [scenarioType, setScenarioType] = useState<ScenarioTypeId>('CURRENCY_FLUCTUATION');

  // Currency Fluctuation parameters
  const [currencyPair, setCurrencyPair] = useState('USD/EUR');
  const [currencyChangePct, setCurrencyChangePct] = useState(-10);
  const [foreignExposurePct, setForeignExposurePct] = useState(45);

  // Tariff Increase parameters
  const [affectedRegions, setAffectedRegions] = useState<string[]>(['China', 'European Union']);
  const [tariffRatePct, setTariffRatePct] = useState(15);
  const [costPassThroughPct, setCostPassThroughPct] = useState(35);

  // Interest Rate Change parameters
  const [rateChangeBps, setRateChangeBps] = useState(150);
  const [floatingDebtPct, setFloatingDebtPct] = useState(35);

  // Supply Chain Disruption parameters
  const [supplySeverity, setSupplySeverity] = useState('HIGH');
  const [durationMonths, setDurationMonths] = useState(6);
  const [componentAffected, setComponentAffected] = useState('Semiconductors & Critical Hardware');

  // Market Downturn parameters
  const [downturnSeverityPct, setDownturnSeverityPct] = useState(-15);
  const [elasticityMultiplier, setElasticityMultiplier] = useState(1.25);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ScenarioResult | null>(null);
  const [history, setHistory] = useState<ScenarioHistoryRow[]>([]);

  const loadHistory = async (ticker: string) => {
    try {
      const items = await fetchScenarioHistory(ticker);
      setHistory(Array.isArray(items) ? items : []);
    } catch {
      setHistory([]);
    }
  };

  useEffect(() => {
    setResult(null);
    setError(null);
    if (selectedTicker) {
      loadHistory(selectedTicker);
    }
  }, [selectedTicker]);

  const toggleRegion = (region: string) => {
    setAffectedRegions((prev) => {
      if (prev.includes(region)) {
        return prev.length > 1 ? prev.filter((r) => r !== region) : prev;
      }
      return [...prev, region];
    });
  };

  const buildScenarioParameters = (): Record<string, any> => {
    switch (scenarioType) {
      case 'CURRENCY_FLUCTUATION':
        return {
          currency_pair: currencyPair,
          change_pct: Number(currencyChangePct),
          foreign_revenue_exposure_pct: Number(foreignExposurePct),
        };
      case 'TARIFF_INCREASE':
        return {
          affected_regions: affectedRegions,
          tariff_rate_pct: Number(tariffRatePct),
          cost_pass_through_pct: Number(costPassThroughPct),
        };
      case 'INTEREST_RATE_CHANGE':
        return {
          rate_change_bps: Number(rateChangeBps),
          floating_debt_pct: Number(floatingDebtPct),
        };
      case 'SUPPLY_CHAIN_DISRUPTION':
        return {
          severity: supplySeverity,
          duration_months: Number(durationMonths),
          component_affected: componentAffected.trim() || 'Semiconductors & Critical Hardware',
        };
      case 'MARKET_DOWNTURN':
        return {
          downturn_severity_pct: Number(downturnSeverityPct),
          elasticity_multiplier: Number(elasticityMultiplier),
        };
    }
  };

  const handleSimulate = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);

    try {
      const parameters = buildScenarioParameters();
      const res: ScenarioResult = await runScenario({
        ticker: selectedTicker,
        scenario_type: scenarioType,
        parameters,
      });
      setResult(res);
      await loadHistory(selectedTicker);
    } catch (err: any) {
      const detail =
        err?.response?.data?.detail ||
        err?.message ||
        `Failed to run scenario simulation for ${selectedTicker}.`;
      setError(detail);
      setResult(null);
    } finally {
      setLoading(false);
    }
  };

  const handleInspectHistoryRun = async (runId: string) => {
    setLoading(true);
    setError(null);
    try {
      const detail: ScenarioResult = await fetchScenarioDetail(runId);
      setResult(detail);
    } catch (err: any) {
      setError(err?.response?.data?.detail || 'Failed to load scenario run details.');
    } finally {
      setLoading(false);
    }
  };

  const impactCards: Array<{ label: string; item?: MetricShockItem; isEps?: boolean }> = result
    ? [
        { label: 'Revenue Impact', item: result.impacts.revenue },
        { label: 'EBITDA Impact', item: result.impacts.ebitda },
        { label: 'Operating Cash Flow', item: result.impacts.operating_cash_flow },
        { label: 'Net Profit Shift', item: result.impacts.net_profit },
        { label: 'Free Cash Flow', item: result.impacts.free_cash_flow },
        { label: 'Diluted EPS Shift', item: result.impacts.eps, isEps: true },
      ]
    : [];

  const [mcResult, setMcResult] = useState<any>(null);
  const [mcLoading, setMcLoading] = useState(false);
  const [mcShock, setMcShock] = useState(0);
  const handleMonteCarlo = async () => {
    setMcLoading(true);
    try {
      setMcResult(await runMonteCarlo({ ticker: selectedTicker, quarters: 12, paths: 10000, shock_revenue_pct: mcShock }));
    } catch {
      setMcResult(null);
    } finally {
      setMcLoading(false);
    }
  };
  const severityBadgeClass =
    SEVERITY_BADGE_STYLES[result?.impacts?.overall_impact_severity || 'MODERATE'] ||
    SEVERITY_BADGE_STYLES.MODERATE;

  return (
    <div className="space-y-8 p-8 max-w-6xl mx-auto">
      <div className="clay-card p-6 flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-rose-100 text-rose-700 flex items-center justify-center">
            <GitBranch className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-xl font-black text-slate-800">What-If Scenario & Shock Engine (FR-034–036)</h2>
            <p className="text-xs text-slate-500">
              Simulate 5 macro shocks: Currency, Tariffs, Interest Rates, Supply Chain, and Market Downturns with LLM narrative impact.
            </p>
          </div>
        </div>

        <span className="clay-badge bg-rose-100 text-rose-800 text-xs">
          Target: {selectedTicker}
        </span>
      </div>


      {/* Monte Carlo simulation (Phase 5) */}
      <div className="clay-card p-6">
        <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider mb-3">
          Monte Carlo Simulation — {selectedTicker} (12 quarters, 10,000 paths)
        </h3>
        <div className="flex flex-wrap items-center gap-3 mb-3">
          <label className="text-xs text-slate-600">
            Revenue shock % (first year):
            <input
              type="number"
              value={mcShock}
              onChange={(e) => setMcShock(Number(e.target.value))}
              className="ml-2 w-24 rounded-lg border border-slate-200 px-2 py-1 text-xs"
            />
          </label>
          <button
            type="button"
            onClick={handleMonteCarlo}
            disabled={mcLoading}
            className="clay-btn clay-btn-primary py-2 px-4 text-xs font-bold"
          >
            {mcLoading ? 'Simulating…' : 'Run Monte Carlo'}
          </button>
        </div>
        {mcResult?.available ? (
          <div className="text-xs text-slate-700 space-y-2">
            <p>
              Final quarterly revenue percentiles: p5 {formatCompactCurrency(mcResult.final_revenue_percentiles.p5)} ·
              p25 {formatCompactCurrency(mcResult.final_revenue_percentiles.p25)} ·
              p50 {formatCompactCurrency(mcResult.final_revenue_percentiles.p50)} ·
              p75 {formatCompactCurrency(mcResult.final_revenue_percentiles.p75)} ·
              p95 {formatCompactCurrency(mcResult.final_revenue_percentiles.p95)}
            </p>
            <p>
              Probability revenue ends below start: {(mcResult.probability_revenue_below_start * 100).toFixed(1)}%.
              Parameters: mean growth {(mcResult.parameters.mean_quarterly_growth * 100).toFixed(2)}%/qtr,
              volatility {(mcResult.parameters.growth_std * 100).toFixed(1)}% ({mcResult.parameters.source}).
            </p>
            <p className="text-[11px] text-slate-500">{mcResult.note}</p>
          </div>
        ) : (
          <p className="text-xs text-slate-500">
            {mcResult?.reason || 'Run the simulation to see the distribution of outcomes under stated assumptions — not a forecast.'}
          </p>
        )}
      </div>

      {/* Scenario Type Selection */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3.5">
        {SCENARIO_TYPES.map((st) => (
          <button
            key={st.id}
            type="button"
            onClick={() => {
              setScenarioType(st.id);
              setError(null);
            }}
            className={`p-4 rounded-2xl text-left border transition-all cursor-pointer ${
              scenarioType === st.id
                ? 'bg-rose-50 border-rose-300 shadow-md ring-2 ring-rose-400'
                : 'clay-card hover:border-slate-300'
            }`}
          >
            <div className="flex justify-between items-center mb-1">
              <span className="text-[10px] font-bold px-1.5 py-0.5 rounded-full bg-rose-200 text-rose-800">
                {st.fr}
              </span>
            </div>
            <h3 className="text-xs font-black text-slate-800 mt-2">{st.label}</h3>
            <p className="text-[10px] text-slate-500 mt-1 leading-snug">{st.desc}</p>
          </button>
        ))}
      </div>

      {/* Scenario-Specific Parameters Form */}
      <div className="clay-card p-6">
        <form onSubmit={handleSimulate} className="space-y-6">
          {scenarioType === 'CURRENCY_FLUCTUATION' && (
            <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
              <div>
                <label className="block text-xs font-bold text-slate-600 mb-1.5">Currency Pair</label>
                <select
                  value={currencyPair}
                  onChange={(e) => setCurrencyPair(e.target.value)}
                  className="w-full clay-input font-bold"
                >
                  <option value="USD/EUR">USD / EUR (Eurozone)</option>
                  <option value="EUR/USD">EUR / USD (Euro vs Dollar)</option>
                  <option value="USD/CNY">USD / CNY (China)</option>
                  <option value="USD/JPY">USD / JPY (Japan)</option>
                  <option value="USD/GBP">USD / GBP (United Kingdom)</option>
                </select>
              </div>

              <div>
                <label className="block text-xs font-bold text-slate-600 mb-1.5">
                  Currency Shift (% Change)
                </label>
                <div className="flex items-center gap-3">
                  <input
                    type="range"
                    min="-50"
                    max="50"
                    step="0.5"
                    value={currencyChangePct}
                    onChange={(e) => setCurrencyChangePct(Number(e.target.value))}
                    className="w-full accent-rose-600"
                  />
                  <span className="clay-badge bg-rose-100 text-rose-800 text-sm font-black w-20 justify-center shrink-0">
                    {currencyChangePct > 0 ? `+${currencyChangePct}%` : `${currencyChangePct}%`}
                  </span>
                </div>
                <p className="text-[10px] text-slate-400 mt-1">-50% depreciation to +50% appreciation</p>
              </div>

              <div>
                <label className="block text-xs font-bold text-slate-600 mb-1.5">
                  Foreign Revenue Exposure (%)
                </label>
                <div className="flex items-center gap-3">
                  <input
                    type="range"
                    min="0"
                    max="100"
                    step="1"
                    value={foreignExposurePct}
                    onChange={(e) => setForeignExposurePct(Number(e.target.value))}
                    className="w-full accent-rose-600"
                  />
                  <span className="clay-badge bg-slate-100 text-slate-800 text-sm font-black w-20 justify-center shrink-0">
                    {foreignExposurePct}%
                  </span>
                </div>
                <p className="text-[10px] text-slate-400 mt-1">Share of revenue earned internationally</p>
              </div>
            </div>
          )}

          {scenarioType === 'TARIFF_INCREASE' && (
            <div className="space-y-5">
              <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                <div>
                  <label className="block text-xs font-bold text-slate-600 mb-1.5">
                    Incremental Tariff Rate (%)
                  </label>
                  <div className="flex items-center gap-3">
                    <input
                      type="range"
                      min="0"
                      max="60"
                      step="1"
                      value={tariffRatePct}
                      onChange={(e) => setTariffRatePct(Number(e.target.value))}
                      className="w-full accent-rose-600"
                    />
                    <span className="clay-badge bg-rose-100 text-rose-800 text-sm font-black w-20 justify-center shrink-0">
                      {tariffRatePct}%
                    </span>
                  </div>
                  <p className="text-[10px] text-slate-400 mt-1">Adjust tariff rate from 0% to 60%</p>
                </div>

                <div>
                  <label className="block text-xs font-bold text-slate-600 mb-1.5">
                    Cost Pass-Through to Customers (%)
                  </label>
                  <div className="flex items-center gap-3">
                    <input
                      type="range"
                      min="0"
                      max="100"
                      step="5"
                      value={costPassThroughPct}
                      onChange={(e) => setCostPassThroughPct(Number(e.target.value))}
                      className="w-full accent-rose-600"
                    />
                    <span className="clay-badge bg-slate-100 text-slate-800 text-sm font-black w-20 justify-center shrink-0">
                      {costPassThroughPct}%
                    </span>
                  </div>
                  <p className="text-[10px] text-slate-400 mt-1">0% fully absorbed vs 100% passed through</p>
                </div>
              </div>

              <div>
                <label className="block text-xs font-bold text-slate-600 mb-2">Affected Regions</label>
                <div className="flex flex-wrap gap-2">
                  {REGION_OPTIONS.map((region) => {
                    const active = affectedRegions.includes(region);
                    return (
                      <button
                        key={region}
                        type="button"
                        onClick={() => toggleRegion(region)}
                        className={`px-3 py-1.5 rounded-full text-xs font-bold border transition-all cursor-pointer ${
                          active
                            ? 'bg-rose-600 text-white border-rose-600 shadow-sm'
                            : 'bg-white/70 text-slate-600 border-slate-200 hover:border-slate-300'
                        }`}
                      >
                        {region}
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>
          )}

          {scenarioType === 'INTEREST_RATE_CHANGE' && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
              <div>
                <label className="block text-xs font-bold text-slate-600 mb-1.5">
                  Policy Rate Adjustment (bps)
                </label>
                <div className="flex items-center gap-3">
                  <input
                    type="range"
                    min="-500"
                    max="500"
                    step="25"
                    value={rateChangeBps}
                    onChange={(e) => setRateChangeBps(Number(e.target.value))}
                    className="w-full accent-rose-600"
                  />
                  <span className="clay-badge bg-rose-100 text-rose-800 text-sm font-black w-24 justify-center shrink-0">
                    {rateChangeBps > 0 ? `+${rateChangeBps}` : rateChangeBps} bps
                  </span>
                </div>
                <p className="text-[10px] text-slate-400 mt-1">+100 bps = +1.00% hike; negative = rate cut</p>
              </div>

              <div>
                <label className="block text-xs font-bold text-slate-600 mb-1.5">
                  Floating / Short-Dated Debt Share (%)
                </label>
                <div className="flex items-center gap-3">
                  <input
                    type="range"
                    min="0"
                    max="100"
                    step="5"
                    value={floatingDebtPct}
                    onChange={(e) => setFloatingDebtPct(Number(e.target.value))}
                    className="w-full accent-rose-600"
                  />
                  <span className="clay-badge bg-slate-100 text-slate-800 text-sm font-black w-20 justify-center shrink-0">
                    {floatingDebtPct}%
                  </span>
                </div>
                <p className="text-[10px] text-slate-400 mt-1">Portion of total debt exposed to repricing</p>
              </div>
            </div>
          )}

          {scenarioType === 'SUPPLY_CHAIN_DISRUPTION' && (
            <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
              <div>
                <label className="block text-xs font-bold text-slate-600 mb-1.5">Disruption Severity</label>
                <select
                  value={supplySeverity}
                  onChange={(e) => setSupplySeverity(e.target.value)}
                  className="w-full clay-input font-bold"
                >
                  <option value="LOW">LOW (Minor Port Delay)</option>
                  <option value="MEDIUM">MEDIUM (Regional Bottleneck)</option>
                  <option value="HIGH">HIGH (Tier-1 Component Shortage)</option>
                  <option value="CRITICAL">CRITICAL (Multi-Route Closure)</option>
                </select>
              </div>

              <div>
                <label className="block text-xs font-bold text-slate-600 mb-1.5">
                  Disruption Duration (Months)
                </label>
                <div className="flex items-center gap-3">
                  <input
                    type="range"
                    min="1"
                    max="24"
                    step="1"
                    value={durationMonths}
                    onChange={(e) => setDurationMonths(Number(e.target.value))}
                    className="w-full accent-rose-600"
                  />
                  <span className="clay-badge bg-rose-100 text-rose-800 text-sm font-black w-20 justify-center shrink-0">
                    {durationMonths} mo
                  </span>
                </div>
                <p className="text-[10px] text-slate-400 mt-1">Expected duration from 1 to 24 months</p>
              </div>

              <div>
                <label className="block text-xs font-bold text-slate-600 mb-1.5">Affected Input / Component</label>
                <input
                  type="text"
                  value={componentAffected}
                  onChange={(e) => setComponentAffected(e.target.value)}
                  placeholder="e.g. Semiconductors & Critical Hardware"
                  className="w-full clay-input text-xs font-semibold"
                />
              </div>
            </div>
          )}

          {scenarioType === 'MARKET_DOWNTURN' && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
              <div>
                <label className="block text-xs font-bold text-slate-600 mb-1.5">
                  Macro Market / GDP Contraction (%)
                </label>
                <div className="flex items-center gap-3">
                  <input
                    type="range"
                    min="-50"
                    max="-2"
                    step="1"
                    value={downturnSeverityPct}
                    onChange={(e) => setDownturnSeverityPct(Number(e.target.value))}
                    className="w-full accent-rose-600"
                  />
                  <span className="clay-badge bg-rose-100 text-rose-800 text-sm font-black w-20 justify-center shrink-0">
                    {downturnSeverityPct}%
                  </span>
                </div>
                <p className="text-[10px] text-slate-400 mt-1">Contraction severity from -2% to -50%</p>
              </div>

              <div>
                <label className="block text-xs font-bold text-slate-600 mb-1.5">
                  Revenue Sensitivity Beta (Elasticity)
                </label>
                <div className="flex items-center gap-3">
                  <input
                    type="range"
                    min="0.5"
                    max="2.5"
                    step="0.05"
                    value={elasticityMultiplier}
                    onChange={(e) => setElasticityMultiplier(Number(e.target.value))}
                    className="w-full accent-rose-600"
                  />
                  <span className="clay-badge bg-slate-100 text-slate-800 text-sm font-black w-20 justify-center shrink-0">
                    {elasticityMultiplier.toFixed(2)}x
                  </span>
                </div>
                <p className="text-[10px] text-slate-400 mt-1">Company revenue beta relative to macro downturn</p>
              </div>
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="w-full clay-btn clay-btn-danger py-3 font-bold text-sm"
          >
            {loading ? (
              <>
                <RefreshCw className="w-4 h-4 animate-spin" /> Simulating Macro Shocks...
              </>
            ) : (
              <>
                <Play className="w-4 h-4" /> Execute What-If Simulation (FR-034 & FR-036)
              </>
            )}
          </button>
        </form>
      </div>

      {/* Error Alert */}
      {error && (
        <div className="clay-card p-4 bg-rose-50 border border-rose-200 flex items-start gap-3">
          <AlertOctagon className="w-5 h-5 text-rose-600 shrink-0 mt-0.5" />
          <div>
            <h4 className="text-xs font-black text-rose-900 uppercase">Simulation Failed</h4>
            <p className="text-xs text-rose-700 mt-0.5">{error}</p>
          </div>
        </div>
      )}

      {/* Results Display */}
      {result && (
        <div className="space-y-6">
          {/* Quantitative Impact Meter */}
          <div className="clay-card p-6">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 mb-4">
              <div>
                <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider flex items-center gap-2">
                  {(result.impacts.revenue?.change_pct ?? 0) >= 0 ? (
                    <TrendingUp className="w-4 h-4 text-emerald-600" />
                  ) : (
                    <TrendingDown className="w-4 h-4 text-rose-600" />
                  )}
                  Estimated Financial Impact Under Stress (FR-036) — {result.ticker}
                </h3>
                <p className="text-[11px] text-slate-500 mt-0.5">
                  {result.scenario_name} · Baseline Fiscal Period: {result.baseline?.fiscal_period || 'Latest'} · Run ID: {result.run_id}
                </p>
              </div>

              <div className="flex items-center gap-2">
                <span className={`text-[11px] font-black px-3 py-1 rounded-full border ${severityBadgeClass}`}>
                  SEVERITY: {result.impacts.overall_impact_severity}
                </span>
                <span className="clay-badge bg-slate-100 text-slate-700 text-[11px]">
                  Confidence: {result.confidence_score?.toFixed(0)}%
                </span>
              </div>
            </div>

            {/* Active Applied Parameters */}
            <div className="flex flex-wrap gap-2 mb-5">
              {Object.entries(result.parameters || {}).map(([key, value]) => (
                <span
                  key={key}
                  className="text-[11px] font-semibold px-2.5 py-1 rounded-lg bg-slate-100 text-slate-700 border border-slate-200"
                >
                  {key}: <strong className="text-slate-900">{Array.isArray(value) ? value.join(', ') : String(value)}</strong>
                </span>
              ))}
            </div>

            <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3.5">
              {impactCards.map(({ label, item, isEps }) => (
                <div key={label} className="clay-card-inset p-4 text-center">
                  <p className="text-[10px] font-bold text-slate-500 uppercase">{label}</p>
                  <h4 className={`text-xl font-black mt-1 ${getImpactTone(item?.change_pct)}`}>
                    {formatSignedPct(item?.change_pct)}
                  </h4>
                  {item && (
                    <p className="text-[10px] text-slate-500 mt-1.5 font-medium">
                      {isEps
                        ? `Δ $${item.delta >= 0 ? '+' : ''}${item.delta.toFixed(2)} → $${item.post_scenario.toFixed(2)}`
                        : `Δ ${formatCompactCurrency(item.delta, true)}`}
                    </p>
                  )}
                </div>
              ))}
            </div>
          </div>

          {/* LangChain Narrative Justification */}
          <div className="clay-card p-6 bg-gradient-to-br from-rose-50/30 to-white border-l-4 border-rose-500">
            <h3 className="text-sm font-bold text-slate-800 uppercase tracking-wider mb-3 flex items-center gap-2">
              <FileText className="w-4 h-4 text-rose-600" />
              LangChain Executive Narrative & Impact Analysis
            </h3>
            <div className="space-y-3 text-xs text-slate-700 leading-relaxed">
              {(result.narrative_analysis || '')
                .split(/\n{2,}/)
                .filter((b) => b.trim())
                .map((block, idx) => {
                  const trimmed = block.trim();
                  if (trimmed.startsWith('### ')) {
                    return (
                      <h4 key={idx} className="text-sm font-black text-slate-900">
                        {trimmed.replace(/^###\s+/, '')}
                      </h4>
                    );
                  }
                  return (
                    <p key={idx} className="whitespace-pre-line font-medium">
                      {renderInlineBold(trimmed)}
                    </p>
                  );
                })}
            </div>
          </div>

          {/* Strategic Risk Mitigations */}
          {result.risk_mitigations && result.risk_mitigations.length > 0 && (
            <div className="clay-card p-6">
              <h3 className="text-sm font-bold text-slate-800 uppercase tracking-wider mb-4 flex items-center gap-2">
                <Shield className="w-4 h-4 text-indigo-600" />
                Actionable Risk Mitigation Playbook
              </h3>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                {result.risk_mitigations.map((m, idx) => (
                  <div key={idx} className="clay-card-inset p-4">
                    <span className="text-[10px] font-black uppercase px-2 py-0.5 rounded-full bg-indigo-100 text-indigo-800">
                      {m.horizon}
                    </span>
                    <p className="text-xs text-slate-700 font-medium mt-2 leading-relaxed">{m.action}</p>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* Scenario Run History */}
      {history.length > 0 && (
        <div className="clay-card p-6">
          <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider mb-4 flex items-center gap-2">
            <Clock className="w-4 h-4 text-slate-500" />
            Recent Simulations for {selectedTicker}
          </h3>
          <div className="space-y-2.5">
            {history.slice(0, 6).map((item) => {
              const revPct = item.impacts?.revenue?.change_pct;
              const npPct = item.impacts?.net_profit?.change_pct;
              return (
                <button
                  key={item.run_id}
                  type="button"
                  onClick={() => handleInspectHistoryRun(item.run_id)}
                  className="w-full text-left p-3.5 rounded-xl bg-white/70 hover:bg-white border border-slate-200/80 transition-all flex flex-col sm:flex-row sm:items-center justify-between gap-2 cursor-pointer"
                >
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="text-xs font-black text-slate-800">{item.scenario_name}</span>
                      <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-slate-100 text-slate-600">
                        {item.impacts?.overall_impact_severity || 'LOGGED'}
                      </span>
                    </div>
                    <p className="text-[10px] text-slate-500 mt-0.5">
                      {new Date(item.created_at).toLocaleString()} · {Object.entries(item.parameters || {}).map(([k, v]) => `${k}=${Array.isArray(v) ? v.join('/') : v}`).join(' · ')}
                    </p>
                  </div>
                  <div className="flex items-center gap-4 text-xs font-black shrink-0">
                    <span className={getImpactTone(revPct)}>Rev: {formatSignedPct(revPct)}</span>
                    <span className={getImpactTone(npPct)}>Net Profit: {formatSignedPct(npPct)}</span>
                  </div>
                </button>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
};
