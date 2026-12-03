import React, { useEffect, useState } from 'react';
import { Clock, Save, Calendar, CheckCircle2, AlertCircle, Loader2 } from 'lucide-react';
import { api, formatDateTime } from '../api/client';
import type { ScheduleInfo } from '../types';

interface SchedulePageProps {
  profileId: string;
  onScheduleSaved: () => void;
  notify: (type: 'success' | 'error' | 'info', text: string) => void;
}

const PRESETS = [
  { label: 'Daily at 03:00', expr: '0 3 * * *' },
  { label: 'Twice daily (03:00 & 15:00)', expr: '0 3,15 * * *' },
  { label: 'Every 12 hours', expr: '0 */12 * * *' },
  { label: 'Every 6 hours', expr: '0 */6 * * *' },
  { label: 'Every Sunday 04:00', expr: '0 4 * * 0' },
];

export const SchedulePage: React.FC<SchedulePageProps> = ({
  profileId,
  onScheduleSaved,
  notify,
}) => {
  const [sched, setSched] = useState<ScheduleInfo | null>(null);
  const [enabled, setEnabled] = useState(false);
  const [cronExpr, setCronExpr] = useState('0 3 * * *');
  const [runOnStartup, setRunOnStartup] = useState(false);
  const [logLevel, setLogLevel] = useState<'default' | 'debug' | 'warning'>('default');
  const [refreshOverride, setRefreshOverride] = useState('');

  const [cronValid, setCronValid] = useState(true);
  const [previewRuns, setPreviewRuns] = useState<string[]>([]);
  const [timezone, setTimezone] = useState('UTC');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  const load = async () => {
    setLoading(true);
    try {
      const res = await api.getSchedule(profileId);
      setSched(res);
      setEnabled(res.enabled);
      setCronExpr(res.cron_expr);
      setRunOnStartup(res.run_on_startup);
      setLogLevel(res.log_level || 'default');
      setRefreshOverride(res.refresh_override || '');
      setPreviewRuns(res.preview_runs || []);
      setTimezone(res.timezone || 'UTC');
      setCronValid(true);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to load schedule');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, [profileId]);

  useEffect(() => {
    const timer = setTimeout(async () => {
      if (!cronExpr.trim()) {
        setCronValid(false);
        setPreviewRuns([]);
        return;
      }
      try {
        const res = await api.previewCron(cronExpr, 5);
        setCronValid(res.valid);
        setPreviewRuns(res.next_runs);
        setTimezone(res.timezone);
      } catch {
        setCronValid(false);
      }
    }, 250);
    return () => clearTimeout(timer);
  }, [cronExpr]);

  const handleSave = async () => {
    setSaving(true);
    try {
      const res = await api.saveSchedule(profileId, {
        enabled,
        cron_expr: cronExpr.trim(),
        run_on_startup: runOnStartup,
        log_level: logLevel,
        refresh_override: refreshOverride.trim(),
      });
      setSched(res);
      setPreviewRuns(res.preview_runs || []);
      onScheduleSaved();
      notify('success', enabled ? `Schedule enabled (${res.cron_expr})` : 'Schedule saved (disabled)');
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to save schedule');
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center py-24 text-slate-400 gap-2">
        <Loader2 className="w-5 h-5 animate-spin text-sky-400" /> Loading scheduler…
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white tracking-tight">Automatic Scheduler</h1>
          <p className="text-xs text-slate-400 mt-1">
            Configure recurring cron grabs for profile <span className="font-mono text-slate-200">{profileId}</span> (Container TZ: <span className="font-mono text-slate-200">{timezone}</span>).
          </p>
        </div>
        <button
          onClick={handleSave}
          disabled={saving || !cronValid}
          className="inline-flex items-center gap-1.5 rounded-xl bg-sky-500 hover:bg-sky-400 disabled:opacity-50 px-4 py-2.5 text-sm font-semibold text-slate-950 transition shadow-lg shadow-sky-500/20 cursor-pointer"
        >
          {saving ? <Loader2 className="w-4 h-4 animate-spin" /> : <Save className="w-4 h-4" />}
          Save Schedule
        </button>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <div className="lg:col-span-2 rounded-2xl border border-slate-800 bg-slate-900/60 p-6 space-y-5">
          <div className="flex items-center justify-between rounded-xl border border-slate-800 bg-slate-950/60 p-4">
            <div>
              <div className="text-sm font-semibold text-white">Enable Scheduled Grabs</div>
              <div className="text-xs text-slate-400">
                Automatically run gracenote2epg on the cron schedule below.
              </div>
            </div>
            <label className="relative inline-flex items-center cursor-pointer">
              <input
                type="checkbox"
                checked={enabled}
                onChange={(e) => setEnabled(e.target.checked)}
                className="sr-only peer"
              />
              <div className="w-11 h-6 bg-slate-700 peer-focus:outline-none rounded-full peer peer-checked:after:translate-x-full after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:rounded-full after:h-5 after:w-5 after:transition-all peer-checked:bg-sky-500" />
            </label>
          </div>

          <div className="space-y-2">
            <label className="block text-xs font-medium text-slate-300">
              Cron Expression (5-field: minute hour day month weekday)
            </label>
            <input
              value={cronExpr}
              onChange={(e) => setCronExpr(e.target.value)}
              placeholder="0 3 * * *"
              className={`w-full rounded-lg border bg-slate-950 px-3.5 py-2.5 font-mono text-sm text-white focus:outline-none ${
                cronValid ? 'border-slate-700 focus:border-sky-500' : 'border-rose-500'
              }`}
            />
            <div className="flex flex-wrap gap-1.5 pt-1">
              {PRESETS.map((p) => (
                <button
                  key={p.expr}
                  type="button"
                  onClick={() => setCronExpr(p.expr)}
                  className={`px-2.5 py-1 rounded-lg text-xs border transition cursor-pointer ${
                    cronExpr.trim() === p.expr
                      ? 'border-sky-500/50 bg-sky-500/15 text-sky-300'
                      : 'border-slate-800 bg-slate-950 text-slate-400 hover:text-white'
                  }`}
                >
                  {p.label}
                </button>
              ))}
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1">
                Scheduled Run Log Level
              </label>
              <select
                value={logLevel}
                onChange={(e) => setLogLevel(e.target.value as 'default' | 'debug' | 'warning')}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
              >
                <option value="default">Info (default)</option>
                <option value="warning">Warnings only (--warning)</option>
                <option value="debug">Debug (--debug)</option>
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1">
                Refresh Override (optional)
              </label>
              <input
                value={refreshOverride}
                onChange={(e) => setRefreshOverride(e.target.value)}
                placeholder="Empty=config, 'norefresh', or hours (e.g. 24)"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white font-mono focus:border-sky-500 focus:outline-none"
              />
            </div>
          </div>

          <label className="flex items-center gap-3 rounded-xl border border-slate-800 bg-slate-950/60 p-3.5 cursor-pointer">
            <input
              type="checkbox"
              checked={runOnStartup}
              onChange={(e) => setRunOnStartup(e.target.checked)}
              className="rounded border-slate-600 bg-slate-900 text-sky-500"
            />
            <div>
              <div className="text-xs font-medium text-white">Run on Container Startup</div>
              <div className="text-[11px] text-slate-400">
                Trigger a grab automatically whenever this Docker container boots.
              </div>
            </div>
          </label>
        </div>

        {/* Preview Panel */}
        <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-6 space-y-4">
          <div className="flex items-center gap-2 text-sm font-semibold text-white">
            <Calendar className="w-4 h-4 text-sky-400" /> Next 5 Scheduled Runs
          </div>

          {!cronValid ? (
            <div className="flex items-start gap-2 rounded-xl border border-rose-500/30 bg-rose-950/40 p-3 text-xs text-rose-200">
              <AlertCircle className="w-4 h-4 shrink-0 text-rose-400 mt-0.5" />
              <span>Invalid 5-field cron expression. Example: <code className="font-mono">0 3 * * *</code></span>
            </div>
          ) : (
            <div className="space-y-2">
              {previewRuns.map((iso, idx) => (
                <div
                  key={idx}
                  className="flex items-center gap-2.5 rounded-lg border border-slate-800 bg-slate-950/70 px-3 py-2 text-xs"
                >
                  <Clock className="w-3.5 h-3.5 text-sky-400 shrink-0" />
                  <span className="font-mono text-slate-200">{formatDateTime(iso)}</span>
                </div>
              ))}
            </div>
          )}

          {sched?.last_scheduled_at && (
            <div className="pt-3 border-t border-slate-800 text-xs text-slate-400 flex items-center gap-1.5">
              <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />
              Last scheduled trigger: {formatDateTime(sched.last_scheduled_at)}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
