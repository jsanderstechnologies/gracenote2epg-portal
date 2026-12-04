import React, { useState } from 'react';
import {
  LayoutDashboard,
  SlidersHorizontal,
  Radio,
  Terminal,
  Clock,
  Tv,
  HardDrive,
  FileText,
  LogOut,
  Menu,
  X,
  Layers,
  Activity,
  ListVideo,
} from 'lucide-react';
import type { AuthStatus, ProfileSummary } from '../types';

export type NavTab =
  | 'dashboard'
  | 'config'
  | 'stations'
  | 'm3u'
  | 'runs'
  | 'schedule'
  | 'guide'
  | 'cache'
  | 'logs';

interface LayoutProps {
  activeTab: NavTab;
  onSelectTab: (tab: NavTab) => void;
  profiles: ProfileSummary[];
  activeProfileId: string;
  onSelectProfile: (id: string) => void;
  onOpenProfilesModal: () => void;
  authStatus: AuthStatus | null;
  onLogout: () => void;
  children: React.ReactNode;
}

const NAV_ITEMS: { id: NavTab; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { id: 'dashboard', label: 'Dashboard', icon: LayoutDashboard },
  { id: 'config', label: 'Configuration', icon: SlidersHorizontal },
  { id: 'stations', label: 'Station Picker', icon: Radio },
  { id: 'm3u', label: 'M3U & Mapping', icon: ListVideo },
  { id: 'runs', label: 'Run & Console', icon: Terminal },
  { id: 'schedule', label: 'Scheduler', icon: Clock },
  { id: 'guide', label: 'EPG Inspector', icon: Tv },
  { id: 'cache', label: 'Cache & Backups', icon: HardDrive },
  { id: 'logs', label: 'Log Viewer', icon: FileText },
];

export const Layout: React.FC<LayoutProps> = ({
  activeTab,
  onSelectTab,
  profiles,
  activeProfileId,
  onSelectProfile,
  onOpenProfilesModal,
  authStatus,
  onLogout,
  children,
}) => {
  const [mobileOpen, setMobileOpen] = useState(false);
  const currentProfile = profiles.find((p) => p.id === activeProfileId);
  const anyRunning = profiles.some((p) => p.is_running);

  const sidebarContent = (
    <div className="flex flex-col h-full">
      <div className="px-5 py-5 flex items-center gap-3 border-b border-slate-800/80">
        <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-sky-500 to-indigo-600 flex items-center justify-center shadow-lg shadow-sky-500/20 shrink-0">
          <Tv className="w-5 h-5 text-white" />
        </div>
        <div className="min-w-0">
          <div className="text-sm font-bold text-white tracking-tight truncate">Gracenote2EPG</div>
          <div className="text-[11px] text-slate-400 truncate">
            g2epg {authStatus?.gracenote2epg_version || '…'} · Portal v{authStatus?.portal_version || '…'}
          </div>
        </div>
      </div>

      {/* Profile Selector */}
      <div className="px-4 py-3.5 border-b border-slate-800/80">
        <div className="flex items-center justify-between mb-1.5">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            Active Profile
          </span>
          <button
            onClick={onOpenProfilesModal}
            className="inline-flex items-center gap-1 text-[11px] text-sky-400 hover:text-sky-300 cursor-pointer"
          >
            <Layers className="w-3 h-3" /> Manage
          </button>
        </div>
        <select
          value={activeProfileId}
          onChange={(e) => onSelectProfile(e.target.value)}
          className="w-full rounded-lg border border-slate-700/80 bg-slate-950 px-2.5 py-2 text-xs font-medium text-white focus:border-sky-500 focus:outline-none"
        >
          {profiles.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name} ({p.id}){p.is_running ? ' ●' : ''}
            </option>
          ))}
        </select>
        {currentProfile && (
          <div className="mt-2 flex items-center justify-between text-[11px] text-slate-400">
            <span>ZIP: {currentProfile.zipcode || '—'}</span>
            <span className="font-mono text-slate-300 truncate max-w-[115px]">
              {currentProfile.lineupid}
            </span>
          </div>
        )}
      </div>

      {/* Navigation */}
      <nav className="flex-1 px-3 py-4 space-y-1 overflow-y-auto">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const active = activeTab === item.id;
          return (
            <button
              key={item.id}
              onClick={() => {
                onSelectTab(item.id);
                setMobileOpen(false);
              }}
              className={`w-full flex items-center justify-between px-3 py-2.5 rounded-xl text-sm font-medium transition cursor-pointer ${
                active
                  ? 'bg-sky-500/15 text-sky-300 border border-sky-500/30'
                  : 'text-slate-300 hover:bg-slate-800/70 hover:text-white border border-transparent'
              }`}
            >
              <span className="flex items-center gap-3">
                <Icon className={`w-4 h-4 ${active ? 'text-sky-400' : 'text-slate-400'}`} />
                {item.label}
              </span>
              {item.id === 'runs' && currentProfile?.is_running && (
                <span className="flex items-center gap-1 text-[10px] font-semibold px-1.5 py-0.5 rounded-full bg-amber-500/20 text-amber-300">
                  <Activity className="w-3 h-3 animate-pulse" /> LIVE
                </span>
              )}
            </button>
          );
        })}
      </nav>

      {/* Footer status */}
      <div className="px-4 py-3 border-t border-slate-800/80 text-xs text-slate-400 space-y-2">
        <div className="flex items-center justify-between">
          <span>Timezone</span>
          <span className="font-mono text-slate-300">{authStatus?.timezone || 'UTC'}</span>
        </div>
        {anyRunning && (
          <div className="flex items-center gap-1.5 text-amber-300 text-[11px]">
            <span className="w-2 h-2 rounded-full bg-amber-400 animate-ping" />
            Grab in progress…
          </div>
        )}
        {authStatus?.auth_enabled && (
          <button
            onClick={onLogout}
            className="w-full flex items-center justify-center gap-1.5 rounded-lg border border-slate-800 bg-slate-950 hover:bg-slate-800 py-1.5 text-xs text-slate-300 transition cursor-pointer"
          >
            <LogOut className="w-3.5 h-3.5" /> Sign Out ({authStatus.username})
          </button>
        )}
      </div>
    </div>
  );

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex">
      {/* Desktop sidebar */}
      <aside className="hidden lg:block w-64 shrink-0 border-r border-slate-800/80 bg-slate-900/60 sticky top-0 h-screen">
        {sidebarContent}
      </aside>

      {/* Mobile drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-40 lg:hidden flex">
          <div className="fixed inset-0 bg-black/60 backdrop-blur-xs" onClick={() => setMobileOpen(false)} />
          <aside className="relative z-50 w-72 bg-slate-900 border-r border-slate-800 h-full">
            <button
              onClick={() => setMobileOpen(false)}
              className="absolute top-4 right-4 text-slate-400 hover:text-white"
            >
              <X className="w-5 h-5" />
            </button>
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Main Content */}
      <div className="flex-1 min-w-0 flex flex-col">
        <header className="lg:hidden sticky top-0 z-30 flex items-center justify-between px-4 py-3 bg-slate-900/90 backdrop-blur-md border-b border-slate-800">
          <button
            onClick={() => setMobileOpen(true)}
            className="p-1.5 rounded-lg text-slate-300 hover:bg-slate-800"
          >
            <Menu className="w-5 h-5" />
          </button>
          <span className="font-semibold text-sm text-white">Gracenote2EPG Portal</span>
          <span className="text-xs font-mono px-2 py-0.5 rounded bg-slate-800 text-sky-300">
            {activeProfileId}
          </span>
        </header>

        <main className="flex-1 p-4 sm:p-6 lg:p-8 max-w-7xl w-full mx-auto">{children}</main>
      </div>
    </div>
  );
};
