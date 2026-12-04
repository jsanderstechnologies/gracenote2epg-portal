import React, { useCallback, useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { api } from './api/client';
import { Layout, type NavTab } from './components/Layout';
import { LoginScreen } from './components/LoginScreen';
import { ProfileModal } from './components/ProfileModal';
import { ToastContainer, type ToastMessage } from './components/Toast';
import { DashboardPage } from './pages/DashboardPage';
import { ConfigPage } from './pages/ConfigPage';
import { StationsPage } from './pages/StationsPage';
import { M3uPage } from './pages/M3uPage';
import { RunsPage } from './pages/RunsPage';
import { SchedulePage } from './pages/SchedulePage';
import { GuidePage } from './pages/GuidePage';
import { CachePage } from './pages/CachePage';
import { LogsPage } from './pages/LogsPage';
import type { AuthStatus, ProfileSummary } from './types';

let toastSeq = 1;

export default function App() {
  const [authStatus, setAuthStatus] = useState<AuthStatus | null>(null);
  const [booting, setBooting] = useState(true);
  const [profiles, setProfiles] = useState<ProfileSummary[]>([]);
  const [activeProfileId, setActiveProfileId] = useState<string>('default');
  const [activeTab, setActiveTab] = useState<NavTab>('dashboard');
  const [profilesModalOpen, setProfilesModalOpen] = useState(false);
  const [toasts, setToasts] = useState<ToastMessage[]>([]);

  const notify = useCallback((type: 'success' | 'error' | 'info', text: string) => {
    const id = toastSeq++;
    setToasts((prev) => [...prev, { id, type, text }]);
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 4500);
  }, []);

  const dismissToast = useCallback((id: number) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const refreshProfiles = useCallback(async (selectId?: string) => {
    try {
      const res = await api.listProfiles();
      setProfiles(res.profiles);
      if (selectId && res.profiles.some((p) => p.id === selectId)) {
        setActiveProfileId(selectId);
      } else if (res.profiles.length > 0 && !res.profiles.some((p) => p.id === activeProfileId)) {
        setActiveProfileId(res.profiles[0].id);
      }
    } catch {
      // ignore if unauthenticated
    }
  }, [activeProfileId]);

  const boot = useCallback(async () => {
    setBooting(true);
    try {
      const status = await api.getAuthStatus();
      setAuthStatus(status);
      if (!status.auth_enabled || status.authenticated) {
        const res = await api.listProfiles();
        setProfiles(res.profiles);
        if (res.profiles.length > 0) {
          setActiveProfileId((prev) =>
            res.profiles.some((p) => p.id === prev) ? prev : res.profiles[0].id
          );
        }
      }
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Unable to reach portal API');
    } finally {
      setBooting(false);
    }
  }, [notify]);

  useEffect(() => {
    boot();
  }, [boot]);

  useEffect(() => {
    if (!authStatus || (authStatus.auth_enabled && !authStatus.authenticated)) return;
    const timer = setInterval(() => {
      if (document.visibilityState === 'visible') {
        refreshProfiles();
      }
    }, 15000);
    return () => clearInterval(timer);
  }, [authStatus, refreshProfiles]);

  const handleLogout = async () => {
    await api.logout();
    await boot();
  };

  if (booting) {
    return (
      <div className="min-h-screen bg-slate-950 flex items-center justify-center text-slate-400 gap-2.5">
        <Loader2 className="w-5 h-5 animate-spin text-sky-400" />
        <span>Loading Gracenote2EPG Portal…</span>
      </div>
    );
  }

  if (authStatus?.auth_enabled && !authStatus.authenticated) {
    return (
      <>
        <LoginScreen onSuccess={boot} />
        <ToastContainer toasts={toasts} onDismiss={dismissToast} />
      </>
    );
  }

  return (
    <>
      <Layout
        activeTab={activeTab}
        onSelectTab={setActiveTab}
        profiles={profiles}
        activeProfileId={activeProfileId}
        onSelectProfile={setActiveProfileId}
        onOpenProfilesModal={() => setProfilesModalOpen(true)}
        authStatus={authStatus}
        onLogout={handleLogout}
      >
        {activeTab === 'dashboard' && (
          <DashboardPage
            profileId={activeProfileId}
            xmltvKeyRequired={Boolean(authStatus?.xmltv_key_required)}
            onNavigate={setActiveTab}
            onRefreshProfiles={() => refreshProfiles()}
            notify={notify}
          />
        )}
        {activeTab === 'config' && (
          <ConfigPage
            profileId={activeProfileId}
            onConfigSaved={() => refreshProfiles()}
            notify={notify}
          />
        )}
        {activeTab === 'stations' && (
          <StationsPage profileId={activeProfileId} notify={notify} />
        )}
        {activeTab === 'm3u' && (
          <M3uPage
            xmltvKeyRequired={Boolean(authStatus?.xmltv_key_required)}
            notify={notify}
          />
        )}
        {activeTab === 'runs' && (
          <RunsPage
            profileId={activeProfileId}
            onRunStateChanged={() => refreshProfiles()}
            notify={notify}
          />
        )}
        {activeTab === 'schedule' && (
          <SchedulePage
            profileId={activeProfileId}
            onScheduleSaved={() => refreshProfiles()}
            notify={notify}
          />
        )}
        {activeTab === 'guide' && (
          <GuidePage profileId={activeProfileId} notify={notify} />
        )}
        {activeTab === 'cache' && (
          <CachePage profileId={activeProfileId} notify={notify} />
        )}
        {activeTab === 'logs' && (
          <LogsPage profileId={activeProfileId} notify={notify} />
        )}
      </Layout>

      {profilesModalOpen && (
        <ProfileModal
          profiles={profiles}
          activeProfileId={activeProfileId}
          onClose={() => setProfilesModalOpen(false)}
          onChanged={(selectId) => refreshProfiles(selectId)}
          notify={notify}
        />
      )}

      <ToastContainer toasts={toasts} onDismiss={dismissToast} />
    </>
  );
}
