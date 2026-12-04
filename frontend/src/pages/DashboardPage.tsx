import React, { useEffect, useState } from 'react';
import {
  Play,
  Copy,
  Check,
  Radio,
  Tv,
  Clock,
  HardDrive,
  ExternalLink,
  RefreshCw,
  AlertCircle,
  CheckCircle2,
  XCircle,
  Loader2,
  SlidersHorizontal,
} from 'lucide-react';
import { api, formatBytes, formatDateTime } from '../api/client';
import type { ProfileDashboard } from '../types';
import type { NavTab } from '../components/Layout';

interface DashboardPageProps {
  profileId: string;
  xmltvKeyRequired: boolean;
  onNavigate: (tab: NavTab) => void;
  onRefreshProfiles: () => void;
  notify: (type: 'success' | 'error' | 'info', text: string) => void;
}

export const DashboardPage: React.FC<DashboardPageProps> = ({
  profileId,
  xmltvKeyRequired,
  onNavigate,
  onRefreshProfiles,
  notify,
}) => {
  const [data, setData] = useState<ProfileDashboard | null>(null);
  const [loading, setLoading] = useState(true);
  const [starting, setStarting] = useState(false);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const load = async () => {
    try {
      const res = await api.getDashboard(profileId);
      setData(res);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to load dashboard');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    setLoading(true);
    load();
    const timer = setInterval(() => {
      if (document.visibilityState === 'visible') load();
    }, 15000);
    return () => clearInterval(timer);
  }, [profileId]);

  const handleQuickRun = async () => {
    setStarting(true);
    try {
      await api.startRun(profileId, {});
      notify('info', `Started EPG grab for "${profileId}"`);
      onRefreshProfiles();
      onNavigate('runs');
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to start grab');
    } finally {
      setStarting(false);
    }
  };

  const copyUrl = async (key: string, text: string) => {
    let copied = false;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        copied = true;
      }
    } catch {
      copied = false;
    }

    if (!copied) {
      // Fallback for plain HTTP LAN origins (where navigator.clipboard is unavailable)
      const textarea = document.createElement('textarea');
      textarea.value = text;
      textarea.setAttribute('readonly', '');
      textarea.style.position = 'fixed';
      textarea.style.top = '-9999px';
      textarea.style.left = '-9999px';
      document.body.appendChild(textarea);
      textarea.focus();
      textarea.select();
      textarea.setSelectionRange(0, text.length);
      try {
        copied = document.execCommand('copy');
      } catch {
        copied = false;
      }
      document.body.removeChild(textarea);
    }

    if (copied) {
      setCopiedKey(key);
      notify('success', 'Copied feed URL to clipboard');
      setTimeout(() => setCopiedKey(null), 2000);
    } else {
      notify('error', 'Could not copy automatically — click the URL text to select and copy it');
    }
  };

  if (loading || !data) {
    return (
      <div className="flex items-center justify-center py-24 text-slate-400 gap-2">
        <Loader2 className="w-5 h-5 animate-spin text-sky-400" /> Loading dashboard…
      </div>
    );
  }

  const origin = window.location.origin;
  const keySuffix = xmltvKeyRequired ? '?key=YOUR_XMLTV_API_KEY' : '';
  const xmlUrl = `${origin}${data.xmltv_url}${keySuffix}`;
  const gzUrl = `${origin}${data.xmltv_gz_url}${keySuffix}`;

  const statusBadge = (status: string) => {
    switch (status) {
      case 'success':
        return (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-medium bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
            <CheckCircle2 className="w-3 h-3" /> Success
          </span>
        );
      case 'running':
        return (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-medium bg-amber-500/15 text-amber-300 border border-amber-500/30">
            <Loader2 className="w-3 h-3 animate-spin" /> Running
          </span>
        );
      case 'cancelled':
        return (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-medium bg-slate-500/20 text-slate-300 border border-slate-600">
            Cancelled
          </span>
        );
      default:
        return (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-medium bg-rose-500/15 text-rose-300 border border-rose-500/30">
            <XCircle className="w-3 h-3" /> {status}
          </span>
        );
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-2xl font-bold text-white tracking-tight">{data.name}</h1>
            <span className="text-xs font-mono px-2 py-0.5 rounded-md bg-slate-800 text-sky-300 border border-slate-700">
              {data.id}
            </span>
          </div>
          <p className="text-sm text-slate-400 mt-1">
            ZIP/Postal <span className="text-slate-200 font-medium">{data.zipcode}</span> · Lineup{' '}
            <span className="text-slate-200 font-mono">{data.lineupid}</span> · {data.days} days
          </p>
        </div>
        <div className="flex items-center gap-2.5">
          <button
            onClick={() => onNavigate('config')}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900 hover:bg-slate-800 px-3.5 py-2.5 text-sm font-medium text-slate-200 transition cursor-pointer"
          >
            <SlidersHorizontal className="w-4 h-4" /> Configure
          </button>
          {data.is_running ? (
            <button
              onClick={() => onNavigate('runs')}
              className="inline-flex items-center gap-2 rounded-xl bg-amber-500 hover:bg-amber-400 px-4 py-2.5 text-sm font-semibold text-slate-950 transition shadow-lg shadow-amber-500/20 cursor-pointer"
            >
              <Loader2 className="w-4 h-4 animate-spin" /> View Live Run
            </button>
          ) : (
            <button
              onClick={handleQuickRun}
              disabled={starting}
              className="inline-flex items-center gap-2 rounded-xl bg-sky-500 hover:bg-sky-400 disabled:opacity-50 px-4 py-2.5 text-sm font-semibold text-slate-950 transition shadow-lg shadow-sky-500/20 cursor-pointer"
            >
              <Play className="w-4 h-4 fill-current" /> Run Grab Now
            </button>
          )}
        </div>
      </div>

      {/* KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
        <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5">
          <div className="flex items-center justify-between text-slate-400 text-xs font-medium mb-2">
            <span>CHANNELS IN XMLTV</span>
            <Radio className="w-4 h-4 text-sky-400" />
          </div>
          <div className="text-2xl font-bold text-white">
            {data.xmltv.exists ? data.xmltv.channels_count.toLocaleString() : '—'}
          </div>
          <div className="text-xs text-slate-400 mt-1">
            {data.xmltv.exists
              ? `${data.xmltv.programmes_count.toLocaleString()} programmes`
              : 'No XMLTV generated yet'}
          </div>
        </div>

        <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5">
          <div className="flex items-center justify-between text-slate-400 text-xs font-medium mb-2">
            <span>GUIDE COVERAGE</span>
            <Tv className="w-4 h-4 text-indigo-400" />
          </div>
          <div className="text-lg font-bold text-white truncate">
            {data.xmltv.exists ? formatBytes(data.xmltv.size_bytes) : 'Not built'}
          </div>
          <div className="text-xs text-slate-400 mt-1 truncate">
            {data.xmltv.modified_at
              ? `Updated ${formatDateTime(data.xmltv.modified_at)}`
              : 'Run a grab to generate'}
          </div>
        </div>

        <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5">
          <div className="flex items-center justify-between text-slate-400 text-xs font-medium mb-2">
            <span>AUTO SCHEDULE</span>
            <Clock className="w-4 h-4 text-emerald-400" />
          </div>
          <div className="text-lg font-bold text-white">
            {data.schedule?.enabled ? (
              <span className="font-mono text-emerald-300">{data.schedule.cron_expr}</span>
            ) : (
              <span className="text-slate-400">Disabled</span>
            )}
          </div>
          <div className="text-xs text-slate-400 mt-1 truncate">
            {data.schedule?.enabled && data.schedule.next_run_at
              ? `Next: ${formatDateTime(data.schedule.next_run_at)}`
              : 'Click Scheduler to enable'}
          </div>
        </div>

        <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5">
          <div className="flex items-center justify-between text-slate-400 text-xs font-medium mb-2">
            <span>CACHE FOOTPRINT</span>
            <HardDrive className="w-4 h-4 text-amber-400" />
          </div>
          <div className="text-2xl font-bold text-white">
            {formatBytes(data.cache.total_size_bytes)}
          </div>
          <div className="text-xs text-slate-400 mt-1">
            {data.cache.guide.files} blocks · {data.cache.series.files + data.cache.movies.files} details
          </div>
        </div>
      </div>

      {/* XMLTV Endpoints Card */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5 space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-white">HTTP XMLTV Guide Endpoints</h2>
            <p className="text-xs text-slate-400 mt-0.5">
              Point Jellyfin, Plex, Emby, Channels DVR, TiviMate, Threadfin/xTeVe, or TVheadend directly to these URLs.
            </p>
          </div>
          {data.xmltv.exists && (
            <button
              onClick={() => onNavigate('guide')}
              className="inline-flex items-center gap-1.5 text-xs font-medium text-sky-400 hover:text-sky-300 cursor-pointer"
            >
              Inspect Guide Data <ExternalLink className="w-3.5 h-3.5" />
            </button>
          )}
        </div>

        {!data.xmltv.exists && (
          <div className="flex items-center gap-2.5 rounded-xl border border-amber-500/30 bg-amber-950/30 px-4 py-3 text-xs text-amber-200">
            <AlertCircle className="w-4 h-4 shrink-0 text-amber-400" />
            <span>
              No <code className="font-mono">xmltv.xml</code> exists yet for this profile. Configure your ZIP/postal code and click <strong>Run Grab Now</strong> to generate it.
            </span>
          </div>
        )}

        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {[
            { key: 'xml', label: 'Standard XMLTV (.xml)', url: xmlUrl },
            { key: 'gz', label: 'Gzip Compressed XMLTV (.xml.gz)', url: gzUrl },
          ].map((item) => (
            <div
              key={item.key}
              className="rounded-xl border border-slate-800 bg-slate-950/70 px-4 py-3 flex items-center justify-between gap-3"
            >
              <div className="min-w-0">
                <div className="text-[11px] font-medium text-slate-400">{item.label}</div>
                <div className="text-xs font-mono text-sky-300 truncate mt-0.5 select-all">{item.url}</div>
              </div>
              <div className="flex items-center gap-1.5 shrink-0">
                <button
                  onClick={() => copyUrl(item.key, item.url)}
                  className="inline-flex items-center gap-1 rounded-lg bg-slate-800 hover:bg-slate-700 px-2.5 py-1.5 text-xs text-slate-200 transition cursor-pointer"
                >
                  {copiedKey === item.key ? (
                    <>
                      <Check className="w-3.5 h-3.5 text-emerald-400" /> Copied
                    </>
                  ) : (
                    <>
                      <Copy className="w-3.5 h-3.5" /> Copy
                    </>
                  )}
                </button>
                {data.xmltv.exists && (
                  <a
                    href={item.key === 'xml' ? data.xmltv_url : data.xmltv_gz_url}
                    target="_blank"
                    rel="noreferrer"
                    className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300"
                    title="Open in new tab"
                  >
                    <ExternalLink className="w-3.5 h-3.5" />
                  </a>
                )}
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Recent Runs */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/60 overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-800 flex items-center justify-between">
          <div>
            <h2 className="text-base font-semibold text-white">Recent Runs</h2>
            <p className="text-xs text-slate-400">Latest manual, scheduled, and startup grabs</p>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={load}
              className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 cursor-pointer"
              title="Refresh"
            >
              <RefreshCw className="w-4 h-4" />
            </button>
            <button
              onClick={() => onNavigate('runs')}
              className="text-xs font-medium text-sky-400 hover:text-sky-300 cursor-pointer"
            >
              View All →
            </button>
          </div>
        </div>
        {data.recent_runs.length === 0 ? (
          <div className="px-5 py-10 text-center text-sm text-slate-400">
            No runs recorded yet. Click <strong>Run Grab Now</strong> to perform your first grab.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="bg-slate-950/60 text-xs uppercase text-slate-400">
                <tr>
                  <th className="px-5 py-3">Run</th>
                  <th className="px-4 py-3">Trigger</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3">Started</th>
                  <th className="px-4 py-3">Duration</th>
                  <th className="px-4 py-3">Output</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80">
                {data.recent_runs.map((run) => (
                  <tr key={run.id} className="hover:bg-slate-800/30">
                    <td className="px-5 py-3 font-mono text-xs text-slate-300">#{run.id}</td>
                    <td className="px-4 py-3 capitalize text-xs text-slate-300">{run.trigger}</td>
                    <td className="px-4 py-3">{statusBadge(run.status)}</td>
                    <td className="px-4 py-3 text-xs text-slate-400">{formatDateTime(run.started_at)}</td>
                    <td className="px-4 py-3 text-xs font-mono text-slate-300">
                      {run.duration_seconds != null ? `${run.duration_seconds}s` : '—'}
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-300">
                      {run.stations_count != null
                        ? `${run.stations_count} ch · ${run.episodes_count?.toLocaleString()} eps`
                        : run.error_message || '—'}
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
