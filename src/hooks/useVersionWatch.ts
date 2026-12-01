import { useEffect, useRef, useState } from 'react';
import { fetchUpdateVersions, pushMain, type PushMainResult } from '../services/api';
import { POLL_INTERVALS } from '../utils/constants';
import { getSeenRemoteVersions, markRemoteVersionSeen, getDismissedUnpushedHeads, markUnpushedHeadDismissed } from '../utils/prefs';
import type { TabId } from '../types';

export interface UnpushedToast {
  count: number;
  head: string;
}

export interface VersionWatch {
  remoteVersion: string | null;
  updateAvailable: boolean;
  toastVersion: string | null;
  lastCheckAt: number | null;
  unpushedToast: UnpushedToast | null;
  pushResult: PushMainResult | null;
  pushing: boolean;
  dismissToast: () => void;
  dismissUnpushed: () => void;
  doPushMain: () => Promise<void>;
  openUpdates: () => void;
}

export function useVersionWatch(setActiveTab: (tab: TabId) => void): VersionWatch {
  const [remoteVersion, setRemoteVersion] = useState<string | null>(null);
  const [updateAvailable, setUpdateAvailable] = useState(false);
  const [toastVersion, setToastVersion] = useState<string | null>(null);
  const [lastCheckAt, setLastCheckAt] = useState<number | null>(null);
  const [unpushedToast, setUnpushedToast] = useState<UnpushedToast | null>(null);
  const [pushResult, setPushResult] = useState<PushMainResult | null>(null);
  const [pushing, setPushing] = useState(false);
  const toastShownRef = useRef<Set<string>>(new Set(getSeenRemoteVersions()));
  const unpushedDismissedRef = useRef<Set<string>>(new Set(getDismissedUnpushedHeads()));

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
      const unp = versions.unpushed;
      if (unp && unp.count > 0 && installed) {
        if (!unpushedDismissedRef.current.has(installed)) {
          setUnpushedToast({ count: unp.count, head: installed });
        }
      } else {
        setUnpushedToast(null);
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
    unpushedToast,
    pushResult,
    pushing,
    dismissToast: () => setToastVersion(null),
    dismissUnpushed: () => {
      if (unpushedToast) {
        unpushedDismissedRef.current.add(unpushedToast.head);
        markUnpushedHeadDismissed(unpushedToast.head);
      }
      setUnpushedToast(null);
    },
    doPushMain: async () => {
      if (pushing) return;
      setPushing(true);
      setPushResult(null);
      const res = await pushMain();
      setPushResult(res);
      setPushing(false);
      if (res?.success && unpushedToast) {
        unpushedDismissedRef.current.add(unpushedToast.head);
        markUnpushedHeadDismissed(unpushedToast.head);
        setUnpushedToast(null);
      }
    },
    openUpdates: () => {
      setToastVersion(null);
      setUnpushedToast(null);
      setActiveTab('updates');
    },
  };
}
