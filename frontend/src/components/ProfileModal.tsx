import React, { useState } from 'react';
import { X, Plus, Trash2, Copy } from 'lucide-react';
import { api } from '../api/client';
import type { ProfileSummary } from '../types';

interface ProfileModalProps {
  profiles: ProfileSummary[];
  activeProfileId: string;
  onClose: () => void;
  onChanged: (selectId?: string) => void;
  notify: (type: 'success' | 'error' | 'info', text: string) => void;
}

export const ProfileModal: React.FC<ProfileModalProps> = ({
  profiles,
  activeProfileId,
  onClose,
  onChanged,
  notify,
}) => {
  const [id, setId] = useState('');
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [cloneFrom, setCloneFrom] = useState(activeProfileId);
  const [busy, setBusy] = useState(false);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      const created = await api.createProfile({
        id: id.trim().toLowerCase(),
        name: name.trim() || id.trim(),
        description: description.trim(),
        clone_from: cloneFrom || undefined,
      });
      notify('success', `Created profile "${created.name}" (endpoint ${created.xmltv_url})`);
      setId('');
      setName('');
      setDescription('');
      onChanged(created.id);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to create profile');
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async (pid: string) => {
    if (!window.confirm(`Delete profile "${pid}" and all its cached guide data and logs?`)) return;
    setBusy(true);
    try {
      await api.deleteProfile(pid);
      notify('info', `Deleted profile "${pid}"`);
      onChanged(pid === activeProfileId ? 'default' : undefined);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Failed to delete profile');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="w-full max-w-2xl rounded-2xl border border-slate-800 bg-slate-900 shadow-2xl overflow-hidden">
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-800">
          <div>
            <h2 className="text-lg font-semibold text-white">Lineup Profiles</h2>
            <p className="text-xs text-slate-400">
              Each profile has its own gracenote2epg.xml, schedule, cache, and XMLTV URL.
            </p>
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-white p-1">
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="p-6 space-y-6 max-h-[80vh] overflow-y-auto">
          <div className="space-y-2">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Existing Profiles ({profiles.length})
            </h3>
            <div className="divide-y divide-slate-800 rounded-xl border border-slate-800 bg-slate-950/60">
              {profiles.map((p) => (
                <div key={p.id} className="flex items-center justify-between px-4 py-3 gap-4">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="font-medium text-white truncate">{p.name}</span>
                      <span className="text-xs font-mono px-1.5 py-0.5 rounded bg-slate-800 text-sky-300">
                        {p.id}
                      </span>
                    </div>
                    <div className="text-xs text-slate-400 mt-0.5 flex flex-wrap gap-3">
                      <span>ZIP: {p.zipcode || 'unset'}</span>
                      <span>Lineup: {p.lineupid}</span>
                      <span className="font-mono text-slate-300">{p.xmltv_url}</span>
                    </div>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <button
                      onClick={() => {
                        onChanged(p.id);
                        onClose();
                      }}
                      className="px-2.5 py-1 rounded-lg text-xs font-medium bg-slate-800 hover:bg-slate-700 text-slate-200 cursor-pointer"
                    >
                      Select
                    </button>
                    {p.id !== 'default' && (
                      <button
                        onClick={() => handleDelete(p.id)}
                        disabled={busy}
                        className="p-1.5 rounded-lg text-rose-400 hover:bg-rose-950/60 hover:text-rose-300 cursor-pointer"
                        title="Delete profile"
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>

          <form onSubmit={handleCreate} className="space-y-4 rounded-xl border border-slate-800 bg-slate-950/50 p-4">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-sky-400 flex items-center gap-1.5">
              <Plus className="w-4 h-4" /> Create New Lineup Profile
            </h3>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-xs text-slate-300 mb-1">Profile ID (URL slug)</label>
                <input
                  value={id}
                  onChange={(e) => setId(e.target.value)}
                  required
                  pattern="[a-z0-9][a-z0-9_-]{0,47}"
                  placeholder="e.g. cable-hd or toronto-ota"
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-white font-mono focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-xs text-slate-300 mb-1">Display Name</label>
                <input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  required
                  placeholder="e.g. Cable HD Lineup"
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                />
              </div>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-xs text-slate-300 mb-1">Description (optional)</label>
                <input
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="e.g. Secondary tuner lineup"
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-xs text-slate-300 mb-1 flex items-center gap-1">
                  <Copy className="w-3 h-3" /> Clone settings from
                </label>
                <select
                  value={cloneFrom}
                  onChange={(e) => setCloneFrom(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
                >
                  <option value="">Start from defaults</option>
                  {profiles.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name} ({p.id})
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <div className="flex justify-end">
              <button
                type="submit"
                disabled={busy}
                className="inline-flex items-center gap-1.5 rounded-lg bg-sky-500 hover:bg-sky-400 disabled:opacity-50 px-4 py-2 text-sm font-semibold text-slate-950 cursor-pointer"
              >
                <Plus className="w-4 h-4" /> Create Profile
              </button>
            </div>
          </form>
        </div>
      </div>
    </div>
  );
};
