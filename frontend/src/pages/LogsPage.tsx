import React, { useEffect, useState } from 'react';
import { FileText, RefreshCw, Download, Search, Loader2 } from 'lucide-react';
import { api, formatBytes } from '../api/client';
import type { BackupItem } from '../types';

interface LogsPageProps {
  profileId: string;
  notify: (type: 'success' | 'error' | 'info', text: string) => void;
}

export const LogsPage: React.FC<LogsPageProps> = ({ profileId, notify }) => {
  const [files, setFiles] = useState<BackupItem[]>([]);
  const [filename, setFilename] = useState('gracenote2epg.log');
  const [level, setLevel] = useState('');
  const [search, setSearch] = useState('');
  const [lineLimit, setLineLimit] = useState(500);
  const [lines, setLines] = useState<string[]>([]);
  const [totalLines, setTotalLines] = useState(0);
  const [loading, setLoading] = useState(true);

  const loadFiles = async () => {
    try {
      const res = await api.listLogs(profileId);
      setFiles(res.files);
      if (res.files.length > 0 && !res.files.some((f) => f.filename === filename)) {
        setFilename(res.files[0].filename);
      }
    } catch {
      // ignore
    }
  };

  const loadTail = async () => {
    setLoading(true);
    try {
      const res = await api.tailLog(profileId, {
        filename,
        lines: lineLimit,
        level,
        search,
      });
      setLines(res.lines);
      setTotalLines(res.total_lines);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to load logs');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    setFilename('gracenote2epg.log');
    loadFiles();
  }, [profileId]);

  useEffect(() => {
    const timer = setTimeout(loadTail, 200);
    return () => clearTimeout(timer);
  }, [profileId, filename, level, search, lineLimit]);

  const colorize = (line: string) => {
    const u = line.toUpperCase();
    if (u.includes('ERROR') || u.includes('CRITICAL')) return 'text-rose-400';
    if (u.includes('WARNING')) return 'text-amber-300';
    if (u.includes('DEBUG')) return 'text-slate-500';
    return 'text-slate-200';
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white tracking-tight">Log Viewer</h1>
          <p className="text-xs text-slate-400 mt-1">
            Inspect <code className="font-mono text-slate-200">gracenote2epg.log</code> and rotated log archives.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={() => {
              loadFiles();
              loadTail();
            }}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900 hover:bg-slate-800 px-3 py-2 text-xs font-medium text-slate-200 cursor-pointer"
          >
            <RefreshCw className="w-3.5 h-3.5" /> Refresh
          </button>
          {files.some((f) => f.filename === filename) && (
            <a
              href={`/api/profiles/${encodeURIComponent(profileId)}/logs/${encodeURIComponent(filename)}/download`}
              className="inline-flex items-center gap-1.5 rounded-xl bg-sky-500 hover:bg-sky-400 px-3.5 py-2 text-xs font-semibold text-slate-950"
            >
              <Download className="w-3.5 h-3.5" /> Download
            </a>
          )}
        </div>
      </div>

      {/* Filters */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        <div>
          <label className="block text-[11px] font-medium text-slate-400 mb-1">Log File</label>
          <select
            value={filename}
            onChange={(e) => setFilename(e.target.value)}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs font-mono text-white focus:border-sky-500 focus:outline-none"
          >
            {files.length === 0 ? (
              <option value="gracenote2epg.log">gracenote2epg.log (not created yet)</option>
            ) : (
              files.map((f) => (
                <option key={f.filename} value={f.filename}>
                  {f.filename} ({formatBytes(f.size_bytes)})
                </option>
              ))
            )}
          </select>
        </div>

        <div>
          <label className="block text-[11px] font-medium text-slate-400 mb-1">Severity Filter</label>
          <select
            value={level}
            onChange={(e) => setLevel(e.target.value)}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white focus:border-sky-500 focus:outline-none"
          >
            <option value="">All levels</option>
            <option value="INFO">INFO</option>
            <option value="WARNING">WARNING</option>
            <option value="ERROR">ERROR</option>
            <option value="DEBUG">DEBUG</option>
          </select>
        </div>

        <div>
          <label className="block text-[11px] font-medium text-slate-400 mb-1">Tail Lines</label>
          <select
            value={lineLimit}
            onChange={(e) => setLineLimit(Number(e.target.value))}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white focus:border-sky-500 focus:outline-none"
          >
            <option value={200}>Last 200 lines</option>
            <option value={500}>Last 500 lines</option>
            <option value={1500}>Last 1,500 lines</option>
            <option value={5000}>Last 5,000 lines</option>
          </select>
        </div>

        <div>
          <label className="block text-[11px] font-medium text-slate-400 mb-1">Search Text</label>
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2.5 top-2" />
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Filter log lines…"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 pl-8 pr-3 py-1.5 text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
            />
          </div>
        </div>
      </div>

      {/* Log Output */}
      <div className="rounded-2xl border border-slate-800 bg-slate-950 overflow-hidden">
        <div className="px-4 py-2.5 bg-slate-900 border-b border-slate-800 flex items-center justify-between text-xs text-slate-400">
          <span className="flex items-center gap-2 font-mono text-slate-200">
            <FileText className="w-3.5 h-3.5 text-sky-400" /> {filename}
          </span>
          <span>
            Showing {lines.length} of {totalLines.toLocaleString()} total lines
          </span>
        </div>
        <div className="h-[58vh] overflow-y-auto p-4 font-mono text-xs leading-relaxed">
          {loading ? (
            <div className="flex items-center justify-center py-16 text-slate-500 gap-2">
              <Loader2 className="w-4 h-4 animate-spin text-sky-400" /> Reading log…
            </div>
          ) : lines.length === 0 ? (
            <div className="text-center py-16 text-slate-600">
              No log entries match your filter (or no grab has run yet).
            </div>
          ) : (
            lines.map((l, idx) => (
              <div key={idx} className={`whitespace-pre-wrap break-all ${colorize(l)}`}>
                {l}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
};
