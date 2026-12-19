import React, { useState } from 'react';
import { explainPrediction, explainRecommendation, fetchTraceability } from '../services/api';
import {
  HelpCircle,
  Play,
  RefreshCw,
  BarChart2,
  FileText,
  Key,
  ShieldCheck,
  AlertCircle
} from 'lucide-react';
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer
} from 'recharts';

interface ExplainabilityTabProps {
  selectedTicker: string;
}

export const ExplainabilityTab: React.FC<ExplainabilityTabProps> = ({ selectedTicker }) => {
  const [targetType, setTargetType] = useState('REVENUE');
  const [loading, setLoading] = useState(false);
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);

  const handleCompute = async () => {
    setLoading(true);
    setError(null);
    try {
      const [pRes, rRes, tRes] = await Promise.all([
        explainPrediction({ ticker: selectedTicker, forecast_type: targetType.toUpperCase(), horizon: 'ANNUAL' }),
        explainRecommendation({ ticker: selectedTicker, forecast_type: targetType.toUpperCase(), horizon: 'ANNUAL' }).catch(() => null),
        fetchTraceability(selectedTicker),
      ]);
      setData({
        feature_importance: (pRes?.feature_importance || []).map((f: any) => ({
          ...f,
          featureLabel: f.display_name || f.feature,
          importanceVal: f.absolute_importance ?? Math.abs(Number(f.shap_value ?? 0)),
        })),
        key_drivers: rRes?.key_drivers || pRes?.key_drivers || [],
        traceability_sources: tRes?.citations || pRes?.traceability_sources || [],
        model_explained: pRes?.top_driver ? `${pRes.forecast_type} (Top: ${pRes.top_driver})` : pRes?.forecast_type,
        narrative: pRes?.narrative_explanation,
      });
    } catch (err: any) {
      setData(null);
      setError(err?.response?.data?.detail || err?.message || 'Explainability request failed.');
    } finally {
      setLoading(false);
    }
  };

  const featureData = data?.feature_importance || [];
  const drivers = data?.key_drivers || [];
  const sources = data?.traceability_sources || [];

  return (
    <div className="space-y-8 p-8 max-w-6xl mx-auto">
      <div className="clay-card p-6 flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-emerald-100 text-emerald-700 flex items-center justify-center">
            <HelpCircle className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-xl font-black text-slate-800">Explainable AI & SHAP Attribution</h2>
            <p className="text-xs text-slate-500">
              SHAP TreeExplainer & LinearExplainer feature importance, decision driver attribution, and source document SHA-256 traceability ({selectedTicker}).
            </p>
          </div>
        </div>

        <div className="flex items-center gap-3">
          <select
            value={targetType}
            onChange={(e) => setTargetType(e.target.value)}
            className="clay-input py-2 px-3 text-xs font-bold"
          >
            <option value="REVENUE">Revenue</option>
            <option value="EBITDA">EBITDA</option>
            <option value="PROFIT">Net Profit</option>
            <option value="CASH_FLOW">Cash Flow</option>
          </select>
          <button
            onClick={handleCompute}
            disabled={loading}
            className="clay-btn clay-btn-primary py-2 px-4 text-xs font-bold"
          >
            {loading ? (
              <>
                <RefreshCw className="w-3.5 h-3.5 animate-spin" /> Computing SHAP Values...
              </>
            ) : (
              <>
                <Play className="w-3.5 h-3.5" /> Compute SHAP Attribution
              </>
            )}
          </button>
        </div>
      </div>

      {error && (
        <div className="clay-card p-4 flex items-center gap-2 text-xs text-rose-700">
          <AlertCircle className="w-4 h-4 shrink-0" /> {error}
        </div>
      )}

      {/* SHAP Feature Importance Bar Chart */}
      <div className="clay-card p-6">
        <div className="flex items-center justify-between mb-4">
          <div className="flex items-center gap-2">
            <BarChart2 className="w-4 h-4 text-emerald-600" />
            <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider">
              SHAP Global Feature Importance (|SHAP Value|)
            </h3>
          </div>
          <span className="clay-badge bg-emerald-100 text-emerald-800 text-xs">
            Model: {data?.model_explained || 'Not computed yet'}
          </span>
        </div>

        <div className="h-64 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={featureData} layout="vertical" margin={{ top: 10, right: 30, left: 130, bottom: 5 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis type="number" stroke="#94a3b8" fontSize={12} tickLine={false} />
              <YAxis dataKey="featureLabel" type="category" stroke="#64748b" fontSize={11} tickLine={false} width={120} />
              <Tooltip
                contentStyle={{
                  backgroundColor: '#ffffff',
                  borderRadius: '16px',
                  boxShadow: '0 10px 25px rgba(0,0,0,0.1)',
                  border: 'none',
                  fontWeight: 'bold',
                }}
              />
              <Bar dataKey="importanceVal" fill="#10b981" radius={[0, 8, 8, 0]} name="|SHAP Value|" />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>

      {/* Key Drivers Influencing Decision */}
      <div className="clay-card p-6">
        <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider mb-4">
          Key Drivers Influencing Forecast & Recommendations
        </h3>

        {drivers.length === 0 ? (
          <p className="text-xs text-slate-500">Click Compute SHAP Attribution to load decision drivers.</p>
        ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {drivers.map((d: any, idx: number) => {
            const dirLabel = String(d.directional_weight || d.impact || 'NEUTRAL');
            const isPos = dirLabel.includes('+') || dirLabel.toUpperCase().includes('POS') || dirLabel.toUpperCase().includes('FAVOR');
            return (
              <div key={idx} className="clay-card-inset p-4 space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <h4 className="text-xs font-bold text-slate-800">{d.key_driver || d.name}</h4>
                  <span
                    className={`clay-badge text-[10px] ${
                      isPos ? 'bg-emerald-100 text-emerald-800' : 'bg-rose-100 text-rose-800'
                    }`}
                  >
                    {dirLabel} {d.weight_pct != null ? `(${d.weight_pct}%)` : ''}
                  </span>
                </div>
                <p className="text-xs text-slate-500 leading-snug">{d.rationale || d.desc}</p>
              </div>
            );
          })}
        </div>
        )}
      </div>

      {/* Traceability to Source Documents */}
      <div className="clay-card p-6">
        <div className="flex items-center justify-between mb-4">
          <div className="flex items-center gap-2">
            <ShieldCheck className="w-4 h-4 text-indigo-600" />
            <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider">
              Document Traceability & Cryptographic Audit Trail
            </h3>
          </div>
          <span className="clay-badge bg-indigo-100 text-indigo-800 text-[10px]">
            SHA-256 Citations Active
          </span>
        </div>

        <div className="space-y-4">
          {sources.length === 0 ? (
            <p className="text-xs text-slate-500">No traceability citations loaded yet.</p>
          ) : (
            sources.map((s: any, idx: number) => (
              <div key={idx} className="p-4 rounded-2xl bg-white/70 border border-slate-200/80 space-y-2">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2 font-bold text-xs text-slate-800">
                    <FileText className="w-4 h-4 text-indigo-500" />
                    <span>{s.document_title || s.document_name}</span>
                  </div>
                  <span className="clay-badge bg-emerald-50 text-emerald-700 border border-emerald-200 text-[10px]">
                    Attribution: {s.attribution_weight != null
                      ? `${(Number(s.attribution_weight) * 100).toFixed(0)}%`
                      : s.relevance_score != null
                      ? `${(Number(s.relevance_score) * 100).toFixed(0)}%`
                      : 'N/A'}
                  </span>
                </div>

                <p className="text-xs text-slate-700 italic bg-slate-50 p-3 rounded-xl border border-slate-200/60">
                  "{s.excerpt || s.snippet}"
                </p>

                <div className="flex items-center gap-1.5 text-[10px] text-slate-400 font-mono">
                  <Key className="w-3 h-3 text-slate-400 shrink-0" />
                  <span className="truncate">Source Hash: {s.sha256_hash || s.file_hash || 'Not provided'}</span>
                </div>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
};
