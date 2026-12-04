import React, { useEffect, useMemo, useState } from 'react';
import {
  Clock,
  Save,
  Calendar,
  CheckCircle2,
  AlertCircle,
  Loader2,
  Plus,
  X,
  Repeat,
  CalendarDays,
  Timer,
  SlidersHorizontal,
  Code2,
} from 'lucide-react';
import { api, formatDateTime } from '../api/client';
import type { ScheduleInfo } from '../types';
import {
  DAY_INTERVALS,
  HOUR_INTERVALS,
  WEEKDAY_LABELS,
  buildCronFromState,
  defaultBuilderState,
  describeSchedule,
  formatHourMinute,
  parseCronToBuilder,
  type CronBuilderState,
  type ScheduleMode,
} from '../utils/cronBuilder';

interface SchedulePageProps {
  profileId: string;
  onScheduleSaved: () => void;
  notify: (type: 'success' | 'error' | 'info', text: string) => void;
}

const MODE_TABS: {
  id: ScheduleMode;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
}[] = [
  { id: 'daily', label: 'Daily', icon: Clock },
  { id: 'hourly', label: 'Every N Hours', icon: Timer },
  { id: 'weekly', label: 'Days of Week', icon: CalendarDays },
  { id: 'every_n_days', label: 'Every N Days', icon: Repeat },
  { id: 'monthly', label: 'Monthly', icon: Calendar },
  { id: 'custom', label: 'Custom Cron', icon: Code2 },
];

const QUICK_PRESETS = [
  { label: 'Daily 3:00 AM', expr: '0 3 * * *' },
  { label: 'Twice daily (3 AM & 3 PM)', expr: '0 3,15 * * *' },
  { label: 'Every 6 hours', expr: '0 */6 * * *' },
  { label: 'Every 12 hours', expr: '0 */12 * * *' },
  { label: 'Mon / Wed / Fri 4 AM', expr: '0 4 * * 1,3,5' },
  { label: 'Sundays 3:30 AM', expr: '30 3 * * 0' },
];

export const SchedulePage: React.FC<SchedulePageProps> = ({
  profileId,
  onScheduleSaved,
  notify,
}) => {
  const [sched, setSched] = useState<ScheduleInfo | null>(null);
  const [enabled, setEnabled] = useState(false);
  const [builder, setBuilder] = useState<CronBuilderState>(defaultBuilderState);
  const [runOnStartup, setRunOnStartup] = useState(false);
  const [logLevel, setLogLevel] = useState<'default' | 'debug' | 'warning'>('default');

  const [refreshMode, setRefreshMode] = useState<'default' | 'norefresh' | 'custom'>('default');
  const [refreshHours, setRefreshHours] = useState('48');

  // Time picker state for adding a new time slot (12h + AM/PM)
  const [addHour12, setAddHour12] = useState(3);
  const [addPeriod, setAddPeriod] = useState<'AM' | 'PM'>('PM');

  const [cronValid, setCronValid] = useState(true);
  const [previewRuns, setPreviewRuns] = useState<string[]>([]);
  const [timezone, setTimezone] = useState('UTC');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  const cronExpr = useMemo(() => buildCronFromState(builder), [builder]);
  const summaryText = useMemo(() => describeSchedule(builder), [builder]);

  const load = async () => {
    setLoading(true);
    try {
      const res = await api.getSchedule(profileId);
      setSched(res);
      setEnabled(res.enabled);
      setBuilder(parseCronToBuilder(res.cron_expr));
      setRunOnStartup(res.run_on_startup);
      setLogLevel(res.log_level || 'default');
      const ov = (res.refresh_override || '').trim().toLowerCase();
      if (ov === 'norefresh') {
        setRefreshMode('norefresh');
      } else if (ov && /^\d+$/.test(ov)) {
        setRefreshMode('custom');
        setRefreshHours(ov);
      } else {
        setRefreshMode('default');
      }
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
    }, 200);
    return () => clearTimeout(timer);
  }, [cronExpr]);

  const setMode = (mode: ScheduleMode) => {
    setBuilder((prev) => ({
      ...prev,
      mode,
      customExpr: mode === 'custom' ? buildCronFromState(prev) : prev.customExpr,
    }));
  };

  const applyPreset = (expr: string) => {
    setBuilder(parseCronToBuilder(expr));
  };

  const to24Hour = (h12: number, period: 'AM' | 'PM') => {
    if (period === 'AM') return h12 === 12 ? 0 : h12;
    return h12 === 12 ? 12 : h12 + 12;
  };

  const setPrimaryTime = (hour24: number, minute: number) => {
    setBuilder((prev) => {
      const rest = prev.hours.slice(1);
      const merged = Array.from(new Set([hour24, ...rest])).sort((a, b) => a - b);
      return { ...prev, hours: merged, minute };
    });
  };

  const addExtraHour = () => {
    const h24 = to24Hour(addHour12, addPeriod);
    setBuilder((prev) => {
      if (prev.hours.includes(h24)) return prev;
      return { ...prev, hours: [...prev.hours, h24].sort((a, b) => a - b) };
    });
  };

  const removeHour = (h24: number) => {
    setBuilder((prev) => {
      if (prev.hours.length <= 1) return prev;
      return { ...prev, hours: prev.hours.filter((h) => h !== h24) };
    });
  };

  const toggleWeekday = (day: number) => {
    setBuilder((prev) => {
      const exists = prev.weekdays.includes(day);
      if (exists && prev.weekdays.length <= 1) return prev;
      const next = exists
        ? prev.weekdays.filter((d) => d !== day)
        : [...prev.weekdays, day].sort((a, b) => a - b);
      return { ...prev, weekdays: next };
    });
  };

  const toggleMonthDay = (day: number) => {
    setBuilder((prev) => {
      const exists = prev.monthDays.includes(day);
      if (exists && prev.monthDays.length <= 1) return prev;
      const next = exists
        ? prev.monthDays.filter((d) => d !== day)
        : [...prev.monthDays, day].sort((a, b) => a - b);
      return { ...prev, monthDays: next };
    });
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      const refreshOverride =
        refreshMode === 'norefresh'
          ? 'norefresh'
          : refreshMode === 'custom'
          ? refreshHours.trim()
          : '';
      const res = await api.saveSchedule(profileId, {
        enabled,
        cron_expr: cronExpr.trim(),
        run_on_startup: runOnStartup,
        log_level: logLevel,
        refresh_override: refreshOverride,
      });
      setSched(res);
      setPreviewRuns(res.preview_runs || []);
      onScheduleSaved();
      notify('success', enabled ? `Schedule enabled (${summaryText})` : 'Schedule saved (disabled)');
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

  const primaryHour24 = builder.hours[0] ?? 3;
  const primaryHour12 = primaryHour24 % 12 === 0 ? 12 : primaryHour24 % 12;
  const primaryPeriod: 'AM' | 'PM' = primaryHour24 >= 12 ? 'PM' : 'AM';

  const renderTimeSelector = () => (
    <div className="space-y-3 rounded-xl border border-slate-800 bg-slate-950/60 p-4">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
        <label className="text-xs font-semibold text-white">Run Time(s)</label>
        <span className="text-[11px] text-slate-400">
          Timezone: <span className="font-mono text-slate-300">{timezone}</span>
        </span>
      </div>

      {/* Primary time selector (12h AM/PM + Minute) */}
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-slate-400 mr-1">Time:</span>
        <select
          value={primaryHour12}
          onChange={(e) => setPrimaryTime(to24Hour(Number(e.target.value), primaryPeriod), builder.minute)}
          className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-sm font-mono text-white focus:border-sky-500 focus:outline-none"
        >
          {[12, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11].map((h) => (
            <option key={h} value={h}>
              {String(h).padStart(2, '0')}
            </option>
          ))}
        </select>
        <span className="text-slate-400 font-bold">:</span>
        <select
          value={builder.minute}
          onChange={(e) => setBuilder((prev) => ({ ...prev, minute: Number(e.target.value) }))}
          className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-sm font-mono text-white focus:border-sky-500 focus:outline-none"
        >
          {Array.from({ length: 60 }, (_, i) => i).map((m) => (
            <option key={m} value={m}>
              {String(m).padStart(2, '0')}
            </option>
          ))}
        </select>
        <div className="inline-flex rounded-lg border border-slate-700 bg-slate-900 p-0.5">
          {(['AM', 'PM'] as const).map((p) => (
            <button
              key={p}
              type="button"
              onClick={() => setPrimaryTime(to24Hour(primaryHour12, p), builder.minute)}
              className={`px-2.5 py-1 rounded-md text-xs font-semibold transition cursor-pointer ${
                primaryPeriod === p
                  ? 'bg-sky-500 text-slate-950'
                  : 'text-slate-400 hover:text-white'
              }`}
            >
              {p}
            </button>
          ))}
        </div>
      </div>

      {/* Selected times chips + Add additional time */}
      <div className="pt-2 border-t border-slate-800/80 space-y-2">
        <div className="flex flex-wrap items-center gap-1.5">
          {builder.hours.map((h) => (
            <span
              key={h}
              className="inline-flex items-center gap-1.5 rounded-lg border border-sky-500/40 bg-sky-500/15 px-2.5 py-1 text-xs font-mono text-sky-200"
            >
              <Clock className="w-3 h-3 text-sky-400" />
              {formatHourMinute(h, builder.minute)}
              {builder.hours.length > 1 && (
                <button
                  type="button"
                  onClick={() => removeHour(h)}
                  className="text-sky-300 hover:text-white cursor-pointer"
                  aria-label="Remove time"
                >
                  <X className="w-3 h-3" />
                </button>
              )}
            </span>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2 pt-1">
          <span className="text-[11px] text-slate-400">Add another run hour:</span>
          <select
            value={addHour12}
            onChange={(e) => setAddHour12(Number(e.target.value))}
            className="rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-xs font-mono text-white focus:border-sky-500 focus:outline-none"
          >
            {[12, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11].map((h) => (
              <option key={h} value={h}>
                {String(h).padStart(2, '0')}:{String(builder.minute).padStart(2, '0')}
              </option>
            ))}
          </select>
          <select
            value={addPeriod}
            onChange={(e) => setAddPeriod(e.target.value as 'AM' | 'PM')}
            className="rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-xs font-semibold text-white focus:border-sky-500 focus:outline-none"
          >
            <option value="AM">AM</option>
            <option value="PM">PM</option>
          </select>
          <button
            type="button"
            onClick={addExtraHour}
            className="inline-flex items-center gap-1 rounded-lg bg-slate-800 hover:bg-slate-700 px-2.5 py-1 text-xs font-medium text-sky-300 cursor-pointer"
          >
            <Plus className="w-3.5 h-3.5" /> Add Time
          </button>
        </div>
      </div>
    </div>
  );

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white tracking-tight">Automatic Scheduler</h1>
          <p className="text-xs text-slate-400 mt-1">
            Customize when and how often <span className="font-mono text-slate-200">{profileId}</span> grabs guide data (Container TZ:{' '}
            <span className="font-mono text-slate-200">{timezone}</span>).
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
          {/* Master Enable Toggle */}
          <div className="flex items-center justify-between rounded-xl border border-slate-800 bg-slate-950/60 p-4">
            <div>
              <div className="text-sm font-semibold text-white">Enable Scheduled Grabs</div>
              <div className="text-xs text-slate-400">
                Automatically run gracenote2epg using the frequency and times configured below.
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

          {/* Quick Presets */}
          <div className="space-y-1.5">
            <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
              Quick Presets
            </div>
            <div className="flex flex-wrap gap-1.5">
              {QUICK_PRESETS.map((p) => (
                <button
                  key={p.expr}
                  type="button"
                  onClick={() => applyPreset(p.expr)}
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

          {/* Frequency Mode Selector */}
          <div className="space-y-2">
            <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
              Frequency
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
              {MODE_TABS.map((tab) => {
                const Icon = tab.icon;
                const active = builder.mode === tab.id;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setMode(tab.id)}
                    className={`flex items-center gap-2 rounded-xl border px-3 py-2.5 text-xs font-medium transition cursor-pointer ${
                      active
                        ? 'border-sky-500/60 bg-sky-500/15 text-sky-200'
                        : 'border-slate-800 bg-slate-950/60 text-slate-400 hover:border-slate-700 hover:text-white'
                    }`}
                  >
                    <Icon className={`w-4 h-4 shrink-0 ${active ? 'text-sky-400' : 'text-slate-500'}`} />
                    <span className="truncate">{tab.label}</span>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Mode-Specific Visual Controls */}
          {builder.mode === 'hourly' && (
            <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-4 space-y-4">
              <div className="space-y-2">
                <label className="block text-xs font-semibold text-white">Repeat Every</label>
                <div className="flex flex-wrap gap-2">
                  {HOUR_INTERVALS.map((h) => (
                    <button
                      key={h}
                      type="button"
                      onClick={() => setBuilder((prev) => ({ ...prev, everyHours: h }))}
                      className={`px-3 py-1.5 rounded-lg text-xs font-medium border transition cursor-pointer ${
                        builder.everyHours === h
                          ? 'border-sky-500/60 bg-sky-500/20 text-sky-200'
                          : 'border-slate-800 bg-slate-900 text-slate-400 hover:text-white'
                      }`}
                    >
                      {h === 1 ? 'Every 1 hour' : `Every ${h} hours`}
                    </button>
                  ))}
                </div>
              </div>
              <div className="flex items-center gap-3">
                <label className="text-xs text-slate-300">At minute past the hour:</label>
                <select
                  value={builder.minute}
                  onChange={(e) => setBuilder((prev) => ({ ...prev, minute: Number(e.target.value) }))}
                  className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-sm font-mono text-white focus:border-sky-500 focus:outline-none"
                >
                  {Array.from({ length: 60 }, (_, i) => i).map((m) => (
                    <option key={m} value={m}>
                      :{String(m).padStart(2, '0')}
                    </option>
                  ))}
                </select>
              </div>
            </div>
          )}

          {builder.mode === 'daily' && renderTimeSelector()}

          {builder.mode === 'weekly' && (
            <div className="space-y-4">
              <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <label className="text-xs font-semibold text-white">Select Days of Week</label>
                  <div className="flex items-center gap-1.5 text-[11px]">
                    <button
                      type="button"
                      onClick={() => setBuilder((prev) => ({ ...prev, weekdays: [1, 2, 3, 4, 5] }))}
                      className="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 cursor-pointer"
                    >
                      Weekdays
                    </button>
                    <button
                      type="button"
                      onClick={() => setBuilder((prev) => ({ ...prev, weekdays: [0, 6] }))}
                      className="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 cursor-pointer"
                    >
                      Weekends
                    </button>
                    <button
                      type="button"
                      onClick={() => setBuilder((prev) => ({ ...prev, weekdays: [1, 3, 5] }))}
                      className="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 cursor-pointer"
                    >
                      Mon/Wed/Fri
                    </button>
                  </div>
                </div>
                <div className="grid grid-cols-7 gap-1.5">
                  {WEEKDAY_LABELS.map((d) => {
                    const active = builder.weekdays.includes(d.value);
                    return (
                      <button
                        key={d.value}
                        type="button"
                        onClick={() => toggleWeekday(d.value)}
                        className={`py-2 rounded-lg text-xs font-semibold border transition cursor-pointer ${
                          active
                            ? 'border-sky-500 bg-sky-500 text-slate-950'
                            : 'border-slate-800 bg-slate-900 text-slate-400 hover:text-white'
                        }`}
                      >
                        {d.short}
                      </button>
                    );
                  })}
                </div>
              </div>
              {renderTimeSelector()}
            </div>
          )}

          {builder.mode === 'every_n_days' && (
            <div className="space-y-4">
              <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-4 space-y-2">
                <label className="block text-xs font-semibold text-white">Repeat Every</label>
                <div className="flex flex-wrap gap-2">
                  {DAY_INTERVALS.map((d) => (
                    <button
                      key={d}
                      type="button"
                      onClick={() => setBuilder((prev) => ({ ...prev, everyDays: d }))}
                      className={`px-3 py-1.5 rounded-lg text-xs font-medium border transition cursor-pointer ${
                        builder.everyDays === d
                          ? 'border-sky-500/60 bg-sky-500/20 text-sky-200'
                          : 'border-slate-800 bg-slate-900 text-slate-400 hover:text-white'
                      }`}
                    >
                      Every {d} days
                    </button>
                  ))}
                </div>
              </div>
              {renderTimeSelector()}
            </div>
          )}

          {builder.mode === 'monthly' && (
            <div className="space-y-4">
              <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <label className="text-xs font-semibold text-white">Day(s) of the Month</label>
                  <div className="flex gap-1.5 text-[11px]">
                    <button
                      type="button"
                      onClick={() => setBuilder((prev) => ({ ...prev, monthDays: [1] }))}
                      className="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 cursor-pointer"
                    >
                      1st only
                    </button>
                    <button
                      type="button"
                      onClick={() => setBuilder((prev) => ({ ...prev, monthDays: [1, 15] }))}
                      className="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 cursor-pointer"
                    >
                      1st & 15th
                    </button>
                  </div>
                </div>
                <div className="grid grid-cols-7 gap-1.5">
                  {Array.from({ length: 28 }, (_, i) => i + 1).map((day) => {
                    const active = builder.monthDays.includes(day);
                    return (
                      <button
                        key={day}
                        type="button"
                        onClick={() => toggleMonthDay(day)}
                        className={`py-1.5 rounded-lg text-xs font-mono border transition cursor-pointer ${
                          active
                            ? 'border-sky-500 bg-sky-500 text-slate-950 font-bold'
                            : 'border-slate-800 bg-slate-900 text-slate-400 hover:text-white'
                        }`}
                      >
                        {day}
                      </button>
                    );
                  })}
                </div>
              </div>
              {renderTimeSelector()}
            </div>
          )}

          {builder.mode === 'custom' && (
            <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-4 space-y-2">
              <label className="block text-xs font-semibold text-white">
                5-Field Cron Expression
              </label>
              <input
                value={builder.customExpr}
                onChange={(e) => setBuilder((prev) => ({ ...prev, customExpr: e.target.value }))}
                placeholder="0 3 * * *"
                className={`w-full rounded-lg border bg-slate-900 px-3.5 py-2.5 font-mono text-sm text-white focus:outline-none ${
                  cronValid ? 'border-slate-700 focus:border-sky-500' : 'border-rose-500'
                }`}
              />
              <div className="text-[11px] font-mono text-slate-500">
                minute (0-59) · hour (0-23) · day-of-month (1-31) · month (1-12) · weekday (0-6, Sun=0)
              </div>
            </div>
          )}

          {/* Plain-English Summary + Generated Cron */}
          <div className="rounded-xl border border-sky-500/30 bg-sky-950/25 px-4 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2">
            <div className="text-xs text-sky-100 font-medium">{summaryText}</div>
            <span className="text-[11px] font-mono px-2 py-0.5 rounded bg-slate-950 border border-slate-800 text-sky-300 shrink-0">
              cron: {cronExpr}
            </span>
          </div>

          {/* Run Options */}
          <div className="pt-2 border-t border-slate-800/80 space-y-4">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-300">
              <SlidersHorizontal className="w-3.5 h-3.5 text-sky-400" /> Scheduled Run Options
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Log Verbosity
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
                  Cache Refresh Behavior
                </label>
                <select
                  value={refreshMode}
                  onChange={(e) =>
                    setRefreshMode(e.target.value as 'default' | 'norefresh' | 'custom')
                  }
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                >
                  <option value="default">Use profile config refresh setting</option>
                  <option value="norefresh">Use cached blocks only (--norefresh)</option>
                  <option value="custom">Custom refresh hours…</option>
                </select>
              </div>
            </div>

            {refreshMode === 'custom' && (
              <div className="max-w-xs">
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Refresh First N Hours (0–168)
                </label>
                <input
                  type="number"
                  min={0}
                  max={168}
                  value={refreshHours}
                  onChange={(e) => setRefreshHours(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm font-mono text-white focus:border-sky-500 focus:outline-none"
                />
              </div>
            )}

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
        </div>

        {/* Next 5 Runs Preview Panel */}
        <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-6 space-y-4 h-fit sticky top-6">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm font-semibold text-white">
              <Calendar className="w-4 h-4 text-sky-400" /> Next 5 Runs
            </div>
            <span
              className={`text-[10px] font-semibold uppercase px-2 py-0.5 rounded-full ${
                enabled
                  ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30'
                  : 'bg-slate-800 text-slate-400'
              }`}
            >
              {enabled ? 'Active' : 'Paused'}
            </span>
          </div>

          {!cronValid ? (
            <div className="flex items-start gap-2 rounded-xl border border-rose-500/30 bg-rose-950/40 p-3 text-xs text-rose-200">
              <AlertCircle className="w-4 h-4 shrink-0 text-rose-400 mt-0.5" />
              <span>
                Invalid 5-field cron expression. Example: <code className="font-mono">0 3 * * *</code>
              </span>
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
