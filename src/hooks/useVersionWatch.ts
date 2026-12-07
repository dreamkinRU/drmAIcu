import { useEffect, useRef, useState } from 'react';
import { fetchUpdateVersions, pushMain, mergePr, rebuildFrontend, type PushMainResult, type PushMode, type MergePrResult, type RebuildFrontendResult } from '../services/api';
import { isUpdateAvailable } from '../components/tabs/updatePresentation';
import { usePoll } from '../utils/poll';
import { getSeenRemoteVersions, markRemoteVersionSeen, getDismissedUnpushedHeads, markUnpushedHeadDismissed, getDismissedPrs, markPrDismissed, getSkippedVersions, skipRemoteVersion, unskipRemoteVersion, usePrefs } from '../utils/prefs';
import type { OpenPr, TabId, UpdateVersions } from '../types';

export interface UnpushedToast {
  count: number;
  head: string;
}

export interface PrToast {
  number: number;
  title: string;
  checks: 'none' | 'pending' | 'green' | 'red';
}

export interface VersionWatch {
  remoteVersion: string | null;
  openPrs: OpenPr[];
  openPrsError: string | null;
  refreshNow: () => void;
  versions: UpdateVersions | null;
  updateAvailable: boolean;
  frontendStale: boolean;
  skippedVersions: string[];
  skipVersion: (v: string) => void;
  unskipVersion: (v: string) => void;
  toastVersion: string | null;
  lastCheckAt: number | null;
  pollIntervalMs: number;
  unpushedToast: UnpushedToast | null;
  pushResult: PushMainResult | null;
  pushing: boolean;
  rebuildResult: RebuildFrontendResult | null;
  rebuildingFrontend: boolean;
  prToast: PrToast | null;
  mergeResult: MergePrResult | null;
  merging: boolean;
  dismissToast: () => void;
  dismissUnpushed: () => void;
  dismissPr: () => void;
  doPushMain: (mode?: PushMode) => Promise<void>;
  doMergePr: (number: number) => Promise<void>;
  doRebuildFrontend: () => Promise<void>;
  openUpdates: () => void;
}

export function useVersionWatch(setActiveTab: (tab: TabId) => void, activeTab: TabId): VersionWatch {
  const prefs = usePrefs();
  const [remoteVersion, setRemoteVersion] = useState<string | null>(null);
  const [openPrs, setOpenPrs] = useState<OpenPr[]>([]);
  const [versions, setVersions] = useState<UpdateVersions | null>(null);
  const [updateAvailable, setUpdateAvailable] = useState(false);
  const [frontendStale, setFrontendStale] = useState(false);
  const [skippedVersions, setSkippedVersions] = useState<string[]>(() => getSkippedVersions());
  const [toastVersion, setToastVersion] = useState<string | null>(null);
  const [lastCheckAt, setLastCheckAt] = useState<number | null>(null);
  const [unpushedToast, setUnpushedToast] = useState<UnpushedToast | null>(null);
  const [pushResult, setPushResult] = useState<PushMainResult | null>(null);
  const [pushing, setPushing] = useState(false);
  const [rebuildResult, setRebuildResult] = useState<RebuildFrontendResult | null>(null);
  const [rebuildingFrontend, setRebuildingFrontend] = useState(false);
  const [prToast, setPrToast] = useState<PrToast | null>(null);
  const [mergeResult, setMergeResult] = useState<MergePrResult | null>(null);
  const [merging, setMerging] = useState(false);
  const toastShownRef = useRef<Set<string>>(new Set(getSeenRemoteVersions()));
  const unpushedDismissedRef = useRef<Set<string>>(new Set(getDismissedUnpushedHeads()));
  const prDismissedRef = useRef<Set<string>>(new Set(getDismissedPrs()));

  const forcePrsRef = useRef(false);
  const pollRef = useRef<() => void>(() => {});
  pollRef.current = () => {
    void (async () => {
      let v: UpdateVersions | null = null;
      try {
        v = await fetchUpdateVersions(forcePrsRef.current);
      } catch {
        v = null;
      }
      forcePrsRef.current = false;
      // lastCheckAt обновляем при любой попытке опроса — иначе кольцо прогресса в шапке навсегда остаётся на 0.
      setLastCheckAt(Date.now());
      if (!v) return;
      setVersions(v);
      const versions = v;
      const remote = versions.cached_remote || null;
      const installed = versions.installed || versions.running || null;
      setRemoteVersion(remote);
      const skipped = getSkippedVersions();
      setSkippedVersions(skipped);
      const available = isUpdateAvailable(versions) && !(remote && skipped.includes(remote));
      setUpdateAvailable(available);
      // dist старше коммита HEAD (после апдейта build не пересобирался) — рассинхрон UI/кода
      const fe = (versions as { frontend?: { built?: boolean; updated_at?: string | null }; dates?: { installed?: string | null } }).frontend;
      const installedDate = (versions as { dates?: { installed?: string | null } }).dates?.installed;
      const feDate = fe?.updated_at ? Date.parse(fe.updated_at) : NaN;
      const headDate = installedDate ? Date.parse(installedDate) : NaN;
      setFrontendStale(Boolean(fe?.built && !Number.isNaN(feDate) && !Number.isNaN(headDate) && feDate < headDate - 60000));
      const remoteKey = (versions.behind?.commits?.[0]?.sha) || remote;
      if (remote && available && remoteKey && !toastShownRef.current.has(remoteKey)) {
        toastShownRef.current.add(remoteKey);
        markRemoteVersionSeen(remoteKey);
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
      setOpenPrs(versions.open_prs ?? []);
      const greenPrs = (versions.open_prs || []).filter(p => p.checks === 'green');
      const visiblePr = greenPrs.find(p => !prDismissedRef.current.has('#' + p.number)) || null;
      setPrToast(visiblePr ? { number: visiblePr.number, title: visiblePr.title, checks: visiblePr.checks } : null);
    })();
  };
  // Single shared versions poll: fast while the updates tab is active, slow otherwise.
  const pollSec = activeTab === 'updates' ? prefs.updatesPollActiveSec : prefs.updatesPollIdleSec;
  const pollIntervalMs = pollSec * 1000;
  usePoll(() => pollRef.current(), pollIntervalMs);

  // SSE: сервер пушит {rev} только при фактическом изменении снапшота; подписка экономит
  // пустые тики (fetch уйдёт в 304, если данные уже актуальны). Поллинг выше остаётся fallback.
  useEffect(() => {
    if (typeof EventSource === 'undefined') return;
    const es = new EventSource('/api/updates/events');
    es.onmessage = () => {
      if (!document.hidden) pollRef.current();
    };
    return () => es.close();
  }, []);

  return {
    remoteVersion,
    openPrs,
    openPrsError: versions?.open_prs_error ?? null,
    refreshNow: () => { forcePrsRef.current = true; pollRef.current(); },
    versions,
    updateAvailable,
    frontendStale,
    skippedVersions,
    skipVersion: (v: string) => { skipRemoteVersion(v); setSkippedVersions(getSkippedVersions()); },
    unskipVersion: (v: string) => { unskipRemoteVersion(v); setSkippedVersions(getSkippedVersions()); },
    toastVersion,
    lastCheckAt,
    pollIntervalMs,
    unpushedToast,
    pushResult,
    pushing,
    rebuildResult,
    rebuildingFrontend,
    prToast,
    mergeResult,
    merging,
    dismissToast: () => setToastVersion(null),
    dismissPr: () => {
      if (prToast) {
        prDismissedRef.current.add('#' + prToast.number);
        markPrDismissed(prToast.number);
      }
      setPrToast(null);
    },
    dismissUnpushed: () => {
      if (unpushedToast) {
        unpushedDismissedRef.current.add(unpushedToast.head);
        markUnpushedHeadDismissed(unpushedToast.head);
      }
      setUnpushedToast(null);
    },
    doRebuildFrontend: async () => {
      if (rebuildingFrontend) return;
      setRebuildingFrontend(true);
      setRebuildResult(null);
      const res = await rebuildFrontend();
      setRebuildResult(res);
      setRebuildingFrontend(false);
    },
    doPushMain: async (mode: PushMode = 'push') => {
      if (pushing) return;
      setPushing(true);
      setPushResult(null);
      const res = await pushMain(mode);
      setPushResult(res);
      setPushing(false);
      if (res?.success && unpushedToast) {
        unpushedDismissedRef.current.add(unpushedToast.head);
        markUnpushedHeadDismissed(unpushedToast.head);
        setUnpushedToast(null);
      }
    },
    doMergePr: async (number: number) => {
      if (merging) return;
      setMerging(true);
      setMergeResult(null);
      const res = await mergePr(number);
      setMergeResult(res);
      setMerging(false);
      if (res?.success) {
        prDismissedRef.current.add('#' + number);
        markPrDismissed(number);
        setPrToast(null);
      }
    },
    openUpdates: () => {
      setToastVersion(null);
      setUnpushedToast(null);
      setPrToast(null);
      setActiveTab('updates');
    },
  };
}
