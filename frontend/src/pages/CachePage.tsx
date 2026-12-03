import React, { useEffect, useState } from 'react';
import {
  HardDrive,
  Trash2,
  RotateCcw,
  Download,
  RefreshCw,
  Loader2,
  Database,
  Film,
  FileCode2,
  Archive,
} from 'lucide-react';
import { api, formatBytes, formatDateTime } from '../api/client';
import type { CacheOverview } from '../types';

interface CachePageProps {
  profileId: string;
  notify: (type: 'success' | 'error' | 'info', text: string) => void;
}

export const CachePage: React.FC<CachePageProps> = ({ profileId, notify }) => {
  const [data, setData] = useState<CacheOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);

  const load = async () => {
    setLoading(true);
    try {
      const res = await api.getCacheOverview(profileId);
      setData(res);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to load cache overview');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, [profileId]);

  const handleClear = async (scope: 'guide' | 'details' | 'backups' | 'all', label: string) => {
    if (!window.confirm(`Clear ${label} for profile "${profileId}"?`)) return;
    setBusy(true);
    try {
      const res = await api.clearCache(profileId, scope);
      setData(res.overview);
      notify(
        'success',
        `Cleared ${res.removed_files} file(s), freed ${formatBytes(res.freed_bytes)}`
      );
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Clear cache failed');
    } finally {
      setBusy(false);
    }
  };

  const handleRestoreBackup = async (filename: string) => {
    if (!window.confirm(`Restore active xmltv.xml from "${filename}"?`)) return;
    setBusy(true);
    try {
      const res = await api.restoreXmltvBackup(profileId, filename);
      setData(res.overview);
      notify('success', `Restored xmltv.xml from ${filename}`);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Restore failed');
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteBackup = async (filename: string) => {
    if (!window.confirm(`Delete XMLTV backup "${filename}"?`)) return;
    setBusy(true);
    try {
      const res = await api.deleteXmltvBackup(profileId, filename);
      setData(res.overview);
      notify('info', `Deleted ${filename}`);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Delete failed');
    } finally {
      setBusy(false);
    }
  };

  if (loading || !data) {
    return (
      <div className="flex items-center justify-center py-24 text-slate-400 gap-2">
        <Loader2 className="w-5 h-5 animate-spin text-sky-400" /> Inspecting cache…
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white tracking-tight">Cache & Backups</h1>
          <p className="text-xs text-slate-400 mt-1">
            Total disk footprint for <span className="font-mono text-slate-200">{profileId}</span>:{' '}
            <strong className="text-white">{formatBytes(data.total_size_bytes)}</strong>
          </p>
        </div>
        <button
          onClick={load}
          className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900 hover:bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 cursor-pointer"
        >
          <RefreshCw className="w-3.5 h-3.5" /> Refresh Stats
        </button>
      </div>

      {/* Breakdown Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {[
          {
            label: 'Guide Blocks (guide/)',
            files: `${data.guide.files} blocks`,
            size: formatBytes(data.guide.size_bytes),
            icon: Database,
            color: 'text-sky-400',
          },
          {
            label: 'Series & Movies Cache',
            files: `${data.series.files} series · ${data.movies.files} movies`,
            size: formatBytes(data.series.size_bytes + data.movies.size_bytes),
            icon: Film,
            color: 'text-indigo-400',
          },
          {
            label: 'Active XMLTV Guide',
            files: data.xmltv.exists ? 'xmltv.xml ready' : 'Not generated',
            size: formatBytes(data.xmltv.size_bytes),
            icon: FileCode2,
            color: 'text-emerald-400',
          },
          {
            label: 'XMLTV Backups',
            files: `${data.xmltv_backups.files} backup file(s)`,
            size: formatBytes(data.xmltv_backups.size_bytes),
            icon: Archive,
            color: 'text-amber-400',
          },
        ].map((card) => {
          const Icon = card.icon;
          return (
            <div key={card.label} className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5">
              <div className="flex items-center justify-between text-xs text-slate-400 mb-2">
                <span>{card.label}</span>
                <Icon className={`w-4 h-4 ${card.color}`} />
              </div>
              <div className="text-xl font-bold text-white">{card.size}</div>
              <div className="text-xs text-slate-400 mt-1">{card.files}</div>
            </div>
          );
        })}
      </div>

      {/* Selective Clear Actions */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5 space-y-3">
        <div className="flex items-center gap-2 text-sm font-semibold text-white">
          <HardDrive className="w-4 h-4 text-sky-400" /> Selective Cache Maintenance
        </div>
        <p className="text-xs text-slate-400">
          Force a clean re-download of guide blocks or series/movie metadata without losing your XMLTV configuration.
        </p>
        <div className="flex flex-wrap gap-2.5 pt-1">
          <button
            disabled={busy}
            onClick={() => handleClear('guide', 'cached guide blocks')}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-950 hover:bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 cursor-pointer"
          >
            <Trash2 className="w-3.5 h-3.5 text-amber-400" /> Clear Guide Blocks
          </button>
          <button
            disabled={busy}
            onClick={() => handleClear('details', 'series & movie detail cache')}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-950 hover:bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 cursor-pointer"
          >
            <Trash2 className="w-3.5 h-3.5 text-amber-400" /> Clear Series & Movie Details
          </button>
          <button
            disabled={busy}
            onClick={() => handleClear('backups', 'all XMLTV backups')}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-950 hover:bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 cursor-pointer"
          >
            <Trash2 className="w-3.5 h-3.5 text-rose-400" /> Purge XMLTV Backups
          </button>
          <button
            disabled={busy}
            onClick={() => handleClear('all', 'ALL cached guide and detail files')}
            className="inline-flex items-center gap-1.5 rounded-xl border border-rose-500/40 bg-rose-950/40 hover:bg-rose-950/70 px-3.5 py-2 text-xs font-medium text-rose-200 cursor-pointer"
          >
            <Trash2 className="w-3.5 h-3.5 text-rose-400" /> Clear All Download Cache
          </button>
        </div>
      </div>

      {/* XMLTV Backups List */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/60 overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-800">
          <h2 className="text-base font-semibold text-white">XMLTV Guide Backups</h2>
          <p className="text-xs text-slate-400">
            Download or roll back to any previously generated <code className="font-mono">xmltv.xml</code> snapshot.
          </p>
        </div>
        {data.xmltv_backups.items.length === 0 ? (
          <div className="p-10 text-center text-sm text-slate-400">
            No XMLTV backups found yet. Backups are created automatically before each new grab overwrites xmltv.xml.
          </div>
        ) : (
          <div className="divide-y divide-slate-800">
            {data.xmltv_backups.items.map((item) => (
              <div
                key={item.filename}
                className="px-5 py-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
              >
                <div>
                  <div className="text-sm font-mono text-white">{item.filename}</div>
                  <div className="text-xs text-slate-400">
                    {formatBytes(item.size_bytes)} · {formatDateTime(item.modified_at)}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <a
                    href={`/api/profiles/${encodeURIComponent(profileId)}/cache/backups/${encodeURIComponent(item.filename)}/download`}
                    className="inline-flex items-center gap-1 rounded-lg bg-slate-800 hover:bg-slate-700 px-2.5 py-1.5 text-xs text-slate-200"
                  >
                    <Download className="w-3.5 h-3.5" /> Download
                  </a>
                  <button
                    disabled={busy}
                    onClick={() => handleRestoreBackup(item.filename)}
                    className="inline-flex items-center gap-1 rounded-lg bg-slate-800 hover:bg-slate-700 px-2.5 py-1.5 text-xs text-sky-300 cursor-pointer"
                  >
                    <RotateCcw className="w-3.5 h-3.5" /> Restore
                  </button>
                  <button
                    disabled={busy}
                    onClick={() => handleDeleteBackup(item.filename)}
                    className="p-1.5 rounded-lg text-slate-500 hover:text-rose-400 hover:bg-rose-950/40 cursor-pointer"
                    title="Delete backup"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
