import React, { useEffect, useRef, useState } from 'react';
import {
  Sparkles,
  Settings2,
  PlugZap,
  Check,
  Loader2,
  X,
  ChevronDown,
  ChevronUp,
  ArrowRight,
  Save,
  RefreshCw,
  Terminal,
  Trash2,
} from 'lucide-react';
import { api } from '../api/client';
import type {
  AiMatchConfig,
  AiMatchLogEntry,
  AiMatchSuggestion,
  EpgCatalogProfile,
  M3uGroupItem,
  M3uSource,
} from '../types';

interface AiMatchPanelProps {
  sources: M3uSource[];
  sourceFilter: string;
  onSourceFilterChange: (sourceId: string) => void;
  enabledGroups: M3uGroupItem[];
  catalog: EpgCatalogProfile[];
  selectedProfiles: string[];
  onSelectedProfilesChange: (ids: string[]) => void;
  onClose: () => void;
  onApplied: () => Promise<void>;
  notify: (type: 'success' | 'error' | 'info', text: string) => void;
}

const DEFAULT_MODELS: Record<AiMatchConfig['provider'], string> = {
  gemini: 'gemini-3.5-flash-lite',
  grok: 'grok-3-mini',
  openai: 'gpt-4o-mini',
  openai_compatible: 'llama3.2',
};

export const AiMatchPanel: React.FC<AiMatchPanelProps> = ({
  sources,
  sourceFilter,
  onSourceFilterChange,
  enabledGroups,
  catalog,
  selectedProfiles,
  onSelectedProfilesChange,
  onClose,
  onApplied,
  notify,
}) => {
  const [config, setConfig] = useState<AiMatchConfig | null>(null);
  const [provider, setProvider] = useState<AiMatchConfig['provider']>('gemini');
  const [apiKey, setApiKey] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [model, setModel] = useState('gemini-3.5-flash-lite');
  const [minConfidence, setMinConfidence] = useState(0.75);
  const [batchSize, setBatchSize] = useState(20);
  const [showSettings, setShowSettings] = useState(false);

  const [targetGroup, setTargetGroup] = useState('');
  const [overwriteExisting, setOverwriteExisting] = useState(false);
  const [savingCfg, setSavingCfg] = useState(false);
  const [loadingModels, setLoadingModels] = useState(false);
  const [availableModels, setAvailableModels] = useState<Array<{ id: string; display_name: string }>>([]);
  const [testing, setTesting] = useState(false);
  const [running, setRunning] = useState(false);
  const [applying, setApplying] = useState(false);

  const [suggestions, setSuggestions] = useState<AiMatchSuggestion[]>([]);
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());
  const [activityLogs, setActivityLogs] = useState<AiMatchLogEntry[]>([]);
  const logBoxRef = useRef<HTMLDivElement | null>(null);
  const [lastRunMeta, setLastRunMeta] = useState<{
    processed: number;
    totalEligible: number;
    truncated: boolean;
    provider: string;
    model: string;
  } | null>(null);

  const appendLog = (level: AiMatchLogEntry['level'], message: string, ts?: string) => {
    const stamp =
      ts ||
      new Date().toLocaleTimeString([], {
        hour12: false,
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
      });
    setActivityLogs((prev) => [...prev.slice(-199), { ts: stamp, level, message }]);
  };

  useEffect(() => {
    if (logBoxRef.current) {
      logBoxRef.current.scrollTop = logBoxRef.current.scrollHeight;
    }
  }, [activityLogs]);

  useEffect(() => {
    api
      .getAiMatchConfig()
      .then((cfg) => {
        setConfig(cfg);
        setProvider(cfg.provider);
        setBaseUrl(cfg.base_url);
        setModel(cfg.model);
        setMinConfidence(cfg.min_confidence);
        setBatchSize(cfg.batch_size);
        if (!cfg.has_api_key && cfg.provider !== 'openai_compatible') {
          setShowSettings(true);
        }
        if (cfg.provider === 'openai_compatible' && !cfg.base_url) {
          setShowSettings(true);
        }
      })
      .catch(() => {
        setShowSettings(true);
      });
  }, []);

  const activeSavedPreview =
    config?.provider_key_previews?.[provider] ??
    (config?.provider === provider ? config.api_key_preview : '') ??
    '';
  const activeHasSavedKey = Boolean(activeSavedPreview);

  const handleProviderChange = (nextProv: AiMatchConfig['provider']) => {
    setProvider(nextProv);
    setAvailableModels([]);
    setApiKey('');
    const savedModelForProv = config?.provider_models?.[nextProv];
    setModel(savedModelForProv || DEFAULT_MODELS[nextProv]);
  };

  const handleLoadModels = async () => {
    setLoadingModels(true);
    appendLog('info', `Querying ${provider} for available models…`);
    try {
      const res = await api.listAiModels({
        provider,
        api_key: apiKey.trim() || undefined,
        base_url: baseUrl.trim(),
      });
      setAvailableModels(res.models);
      if (res.models.length === 0) {
        appendLog('warn', `No compatible chat models returned by ${provider}`);
        notify('info', `No compatible chat models returned by ${provider}`);
      } else {
        appendLog('success', `Loaded ${res.models.length} model(s) from ${provider}`);
        notify('success', `Loaded ${res.models.length} available ${provider} model(s)`);
        if (!res.models.some((m) => m.id === model)) {
          setModel(res.models[0].id);
        }
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to load available models';
      appendLog('error', msg);
      notify('error', msg);
    } finally {
      setLoadingModels(false);
    }
  };

  const handleSaveSettings = async (clearKey = false) => {
    setSavingCfg(true);
    try {
      const saved = await api.saveAiMatchConfig({
        provider,
        api_key: clearKey ? undefined : apiKey.trim() || undefined,
        clear_api_key: clearKey,
        base_url: baseUrl.trim(),
        model: model.trim() || DEFAULT_MODELS[provider],
        min_confidence: minConfidence,
        batch_size: batchSize,
      });
      setConfig(saved);
      setApiKey('');
      appendLog('info', `Saved AI settings: ${saved.provider} · ${saved.model} (min ${Math.round(saved.min_confidence * 100)}%)`);
      notify('success', `Saved AI matching settings (${saved.provider} · ${saved.model})`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to save AI settings';
      appendLog('error', msg);
      notify('error', msg);
    } finally {
      setSavingCfg(false);
    }
  };

  const handleTestAi = async () => {
    setTesting(true);
    appendLog('info', `Testing ${provider} (${model.trim() || DEFAULT_MODELS[provider]}) connectivity…`);
    try {
      const res = await api.testAiMatchConfig({
        provider,
        api_key: apiKey.trim() || undefined,
        base_url: baseUrl.trim(),
        model: model.trim() || DEFAULT_MODELS[provider],
      });
      appendLog('success', res.message || 'AI provider connected');
      notify('success', res.message || 'AI provider connected');
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'AI connection test failed';
      appendLog('error', msg);
      notify('error', msg);
    } finally {
      setTesting(false);
    }
  };

  const handleRunAi = async (dryRun: boolean) => {
    const profilesToUse =
      selectedProfiles.length > 0
        ? selectedProfiles
        : catalog.filter((p) => p.channel_count > 0).map((p) => p.profile_id);
    if (profilesToUse.length === 0) {
      notify('error', 'Select at least one EPG profile with generated XMLTV data');
      return;
    }

    // Auto-save unsaved API key / provider edits before running
    if (
      apiKey.trim() ||
      (config &&
        (provider !== config.provider ||
          model.trim() !== config.model ||
          baseUrl.trim() !== config.base_url ||
          minConfidence !== config.min_confidence ||
          batchSize !== config.batch_size))
    ) {
      await handleSaveSettings(false);
    }

    setRunning(true);
    try {
      const res = await api.runAiMatchStream(
        {
          source_id: sourceFilter || null,
          profile_ids: profilesToUse,
          groups: targetGroup ? [targetGroup] : undefined,
          overwrite_existing: overwriteExisting,
          dry_run: dryRun,
          min_confidence: minConfidence,
          max_channels: 250,
        },
        (entry) => appendLog(entry.level, entry.message, entry.ts)
      );

      setLastRunMeta({
        processed: res.processed,
        totalEligible: res.total_eligible,
        truncated: res.truncated,
        provider: res.provider,
        model: res.model,
      });

      if (dryRun) {
        setSuggestions(res.suggestions);
        setSelectedIds(new Set(res.suggestions.map((s) => s.channel_id)));
        if (res.suggestions.length === 0) {
          notify(
            'info',
            res.processed === 0
              ? 'All enabled channels in this scope are already mapped (check Overwrite to re-match).'
              : `Scanned ${res.processed} unmatched channel(s) — no AI matches above ${Math.round(minConfidence * 100)}% confidence.`
          );
        } else {
          notify(
            res.warning ? 'info' : 'success',
            res.warning
              ? `AI found ${res.suggestions.length} match(es) before pausing (${res.warning})`
              : `AI found ${res.suggestions.length} match suggestion(s) from ${res.processed} unmatched channel(s). Review & apply below.`
          );
        }
      } else {
        setSuggestions([]);
        setSelectedIds(new Set());
        notify(
          'success',
          `AI matched and applied ${res.applied_count} channel(s) (scanned ${res.processed} enabled channel(s))`
        );
        await onApplied();
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'AI matching failed';
      appendLog('error', msg);
      notify('error', msg);
    } finally {
      setRunning(false);
    }
  };

  const handleApplySelected = async () => {
    const chosen = suggestions.filter((s) => selectedIds.has(s.channel_id));
    if (chosen.length === 0) return;
    setApplying(true);
    appendLog('info', `Applying ${chosen.length} selected AI match(es)…`);
    try {
      const res = await api.applyAiMatches(
        chosen.map((s) => ({
          channel_id: s.channel_id,
          epg_profile_id: s.epg_profile_id,
          epg_channel_id: s.epg_channel_id,
        }))
      );
      appendLog('success', `Applied ${res.applied} AI EPG match(es) to playlist`);
      notify('success', `Applied ${res.applied} AI EPG match(es)`);
      setSuggestions((prev) => prev.filter((s) => !selectedIds.has(s.channel_id)));
      setSelectedIds(new Set());
      await onApplied();
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to apply AI matches';
      appendLog('error', msg);
      notify('error', msg);
    } finally {
      setApplying(false);
    }
  };

  const enabledChCount = enabledGroups.reduce((acc, g) => acc + g.enabled_count, 0);

  return (
    <section className="rounded-2xl border border-fuchsia-500/40 bg-fuchsia-950/15 p-5 space-y-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold text-white flex items-center gap-2">
            <Sparkles className="w-4 h-4 text-fuchsia-400" />
            AI-Assisted EPG Matcher (Enabled Groups Only)
            {config && (
              <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-slate-950 border border-fuchsia-500/30 text-fuchsia-200">
                {config.provider} · {config.model}
              </span>
            )}
          </h3>
          <p className="text-xs text-slate-400 mt-0.5">
            Uses AI (Gemini, xAI Grok, OpenAI, or local Ollama) to match tricky channel names, local city affiliates, and aliases that rule-based matching missed.
          </p>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={() => setShowSettings((v) => !v)}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-950 hover:bg-slate-800 px-2.5 py-1.5 text-xs text-slate-200 cursor-pointer"
          >
            <Settings2 className="w-3.5 h-3.5 text-fuchsia-400" />
            AI Settings
            {showSettings ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
          </button>
          <button onClick={onClose} className="text-slate-400 hover:text-white cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>
      </div>

      {/* AI Provider Settings Drawer */}
      {showSettings && (
        <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-4 space-y-3">
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div>
              <label className="block text-[11px] text-slate-400 mb-1">AI Provider</label>
              <select
                value={provider}
                onChange={(e) => handleProviderChange(e.target.value as AiMatchConfig['provider'])}
                className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white focus:border-fuchsia-500 focus:outline-none"
              >
                <option value="gemini">Google Gemini (Free tier available)</option>
                <option value="grok">xAI Grok (api.x.ai)</option>
                <option value="openai">OpenAI</option>
                <option value="openai_compatible">Local Ollama / OpenAI-Compatible</option>
              </select>
            </div>
            <div>
              <div className="flex items-center justify-between mb-1">
                <label className="block text-[11px] text-slate-400">Model</label>
                <button
                  type="button"
                  disabled={loadingModels}
                  onClick={handleLoadModels}
                  className="inline-flex items-center gap-1 text-[11px] text-fuchsia-300 hover:text-fuchsia-200 disabled:opacity-50 cursor-pointer"
                  title="Query your AI provider endpoint for models enabled on your key"
                >
                  {loadingModels ? (
                    <Loader2 className="w-3 h-3 animate-spin" />
                  ) : (
                    <RefreshCw className="w-3 h-3" />
                  )}
                  Load Available Models
                </button>
              </div>
              {availableModels.length > 0 ? (
                <div className="space-y-1.5">
                  <select
                    value={availableModels.some((m) => m.id === model) ? model : '__custom__'}
                    onChange={(e) => {
                      if (e.target.value !== '__custom__') {
                        setModel(e.target.value);
                      }
                    }}
                    className="w-full rounded-lg border border-fuchsia-500/40 bg-slate-900 px-2.5 py-1.5 text-xs font-mono text-white focus:border-fuchsia-400 focus:outline-none"
                  >
                    {!availableModels.some((m) => m.id === model) && (
                      <option value="__custom__">Custom: {model || '(enter below)'}</option>
                    )}
                    {availableModels.map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.id}
                        {m.display_name && m.display_name !== m.id ? ` — ${m.display_name}` : ''}
                      </option>
                    ))}
                  </select>
                  <input
                    value={model}
                    onChange={(e) => setModel(e.target.value)}
                    placeholder={DEFAULT_MODELS[provider]}
                    className="w-full rounded-lg border border-slate-800 bg-slate-950 px-2.5 py-1 text-[11px] font-mono text-slate-300 focus:border-fuchsia-500 focus:outline-none"
                  />
                </div>
              ) : (
                <input
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                  placeholder={DEFAULT_MODELS[provider]}
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs font-mono text-white focus:border-fuchsia-500 focus:outline-none"
                />
              )}
            </div>
            <div>
              <label className="block text-[11px] text-slate-400 mb-1">
                API Key {provider === 'openai_compatible' ? '(optional for local Ollama)' : ''}
              </label>
              <div className="flex gap-1.5">
                <input
                  type="password"
                  value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
                  placeholder={
                    activeHasSavedKey
                      ? `Saved (${activeSavedPreview}) — enter to replace`
                      : provider === 'gemini'
                      ? 'AIza...'
                      : provider === 'grok'
                      ? 'xai-...'
                      : provider === 'openai'
                      ? 'sk-...'
                      : 'Optional'
                  }
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs font-mono text-white focus:border-fuchsia-500 focus:outline-none"
                />
                {activeHasSavedKey && (
                  <button
                    type="button"
                    onClick={() => handleSaveSettings(true)}
                    disabled={savingCfg}
                    className="px-2 py-1 rounded-lg bg-slate-800 hover:bg-rose-950 text-[11px] text-slate-300 hover:text-rose-300 cursor-pointer shrink-0"
                    title={`Clear saved ${provider} API key`}
                  >
                    Clear
                  </button>
                )}
              </div>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            {provider === 'openai_compatible' && (
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Base URL</label>
                <input
                  value={baseUrl}
                  onChange={(e) => setBaseUrl(e.target.value)}
                  placeholder="http://192.168.1.10:11434/v1"
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs font-mono text-white focus:border-fuchsia-500 focus:outline-none"
                />
              </div>
            )}
            <div>
              <label className="block text-[11px] text-slate-400 mb-1">
                Min Confidence ({Math.round(minConfidence * 100)}%)
              </label>
              <select
                value={String(minConfidence)}
                onChange={(e) => setMinConfidence(Number(e.target.value))}
                className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white focus:border-fuchsia-500 focus:outline-none"
              >
                <option value="0.6">60% (More suggestions)</option>
                <option value="0.7">70% (Balanced)</option>
                <option value="0.75">75% (Recommended)</option>
                <option value="0.85">85% (Strict)</option>
                <option value="0.9">90% (Very Strict)</option>
              </select>
            </div>
            <div>
              <label className="block text-[11px] text-slate-400 mb-1">Batch Size</label>
              <select
                value={String(batchSize)}
                onChange={(e) => setBatchSize(Number(e.target.value))}
                className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white focus:border-fuchsia-500 focus:outline-none"
              >
                <option value="10">10 channels / request</option>
                <option value="20">20 channels / request (Recommended)</option>
                <option value="30">30 channels / request</option>
              </select>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <p className="text-[11px] text-slate-500">
              {provider === 'gemini'
                ? 'Get a free API key at aistudio.google.com, or set GEMINI_API_KEY env var.'
                : provider === 'grok'
                ? 'Uses xAI Grok API (api.x.ai/v1) or XAI_API_KEY env var. Click "Load Available Models" to pick a model.'
                : provider === 'openai'
                ? 'Uses OpenAI Chat Completions API (or OPENAI_API_KEY env var).'
                : 'Works with local Ollama (http://<lan-ip>:11434/v1), LM Studio, or OpenRouter.'}
            </p>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={testing || savingCfg}
                onClick={handleTestAi}
                className="inline-flex items-center gap-1.5 rounded-lg border border-fuchsia-500/40 bg-fuchsia-500/15 hover:bg-fuchsia-500/25 disabled:opacity-50 px-3 py-1.5 text-xs font-medium text-fuchsia-200 cursor-pointer"
              >
                {testing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <PlugZap className="w-3.5 h-3.5" />}
                Test AI
              </button>
              <button
                type="button"
                disabled={savingCfg}
                onClick={() => handleSaveSettings(false)}
                className="inline-flex items-center gap-1.5 rounded-lg bg-fuchsia-500 hover:bg-fuchsia-400 disabled:opacity-50 px-3 py-1.5 text-xs font-semibold text-slate-950 cursor-pointer"
              >
                {savingCfg ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
                Save Settings
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Scope Selection */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
        <div>
          <label className="block text-[11px] text-slate-400 mb-1">Playlist Source Scope</label>
          <select
            value={sourceFilter}
            onChange={(e) => {
              onSourceFilterChange(e.target.value);
              setTargetGroup('');
            }}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white focus:border-fuchsia-500 focus:outline-none"
          >
            <option value="">All Enabled Sources ({sources.filter((s) => s.enabled).length})</option>
            {sources.map((s) => (
              <option key={s.id} value={s.id} disabled={!s.enabled}>
                {s.name} ({s.source_type.toUpperCase()}){!s.enabled ? ' — disabled' : ''}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label className="block text-[11px] text-slate-400 mb-1">Enabled Group Scope</label>
          <select
            value={targetGroup}
            onChange={(e) => setTargetGroup(e.target.value)}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white focus:border-fuchsia-500 focus:outline-none"
          >
            <option value="">
              All Enabled Groups ({enabledGroups.length} groups · {enabledChCount} ch)
            </option>
            {enabledGroups.map((g) => (
              <option key={g.group} value={g.group}>
                {g.group} ({g.enabled_count} ch)
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* Target EPG Profiles */}
      <div className="flex flex-wrap gap-2">
        {catalog.map((p) => {
          const checked = selectedProfiles.includes(p.profile_id);
          return (
            <label
              key={p.profile_id}
              className={`inline-flex items-center gap-2 rounded-lg border px-3 py-1.5 text-xs cursor-pointer ${
                checked
                  ? 'border-fuchsia-500/60 bg-fuchsia-500/15 text-fuchsia-200'
                  : 'border-slate-800 bg-slate-950 text-slate-400'
              }`}
            >
              <input
                type="checkbox"
                checked={checked}
                onChange={(e) => {
                  if (e.target.checked) {
                    onSelectedProfilesChange([...selectedProfiles, p.profile_id]);
                  } else {
                    onSelectedProfilesChange(selectedProfiles.filter((id) => id !== p.profile_id));
                  }
                }}
                className="rounded border-slate-600 bg-slate-900 text-fuchsia-500"
              />
              <span className="font-medium">{p.profile_name}</span>
              <span className="font-mono text-[11px] text-slate-400">({p.channel_count} ch)</span>
            </label>
          );
        })}
      </div>

      {/* Action Buttons */}
      <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
        <label className="inline-flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
          <input
            type="checkbox"
            checked={overwriteExisting}
            onChange={(e) => setOverwriteExisting(e.target.checked)}
            className="rounded border-slate-600 bg-slate-900 text-fuchsia-500"
          />
          Include already-mapped channels (overwrite)
        </label>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={running || applying || enabledChCount === 0}
            onClick={() => handleRunAi(true)}
            className="inline-flex items-center gap-1.5 rounded-xl border border-fuchsia-500/50 bg-fuchsia-500/20 hover:bg-fuchsia-500/30 disabled:opacity-40 px-3.5 py-2 text-xs font-semibold text-fuchsia-100 cursor-pointer"
          >
            {running ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5" />}
            Preview AI Suggestions
          </button>
          <button
            type="button"
            disabled={running || applying || enabledChCount === 0}
            onClick={() => handleRunAi(false)}
            className="inline-flex items-center gap-1.5 rounded-xl bg-fuchsia-500 hover:bg-fuchsia-400 disabled:opacity-40 px-4 py-2 text-xs font-semibold text-slate-950 cursor-pointer"
          >
            {running ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Check className="w-3.5 h-3.5" />}
            AI Match &amp; Apply
          </button>
        </div>
      </div>

      {/* Compact Live AI Activity Log */}
      {(activityLogs.length > 0 || running || testing || loadingModels) && (
        <div className="rounded-xl border border-slate-800 bg-slate-950/90 overflow-hidden">
          <div className="px-3 py-1.5 border-b border-slate-800/80 flex items-center justify-between text-[11px]">
            <span className="inline-flex items-center gap-1.5 font-medium text-slate-300">
              <Terminal className="w-3.5 h-3.5 text-fuchsia-400" />
              AI Activity Log
              {(running || testing || loadingModels) && (
                <span className="inline-flex items-center gap-1 text-fuchsia-300 ml-1">
                  <Loader2 className="w-3 h-3 animate-spin" /> working…
                </span>
              )}
            </span>
            {activityLogs.length > 0 && !running && (
              <button
                type="button"
                onClick={() => setActivityLogs([])}
                className="inline-flex items-center gap-1 text-slate-500 hover:text-slate-300 cursor-pointer"
                title="Clear activity log"
              >
                <Trash2 className="w-3 h-3" /> Clear
              </button>
            )}
          </div>
          <div
            ref={logBoxRef}
            className="max-h-40 overflow-y-auto px-3 py-2 space-y-1 font-mono text-[11px] leading-relaxed"
          >
            {activityLogs.map((entry, i) => {
              const color =
                entry.level === 'success'
                  ? 'text-emerald-300'
                  : entry.level === 'warn'
                  ? 'text-amber-300'
                  : entry.level === 'error'
                  ? 'text-rose-300'
                  : 'text-slate-300';
              return (
                <div key={`${entry.ts}-${i}`} className="flex items-start gap-2">
                  <span className="text-slate-600 shrink-0">{entry.ts}</span>
                  <span className={`${color} break-words`}>{entry.message}</span>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Preview / Review Table */}
      {suggestions.length > 0 && (
        <div className="rounded-xl border border-fuchsia-500/30 bg-slate-950/80 overflow-hidden space-y-0">
          <div className="px-4 py-3 border-b border-slate-800 flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="text-slate-300">
              <strong className="text-fuchsia-300">{suggestions.length}</strong> AI match suggestion(s)
              {lastRunMeta && (
                <span className="text-slate-500 ml-1.5">
                  (scanned {lastRunMeta.processed}
                  {lastRunMeta.truncated ? ` of ${lastRunMeta.totalEligible} unmatched` : ''} via{' '}
                  {lastRunMeta.model})
                </span>
              )}
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setSelectedIds(new Set(suggestions.map((s) => s.channel_id)))}
                className="text-[11px] text-sky-300 hover:underline cursor-pointer"
              >
                Select All
              </button>
              <button
                type="button"
                onClick={() => setSelectedIds(new Set())}
                className="text-[11px] text-slate-400 hover:underline cursor-pointer"
              >
                None
              </button>
              <button
                type="button"
                disabled={applying || selectedIds.size === 0}
                onClick={handleApplySelected}
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500 hover:bg-emerald-400 disabled:opacity-40 px-3 py-1.5 text-xs font-semibold text-slate-950 cursor-pointer"
              >
                {applying ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Check className="w-3.5 h-3.5" />}
                Apply Selected ({selectedIds.size})
              </button>
            </div>
          </div>

          <div className="max-h-[360px] overflow-y-auto divide-y divide-slate-800/70">
            {suggestions.map((s) => {
              const checked = selectedIds.has(s.channel_id);
              const pct = Math.round(s.confidence * 100);
              const confColor =
                pct >= 90
                  ? 'bg-emerald-950/60 border-emerald-500/40 text-emerald-300'
                  : pct >= 80
                  ? 'bg-sky-950/60 border-sky-500/40 text-sky-300'
                  : 'bg-amber-950/60 border-amber-500/40 text-amber-300';
              return (
                <label
                  key={s.channel_id}
                  className="px-4 py-2.5 flex items-center justify-between gap-3 hover:bg-slate-900/60 cursor-pointer text-xs"
                >
                  <div className="flex items-center gap-3 min-w-0 flex-1">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={(e) => {
                        const next = new Set(selectedIds);
                        if (e.target.checked) next.add(s.channel_id);
                        else next.delete(s.channel_id);
                        setSelectedIds(next);
                      }}
                      className="rounded border-slate-600 bg-slate-900 text-emerald-500 shrink-0"
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="font-medium text-white truncate max-w-[240px]">
                          {s.channel_name}
                        </span>
                        <ArrowRight className="w-3.5 h-3.5 text-slate-500 shrink-0" />
                        <span className="font-mono text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-sky-300">
                          {s.epg_profile_id}
                        </span>
                        <span className="font-medium text-emerald-200 truncate max-w-[260px]">
                          {s.epg_display}
                        </span>
                      </div>
                      <div className="text-[11px] text-slate-400 mt-0.5 truncate">
                        <span className="text-slate-500">{s.channel_group}</span>
                        {s.reason ? ` · ${s.reason}` : ''}
                      </div>
                    </div>
                  </div>
                  <span className={`font-mono text-[11px] px-2 py-0.5 rounded border shrink-0 ${confColor}`}>
                    {pct}%
                  </span>
                </label>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
};
