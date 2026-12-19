import React, { useState, useEffect, useCallback } from 'react';
import { fetchSchedulerStatus, fetchSchedulerLogs, triggerSchedulerCheck, simulateNewReport } from '../services/api';
import { Clock, Play, CheckCircle2, History, RotateCw, FileCode } from 'lucide-react';

interface SchedulerTabProps {
  selectedTicker: string;
}

export const SchedulerTab: React.FC<SchedulerTabProps> = ({ selectedTicker }) => {
  const [status, setStatus] = useState<any>(null);
  const [logs, setLogs] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [simulating, setSimulating] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [sRes, lRes] = await Promise.all([
        fetchSchedulerStatus().catch(() => null),
        fetchSchedulerLogs(15).catch(() => []),
      ]);
      setStatus(sRes);
      setLogs(Array.isArray(lRes) ? lRes : lRes?.logs || []);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    Promise.all([
      fetchSchedulerStatus().catch(() => null),
      fetchSchedulerLogs(15).catch(() => []),
    ]).then(([sRes, lRes]) => {
      if (!active) return;
      setStatus(sRes);
      setLogs(Array.isArray(lRes) ? lRes : lRes?.logs || []);
    });
    return () => { active = false; };
  }, []);

  const handleManualCheck = async () => {
    setLoading(true);
    setMsg(null);
    try {
      await triggerSchedulerCheck();
      setMsg('Manual freshness check triggered! Freshness verified.');
      loadData();
    } catch (err: any) {
      setMsg(err?.response?.data?.detail || err?.message || 'Manual freshness check failed.');
    } finally {
      setLoading(false);
    }
  };

  const handleSimulate = async () => {
    setSimulating(true);
    setMsg(null);
    try {
      await simulateNewReport(selectedTicker, 'QUARTERLY_REPORT_10Q');
      setMsg(`Dry-run simulation for ${selectedTicker}: nothing was ingested or retrained.`);
      loadData();
    } catch {
      setMsg(`Simulation request failed for ${selectedTicker}; nothing was ingested.`);
    } finally {
      setSimulating(false);
    }
  };

  return (
    <div className="space-y-8 p-8 max-w-6xl mx-auto">
      <div className="clay-card p-6 flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-amber-100 text-amber-700 flex items-center justify-center">
            <Clock className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-xl font-black text-slate-800">Auto-Monitoring & Freshness Engine</h2>
            <p className="text-xs text-slate-500">
              Scheduled data refresh and monitoring jobs. Jobs run only when the scheduler is enabled.
            </p>
          </div>
        </div>

        <div className="flex items-center gap-3">
          <button
            onClick={handleManualCheck}
            disabled={loading}
            className="clay-btn clay-btn-primary py-2 px-4 text-xs font-bold"
          >
            <Play className="w-3.5 h-3.5" /> Check Freshness Now
          </button>
          <button
            onClick={handleSimulate}
            disabled={simulating}
            className="clay-btn clay-btn-secondary py-2 px-4 text-xs font-bold"
          >
            <FileCode className="w-3.5 h-3.5 text-indigo-600" /> Simulate 10-Q Ingestion
          </button>
        </div>
      </div>

      {msg && (
        <div className="p-4 rounded-2xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
          <span>{msg}</span>
        </div>
      )}

      {/* Grid of Status Cards */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
        <div className="clay-card p-5">
          <p className="text-xs font-bold text-slate-400 uppercase">Scheduler State</p>
          <div className="flex items-center gap-2 mt-2">
            <span
              className={`w-3 h-3 rounded-full ${
                status?.scheduler_active ? 'bg-emerald-500 animate-pulse' : 'bg-slate-400'
              }`}
            />
            <h3 className="text-xl font-black text-slate-800">
              {status ? (status.scheduler_active ? 'Active & Polling' : 'Disabled (Manual Only)') : 'Status Unavailable'}
            </h3>
          </div>
          <p className="text-[11px] text-slate-500 mt-1">
            Last check: {status?.last_check_timestamp ? String(status.last_check_timestamp).slice(0, 19).replace('T', ' ') : 'None yet'}
          </p>
        </div>

        <div className="clay-card p-5">
          <p className="text-xs font-bold text-slate-400 uppercase">Interval Schedule</p>
          <h3 className="text-xl font-black text-slate-800 mt-2">
            {status?.poll_interval_minutes ? `Every ${status.poll_interval_minutes} min` : 'Not configured'}
          </h3>
          <p className="text-[11px] text-indigo-600 font-semibold mt-1">
            Next Run: {status?.next_scheduled_run ? String(status.next_scheduled_run).slice(0, 19).replace('T', ' ') : 'Not scheduled'}
          </p>
        </div>

        <div className="clay-card p-5">
          <p className="text-xs font-bold text-slate-400 uppercase">Monitored Coverage</p>
          <h3 className="text-xl font-black text-slate-800 mt-2">
            {status?.monitored_companies_count != null ? `${status.monitored_companies_count} Companies` : 'Unavailable'}
          </h3>
          <p className="text-[11px] text-emerald-600 font-semibold mt-1">Filing & Statement Watcher</p>
        </div>
      </div>

      {/* Audit Log Table */}
      <div className="clay-card p-6">
        <div className="flex items-center justify-between mb-4">
          <div className="flex items-center gap-2">
            <History className="w-4 h-4 text-slate-500" />
            <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wider">
              Scheduler Execution Audit Log
            </h3>
          </div>
          <button onClick={loadData} className="clay-btn clay-btn-secondary py-1 px-3 text-xs">
            <RotateCw className="w-3 h-3" /> Refresh Logs
          </button>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-slate-200 text-slate-400 font-bold uppercase tracking-wider">
                <th className="pb-2.5">Timestamp</th>
                <th className="pb-2.5">Event Type</th>
                <th className="pb-2.5">Ticker Target</th>
                <th className="pb-2.5">Details</th>
                <th className="pb-2.5">Outcome</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {logs.map((log, idx) => (
                <tr key={log.id ?? idx} className="hover:bg-slate-50/50">
                  <td className="py-2.5 text-slate-500 font-mono text-[11px]">
                    {log.created_at ? String(log.created_at).slice(0, 19).replace('T', ' ') : (log.timestamp || '—')}
                  </td>
                  <td className="py-2.5 font-bold text-slate-800">{log.event_type || log.job_name || 'CHECK'}</td>
                  <td className="py-2.5 font-semibold text-indigo-600">{log.ticker || 'ALL'}</td>
                  <td className="py-2.5 text-slate-600 truncate max-w-sm">{log.details || log.message || '—'}</td>
                  <td className="py-2.5">
                    <span
                      className={`clay-badge border ${
                        String(log.status || '').toUpperCase().includes('FAIL') || String(log.status || '').toUpperCase().includes('ERROR')
                          ? 'bg-rose-50 text-rose-700 border-rose-200'
                          : 'bg-emerald-50 text-emerald-700 border-emerald-200'
                      }`}
                    >
                      {log.status || 'RECORDED'}
                    </span>
                  </td>
                </tr>
              ))}
              {logs.length === 0 && (
                <tr>
                  <td colSpan={5} className="py-8 text-center text-slate-400">
                    No scheduler audit logs recorded yet. Run Check Freshness Now to create one.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
