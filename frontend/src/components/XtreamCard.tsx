import React, { useEffect, useState } from 'react';
import {
  Tv2,
  Copy,
  Check,
  Eye,
  EyeOff,
  RefreshCw,
  Save,
  Loader2,
  ChevronDown,
  ChevronUp,
} from 'lucide-react';
import { api, copyToClipboard } from '../api/client';
import type { XtreamConfig } from '../types';

interface XtreamCardProps {
  notify: (type: 'success' | 'error' | 'info', text: string) => void;
}

export const XtreamCard: React.FC<XtreamCardProps> = ({ notify }) => {
  const [cfg, setCfg] = useState<XtreamConfig | null>(null);
  const [showPass, setShowPass] = useState(false);
  const [saving, setSaving] = useState(false);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [expanded, setExpanded] = useState(false);

  useEffect(() => {
    api
      .getXtreamConfig()
      .then(setCfg)
      .catch(() => {
        // handled quietly if unconfigured
      });
  }, []);

  if (!cfg) return null;

  const serverUrl = window.location.origin;
  const qs = `username=${encodeURIComponent(cfg.username)}&password=${encodeURIComponent(cfg.password)}`;
  const playerApiUrl = `${serverUrl}/player_api.php?${qs}`;
  const xmltvPhpUrl = `${serverUrl}/xmltv.php?${qs}`;
  const getPhpUrl = `${serverUrl}/get.php?${qs}&type=m3u_plus&output=ts`;

  const doCopy = async (key: string, value: string, label: string) => {
    const ok = await copyToClipboard(value);
    if (ok) {
      setCopiedKey(key);
      notify('success', `Copied ${label}`);
      setTimeout(() => setCopiedKey(null), 1800);
    } else {
      notify('error', `Could not copy ${label} automatically`);
    }
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      const updated = await api.saveXtreamConfig(cfg);
      setCfg(updated);
      notify('success', 'Saved Xtream Codes server settings');
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to save Xtream settings');
    } finally {
      setSaving(false);
    }
  };

  const handleRegen = async () => {
    setSaving(true);
    try {
      const updated = await api.regenerateXtreamPassword();
      setCfg(updated);
      setShowPass(true);
      notify('info', 'Generated a new Xtream password');
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to regenerate password');
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5 space-y-4">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-white flex items-center gap-2">
            <Tv2 className="w-4 h-4 text-indigo-400" /> Xtream Codes API Server
            <span
              className={`text-[10px] font-semibold uppercase px-2 py-0.5 rounded-full ${
                cfg.enabled
                  ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30'
                  : 'bg-slate-800 text-slate-400'
              }`}
            >
              {cfg.enabled ? 'Enabled' : 'Disabled'}
            </span>
          </h2>
          <p className="text-xs text-slate-400 mt-0.5">
            Connect TiviMate, IPTV Smarters, Sparkle TV, iMPlayer, Televizo, or UHF using <strong>Xtream Codes Login</strong> — serves your combined channels, categories, and multi-profile EPG automatically.
          </p>
        </div>

        <label className="relative inline-flex items-center cursor-pointer shrink-0">
          <input
            type="checkbox"
            checked={cfg.enabled}
            onChange={(e) => setCfg({ ...cfg, enabled: e.target.checked })}
            className="sr-only peer"
          />
          <div className="w-11 h-6 bg-slate-700 rounded-full peer peer-checked:after:translate-x-full after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:rounded-full after:h-5 after:w-5 after:transition-all peer-checked:bg-indigo-500" />
        </label>
      </div>

      <form onSubmit={handleSave} className="space-y-4">
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3">
          {/* Server URL */}
          <div>
            <label className="block text-[11px] font-medium text-slate-400 mb-1">Server URL</label>
            <div className="flex items-center gap-1">
              <input
                value={serverUrl}
                readOnly
                className="w-full rounded-lg border border-slate-800 bg-slate-950 px-3 py-1.5 text-xs font-mono text-sky-300 select-all focus:outline-none"
              />
              <button
                type="button"
                onClick={() => doCopy('url', serverUrl, 'Server URL')}
                className="p-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 cursor-pointer shrink-0"
                title="Copy Server URL"
              >
                {copiedKey === 'url' ? (
                  <Check className="w-3.5 h-3.5 text-emerald-400" />
                ) : (
                  <Copy className="w-3.5 h-3.5" />
                )}
              </button>
            </div>
          </div>

          {/* Username */}
          <div>
            <label className="block text-[11px] font-medium text-slate-400 mb-1">Username</label>
            <div className="flex items-center gap-1">
              <input
                value={cfg.username}
                onChange={(e) => setCfg({ ...cfg, username: e.target.value })}
                required
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs font-mono text-white focus:border-sky-500 focus:outline-none"
              />
              <button
                type="button"
                onClick={() => doCopy('user', cfg.username, 'Username')}
                className="p-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 cursor-pointer shrink-0"
                title="Copy Username"
              >
                {copiedKey === 'user' ? (
                  <Check className="w-3.5 h-3.5 text-emerald-400" />
                ) : (
                  <Copy className="w-3.5 h-3.5" />
                )}
              </button>
            </div>
          </div>

          {/* Password */}
          <div>
            <label className="block text-[11px] font-medium text-slate-400 mb-1">Password</label>
            <div className="flex items-center gap-1">
              <input
                type={showPass ? 'text' : 'password'}
                value={cfg.password}
                onChange={(e) => setCfg({ ...cfg, password: e.target.value })}
                required
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs font-mono text-white focus:border-sky-500 focus:outline-none"
              />
              <button
                type="button"
                onClick={() => setShowPass((v) => !v)}
                className="p-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 cursor-pointer shrink-0"
                title={showPass ? 'Hide password' : 'Show password'}
              >
                {showPass ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
              </button>
              <button
                type="button"
                onClick={() => doCopy('pass', cfg.password, 'Password')}
                className="p-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 cursor-pointer shrink-0"
                title="Copy Password"
              >
                {copiedKey === 'pass' ? (
                  <Check className="w-3.5 h-3.5 text-emerald-400" />
                ) : (
                  <Copy className="w-3.5 h-3.5" />
                )}
              </button>
              <button
                type="button"
                onClick={handleRegen}
                disabled={saving}
                className="p-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-amber-300 cursor-pointer shrink-0"
                title="Generate random password"
              >
                <RefreshCw className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>

          {/* Stream Delivery Mode */}
          <div>
            <label className="block text-[11px] font-medium text-slate-400 mb-1">
              Stream Delivery Mode
            </label>
            <select
              value={cfg.stream_mode}
              onChange={(e) =>
                setCfg({ ...cfg, stream_mode: e.target.value as 'redirect' | 'proxy' })
              }
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white focus:border-sky-500 focus:outline-none"
            >
              <option value="redirect">302 Redirect (Direct, lowest latency)</option>
              <option value="proxy">Server Proxy (Relay through portal)</option>
            </select>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            className="inline-flex items-center gap-1 text-xs text-slate-400 hover:text-sky-300 cursor-pointer"
          >
            {expanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
            {expanded ? 'Hide direct Xtream URLs' : 'Show direct Xtream URLs (player_api.php / xmltv.php / get.php)'}
          </button>

          <button
            type="submit"
            disabled={saving}
            className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-500 hover:bg-indigo-400 disabled:opacity-50 px-3.5 py-1.5 text-xs font-semibold text-white cursor-pointer"
          >
            {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
            Save Xtream Settings
          </button>
        </div>

        {expanded && (
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-2.5 pt-2 border-t border-slate-800">
            {[
              { key: 'papi', label: 'Xtream Player API (player_api.php)', url: playerApiUrl },
              { key: 'xepg', label: 'Xtream XMLTV EPG (xmltv.php)', url: xmltvPhpUrl },
              { key: 'xget', label: 'Xtream M3U Plus (get.php)', url: getPhpUrl },
            ].map((item) => (
              <div
                key={item.key}
                className="rounded-xl border border-slate-800 bg-slate-950/70 px-3 py-2 flex items-center justify-between gap-2"
              >
                <div className="min-w-0">
                  <div className="text-[10px] text-slate-400">{item.label}</div>
                  <div className="text-[11px] font-mono text-indigo-300 truncate select-all">
                    {item.url}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => doCopy(item.key, item.url, item.label)}
                  className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 cursor-pointer shrink-0"
                >
                  {copiedKey === item.key ? (
                    <Check className="w-3.5 h-3.5 text-emerald-400" />
                  ) : (
                    <Copy className="w-3.5 h-3.5" />
                  )}
                </button>
              </div>
            ))}
          </div>
        )}
      </form>
    </section>
  );
};
