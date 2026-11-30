import { useEffect, useRef, useState } from 'react';
import { fetchUpdateVersions } from '../services/api';
import { POLL_INTERVALS } from '../utils/constants';
import { getSeenRemoteVersions, markRemoteVersionSeen } from '../utils/prefs';
import type { TabId } from '../types';

export interface VersionWatch {
  remoteVersion: string | null;
  updateAvailable: boolean;
  toastVersion: string | null;
  lastCheckAt: number | null;
  dismissToast: () => void;
  openUpdates: () => void;
}

export function useVersionWatch(setActiveTab: (tab: TabId) => void): VersionWatch {
  const [remoteVersion, setRemoteVersion] = useState<string | null>(null);
  const [updateAvailable, setUpdateAvailable] = useState(false);
  const [toastVersion, setToastVersion] = useState<string | null>(null);
  const [lastCheckAt, setLastCheckAt] = useState<number | null>(null);
  const toastShownRef = useRef<Set<string>>(new Set(getSeenRemoteVersions()));

  useEffect(() => {
    let stopped = false;
    async function poll() {
      const versions = await fetchUpdateVersions();
      if (stopped || !versions) return;
      setLastCheckAt(Date.now());
      const remote = versions.cached_remote || null;
      const installed = versions.installed || versions.running || null;
      setRemoteVersion(remote);
      const available = Boolean(remote && installed && remote !== installed);
      setUpdateAvailable(available);
      if (remote && available && !toastShownRef.current.has(remote)) {
        toastShownRef.current.add(remote);
        markRemoteVersionSeen(remote);
        setToastVersion(remote);
      }
    }
    void poll();
    const timer = window.setInterval(() => void poll(), POLL_INTERVALS.UPDATE_CHECK);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, []);

  return {
    remoteVersion,
    updateAvailable,
    toastVersion,
    lastCheckAt,
    dismissToast: () => setToastVersion(null),
    openUpdates: () => {
      setToastVersion(null);
      setActiveTab('updates');
    },
  };
}
