export interface AuthStatus {
  auth_enabled: boolean;
  authenticated: boolean;
  username: string | null;
  xmltv_key_required: boolean;
  timezone: string;
  portal_version: string;
  gracenote2epg_version: string;
}

export interface XmltvSummary {
  exists: boolean;
  path: string;
  size_bytes: number;
  modified_at: string | null;
  channels_count: number;
  programmes_count: number;
  earliest_start: string | null;
  latest_stop: string | null;
}

export interface ScheduleInfo {
  profile_id: string;
  enabled: boolean;
  cron_expr: string;
  run_on_startup: boolean;
  log_level: 'default' | 'debug' | 'warning';
  refresh_override: string;
  last_scheduled_at: string | null;
  updated_at: string;
  next_run_at?: string | null;
  timezone?: string;
  next_runs?: string[];
  preview_runs?: string[];
}

export interface RunRecord {
  id: number;
  profile_id: string;
  trigger: string;
  status: 'running' | 'success' | 'failed' | 'cancelled' | 'interrupted';
  command: string;
  started_at: string;
  finished_at: string | null;
  duration_seconds: number | null;
  exit_code: number | null;
  stations_count: number | null;
  episodes_count: number | null;
  guide_downloaded: number | null;
  guide_cached: number | null;
  guide_failed: number | null;
  series_downloaded: number | null;
  series_cached: number | null;
  series_failed: number | null;
  network_requests: number | null;
  rate_limited: number | null;
  error_message: string | null;
  log_output?: string;
}

export interface ProfileSummary {
  id: string;
  name: string;
  description: string;
  created_at: string;
  updated_at: string;
  zipcode: string;
  lineupid: string;
  days: number;
  xmltv: XmltvSummary;
  schedule: ScheduleInfo;
  last_run: RunRecord | null;
  is_running: boolean;
  active_run_id: number | null;
  xmltv_url: string;
  xmltv_gz_url: string;
}

export interface BackupItem {
  filename: string;
  size_bytes: number;
  modified_at: string;
}

export interface CacheOverview {
  profile_id: string;
  total_size_bytes: number;
  guide: { files: number; size_bytes: number };
  series: { files: number; size_bytes: number };
  movies: { files: number; size_bytes: number };
  logs: { files: number; size_bytes: number };
  xmltv: { exists: boolean; size_bytes: number };
  xmltv_backups: { files: number; size_bytes: number; items: BackupItem[] };
  config_backups: { files: number; size_bytes: number; items: BackupItem[] };
}

export interface ProfileDashboard extends ProfileSummary {
  recent_runs: RunRecord[];
  cache: CacheOverview;
}

export interface ImageSourceItem {
  url: string;
  enabled: boolean;
}

export interface GracenoteSettings {
  zipcode: string;
  lineupid: string;
  days: number;
  slist: string;
  stitle: boolean;
  xdetails: boolean;
  xdesc: boolean;
  langdetect: boolean;
  epgenre: string;
  epicon: string;
  tvhoff: boolean;
  tvhurl: string;
  tvhport: string;
  tvhmatch: boolean;
  chmatch: boolean;
  usern: string;
  passw: string;
  redays: number;
  refresh: number;
  logrotate: string;
  relogs: string;
  rexmltv: string;
  reconf: string;
  dlworkers: string;
  dlthreshold: string;
  [key: string]: string | number | boolean;
}

export interface ProfileConfigResponse {
  profile_id: string;
  version: string;
  config_path: string;
  settings: GracenoteSettings;
  image_sources: ImageSourceItem[];
  raw_xml: string;
  backups: BackupItem[];
}

export interface LineupDetectResult {
  country: string;
  postal_code: string;
  resolved_city: string | null;
  resolved_province: string | null;
  location_source: string;
  tvtv_lineup_id: string;
  api_lineup_id: string;
  headend_id?: string;
  device_type: string;
  description: string;
  tvtv_url: string;
  validation_base_url: string;
  instructions: string[];
  sample_api_url: string;
}

export interface LineupOption {
  lineupid: string;
  display_id: string;
  api_lineup_id: string;
  headend_id: string;
  device: string;
  type: string;
  name: string;
  location: string;
  tvtv_url: string;
}

export interface LineupSearchResponse {
  country: string;
  postal_code: string;
  resolved_city: string | null;
  resolved_province: string | null;
  tvtv_url: string;
  lineups: LineupOption[];
}

export interface TvhTestResult {
  ok: boolean;
  status_code: number | null;
  base_url: string;
  channel_count: number;
  sample_channels: { number: string; name: string; enabled: boolean }[];
  message: string;
}

export interface StationItem {
  station_id: string;
  channel_no: string;
  call_sign: string;
  affiliate_name: string;
  icon: string;
  events_sample: number;
  selected: boolean;
}

export interface StationDiscoveryResponse {
  source: 'guide_cache' | 'xmltv' | 'live_gracenote' | 'none';
  source_detail: string;
  selected_ids: string[];
  filter_active: boolean;
  stations: StationItem[];
}

export interface EpgChannel {
  channel_id: string;
  station_id: string;
  display_names: string[];
  primary_name: string;
  channel_number: string;
  call_sign: string;
  icon: string;
  programme_count: number;
}

export interface EpgProgramme {
  channel_id: string;
  channel_name: string;
  start: string | null;
  stop: string | null;
  title: string;
  subtitle: string;
  description: string;
  categories: string[];
  episode_num: string;
  rating: string;
  icon: string;
  is_new: boolean;
  is_live: boolean;
}

export interface LogTailResponse {
  filename: string;
  exists: boolean;
  total_lines: number;
  returned_lines: number;
  lines: string[];
}

export interface BackupProfilePreview {
  id: string;
  name: string;
  description: string;
  action: 'update' | 'create';
  zipcode: string;
  lineupid: string;
  days: number;
  slist_count: number;
  schedule: {
    enabled: boolean;
    cron_expr: string;
    run_on_startup: boolean;
    log_level: string;
    refresh_override: string;
  };
}

export interface BackupPreviewResponse {
  exported_at: string | null;
  portal_version: string | null;
  profile_count: number;
  profiles: BackupProfilePreview[];
  would_delete_on_replace: string[];
}

export interface BackupRestoreResponse {
  mode: 'merge' | 'replace';
  created: string[];
  updated: string[];
  deleted: string[];
  total_restored: number;
  m3u_sources_restored?: number;
}

export interface StalkerSourceConfig {
  portal_url: string;
  mac: string;
  username?: string;
  password?: string;
  serial_number?: string;
  device_id?: string;
  device_id2?: string;
  signature?: string;
  stb_type?: string;
  timezone?: string;
  stream_mode?: 'redirect' | 'proxy';
  api_endpoint?: string;
}

export interface StalkerTestResult {
  ok: boolean;
  api_endpoint: string;
  mac: string;
  stb_type: string;
  genre_count: number;
  sample_genres: string[];
  account?: {
    login?: string;
    status?: string;
    expire_date?: string;
    mac?: string;
  };
}

export interface M3uSource {
  id: string;
  name: string;
  source_type: 'url' | 'upload' | 'stalker';
  url: string;
  source_config?: Partial<StalkerSourceConfig>;
  enabled: boolean;
  channel_count: number;
  enabled_count: number;
  mapped_count: number;
  last_refreshed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface M3uChannel {
  id: number;
  source_id: string;
  source_name: string;
  source_enabled: boolean;
  channel_key: string;
  enabled: boolean;
  sort_order: number;
  name: string;
  custom_name: string;
  tvg_id: string;
  tvg_name: string;
  tvg_logo: string;
  custom_logo: string;
  tvg_chno: string;
  custom_chno: string;
  group_title: string;
  custom_group: string;
  stream_url: string;
  extra_lines: string[];
  epg_profile_id: string | null;
  epg_channel_id: string;
  updated_at: string;
}

export interface M3uOutputConfig {
  only_mapped_channels: boolean;
  use_epg_channel_number: boolean;
  use_epg_channel_name: boolean;
  use_epg_logo: boolean;
  epg_name_style: 'clean' | 'primary' | 'callsign';
  auto_match_on_import: boolean;
}

export interface AiMatchConfig {
  provider: 'gemini' | 'grok' | 'openai' | 'openai_compatible';
  base_url: string;
  model: string;
  min_confidence: number;
  batch_size: number;
  has_api_key: boolean;
  api_key_preview: string;
  provider_key_previews?: Record<string, string>;
  provider_models?: Record<string, string>;
}

export interface AiMatchSuggestion {
  channel_id: number;
  channel_name: string;
  channel_group: string;
  source_name: string;
  epg_profile_id: string;
  epg_channel_id: string;
  epg_display: string;
  epg_channel_number: string;
  confidence: number;
  reason: string;
  applied: boolean;
}

export interface AiMatchLogEntry {
  ts: string;
  level: 'info' | 'success' | 'warn' | 'error';
  message: string;
}

export interface AiMatchRunResponse {
  provider: string;
  model: string;
  dry_run: boolean;
  total_eligible: number;
  processed: number;
  already_mapped: number;
  truncated: boolean;
  suggestions_count: number;
  applied_count: number;
  warning?: string;
  logs?: AiMatchLogEntry[];
  suggestions: AiMatchSuggestion[];
  summary: M3uCombinedSummary;
}

export interface DeepMatchCandidate {
  epg_profile_id: string;
  epg_channel_id: string;
  channel_number: string;
  call_sign: string;
  display: string;
  label: string;
  affiliate: string;
  sample_titles: string[];
  score: number;
}

export interface DeepMatchChannelResponse {
  matched: boolean;
  match_method: 'exact_alias' | 'deep_local' | 'ai' | 'none' | string;
  match_confidence: number;
  match_reason: string;
  ai_provider: string;
  ai_model: string;
  ai_attempted: boolean;
  ai_error: string;
  channel: M3uChannel;
  candidates: DeepMatchCandidate[];
  summary: M3uCombinedSummary;
}

export interface ChannelStreamProbeResult {
  ok: boolean;
  is_stalker: boolean;
  raw_cmd: string;
  resolved_url: string;
  stream_mode: string;
  http_status: number | null;
  content_type: string;
  bytes_read: number;
  used_user_agent: string;
  error: string;
}

export interface M3uGroupItem {
  group: string;
  total_count: number;
  enabled_count: number;
  mapped_count: number;
  enabled: boolean;
  all_enabled: boolean;
  source_ids: string[];
}

export interface M3uCombinedSummary {
  sources_count: number;
  enabled_sources_count: number;
  enabled_channels_count: number;
  mapped_channels_count: number;
  unmapped_channels_count: number;
  output_channels_count?: number;
  linked_profiles: string[];
  output_config?: M3uOutputConfig;
}

export interface EpgCatalogProfile {
  profile_id: string;
  profile_name: string;
  channel_count: number;
  channels: EpgChannel[];
}

export interface XtreamConfig {
  enabled: boolean;
  username: string;
  password: string;
  stream_mode: 'redirect' | 'proxy';
}
