import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  ListVideo,
  Plus,
  RefreshCw,
  Trash2,
  Wand2,
  Copy,
  Check,
  Download,
  Search,
  Link2,
  Upload,
  FileText,
  X,
  CheckCircle2,
  AlertCircle,
  Loader2,
  Edit3,
  Unlink,
  ChevronLeft,
  ChevronRight,
  ChevronDown,
  ChevronUp,
  SlidersHorizontal,
  Tv,
  PlugZap,
  FolderKanban,
  Play,
  Sparkles,
} from 'lucide-react';
import { api, copyToClipboard, formatDateTime } from '../api/client';
import { AiMatchPanel } from '../components/AiMatchPanel';
import { XtreamCard } from '../components/XtreamCard';
import type {
  DeepMatchCandidate,
  EpgCatalogProfile,
  EpgChannel,
  M3uChannel,
  M3uCombinedSummary,
  M3uGroupItem,
  M3uOutputConfig,
  M3uSource,
  StalkerSourceConfig,
  StalkerTestResult,
} from '../types';

const DEFAULT_OUTPUT_CONFIG: M3uOutputConfig = {
  only_mapped_channels: true,
  use_epg_channel_number: true,
  use_epg_channel_name: true,
  use_epg_logo: true,
  epg_name_style: 'clean',
  auto_match_on_import: true,
};

const CHNO_PARSE_RE = /^\s*(\d+)(?:[.\-](\d+))?(.*)$/;

function parseChannelNumberKey(raw?: string | null): [number, number, number, string, string] {
  const text = (raw || '').trim();
  if (!text) return [1, 0, 0, '', ''];
  const m = CHNO_PARSE_RE.exec(text);
  if (m) {
    const major = parseInt(m[1], 10);
    const minor = m[2] !== undefined ? parseInt(m[2], 10) : 0;
    const suffix = (m[3] || '').trim().toLowerCase();
    return [0, major, minor, suffix, text.toLowerCase()];
  }
  return [1, 0, 0, text.toLowerCase(), text.toLowerCase()];
}

function compareChannelNumbers(aRaw?: string | null, bRaw?: string | null): number {
  const a = parseChannelNumberKey(aRaw);
  const b = parseChannelNumberKey(bRaw);
  if (a[0] !== b[0]) return a[0] - b[0];
  if (a[1] !== b[1]) return a[1] - b[1];
  if (a[2] !== b[2]) return a[2] - b[2];
  if (a[3] !== b[3]) return a[3].localeCompare(b[3]);
  return a[4].localeCompare(b[4]);
}

function formatEpgChannelName(
  meta: EpgChannel,
  style: M3uOutputConfig['epg_name_style']
): string {
  const primary = (meta.primary_name || '').trim();
  const callSign = (meta.call_sign || '').trim();
  const chNum = (meta.channel_number || '').trim();
  const displayNames = (meta.display_names || []).map((d) => d.trim()).filter(Boolean);

  if (style === 'primary') return primary || callSign || meta.channel_id;
  if (style === 'callsign') return callSign || primary || meta.channel_id;

  let base = callSign;
  if (!base && primary) {
    base = chNum && primary.startsWith(`${chNum} `) ? primary.slice(chNum.length + 1).trim() : primary;
  }
  if (!base) base = primary || meta.channel_id;

  let affiliate = '';
  for (const dn of displayNames) {
    if (dn === chNum || dn === primary || dn.toLowerCase() === base.toLowerCase()) continue;
    if (/^\d+(?:\.\d+)?$/.test(dn)) continue;
    affiliate = dn;
    break;
  }
  if (
    affiliate &&
    !base.toLowerCase().includes(affiliate.toLowerCase()) &&
    !affiliate.toLowerCase().includes(base.toLowerCase())
  ) {
    return `${base} (${affiliate})`;
  }
  return base;
}

interface M3uPageProps {
  xmltvKeyRequired: boolean;
  notify: (type: 'success' | 'error' | 'info', text: string) => void;
}

const PAGE_SIZE = 50;

export const M3uPage: React.FC<M3uPageProps> = ({ xmltvKeyRequired, notify }) => {
  const [sources, setSources] = useState<M3uSource[]>([]);
  const [summary, setSummary] = useState<M3uCombinedSummary | null>(null);
  const [outputConfig, setOutputConfig] = useState<M3uOutputConfig>(DEFAULT_OUTPUT_CONFIG);
  const [savingOutputCfg, setSavingOutputCfg] = useState(false);
  const [channels, setChannels] = useState<M3uChannel[]>([]);
  const [groups, setGroups] = useState<string[]>([]);
  const [outputGroups, setOutputGroups] = useState<string[]>([]);
  const [catalog, setCatalog] = useState<EpgCatalogProfile[]>([]);

  // Multi-select channels for Output / XC Group assignment
  const [selectedChannelIds, setSelectedChannelIds] = useState<Set<number>>(new Set());
  const lastSelectedIdxRef = useRef<number | null>(null);
  const [bulkGroupTarget, setBulkGroupTarget] = useState<string>('__new__');
  const [newOutputGroupName, setNewOutputGroupName] = useState('');
  const [applyingBulkGroup, setApplyingBulkGroup] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);

  // Filters & sorting
  const [sourceFilter, setSourceFilter] = useState('');
  const [groupFilter, setGroupFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState<'all' | 'mapped' | 'unmapped' | 'disabled'>('all');
  const [showDisabledGroups, setShowDisabledGroups] = useState(false);
  const [sortBy, setSortBy] = useState<'chno_asc' | 'chno_desc' | 'name_asc' | 'playlist'>('chno_asc');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);

  // Copy feedback
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  // Add / Edit Source Modal
  const [showAddModal, setShowAddModal] = useState(false);
  const [addTab, setAddTab] = useState<'url' | 'upload' | 'paste' | 'stalker'>('url');
  const [editingStalkerId, setEditingStalkerId] = useState<string | null>(null);
  const [newId, setNewId] = useState('');
  const [newName, setNewName] = useState('');
  const [newUrl, setNewUrl] = useState('');
  const [newPaste, setNewPaste] = useState('');
  const [newFile, setNewFile] = useState<File | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // Stalker Emulator Form State
  const [stalkerPortalUrl, setStalkerPortalUrl] = useState('');
  const [stalkerMac, setStalkerMac] = useState('00:1A:79:');
  const [stalkerUser, setStalkerUser] = useState('');
  const [stalkerPass, setStalkerPass] = useState('');
  const [stalkerStbType, setStalkerStbType] = useState('MAG250');
  const [stalkerTimezone, setStalkerTimezone] = useState(
    () => Intl.DateTimeFormat().resolvedOptions().timeZone || 'America/Chicago'
  );
  const [stalkerStreamMode, setStalkerStreamMode] = useState<'redirect' | 'proxy'>('proxy');
  const [stalkerSn, setStalkerSn] = useState('');
  const [stalkerDevId, setStalkerDevId] = useState('');
  const [stalkerDevId2, setStalkerDevId2] = useState('');
  const [stalkerSig, setStalkerSig] = useState('');
  const [showStalkerAdv, setShowStalkerAdv] = useState(false);
  const [stalkerTesting, setStalkerTesting] = useState(false);
  const [stalkerTestResult, setStalkerTestResult] = useState<{
    ok: boolean;
    message: string;
    detail?: StalkerTestResult;
  } | null>(null);

  // Groups Manager Panel (open by default between Sources and Channel Table)
  const [showGroupsPanel, setShowGroupsPanel] = useState(true);
  const [groupItems, setGroupItems] = useState<M3uGroupItem[]>([]);
  const [groupSearch, setGroupSearch] = useState('');
  const [groupViewFilter, setGroupViewFilter] = useState<'all' | 'enabled' | 'disabled'>('all');
  const [togglingGroups, setTogglingGroups] = useState(false);

  // Auto-Match & AI Match Panels
  const [showAutoMatch, setShowAutoMatch] = useState(false);
  const [showAiMatch, setShowAiMatch] = useState(false);
  const [selectedProfiles, setSelectedProfiles] = useState<string[]>([]);
  const [autoMatchGroup, setAutoMatchGroup] = useState('');
  const [matchByNumber, setMatchByNumber] = useState(true);
  const [overwriteExisting, setOverwriteExisting] = useState(false);
  const [importAutoMatch, setImportAutoMatch] = useState(true);

  // EPG Channel Picker Modal
  const [mappingTarget, setMappingTarget] = useState<M3uChannel | null>(null);
  const [pickerProfileId, setPickerProfileId] = useState('');
  const [pickerQuery, setPickerQuery] = useState('');
  const [deepSuggestions, setDeepSuggestions] = useState<DeepMatchCandidate[]>([]);
  const [enablingChannelId, setEnablingChannelId] = useState<number | null>(null);

  // Channel stream probe state
  const [testingChannelId, setTestingChannelId] = useState<number | null>(null);

  // Channel Edit Modal (custom chno / name / group / logo)
  const [editingChannel, setEditingChannel] = useState<M3uChannel | null>(null);
  const [editChno, setEditChno] = useState('');
  const [editName, setEditName] = useState('');
  const [editGroup, setEditGroup] = useState('');
  const [editLogo, setEditLogo] = useState('');

  const loadCatalog = async () => {
    try {
      const catRes = await api.getEpgCatalog();
      setCatalog(catRes.profiles);
      setSelectedProfiles((prev) =>
        prev.length > 0 ? prev : catRes.profiles.filter((p) => p.channel_count > 0).map((p) => p.profile_id)
      );
    } catch {
      // handled in loadAll
    }
  };

  const loadAll = async () => {
    try {
      const [sumRes, chRes, grpRes] = await Promise.all([
        api.getM3uSummary(),
        api.listM3uChannels({
          source_id: sourceFilter || undefined,
          group: groupFilter || undefined,
          status: statusFilter,
          q: search || undefined,
          include_disabled_groups: showDisabledGroups,
        }),
        api.listM3uGroups(sourceFilter || undefined),
      ]);
      setSources(sumRes.sources);
      setSummary(chRes.summary);
      if (chRes.summary?.output_config) {
        setOutputConfig(chRes.summary.output_config);
      }
      setChannels(chRes.channels);
      setGroups(chRes.groups);
      const nextOutGroups = chRes.output_groups || chRes.groups;
      setOutputGroups(nextOutGroups);
      setSelectedChannelIds((prev) => {
        if (prev.size === 0) return prev;
        const liveIds = new Set(chRes.channels.map((c) => c.id));
        const kept = new Set<number>();
        prev.forEach((id) => {
          if (liveIds.has(id)) kept.add(id);
        });
        return kept;
      });
      if (groupFilter && !chRes.groups.includes(groupFilter)) {
        setGroupFilter('');
      }
      setGroupItems(grpRes.groups);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to load M3U data');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadCatalog();
  }, []);

  useEffect(() => {
    setPage(1);
    const timer = setTimeout(loadAll, 150);
    return () => clearTimeout(timer);
  }, [sourceFilter, groupFilter, statusFilter, search, showDisabledGroups]);

  const epgLookup = useMemo(() => {
    const map = new Map<string, EpgChannel>();
    for (const prof of catalog) {
      for (const ch of prof.channels) {
        map.set(`${prof.profile_id}::${ch.channel_id}`, ch);
      }
    }
    return map;
  }, [catalog]);

  const filteredGroupItems = useMemo(() => {
    const q = groupSearch.trim().toLowerCase();
    return groupItems.filter((g) => {
      if (groupViewFilter === 'enabled' && !g.enabled) return false;
      if (groupViewFilter === 'disabled' && g.enabled) return false;
      if (q && !g.group.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [groupItems, groupSearch, groupViewFilter]);

  const handleToggleGroups = async (targetGroups: string[], enabled: boolean) => {
    if (targetGroups.length === 0) return;
    setTogglingGroups(true);
    try {
      const res = await api.toggleM3uGroups({
        groups: targetGroups,
        enabled,
        source_id: sourceFilter || null,
      });
      setGroupItems(res.groups);
      setSummary(res.summary);
      notify(
        'success',
        `${enabled ? 'Enabled' : 'Disabled'} ${targetGroups.length} group(s) (${res.updated} channel(s))`
      );
      await loadAll();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to update groups');
    } finally {
      setTogglingGroups(false);
    }
  };

  const handleOutputConfigChange = async (patch: Partial<M3uOutputConfig>) => {
    const next: M3uOutputConfig = { ...outputConfig, ...patch };
    setOutputConfig(next);
    setSavingOutputCfg(true);
    try {
      const res = await api.saveM3uOutputConfig(next);
      setOutputConfig(res.output_config);
      setSummary(res.summary);
      notify('success', 'Updated M3U & Xtream output rules');
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to save output rules');
      await loadAll();
    } finally {
      setSavingOutputCfg(false);
    }
  };

  const handleCopy = async (key: string, text: string) => {
    const ok = await copyToClipboard(text);
    if (ok) {
      setCopiedKey(key);
      notify('success', 'Copied URL to clipboard');
      setTimeout(() => setCopiedKey(null), 2000);
    } else {
      notify('error', 'Could not copy automatically — select the URL text to copy it');
    }
  };

  const resetAddForm = () => {
    setEditingStalkerId(null);
    setNewId('');
    setNewName('');
    setNewUrl('');
    setNewPaste('');
    setNewFile(null);
    setStalkerPortalUrl('');
    setStalkerMac('00:1A:79:');
    setStalkerUser('');
    setStalkerPass('');
    setStalkerStbType('MAG250');
    setStalkerTimezone(Intl.DateTimeFormat().resolvedOptions().timeZone || 'America/Chicago');
    setStalkerStreamMode('proxy');
    setStalkerSn('');
    setStalkerDevId('');
    setStalkerDevId2('');
    setStalkerSig('');
    setShowStalkerAdv(false);
    setStalkerTestResult(null);
  };

  const openAddModal = (tab: 'url' | 'upload' | 'paste' | 'stalker' = 'url') => {
    resetAddForm();
    setImportAutoMatch(outputConfig.auto_match_on_import);
    setAddTab(tab);
    setShowAddModal(true);
  };

  const openEditStalkerSource = (src: M3uSource) => {
    const cfg = src.source_config || {};
    resetAddForm();
    setEditingStalkerId(src.id);
    setAddTab('stalker');
    setNewId(src.id);
    setNewName(src.name);
    setStalkerPortalUrl(cfg.portal_url || src.url || '');
    setStalkerMac(cfg.mac || '');
    setStalkerUser(cfg.username || '');
    setStalkerPass(cfg.password || '');
    setStalkerStbType(cfg.stb_type || 'MAG250');
    setStalkerTimezone(cfg.timezone || 'America/Chicago');
    setStalkerStreamMode(cfg.stream_mode === 'redirect' ? 'redirect' : 'proxy');
    setStalkerSn(cfg.serial_number || '');
    setStalkerDevId(cfg.device_id || '');
    setStalkerDevId2(cfg.device_id2 || '');
    setStalkerSig(cfg.signature || '');
    if (cfg.serial_number || cfg.device_id || cfg.device_id2 || cfg.signature) {
      setShowStalkerAdv(true);
    }
    setShowAddModal(true);
  };

  const buildStalkerPayload = (): StalkerSourceConfig => ({
    portal_url: stalkerPortalUrl.trim(),
    mac: stalkerMac.trim(),
    username: stalkerUser.trim(),
    password: stalkerPass,
    serial_number: stalkerSn.trim(),
    device_id: stalkerDevId.trim(),
    device_id2: stalkerDevId2.trim(),
    signature: stalkerSig.trim(),
    stb_type: stalkerStbType,
    timezone: stalkerTimezone.trim() || 'America/Chicago',
    stream_mode: stalkerStreamMode,
  });

  const handleTestStalker = async () => {
    if (!stalkerPortalUrl.trim() || !stalkerMac.trim()) {
      notify('error', 'Enter a Portal URL and MAC address to test');
      return;
    }
    setStalkerTesting(true);
    setStalkerTestResult(null);
    try {
      const res = await api.testStalkerSource(buildStalkerPayload());
      const exp = res.account?.expire_date ? ` · Expires: ${res.account.expire_date}` : '';
      setStalkerTestResult({
        ok: true,
        message: `Connected (${res.api_endpoint}) · ${res.genre_count} genre(s)${exp}`,
        detail: res,
      });
    } catch (err) {
      setStalkerTestResult({
        ok: false,
        message: err instanceof Error ? err.message : 'Stalker connection test failed',
      });
    } finally {
      setStalkerTesting(false);
    }
  };

  const handleAddSource = async (e: React.FormEvent) => {
    e.preventDefault();
    const slug = (editingStalkerId || newId || newName)
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9_-]+/g, '-')
      .replace(/^-+|-+$/g, '');
    if (!slug) {
      notify('error', 'Enter a source name or ID');
      return;
    }
    setBusy(true);
    try {
      let res;
      if (addTab === 'stalker') {
        const cfg = buildStalkerPayload();
        if (editingStalkerId) {
          await api.updateM3uSource(editingStalkerId, {
            name: newName.trim() || editingStalkerId,
            source_config: cfg,
          });
          res = await api.refreshM3uSource(editingStalkerId);
        } else {
          res = await api.addStalkerSource({
            id: slug,
            name: newName.trim() || slug,
            ...cfg,
            auto_match: importAutoMatch,
          });
        }
      } else if (addTab === 'url') {
        res = await api.addM3uUrlSource({
          id: slug,
          name: newName.trim() || slug,
          url: newUrl.trim(),
          auto_match: importAutoMatch,
        });
      } else if (addTab === 'upload') {
        if (!newFile) {
          notify('error', 'Choose an .m3u or .m3u8 file');
          setBusy(false);
          return;
        }
        res = await api.uploadM3uSource(slug, newName.trim() || slug, newFile, importAutoMatch);
      } else {
        res = await api.addM3uPasteSource({
          id: slug,
          name: newName.trim() || slug,
          content: newPaste,
          auto_match: importAutoMatch,
        });
      }
      const autoMsg =
        res.auto_match && res.auto_match.matched > 0
          ? `, auto-matched ${res.auto_match.matched} to EPG`
          : '';
      notify(
        'success',
        `Loaded "${res.source.name}" (${res.sync.total} channels: ${res.sync.added} added, ${res.sync.updated} updated${autoMsg})`
      );
      setShowAddModal(false);
      resetAddForm();
      await loadAll();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to load playlist source');
    } finally {
      setBusy(false);
    }
  };

  const handleToggleSource = async (src: M3uSource) => {
    setBusy(true);
    try {
      await api.updateM3uSource(src.id, { enabled: !src.enabled });
      await loadAll();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to update source');
    } finally {
      setBusy(false);
    }
  };

  const handleRefreshSource = async (src: M3uSource) => {
    setBusy(true);
    try {
      const res = await api.refreshM3uSource(src.id);
      const autoMsg =
        res.auto_match && res.auto_match.matched > 0
          ? `, auto-matched ${res.auto_match.matched} new`
          : '';
      notify(
        'success',
        `Refreshed "${src.name}" (${res.sync.total} channels: +${res.sync.added} / -${res.sync.removed}${autoMsg}; existing mappings kept)`
      );
      await loadAll();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Refresh failed');
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteSource = async (src: M3uSource) => {
    if (!window.confirm(`Delete M3U playlist "${src.name}" and its ${src.channel_count} channels?`)) return;
    setBusy(true);
    try {
      await api.deleteM3uSource(src.id);
      if (sourceFilter === src.id) setSourceFilter('');
      notify('info', `Deleted "${src.name}"`);
      await loadAll();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Delete failed');
    } finally {
      setBusy(false);
    }
  };

  const enabledGroupItems = useMemo(
    () => groupItems.filter((g) => g.enabled),
    [groupItems]
  );

  const enabledGroupChannelsCount = useMemo(
    () => enabledGroupItems.reduce((acc, g) => acc + g.total_count, 0),
    [enabledGroupItems]
  );

  const handleRunAutoMatch = async (overrideGroups?: string[] | null) => {
    const profilesToUse =
      selectedProfiles.length > 0
        ? selectedProfiles
        : catalog.filter((p) => p.channel_count > 0).map((p) => p.profile_id);
    if (profilesToUse.length === 0) {
      notify('error', 'Select at least one EPG profile with generated XMLTV data');
      return;
    }
    const targetGroups =
      overrideGroups === null
        ? undefined
        : overrideGroups !== undefined
        ? overrideGroups
        : autoMatchGroup
        ? [autoMatchGroup]
        : undefined;

    setBusy(true);
    try {
      const res = await api.autoMatchM3u({
        source_id: sourceFilter || null,
        profile_ids: profilesToUse,
        groups: targetGroups,
        match_by_number: matchByNumber,
        overwrite_existing: overwriteExisting,
      });
      const grpSuffix =
        res.enabled_groups_scanned !== undefined
          ? ` across ${res.enabled_groups_scanned} enabled group(s)`
          : '';
      notify(
        'success',
        `Auto-matched ${res.matched} of ${res.total_scanned} enabled channel(s)${grpSuffix} (${res.already_mapped} kept, ${res.unmatched} unmatched)`
      );
      await loadAll();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Auto-match failed');
    } finally {
      setBusy(false);
    }
  };

  const handleToggleChannel = async (ch: M3uChannel) => {
    const isMapped = Boolean(ch.epg_profile_id && ch.epg_channel_id);
    const nextEnabled = !ch.enabled;

    // When enabling an unmapped channel, run full 3-stage Deep EPG Search
    // (DirecTV/Gracenote aliases -> deep local multi-field -> configured AI fallback)
    if (nextEnabled && !isMapped) {
      setEnablingChannelId(ch.id);
      try {
        const profilesToUse =
          selectedProfiles.length > 0
            ? selectedProfiles
            : catalog.filter((p) => p.channel_count > 0).map((p) => p.profile_id);
        const res = await api.deepMatchM3uChannel(ch.id, {
          profile_ids: profilesToUse.length > 0 ? profilesToUse : undefined,
          use_ai: true,
          apply_and_enable: true,
        });
        setChannels((prev) => prev.map((c) => (c.id === ch.id ? res.channel : c)));
        setSummary(res.summary);
        if (res.matched && res.channel.epg_profile_id) {
          const chLabel = res.channel.custom_name || res.channel.name;
          const methodTag =
            res.match_method === 'ai'
              ? `Deep AI (${res.ai_provider || 'AI'} · ${Math.round(res.match_confidence * 100)}%)`
              : res.match_method === 'deep_local'
              ? 'Deep local search'
              : 'Auto-matched';
          notify(
            'success',
            `${methodTag} & enabled "${chLabel}" → ${res.channel.epg_profile_id}${
              res.match_reason ? ` (${res.match_reason})` : ''
            }`
          );
        } else {
          notify(
            'info',
            res.match_reason ||
              `No automatic EPG match found for "${ch.custom_name || ch.name}" — pick an EPG channel to enable it`
          );
          openEpgPicker(ch, res.candidates || []);
        }
      } catch (err) {
        notify('error', err instanceof Error ? err.message : 'Deep EPG match failed');
      } finally {
        setEnablingChannelId(null);
      }
      return;
    }

    try {
      const res = await api.updateM3uChannel(ch.id, { enabled: nextEnabled });
      setChannels((prev) => prev.map((c) => (c.id === ch.id ? res.channel : c)));
      setSummary(res.summary);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Update failed');
    }
  };

  const handleTestChannelStream = async (ch: M3uChannel) => {
    setTestingChannelId(ch.id);
    try {
      const res = await api.testChannelStream(ch.id);
      if (res.ok) {
        const modeHint =
          res.is_stalker && res.stream_mode !== 'proxy'
            ? ' — tip: switch Stalker Creds to Proxy mode if VLC blocks direct redirects'
            : '';
        notify(
          'success',
          `Stream OK for "${ch.custom_name || ch.name}" (HTTP ${res.http_status}, ${res.content_type || 'video'}, ${res.bytes_read} B via ${res.used_user_agent}${modeHint})`
        );
      } else {
        const urlNote = res.resolved_url ? ` | url=${res.resolved_url.slice(0, 160)}` : '';
        const cmdNote = res.raw_cmd ? ` | cmd=${res.raw_cmd.slice(0, 100)}` : '';
        notify(
          'error',
          `Stream failed for "${ch.custom_name || ch.name}": ${res.error}${urlNote}${cmdNote}`
        );
      }
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Stream test failed');
    } finally {
      setTestingChannelId(null);
    }
  };

  const handleClearMapping = async (ch: M3uChannel) => {
    try {
      const res = await api.updateM3uChannel(ch.id, { epg_profile_id: null, epg_channel_id: '' });
      setChannels((prev) => prev.map((c) => (c.id === ch.id ? res.channel : c)));
      setSummary(res.summary);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Clear mapping failed');
    }
  };

  const openEpgPicker = (ch: M3uChannel, suggested: DeepMatchCandidate[] = []) => {
    setMappingTarget(ch);
    setDeepSuggestions(suggested);
    const defaultProf =
      ch.epg_profile_id ||
      suggested[0]?.epg_profile_id ||
      catalog.find((p) => p.channel_count > 0)?.profile_id ||
      catalog[0]?.profile_id ||
      '';
    setPickerProfileId(defaultProf);
    setPickerQuery(ch.custom_name || ch.name || '');
  };

  const assignEpgChannel = async (profileId: string, epgChannelId: string) => {
    if (!mappingTarget) return;
    try {
      const res = await api.updateM3uChannel(mappingTarget.id, {
        epg_profile_id: profileId,
        epg_channel_id: epgChannelId,
      });
      setChannels((prev) => prev.map((c) => (c.id === mappingTarget.id ? res.channel : c)));
      setSummary(res.summary);
      setMappingTarget(null);
      setDeepSuggestions([]);
      notify('success', `Mapped & enabled "${res.channel.custom_name || res.channel.name}" → ${profileId}`);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to save mapping');
    }
  };

  const openChannelEditor = (ch: M3uChannel) => {
    setEditingChannel(ch);
    setEditChno(ch.custom_chno || '');
    setEditName(ch.custom_name || '');
    setEditGroup(ch.custom_group || '');
    setEditLogo(ch.custom_logo || '');
  };

  const saveChannelEdit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingChannel) return;
    try {
      const res = await api.updateM3uChannel(editingChannel.id, {
        custom_chno: editChno.trim(),
        custom_name: editName.trim(),
        custom_group: editGroup.trim(),
        custom_logo: editLogo.trim(),
      });
      setChannels((prev) => prev.map((c) => (c.id === editingChannel.id ? res.channel : c)));
      setEditingChannel(null);
      notify('success', 'Updated channel overrides');
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to update channel');
    }
  };

  const handleBulkAction = async (action: 'enable' | 'disable' | 'clear') => {
    const ids = channels.map((c) => c.id);
    if (ids.length === 0) return;
    if (
      action === 'clear' &&
      !window.confirm(`Clear EPG mappings for all ${ids.length} visible channel(s)?`)
    ) {
      return;
    }
    setBusy(true);
    try {
      const res = await api.bulkUpdateM3uChannels({
        channel_ids: ids,
        enabled: action === 'enable' ? true : action === 'disable' ? false : undefined,
        clear_mapping: action === 'clear',
      });
      notify('success', `Updated ${res.updated} channel(s)`);
      await loadAll();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Bulk update failed');
    } finally {
      setBusy(false);
    }
  };

  const pickerChannels = useMemo(() => {
    const prof = catalog.find((p) => p.profile_id === pickerProfileId);
    if (!prof) return [];
    const q = pickerQuery.trim().toLowerCase();
    if (!q) return prof.channels.slice(0, 120);
    return prof.channels
      .filter((ch) => {
        const hay = `${ch.channel_number} ${ch.call_sign} ${ch.primary_name} ${ch.display_names.join(' ')} ${ch.station_id}`.toLowerCase();
        return hay.includes(q);
      })
      .slice(0, 120);
  }, [catalog, pickerProfileId, pickerQuery]);

  const sortedChannels = useMemo(() => {
    const getChno = (ch: M3uChannel) => {
      const mappedMeta =
        ch.epg_profile_id && ch.epg_channel_id
          ? epgLookup.get(`${ch.epg_profile_id}::${ch.epg_channel_id}`)
          : undefined;
      return (
        ch.custom_chno ||
        (outputConfig.use_epg_channel_number && mappedMeta?.channel_number) ||
        ch.tvg_chno ||
        ''
      );
    };
    const getName = (ch: M3uChannel) => {
      const mappedMeta =
        ch.epg_profile_id && ch.epg_channel_id
          ? epgLookup.get(`${ch.epg_profile_id}::${ch.epg_channel_id}`)
          : undefined;
      return (
        ch.custom_name ||
        (outputConfig.use_epg_channel_name && mappedMeta
          ? formatEpgChannelName(mappedMeta, outputConfig.epg_name_style)
          : '') ||
        ch.name ||
        ''
      ).toLowerCase();
    };

    const list = [...channels];
    list.sort((a, b) => {
      if (sortBy === 'playlist') {
        if (a.sort_order !== b.sort_order) return a.sort_order - b.sort_order;
        return a.id - b.id;
      }
      if (sortBy === 'name_asc') {
        const nc = getName(a).localeCompare(getName(b));
        return nc !== 0 ? nc : compareChannelNumbers(getChno(a), getChno(b));
      }
      const chnoA = getChno(a);
      const chnoB = getChno(b);
      const hasA = parseChannelNumberKey(chnoA)[0] === 0;
      const hasB = parseChannelNumberKey(chnoB)[0] === 0;
      // Keep unnumbered channels at the bottom even in descending channel-number order
      if (hasA !== hasB) return hasA ? -1 : 1;
      const cmp = compareChannelNumbers(chnoA, chnoB);
      if (cmp !== 0) return sortBy === 'chno_desc' ? -cmp : cmp;
      const nc = getName(a).localeCompare(getName(b));
      return nc !== 0 ? nc : a.id - b.id;
    });
    return list;
  }, [channels, epgLookup, outputConfig, sortBy]);

  const totalPages = Math.max(1, Math.ceil(sortedChannels.length / PAGE_SIZE));
  const pagedChannels = sortedChannels.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);

  const allPageSelected =
    pagedChannels.length > 0 && pagedChannels.every((c) => selectedChannelIds.has(c.id));

  const toggleSelectChannel = (chId: number, rowIdx: number, shiftKey: boolean) => {
    setSelectedChannelIds((prev) => {
      const next = new Set(prev);
      if (shiftKey && lastSelectedIdxRef.current !== null) {
        const start = Math.min(lastSelectedIdxRef.current, rowIdx);
        const end = Math.max(lastSelectedIdxRef.current, rowIdx);
        const shouldSelect = !prev.has(chId);
        for (let i = start; i <= end; i++) {
          const item = pagedChannels[i];
          if (!item) continue;
          if (shouldSelect) next.add(item.id);
          else next.delete(item.id);
        }
      } else {
        if (next.has(chId)) next.delete(chId);
        else next.add(chId);
      }
      return next;
    });
    lastSelectedIdxRef.current = rowIdx;
  };

  const toggleSelectPage = () => {
    setSelectedChannelIds((prev) => {
      const next = new Set(prev);
      if (allPageSelected) {
        pagedChannels.forEach((c) => next.delete(c.id));
      } else {
        pagedChannels.forEach((c) => next.add(c.id));
      }
      return next;
    });
  };

  const selectAllFiltered = () => {
    setSelectedChannelIds(new Set(sortedChannels.map((c) => c.id)));
  };

  const clearSelection = () => {
    setSelectedChannelIds(new Set());
    lastSelectedIdxRef.current = null;
  };

  const handleApplyBulkOutputGroup = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    const ids = Array.from(selectedChannelIds);
    if (ids.length === 0) return;

    let groupValue = '';
    if (bulkGroupTarget === '__reset__') {
      groupValue = '';
    } else if (bulkGroupTarget === '__new__') {
      groupValue = newOutputGroupName.trim();
      if (!groupValue) {
        notify('error', 'Enter a name for the new Output / XC group');
        return;
      }
    } else {
      groupValue = bulkGroupTarget.trim();
    }

    setApplyingBulkGroup(true);
    try {
      const res = await api.bulkUpdateM3uChannels({
        channel_ids: ids,
        custom_group: groupValue,
      });
      if (groupValue) {
        notify(
          'success',
          `Assigned ${res.updated} channel(s) to Output/XC group "${groupValue}"`
        );
        setBulkGroupTarget(groupValue);
        setNewOutputGroupName('');
      } else {
        notify(
          'success',
          `Reset ${res.updated} channel(s) back to their original playlist group`
        );
      }
      clearSelection();
      await loadAll();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to assign output group');
    } finally {
      setApplyingBulkGroup(false);
    }
  };

  const origin = window.location.origin;
  const keySuffix = xmltvKeyRequired ? '?key=YOUR_XMLTV_API_KEY' : '';
  const m3uUrl = `${origin}/playlist.m3u${keySuffix}`;
  const epgXmlUrl = `${origin}/xmltv/combined.xml${keySuffix}`;
  const epgGzUrl = `${origin}/xmltv/combined.xml.gz${keySuffix}`;

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white tracking-tight">M3U Playlists & EPG Mapping</h1>
          <p className="text-xs text-slate-400 mt-1">
            Load M3U playlists or Stalker / Ministra portals (MAC + credentials), map channels to your Gracenote EPG profiles, and serve custom combined M3U, XMLTV, and Xtream Codes feeds.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={() => setShowGroupsPanel((v) => !v)}
            disabled={sources.length === 0}
            className={`inline-flex items-center gap-1.5 rounded-xl border px-3.5 py-2 text-xs font-medium transition disabled:opacity-40 cursor-pointer ${
              showGroupsPanel
                ? 'border-emerald-500/50 bg-emerald-500/20 text-emerald-200'
                : 'border-slate-700 bg-slate-900 hover:bg-slate-800 text-slate-200'
            }`}
          >
            <FolderKanban className="w-4 h-4 text-emerald-400" />
            Manage Groups{groupItems.length > 0 ? ` (${groupItems.filter((g) => g.enabled).length}/${groupItems.length})` : ''}
          </button>
          <button
            onClick={() => setShowAutoMatch((v) => !v)}
            disabled={sources.length === 0}
            className="inline-flex items-center gap-1.5 rounded-xl border border-sky-500/40 bg-sky-500/10 hover:bg-sky-500/20 disabled:opacity-40 px-3.5 py-2 text-xs font-medium text-sky-300 transition cursor-pointer"
          >
            <Wand2 className="w-4 h-4" /> Auto-Match EPG
          </button>
          <button
            onClick={() => setShowAiMatch((v) => !v)}
            disabled={sources.length === 0}
            className={`inline-flex items-center gap-1.5 rounded-xl border px-3.5 py-2 text-xs font-semibold transition disabled:opacity-40 cursor-pointer ${
              showAiMatch
                ? 'border-fuchsia-400/60 bg-fuchsia-500/25 text-fuchsia-100'
                : 'border-fuchsia-500/40 bg-fuchsia-500/10 hover:bg-fuchsia-500/20 text-fuchsia-200'
            }`}
          >
            <Sparkles className="w-4 h-4 text-fuchsia-400" /> AI Match
          </button>
          <button
            onClick={() => openAddModal('stalker')}
            className="inline-flex items-center gap-1.5 rounded-xl border border-violet-500/40 bg-violet-500/15 hover:bg-violet-500/25 px-3.5 py-2 text-xs font-semibold text-violet-200 transition cursor-pointer"
          >
            <Tv className="w-4 h-4 text-violet-300" /> Add Stalker Portal
          </button>
          <button
            onClick={() => openAddModal('url')}
            className="inline-flex items-center gap-1.5 rounded-xl bg-sky-500 hover:bg-sky-400 px-4 py-2 text-sm font-semibold text-slate-950 transition shadow-lg shadow-sky-500/20 cursor-pointer"
          >
            <Plus className="w-4 h-4" /> Add M3U Playlist
          </button>
        </div>
      </div>

      {/* Combined Output Feeds Card */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5 space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-white">Custom Combined Output Feeds</h2>
            <p className="text-xs text-slate-400">
              {outputConfig.only_mapped_channels ? (
                <>
                  Only channels matched to an active EPG profile are included in{' '}
                  <code className="font-mono text-slate-300">/playlist.m3u</code> and Xtream Codes, using EPG channel numbers &amp; names by default.
                </>
              ) : (
                <>
                  Every enabled channel&apos;s <code className="font-mono text-slate-300">tvg-id</code> in{' '}
                  <code className="font-mono text-slate-300">/playlist.m3u</code> automatically matches{' '}
                  <code className="font-mono text-slate-300">/xmltv/combined.xml</code> across all linked profiles.
                </>
              )}
            </p>
          </div>
          {summary && (
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="px-2.5 py-1 rounded-lg bg-sky-950/60 border border-sky-500/40 text-sky-200">
                <strong className="text-white">{summary.output_channels_count}</strong> in output
              </span>
              <span className="px-2.5 py-1 rounded-lg bg-emerald-950/50 border border-emerald-500/30 text-emerald-300">
                <strong>{summary.mapped_channels_count}</strong> mapped
              </span>
              <span className="px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-800 text-slate-300">
                <strong className="text-white">{summary.enabled_channels_count}</strong> enabled ch
              </span>
              <span className="px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-800 text-sky-300">
                <strong>{summary.linked_profiles.length}</strong> EPG profile(s)
              </span>
            </div>
          )}
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-3">
          {[
            { key: 'm3u', label: 'Combined Custom M3U (.m3u)', url: m3uUrl, href: '/playlist.m3u' },
            { key: 'epg', label: 'Combined Custom EPG (.xml)', url: epgXmlUrl, href: '/xmltv/combined.xml' },
            { key: 'epggz', label: 'Combined EPG Gzip (.xml.gz)', url: epgGzUrl, href: '/xmltv/combined.xml.gz' },
          ].map((feed) => (
            <div
              key={feed.key}
              className="rounded-xl border border-slate-800 bg-slate-950/70 px-3.5 py-3 flex items-center justify-between gap-2.5"
            >
              <div className="min-w-0">
                <div className="text-[11px] font-medium text-slate-400">{feed.label}</div>
                <div className="text-xs font-mono text-sky-300 truncate mt-0.5 select-all">{feed.url}</div>
              </div>
              <div className="flex items-center gap-1 shrink-0">
                <button
                  onClick={() => handleCopy(feed.key, feed.url)}
                  className="inline-flex items-center gap-1 rounded-lg bg-slate-800 hover:bg-slate-700 px-2.5 py-1.5 text-xs text-slate-200 cursor-pointer"
                >
                  {copiedKey === feed.key ? (
                    <>
                      <Check className="w-3.5 h-3.5 text-emerald-400" /> Copied
                    </>
                  ) : (
                    <>
                      <Copy className="w-3.5 h-3.5" /> Copy
                    </>
                  )}
                </button>
                <a
                  href={feed.href}
                  download
                  className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300"
                  title="Download file"
                >
                  <Download className="w-3.5 h-3.5" />
                </a>
              </div>
            </div>
          ))}
        </div>

        {/* Output Rules (applies to /playlist.m3u and Xtream Codes) */}
        <div className="border-t border-slate-800/80 pt-3.5 space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 text-xs font-medium text-slate-300">
              <SlidersHorizontal className="w-3.5 h-3.5 text-sky-400" />
              Output Rules (M3U &amp; Xtream Codes)
            </div>
            {savingOutputCfg && (
              <span className="inline-flex items-center gap-1 text-[11px] text-sky-400">
                <Loader2 className="w-3 h-3 animate-spin" /> Saving…
              </span>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-xs text-slate-300">
            <label className="inline-flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={outputConfig.only_mapped_channels}
                disabled={savingOutputCfg}
                onChange={(e) => handleOutputConfigChange({ only_mapped_channels: e.target.checked })}
                className="rounded border-slate-600 bg-slate-950 text-sky-500 cursor-pointer"
              />
              <span>Only include EPG-matched channels</span>
            </label>
            <label className="inline-flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={outputConfig.use_epg_channel_number}
                disabled={savingOutputCfg}
                onChange={(e) => handleOutputConfigChange({ use_epg_channel_number: e.target.checked })}
                className="rounded border-slate-600 bg-slate-950 text-sky-500 cursor-pointer"
              />
              <span>Use EPG channel #</span>
            </label>
            <label className="inline-flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={outputConfig.use_epg_channel_name}
                disabled={savingOutputCfg}
                onChange={(e) => handleOutputConfigChange({ use_epg_channel_name: e.target.checked })}
                className="rounded border-slate-600 bg-slate-950 text-sky-500 cursor-pointer"
              />
              <span>Use EPG channel name</span>
            </label>
            {outputConfig.use_epg_channel_name && (
              <select
                value={outputConfig.epg_name_style}
                disabled={savingOutputCfg}
                onChange={(e) =>
                  handleOutputConfigChange({
                    epg_name_style: e.target.value as M3uOutputConfig['epg_name_style'],
                  })
                }
                aria-label="EPG name format"
                className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-[11px] text-slate-200 focus:border-sky-500 focus:outline-none"
              >
                <option value="clean">Style: Clean (Callsign / Affiliate)</option>
                <option value="primary">Style: Full EPG Primary (Ch# + Name)</option>
                <option value="callsign">Style: Callsign only</option>
              </select>
            )}
            <label className="inline-flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={outputConfig.use_epg_logo}
                disabled={savingOutputCfg}
                onChange={(e) => handleOutputConfigChange({ use_epg_logo: e.target.checked })}
                className="rounded border-slate-600 bg-slate-950 text-sky-500 cursor-pointer"
              />
              <span>Use EPG logo</span>
            </label>
            <label className="inline-flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={outputConfig.auto_match_on_import}
                disabled={savingOutputCfg}
                onChange={(e) => handleOutputConfigChange({ auto_match_on_import: e.target.checked })}
                className="rounded border-slate-600 bg-slate-950 text-sky-500 cursor-pointer"
              />
              <span>Auto-match on import/refresh</span>
            </label>
          </div>
        </div>
      </section>

      {/* Xtream Codes Server Card */}
      <XtreamCard notify={notify} />

      {/* Loaded M3U / Stalker Sources */}
      {sources.length > 0 && (
        <section className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
          {sources.map((src) => (
            <div
              key={src.id}
              className={`rounded-2xl border p-4 flex flex-col justify-between gap-3 ${
                src.enabled
                  ? 'border-slate-800 bg-slate-900/60'
                  : 'border-slate-800/60 bg-slate-950/50 opacity-65'
              }`}
            >
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="font-semibold text-sm text-white truncate">{src.name}</span>
                    <span
                      className={`text-[10px] font-mono uppercase px-1.5 py-0.5 rounded ${
                        src.source_type === 'stalker'
                          ? 'bg-violet-950/70 border border-violet-500/40 text-violet-300'
                          : 'bg-slate-800 text-slate-300'
                      }`}
                    >
                      {src.source_type}
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-400 mt-1">
                    {src.enabled_count}/{src.channel_count} enabled ·{' '}
                    <span className="text-emerald-300">{src.mapped_count} mapped</span>
                  </div>
                  {src.source_type === 'stalker' && src.source_config?.mac && (
                    <div className="text-[11px] font-mono text-violet-300/90 truncate mt-0.5">
                      MAC {src.source_config.mac}
                      {src.source_config.username ? ` · ${src.source_config.username}` : ''}
                      {src.source_config.stream_mode === 'proxy' ? ' · proxy' : ''}
                    </div>
                  )}
                  {src.url && (
                    <div className="text-[11px] font-mono text-slate-500 truncate mt-0.5">{src.url}</div>
                  )}
                </div>
                <label className="relative inline-flex items-center cursor-pointer shrink-0">
                  <input
                    type="checkbox"
                    checked={src.enabled}
                    onChange={() => handleToggleSource(src)}
                    className="sr-only peer"
                  />
                  <div className="w-9 h-5 bg-slate-700 rounded-full peer peer-checked:after:translate-x-full after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:rounded-full after:h-4 after:w-4 after:transition-all peer-checked:bg-sky-500" />
                </label>
              </div>
              <div className="flex items-center justify-between text-[11px] text-slate-500 pt-2 border-t border-slate-800/80">
                <span>Updated {formatDateTime(src.last_refreshed_at)}</span>
                <div className="flex items-center gap-1">
                  <button
                    onClick={() => {
                      setSourceFilter(src.id);
                      setShowGroupsPanel(true);
                    }}
                    disabled={busy}
                    className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-emerald-300 cursor-pointer"
                    title="Enable or disable channel groups in this playlist"
                  >
                    <FolderKanban className="w-3 h-3" /> Groups
                  </button>
                  {src.source_type === 'stalker' && (
                    <button
                      onClick={() => openEditStalkerSource(src)}
                      disabled={busy}
                      className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-violet-300 cursor-pointer"
                      title="Edit Stalker portal MAC & credentials"
                    >
                      <Edit3 className="w-3 h-3" /> Creds
                    </button>
                  )}
                  {(src.source_type === 'url' || src.source_type === 'stalker') && (
                    <button
                      onClick={() => handleRefreshSource(src)}
                      disabled={busy}
                      className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-sky-300 cursor-pointer"
                      title="Refresh channels from source (keeps existing EPG mappings)"
                    >
                      <RefreshCw className="w-3 h-3" /> Refresh
                    </button>
                  )}
                  <button
                    onClick={() => handleDeleteSource(src)}
                    disabled={busy}
                    className="p-1.5 rounded-lg text-slate-500 hover:text-rose-400 hover:bg-rose-950/40 cursor-pointer"
                    title="Delete playlist"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            </div>
          ))}
        </section>
      )}

      {/* Groups Enable/Disable Manager (between M3U/Stalker sources and Channel List) */}
      {sources.length > 0 && (
        <section className="rounded-2xl border border-emerald-500/35 bg-emerald-950/15 overflow-hidden">
          <button
            type="button"
            onClick={() => setShowGroupsPanel((v) => !v)}
            className="w-full px-5 py-3.5 flex items-center justify-between gap-3 text-left hover:bg-emerald-950/25 transition cursor-pointer"
          >
            <div className="min-w-0">
              <div className="text-sm font-semibold text-white flex items-center gap-2">
                <FolderKanban className="w-4 h-4 text-emerald-400 shrink-0" />
                <span>Playlist Groups</span>
                <span className="text-[11px] font-mono px-2 py-0.5 rounded-md bg-slate-950 border border-emerald-500/30 text-emerald-300">
                  {enabledGroupItems.length}/{groupItems.length} enabled
                </span>
              </div>
              <p className="text-xs text-slate-400 mt-0.5">
                Toggle entire M3U or Stalker categories on or off. Only enabled groups are matched to EPG and included in outputs.
              </p>
            </div>
            {showGroupsPanel ? (
              <ChevronUp className="w-4 h-4 text-slate-400 shrink-0" />
            ) : (
              <ChevronDown className="w-4 h-4 text-slate-400 shrink-0" />
            )}
          </button>

          {showGroupsPanel && (
            <div className="px-5 pb-5 pt-2 border-t border-emerald-500/20 space-y-4">
              <div className="flex flex-wrap items-center gap-2.5">
                <select
                  value={sourceFilter}
                  onChange={(e) => setSourceFilter(e.target.value)}
                  className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white focus:border-emerald-500 focus:outline-none"
                >
                  <option value="">All Sources ({sources.length})</option>
                  {sources.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name} ({s.source_type.toUpperCase()})
                    </option>
                  ))}
                </select>

                <div className="relative flex-1 min-w-[180px]">
                  <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-2" />
                  <input
                    value={groupSearch}
                    onChange={(e) => setGroupSearch(e.target.value)}
                    placeholder="Search groups (e.g. USA, Sports, News)…"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 pl-8 pr-3 py-1.5 text-xs text-white placeholder-slate-500 focus:border-emerald-500 focus:outline-none"
                  />
                </div>

                <div className="inline-flex rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-[11px]">
                  {(['all', 'enabled', 'disabled'] as const).map((tab) => (
                    <button
                      key={tab}
                      type="button"
                      onClick={() => setGroupViewFilter(tab)}
                      className={`px-2.5 py-1 rounded-md capitalize cursor-pointer ${
                        groupViewFilter === tab
                          ? 'bg-emerald-500/20 text-emerald-200 font-medium'
                          : 'text-slate-400 hover:text-white'
                      }`}
                    >
                      {tab}
                    </button>
                  ))}
                </div>

                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    disabled={togglingGroups || filteredGroupItems.length === 0}
                    onClick={() =>
                      handleToggleGroups(
                        filteredGroupItems.map((g) => g.group),
                        true
                      )
                    }
                    className="px-2.5 py-1.5 rounded-lg bg-emerald-600/80 hover:bg-emerald-500 disabled:opacity-40 text-xs font-medium text-white cursor-pointer"
                  >
                    Enable {groupSearch || groupViewFilter !== 'all' ? `Shown (${filteredGroupItems.length})` : 'All'}
                  </button>
                  <button
                    type="button"
                    disabled={togglingGroups || filteredGroupItems.length === 0}
                    onClick={() =>
                      handleToggleGroups(
                        filteredGroupItems.map((g) => g.group),
                        false
                      )
                    }
                    className="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-xs font-medium text-slate-200 cursor-pointer"
                  >
                    Disable {groupSearch || groupViewFilter !== 'all' ? `Shown (${filteredGroupItems.length})` : 'All'}
                  </button>
                </div>
              </div>

              {filteredGroupItems.length === 0 ? (
                <div className="text-xs text-slate-400 py-6 text-center">
                  No groups match your current filter.
                </div>
              ) : (
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2 max-h-[380px] overflow-y-auto pr-1">
                  {filteredGroupItems.map((g) => (
                    <div
                      key={g.group}
                      className={`rounded-xl border px-3 py-2 flex items-center justify-between gap-2 transition ${
                        g.enabled
                          ? 'border-emerald-500/30 bg-slate-900/80'
                          : 'border-slate-800 bg-slate-950/60 opacity-65'
                      }`}
                    >
                      <label className="flex items-center gap-2.5 min-w-0 flex-1 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={g.enabled}
                          disabled={togglingGroups}
                          onChange={(e) => handleToggleGroups([g.group], e.target.checked)}
                          className="rounded border-slate-600 bg-slate-950 text-emerald-500 shrink-0 cursor-pointer"
                        />
                        <div className="min-w-0">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.preventDefault();
                              setGroupFilter(g.group);
                            }}
                            className="text-xs font-medium text-white hover:text-sky-300 truncate block text-left max-w-full cursor-pointer"
                            title={`Filter channel table to "${g.group}"`}
                          >
                            {g.group}
                          </button>
                          <div className="text-[10px] text-slate-400">
                            {g.enabled_count}/{g.total_count} ch
                            {g.mapped_count > 0 && (
                              <span className="text-emerald-300 ml-1.5">· {g.mapped_count} mapped</span>
                            )}
                          </div>
                        </div>
                      </label>
                    </div>
                  ))}
                </div>
              )}

              <div className="pt-2 border-t border-emerald-500/20 flex flex-wrap items-center justify-between gap-2 text-xs">
                <span className="text-slate-300">
                  <strong className="text-emerald-300">{enabledGroupItems.length}</strong> of{' '}
                  <strong>{groupItems.length}</strong> group(s) enabled ({enabledGroupChannelsCount} enabled ch)
                </span>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={busy || enabledGroupChannelsCount === 0}
                    onClick={() => setShowAiMatch((v) => !v)}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-fuchsia-500/40 bg-fuchsia-500/15 hover:bg-fuchsia-500/25 disabled:opacity-40 px-3.5 py-2 text-xs font-semibold text-fuchsia-200 cursor-pointer"
                  >
                    <Sparkles className="w-3.5 h-3.5 text-fuchsia-400" />
                    AI Match Unmatched
                  </button>
                  <button
                    type="button"
                    disabled={busy || enabledGroupChannelsCount === 0}
                    onClick={() => handleRunAutoMatch(null)}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-sky-500 hover:bg-sky-400 disabled:opacity-40 px-3.5 py-2 text-xs font-semibold text-slate-950 cursor-pointer"
                  >
                    {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Wand2 className="w-3.5 h-3.5" />}
                    Run Auto-Match on Enabled Groups ({enabledGroupChannelsCount} ch)
                  </button>
                </div>
              </div>
            </div>
          )}
        </section>
      )}

      {/* AI-Assisted EPG Matcher Panel */}
      {showAiMatch && sources.length > 0 && (
        <AiMatchPanel
          sources={sources}
          sourceFilter={sourceFilter}
          onSourceFilterChange={setSourceFilter}
          enabledGroups={enabledGroupItems}
          catalog={catalog}
          selectedProfiles={selectedProfiles}
          onSelectedProfilesChange={setSelectedProfiles}
          onClose={() => setShowAiMatch(false)}
          onApplied={loadAll}
          notify={notify}
        />
      )}

      {/* Auto-Match Drawer */}
      {showAutoMatch && (
        <section className="rounded-2xl border border-sky-500/40 bg-sky-950/20 p-5 space-y-4">
          <div className="flex items-center justify-between gap-3">
            <div>
              <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                <Wand2 className="w-4 h-4 text-sky-400" /> Manual EPG Auto-Match (Enabled Groups Only)
              </h3>
              <p className="text-xs text-slate-400 mt-0.5">
                Matches only enabled channels from enabled groups by <code className="font-mono">tvg-id</code>, callsign/name similarity, and optional channel number across the EPG profiles checked below. Disabled groups are skipped.
              </p>
            </div>
            <button onClick={() => setShowAutoMatch(false)} className="text-slate-400 hover:text-white cursor-pointer">
              <X className="w-4 h-4" />
            </button>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
            <div>
              <label className="block text-[11px] text-slate-400 mb-1">Playlist Source Scope</label>
              <select
                value={sourceFilter}
                onChange={(e) => {
                  setSourceFilter(e.target.value);
                  setAutoMatchGroup('');
                }}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white focus:border-sky-500 focus:outline-none"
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
                value={autoMatchGroup}
                onChange={(e) => setAutoMatchGroup(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white focus:border-sky-500 focus:outline-none"
              >
                <option value="">
                  All Enabled Groups ({enabledGroupItems.length} groups · {enabledGroupChannelsCount} ch)
                </option>
                {enabledGroupItems.map((g) => (
                  <option key={g.group} value={g.group}>
                    {g.group} ({g.enabled_count} ch)
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="flex flex-wrap gap-2">
            {catalog.map((p) => {
              const checked = selectedProfiles.includes(p.profile_id);
              return (
                <label
                  key={p.profile_id}
                  className={`inline-flex items-center gap-2 rounded-lg border px-3 py-1.5 text-xs cursor-pointer ${
                    checked
                      ? 'border-sky-500/60 bg-sky-500/15 text-sky-200'
                      : 'border-slate-800 bg-slate-950 text-slate-400'
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={(e) => {
                      if (e.target.checked) {
                        setSelectedProfiles([...selectedProfiles, p.profile_id]);
                      } else {
                        setSelectedProfiles(selectedProfiles.filter((id) => id !== p.profile_id));
                      }
                    }}
                    className="rounded border-slate-600 bg-slate-900 text-sky-500"
                  />
                  <span className="font-medium">{p.profile_name}</span>
                  <span className="font-mono text-[11px] text-slate-400">({p.channel_count} ch)</span>
                </label>
              );
            })}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
            <div className="flex flex-wrap gap-4 text-xs text-slate-300">
              <label className="inline-flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={matchByNumber}
                  onChange={(e) => setMatchByNumber(e.target.checked)}
                  className="rounded border-slate-600 bg-slate-900 text-sky-500"
                />
                Also match by channel number (great for OTA/Cable)
              </label>
              <label className="inline-flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={overwriteExisting}
                  onChange={(e) => setOverwriteExisting(e.target.checked)}
                  className="rounded border-slate-600 bg-slate-900 text-sky-500"
                />
                Overwrite already-mapped channels
              </label>
            </div>
            <button
              onClick={() => handleRunAutoMatch()}
              disabled={busy || enabledGroupChannelsCount === 0}
              className="inline-flex items-center gap-1.5 rounded-xl bg-sky-500 hover:bg-sky-400 disabled:opacity-50 px-4 py-2 text-xs font-semibold text-slate-950 cursor-pointer"
            >
              {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Wand2 className="w-3.5 h-3.5" />}
              Run Auto-Match
              {autoMatchGroup
                ? ` (${autoMatchGroup})`
                : sourceFilter
                ? ` (${sourceFilter})`
                : ` (${enabledGroupItems.length} Enabled Groups)`}
            </button>
          </div>
        </section>
      )}

      {/* Empty State or Channel Mapping Table */}
      {loading ? (
        <div className="flex items-center justify-center py-20 text-slate-400 gap-2">
          <Loader2 className="w-5 h-5 animate-spin text-sky-400" /> Loading playlists…
        </div>
      ) : sources.length === 0 ? (
        <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-12 text-center space-y-3">
          <ListVideo className="w-10 h-10 text-slate-600 mx-auto" />
          <div className="text-base font-semibold text-white">No playlists or Stalker portals loaded yet</div>
          <p className="text-xs text-slate-400 max-w-md mx-auto">
            Add an M3U playlist (URL, upload, or paste) or connect a Stalker / Ministra portal using your MAC address and credentials to generate a unified <code className="font-mono">/playlist.m3u</code>, <code className="font-mono">/xmltv/combined.xml</code>, and Xtream Codes feed.
          </p>
          <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
            <button
              onClick={() => openAddModal('stalker')}
              className="inline-flex items-center gap-1.5 rounded-xl border border-violet-500/40 bg-violet-500/15 hover:bg-violet-500/25 px-4 py-2 text-sm font-semibold text-violet-200 cursor-pointer"
            >
              <Tv className="w-4 h-4 text-violet-300" /> Add Stalker Portal
            </button>
            <button
              onClick={() => openAddModal('url')}
              className="inline-flex items-center gap-1.5 rounded-xl bg-sky-500 hover:bg-sky-400 px-4 py-2 text-sm font-semibold text-slate-950 cursor-pointer"
            >
              <Plus className="w-4 h-4" /> Add M3U Playlist
            </button>
          </div>
        </div>
      ) : (
        <section className="rounded-2xl border border-slate-800 bg-slate-900/60 overflow-hidden">
          {/* Filter & Bulk Bar */}
          <div className="p-4 border-b border-slate-800 space-y-3">
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2.5">
              <div className="relative">
                <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-2.5" />
                <input
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Search channels, tvg-id, numbers…"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 pl-8 pr-3 py-1.5 text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
                />
              </div>
              <select
                value={sourceFilter}
                onChange={(e) => setSourceFilter(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white focus:border-sky-500 focus:outline-none"
              >
                <option value="">All M3U Sources ({sources.length})</option>
                {sources.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name} ({s.channel_count})
                  </option>
                ))}
              </select>
              <select
                value={groupFilter}
                onChange={(e) => setGroupFilter(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white focus:border-sky-500 focus:outline-none"
              >
                <option value="">All Groups ({groups.length})</option>
                {groups.map((g) => (
                  <option key={g} value={g}>
                    {g}
                  </option>
                ))}
              </select>
              <select
                value={statusFilter}
                onChange={(e) =>
                  setStatusFilter(e.target.value as 'all' | 'mapped' | 'unmapped' | 'disabled')
                }
                className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white focus:border-sky-500 focus:outline-none"
              >
                <option value="all">All Statuses</option>
                <option value="mapped">Mapped to EPG</option>
                <option value="unmapped">Unmapped</option>
                <option value="disabled">Disabled</option>
              </select>
              <select
                value={sortBy}
                onChange={(e) => {
                  setSortBy(e.target.value as 'chno_asc' | 'chno_desc' | 'name_asc' | 'playlist');
                  setPage(1);
                }}
                className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white focus:border-sky-500 focus:outline-none"
                title="Channel sort order"
              >
                <option value="chno_asc">Sort: Channel # ↑</option>
                <option value="chno_desc">Sort: Channel # ↓</option>
                <option value="name_asc">Sort: Name A–Z</option>
                <option value="playlist">Sort: Playlist Order</option>
              </select>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex flex-wrap items-center gap-3">
                <span className="text-slate-400">
                  Showing <strong className="text-white">{pagedChannels.length}</strong> of{' '}
                  <strong className="text-white">{channels.length}</strong> channel(s)
                  {!showDisabledGroups && ' in enabled groups'}
                </span>
                <label className="inline-flex items-center gap-1.5 text-slate-400 hover:text-slate-200 cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={showDisabledGroups}
                    onChange={(e) => setShowDisabledGroups(e.target.checked)}
                    className="rounded border-slate-600 bg-slate-950 text-sky-500 cursor-pointer"
                  />
                  <span>Show disabled groups</span>
                </label>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                <button
                  onClick={() => handleBulkAction('enable')}
                  disabled={busy || channels.length === 0}
                  title="Enable all visible channels that have an EPG assigned"
                  className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 cursor-pointer"
                >
                  Enable Visible Mapped
                </button>
                <button
                  onClick={() => handleBulkAction('disable')}
                  disabled={busy || channels.length === 0}
                  className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 cursor-pointer"
                >
                  Disable All Visible
                </button>
                <button
                  onClick={() => handleBulkAction('clear')}
                  disabled={busy || channels.length === 0}
                  className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-rose-950/60 text-rose-300 cursor-pointer"
                >
                  Clear Visible Mappings
                </button>
              </div>
            </div>
            {/* Selected Channels -> Output / XC Group Assignment Bar */}
            {selectedChannelIds.size > 0 && (
              <form
                onSubmit={handleApplyBulkOutputGroup}
                className="rounded-xl border border-amber-500/35 bg-amber-950/25 px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2.5 text-xs"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <span className="inline-flex items-center gap-1.5 font-semibold text-amber-200">
                    <FolderKanban className="w-3.5 h-3.5 text-amber-400" />
                    {selectedChannelIds.size} selected
                  </span>
                  {selectedChannelIds.size < sortedChannels.length && (
                    <button
                      type="button"
                      onClick={selectAllFiltered}
                      className="text-[11px] text-sky-300 hover:text-sky-200 underline cursor-pointer"
                    >
                      Select all {sortedChannels.length} matching
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={clearSelection}
                    className="text-[11px] text-slate-400 hover:text-slate-200 cursor-pointer"
                  >
                    Clear
                  </button>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[11px] text-amber-200/80 font-medium">
                    Output / XC Group Only:
                  </span>
                  <select
                    value={bulkGroupTarget}
                    onChange={(e) => setBulkGroupTarget(e.target.value)}
                    aria-label="Output / XC group target"
                    className="rounded-lg border border-amber-500/40 bg-slate-950 px-2.5 py-1 text-xs text-white focus:border-amber-400 focus:outline-none"
                  >
                    <option value="__new__">＋ Create new group…</option>
                    {outputGroups.length > 0 && (
                      <optgroup label="Existing Output / XC Groups">
                        {outputGroups.map((g) => (
                          <option key={g} value={g}>
                            {g}
                          </option>
                        ))}
                      </optgroup>
                    )}
                    <option value="__reset__">↺ Reset to source playlist group</option>
                  </select>

                  {bulkGroupTarget === '__new__' && (
                    <input
                      value={newOutputGroupName}
                      onChange={(e) => setNewOutputGroupName(e.target.value)}
                      placeholder="New Output/XC group name…"
                      className="w-48 rounded-lg border border-amber-500/40 bg-slate-950 px-2.5 py-1 text-xs text-white placeholder-slate-500 focus:border-amber-400 focus:outline-none"
                    />
                  )}

                  <button
                    type="submit"
                    disabled={
                      applyingBulkGroup ||
                      (bulkGroupTarget === '__new__' && !newOutputGroupName.trim())
                    }
                    className="inline-flex items-center gap-1.5 rounded-lg bg-amber-500 hover:bg-amber-400 disabled:opacity-40 px-3 py-1 text-xs font-semibold text-slate-950 cursor-pointer"
                  >
                    {applyingBulkGroup ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    ) : (
                      <Check className="w-3.5 h-3.5" />
                    )}
                    Apply to Output &amp; XC
                  </button>
                </div>
              </form>
            )}
          </div>

          {/* Channels Table */}
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-950/60 uppercase text-slate-400">
                <tr>
                  <th className="pl-4 pr-2 py-3 w-9">
                    <input
                      type="checkbox"
                      checked={allPageSelected}
                      onChange={toggleSelectPage}
                      title="Select / deselect all channels on this page (Shift+Click rows for range)"
                      aria-label="Select all channels on page"
                      className="rounded border-slate-600 bg-slate-900 text-amber-400 cursor-pointer"
                    />
                  </th>
                  <th className="px-2 py-3 w-10">On</th>
                  <th className="px-3 py-3 w-24">
                    <button
                      type="button"
                      onClick={() => {
                        setSortBy((prev) => (prev === 'chno_asc' ? 'chno_desc' : 'chno_asc'));
                        setPage(1);
                      }}
                      className="inline-flex items-center gap-1 uppercase text-sky-300 hover:text-sky-200 cursor-pointer"
                      title="Toggle Channel # ascending / descending"
                    >
                      Output Ch #
                      {sortBy === 'chno_asc' && <ChevronUp className="w-3.5 h-3.5" />}
                      {sortBy === 'chno_desc' && <ChevronDown className="w-3.5 h-3.5" />}
                    </button>
                  </th>
                  <th className="px-3 py-3">Output Channel</th>
                  <th className="px-3 py-3">Output Group / Source</th>
                  <th className="px-3 py-3">Mapped EPG Profile & Channel</th>
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80">
                {pagedChannels.map((ch, rowIdx) => {
                  const mappedMeta =
                    ch.epg_profile_id && ch.epg_channel_id
                      ? epgLookup.get(`${ch.epg_profile_id}::${ch.epg_channel_id}`)
                      : undefined;
                  const isMapped = Boolean(ch.epg_profile_id && ch.epg_channel_id);
                  const isSelected = selectedChannelIds.has(ch.id);
                  const excludedByRule = outputConfig.only_mapped_channels && !mappedMeta;

                  const displayChno =
                    ch.custom_chno ||
                    (outputConfig.use_epg_channel_number && mappedMeta?.channel_number) ||
                    ch.tvg_chno ||
                    '—';
                  const displayName =
                    ch.custom_name ||
                    (outputConfig.use_epg_channel_name && mappedMeta
                      ? formatEpgChannelName(mappedMeta, outputConfig.epg_name_style)
                      : '') ||
                    ch.name;
                  const displayGroup = ch.custom_group || ch.group_title || '—';
                  const logo =
                    ch.custom_logo ||
                    (outputConfig.use_epg_logo && mappedMeta?.icon) ||
                    ch.tvg_logo ||
                    mappedMeta?.icon ||
                    '';

                  return (
                    <tr
                      key={ch.id}
                      className={`hover:bg-slate-800/30 ${
                        isSelected ? 'bg-amber-500/10' : ''
                      } ${!ch.enabled || excludedByRule ? 'opacity-55' : ''}`}
                    >
                      <td className="pl-4 pr-2 py-2.5">
                        <input
                          type="checkbox"
                          checked={isSelected}
                          onChange={() => {}}
                          onClick={(e) => toggleSelectChannel(ch.id, rowIdx, e.shiftKey)}
                          title="Select channel for bulk Output/XC group assignment (Shift+Click for range)"
                          aria-label={`Select ${displayName}`}
                          className="rounded border-slate-600 bg-slate-900 text-amber-400 cursor-pointer"
                        />
                      </td>
                      <td className="px-2 py-2.5">
                        {enablingChannelId === ch.id ? (
                          <Loader2
                            className="w-4 h-4 animate-spin text-sky-400"
                            aria-label="Running deep EPG search…"
                          />
                        ) : (
                          <input
                            type="checkbox"
                            checked={ch.enabled}
                            title={
                              isMapped
                                ? ch.enabled
                                  ? 'Disable channel'
                                  : 'Enable channel'
                                : 'Enable & run Deep EPG Search (DirecTV/Gracenote aliases + AI fallback)'
                            }
                            onChange={() => handleToggleChannel(ch)}
                            className="rounded border-slate-600 bg-slate-900 text-sky-500 cursor-pointer"
                          />
                        )}
                      </td>
                      <td className="px-3 py-2.5 font-mono text-sky-300 font-semibold">
                        <div>{displayChno}</div>
                        {ch.tvg_chno && displayChno !== ch.tvg_chno && (
                          <div className="text-[10px] font-normal text-slate-500">m3u: {ch.tvg_chno}</div>
                        )}
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="flex items-center gap-2.5 min-w-[180px]">
                          {logo ? (
                            <img
                              src={logo}
                              alt=""
                              className="w-7 h-7 rounded object-contain bg-slate-950 p-0.5 border border-slate-800 shrink-0"
                              loading="lazy"
                            />
                          ) : (
                            <div className="w-7 h-7 rounded bg-slate-950 border border-slate-800 shrink-0" />
                          )}
                          <div className="min-w-0">
                            <div className="font-medium text-white truncate max-w-[230px]">
                              {displayName}
                            </div>
                            {displayName !== ch.name && (
                              <div className="text-[10px] text-slate-400 truncate max-w-[230px]">
                                M3U: {ch.name}
                              </div>
                            )}
                            {ch.tvg_id && (
                              <div className="text-[10px] font-mono text-slate-500 truncate max-w-[230px]">
                                orig: {ch.tvg_id}
                              </div>
                            )}
                          </div>
                        </div>
                      </td>
                      <td className="px-3 py-2.5">
                        {ch.custom_group ? (
                          <div className="space-y-0.5">
                            <span
                              className="inline-flex items-center px-1.5 py-0.5 rounded bg-amber-500/15 border border-amber-500/35 text-amber-200 font-medium truncate max-w-[160px]"
                              title={`Output & XC Group: ${ch.custom_group}`}
                            >
                              {ch.custom_group}
                            </span>
                            <div className="text-[10px] text-slate-500 truncate max-w-[160px]">
                              src: {ch.group_title || 'Uncategorized'} · {ch.source_name}
                            </div>
                          </div>
                        ) : (
                          <>
                            <div className="text-slate-300 truncate max-w-[160px]">{displayGroup}</div>
                            <div className="text-[10px] text-slate-500">{ch.source_name}</div>
                          </>
                        )}
                      </td>
                      <td className="px-3 py-2.5">
                        {isMapped ? (
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              onClick={() => openEpgPicker(ch)}
                              className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/30 bg-emerald-950/40 hover:bg-emerald-950/70 px-2.5 py-1 text-left transition cursor-pointer"
                            >
                              <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                              <span className="font-mono text-[10px] px-1.5 py-0.5 rounded bg-slate-900 text-sky-300">
                                {ch.epg_profile_id}
                              </span>
                              <span className="text-emerald-100 font-medium truncate max-w-[200px]">
                                {mappedMeta
                                  ? `${mappedMeta.channel_number ? `${mappedMeta.channel_number} ` : ''}${mappedMeta.call_sign || mappedMeta.primary_name}`
                                  : ch.epg_channel_id}
                              </span>
                            </button>
                            {!mappedMeta && outputConfig.only_mapped_channels && (
                              <span
                                className="px-1.5 py-0.5 rounded bg-amber-950/60 border border-amber-500/30 text-[10px] text-amber-300"
                                title="Channel ID not found in current xmltv.xml; excluded from output"
                              >
                                Missing in EPG
                              </span>
                            )}
                            <button
                              type="button"
                              onClick={() => handleClearMapping(ch)}
                              className="p-1 rounded text-slate-500 hover:text-rose-400 cursor-pointer"
                              title="Unlink EPG"
                            >
                              <Unlink className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        ) : (
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              onClick={() => openEpgPicker(ch)}
                              className="inline-flex items-center gap-1.5 rounded-lg border border-dashed border-slate-700 hover:border-sky-500/60 bg-slate-950/60 px-2.5 py-1 text-slate-400 hover:text-sky-300 transition cursor-pointer"
                            >
                              <AlertCircle className="w-3.5 h-3.5 text-amber-400/80" /> Map EPG Channel…
                            </button>
                            {outputConfig.only_mapped_channels && (
                              <span className="px-1.5 py-0.5 rounded bg-amber-950/50 border border-amber-500/30 text-[10px] text-amber-300">
                                Excluded
                              </span>
                            )}
                          </div>
                        )}
                      </td>
                      <td className="px-4 py-2.5 text-right">
                        <div className="inline-flex items-center gap-1">
                          <button
                            type="button"
                            disabled={testingChannelId === ch.id}
                            onClick={() => handleTestChannelStream(ch)}
                            className="inline-flex items-center gap-1 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-50 px-2 py-1 text-emerald-300 cursor-pointer"
                            title="Test live stream resolution & playback headers"
                          >
                            {testingChannelId === ch.id ? (
                              <Loader2 className="w-3 h-3 animate-spin" />
                            ) : (
                              <Play className="w-3 h-3" />
                            )}
                            Test
                          </button>
                          <button
                            type="button"
                            onClick={() => openChannelEditor(ch)}
                            className="inline-flex items-center gap-1 rounded-lg bg-slate-800 hover:bg-slate-700 px-2 py-1 text-slate-200 cursor-pointer"
                            title="Edit channel number, name, group, or logo"
                          >
                            <Edit3 className="w-3 h-3" /> Edit
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* Pagination */}
          {totalPages > 1 && (
            <div className="px-4 py-3 border-t border-slate-800 flex items-center justify-between text-xs text-slate-400">
              <span>
                Page {page} of {totalPages}
              </span>
              <div className="flex items-center gap-1.5">
                <button
                  disabled={page <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-200 cursor-pointer"
                >
                  <ChevronLeft className="w-3.5 h-3.5" /> Prev
                </button>
                <button
                  disabled={page >= totalPages}
                  onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-200 cursor-pointer"
                >
                  Next <ChevronRight className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          )}
        </section>
      )}

      {/* Add / Edit Playlist or Stalker Source Modal */}
      {showAddModal && (
        <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="w-full max-w-xl rounded-2xl border border-slate-800 bg-slate-900 shadow-2xl overflow-hidden max-h-[90vh] flex flex-col">
            <div className="px-6 py-4 border-b border-slate-800 flex items-center justify-between shrink-0">
              <h2 className="text-base font-semibold text-white">
                {editingStalkerId
                  ? `Edit Stalker Portal (${editingStalkerId})`
                  : addTab === 'stalker'
                  ? 'Add Stalker / Ministra Portal'
                  : 'Add Playlist Source'}
              </h2>
              <button
                onClick={() => {
                  setShowAddModal(false);
                  resetAddForm();
                }}
                className="text-slate-400 hover:text-white cursor-pointer"
              >
                <X className="w-5 h-5" />
              </button>
            </div>
            <form onSubmit={handleAddSource} className="p-6 space-y-4 overflow-y-auto">
              {!editingStalkerId && (
                <div className="inline-flex rounded-xl border border-slate-800 bg-slate-950 p-1 w-full">
                  {[
                    { id: 'url' as const, label: 'M3U URL', icon: Link2 },
                    { id: 'upload' as const, label: 'Upload', icon: Upload },
                    { id: 'paste' as const, label: 'Paste', icon: FileText },
                    { id: 'stalker' as const, label: 'Stalker Portal', icon: Tv },
                  ].map((t) => {
                    const Icon = t.icon;
                    const activeClass =
                      t.id === 'stalker'
                        ? 'bg-violet-500/20 text-violet-200'
                        : 'bg-sky-500/20 text-sky-300';
                    return (
                      <button
                        key={t.id}
                        type="button"
                        onClick={() => {
                          setAddTab(t.id);
                          setStalkerTestResult(null);
                        }}
                        className={`flex-1 inline-flex items-center justify-center gap-1.5 rounded-lg py-1.5 text-xs font-medium transition cursor-pointer ${
                          addTab === t.id ? activeClass : 'text-slate-400 hover:text-white'
                        }`}
                      >
                        <Icon className="w-3.5 h-3.5" /> {t.label}
                      </button>
                    );
                  })}
                </div>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs text-slate-300 mb-1">Display Name</label>
                  <input
                    value={newName}
                    onChange={(e) => setNewName(e.target.value)}
                    required
                    placeholder={
                      addTab === 'stalker'
                        ? 'e.g. Living Room Stalker'
                        : 'e.g. HDHomeRun OTA or Main IPTV'
                    }
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                  />
                </div>
                <div>
                  <label className="block text-xs text-slate-300 mb-1">Source ID (optional slug)</label>
                  <input
                    value={newId}
                    onChange={(e) => setNewId(e.target.value)}
                    disabled={Boolean(editingStalkerId)}
                    placeholder="auto from name"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm font-mono text-white disabled:opacity-50 focus:border-sky-500 focus:outline-none"
                  />
                </div>
              </div>

              {addTab === 'url' && (
                <div>
                  <label className="block text-xs text-slate-300 mb-1">M3U / M3U8 URL</label>
                  <input
                    value={newUrl}
                    onChange={(e) => setNewUrl(e.target.value)}
                    required
                    placeholder="http://192.168.1.10/lineup.m3u"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm font-mono text-white focus:border-sky-500 focus:outline-none"
                  />
                </div>
              )}

              {addTab === 'upload' && (
                <div>
                  <label className="block text-xs text-slate-300 mb-1">M3U / M3U8 File</label>
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept=".m3u,.m3u8,audio/x-mpegurl,text/plain"
                    onChange={(e) => setNewFile(e.target.files?.[0] || null)}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-300"
                  />
                </div>
              )}

              {addTab === 'paste' && (
                <div>
                  <label className="block text-xs text-slate-300 mb-1">Paste M3U Contents</label>
                  <textarea
                    value={newPaste}
                    onChange={(e) => setNewPaste(e.target.value)}
                    required
                    rows={8}
                    placeholder={'#EXTM3U\n#EXTINF:-1 tvg-chno="5.1" group-title="Local",KGTV ABC\nhttp://...'}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 p-3 font-mono text-xs text-white focus:border-sky-500 focus:outline-none"
                  />
                </div>
              )}

              {addTab === 'stalker' && (
                <div className="space-y-3.5">
                  <div>
                    <label className="block text-xs text-slate-300 mb-1">
                      Stalker / Ministra Portal URL
                    </label>
                    <input
                      value={stalkerPortalUrl}
                      onChange={(e) => setStalkerPortalUrl(e.target.value)}
                      required
                      placeholder="http://portal.example.com:8080/c/"
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm font-mono text-white focus:border-violet-500 focus:outline-none"
                    />
                    <p className="text-[11px] text-slate-500 mt-1">
                      Supports <code className="font-mono">/c/</code>, <code className="font-mono">/portal.php</code>, or <code className="font-mono">/stalker_portal/server/load.php</code> — auto-discovers the API endpoint.
                    </p>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label className="block text-xs text-slate-300 mb-1">MAC Address</label>
                      <input
                        value={stalkerMac}
                        onChange={(e) => setStalkerMac(e.target.value)}
                        required
                        placeholder="00:1A:79:12:34:56"
                        className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm font-mono uppercase text-white focus:border-violet-500 focus:outline-none"
                      />
                    </div>
                    <div>
                      <label className="block text-xs text-slate-300 mb-1">Stream Delivery</label>
                      <select
                        value={stalkerStreamMode}
                        onChange={(e) =>
                          setStalkerStreamMode(e.target.value === 'redirect' ? 'redirect' : 'proxy')
                        }
                        className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-violet-500 focus:outline-none"
                      >
                        <option value="proxy">Proxy — relay with MAG/Lavf headers (Recommended for VLC)</option>
                        <option value="redirect">Redirect (302) — player connects directly</option>
                      </select>
                    </div>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label className="block text-xs text-slate-300 mb-1">
                        Username / Login <span className="text-slate-500">(optional)</span>
                      </label>
                      <input
                        value={stalkerUser}
                        onChange={(e) => setStalkerUser(e.target.value)}
                        placeholder="Leave blank if MAC-only"
                        className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-violet-500 focus:outline-none"
                      />
                    </div>
                    <div>
                      <label className="block text-xs text-slate-300 mb-1">
                        Password <span className="text-slate-500">(optional)</span>
                      </label>
                      <input
                        type="password"
                        value={stalkerPass}
                        onChange={(e) => setStalkerPass(e.target.value)}
                        placeholder="Portal password if required"
                        className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-violet-500 focus:outline-none"
                      />
                    </div>
                  </div>

                  {/* Collapsible Advanced STB Credentials */}
                  <div className="rounded-xl border border-slate-800 bg-slate-950/60 overflow-hidden">
                    <button
                      type="button"
                      onClick={() => setShowStalkerAdv((v) => !v)}
                      className="w-full px-3.5 py-2.5 flex items-center justify-between text-xs font-medium text-slate-300 hover:text-white cursor-pointer"
                    >
                      <span>Advanced STB Credentials (Model, Serial #, Device ID, Signature, Timezone)</span>
                      {showStalkerAdv ? (
                        <ChevronUp className="w-4 h-4 text-slate-400" />
                      ) : (
                        <ChevronDown className="w-4 h-4 text-slate-400" />
                      )}
                    </button>
                    {showStalkerAdv && (
                      <div className="px-3.5 pb-3.5 pt-1 border-t border-slate-800/80 space-y-3">
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                          <div>
                            <label className="block text-[11px] text-slate-400 mb-1">STB Model</label>
                            <select
                              value={stalkerStbType}
                              onChange={(e) => setStalkerStbType(e.target.value)}
                              className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white focus:border-violet-500 focus:outline-none"
                            >
                              {['MAG250', 'MAG254', 'MAG256', 'MAG322', 'MAG324', 'MAG424', 'MAG520'].map(
                                (m) => (
                                  <option key={m} value={m}>
                                    {m}
                                  </option>
                                )
                              )}
                            </select>
                          </div>
                          <div>
                            <label className="block text-[11px] text-slate-400 mb-1">Timezone</label>
                            <input
                              value={stalkerTimezone}
                              onChange={(e) => setStalkerTimezone(e.target.value)}
                              placeholder="America/Chicago"
                              className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs font-mono text-white focus:border-violet-500 focus:outline-none"
                            />
                          </div>
                        </div>
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                          <div>
                            <label className="block text-[11px] text-slate-400 mb-1">
                              Serial Number (SN)
                            </label>
                            <input
                              value={stalkerSn}
                              onChange={(e) => setStalkerSn(e.target.value)}
                              placeholder="Auto-derived from MAC"
                              className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs font-mono text-white focus:border-violet-500 focus:outline-none"
                            />
                          </div>
                          <div>
                            <label className="block text-[11px] text-slate-400 mb-1">Device ID</label>
                            <input
                              value={stalkerDevId}
                              onChange={(e) => setStalkerDevId(e.target.value)}
                              placeholder="Auto-derived from MAC"
                              className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs font-mono text-white focus:border-violet-500 focus:outline-none"
                            />
                          </div>
                        </div>
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                          <div>
                            <label className="block text-[11px] text-slate-400 mb-1">Device ID 2</label>
                            <input
                              value={stalkerDevId2}
                              onChange={(e) => setStalkerDevId2(e.target.value)}
                              placeholder="Auto-derived from SN"
                              className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs font-mono text-white focus:border-violet-500 focus:outline-none"
                            />
                          </div>
                          <div>
                            <label className="block text-[11px] text-slate-400 mb-1">Signature</label>
                            <input
                              value={stalkerSig}
                              onChange={(e) => setStalkerSig(e.target.value)}
                              placeholder="Auto-derived"
                              className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs font-mono text-white focus:border-violet-500 focus:outline-none"
                            />
                          </div>
                        </div>
                      </div>
                    )}
                  </div>

                  {/* Test Connection Banner */}
                  {stalkerTestResult && (
                    <div
                      className={`rounded-xl border px-3.5 py-2.5 text-xs ${
                        stalkerTestResult.ok
                          ? 'border-emerald-500/40 bg-emerald-950/40 text-emerald-200'
                          : 'border-rose-500/40 bg-rose-950/40 text-rose-200'
                      }`}
                    >
                      <div className="font-medium">{stalkerTestResult.message}</div>
                      {stalkerTestResult.detail?.sample_genres &&
                        stalkerTestResult.detail.sample_genres.length > 0 && (
                          <div className="text-[11px] text-emerald-300/80 mt-1 truncate">
                            Genres: {stalkerTestResult.detail.sample_genres.join(', ')}
                          </div>
                        )}
                    </div>
                  )}
                </div>
              )}

              {!editingStalkerId && (
                <label className="flex items-start gap-2.5 rounded-xl border border-slate-800 bg-slate-950/60 px-3.5 py-2.5 text-xs text-slate-300 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={importAutoMatch}
                    onChange={(e) => setImportAutoMatch(e.target.checked)}
                    className="mt-0.5 rounded border-slate-600 bg-slate-900 text-sky-500 cursor-pointer"
                  />
                  <span>
                    <span className="font-medium text-white">Auto-match EPG on import</span>
                    <span className="block text-[11px] text-slate-400">
                      Uncheck if you want to pick which groups are enabled first, then run Auto-Match manually.
                    </span>
                  </span>
                </label>
              )}

              <div className="flex flex-wrap items-center justify-between gap-2 pt-2">
                <div>
                  {addTab === 'stalker' && (
                    <button
                      type="button"
                      onClick={handleTestStalker}
                      disabled={stalkerTesting || busy}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-violet-500/40 bg-violet-500/15 hover:bg-violet-500/25 disabled:opacity-50 px-3 py-2 text-xs font-medium text-violet-200 cursor-pointer"
                    >
                      {stalkerTesting ? (
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      ) : (
                        <PlugZap className="w-3.5 h-3.5" />
                      )}
                      Test Connection
                    </button>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      setShowAddModal(false);
                      resetAddForm();
                    }}
                    className="rounded-lg border border-slate-700 bg-slate-950 hover:bg-slate-800 px-3.5 py-2 text-xs text-slate-300 cursor-pointer"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={busy}
                    className={`inline-flex items-center gap-1.5 rounded-lg disabled:opacity-50 px-4 py-2 text-xs font-semibold cursor-pointer ${
                      addTab === 'stalker'
                        ? 'bg-violet-500 hover:bg-violet-400 text-slate-950'
                        : 'bg-sky-500 hover:bg-sky-400 text-slate-950'
                    }`}
                  >
                    {busy ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    ) : addTab === 'stalker' ? (
                      <Tv className="w-3.5 h-3.5" />
                    ) : (
                      <Plus className="w-3.5 h-3.5" />
                    )}
                    {editingStalkerId
                      ? 'Save & Refresh Channels'
                      : addTab === 'stalker'
                      ? 'Connect & Load Channels'
                      : 'Load Playlist'}
                  </button>
                </div>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* EPG Channel Picker Modal */}
      {mappingTarget && (
        <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="w-full max-w-2xl rounded-2xl border border-slate-800 bg-slate-900 shadow-2xl overflow-hidden flex flex-col max-h-[82vh]">
            <div className="px-5 py-4 border-b border-slate-800 flex items-center justify-between gap-3">
              <div className="min-w-0">
                <h2 className="text-base font-semibold text-white truncate">
                  Map EPG for &ldquo;{mappingTarget.custom_name || mappingTarget.name}&rdquo;
                </h2>
                <p className="text-xs text-slate-400">
                  Choose any EPG profile and click the matching guide channel.
                </p>
              </div>
              <button
                onClick={() => {
                  setMappingTarget(null);
                  setDeepSuggestions([]);
                }}
                className="text-slate-400 hover:text-white cursor-pointer"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            {deepSuggestions.length > 0 && (
              <div className="px-4 py-3 border-b border-fuchsia-500/25 bg-fuchsia-950/20 space-y-2">
                <div className="flex items-center justify-between text-[11px] font-semibold text-fuchsia-200">
                  <span className="inline-flex items-center gap-1.5">
                    <Sparkles className="w-3.5 h-3.5 text-fuchsia-400" />
                    Top Deep Search Suggestions (click to map &amp; enable)
                  </span>
                  <span className="text-slate-400 font-normal">{deepSuggestions.length} closest</span>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 max-h-40 overflow-y-auto">
                  {deepSuggestions.map((cand) => (
                    <button
                      key={`${cand.epg_profile_id}::${cand.epg_channel_id}`}
                      type="button"
                      onClick={() => assignEpgChannel(cand.epg_profile_id, cand.epg_channel_id)}
                      className="text-left rounded-lg border border-fuchsia-500/25 bg-slate-950/80 hover:bg-fuchsia-500/15 hover:border-fuchsia-400/50 px-2.5 py-1.5 transition cursor-pointer"
                    >
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <span className="font-medium text-white truncate">
                          {cand.channel_number ? `${cand.channel_number} ` : ''}
                          {cand.display || cand.call_sign}
                        </span>
                        <span className="text-[10px] font-mono text-fuchsia-300 shrink-0">
                          {cand.epg_profile_id}
                        </span>
                      </div>
                      {cand.sample_titles.length > 0 && (
                        <div className="text-[10px] text-slate-400 truncate mt-0.5">
                          {cand.sample_titles.slice(0, 2).join(' · ')}
                        </div>
                      )}
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="p-4 border-b border-slate-800 grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <select
                value={pickerProfileId}
                onChange={(e) => setPickerProfileId(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
              >
                {catalog.map((p) => (
                  <option key={p.profile_id} value={p.profile_id}>
                    {p.profile_name} ({p.profile_id}) — {p.channel_count} ch
                  </option>
                ))}
              </select>
              <div className="relative">
                <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-2.5" />
                <input
                  value={pickerQuery}
                  onChange={(e) => setPickerQuery(e.target.value)}
                  autoFocus
                  placeholder="Search EPG channel #, callsign, or name…"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 pl-8 pr-3 py-2 text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
                />
              </div>
            </div>

            <div className="overflow-y-auto divide-y divide-slate-800/70 flex-1">
              {pickerChannels.length === 0 ? (
                <div className="p-10 text-center text-xs text-slate-400">
                  No matching EPG channels in profile <code className="font-mono">{pickerProfileId}</code>.
                  (Make sure that profile has run a grab to generate its xmltv.xml.)
                </div>
              ) : (
                pickerChannels.map((epg) => (
                  <button
                    key={epg.channel_id}
                    type="button"
                    onClick={() => assignEpgChannel(pickerProfileId, epg.channel_id)}
                    className="w-full text-left px-4 py-2.5 hover:bg-sky-500/15 flex items-center justify-between gap-3 transition cursor-pointer"
                  >
                    <div className="flex items-center gap-3 min-w-0">
                      {epg.icon ? (
                        <img
                          src={epg.icon}
                          alt=""
                          className="w-8 h-8 rounded object-contain bg-slate-950 p-0.5 border border-slate-800 shrink-0"
                        />
                      ) : (
                        <div className="w-8 h-8 rounded bg-slate-950 border border-slate-800 shrink-0" />
                      )}
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          {epg.channel_number && (
                            <span className="font-mono text-xs font-semibold px-1.5 py-0.5 rounded bg-slate-800 text-sky-300">
                              {epg.channel_number}
                            </span>
                          )}
                          <span className="text-xs font-semibold text-white truncate">
                            {epg.primary_name}
                          </span>
                        </div>
                        <div className="text-[11px] text-slate-400 truncate">
                          {epg.display_names.join(' · ')} ({epg.programme_count} shows)
                        </div>
                      </div>
                    </div>
                    <span className="text-[10px] font-mono text-slate-500 shrink-0">
                      {epg.station_id}
                    </span>
                  </button>
                ))
              )}
            </div>
          </div>
        </div>
      )}

      {/* Channel Metadata Override Modal */}
      {editingChannel && (
        <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="w-full max-w-md rounded-2xl border border-slate-800 bg-slate-900 shadow-2xl overflow-hidden">
            <div className="px-5 py-4 border-b border-slate-800 flex items-center justify-between">
              <h2 className="text-base font-semibold text-white">Edit Channel Output</h2>
              <button onClick={() => setEditingChannel(null)} className="text-slate-400 hover:text-white cursor-pointer">
                <X className="w-5 h-5" />
              </button>
            </div>
            <form onSubmit={saveChannelEdit} className="p-5 space-y-3.5">
              <p className="text-[11px] text-slate-400">
                Leave any field blank to automatically use the matched EPG channel value (or original M3U value if EPG override is disabled).
              </p>
              <div>
                <label className="block text-xs text-slate-300 mb-1">Custom Channel Number Override</label>
                <input
                  value={editChno}
                  onChange={(e) => setEditChno(e.target.value)}
                  placeholder={`Auto (EPG or M3U: ${editingChannel.tvg_chno || 'none'})`}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm font-mono text-white focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-xs text-slate-300 mb-1">Custom Display Name Override</label>
                <input
                  value={editName}
                  onChange={(e) => setEditName(e.target.value)}
                  placeholder={`Auto (EPG or M3U: ${editingChannel.name})`}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-xs text-slate-300 mb-1">Custom Group Title Override</label>
                <input
                  value={editGroup}
                  onChange={(e) => setEditGroup(e.target.value)}
                  placeholder={`Auto (M3U: ${editingChannel.group_title || 'Uncategorized'})`}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-xs text-slate-300 mb-1">Custom Logo URL Override</label>
                <input
                  value={editLogo}
                  onChange={(e) => setEditLogo(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs font-mono text-white focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setEditingChannel(null)}
                  className="rounded-lg border border-slate-700 bg-slate-950 hover:bg-slate-800 px-3.5 py-2 text-xs text-slate-300 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="rounded-lg bg-sky-500 hover:bg-sky-400 px-4 py-2 text-xs font-semibold text-slate-950 cursor-pointer"
                >
                  Save Overrides
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
