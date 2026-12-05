import type {
  AiMatchConfig,
  AiMatchLogEntry,
  AiMatchRunResponse,
  AuthStatus,
  BackupItem,
  BackupPreviewResponse,
  BackupRestoreResponse,
  CacheOverview,
  ChannelStreamProbeResult,
  DeepMatchChannelResponse,
  EpgCatalogProfile,
  EpgChannel,
  EpgProgramme,
  GracenoteSettings,
  ImageSourceItem,
  LineupDetectResult,
  LineupSearchResponse,
  LogTailResponse,
  M3uChannel,
  M3uCombinedSummary,
  M3uGroupItem,
  M3uOutputConfig,
  M3uSource,
  ProfileConfigResponse,
  ProfileDashboard,
  ProfileSummary,
  RunRecord,
  ScheduleInfo,
  StalkerSourceConfig,
  StalkerTestResult,
  StationDiscoveryResponse,
  TvhTestResult,
  XtreamConfig,
} from '../types';

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(url: string, options: RequestInit = {}): Promise<T> {
  const res = await fetch(url, {
    credentials: 'include',
    headers: {
      'Content-Type': 'application/json',
      ...(options.headers || {}),
    },
    ...options,
  });

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (body?.detail) {
        detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail);
      }
    } catch {
      // ignore JSON parse errors
    }
    throw new ApiError(res.status, detail);
  }

  return res.json() as Promise<T>;
}

export const api = {
  // Auth
  getAuthStatus: () => request<AuthStatus>('/api/auth/status'),
  login: (username: string, password: string) =>
    request<{ ok: boolean; username: string }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    }),
  logout: () => request<{ ok: boolean }>('/api/auth/logout', { method: 'POST' }),

  // Profiles
  listProfiles: () => request<{ profiles: ProfileSummary[] }>('/api/profiles'),
  createProfile: (payload: { id: string; name: string; description?: string; clone_from?: string }) =>
    request<ProfileSummary>('/api/profiles', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateProfile: (profileId: string, payload: { name: string; description: string }) =>
    request<ProfileSummary>(`/api/profiles/${encodeURIComponent(profileId)}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  deleteProfile: (profileId: string) =>
    request<{ deleted: string }>(`/api/profiles/${encodeURIComponent(profileId)}`, {
      method: 'DELETE',
    }),
  getDashboard: (profileId: string) =>
    request<ProfileDashboard>(`/api/profiles/${encodeURIComponent(profileId)}/dashboard`),

  // Config
  getConfig: (profileId: string) =>
    request<ProfileConfigResponse>(`/api/profiles/${encodeURIComponent(profileId)}/config`),
  saveConfig: (
    profileId: string,
    settings: GracenoteSettings,
    image_sources: ImageSourceItem[]
  ) =>
    request<ProfileConfigResponse>(`/api/profiles/${encodeURIComponent(profileId)}/config`, {
      method: 'PUT',
      body: JSON.stringify({ settings, image_sources }),
    }),
  saveRawConfig: (profileId: string, raw_xml: string) =>
    request<ProfileConfigResponse>(`/api/profiles/${encodeURIComponent(profileId)}/config/raw`, {
      method: 'PUT',
      body: JSON.stringify({ raw_xml }),
    }),
  restoreConfigBackup: (profileId: string, filename: string) =>
    request<ProfileConfigResponse>(
      `/api/profiles/${encodeURIComponent(profileId)}/config/backups/${encodeURIComponent(filename)}/restore`,
      { method: 'POST' }
    ),
  createConfigBackup: (profileId: string) =>
    request<{ created: BackupItem; backups: BackupItem[] }>(
      `/api/profiles/${encodeURIComponent(profileId)}/config/backups`,
      { method: 'POST' }
    ),
  deleteConfigBackup: (profileId: string, filename: string) =>
    request<{ deleted: string; backups: BackupItem[] }>(
      `/api/profiles/${encodeURIComponent(profileId)}/config/backups/${encodeURIComponent(filename)}`,
      { method: 'DELETE' }
    ),
  importConfigXml: async (profileId: string, file: File): Promise<ProfileConfigResponse> => {
    const fd = new FormData();
    fd.append('file', file);
    const res = await fetch(
      `/api/profiles/${encodeURIComponent(profileId)}/config/import`,
      { method: 'POST', credentials: 'include', body: fd }
    );
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new ApiError(res.status, body?.detail || `Import failed (${res.status})`);
    }
    return res.json() as Promise<ProfileConfigResponse>;
  },
  previewPortalBackup: async (file: File): Promise<BackupPreviewResponse> => {
    const fd = new FormData();
    fd.append('file', file);
    const res = await fetch('/api/backup/preview', {
      method: 'POST',
      credentials: 'include',
      body: fd,
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new ApiError(res.status, body?.detail || `Preview failed (${res.status})`);
    }
    return res.json() as Promise<BackupPreviewResponse>;
  },
  restorePortalBackup: async (
    file: File,
    mode: 'merge' | 'replace'
  ): Promise<BackupRestoreResponse> => {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('mode', mode);
    const res = await fetch('/api/backup/restore', {
      method: 'POST',
      credentials: 'include',
      body: fd,
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new ApiError(res.status, body?.detail || `Restore failed (${res.status})`);
    }
    return res.json() as Promise<BackupRestoreResponse>;
  },

  // Tools
  detectLineup: (postal_code: string, lineupid = 'auto') =>
    request<LineupDetectResult>('/api/tools/detect-lineup', {
      method: 'POST',
      body: JSON.stringify({ postal_code, lineupid }),
    }),
  searchLineups: (postal_code: string) =>
    request<LineupSearchResponse>('/api/tools/search-lineups', {
      method: 'POST',
      body: JSON.stringify({ postal_code }),
    }),
  testTvheadend: (payload: { url: string; port: string; username?: string; password?: string }) =>
    request<TvhTestResult>('/api/tools/test-tvh', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  previewCron: (expr: string, count = 5) =>
    request<{ valid: boolean; expr: string; timezone: string; next_runs: string[] }>(
      `/api/tools/cron-preview?expr=${encodeURIComponent(expr)}&count=${count}`
    ),

  // Runs
  listRuns: (profileId: string, limit = 30) =>
    request<{ profile_id: string; active_run_id: number | null; runs: RunRecord[] }>(
      `/api/profiles/${encodeURIComponent(profileId)}/runs?limit=${limit}`
    ),
  startRun: (
    profileId: string,
    options: {
      days?: number | null;
      offset?: number | null;
      refresh_hours?: number | null;
      norefresh?: boolean;
      log_level?: string;
      langdetect?: boolean | null;
    } = {}
  ) =>
    request<{ run_id: number; profile_id: string; trigger: string; status: string; command: string }>(
      `/api/profiles/${encodeURIComponent(profileId)}/runs`,
      {
        method: 'POST',
        body: JSON.stringify(options),
      }
    ),
  cancelRun: (profileId: string) =>
    request<{ cancelled: boolean; profile_id: string }>(
      `/api/profiles/${encodeURIComponent(profileId)}/runs/cancel`,
      { method: 'POST' }
    ),
  getRunDetail: (runId: number) => request<RunRecord>(`/api/runs/${runId}`),
  deleteRun: (runId: number) =>
    request<{ deleted: number }>(`/api/runs/${runId}`, { method: 'DELETE' }),

  // Schedule
  getSchedule: (profileId: string) =>
    request<ScheduleInfo>(`/api/profiles/${encodeURIComponent(profileId)}/schedule`),
  saveSchedule: (
    profileId: string,
    payload: {
      enabled: boolean;
      cron_expr: string;
      run_on_startup: boolean;
      log_level: string;
      refresh_override: string;
    }
  ) =>
    request<ScheduleInfo>(`/api/profiles/${encodeURIComponent(profileId)}/schedule`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  // Stations
  getStations: (profileId: string) =>
    request<StationDiscoveryResponse>(`/api/profiles/${encodeURIComponent(profileId)}/stations`),
  fetchLiveStations: (profileId: string) =>
    request<StationDiscoveryResponse>(
      `/api/profiles/${encodeURIComponent(profileId)}/stations/fetch-live`,
      { method: 'POST' }
    ),
  saveStationFilter: (profileId: string, station_ids: string[]) =>
    request<{ slist: string; count: number }>(
      `/api/profiles/${encodeURIComponent(profileId)}/stations/filter`,
      {
        method: 'PUT',
        body: JSON.stringify({ station_ids }),
      }
    ),

  // EPG Inspector
  getEpgChannels: (profileId: string, q = '') =>
    request<{ channels: EpgChannel[] }>(
      `/api/profiles/${encodeURIComponent(profileId)}/epg/channels?q=${encodeURIComponent(q)}`
    ),
  getEpgProgrammes: (
    profileId: string,
    params: { channel_id?: string; q?: string; limit?: number; offset?: number } = {}
  ) => {
    const qs = new URLSearchParams();
    if (params.channel_id) qs.set('channel_id', params.channel_id);
    if (params.q) qs.set('q', params.q);
    if (params.limit) qs.set('limit', String(params.limit));
    if (params.offset) qs.set('offset', String(params.offset));
    return request<{ total: number; items: EpgProgramme[] }>(
      `/api/profiles/${encodeURIComponent(profileId)}/epg/programmes?${qs.toString()}`
    );
  },

  // Cache & Backups
  getCacheOverview: (profileId: string) =>
    request<CacheOverview>(`/api/profiles/${encodeURIComponent(profileId)}/cache`),
  clearCache: (profileId: string, scope: 'guide' | 'details' | 'backups' | 'all') =>
    request<{ scope: string; removed_files: number; freed_bytes: number; overview: CacheOverview }>(
      `/api/profiles/${encodeURIComponent(profileId)}/cache/clear`,
      {
        method: 'POST',
        body: JSON.stringify({ scope }),
      }
    ),
  restoreXmltvBackup: (profileId: string, filename: string) =>
    request<{ restored: string; size_bytes: number; overview: CacheOverview }>(
      `/api/profiles/${encodeURIComponent(profileId)}/cache/backups/${encodeURIComponent(filename)}/restore`,
      { method: 'POST' }
    ),
  deleteXmltvBackup: (profileId: string, filename: string) =>
    request<{ deleted: string; overview: CacheOverview }>(
      `/api/profiles/${encodeURIComponent(profileId)}/cache/backups/${encodeURIComponent(filename)}`,
      { method: 'DELETE' }
    ),

  // Logs
  listLogs: (profileId: string) =>
    request<{ files: BackupItem[] }>(`/api/profiles/${encodeURIComponent(profileId)}/logs`),
  tailLog: (
    profileId: string,
    params: { filename?: string; lines?: number; level?: string; search?: string } = {}
  ) => {
    const qs = new URLSearchParams();
    if (params.filename) qs.set('filename', params.filename);
    if (params.lines) qs.set('lines', String(params.lines));
    if (params.level) qs.set('level', params.level);
    if (params.search) qs.set('search', params.search);
    return request<LogTailResponse>(
      `/api/profiles/${encodeURIComponent(profileId)}/logs/tail?${qs.toString()}`
    );
  },

  // M3U & Multi-Profile Mapping
  getM3uSummary: () =>
    request<{ summary: M3uCombinedSummary; sources: M3uSource[] }>('/api/m3u/summary'),
  addM3uUrlSource: (payload: { id: string; name: string; url: string; auto_match?: boolean }) =>
    request<{
      source: M3uSource;
      sync: { total: number; added: number; updated: number; removed: number };
      auto_match?: { matched: number; already_mapped: number; unmatched: number } | null;
    }>(
      '/api/m3u/sources/url',
      { method: 'POST', body: JSON.stringify(payload) }
    ),
  addM3uPasteSource: (payload: { id: string; name: string; content: string; auto_match?: boolean }) =>
    request<{
      source: M3uSource;
      sync: { total: number; added: number; updated: number; removed: number };
      auto_match?: { matched: number; already_mapped: number; unmatched: number } | null;
    }>(
      '/api/m3u/sources/paste',
      { method: 'POST', body: JSON.stringify(payload) }
    ),
  uploadM3uSource: async (id: string, name: string, file: File, autoMatch?: boolean) => {
    const fd = new FormData();
    fd.append('id', id);
    fd.append('name', name);
    fd.append('file', file);
    if (autoMatch !== undefined) {
      fd.append('auto_match', String(autoMatch));
    }
    const res = await fetch('/api/m3u/sources/upload', {
      method: 'POST',
      credentials: 'include',
      body: fd,
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new ApiError(res.status, body?.detail || `Upload failed (${res.status})`);
    }
    return res.json() as Promise<{
      source: M3uSource;
      sync: { total: number; added: number; updated: number; removed: number };
      auto_match?: { matched: number; already_mapped: number; unmatched: number } | null;
    }>;
  },
  testStalkerSource: (payload: StalkerSourceConfig) =>
    request<StalkerTestResult>('/api/m3u/sources/stalker/test', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  addStalkerSource: (payload: StalkerSourceConfig & { id: string; name: string; auto_match?: boolean }) =>
    request<{
      source: M3uSource;
      sync: { total: number; added: number; updated: number; removed: number };
      auto_match?: { matched: number; already_mapped: number; unmatched: number } | null;
      stalker?: { api_endpoint: string; genre_count: number; channel_count: number };
    }>('/api/m3u/sources/stalker', { method: 'POST', body: JSON.stringify(payload) }),
  updateM3uSource: (
    sourceId: string,
    payload: {
      name?: string;
      url?: string;
      enabled?: boolean;
      source_config?: Partial<StalkerSourceConfig>;
    }
  ) =>
    request<M3uSource>(`/api/m3u/sources/${encodeURIComponent(sourceId)}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  refreshM3uSource: (sourceId: string) =>
    request<{
      source: M3uSource;
      sync: { total: number; added: number; updated: number; removed: number };
      auto_match?: { matched: number; already_mapped: number; unmatched: number } | null;
    }>(
      `/api/m3u/sources/${encodeURIComponent(sourceId)}/refresh`,
      { method: 'POST' }
    ),
  deleteM3uSource: (sourceId: string) =>
    request<{ deleted: string }>(`/api/m3u/sources/${encodeURIComponent(sourceId)}`, {
      method: 'DELETE',
    }),
  listM3uChannels: (params: {
    source_id?: string;
    group?: string;
    status?: string;
    q?: string;
    include_disabled_groups?: boolean;
  } = {}) => {
    const qs = new URLSearchParams();
    if (params.source_id) qs.set('source_id', params.source_id);
    if (params.group) qs.set('group', params.group);
    if (params.status) qs.set('status', params.status);
    if (params.q) qs.set('q', params.q);
    if (params.include_disabled_groups) qs.set('include_disabled_groups', 'true');
    return request<{
      total: number;
      filtered: number;
      groups: string[];
      output_groups?: string[];
      channels: M3uChannel[];
      summary: M3uCombinedSummary;
    }>(`/api/m3u/channels?${qs.toString()}`);
  },
  updateM3uChannel: (
    channelId: number,
    payload: {
      enabled?: boolean;
      custom_name?: string;
      custom_logo?: string;
      custom_chno?: string;
      custom_group?: string;
      epg_profile_id?: string | null;
      epg_channel_id?: string;
    }
  ) =>
    request<{ channel: M3uChannel; auto_matched?: boolean; summary: M3uCombinedSummary }>(
      `/api/m3u/channels/${channelId}`,
      { method: 'PUT', body: JSON.stringify(payload) }
    ),
  testChannelStream: (channelId: number) =>
    request<ChannelStreamProbeResult>(`/api/m3u/channels/${channelId}/test-stream`, {
      method: 'POST',
    }),
  deepMatchM3uChannel: (
    channelId: number,
    payload: { profile_ids?: string[]; use_ai?: boolean; apply_and_enable?: boolean } = {}
  ) =>
    request<DeepMatchChannelResponse>(`/api/m3u/channels/${channelId}/deep-match`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  bulkUpdateM3uChannels: (payload: {
    channel_ids: number[];
    enabled?: boolean;
    clear_mapping?: boolean;
    epg_profile_id?: string | null;
    custom_group?: string;
  }) =>
    request<{ updated: number; summary: M3uCombinedSummary }>('/api/m3u/channels/bulk', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listM3uGroups: (sourceId?: string) => {
    const qs = sourceId ? `?source_id=${encodeURIComponent(sourceId)}` : '';
    return request<{ groups: M3uGroupItem[]; summary: M3uCombinedSummary }>(`/api/m3u/groups${qs}`);
  },
  toggleM3uGroups: (payload: { groups: string[]; enabled: boolean; source_id?: string | null }) =>
    request<{ updated: number; groups: M3uGroupItem[]; summary: M3uCombinedSummary }>(
      '/api/m3u/groups/toggle',
      { method: 'POST', body: JSON.stringify(payload) }
    ),
  autoMatchM3u: (payload: {
    source_id?: string | null;
    profile_ids?: string[];
    groups?: string[];
    match_by_number?: boolean;
    overwrite_existing?: boolean;
  }) =>
    request<{
      matched: number;
      already_mapped: number;
      unmatched: number;
      total_scanned: number;
      enabled_groups_scanned?: number;
      summary: M3uCombinedSummary;
    }>('/api/m3u/auto-match', { method: 'POST', body: JSON.stringify(payload) }),
  getEpgCatalog: () => request<{ profiles: EpgCatalogProfile[] }>('/api/m3u/epg-catalog'),
  getAiMatchConfig: () => request<AiMatchConfig>('/api/m3u/ai-config'),
  saveAiMatchConfig: (payload: {
    provider: AiMatchConfig['provider'];
    api_key?: string;
    clear_api_key?: boolean;
    base_url?: string;
    model?: string;
    min_confidence?: number;
    batch_size?: number;
  }) =>
    request<AiMatchConfig>('/api/m3u/ai-config', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  listAiModels: (payload?: {
    provider: AiMatchConfig['provider'];
    api_key?: string;
    base_url?: string;
  }) =>
    request<{ provider: string; models: Array<{ id: string; display_name: string }> }>(
      '/api/m3u/ai-config/models',
      { method: 'POST', body: JSON.stringify(payload || {}) }
    ),
  testAiMatchConfig: (payload?: {
    provider: AiMatchConfig['provider'];
    api_key?: string;
    base_url?: string;
    model?: string;
  }) =>
    request<{ ok: boolean; provider: string; model: string; message: string }>(
      '/api/m3u/ai-config/test',
      { method: 'POST', body: JSON.stringify(payload || {}) }
    ),
  runAiMatch: (payload: {
    source_id?: string | null;
    profile_ids?: string[];
    groups?: string[];
    overwrite_existing?: boolean;
    dry_run?: boolean;
    min_confidence?: number;
    max_channels?: number;
  }) =>
    request<AiMatchRunResponse>('/api/m3u/ai-match', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  runAiMatchStream: async (
    payload: {
      source_id?: string | null;
      profile_ids?: string[];
      groups?: string[];
      overwrite_existing?: boolean;
      dry_run?: boolean;
      min_confidence?: number;
      max_channels?: number;
    },
    onLog: (entry: AiMatchLogEntry) => void
  ): Promise<AiMatchRunResponse> => {
    const res = await fetch('/api/m3u/ai-match/stream', {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new ApiError(res.status, body?.detail || `AI match failed (${res.status})`);
    }
    if (!res.body) {
      throw new ApiError(500, 'Streaming not supported by browser');
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let finalResult: AiMatchRunResponse | null = null;
    let streamError = '';

    const processChunk = (block: string) => {
      let evType = 'message';
      const dataLines: string[] = [];
      for (const rawLine of block.split(/\r?\n/)) {
        if (rawLine.startsWith('event:')) {
          evType = rawLine.slice(6).trim();
        } else if (rawLine.startsWith('data:')) {
          dataLines.push(rawLine.slice(5).trim());
        }
      }
      if (dataLines.length === 0) return;
      const rawData = dataLines.join('\n');
      try {
        const parsed = JSON.parse(rawData);
        if (evType === 'log') {
          onLog(parsed as AiMatchLogEntry);
        } else if (evType === 'result') {
          finalResult = parsed as AiMatchRunResponse;
        } else if (evType === 'error') {
          streamError = parsed?.detail || 'AI matching failed';
        }
      } catch {
        // ignore malformed SSE chunk
      }
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split(/\r?\n\r?\n/);
      buffer = parts.pop() || '';
      for (const part of parts) {
        if (part.trim()) processChunk(part);
      }
    }
    if (buffer.trim()) processChunk(buffer);

    if (streamError) {
      throw new ApiError(400, streamError);
    }
    if (!finalResult) {
      throw new ApiError(500, 'AI match stream ended without a result');
    }
    return finalResult;
  },
  applyAiMatches: (
    matches: Array<{ channel_id: number; epg_profile_id: string; epg_channel_id: string }>
  ) =>
    request<{ applied: number; summary: M3uCombinedSummary }>('/api/m3u/ai-match/apply', {
      method: 'POST',
      body: JSON.stringify({ matches }),
    }),
  getM3uOutputConfig: () => request<M3uOutputConfig>('/api/m3u/output-config'),
  saveM3uOutputConfig: (payload: M3uOutputConfig) =>
    request<{ output_config: M3uOutputConfig; summary: M3uCombinedSummary }>(
      '/api/m3u/output-config',
      { method: 'PUT', body: JSON.stringify(payload) }
    ),

  // Xtream Codes config
  getXtreamConfig: () => request<XtreamConfig>('/api/xtream/config'),
  saveXtreamConfig: (payload: XtreamConfig) =>
    request<XtreamConfig>('/api/xtream/config', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  regenerateXtreamPassword: () =>
    request<XtreamConfig>('/api/xtream/regenerate-password', { method: 'POST' }),
};

export async function copyToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // fall through to textarea fallback
  }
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
  let ok = false;
  try {
    ok = document.execCommand('copy');
  } catch {
    ok = false;
  }
  document.body.removeChild(textarea);
  return ok;
}

export function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  let idx = 0;
  let val = bytes;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx++;
  }
  return `${val.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}
