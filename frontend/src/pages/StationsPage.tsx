import React, { useEffect, useMemo, useState } from 'react';
import {
  Radio,
  Search,
  Save,
  CloudDownload,
  CheckSquare,
  Square,
  Loader2,
  FilterX,
} from 'lucide-react';
import { api } from '../api/client';
import type { StationItem } from '../types';

interface StationsPageProps {
  profileId: string;
  notify: (type: 'success' | 'error' | 'info', text: string) => void;
}

export const StationsPage: React.FC<StationsPageProps> = ({ profileId, notify }) => {
  const [stations, setStations] = useState<StationItem[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [source, setSource] = useState<string>('none');
  const [sourceDetail, setSourceDetail] = useState<string>('');
  const [search, setSearch] = useState('');
  const [onlySelected, setOnlySelected] = useState(false);
  const [loading, setLoading] = useState(true);
  const [fetchingLive, setFetchingLive] = useState(false);
  const [saving, setSaving] = useState(false);

  const applyPayload = (res: {
    source: string;
    source_detail: string;
    selected_ids: string[];
    stations: StationItem[];
  }) => {
    setSource(res.source);
    setSourceDetail(res.source_detail);
    setStations(res.stations);
    setSelected(new Set(res.selected_ids));
  };

  const loadLocal = async () => {
    setLoading(true);
    try {
      const res = await api.getStations(profileId);
      applyPayload(res);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to load stations');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadLocal();
  }, [profileId]);

  const handleFetchLive = async () => {
    setFetchingLive(true);
    try {
      const res = await api.fetchLiveStations(profileId);
      applyPayload(res);
      notify('success', `Fetched ${res.stations.length} stations live from Gracenote`);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to fetch live stations');
    } finally {
      setFetchingLive(false);
    }
  };

  const toggleStation = (sid: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(sid)) next.delete(sid);
      else next.add(sid);
      return next;
    });
  };

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return stations.filter((s) => {
      if (onlySelected && !selected.has(s.station_id)) return false;
      if (!q) return true;
      return (
        s.station_id.toLowerCase().includes(q) ||
        s.channel_no.toLowerCase().includes(q) ||
        s.call_sign.toLowerCase().includes(q) ||
        s.affiliate_name.toLowerCase().includes(q)
      );
    });
  }, [stations, search, onlySelected, selected]);

  const selectFiltered = () => {
    setSelected((prev) => {
      const next = new Set(prev);
      filtered.forEach((s) => next.add(s.station_id));
      return next;
    });
  };

  const clearSelection = () => setSelected(new Set());

  const handleSave = async () => {
    setSaving(true);
    try {
      const ids = Array.from(selected);
      const res = await api.saveStationFilter(profileId, ids);
      if (res.count === 0) {
        notify('success', 'Cleared slist filter — all lineup stations will be included');
      } else {
        notify('success', `Saved ${res.count} station(s) to slist in gracenote2epg.xml`);
      }
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to save station filter');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white tracking-tight">Station Picker</h1>
          <p className="text-xs text-slate-400 mt-1">
            Select specific stations for <code className="font-mono text-slate-200">slist</code>, or leave none checked to grab all channels in the lineup.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={handleFetchLive}
            disabled={fetchingLive}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900 hover:bg-slate-800 px-3.5 py-2 text-xs font-medium text-sky-300 transition cursor-pointer"
          >
            {fetchingLive ? (
              <Loader2 className="w-4 h-4 animate-spin" />
            ) : (
              <CloudDownload className="w-4 h-4" />
            )}
            Fetch Live from Gracenote
          </button>
          <button
            onClick={handleSave}
            disabled={saving}
            className="inline-flex items-center gap-1.5 rounded-xl bg-sky-500 hover:bg-sky-400 disabled:opacity-50 px-4 py-2 text-sm font-semibold text-slate-950 transition shadow-lg shadow-sky-500/20 cursor-pointer"
          >
            {saving ? <Loader2 className="w-4 h-4 animate-spin" /> : <Save className="w-4 h-4" />}
            Save Filter ({selected.size === 0 ? 'All' : selected.size})
          </button>
        </div>
      </div>

      {/* Controls */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-4 flex flex-col md:flex-row md:items-center justify-between gap-3">
        <div className="relative flex-1 max-w-md">
          <Search className="w-4 h-4 text-slate-500 absolute left-3 top-2.5" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search by channel #, callsign, network, or station ID…"
            className="w-full rounded-lg border border-slate-700 bg-slate-950 pl-9 pr-3 py-2 text-sm text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
          />
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-800 text-slate-400">
            Source: <span className="text-slate-200 font-mono">{source}</span>
            {sourceDetail ? ` (${sourceDetail})` : ''}
          </span>
          <label className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-slate-800 bg-slate-950 text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={onlySelected}
              onChange={(e) => setOnlySelected(e.target.checked)}
              className="rounded border-slate-600 bg-slate-900 text-sky-500"
            />
            Selected only
          </label>
          <button
            onClick={selectFiltered}
            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 cursor-pointer"
          >
            <CheckSquare className="w-3.5 h-3.5" /> Select Visible
          </button>
          <button
            onClick={clearSelection}
            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 cursor-pointer"
          >
            <FilterX className="w-3.5 h-3.5" /> Clear (Include All)
          </button>
        </div>
      </div>

      {/* Station Grid */}
      {loading ? (
        <div className="flex items-center justify-center py-20 text-slate-400 gap-2">
          <Loader2 className="w-5 h-5 animate-spin text-sky-400" /> Loading stations…
        </div>
      ) : stations.length === 0 ? (
        <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-12 text-center space-y-3">
          <Radio className="w-10 h-10 text-slate-600 mx-auto" />
          <div className="text-base font-medium text-white">No local stations discovered yet</div>
          <p className="text-xs text-slate-400 max-w-md mx-auto">{sourceDetail}</p>
          <button
            onClick={handleFetchLive}
            disabled={fetchingLive}
            className="inline-flex items-center gap-1.5 rounded-xl bg-sky-500 hover:bg-sky-400 px-4 py-2 text-sm font-semibold text-slate-950 cursor-pointer"
          >
            <CloudDownload className="w-4 h-4" /> Fetch Live Lineup Stations
          </button>
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
          {filtered.map((st) => {
            const isChecked = selected.has(st.station_id);
            return (
              <button
                key={st.station_id}
                type="button"
                onClick={() => toggleStation(st.station_id)}
                className={`text-left flex items-center gap-3 rounded-xl border p-3.5 transition cursor-pointer ${
                  isChecked
                    ? 'border-sky-500/60 bg-sky-500/10'
                    : 'border-slate-800 bg-slate-900/60 hover:border-slate-700'
                }`}
              >
                {isChecked ? (
                  <CheckSquare className="w-4 h-4 text-sky-400 shrink-0" />
                ) : (
                  <Square className="w-4 h-4 text-slate-600 shrink-0" />
                )}
                {st.icon ? (
                  <img
                    src={st.icon}
                    alt=""
                    className="w-9 h-9 rounded-lg object-contain bg-slate-950 p-1 border border-slate-800 shrink-0"
                    loading="lazy"
                  />
                ) : (
                  <div className="w-9 h-9 rounded-lg bg-slate-950 border border-slate-800 flex items-center justify-center text-xs font-bold text-slate-400 shrink-0">
                    {st.channel_no || '#'}
                  </div>
                )}
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5">
                    {st.channel_no && (
                      <span className="text-xs font-mono font-semibold px-1.5 py-0.5 rounded bg-slate-800 text-sky-300">
                        {st.channel_no}
                      </span>
                    )}
                    <span className="text-sm font-semibold text-white truncate">
                      {st.call_sign || st.affiliate_name || st.station_id}
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-400 truncate mt-0.5">
                    {st.affiliate_name ? `${st.affiliate_name} · ` : ''}ID: {st.station_id}
                  </div>
                </div>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
};
