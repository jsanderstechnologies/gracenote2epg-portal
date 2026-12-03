import React, { useEffect, useRef, useState } from 'react';
import {
  Play,
  Square,
  Terminal,
  Trash2,
  RefreshCw,
  CheckCircle2,
  XCircle,
  Loader2,
  Eye,
} from 'lucide-react';
import { api, formatDateTime } from '../api/client';
import type { RunRecord } from '../types';

interface RunsPageProps {
  profileId: string;
  onRunStateChanged: () => void;
  notify: (type: 'success' | 'error' | 'info', text: string) => void;
}

export const RunsPage: React.FC<RunsPageProps> = ({
  profileId,
  onRunStateChanged,
  notify,
}) => {
  const [runs, setRuns] = useState<RunRecord[]>([]);
  const [activeRunId, setActiveRunId] = useState<number | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<number | null>(null);
  const [consoleLines, setConsoleLines] = useState<string[]>([]);
  const [streamStatus, setStreamStatus] = useState<string>('idle');
  const [loading, setLoading] = useState(true);
  const [starting, setStarting] = useState(false);

  // Run overrides
  const [days, setDays] = useState('');
  const [refreshMode, setRefreshMode] = useState<'default' | 'norefresh' | 'custom'>('default');
  const [refreshHours, setRefreshHours] = useState('48');
  const [logLevel, setLogLevel] = useState<'default' | 'debug' | 'warning'>('default');

  const terminalRef = useRef<HTMLDivElement | null>(null);
  const esRef = useRef<EventSource | null>(null);

  const loadRuns = async () => {
    try {
      const res = await api.listRuns(profileId, 50);
      setRuns(res.runs);
      setActiveRunId(res.active_run_id);
      if (res.active_run_id && selectedRunId !== res.active_run_id) {
        setSelectedRunId(res.active_run_id);
      }
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to load runs');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    setSelectedRunId(null);
    setConsoleLines([]);
    setStreamStatus('idle');
    loadRuns();
    return () => {
      esRef.current?.close();
    };
  }, [profileId]);

  useEffect(() => {
    if (!selectedRunId) return;
    esRef.current?.close();
    setConsoleLines([]);
    setStreamStatus('streaming');

    const es = new EventSource(`/api/runs/${selectedRunId}/stream`, { withCredentials: true });
    esRef.current = es;

    es.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type === 'log') {
          setConsoleLines((prev) => {
            const next = [...prev, msg.line];
            return next.length > 5000 ? next.slice(-4000) : next;
          });
        } else if (msg.type === 'done') {
          setStreamStatus(msg.status || 'done');
          es.close();
          loadRuns();
          onRunStateChanged();
        } else if (msg.type === 'error') {
          setStreamStatus('error');
          es.close();
        }
      } catch {
        // ignore parse error
      }
    };

    es.onerror = () => {
      es.close();
      setStreamStatus('closed');
    };

    return () => {
      es.close();
    };
  }, [selectedRunId]);

  useEffect(() => {
    if (terminalRef.current) {
      terminalRef.current.scrollTop = terminalRef.current.scrollHeight;
    }
  }, [consoleLines]);

  const handleStart = async () => {
    setStarting(true);
    try {
      const payload: Record<string, unknown> = { log_level: logLevel };
      if (days.trim()) payload.days = Number(days);
      if (refreshMode === 'norefresh') payload.norefresh = true;
      else if (refreshMode === 'custom' && refreshHours.trim()) {
        payload.refresh_hours = Number(refreshHours);
      }
      const res = await api.startRun(profileId, payload);
      setActiveRunId(res.run_id);
      setSelectedRunId(res.run_id);
      onRunStateChanged();
      loadRuns();
      notify('info', `Run #${res.run_id} started`);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to start grab');
    } finally {
      setStarting(false);
    }
  };

  const handleCancel = async () => {
    try {
      await api.cancelRun(profileId);
      notify('info', 'Cancellation signal sent to gracenote2epg');
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Cancel failed');
    }
  };

  const handleDelete = async (runId: number) => {
    try {
      await api.deleteRun(runId);
      if (selectedRunId === runId) {
        setSelectedRunId(null);
        setConsoleLines([]);
      }
      loadRuns();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Delete failed');
    }
  };

  const lineColor = (line: string) => {
    const up = line.toUpperCase();
    if (up.includes('ERROR') || up.includes('CRITICAL') || up.includes('EXCEPTION')) {
      return 'text-rose-400';
    }
    if (up.includes('WARNING') || up.includes('WARN')) return 'text-amber-300';
    if (up.includes('COMPLETED SUCCESSFULLY') || up.includes('WRITTEN TO XMLTV')) {
      return 'text-emerald-400 font-semibold';
    }
    if (up.includes('DEBUG:')) return 'text-slate-500';
    return 'text-slate-200';
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white tracking-tight">Run & Live Console</h1>
          <p className="text-xs text-slate-400 mt-1">
            Trigger manual grabs with one-off CLI overrides, watch live output, or inspect historical runs.
          </p>
        </div>
        {activeRunId ? (
          <button
            onClick={handleCancel}
            className="inline-flex items-center gap-2 rounded-xl bg-rose-500 hover:bg-rose-400 px-4 py-2.5 text-sm font-semibold text-white transition cursor-pointer"
          >
            <Square className="w-4 h-4 fill-current" /> Cancel Run #{activeRunId}
          </button>
        ) : (
          <button
            onClick={handleStart}
            disabled={starting}
            className="inline-flex items-center gap-2 rounded-xl bg-sky-500 hover:bg-sky-400 disabled:opacity-50 px-4 py-2.5 text-sm font-semibold text-slate-950 transition shadow-lg shadow-sky-500/20 cursor-pointer"
          >
            {starting ? (
              <Loader2 className="w-4 h-4 animate-spin" />
            ) : (
              <Play className="w-4 h-4 fill-current" />
            )}
            Run Grab Now
          </button>
        )}
      </div>

      {/* Override Bar */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        <div>
          <label className="block text-[11px] font-medium text-slate-400 mb-1">
            Days Override (optional)
          </label>
          <input
            type="number"
            min={1}
            max={14}
            value={days}
            onChange={(e) => setDays(e.target.value)}
            placeholder="Use config default"
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
          />
        </div>
        <div>
          <label className="block text-[11px] font-medium text-slate-400 mb-1">Cache Refresh</label>
          <select
            value={refreshMode}
            onChange={(e) => setRefreshMode(e.target.value as 'default' | 'norefresh' | 'custom')}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-white focus:border-sky-500 focus:outline-none"
          >
            <option value="default">Use config refresh window</option>
            <option value="norefresh">--norefresh (use cached blocks)</option>
            <option value="custom">Custom --refresh hours</option>
          </select>
        </div>
        {refreshMode === 'custom' ? (
          <div>
            <label className="block text-[11px] font-medium text-slate-400 mb-1">
              Refresh Hours (0–168)
            </label>
            <input
              type="number"
              min={0}
              max={168}
              value={refreshHours}
              onChange={(e) => setRefreshHours(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-white focus:border-sky-500 focus:outline-none"
            />
          </div>
        ) : (
          <div>
            <label className="block text-[11px] font-medium text-slate-400 mb-1">Log Level</label>
            <select
              value={logLevel}
              onChange={(e) => setLogLevel(e.target.value as 'default' | 'debug' | 'warning')}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-white focus:border-sky-500 focus:outline-none"
            >
              <option value="default">Info (default)</option>
              <option value="debug">Debug (--debug)</option>
              <option value="warning">Warnings only (--warning)</option>
            </select>
          </div>
        )}
        {refreshMode === 'custom' && (
          <div>
            <label className="block text-[11px] font-medium text-slate-400 mb-1">Log Level</label>
            <select
              value={logLevel}
              onChange={(e) => setLogLevel(e.target.value as 'default' | 'debug' | 'warning')}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-white focus:border-sky-500 focus:outline-none"
            >
              <option value="default">Info (default)</option>
              <option value="debug">Debug (--debug)</option>
              <option value="warning">Warnings only (--warning)</option>
            </select>
          </div>
        )}
      </div>

      {/* Live Terminal */}
      <div className="rounded-2xl border border-slate-800 bg-slate-950 overflow-hidden shadow-xl">
        <div className="px-4 py-2.5 bg-slate-900 border-b border-slate-800 flex items-center justify-between text-xs">
          <div className="flex items-center gap-2 text-slate-300 font-mono">
            <Terminal className="w-4 h-4 text-sky-400" />
            {selectedRunId ? `Run #${selectedRunId} Output` : 'Console Output'}
            <span className="text-slate-500">({consoleLines.length} lines)</span>
          </div>
          <div className="flex items-center gap-2">
            {streamStatus === 'streaming' && (
              <span className="inline-flex items-center gap-1.5 text-amber-300">
                <span className="w-2 h-2 rounded-full bg-amber-400 animate-ping" /> Streaming
              </span>
            )}
            {streamStatus !== 'idle' && streamStatus !== 'streaming' && (
              <span className="text-slate-400 uppercase font-mono text-[11px]">{streamStatus}</span>
            )}
          </div>
        </div>
        <div
          ref={terminalRef}
          className="h-80 overflow-y-auto p-4 font-mono text-xs leading-relaxed space-y-0.5"
        >
          {consoleLines.length === 0 ? (
            <div className="text-slate-600 py-8 text-center">
              Start a grab or select a run from history below to view its console output.
            </div>
          ) : (
            consoleLines.map((line, i) => (
              <div key={i} className={`whitespace-pre-wrap break-all ${lineColor(line)}`}>
                {line}
              </div>
            ))
          )}
        </div>
      </div>

      {/* Run History */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/60 overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-800 flex items-center justify-between">
          <h2 className="text-base font-semibold text-white">Run History</h2>
          <button
            onClick={loadRuns}
            className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 cursor-pointer"
          >
            <RefreshCw className="w-4 h-4" />
          </button>
        </div>

        {loading ? (
          <div className="p-10 text-center text-slate-400 text-sm">Loading history…</div>
        ) : runs.length === 0 ? (
          <div className="p-10 text-center text-slate-400 text-sm">No runs recorded yet.</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-950/60 uppercase text-slate-400">
                <tr>
                  <th className="px-4 py-3">ID</th>
                  <th className="px-4 py-3">Trigger</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3">Started</th>
                  <th className="px-4 py-3">Duration</th>
                  <th className="px-4 py-3">Channels / Eps</th>
                  <th className="px-4 py-3">Downloads / Cache</th>
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80">
                {runs.map((r) => (
                  <tr
                    key={r.id}
                    className={`hover:bg-slate-800/40 ${
                      selectedRunId === r.id ? 'bg-sky-500/10' : ''
                    }`}
                  >
                    <td className="px-4 py-3 font-mono text-slate-300">#{r.id}</td>
                    <td className="px-4 py-3 capitalize text-slate-300">{r.trigger}</td>
                    <td className="px-4 py-3">
                      {r.status === 'success' ? (
                        <span className="inline-flex items-center gap-1 text-emerald-300">
                          <CheckCircle2 className="w-3.5 h-3.5" /> Success
                        </span>
                      ) : r.status === 'running' ? (
                        <span className="inline-flex items-center gap-1 text-amber-300">
                          <Loader2 className="w-3.5 h-3.5 animate-spin" /> Running
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 text-rose-300">
                          <XCircle className="w-3.5 h-3.5" /> {r.status}
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-slate-400">{formatDateTime(r.started_at)}</td>
                    <td className="px-4 py-3 font-mono text-slate-300">
                      {r.duration_seconds != null ? `${r.duration_seconds}s` : '—'}
                    </td>
                    <td className="px-4 py-3 text-slate-200">
                      {r.stations_count != null
                        ? `${r.stations_count} ch / ${r.episodes_count?.toLocaleString()} eps`
                        : '—'}
                    </td>
                    <td className="px-4 py-3 text-slate-400">
                      {r.guide_downloaded != null
                        ? `Guide ${r.guide_downloaded}↓ ${r.guide_cached}⚡ · Series ${r.series_downloaded ?? 0}↓ ${r.series_cached ?? 0}⚡`
                        : r.error_message || '—'}
                    </td>
                    <td className="px-4 py-3 text-right space-x-1">
                      <button
                        onClick={() => setSelectedRunId(r.id)}
                        className="inline-flex items-center gap-1 rounded-lg bg-slate-800 hover:bg-slate-700 px-2.5 py-1 text-slate-200 cursor-pointer"
                      >
                        <Eye className="w-3.5 h-3.5" /> Log
                      </button>
                      {r.status !== 'running' && (
                        <button
                          onClick={() => handleDelete(r.id)}
                          className="p-1.5 rounded-lg text-slate-500 hover:text-rose-400 hover:bg-rose-950/40 cursor-pointer"
                          title="Delete run record"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      )}
                    </td>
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
