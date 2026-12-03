import React, { useEffect, useState } from 'react';
import { Tv, Search, Loader2, Sparkles, Radio } from 'lucide-react';
import { api, formatDateTime } from '../api/client';
import type { EpgChannel, EpgProgramme } from '../types';

interface GuidePageProps {
  profileId: string;
  notify: (type: 'success' | 'error' | 'info', text: string) => void;
}

export const GuidePage: React.FC<GuidePageProps> = ({ profileId, notify }) => {
  const [channels, setChannels] = useState<EpgChannel[]>([]);
  const [selectedChannel, setSelectedChannel] = useState<string>('');
  const [channelFilter, setChannelFilter] = useState('');
  const [progQuery, setProgQuery] = useState('');
  const [programmes, setProgrammes] = useState<EpgProgramme[]>([]);
  const [total, setTotal] = useState(0);
  const [loadingChannels, setLoadingChannels] = useState(true);
  const [loadingProgs, setLoadingProgs] = useState(false);

  useEffect(() => {
    setSelectedChannel('');
    setLoadingChannels(true);
    api
      .getEpgChannels(profileId)
      .then((res) => setChannels(res.channels))
      .catch((err) => notify('error', err instanceof Error ? err.message : 'Failed to load EPG channels'))
      .finally(() => setLoadingChannels(false));
  }, [profileId]);

  useEffect(() => {
    const timer = setTimeout(() => {
      setLoadingProgs(true);
      api
        .getEpgProgrammes(profileId, {
          channel_id: selectedChannel || undefined,
          q: progQuery || undefined,
          limit: 100,
        })
        .then((res) => {
          setProgrammes(res.items);
          setTotal(res.total);
        })
        .catch((err) => notify('error', err instanceof Error ? err.message : 'Failed to load programmes'))
        .finally(() => setLoadingProgs(false));
    }, 200);
    return () => clearTimeout(timer);
  }, [profileId, selectedChannel, progQuery]);

  const visibleChannels = channels.filter((ch) => {
    const q = channelFilter.trim().toLowerCase();
    if (!q) return true;
    return (
      ch.primary_name.toLowerCase().includes(q) ||
      ch.channel_number.toLowerCase().includes(q) ||
      ch.call_sign.toLowerCase().includes(q) ||
      ch.station_id.toLowerCase().includes(q)
    );
  });

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-white tracking-tight">EPG Inspector</h1>
        <p className="text-xs text-slate-400 mt-1">
          Browse channels and search upcoming programmes directly inside the generated <code className="font-mono text-slate-200">xmltv.xml</code>.
        </p>
      </div>

      {loadingChannels ? (
        <div className="flex items-center justify-center py-24 text-slate-400 gap-2">
          <Loader2 className="w-5 h-5 animate-spin text-sky-400" /> Loading EPG data…
        </div>
      ) : channels.length === 0 ? (
        <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-12 text-center space-y-2">
          <Tv className="w-10 h-10 text-slate-600 mx-auto" />
          <div className="text-base font-medium text-white">No XMLTV data available yet</div>
          <p className="text-xs text-slate-400">
            Run a grab first to inspect channels, programme descriptions, artwork, and genres.
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          {/* Channels Sidebar */}
          <div className="lg:col-span-4 rounded-2xl border border-slate-800 bg-slate-900/60 overflow-hidden flex flex-col max-h-[70vh]">
            <div className="p-3 border-b border-slate-800 space-y-2">
              <div className="relative">
                <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-2.5" />
                <input
                  value={channelFilter}
                  onChange={(e) => setChannelFilter(e.target.value)}
                  placeholder={`Filter ${channels.length} channels…`}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 pl-8 pr-3 py-1.5 text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
                />
              </div>
              <button
                onClick={() => setSelectedChannel('')}
                className={`w-full text-left px-3 py-1.5 rounded-lg text-xs font-medium cursor-pointer ${
                  selectedChannel === ''
                    ? 'bg-sky-500/20 text-sky-300'
                    : 'text-slate-400 hover:bg-slate-800'
                }`}
              >
                All Channels ({channels.length})
              </button>
            </div>
            <div className="overflow-y-auto divide-y divide-slate-800/70">
              {visibleChannels.map((ch) => (
                <button
                  key={ch.channel_id}
                  onClick={() => setSelectedChannel(ch.channel_id)}
                  className={`w-full text-left px-3.5 py-2.5 flex items-center gap-3 transition cursor-pointer ${
                    selectedChannel === ch.channel_id
                      ? 'bg-sky-500/15 text-white'
                      : 'hover:bg-slate-800/40 text-slate-300'
                  }`}
                >
                  {ch.icon ? (
                    <img
                      src={ch.icon}
                      alt=""
                      className="w-8 h-8 rounded object-contain bg-slate-950 p-0.5 border border-slate-800 shrink-0"
                      loading="lazy"
                    />
                  ) : (
                    <Radio className="w-4 h-4 text-slate-500 shrink-0" />
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="text-xs font-medium truncate">{ch.primary_name}</div>
                    <div className="text-[11px] text-slate-500 font-mono truncate">
                      {ch.channel_number ? `Ch ${ch.channel_number} · ` : ''}
                      {ch.programme_count} shows
                    </div>
                  </div>
                </button>
              ))}
            </div>
          </div>

          {/* Programmes List */}
          <div className="lg:col-span-8 rounded-2xl border border-slate-800 bg-slate-900/60 overflow-hidden flex flex-col max-h-[70vh]">
            <div className="p-3.5 border-b border-slate-800 flex flex-col sm:flex-row sm:items-center justify-between gap-2">
              <div className="relative flex-1">
                <Search className="w-4 h-4 text-slate-500 absolute left-3 top-2.5" />
                <input
                  value={progQuery}
                  onChange={(e) => setProgQuery(e.target.value)}
                  placeholder="Search show titles, episodes, genres, or descriptions…"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 pl-9 pr-3 py-2 text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
                />
              </div>
              <span className="text-xs text-slate-400 shrink-0">
                Showing {programmes.length} of {total.toLocaleString()}
              </span>
            </div>

            <div className="overflow-y-auto divide-y divide-slate-800/70">
              {loadingProgs ? (
                <div className="p-12 text-center text-slate-400 text-xs flex items-center justify-center gap-2">
                  <Loader2 className="w-4 h-4 animate-spin text-sky-400" /> Searching programmes…
                </div>
              ) : programmes.length === 0 ? (
                <div className="p-12 text-center text-slate-400 text-xs">
                  No matching programmes found.
                </div>
              ) : (
                programmes.map((p, idx) => (
                  <div key={`${p.channel_id}-${p.start}-${idx}`} className="p-4 flex gap-3.5 hover:bg-slate-800/30">
                    {p.icon && (
                      <img
                        src={p.icon}
                        alt=""
                        className="w-16 h-20 rounded-lg object-cover bg-slate-950 border border-slate-800 shrink-0"
                        loading="lazy"
                      />
                    )}
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-semibold text-white">{p.title}</span>
                        {p.episode_num && (
                          <span className="text-[11px] font-mono px-1.5 py-0.5 rounded bg-slate-800 text-sky-300">
                            {p.episode_num}
                          </span>
                        )}
                        {p.is_new && (
                          <span className="inline-flex items-center gap-0.5 text-[10px] font-semibold px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300">
                            <Sparkles className="w-2.5 h-2.5" /> NEW
                          </span>
                        )}
                        {p.is_live && (
                          <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-rose-500/20 text-rose-300">
                            LIVE
                          </span>
                        )}
                        {p.rating && (
                          <span className="text-[10px] px-1.5 py-0.5 rounded border border-slate-700 text-slate-300">
                            {p.rating}
                          </span>
                        )}
                      </div>
                      {p.subtitle && <div className="text-xs text-sky-300">{p.subtitle}</div>}
                      <div className="text-[11px] text-slate-400">
                        <span className="text-slate-200 font-medium">{p.channel_name}</span> ·{' '}
                        {formatDateTime(p.start)} → {formatDateTime(p.stop)}
                      </div>
                      {p.description && (
                        <p className="text-xs text-slate-400 line-clamp-2 leading-relaxed">
                          {p.description}
                        </p>
                      )}
                      {p.categories.length > 0 && (
                        <div className="flex flex-wrap gap-1 pt-0.5">
                          {p.categories.slice(0, 5).map((cat) => (
                            <span
                              key={cat}
                              className="text-[10px] px-2 py-0.5 rounded-full bg-slate-800/90 text-slate-300"
                            >
                              {cat}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
