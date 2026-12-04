import React, { useRef, useState } from 'react';
import {
  Download,
  Upload,
  RotateCcw,
  Trash2,
  Plus,
  ShieldCheck,
  FileCode2,
  AlertTriangle,
  Loader2,
  CheckCircle2,
  Clock,
  X,
} from 'lucide-react';
import { api, formatBytes, formatDateTime } from '../api/client';
import type { BackupItem, BackupPreviewResponse, ProfileConfigResponse } from '../types';

interface BackupRestorePanelProps {
  profileId: string;
  backups: BackupItem[];
  onConfigUpdated: (res: ProfileConfigResponse) => void;
  onBackupsListUpdated: (items: BackupItem[]) => void;
  onPortalRestored: () => void;
  notify: (type: 'success' | 'error' | 'info', text: string) => void;
}

export const BackupRestorePanel: React.FC<BackupRestorePanelProps> = ({
  profileId,
  backups,
  onConfigUpdated,
  onBackupsListUpdated,
  onPortalRestored,
  notify,
}) => {
  const [busy, setBusy] = useState(false);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<BackupPreviewResponse | null>(null);
  const [restoreMode, setRestoreMode] = useState<'merge' | 'replace'>('merge');

  const jsonInputRef = useRef<HTMLInputElement | null>(null);
  const xmlInputRef = useRef<HTMLInputElement | null>(null);

  const handleSelectBackupFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setBusy(true);
    setSelectedFile(file);
    setPreview(null);
    try {
      const res = await api.previewPortalBackup(file);
      setPreview(res);
      setRestoreMode('merge');
    } catch (err) {
      setSelectedFile(null);
      notify('error', err instanceof Error ? err.message : 'Invalid backup file');
    } finally {
      setBusy(false);
      if (jsonInputRef.current) jsonInputRef.current.value = '';
    }
  };

  const handleConfirmRestore = async () => {
    if (!selectedFile || !preview) return;
    if (
      restoreMode === 'replace' &&
      preview.would_delete_on_replace.length > 0 &&
      !window.confirm(
        `Replace mode will DELETE ${preview.would_delete_on_replace.length} profile(s) not in this backup: ${preview.would_delete_on_replace.join(', ')}. Continue?`
      )
    ) {
      return;
    }
    setBusy(true);
    try {
      const res = await api.restorePortalBackup(selectedFile, restoreMode);
      setSelectedFile(null);
      setPreview(null);
      notify(
        'success',
        `Restored ${res.total_restored} profile(s) (${res.updated.length} updated, ${res.created.length} created${res.deleted.length ? `, ${res.deleted.length} removed` : ''})`
      );
      onPortalRestored();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Backup restore failed');
    } finally {
      setBusy(false);
    }
  };

  const handleImportXml = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setBusy(true);
    try {
      const res = await api.importConfigXml(profileId, file);
      onConfigUpdated(res);
      notify('success', `Imported ${file.name} into profile "${profileId}"`);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'XML import failed');
    } finally {
      setBusy(false);
      if (xmlInputRef.current) xmlInputRef.current.value = '';
    }
  };

  const handleCreateSnapshot = async () => {
    setBusy(true);
    try {
      const res = await api.createConfigBackup(profileId);
      onBackupsListUpdated(res.backups);
      notify('success', `Created snapshot ${res.created.filename}`);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Snapshot creation failed');
    } finally {
      setBusy(false);
    }
  };

  const handleRestoreSnapshot = async (filename: string) => {
    if (!window.confirm(`Restore profile "${profileId}" from snapshot "${filename}"?`)) return;
    setBusy(true);
    try {
      const res = await api.restoreConfigBackup(profileId, filename);
      onConfigUpdated(res);
      notify('success', `Restored configuration from ${filename}`);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Snapshot restore failed');
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteSnapshot = async (filename: string) => {
    if (!window.confirm(`Delete snapshot "${filename}"?`)) return;
    setBusy(true);
    try {
      const res = await api.deleteConfigBackup(profileId, filename);
      onBackupsListUpdated(res.backups);
      notify('info', `Deleted ${filename}`);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Delete failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* 1. Full Portal Backup & Restore (.json) */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/60 p-6 space-y-5">
        <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-white flex items-center gap-2">
              <ShieldCheck className="w-4 h-4 text-sky-400" /> Full Portal Backup & Restore (.json)
            </h2>
            <p className="text-xs text-slate-400 mt-1">
              Export all lineup profiles, <code className="font-mono text-slate-300">gracenote2epg.xml</code> settings, station filters (<code className="font-mono text-slate-300">slist</code>), image mirrors, and cron schedules into one portable file — ideal for server migrations or safe rollbacks.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <a
            href="/api/backup/export"
            className="inline-flex items-center gap-1.5 rounded-xl bg-sky-500 hover:bg-sky-400 px-4 py-2 text-xs font-semibold text-slate-950 transition shadow-lg shadow-sky-500/20"
          >
            <Download className="w-4 h-4" /> Download Full Backup (All Profiles)
          </a>
          <a
            href={`/api/backup/export?profile_id=${encodeURIComponent(profileId)}`}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-950 hover:bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 transition"
          >
            <Download className="w-3.5 h-3.5 text-sky-400" /> Export "{profileId}" Only (.json)
          </a>
          <input
            ref={jsonInputRef}
            type="file"
            accept=".json,application/json"
            onChange={handleSelectBackupFile}
            className="hidden"
          />
          <button
            type="button"
            disabled={busy}
            onClick={() => jsonInputRef.current?.click()}
            className="inline-flex items-center gap-1.5 rounded-xl border border-sky-500/40 bg-sky-500/10 hover:bg-sky-500/20 px-3.5 py-2 text-xs font-medium text-sky-300 transition cursor-pointer"
          >
            {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Upload className="w-3.5 h-3.5" />}
            Upload Backup to Restore…
          </button>
        </div>

        {/* Dry-run Preview Panel */}
        {preview && selectedFile && (
          <div className="rounded-xl border border-sky-500/40 bg-slate-950/90 p-5 space-y-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <div className="text-sm font-semibold text-white flex items-center gap-2">
                  <CheckCircle2 className="w-4 h-4 text-emerald-400" />
                  Backup Verified: <span className="font-mono text-sky-300">{selectedFile.name}</span>
                </div>
                <div className="text-xs text-slate-400 mt-0.5">
                  Exported {formatDateTime(preview.exported_at)} · {preview.profile_count} profile(s)
                  {preview.portal_version ? ` · Portal v${preview.portal_version}` : ''}
                </div>
              </div>
              <button
                type="button"
                onClick={() => {
                  setSelectedFile(null);
                  setPreview(null);
                }}
                className="text-slate-400 hover:text-white p-1 cursor-pointer"
                aria-label="Cancel restore"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="divide-y divide-slate-800 rounded-lg border border-slate-800 bg-slate-900/60">
              {preview.profiles.map((p) => (
                <div key={p.id} className="px-3.5 py-2.5 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs">
                  <div>
                    <div className="flex items-center gap-2">
                      <span
                        className={`text-[10px] font-semibold uppercase px-1.5 py-0.5 rounded ${
                          p.action === 'create'
                            ? 'bg-emerald-500/20 text-emerald-300'
                            : 'bg-sky-500/20 text-sky-300'
                        }`}
                      >
                        {p.action === 'create' ? 'Will Create' : 'Will Update'}
                      </span>
                      <span className="font-semibold text-white">{p.name}</span>
                      <code className="font-mono text-slate-400">({p.id})</code>
                    </div>
                    <div className="text-[11px] text-slate-400 mt-0.5">
                      ZIP: <span className="text-slate-200">{p.zipcode}</span> · Lineup:{' '}
                      <code className="text-slate-200">{p.lineupid}</code> · {p.days}d ·{' '}
                      {p.slist_count > 0 ? `${p.slist_count} stations filtered` : 'All stations'}
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5 text-[11px] text-slate-400 shrink-0">
                    <Clock className="w-3.5 h-3.5 text-slate-500" />
                    {p.schedule.enabled ? (
                      <span className="font-mono text-emerald-300">{p.schedule.cron_expr}</span>
                    ) : (
                      <span>Schedule disabled</span>
                    )}
                  </div>
                </div>
              ))}
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <label
                className={`flex items-start gap-2.5 rounded-xl border p-3 cursor-pointer text-xs ${
                  restoreMode === 'merge'
                    ? 'border-sky-500/60 bg-sky-500/10'
                    : 'border-slate-800 bg-slate-900/50'
                }`}
              >
                <input
                  type="radio"
                  name="restoreMode"
                  checked={restoreMode === 'merge'}
                  onChange={() => setRestoreMode('merge')}
                  className="mt-0.5"
                />
                <div>
                  <div className="font-semibold text-white">Merge (Recommended)</div>
                  <div className="text-[11px] text-slate-400 mt-0.5">
                    Update matching profiles & add missing ones. Keep any other existing profiles untouched.
                  </div>
                </div>
              </label>

              <label
                className={`flex items-start gap-2.5 rounded-xl border p-3 cursor-pointer text-xs ${
                  restoreMode === 'replace'
                    ? 'border-rose-500/60 bg-rose-500/10'
                    : 'border-slate-800 bg-slate-900/50'
                }`}
              >
                <input
                  type="radio"
                  name="restoreMode"
                  checked={restoreMode === 'replace'}
                  onChange={() => setRestoreMode('replace')}
                  className="mt-0.5"
                />
                <div>
                  <div className="font-semibold text-white">Replace All Profiles</div>
                  <div className="text-[11px] text-slate-400 mt-0.5">
                    Restore backup and remove extra non-default profiles not present in this file.
                  </div>
                </div>
              </label>
            </div>

            {restoreMode === 'replace' && preview.would_delete_on_replace.length > 0 && (
              <div className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
                <AlertTriangle className="w-4 h-4 shrink-0 text-rose-400 mt-0.5" />
                <span>
                  Replace mode will permanently delete profile(s):{' '}
                  <strong className="font-mono">{preview.would_delete_on_replace.join(', ')}</strong>
                </span>
              </div>
            )}

            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => {
                  setSelectedFile(null);
                  setPreview(null);
                }}
                className="rounded-lg border border-slate-700 bg-slate-900 hover:bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-300 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={handleConfirmRestore}
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500 hover:bg-emerald-400 disabled:opacity-50 px-4 py-2 text-xs font-semibold text-slate-950 cursor-pointer"
              >
                {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RotateCcw className="w-3.5 h-3.5" />}
                Confirm & Restore Backup
              </button>
            </div>
          </div>
        )}
      </section>

      {/* 2. Standalone gracenote2epg.xml Import / Export */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/60 p-6 space-y-4">
        <div>
          <h2 className="text-base font-semibold text-white flex items-center gap-2">
            <FileCode2 className="w-4 h-4 text-indigo-400" /> Standalone <code className="font-mono">gracenote2epg.xml</code> ({profileId})
          </h2>
          <p className="text-xs text-slate-400 mt-1">
            Download the raw XML config for this profile, or upload an existing <code className="font-mono text-slate-300">gracenote2epg.xml</code> from another server (Synology, Raspberry Pi, TVheadend).
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <a
            href={`/api/profiles/${encodeURIComponent(profileId)}/config/download`}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-950 hover:bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 transition"
          >
            <Download className="w-3.5 h-3.5 text-indigo-400" /> Download gracenote2epg.xml
          </a>
          <input
            ref={xmlInputRef}
            type="file"
            accept=".xml,application/xml,text/xml"
            onChange={handleImportXml}
            className="hidden"
          />
          <button
            type="button"
            disabled={busy}
            onClick={() => xmlInputRef.current?.click()}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-950 hover:bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 transition cursor-pointer"
          >
            <Upload className="w-3.5 h-3.5 text-indigo-400" /> Import gracenote2epg.xml…
          </button>
        </div>
      </section>

      {/* 3. Local Automatic Snapshots */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/60 overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-800 flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-white">Local Configuration Snapshots ({profileId})</h2>
            <p className="text-xs text-slate-400">
              Automatically saved before config edits, XML imports, or restores.
            </p>
          </div>
          <button
            type="button"
            disabled={busy}
            onClick={handleCreateSnapshot}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-950 hover:bg-slate-800 px-3 py-1.5 text-xs font-medium text-sky-300 cursor-pointer"
          >
            <Plus className="w-3.5 h-3.5" /> Create Snapshot Now
          </button>
        </div>
        {backups.length === 0 ? (
          <div className="px-5 py-10 text-center text-sm text-slate-400">
            No local configuration snapshots yet. Click <strong>Create Snapshot Now</strong> or save a configuration change.
          </div>
        ) : (
          <div className="divide-y divide-slate-800">
            {backups.map((b) => (
              <div
                key={b.filename}
                className="px-5 py-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
              >
                <div>
                  <div className="text-sm font-mono text-white">{b.filename}</div>
                  <div className="text-xs text-slate-400">
                    {formatBytes(b.size_bytes)} · {formatDateTime(b.modified_at)}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <a
                    href={`/api/profiles/${encodeURIComponent(profileId)}/config/backups/${encodeURIComponent(b.filename)}/download`}
                    className="inline-flex items-center gap-1 rounded-lg bg-slate-800 hover:bg-slate-700 px-2.5 py-1.5 text-xs text-slate-200"
                  >
                    <Download className="w-3.5 h-3.5" /> Download
                  </a>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleRestoreSnapshot(b.filename)}
                    className="inline-flex items-center gap-1 rounded-lg bg-slate-800 hover:bg-slate-700 px-2.5 py-1.5 text-xs font-medium text-sky-300 cursor-pointer"
                  >
                    <RotateCcw className="w-3.5 h-3.5" /> Restore
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleDeleteSnapshot(b.filename)}
                    className="p-1.5 rounded-lg text-slate-500 hover:text-rose-400 hover:bg-rose-950/40 cursor-pointer"
                    title="Delete snapshot"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
};
