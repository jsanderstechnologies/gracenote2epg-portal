import React, { useEffect, useMemo, useState } from 'react';
import {
  Save,
  Search,
  PlugZap,
  Plus,
  Trash2,
  ArrowUp,
  ArrowDown,
  Code2,
  SlidersHorizontal,
  History,
  RotateCcw,
  ExternalLink,
  CheckCircle2,
  AlertCircle,
  Loader2,
  Tv,
  Check,
} from 'lucide-react';
import { api, formatBytes, formatDateTime } from '../api/client';
import type {
  BackupItem,
  GracenoteSettings,
  ImageSourceItem,
  LineupDetectResult,
  LineupOption,
  LineupSearchResponse,
  TvhTestResult,
} from '../types';

const POSTAL_VALID_RE = /^(\d{5}|[A-Za-z]\d[A-Za-z]\s?\d[A-Za-z]\d)$/;

function renderTextWithLinks(text: string, fallbackHref?: string): React.ReactNode {
  const parts = text.split(/(https?:\/\/[^\s]+)/g);
  return parts.map((part, idx) => {
    if (/^https?:\/\//i.test(part)) {
      const href = fallbackHref && (part === 'https://www.tvtv.us/' || part === 'https://www.tvtv.ca/')
        ? fallbackHref
        : part;
      return (
        <a
          key={idx}
          href={href}
          target="_blank"
          rel="noopener noreferrer"
          className="text-sky-400 hover:text-sky-300 underline underline-offset-2"
        >
          {part}
        </a>
      );
    }
    return <React.Fragment key={idx}>{part}</React.Fragment>;
  });
}

interface ConfigPageProps {
  profileId: string;
  onConfigSaved: () => void;
  notify: (type: 'success' | 'error' | 'info', text: string) => void;
}

type ConfigSubTab = 'visual' | 'xml' | 'backups';

export const ConfigPage: React.FC<ConfigPageProps> = ({
  profileId,
  onConfigSaved,
  notify,
}) => {
  const [subTab, setSubTab] = useState<ConfigSubTab>('visual');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  const [settings, setSettings] = useState<GracenoteSettings | null>(null);
  const [imageSources, setImageSources] = useState<ImageSourceItem[]>([]);
  const [rawXml, setRawXml] = useState('');
  const [backups, setBackups] = useState<BackupItem[]>([]);
  const [configPath, setConfigPath] = useState('');

  const [newSourceUrl, setNewSourceUrl] = useState('');
  const [detecting, setDetecting] = useState(false);
  const [lineupResult, setLineupResult] = useState<LineupDetectResult | null>(null);

  const [searchingLineups, setSearchingLineups] = useState(false);
  const [lineupSearch, setLineupSearch] = useState<LineupSearchResponse | null>(null);
  const [lineupSearchError, setLineupSearchError] = useState('');
  const [lineupTypeFilter, setLineupTypeFilter] = useState<string>('ALL');
  const [lineupQuery, setLineupQuery] = useState('');

  const [testingTvh, setTestingTvh] = useState(false);
  const [tvhResult, setTvhResult] = useState<TvhTestResult | null>(null);

  const loadConfig = async () => {
    setLoading(true);
    try {
      const res = await api.getConfig(profileId);
      setSettings(res.settings);
      setImageSources(res.image_sources);
      setRawXml(res.raw_xml);
      setBackups(res.backups);
      setConfigPath(res.config_path);
      setLineupResult(null);
      setLineupSearch(null);
      setLineupSearchError('');
      setTvhResult(null);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to load configuration');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadConfig();
  }, [profileId]);

  // Automatically search available Gracenote lineups when a valid ZIP/postal code is entered
  useEffect(() => {
    const zip = (settings?.zipcode || '').trim();
    if (!POSTAL_VALID_RE.test(zip)) {
      setLineupSearch(null);
      setLineupSearchError('');
      return;
    }
    let cancelled = false;
    const timer = setTimeout(async () => {
      setSearchingLineups(true);
      setLineupSearchError('');
      try {
        const res = await api.searchLineups(zip);
        if (!cancelled) {
          setLineupSearch(res);
          setLineupTypeFilter('ALL');
        }
      } catch (err) {
        if (!cancelled) {
          setLineupSearchError(
            err instanceof Error ? err.message : 'Unable to fetch lineups for this location'
          );
        }
      } finally {
        if (!cancelled) setSearchingLineups(false);
      }
    }, 450);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [settings?.zipcode]);

  const handleManualLineupSearch = async () => {
    const zip = (settings?.zipcode || '').trim();
    if (!zip) return;
    setSearchingLineups(true);
    setLineupSearchError('');
    try {
      const res = await api.searchLineups(zip);
      setLineupSearch(res);
      setLineupTypeFilter('ALL');
      notify('success', `Found ${res.lineups.length} lineup(s) for ${res.postal_code}`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Lineup search failed';
      setLineupSearchError(msg);
      notify('error', msg);
    } finally {
      setSearchingLineups(false);
    }
  };

  const handleSelectLineup = (opt: LineupOption) => {
    setField('lineupid', opt.lineupid);
    notify('info', `Selected "${opt.name}" (${opt.lineupid}) — click Save Changes to apply`);
  };

  const lineupTypes = useMemo(() => {
    if (!lineupSearch) return ['ALL'];
    const types = Array.from(new Set(lineupSearch.lineups.map((l) => l.type)));
    return ['ALL', ...types];
  }, [lineupSearch]);

  const filteredLineups = useMemo(() => {
    if (!lineupSearch) return [];
    const q = lineupQuery.trim().toLowerCase();
    return lineupSearch.lineups.filter((l) => {
      if (lineupTypeFilter !== 'ALL' && l.type !== lineupTypeFilter) return false;
      if (!q) return true;
      return (
        l.name.toLowerCase().includes(q) ||
        l.location.toLowerCase().includes(q) ||
        l.lineupid.toLowerCase().includes(q) ||
        l.display_id.toLowerCase().includes(q)
      );
    });
  }, [lineupSearch, lineupTypeFilter, lineupQuery]);

  const isLineupSelected = (opt: LineupOption) => {
    const current = (settings?.lineupid || 'auto').trim().toLowerCase();
    if (opt.lineupid === 'auto') {
      return (
        current === 'auto' ||
        current === opt.display_id.toLowerCase() ||
        current === opt.api_lineup_id.toLowerCase()
      );
    }
    return (
      current === opt.lineupid.toLowerCase() ||
      current === opt.display_id.toLowerCase() ||
      current === opt.api_lineup_id.toLowerCase()
    );
  };

  const setField = <K extends keyof GracenoteSettings>(key: K, val: GracenoteSettings[K]) => {
    setSettings((prev) => (prev ? { ...prev, [key]: val } : prev));
  };

  const handleSaveVisual = async () => {
    if (!settings) return;
    setSaving(true);
    try {
      const res = await api.saveConfig(profileId, settings, imageSources);
      setSettings(res.settings);
      setImageSources(res.image_sources);
      setRawXml(res.raw_xml);
      setBackups(res.backups);
      onConfigSaved();
      notify('success', 'Saved gracenote2epg.xml configuration');
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to save configuration');
    } finally {
      setSaving(false);
    }
  };

  const handleSaveRawXml = async () => {
    setSaving(true);
    try {
      const res = await api.saveRawConfig(profileId, rawXml);
      setSettings(res.settings);
      setImageSources(res.image_sources);
      setRawXml(res.raw_xml);
      setBackups(res.backups);
      onConfigSaved();
      notify('success', 'Saved raw XML configuration');
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Invalid XML configuration');
    } finally {
      setSaving(false);
    }
  };

  const handleDetectLineup = async () => {
    if (!settings) return;
    setDetecting(true);
    try {
      const res = await api.detectLineup(settings.zipcode, settings.lineupid || 'auto');
      setLineupResult(res);
      notify('success', `Resolved lineup: ${res.api_lineup_id}`);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Lineup detection failed');
    } finally {
      setDetecting(false);
    }
  };

  const handleTestTvh = async () => {
    if (!settings) return;
    setTestingTvh(true);
    try {
      const res = await api.testTvheadend({
        url: settings.tvhurl,
        port: settings.tvhport,
        username: settings.usern,
        password: settings.passw,
      });
      setTvhResult(res);
      notify(res.ok ? 'success' : 'error', res.message);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'TVheadend test failed');
    } finally {
      setTestingTvh(false);
    }
  };

  const handleRestoreBackup = async (filename: string) => {
    if (!window.confirm(`Restore configuration from "${filename}"?`)) return;
    try {
      const res = await api.restoreConfigBackup(profileId, filename);
      setSettings(res.settings);
      setImageSources(res.image_sources);
      setRawXml(res.raw_xml);
      setBackups(res.backups);
      onConfigSaved();
      notify('success', `Restored configuration from ${filename}`);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Restore failed');
    }
  };

  const moveSource = (idx: number, dir: -1 | 1) => {
    const next = [...imageSources];
    const target = idx + dir;
    if (target < 0 || target >= next.length) return;
    [next[idx], next[target]] = [next[target], next[idx]];
    setImageSources(next);
  };

  const addSource = () => {
    const clean = newSourceUrl.trim();
    if (!clean) return;
    setImageSources([...imageSources, { url: clean, enabled: false }]);
    setNewSourceUrl('');
  };

  if (loading || !settings) {
    return (
      <div className="flex items-center justify-center py-24 text-slate-400 gap-2">
        <Loader2 className="w-5 h-5 animate-spin text-sky-400" /> Loading configuration…
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white tracking-tight">Configuration</h1>
          <p className="text-xs font-mono text-slate-400 mt-1">{configPath}</p>
        </div>

        <div className="flex items-center gap-2">
          <div className="inline-flex rounded-xl border border-slate-800 bg-slate-900 p-1">
            {[
              { id: 'visual' as const, label: 'Editor', icon: SlidersHorizontal },
              { id: 'xml' as const, label: 'Raw XML', icon: Code2 },
              { id: 'backups' as const, label: `Backups (${backups.length})`, icon: History },
            ].map((t) => {
              const Icon = t.icon;
              return (
                <button
                  key={t.id}
                  onClick={() => setSubTab(t.id)}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition cursor-pointer ${
                    subTab === t.id
                      ? 'bg-sky-500/20 text-sky-300'
                      : 'text-slate-400 hover:text-white'
                  }`}
                >
                  <Icon className="w-3.5 h-3.5" /> {t.label}
                </button>
              );
            })}
          </div>
          {subTab !== 'backups' && (
            <button
              onClick={subTab === 'visual' ? handleSaveVisual : handleSaveRawXml}
              disabled={saving}
              className="inline-flex items-center gap-1.5 rounded-xl bg-sky-500 hover:bg-sky-400 disabled:opacity-50 px-4 py-2 text-sm font-semibold text-slate-950 transition shadow-lg shadow-sky-500/20 cursor-pointer"
            >
              {saving ? <Loader2 className="w-4 h-4 animate-spin" /> : <Save className="w-4 h-4" />}
              Save Changes
            </button>
          )}
        </div>
      </div>

      {subTab === 'visual' && (
        <div className="space-y-6">
          {/* Location & Lineup */}
          <section className="rounded-2xl border border-slate-800 bg-slate-900/60 p-6 space-y-4">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
              <div>
                <h2 className="text-base font-semibold text-white">Location & Lineup</h2>
                <p className="text-xs text-slate-400">
                  Enter a US 5-digit ZIP or Canadian postal code to automatically list available OTA, Cable, and Satellite lineups.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {lineupSearch?.tvtv_url && (
                  <a
                    href={lineupSearch.tvtv_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-950 hover:bg-slate-800 px-3 py-1.5 text-xs font-medium text-sky-300 transition"
                  >
                    Open {lineupSearch.country === 'CAN' ? 'tvtv.ca' : 'tvtv.us'} ({lineupSearch.postal_code})
                    <ExternalLink className="w-3.5 h-3.5" />
                  </a>
                )}
                <button
                  type="button"
                  onClick={handleManualLineupSearch}
                  disabled={searchingLineups}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-sky-500/40 bg-sky-500/10 hover:bg-sky-500/20 px-3 py-1.5 text-xs font-medium text-sky-300 transition cursor-pointer"
                >
                  {searchingLineups ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Search className="w-3.5 h-3.5" />
                  )}
                  Search Lineups
                </button>
                <button
                  type="button"
                  onClick={handleDetectLineup}
                  disabled={detecting}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-950 hover:bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 transition cursor-pointer"
                >
                  {detecting ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Tv className="w-3.5 h-3.5 text-sky-400" />
                  )}
                  Verify Selected
                </button>
              </div>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  ZIP / Postal Code
                </label>
                <input
                  value={settings.zipcode}
                  onChange={(e) => setField('zipcode', e.target.value)}
                  placeholder="92101 or J3B1M4"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">Lineup ID</label>
                <input
                  value={settings.lineupid}
                  onChange={(e) => setField('lineupid', e.target.value)}
                  placeholder="auto, USA-CA04486-X, CAN-0004980-X"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white font-mono focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Guide Days (1–14)
                </label>
                <input
                  type="number"
                  min={1}
                  max={14}
                  value={settings.days}
                  onChange={(e) => setField('days', Number(e.target.value))}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                />
              </div>
            </div>

            {/* Auto-discovered Lineups Picker */}
            {(searchingLineups || lineupSearch || lineupSearchError) && (
              <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-4 space-y-3">
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                  <div className="flex items-center gap-2 text-xs font-semibold text-white">
                    {searchingLineups ? (
                      <>
                        <Loader2 className="w-3.5 h-3.5 animate-spin text-sky-400" />
                        <span>Searching available lineups for {settings.zipcode}…</span>
                      </>
                    ) : lineupSearch ? (
                      <>
                        <Tv className="w-3.5 h-3.5 text-sky-400" />
                        <span>
                          Available Lineups
                          {lineupSearch.resolved_city
                            ? ` — ${lineupSearch.resolved_city}, ${lineupSearch.resolved_province}`
                            : ''}{' '}
                          ({lineupSearch.postal_code})
                        </span>
                        <span className="text-[11px] font-normal text-slate-400">
                          · {lineupSearch.lineups.length} found
                        </span>
                      </>
                    ) : (
                      <span className="text-rose-300">Lineup search failed</span>
                    )}
                  </div>

                  {lineupSearch && lineupTypes.length > 2 && (
                    <div className="flex flex-wrap items-center gap-1">
                      {lineupTypes.map((tp) => (
                        <button
                          key={tp}
                          type="button"
                          onClick={() => setLineupTypeFilter(tp)}
                          className={`px-2 py-0.5 rounded-md text-[11px] font-medium transition cursor-pointer ${
                            lineupTypeFilter === tp
                              ? 'bg-sky-500/20 text-sky-300 border border-sky-500/40'
                              : 'bg-slate-900 text-slate-400 border border-slate-800 hover:text-white'
                          }`}
                        >
                          {tp}
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                {lineupSearchError && (
                  <div className="flex items-center gap-2 text-xs text-rose-300">
                    <AlertCircle className="w-4 h-4 shrink-0" />
                    <span>{lineupSearchError}</span>
                  </div>
                )}

                {lineupSearch && lineupSearch.lineups.length > 6 && (
                  <div className="relative max-w-sm">
                    <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2.5 top-2" />
                    <input
                      value={lineupQuery}
                      onChange={(e) => setLineupQuery(e.target.value)}
                      placeholder="Filter providers by name or ID…"
                      className="w-full rounded-lg border border-slate-800 bg-slate-900 pl-8 pr-3 py-1.5 text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
                    />
                  </div>
                )}

                {lineupSearch && filteredLineups.length > 0 && (
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2 max-h-72 overflow-y-auto pr-1">
                    {filteredLineups.map((opt) => {
                      const active = isLineupSelected(opt);
                      return (
                        <div
                          key={`${opt.lineupid}-${opt.name}`}
                          onClick={() => handleSelectLineup(opt)}
                          role="button"
                          tabIndex={0}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault();
                              handleSelectLineup(opt);
                            }
                          }}
                          className={`group flex items-start justify-between gap-2.5 rounded-xl border p-3 transition cursor-pointer ${
                            active
                              ? 'border-sky-500/70 bg-sky-500/15'
                              : 'border-slate-800 bg-slate-900/70 hover:border-slate-600'
                          }`}
                        >
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-1.5 flex-wrap">
                              <span
                                className={`text-[10px] font-semibold px-1.5 py-0.5 rounded uppercase ${
                                  opt.type === 'OTA'
                                    ? 'bg-emerald-500/20 text-emerald-300'
                                    : opt.type === 'CABLE'
                                    ? 'bg-indigo-500/20 text-indigo-300'
                                    : 'bg-amber-500/20 text-amber-300'
                                }`}
                              >
                                {opt.type}
                              </span>
                              <span className="text-xs font-semibold text-white truncate">
                                {opt.name}
                              </span>
                            </div>
                            <div className="mt-1 flex items-center gap-2 text-[11px] text-slate-400">
                              <code className="font-mono text-slate-300">{opt.lineupid}</code>
                              {opt.location && <span className="truncate">· {opt.location}</span>}
                            </div>
                          </div>

                          <div className="flex items-center gap-1.5 shrink-0">
                            {active && (
                              <span className="inline-flex items-center gap-0.5 text-[10px] font-semibold px-1.5 py-0.5 rounded bg-sky-500 text-slate-950">
                                <Check className="w-3 h-3" /> Selected
                              </span>
                            )}
                            <a
                              href={opt.tvtv_url}
                              target="_blank"
                              rel="noopener noreferrer"
                              onClick={(e) => e.stopPropagation()}
                              title={`Open ${opt.name} on ${lineupSearch.country === 'CAN' ? 'tvtv.ca' : 'tvtv.us'}`}
                              className="p-1.5 rounded-lg border border-slate-700/80 bg-slate-950 hover:bg-slate-800 text-sky-400 hover:text-sky-300 transition"
                            >
                              <ExternalLink className="w-3.5 h-3.5" />
                            </a>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            )}

            {lineupResult && (
              <div className="rounded-xl border border-sky-500/30 bg-sky-950/30 p-4 text-xs space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="font-semibold text-sky-200">
                    {lineupResult.description}
                    {lineupResult.resolved_city
                      ? ` — ${lineupResult.resolved_city}, ${lineupResult.resolved_province}`
                      : ''}
                  </div>
                  <a
                    href={lineupResult.tvtv_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 text-sky-400 hover:text-sky-300 underline underline-offset-2"
                  >
                    Open tvtv guide for {lineupResult.postal_code}{' '}
                    <ExternalLink className="w-3 h-3" />
                  </a>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-slate-300">
                  <div>
                    API Lineup ID:{' '}
                    <code className="font-mono text-white">{lineupResult.api_lineup_id}</code>
                  </div>
                  <div>
                    tvtv ID:{' '}
                    <code className="font-mono text-white">{lineupResult.tvtv_lineup_id}</code>
                  </div>
                </div>
                {lineupResult.instructions.length > 0 && (
                  <ul className="list-disc list-inside text-slate-400 space-y-0.5 pt-1">
                    {lineupResult.instructions.map((ins, i) => (
                      <li key={i}>{renderTextWithLinks(ins, lineupResult.tvtv_url)}</li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </section>

          {/* Metadata, Language & Display */}
          <section className="rounded-2xl border border-slate-800 bg-slate-900/60 p-6 space-y-4">
            <div>
              <h2 className="text-base font-semibold text-white">
                Extended Metadata, Language & Display
              </h2>
              <p className="text-xs text-slate-400">
                Control series/movie detail enrichment, enhanced descriptions, genres, icons, and station filtering.
              </p>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
              {[
                {
                  key: 'xdetails' as const,
                  label: 'Extended Details (xdetails)',
                  desc: 'Cast/crew credits, series art & rich categories',
                },
                {
                  key: 'xdesc' as const,
                  label: 'Enhanced Descriptions (xdesc)',
                  desc: 'Append year, rating, NEW/LIVE/CC tags',
                },
                {
                  key: 'langdetect' as const,
                  label: 'Language Detection',
                  desc: 'Auto-detect EN/FR/ES & translate categories',
                },
                {
                  key: 'stitle' as const,
                  label: 'Safe Titles (stitle)',
                  desc: 'Replace \\/*?:| with _ for filesystems',
                },
              ].map((toggle) => (
                <label
                  key={toggle.key}
                  className="flex items-start gap-3 rounded-xl border border-slate-800 bg-slate-950/60 p-3.5 cursor-pointer hover:border-slate-700"
                >
                  <input
                    type="checkbox"
                    checked={Boolean(settings[toggle.key])}
                    onChange={(e) => setField(toggle.key, e.target.checked)}
                    className="mt-0.5 rounded border-slate-600 bg-slate-900 text-sky-500 focus:ring-sky-500"
                  />
                  <div>
                    <div className="text-xs font-medium text-white">{toggle.label}</div>
                    <div className="text-[11px] text-slate-400 mt-0.5">{toggle.desc}</div>
                  </div>
                </label>
              ))}
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-4 pt-1">
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Genre Mode (epgenre)
                </label>
                <select
                  value={settings.epgenre}
                  onChange={(e) => setField('epgenre', e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                >
                  <option value="0">0 — None</option>
                  <option value="1">1 — Primary genre only</option>
                  <option value="2">2 — EIT categories</option>
                  <option value="3">3 — All genres (recommended)</option>
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Icon Mode (epicon)
                </label>
                <select
                  value={settings.epicon}
                  onChange={(e) => setField('epicon', e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                >
                  <option value="0">0 — No icons</option>
                  <option value="1">1 — Series + episode icons (recommended)</option>
                  <option value="2">2 — Episode icons only</option>
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Station Filter IDs (slist — empty = all)
                </label>
                <input
                  value={settings.slist}
                  onChange={(e) => setField('slist', e.target.value)}
                  placeholder="e.g. 12345,67890 (or use Station Picker)"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white font-mono focus:border-sky-500 focus:outline-none"
                />
              </div>
            </div>
          </section>

          {/* Cache, Retention & Performance */}
          <section className="rounded-2xl border border-slate-800 bg-slate-900/60 p-6 space-y-4">
            <div>
              <h2 className="text-base font-semibold text-white">
                Cache, Retention & Adaptive Download Performance
              </h2>
              <p className="text-xs text-slate-400">
                Fine-tune guide refresh window, backup pruning, log rotation, and parallel worker concurrency.
              </p>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Cache Retention Days (redays)
                </label>
                <input
                  type="number"
                  min={1}
                  max={30}
                  value={settings.redays}
                  onChange={(e) => setField('redays', Number(e.target.value))}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Refresh Window Hours (0–168)
                </label>
                <input
                  type="number"
                  min={0}
                  max={168}
                  value={settings.refresh}
                  onChange={(e) => setField('refresh', Number(e.target.value))}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Parallel Workers (dlworkers)
                </label>
                <select
                  value={settings.dlworkers}
                  onChange={(e) => setField('dlworkers', e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                >
                  <option value="auto">auto (adaptive, recommended)</option>
                  <option value="1">1 (sequential)</option>
                  {[2, 3, 4, 5, 6, 7, 8].map((n) => (
                    <option key={n} value={String(n)}>
                      {n} workers
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Threshold (dlthreshold)
                </label>
                <input
                  value={settings.dlthreshold}
                  onChange={(e) => setField('dlthreshold', e.target.value)}
                  placeholder="auto or number (e.g. 500)"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white font-mono focus:border-sky-500 focus:outline-none"
                />
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">Log Rotation</label>
                <select
                  value={settings.logrotate}
                  onChange={(e) => setField('logrotate', e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                >
                  <option value="true">true (daily)</option>
                  <option value="daily">daily</option>
                  <option value="weekly">weekly</option>
                  <option value="monthly">monthly</option>
                  <option value="false">false (disabled)</option>
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Log Retention (relogs)
                </label>
                <input
                  value={settings.relogs}
                  onChange={(e) => setField('relogs', e.target.value)}
                  placeholder="30, weekly, monthly, unlimited"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  XMLTV Backup Retention (rexmltv)
                </label>
                <input
                  value={settings.rexmltv}
                  onChange={(e) => setField('rexmltv', e.target.value)}
                  placeholder="7, weekly, monthly, unlimited"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Config Backups Kept (reconf)
                </label>
                <input
                  value={settings.reconf}
                  onChange={(e) => setField('reconf', e.target.value)}
                  placeholder="10 or unlimited"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                />
              </div>
            </div>
          </section>

          {/* TVheadend Integration */}
          <section className="rounded-2xl border border-slate-800 bg-slate-900/60 p-6 space-y-4">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
              <div>
                <h2 className="text-base font-semibold text-white">TVheadend Integration</h2>
                <p className="text-xs text-slate-400">
                  Optional: automatically filter EPG stations to only channels enabled in TVheadend.
                </p>
              </div>
              <button
                type="button"
                onClick={handleTestTvh}
                disabled={testingTvh}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-950 hover:bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 transition cursor-pointer"
              >
                {testingTvh ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <PlugZap className="w-3.5 h-3.5 text-emerald-400" />
                )}
                Test Connection
              </button>
            </div>

            <div className="flex flex-wrap gap-5">
              {[
                { key: 'tvhoff' as const, label: 'Enable TVheadend Integration (tvhoff)' },
                { key: 'tvhmatch' as const, label: 'Filter by TVH Channels (tvhmatch)' },
                { key: 'chmatch' as const, label: 'Channel Number Matching (chmatch)' },
              ].map((t) => (
                <label key={t.key} className="inline-flex items-center gap-2 text-xs text-slate-200 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={Boolean(settings[t.key])}
                    onChange={(e) => setField(t.key, e.target.checked)}
                    className="rounded border-slate-600 bg-slate-900 text-sky-500"
                  />
                  {t.label}
                </label>
              ))}
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">Host / IP</label>
                <input
                  value={settings.tvhurl}
                  onChange={(e) => setField('tvhurl', e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">Port</label>
                <input
                  value={settings.tvhport}
                  onChange={(e) => setField('tvhport', e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Username (optional)
                </label>
                <input
                  value={settings.usern}
                  onChange={(e) => setField('usern', e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Password (optional)
                </label>
                <input
                  type="password"
                  value={settings.passw}
                  onChange={(e) => setField('passw', e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                />
              </div>
            </div>

            {tvhResult && (
              <div
                className={`rounded-xl border p-3.5 text-xs flex items-start gap-2.5 ${
                  tvhResult.ok
                    ? 'border-emerald-500/30 bg-emerald-950/30 text-emerald-200'
                    : 'border-rose-500/30 bg-rose-950/30 text-rose-200'
                }`}
              >
                {tvhResult.ok ? (
                  <CheckCircle2 className="w-4 h-4 shrink-0 text-emerald-400 mt-0.5" />
                ) : (
                  <AlertCircle className="w-4 h-4 shrink-0 text-rose-400 mt-0.5" />
                )}
                <div>{tvhResult.message}</div>
              </div>
            )}
          </section>

          {/* Image Sources */}
          <section className="rounded-2xl border border-slate-800 bg-slate-900/60 p-6 space-y-4">
            <div>
              <h2 className="text-base font-semibold text-white">Image Source Mirrors (&lt;imagesources&gt;)</h2>
              <p className="text-xs text-slate-400">
                The first <strong>enabled</strong> host is written into XMLTV icon URLs. Reorder priority or add a custom mirror.
              </p>
            </div>

            <div className="space-y-2">
              {imageSources.map((src, idx) => (
                <div
                  key={`${src.url}-${idx}`}
                  className="flex items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-950/60 px-3.5 py-2.5"
                >
                  <label className="flex items-center gap-3 min-w-0 flex-1 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={src.enabled}
                      onChange={(e) => {
                        const next = [...imageSources];
                        next[idx] = { ...src, enabled: e.target.checked };
                        setImageSources(next);
                      }}
                      className="rounded border-slate-600 bg-slate-900 text-sky-500"
                    />
                    <span className="text-xs font-mono text-slate-200 truncate">{src.url}</span>
                    {src.enabled &&
                      imageSources.findIndex((s) => s.enabled) === idx && (
                        <span className="text-[10px] font-semibold uppercase px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300 shrink-0">
                          Active
                        </span>
                      )}
                  </label>
                  <div className="flex items-center gap-1 shrink-0">
                    <button
                      type="button"
                      onClick={() => moveSource(idx, -1)}
                      disabled={idx === 0}
                      className="p-1 rounded text-slate-400 hover:text-white disabled:opacity-30 cursor-pointer"
                    >
                      <ArrowUp className="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => moveSource(idx, 1)}
                      disabled={idx === imageSources.length - 1}
                      className="p-1 rounded text-slate-400 hover:text-white disabled:opacity-30 cursor-pointer"
                    >
                      <ArrowDown className="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => setImageSources(imageSources.filter((_, i) => i !== idx))}
                      className="p-1 rounded text-rose-400 hover:text-rose-300 cursor-pointer"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              ))}
            </div>

            <div className="flex gap-2">
              <input
                value={newSourceUrl}
                onChange={(e) => setNewSourceUrl(e.target.value)}
                placeholder="https://custom-mirror.example.com/assets"
                className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs font-mono text-white focus:border-sky-500 focus:outline-none"
              />
              <button
                type="button"
                onClick={addSource}
                className="inline-flex items-center gap-1 rounded-lg bg-slate-800 hover:bg-slate-700 px-3 py-2 text-xs font-medium text-slate-200 cursor-pointer"
              >
                <Plus className="w-3.5 h-3.5" /> Add Mirror
              </button>
            </div>
          </section>
        </div>
      )}

      {subTab === 'xml' && (
        <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5 space-y-3">
          <p className="text-xs text-slate-400">
            Edit <code className="font-mono text-slate-200">gracenote2epg.xml</code> directly. XML syntax and settings are validated before saving, and a backup is created automatically.
          </p>
          <textarea
            value={rawXml}
            onChange={(e) => setRawXml(e.target.value)}
            rows={26}
            spellCheck={false}
            className="w-full rounded-xl border border-slate-700 bg-slate-950 p-4 font-mono text-xs text-sky-100 leading-relaxed focus:border-sky-500 focus:outline-none"
          />
        </div>
      )}

      {subTab === 'backups' && (
        <div className="rounded-2xl border border-slate-800 bg-slate-900/60 overflow-hidden">
          <div className="px-5 py-4 border-b border-slate-800">
            <h2 className="text-base font-semibold text-white">Configuration Backups</h2>
            <p className="text-xs text-slate-400">
              Automatically created before configuration saves or schema migrations.
            </p>
          </div>
          {backups.length === 0 ? (
            <div className="px-5 py-10 text-center text-sm text-slate-400">
              No configuration backups yet.
            </div>
          ) : (
            <div className="divide-y divide-slate-800">
              {backups.map((b) => (
                <div key={b.filename} className="px-5 py-3.5 flex items-center justify-between gap-4">
                  <div>
                    <div className="text-sm font-mono text-white">{b.filename}</div>
                    <div className="text-xs text-slate-400">
                      {formatBytes(b.size_bytes)} · {formatDateTime(b.modified_at)}
                    </div>
                  </div>
                  <button
                    onClick={() => handleRestoreBackup(b.filename)}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 px-3 py-1.5 text-xs font-medium text-sky-300 cursor-pointer"
                  >
                    <RotateCcw className="w-3.5 h-3.5" /> Restore
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
};
