import { useCallback, useEffect, useRef, useState } from 'react';
import type {
  UpdateDiagnostics,
  UpdateHistoryRecord,
  UpdateHistoryResponse,
  UpdateJournal,
  UpdateOverview,
  UpdateOverviewResponse,
  UpdatePatchesOverview,
  UpdateProgress,
  UpdateProgressResponse,
  UpdateStateResponse,
  UpdateVersions,
} from '../../types';
import { operationActivityLabel, updateAvailableLabel, updateSteps } from '../tabs/updatePresentation';
import type { UpdateStepView } from '../tabs/updatePresentation';
import { getPrefs } from '../../utils/prefs';
import { session } from '../../utils/storage';

async function callUpdate(path: string, operationId?: string, manualConfirmation = false): Promise<UpdateStateResponse> {
  const response = await fetch(path, {
    method: path.endsWith('/state') ? 'GET' : 'POST',
    headers: { 'Content-Type': 'application/json' },
    ...(operationId ? { body: JSON.stringify({ operation_id: operationId, manual_confirmation: manualConfirmation }) } : {}),
  });
  const data = await response.json().catch(() => ({ success: false, error: 'Сервер вернул некорректный ответ' }));
  if (!response.ok || !data.success) {
    throw new Error(data.error || `HTTP ${response.status}`);
  }
  return data as UpdateStateResponse;
}

export interface UseUpdateWizardProps {
  visible: boolean;
  incomingRequest: number;
  onBusyChange: (busy: boolean) => void;
  externalVersions?: UpdateVersions | null;
}

export interface LastRun {
  path: string;
  operationId?: string;
  manualConfirmation?: boolean;
}

function isNetworkFailure(e: any): boolean {
  const msg = String(e?.message || e || '');
  return e instanceof TypeError || /failed to fetch|networkerror|network error|load failed|fetch failed/i.test(msg);
}

export interface UseUpdateWizard {
  journal: UpdateJournal | null;
  versions: UpdateVersions | null;
  updateAvailable: boolean | null;
  diagnostics: UpdateDiagnostics | null;
  patchesOverview: UpdatePatchesOverview | null;
  versionError: boolean;
  versionErrorDetail: string;
  busy: boolean;
  history: UpdateHistoryRecord[];
  progress: UpdateProgress | null;
  activity: string;
  error: string;
  networkError: boolean;
  canRetry: boolean;
  retry: () => Promise<void>;
  confirmed: boolean;
  setConfirmed: (value: boolean) => void;
  restarting: boolean;
  loaded: boolean;
  copyStatus: string;
  live: UpdateJournal | null;
  state: string;
  canCheck: boolean;
  upToDate: boolean;
  localOnly: boolean;
  canApply: boolean;
  environmentRepair: boolean;
  canPrepare: boolean;
  canRecover: boolean;
  recover: () => Promise<void>;
  steps: UpdateStepView[];
  latestReport: UpdateHistoryRecord | null;
  refresh: () => Promise<void>;
  run: (path: string, operationId?: string, manualConfirmation?: boolean) => Promise<void>;
  restart: () => Promise<void>;
  copyReport: (item: UpdateHistoryRecord) => Promise<void>;
}

const NO_INCOMING_BLOCKER = 'Нет входящих коммитов для обновления.';

//Кеш последних актуальных данных в sessionStorage: переживает перезагрузку страницы,
//поэтому таблицы мастера не пустые, пока грузятся свежие данные с сервера.
const OVERVIEW_CACHE_KEY = 'drmUpdateOverviewCache';
const JOURNAL_CACHE_KEY = 'drmUpdateJournalCache';
const HISTORY_CACHE_KEY = 'drmUpdateHistoryCache';

interface OverviewCache {
  versions: UpdateVersions;
  diagnostics: UpdateDiagnostics | null;
  patches: UpdatePatchesOverview | null;
  updateAvailable: boolean;
  savedAt: number;
}

function readCache<T>(key: string): T | null {
  try {
    const raw = session.get(key);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}

export function useUpdateWizard({ visible, incomingRequest, onBusyChange, externalVersions }: UseUpdateWizardProps): UseUpdateWizard {
  const [journal, setJournal] = useState<UpdateJournal | null>(() => readCache<UpdateJournal | null>(JOURNAL_CACHE_KEY) ?? null);
  const [versions, setVersions] = useState<UpdateVersions | null>(() => readCache<OverviewCache>(OVERVIEW_CACHE_KEY)?.versions ?? null);
  const [updateAvailable, setUpdateAvailable] = useState<boolean | null>(() => readCache<OverviewCache>(OVERVIEW_CACHE_KEY)?.updateAvailable ?? null);
  const [diagnostics, setDiagnostics] = useState<UpdateDiagnostics | null>(() => readCache<OverviewCache>(OVERVIEW_CACHE_KEY)?.diagnostics ?? null);
  const [patchesOverview, setPatchesOverview] = useState<UpdatePatchesOverview | null>(() => readCache<OverviewCache>(OVERVIEW_CACHE_KEY)?.patches ?? null);
  const [versionError, setVersionError] = useState(false);
  const [versionErrorDetail, setVersionErrorDetail] = useState('');
  const versionFailRef = useRef(0);
  // versions come from the shared version store (useVersionWatch); overview is fetched
  // only on demand: when the tab becomes visible and after each mutating run().
  useEffect(() => {
    if (externalVersions) setVersions(externalVersions);
  }, [externalVersions]);
  const refreshOverview = useCallback(async () => {
    try {
      const response = await fetch('/api/updates/overview', { cache: 'no-store', signal: AbortSignal.timeout(getPrefs().updatesOverviewPollTimeoutSec * 1000) });
      const data = (await response.json()) as UpdateOverviewResponse;
      const overview: UpdateOverview | undefined = data?.overview;
      if (!response.ok || !data.success || !overview?.versions) {
        throw new Error((data as { error?: string })?.error || `HTTP ${response.status}`);
      }
      const ua = typeof overview.update_available === 'boolean'
        ? overview.update_available
        : updateAvailableLabel(overview.versions) === 'да';
      setVersions(overview.versions);
      setDiagnostics(overview.diagnostics || null);
      setPatchesOverview(overview.patches || null);
      setUpdateAvailable(ua);
      session.set(OVERVIEW_CACHE_KEY, JSON.stringify({
        versions: overview.versions,
        diagnostics: overview.diagnostics || null,
        patches: overview.patches || null,
        updateAvailable: ua,
        savedAt: Date.now(),
      } satisfies OverviewCache));
      versionFailRef.current = 0;
      setVersionError(false);
      setVersionErrorDetail('');
    } catch (err) {
      versionFailRef.current += 1;
      if (versionFailRef.current >= 2) {
        setVersionError(true);
        setVersionErrorDetail(err instanceof Error ? err.message : 'overview unavailable');
      }
    }
  }, []);
  useEffect(() => {
    if (visible) void refreshOverview();
  }, [visible, refreshOverview]);
  const [busy, setBusy] = useState(false);
  const [history, setHistory] = useState<UpdateHistoryRecord[]>(() => {
    const h = readCache<UpdateHistoryRecord[]>(HISTORY_CACHE_KEY);
    return Array.isArray(h) ? h : [];
  });
  const [progress, setProgress] = useState<UpdateProgress | null>(null);
  const [activity, setActivity] = useState('');
  const [error, setError] = useState('');
  const [networkError, setNetworkError] = useState(false);
  const [lastRun, setLastRun] = useState<LastRun | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [restarting, setRestarting] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [copyStatus, setCopyStatus] = useState('');
  const running = useRef(false);
  const requestStarted = useRef(0);
  const consumedRequest = useRef(0);
  const restartId = useRef<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const result = await callUpdate('/api/updates/state');
      setJournal(result.journal || null);
      session.set(JOURNAL_CACHE_KEY, JSON.stringify(result.journal || null));
      setLoaded(true);
    } catch (e: any) {
      setNetworkError(isNetworkFailure(e));
      setError(e?.message || 'Не удалось получить состояние Update Manager');
    }
  }, []);

  const refreshHistory = useCallback(async () => {
    try {
      const r = await fetch('/api/updates/history');
      const data = (await r.json()) as UpdateHistoryResponse;
      if (r.ok && Array.isArray(data.history)) {
        setHistory(data.history);
        session.set(HISTORY_CACHE_KEY, JSON.stringify(data.history));
      }
    } catch { /* old server or restart; keep existing records */ }
  }, []);
  useEffect(() => { if (visible && !running.current && !restarting && incomingRequest === consumedRequest.current) { void refresh(); void refreshHistory(); } }, [visible, refresh, refreshHistory]);
  useEffect(() => { onBusyChange(busy || restarting); }, [busy, restarting, onBusyChange]);
  useEffect(() => {
    if (!busy && !restarting && !['APPLYING', 'RESTORING', 'PREPARING'].includes(journal?.state || '')) return;
    let active = true;
    const poll = async () => {
      try {
        const r = await fetch('/api/updates/progress');
        const data = (await r.json()) as UpdateProgressResponse;
        if (active && r.ok && data.progress?.id) {
          const snapshot = data.progress;
          const fresh = Date.parse(snapshot.updated_at || '') >= requestStarted.current - 1000;
          if (!busy || fresh) setProgress(snapshot);
          if (!busy && !restarting && snapshot.state && !['APPLYING', 'RESTORING', 'PREPARING'].includes(snapshot.state)) void refresh();
        }
      } catch { /* restart or old server */ }
    };
    void poll();
    const timer = window.setInterval(poll, 800);
    return () => { active = false; window.clearInterval(timer); };
  }, [busy, restarting, journal?.state, refresh]);

  const run = async (path: string, operationId?: string, manualConfirmation = false) => {
    if (running.current || restarting) return;
    running.current = true;
    requestStarted.current = Date.now();
    setBusy(true);
    setProgress(null);
    setActivity(operationActivityLabel(path));
    setError('');
    setNetworkError(false);
    setLastRun({ path, operationId, manualConfirmation });
    try {
      const result = await callUpdate(path, operationId, manualConfirmation);
      setJournal(result.plan || result.journal || null);
      setConfirmed(false);
      if (path.endsWith('/incoming') && result.journal?.state === 'RESTART_REQUIRED') {
        restartId.current = result.journal.id || null;
        await callUpdate('/api/updates/restart', result.journal.id);
        setRestarting(true);
      }
    } catch (e: any) {
      await refresh();
      setNetworkError(isNetworkFailure(e));
      setError(e?.message || 'Операция обновления завершилась ошибкой');
    } finally {
      running.current = false;
      setBusy(false);
      void refreshHistory();
      void refreshOverview();
    }
  };

  useEffect(() => {
    if (incomingRequest <= consumedRequest.current) return;
    consumedRequest.current = incomingRequest;
    if (!running.current && !restarting) void run('/api/updates/incoming');
  }, [incomingRequest]);

  const retry = async () => {
    if (!lastRun || running.current || restarting) return;
    await run(lastRun.path, lastRun.operationId, lastRun.manualConfirmation);
  };
  const canRetry = !!lastRun;

  const live = busy ? (progress?.id ? progress : null) : restarting ? (progress?.id ? progress : journal) : journal;
  const state = live?.state || 'IDLE';
  const restartStuck = state === 'RESTART_REQUIRED' && !!live?.error;
  const canCheck = loaded && (['IDLE', 'CHECKED', 'COMPLETED', 'FAILED'].includes(state) || restartStuck);
  const restart = async () => {
    if (running.current || restarting) return;
    restartId.current = journal?.id || null;
    setRestarting(true);
    setError('');
    try {
      await callUpdate('/api/updates/restart', journal?.id);
    } catch (e: any) {
      setError(e?.message || 'Не удалось запросить перезапуск');
      setRestarting(false);
    }
  };
  useEffect(() => {
    if (!restarting) return;
    let cancelled = false;
    const started = Date.now();
    let timer: number;
    const poll = async () => {
      try {
        const response = await fetch('/api/updates/state', { cache: 'no-store', signal: AbortSignal.timeout(4000) });
        const data = (await response.json()) as UpdateStateResponse;
        if (cancelled) return;
        if (response.ok && restartId.current && data.journal?.id === restartId.current && data.journal?.state === 'COMPLETED') {
          // автопроверка после рестарта: перезагружаем только если запущенная версия совпала с установленной
          const rv = (data.journal as { running_version?: string; installed_version?: string })?.running_version;
          const iv = (data.journal as { running_version?: string; installed_version?: string })?.installed_version;
          if (rv && iv && rv !== iv) {
            setRestarting(false);
            setError(`после перезапуска запущено v${rv}, а установлено v${iv} — обновление не завершилось, проверьте watchdog`);
            return;
          }
          window.location.reload();
          return;
        }
      } catch { /* server restarting */ }
      if (cancelled) return;
      if (Date.now() - started > 90000) {
        setRestarting(false);
        setError('Перезапуск не подтверждён. Проверьте окно watchdog и обновите страницу.');
        return;
      }
      timer = window.setTimeout(poll, 1000);
    };
    timer = window.setTimeout(poll, 1000);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [restarting]);
  const latestReport = journal?.state === 'COMPLETED' ? journal : history.find(item => item.state === 'COMPLETED') || null;
  const blockers = (journal?.blockers || []).filter((x: string) => x !== NO_INCOMING_BLOCKER);
  const upToDate = state === 'CHECKED' && journal?.ahead === 0 && journal?.behind === 0 && !blockers.length;
  const localOnly = state === 'CHECKED' && journal?.behind === 0 && ((journal?.ahead ?? 0) > 0 || (journal?.local_files?.length ?? 0) > 0);
  const canApply = state === 'CHECKED' && (journal?.behind ?? 0) > 0 && !(journal?.blockers || []).length;
  const environmentRepair = state === 'UPDATE_NEEDS_REPAIR' && journal?.local_changes_restored === true;
  const canPrepare = state === 'CODE_UPDATED' || environmentRepair;
  const canRecover = !environmentRepair && (['APPLYING', 'RECOVERY_REQUIRED', 'UPDATE_NEEDS_REPAIR', 'RESTORING', 'PREPARING'].includes(state) || restartStuck);
  const recover = async () => {
    if (!journal?.id) return;
    await run('/api/updates/recover', journal.id);
  };
  // R-170/UPD-08: CHECKED + behind=0 (входящих обновлений нет) — шаг 2/3 не active, а pending
  const nothingToApply = state === 'CHECKED' && (journal?.behind ?? 0) === 0;
  const steps = updateSteps(state, nothingToApply);

  const copyReport = useCallback(async (item: UpdateHistoryRecord) => {
    try {
      await navigator.clipboard.writeText(JSON.stringify(item, null, 2));
      setCopyStatus('Диагностический отчёт скопирован');
    } catch {
      setCopyStatus('Не удалось скопировать отчёт');
    }
  }, []);

  return {
    journal, versions, updateAvailable, diagnostics, patchesOverview, versionError, versionErrorDetail,
    busy, history, progress, activity, error, networkError, canRetry, retry, confirmed, setConfirmed, restarting, loaded, copyStatus,
    live, state, canCheck, upToDate, localOnly, canApply, environmentRepair, canPrepare, canRecover,
    recover,
    steps, latestReport, refresh, run, restart, copyReport,
  };
}
