import { useCallback, useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import type { LogEntry, PluginInfo,
  RepoBranches,
  RepoCommit,
  RepoDiff,
  RepoRemote,
  RepoLog,
  RepoStatus,
  RepoPatchStatus,
  RepoSyncResult,
  RepoSyncPreview,
  SimpleGitResult,
} from '../../types';
import { nowStr, withFixHint } from '../../utils/logHelpers';
import {
  execCapability,
  putRepoSettings,
  reposAdd,
  reposBranches,
  reposCheckout,
  reposCommit,
  reposDiscard,
  reposDiff,
  reposFetch,
  reposLastSync,
  reposPatchStatus,
  reposLog,
  reposPull,
  reposPush,
  reposRemote,
  reposStatus,
  reposSync,
  reposSyncPreview,
  reposRebaseState,
  reposRebaseContinue,
  reposRebaseAbort,
  REPOS_PLUGIN_ID,
} from '../../services/repos';
import NoticeBanner from '../ui/NoticeBanner';
import StatusChip from '../ui/StatusChip';
import { loadStickyNotice, storeNotice, PATH_STORAGE_KEY } from '../repos/notice';
import type { Notice } from '../repos/notice';
import { identityWarning, previewCompletenessLabel, pushVerified, syncStepLabel, syncStepTone } from '../repos/syncPresentation';

type Section = 'overview' | 'history' | 'branches' | 'changes';

interface RepositoriesTabProps {
  plugins: PluginInfo[];
  refresh: () => Promise<void>;
  setActiveTab: (t: 'plugins') => void;
  addLog: (entry: LogEntry) => void;
}


export default function RepositoriesTab({ plugins, refresh, setActiveTab, addLog }: RepositoriesTabProps) {
  const [section, setSection] = useState<Section>('overview');
  const [notice, setNoticeState] = useState<Notice>(() => loadStickyNotice());
  // Липкое уведомление: каждая установка <state> и снятие синхронно пишутся в
  // sessionStorage — ошибка не пропадает ни при перерисовке, ни при перезагрузке.
  const setNotice = useCallback((n: Notice) => {
    setNoticeState(n);
    storeNotice(n);
  }, []);
  // Ошибки не должны «мигать и исчезать»: любая ошибка вкладки (включая ошибки
  // синхронизации) остаётся в липкой плашке, дополучает путь исправления
  // (withFixHint) и пишется во вкладку «Логи» (addLog → POST /api/logs).
  const setNoticeLogged = useCallback((n: Notice) => {
    if (n && n.kind === 'err') {
      const msg = withFixHint(n.text);
      setNotice({ kind: 'err', text: msg });
      addLog({ time: nowStr(), level: 'error', message: msg, source: 'Репозитории' });
      return;
    }
    setNotice(n);
  }, [addLog, setNotice]);
  const [pathInput, setPathInput] = useState<string>(() => localStorage.getItem(PATH_STORAGE_KEY) || '');
  const [settingsOpen, setSettingsOpen] = useState(false);
  const repoPath = pathInput.trim().replace(/\/+$/, '');

  const rp = plugins.find(p => p.id === REPOS_PLUGIN_ID);
  const running = rp?.status === 'running';

  const [status, setStatus] = useState<RepoStatus | null>(null);

  const openRepo = useCallback(async (p: string, opts?: { silent?: boolean }) => {
    // silent: обновить только статус, НЕ трогая плашку — иначе перезагрузка статуса
    // после синхронизации мгновенно затирала только что показанную ошибку.
    const silent = opts?.silent === true;
    const clean = p.trim().replace(/\/+$/, '');
    if (!clean) { if (!silent) setNoticeLogged({ kind: 'err', text: 'укажите путь к репозиторию' }); return; }
    const r = await reposStatus(clean);
    if (r.status === 'done' && r.result.ok) {
      localStorage.setItem(PATH_STORAGE_KEY, clean);
      setStatus(r.result);
      if (!silent) setNoticeLogged({ kind: 'ok', text: `репозиторий открыт: ${clean} (ветка ${r.result.branch || '—'})` });
    } else {
      setStatus(null);
      // Честная ошибка: если git вернул сбой (result.ok=false), показываем его stderr,
      // а не заготовленный текст про неожиданный ответ gateway.
      let err: string;
      if (r.status === 'error') {
        err = r.error;
      } else if (r.status === 'confirmation_required') {
        err = 'статус запросил подтверждение WRITE — проверьте разрешения плагина repos (READ должен быть auto)';
      } else if (r.status === 'done' && !r.result.ok && (r.result as { error?: string }).error) {
        err = `git status завершился с ошибкой: ${(r.result as { error?: string }).error}`;
      } else {
        err = 'не удалось открыть репозиторий — путь должен существовать и содержать каталог .git';
      }
      if (!silent) setNoticeLogged({ kind: 'err', text: err });
    }
  }, [setNoticeLogged]);

  useEffect(() => {
    if (running && repoPath) openRepo(repoPath);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [running]);

  // Тихая перезагрузка статуса после операций: плашку с результатом не затираем.
  const reload = useCallback(() => { void openRepo(repoPath, { silent: true }); }, [openRepo, repoPath]);

  if (!running) return <PluginGate rp={rp} setActiveTab={setActiveTab} />;

  return (
    <div className="space-y-4">
      <div className="flex justify-between items-center flex-wrap gap-2">
        <div>
          <h2 className="text-2xl font-bold">📁 Репозитории</h2>
          {/* Текущий репозиторий с путём — здесь, под заголовком; отдельная строка-плашка сверху убрана. */}
          {repoPath && (
            <p className="font-mono text-xs text-gray-500 mt-0.5 break-all">
              Текущий проект: <span className="text-gray-400">{repoPath}</span>{status ? <span className="text-gray-600"> · открыт</span> : null}
            </p>
          )}
        </div>
        <div className="flex items-center gap-2 flex-wrap" role="tablist" aria-label="Разделы репозитория">
          <SectionButton active={section === 'overview'} onClick={() => setSection('overview')}>Обзор</SectionButton>
          <SectionButton active={section === 'history'} onClick={() => setSection('history')}>История</SectionButton>
          <SectionButton active={section === 'branches'} onClick={() => setSection('branches')}>Ветки</SectionButton>
          <SectionButton
            active={section === 'changes'}
            alert={(status?.entries.length ?? 0) > 0}
            onClick={() => setSection('changes')}
          >
            Изменения{status && status.entries.length > 0 ? ` (${status.entries.length})` : ''}
          </SectionButton>
          <SectionButton active={false} onClick={() => setSettingsOpen(true)}>⚙ Настройки</SectionButton>
        </div>
      </div>

      {notice && (
        <NoticeBanner kind={notice.kind} onDismiss={() => { setNoticeState(null); storeNotice(null); }}>
          {notice.text}
        </NoticeBanner>
      )}


      {!status ? (
        <div className="rounded-xl border border-gray-800 bg-gray-900/50 p-6 text-sm text-gray-400">
          Откройте локальный репозиторий: укажите полный путь к папке с <span className="font-mono text-gray-300">.git</span> и нажмите «Открыть».
        </div>
      ) : section === 'overview' ? (
        <OverviewSection status={status} repoPath={repoPath} setNotice={setNoticeLogged} reload={reload} />
      ) : section === 'history' ? (
        <HistorySection repoPath={repoPath} />
      ) : section === 'branches' ? (
        <BranchesSection repoPath={repoPath} status={status} setNotice={setNoticeLogged} reload={reload} />
      ) : (
        <ChangesSection repoPath={repoPath} status={status} setNotice={setNoticeLogged} reload={reload} />
      )}

      {settingsOpen && (
        <SettingsModal
          pathInput={pathInput}
          setPathInput={setPathInput}
          onOpen={openRepo}
          onClose={() => setSettingsOpen(false)}
        />
      )}
    </div>
  );
}

// Модальное окно настроек: ввод пути + «Открыть» + «Запомнить по умолчанию».
// Открывается кнопкой «⚙ Настройки» в ряду секций (после «Изменения»).
function SettingsModal({
  pathInput, setPathInput, onOpen, onClose,
}: {
  pathInput: string;
  setPathInput: (v: string) => void;
  onOpen: (p: string) => Promise<void>;
  onClose: () => void;
}) {
  const saveDefault = async () => {
    const r = await putRepoSettings({ default_path: pathInput.trim() });
    if (r.ok) localStorage.setItem(PATH_STORAGE_KEY, pathInput.trim());
  };
  const openAndClose = async () => { await onOpen(pathInput.trim().replace(/\/+$/, '')); onClose(); };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4" onClick={onClose}>
      <div
        className="w-full max-w-xl rounded-xl border border-gray-700 bg-gray-900 shadow-2xl p-5 space-y-4"
        onClick={e => e.stopPropagation()}
      >
        <div className="flex justify-between items-center">
          <h3 className="text-lg font-bold text-white">⚙ Настройки репозитория</h3>
          <button onClick={onClose} className="px-2 py-1 rounded-lg text-sm border border-gray-700 text-gray-400 hover:border-gray-500">✕</button>
        </div>
        <div className="space-y-2">
          <label className="block text-xs text-gray-400">
            Путь к локальному репозиторию — полный путь к папке, содержащей <span className="font-mono text-gray-300">.git</span>
          </label>
          <input
            autoFocus
            value={pathInput}
            onChange={e => setPathInput(e.target.value)}
            onKeyDown={e => { if (e.key === 'Enter') void openAndClose(); }}
            placeholder="C:\\projects\\drmAIcu"
            className="w-full bg-gray-800/60 border border-gray-700 rounded-lg px-3 py-2 text-sm font-mono text-gray-200 outline-none focus:border-cyan-500/60"
          />
          <p className="text-xs text-gray-500">
            Если git отвечает «не является репозиторием» или «dubious ownership» — проверьте наличие папки .git
            и права: <span className="font-mono text-gray-400">git config --global --add safe.directory &lt;путь&gt;</span>
          </p>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          <button
            onClick={() => void openAndClose()}
            className="px-4 py-2 rounded-lg text-sm font-semibold bg-cyan-500/15 border border-cyan-400/70 text-cyan-300 hover:bg-cyan-500/25"
          >
            Открыть
          </button>
          <button
            onClick={saveDefault}
            className="px-3 py-2 rounded-lg text-xs border border-gray-700 text-gray-300 hover:border-gray-500"
          >
            Запомнить по умолчанию
          </button>
          <button
            onClick={onClose}
            className="px-3 py-2 rounded-lg text-xs border border-gray-700 text-gray-400 hover:border-gray-500"
          >
            Закрыть
          </button>
        </div>
      </div>
    </div>
  );
}

// ==== Обзор: Sync (замена sync.bat) — единая точка получения и отправки коммитов ====

function OverviewSection({
  status, repoPath, setNotice, reload,
}: {
  status: RepoStatus;
  repoPath: string;
  setNotice: (n: Notice) => void;
  reload: () => void;
}) {
  const [commitMsg, setCommitMsg] = useState('');
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<{ label: string; cid: string; run: (token: string) => void } | null>(null);
  const [syncResult, setSyncResult] = useState<RepoSyncResult | null>(null);
  const [lastSyncAt, setLastSyncAt] = useState<string | null>(null);
  const [patchStatus, setPatchStatus] = useState<RepoPatchStatus | null>(null);
  const [syncPreview, setSyncPreview] = useState<RepoSyncPreview | null>(null);
  const [previewAcknowledged, setPreviewAcknowledged] = useState(false);
  const syncActionRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!syncPreview) return;
    const node = syncActionRef.current;
    if (!node) return;
    node.scrollIntoView({ behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'center' });
    node.focus({ preventScroll: true });
  }, [syncPreview]);
  const [rebaseState, setRebaseState] = useState<{ ok: boolean; active: boolean; conflicts: string[] } | null>(null);
  // GIT-UX-01 (R-008): read-only identity-предупреждение (detached HEAD / нет upstream — fail closed из R-007).
  const identityWarn = identityWarning(status);
  const previewWarn = syncPreview ? identityWarning(syncPreview) : null;

  // Диагностика незавершённого rebase (после конфликта при pull --rebase): READ-запрос
  // при открытии вкладки Обзор и после каждой операции — баннер предлагает rebase --continue/--abort.
  const refreshRebaseState = useCallback(async () => {
    const state = await reposRebaseState(repoPath);
    if (state.status === 'done' && state.result.ok) setRebaseState(state.result);
    else setRebaseState(null);
  }, [repoPath]);

  useEffect(() => { void refreshRebaseState(); }, [refreshRebaseState]);

  // Последний результат Sync загружается с бэкенда (state плагина repos) —
  // панель переживает периодические обновления страницы и перезапуск панели.
  const refreshLastSync = useCallback(async () => {
    const r = await reposLastSync(repoPath);
    if (r.status === 'done' && r.result?.found && r.result.result) {
      setSyncResult(r.result.result);
      setLastSyncAt(r.result.finished_at || null);
    } else {
      setLastSyncAt(null);
    }
  }, [repoPath]);

  useEffect(() => { void refreshLastSync(); }, [refreshLastSync]);

  // Этап 5: PATCHMASTER-мост — патчи применены движком, но ещё не закоммичены?
  // Баннер подсказывает путь исправления (Sync). Плагин только читает журнал.
  const refreshPatchStatus = useCallback(async () => {
    const r = await reposPatchStatus(repoPath);
    setPatchStatus(r.status === 'done' && r.result?.ok ? r.result : null);
  }, [repoPath]);

  useEffect(() => { void refreshPatchStatus(); }, [refreshPatchStatus]);

  const prepareSync = async () => {
    setBusy(true);
    setSyncPreview(null);
    setPreviewAcknowledged(false);
    setPending(null);
    const r = await reposSyncPreview(repoPath);
    setBusy(false);
    if (r.status === 'done' && r.result.ok) {
      setSyncPreview(r.result);
      setPreviewAcknowledged(r.result.complete);
      setSyncResult(null);
      return;
    }
    setNotice({
      kind: 'err',
      text: r.status === 'error' ? r.error : (r.status === 'done' ? (r.result.error || 'не удалось построить diff') : 'не удалось построить preview Sync'),
    });
  };

  const executeSync = async (snapshot: string, message: string, token?: string) => {
    setBusy(true);
    const r = await reposSync(repoPath, message, snapshot, token);
    setBusy(false);
    if (r.status === 'confirmation_required' && r.confirmation) {
      const files = syncPreview?.snapshot_files ?? [];
      setPending({
        label: 'Sync ' + repoPath + ': ' + (syncPreview?.branch || status.branch) + ' → ' +
          (syncPreview?.upstream || status.upstream || ('origin/' + status.branch)) +
          '; ' + files.length + ' файл(ов). Commit: ' + (message || 'без нового коммита') + '. Diff просмотрен; add -A → commit → pull --rebase → push',
        cid: r.confirmation.id,
        run: t => { void executeSync(snapshot, message, t); },
      });
      return;
    }
    if (r.status === 'done') {
      setSyncResult(r.result);
      setLastSyncAt(new Date().toISOString());
      void refreshPatchStatus();
      setSyncPreview(null);
      setPreviewAcknowledged(false);
      if (r.result.ok) {
        const pulledN = r.result.pulled_count ?? 0;
        setNotice({ kind: 'ok', text: '✅ актуально: локально = GitHub (ветка ' + (r.result.steps.find(x => x.branch)?.branch || '') + ')' +
          (r.result.committed ? '; отправлен commit ' + (r.result.commit_sha || '') : '; локальных изменений не было') +
          (pulledN > 0 ? '; получено с remote: ' + pulledN + ' коммит(ов)' : '; новых коммитов с remote не пришло') +
          '; HEAD: ' + r.result.head });
      } else {
        setNotice({ kind: 'err', text: r.result.error || 'синхронизация не завершена' });
      }
      reload();
    } else if (r.status === 'error') {
      setNotice({ kind: 'err', text: r.error });
    } else {
      setNotice({ kind: 'err', text: 'синхронизация: сервер вернул неожиданный статус' });
    }
  };

  const requestSyncConfirmation = () => {
    if (!syncPreview) return;
    if (syncPreview.changed && !commitMsg.trim()) {
      setNotice({ kind: 'err', text: 'есть изменения — перед Sync укажите сообщение коммита' });
      return;
    }
    if (!syncPreview.complete && !previewAcknowledged) return;
    void executeSync(syncPreview.snapshot, commitMsg);
  };

  const runWrite = async (label: string, call: (token?: string) => ReturnType<typeof reposFetch>, token?: string) => {
    setBusy(true);
    const r = await call(token);
    setBusy(false);
    if (r.status === 'confirmation_required' && r.confirmation) {
      setPending({
        label: label + ' ' + repoPath + ' (WRITE — подтвердите)',
        cid: r.confirmation.id,
        run: t => { void runWrite(label, call, t); },
      });
      return;
    }
    if (r.status === 'done') {
      const res = r.result as SimpleGitResult;
      if (res.ok) setNotice({ kind: 'ok', text: label + ': OK' + (res.output ? ' — ' + res.output.split('\n')[0] : '') });
      else setNotice({ kind: 'err', text: res.error || (label + ': ошибка') });
      reload();
    } else if (r.status === 'error') {
      setNotice({ kind: 'err', text: r.error });
    } else {
      setNotice({ kind: 'err', text: label + ': сервер вернул неожиданный статус' });
    }
  };

  return (
    <div className="space-y-4">
      {pending && <ConfirmationBar pending={pending} busy={busy} clear={() => setPending(null)} />}

      {rebaseState?.active && (
        <div className="rounded-xl border border-amber-500/50 bg-amber-500/10 p-4 space-y-2">
          <h3 className="font-semibold text-amber-200">⚠️ Незавершённый rebase</h3>
          {rebaseState.conflicts.length > 0 ? (
            <div className="space-y-0.5">
              {rebaseState.conflicts.map(file => <div key={file} className="text-xs font-mono text-amber-100">{file}</div>)}
              <p className="text-xs text-gray-400">Разрешите конфликты в файлах, нажмите «git add -A», затем «rebase --continue».</p>
            </div>
          ) : <p className="text-xs text-gray-400">Конфликтующих файлов не обнаружено. Можно продолжить rebase или отменить его.</p>}
          <div className="flex items-center gap-2 flex-wrap">
            <OpBtn busy={busy} label="rebase --continue" disabled={rebaseState.conflicts.length > 0}
              onClick={() => { void runWrite('rebase --continue', t => reposRebaseContinue(repoPath, t)); void refreshRebaseState(); }} />
            <OpBtn busy={busy} label="rebase --abort"
              onClick={() => { void runWrite('rebase --abort', t => reposRebaseAbort(repoPath, t)); void refreshRebaseState(); }} />
          </div>
        </div>
      )}

      {patchStatus?.in_progress && (
        <div className="rounded-xl border border-red-500/60 bg-red-500/10 p-4 space-y-1">
          <h3 className="font-semibold text-red-200">🛑 PATCHMASTER: незавершённая транзакция патча {patchStatus.in_progress.patch_id || '—'}</h3>
          <div className="space-y-0.5">
            {patchStatus.in_progress.files.map(f => <div key={f} className="text-xs font-mono text-red-100">{f}</div>)}
          </div>
          <p className="text-xs text-gray-400">Путь исправления: перезапустите панель — ядро выполнит recover_journal() и восстановит безопасное состояние файлов. Не редактируйте перечисленные файлы до восстановления.</p>
        </div>
      )}
      {patchStatus?.engine_blocked && !patchStatus.in_progress && (
        <div className="rounded-xl border border-red-500/60 bg-red-500/10 p-4 space-y-1">
          <h3 className="font-semibold text-red-200">🛑 PATCHMASTER заблокирован: повреждён patch_manifest.json</h3>
          <p className="text-xs text-gray-400">Применение любых патчей запрещено движком (B52 FIX). Путь исправления: восстановите patch_manifest.json из копии patch_manifest.json.corrupt (создаётся автоматически) или из резервной копии, затем перезапустите панель.</p>
        </div>
      )}
      {patchStatus && patchStatus.unsynced_files.length > 0 && (
        <div className="rounded-xl border border-amber-500/50 bg-amber-500/10 p-4 space-y-1">
          <h3 className="font-semibold text-amber-200">🩹 PATCHMASTER: патчи применены, но ещё не закоммичены ({patchStatus.unsynced_files.length})</h3>
          <div className="space-y-0.5">
            {patchStatus.unsynced_files.map(f => <div key={f} className="text-xs font-mono text-amber-100">{f}</div>)}
          </div>
          <p className="text-xs text-gray-400">Путь исправления: Предпросмотр Sync → сообщение коммита → Синхронизировать (add -A → commit → pull --rebase → push).{patchStatus.applied.length > 0 ? ' Последний патч: ' + patchStatus.applied[patchStatus.applied.length - 1].patch_id + '.' : ''}</p>
        </div>
      )}

      <div className="rounded-xl border border-gray-800 bg-gray-900/50 p-4 space-y-3">
        <h3 className="font-bold text-white">🔄 Синхронизация (замена sync.bat)</h3>
        {identityWarn && (
          <p role="alert" className="rounded-lg border border-amber-500/50 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">⚠️ {identityWarn.text}</p>
        )}
        <div className="flex items-center gap-2">
          <input
            value={commitMsg}
            onChange={e => setCommitMsg(e.target.value)}
            disabled={busy || !!pending}
            placeholder="Сообщение коммита (если есть изменения — обязательно)"
            className="flex-1 bg-gray-800/60 border border-gray-700 rounded-lg px-3 py-2 text-sm text-gray-200 outline-none focus:border-cyan-500/60 disabled:opacity-50"
          />
          <button
            disabled={busy || !!pending || !!identityWarn}
            title={identityWarn ? identityWarn.text : undefined}
            onClick={prepareSync}
            className="px-4 py-2 rounded-lg text-sm font-semibold bg-emerald-500/15 border border-emerald-400/70 text-emerald-300 hover:bg-emerald-500/25 disabled:opacity-40"
          >
            {syncPreview ? 'Обновить preview' : 'Предпросмотр Sync'}
          </button>
        </div>
        <p className="text-xs text-gray-500">
          Сначала показывается diff всех staged, unstaged и новых файлов. Никакие файлы не индексируются и не коммитятся до нажатия кнопки «Синхронизировать» — по решению заказчика Sync выполняется одной кнопкой, без подтверждения WRITE.
        </p>

        {syncPreview && (
          <div className="rounded-lg border border-gray-700 bg-gray-950/70 p-3 space-y-3">
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <div className="text-xs text-gray-300">
                <span className="font-mono text-cyan-300">{syncPreview.branch || '—'}</span>
                {syncPreview.upstream ? <span className="text-gray-500"> → {syncPreview.upstream}</span> : null}
                <span className="text-gray-500"> · {syncPreview.snapshot_files.length} файл(ов)</span>
                {!!syncPreview.ahead && <span className="text-amber-300"> · ↑{syncPreview.ahead} на отправку</span>}
                {!!syncPreview.behind && <span className="text-cyan-300"> · ↓{syncPreview.behind} с remote</span>}
              </div>
              <StatusChip tone={previewCompletenessLabel(syncPreview.complete).tone} label={previewCompletenessLabel(syncPreview.complete).text}>
                {previewCompletenessLabel(syncPreview.complete).text}
              </StatusChip>
            </div>
            {previewWarn && <p role="alert" className="text-xs text-amber-300">⚠️ {previewWarn.text}</p>}

            {syncPreview.snapshot_files.length > 0 ? (
              <div className="space-y-1">
                <p className="text-xs text-gray-400 font-semibold">Файлы, которые попадут в Sync</p>
                {syncPreview.snapshot_files.map(file => (
                  <div key={file} className="font-mono text-xs text-gray-300 break-all">{file}</div>
                ))}
              </div>
            ) : syncPreview.incoming && syncPreview.incoming.length > 0 ? (
              <p className="text-xs text-gray-400">
                Локальных изменённых файлов нет, но Sync выполнит pull --rebase → push и получит с remote {syncPreview.behind ?? syncPreview.incoming.length} коммит(ов) — см. список ниже.
              </p>
            ) : (
              <p className="text-xs text-gray-400">Изменённых файлов нет. Sync выполнит только pull --rebase → push.</p>
            )}

            {syncPreview.fetch_ok === false && (
              <p className="text-xs text-amber-300">
                git fetch не удался ({syncPreview.fetch_error || 'причина неизвестна'}) — счётчики ↑/↓ могут быть неточными. Путь исправления: проверьте сеть и доступ к remote, затем обновите preview.
              </p>
            )}
            {syncPreview.incoming && syncPreview.incoming.length > 0 && (
              <div className="space-y-1">
                <p className="text-xs text-cyan-300 font-semibold">
                  Придёт с remote ({syncPreview.behind ?? syncPreview.incoming.length})
                  {syncPreview.incoming.length >= 20 ? ' — первые 20:' : ':'}
                </p>
                {syncPreview.incoming.map(c => (
                  <div key={c.sha} className="font-mono text-xs text-gray-300 break-all">
                    <span className="text-gray-500">{c.sha}</span> {c.subject}
                  </div>
                ))}
              </div>
            )}

            {syncPreview.stat && <p className="text-xs text-gray-500 whitespace-pre-wrap">{syncPreview.stat}</p>}
            {syncPreview.truncated && <p className="text-xs text-amber-300">Diff обрезан по лимиту 1 000 000 символов. Продолжайте, только если понимаете, что попадёт в Sync (отметьте чекбокс ниже).</p>}
            <div>
              <p className="text-xs text-gray-400 font-semibold mb-2">Полный diff (staged + unstaged + untracked)</p>
              {syncPreview.diff ? (
                <pre className="max-h-[32rem] overflow-auto rounded-lg border border-gray-800 bg-black/40 p-3 text-xs text-gray-200 whitespace-pre-wrap break-words">{syncPreview.diff}</pre>
              ) : (
                <p className="text-xs text-gray-500">Diff пуст.</p>
              )}
            </div>

            {syncPreview.omitted_files.length > 0 && (
              <div className="rounded-lg border border-amber-500/30 bg-amber-500/5 p-3 space-y-1">
                <p className="text-xs font-semibold text-amber-300">Некоторые файлы нельзя показать полностью</p>
                {syncPreview.omitted_files.map(item => (
                  <p key={item.path} className="text-xs text-amber-200/80 break-all">
                    <span className="font-mono">{item.path}</span> — {item.reason}
                  </p>
                ))}
              </div>
            )}

            {!syncPreview.complete && (
              <label className="flex items-start gap-2 text-xs text-amber-200">
                <input
                  type="checkbox"
                  checked={previewAcknowledged}
                  onChange={e => setPreviewAcknowledged(e.target.checked)}
                  className="mt-0.5"
                />
                Я понимаю, что часть preview ограничена или не отображается, и всё равно хочу продолжить
              </label>
            )}

            <div ref={syncActionRef} tabIndex={-1} aria-label="Действие после предпросмотра" className="flex items-center gap-2 flex-wrap rounded-lg border border-cyan-500/60 p-3 focus:ring-2 focus:ring-cyan-400">
              <p className="w-full text-sm text-cyan-200">Предпросмотр готов. Проверьте diff выше и выполните Sync.</p>
              {syncPreview.changed && <input aria-label="Сообщение коммита" placeholder="Сообщение коммита" value={commitMsg} onChange={e => setCommitMsg(e.target.value)} disabled={busy || !!pending} className="w-full rounded border border-gray-600 bg-gray-900 p-2 text-sm" />}
              {/* Изменений нет → нет и коммита; Sync выполнит только pull --rebase → push.
                  Обе кнопки выполняют Sync сразу, без подтверждения WRITE (решение
                  заказчика 26.11.2026): preview diff остаётся этапом осознанности. */}
              {syncPreview.snapshot_files.length === 0 ? (
                <button
                  disabled={busy || !!pending || (!syncPreview.complete && !previewAcknowledged)}
                  onClick={requestSyncConfirmation}
                  className="px-4 py-2 rounded-lg text-sm font-semibold bg-gray-800 border border-gray-600 text-gray-200 hover:border-gray-400 disabled:opacity-40"
                >
                  Продолжить без коммита (pull --rebase → push, без подтверждения)
                </button>
              ) : (
                <button
                  disabled={busy || !!pending || (!syncPreview.complete && !previewAcknowledged)}
                  onClick={requestSyncConfirmation}
                  className="px-4 py-2 rounded-lg text-sm font-semibold bg-amber-500/15 border-2 border-amber-400 text-amber-200 hover:bg-amber-500/25 enabled:ring-2 enabled:ring-amber-400/50 motion-safe:enabled:animate-pulse disabled:opacity-40"
                >
                  Синхронизировать (add -A → commit → pull --rebase → push, без подтверждения)
                </button>
              )}
              <button
                disabled={busy || !!pending}
                onClick={() => { setSyncPreview(null); setPreviewAcknowledged(false); }}
                className="px-3 py-2 rounded-lg text-sm border border-gray-700 text-gray-400 hover:border-gray-500 disabled:opacity-40"
              >
                Закрыть preview
              </button>
            </div>
          </div>
        )}

        {/* Результат Sync показывается ВСЕГДА после попытки — и при успехе, и при ошибке.
            Заголовок честно называет итог, шаги показывают, что именно произошло. */}
        {syncResult && (
          <div aria-live="polite" className="rounded-lg bg-gray-800/60 border border-gray-700 p-3 text-xs font-mono space-y-1">
            {syncResult.ok ? (
              <div className="rounded-lg bg-emerald-500/10 border border-emerald-500/50 p-3 font-sans space-y-1.5">
                <div className="text-base font-bold text-emerald-300">
                  ✅ Актуально: локальная копия = GitHub
                </div>
                {pushVerified(syncResult) && <div><StatusChip tone="ok" label="push подтверждён (upstream = HEAD)">push подтверждён (upstream = HEAD)</StatusChip></div>}
                <div className="text-emerald-200/90">
                  ветка <span className="font-mono text-cyan-300">{syncResult.steps.find(x => x.branch)?.branch || '?'}</span> · HEAD <span className="font-mono text-cyan-300">{syncResult.head}</span> — всё, что сейчас есть в GitHub, уже у тебя
                  {syncResult.upstream ? <> → upstream <span className="font-mono text-cyan-300">{syncResult.upstream}</span></> : null}
                  {syncResult.steps.some(s => s.step === 'push_verified' && s.ok) ? ' · push подтверждён (upstream = HEAD)' : ''}
                </div>
                <div className="text-gray-300">
                  {syncResult.committed
                    ? <>↑ Отправлено: commit <span className="font-mono text-cyan-300">{syncResult.commit_sha}</span> (add -A → commit → pull --rebase → push)</>
                    : '· локальных изменений не было — новый commit не требовался'}
                </div>
                <div className={syncResult.pulled_count ? 'text-amber-200' : 'text-gray-500'}>
                  {syncResult.pulled_count
                    ? <>↓ Получено с remote: {syncResult.pulled_count} коммит(ов):</>
                    : '· новых коммитов с remote не пришло'}
                </div>
                {!!syncResult.pulled_count && (
                  <ul className="ml-4 list-disc space-y-0.5 text-gray-300">
                    {(syncResult.pulled || []).map(c => (
                      <li key={c.sha}><span className="font-mono text-cyan-300">{c.sha}</span> {c.subject}</li>
                    ))}
                  </ul>
                )}

                {!(syncResult.refresh_hints || []).length ? null : (
                  <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-2.5 space-y-1">
                    <p className="text-xs font-semibold text-amber-300">Требуется после обновления (это делал sync.bat автоматически, плагин команды не запускает):</p>
                    {(syncResult.refresh_hints || []).map((h, i) => (
                      <p key={i} className="text-xs text-amber-200/90">{h}</p>
                    ))}
                  </div>
                )}
              </div>
            ) : (
              <div className="font-sans text-sm font-semibold text-red-300">
                ❌ Синхронизация не завершена — см. упавший шаг ниже
              </div>
            )}
            {lastSyncAt && (
              <div className="text-gray-500 font-sans">
                последняя попытка: {lastSyncAt.slice(0, 10)} · {timeUtc3(lastSyncAt)} (UTC+3)
              </div>
            )}
            {syncResult.steps.map((s, i) => (
              <div key={i}>
                <span aria-hidden="true" className={syncStepTone(s) === 'err' ? 'text-red-400' : syncStepTone(s) === 'ok' ? 'text-emerald-400' : 'text-gray-500'}>{s.ok === false ? '✗' : '✓'}</span>{' '}
                <span className="text-gray-300">{syncStepLabel(s.step)}</span>
                {s.branch ? <> · <span className="text-cyan-300">{s.branch}</span></> : null}
                {s.sha ? <> · <span className="text-cyan-300">{s.sha}</span></> : null}
                {s.note ? <> · <span className="text-gray-500">{s.note}</span></> : null}
                {s.last_merged !== undefined && s.last_merged !== null ? <> · <span className="text-gray-400">{s.last_merged}</span></> : null}
                {s.error ? <> · <span className="text-red-400">{s.error}</span></> : null}
              </div>
            ))}
            {syncResult.head && <div className="text-gray-400">HEAD: {syncResult.head}</div>}
            {!syncResult.ok && (
              <div className="rounded-lg border border-red-500/40 bg-red-500/10 p-3 text-sm font-sans text-red-300 whitespace-pre-wrap">
                {syncResult.error || 'синхронизация прервана — смотрите ошибку упавшего шага выше'}
                {syncResult.snapshot_changed ? '\nРабочие файлы изменились после preview — обновите статус и подтвердите Sync заново.' : ''}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

// Время коммита в HH:MM UTC+3: git отдаёт ISO-дату со смещением (%aI), честно
// конвертируем её в фиксированную зону Europe/Moscow (= UTC+3, без перевода часов).
function timeUtc3(dateIso: string): string {
  const d = new Date(dateIso);
  if (isNaN(d.getTime())) return '--:--';
  return new Intl.DateTimeFormat('ru-RU', {
    timeZone: 'Europe/Moscow', hour: '2-digit', minute: '2-digit', hour12: false,
  }).format(d);
}

function HistorySection({ repoPath }: { repoPath: string }) {
  const [log, setLog] = useState<RepoLog | null>(null);
  const [err, setErr] = useState('');
  // Современная замена нативного title-tooltip: клик по строке открывает модальное окно
  // с полными деталями коммита (sha, дата/время, тема, тело, мердж-происхождение).
  const [selected, setSelected] = useState<{ c: RepoCommit; merge?: RepoCommit } | null>(null);

  useEffect(() => {
    let alive = true;
    (async () => {
      const r = await reposLog(repoPath, 50);
      if (!alive) return;
      if (r.status === 'done' && r.result.ok) setLog(r.result);
      else setErr(r.status === 'error' ? r.error : 'git log failed');
    })();
    return () => { alive = false; };
  }, [repoPath]);

  // Мерж-коммиты не рисуем отдельными строками: их текст входит в подсказку ближайшего ниже обычного коммита
  // (этот коммит вошёл в ветку через этот мерж). Подсказка показывает полный текст коммита (subject + body).
  const isMerge = (c: RepoCommit) => c.subject.startsWith('Merge ');
  const rows: Array<{ c: RepoCommit; merge?: RepoCommit }> = [];
  if (log) {
    let lastMerge: RepoCommit | undefined;
    for (const c of log.commits) {
      if (isMerge(c)) { lastMerge = c; continue; }
      rows.push({ c, merge: lastMerge });
    }
  }

  if (err) return <div className="rounded-xl border border-red-500/40 bg-red-500/10 p-4 text-sm text-red-300">{err}</div>;
  if (!log) return <div className="text-sm text-gray-500">загрузка истории…</div>;
  return (
    <div className="rounded-xl border border-gray-800 bg-gray-900/50 p-4 space-y-1.5">
      {rows.map(({ c, merge }) => (
        <button
          key={c.sha}
          type="button"
          onClick={() => setSelected({ c, merge })}
          className="w-full flex items-center gap-3 text-sm text-left rounded-lg px-2 py-1 -mx-2 hover:bg-gray-800/60 transition-colors"
        >
          <span className="font-mono text-cyan-300 text-xs">{c.sha}</span>
          <span className="text-gray-300 flex-1 truncate">{c.subject}</span>
          <span className="text-gray-500 text-xs shrink-0">{c.date.slice(0, 10)} · {timeUtc3(c.date)}</span>
        </button>
      ))}
      {log.commits.length === 0 && <p className="text-sm text-gray-500">коммитов нет (репозиторий пуст)</p>}
      {log.commits.length > 0 && rows.length === 0 && <p className="text-sm text-gray-500">обычных коммитов нет — только мержи</p>}
      {selected && <CommitModal commit={selected.c} merge={selected.merge} onClose={() => setSelected(null)} />}
    </div>
  );
}

// Модальное окно деталей коммита: полная тема, тело сообщения, sha, дата и время
// (UTC+3), мердж-происхождение («вошёл через мердж»). Заменяет нативный title-tooltip:
// закрытие — крестик, клик по фону или Escape.
function CommitModal({ commit, merge, onClose }: { commit: RepoCommit; merge?: RepoCommit; onClose: () => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4" onClick={onClose}>
      <div
        className="w-full max-w-2xl rounded-xl border border-gray-700 bg-gray-900 shadow-2xl p-5 space-y-3"
        onClick={e => e.stopPropagation()}
      >
        <div className="flex justify-between items-start gap-3">
          <h3 className="text-base font-bold text-white break-words">{commit.subject}</h3>
          <button onClick={onClose} className="px-2 py-1 rounded-lg text-sm border border-gray-700 text-gray-400 hover:border-gray-500 shrink-0">✕</button>
        </div>
        <div className="flex items-center gap-2 flex-wrap text-xs">
          <span className="font-mono text-cyan-300">{commit.sha}</span>
          <span className="text-gray-500">·</span>
          <span className="text-gray-400">{commit.date.slice(0, 10)} · {timeUtc3(commit.date)} (UTC+3)</span>
        </div>
        {commit.body ? (
          <pre className="max-h-72 overflow-auto rounded-lg border border-gray-800 bg-gray-950 p-3 text-xs text-gray-300 whitespace-pre-wrap break-words font-mono">{commit.body}</pre>
        ) : (
          <p className="text-xs text-gray-500">Тело сообщения коммита пусто — есть только заголовок.</p>
        )}
        {merge && (
          <div className="rounded-lg border border-cyan-500/30 bg-cyan-500/5 p-3 space-y-1">
            <p className="text-xs font-semibold text-cyan-300">Этот коммит вошёл в ветку через мердж</p>
            <p className="text-xs text-gray-300 font-mono break-words">{merge.sha} · {merge.date.slice(0, 10)} · {timeUtc3(merge.date)} (UTC+3)</p>
            <p className="text-xs text-gray-400 break-words">{merge.subject}</p>
          </div>
        )}
      </div>
    </div>
  );
}

// ==== карточка текущего проекта: с каким репозиторием сейчас работаем ====

function RepoInfoCard({ repoPath, status }: { repoPath: string; status: RepoStatus | null }) {
  const [remote, setRemote] = useState<RepoRemote | null>(null);
  useEffect(() => {
    let alive = true;
    (async () => {
      const r = await reposRemote(repoPath);
      if (alive && r.status === 'done' && r.result.ok) setRemote(r.result);
    })();
    return () => { alive = false; };
  }, [repoPath]);

  const infoWarn = identityWarning(status);

  return (
    <div className="rounded-xl border border-cyan-500/30 bg-cyan-500/5 p-4 space-y-1.5 text-sm">
      <div className="flex items-center gap-2 flex-wrap">
        <span className="text-xs font-semibold uppercase tracking-wide text-cyan-300">Текущий проект</span>
        <span className="font-mono text-gray-200 break-all">{repoPath || '—'}</span>
        {status && <span className="px-2 py-0.5 rounded bg-gray-800 border border-gray-700 text-cyan-300 text-xs font-mono">{status.branch || '—'}</span>}
        {status && status.upstream && <span className="text-xs text-gray-400 font-mono">→ {status.upstream}</span>}
        {status && status.ahead > 0 && <span className="text-emerald-400 text-xs">↑{status.ahead} не запушено</span>}
        {status && status.behind > 0 && <span className="text-amber-400 text-xs">↓{status.behind} не получено</span>}
      </div>
      {infoWarn && <p role="alert" className="text-xs text-amber-300 break-words">⚠️ {infoWarn.text}</p>}
      {remote && remote.remotes.length > 0 ? (
        <div className="text-xs text-gray-400 space-y-0.5">
          {remote.remotes.map(rm => (
            <div key={rm.name} className="break-all"><span className="font-mono text-gray-300">{rm.name}:</span> <span className="font-mono">{rm.url}</span></div>
          ))}
        </div>
      ) : (
        <div className="text-xs text-amber-400">
          Удалённые репозитории не настроены («git remote -v» пуст) — push будет невозможен. Путь исправления: в консоли репозитория выполните <span className="font-mono">git remote add origin &lt;URL&gt;</span> и нажмите «Обновить».
        </div>
      )}
      <div className="text-xs text-gray-500">Все разделы — История, Ветки, Изменения — показывают файлы и коммиты именно этого репозитория.</div>
    </div>
  );
}

function BranchesSection({
  repoPath, status, setNotice, reload,
}: { repoPath: string; status: RepoStatus | null; setNotice: (n: Notice) => void; reload: () => void }) {
  const [branches, setBranches] = useState<RepoBranches | null>(null);
  const [newBranch, setNewBranch] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const r = await reposBranches(repoPath);
    if (r.status === 'done' && r.result.ok) setBranches(r.result);
    else setNotice({ kind: 'err', text: r.status === 'error' ? r.error : 'git branch failed' });
    void reload;
  }, [repoPath, setNotice, reload]);

  useEffect(() => { load(); }, [load]);

  const [pending, setPending] = useState<{ label: string; cid: string; run: (token: string) => void } | null>(null);

  const doCheckout = async (branch: string, create: boolean, token?: string) => {
    setBusy(true);
    const r = await reposCheckout(repoPath, branch, create, token);
    setBusy(false);
    if (r.status === 'confirmation_required' && r.confirmation) {
      setPending({
        label: `${create ? 'Создать и переключиться на' : 'Переключиться на'} ветку ${branch} в ${repoPath}`,
        cid: r.confirmation.id,
        run: t => { void doCheckout(branch, create, t); },
      });
      return;
    }
    if (r.status === 'done' && r.result.ok) {
      setNotice({ kind: 'ok', text: `ветка ${create ? 'создана и активирована' : 'активирована'}: ${branch}` });
    } else if (r.status === 'done') {
      setNotice({ kind: 'err', text: r.result.error || 'checkout не выполнен' });
    } else if (r.status === 'error') {
      setNotice({ kind: 'err', text: r.error });
    } else {
      setNotice({ kind: 'err', text: 'checkout не выполнен: неожиданный статус ответа' });
    }
    load();
    reload();
  };

  return (
    <div className="space-y-4">
      {pending && <ConfirmationBar pending={pending} busy={busy} clear={() => setPending(null)} />}
      <RepoInfoCard repoPath={repoPath} status={status} />
      <div className="rounded-xl border border-gray-800 bg-gray-900/50 p-4 space-y-3">
        <h3 className="font-bold text-white">🌿 Ветки</h3>
      <div className="flex items-center gap-2">
        <input
          value={newBranch}
          onChange={e => setNewBranch(e.target.value)}
          placeholder="имя новой ветки"
          className="flex-1 bg-gray-800/60 border border-gray-700 rounded-lg px-3 py-2 text-sm font-mono text-gray-200 outline-none focus:border-cyan-500/60"
        />
        <button
          disabled={busy || !newBranch.trim()}
          onClick={() => doCheckout(newBranch.trim(), true)}
          className="px-4 py-2 rounded-lg text-sm font-semibold bg-cyan-500/15 border border-cyan-400/70 text-cyan-300 hover:bg-cyan-500/25 disabled:opacity-40"
        >
          Создать
        </button>
      </div>
      {branches ? (
        <div className="space-y-1">
          {branches.branches.map(b => (
            <div key={b.name} className="flex items-center gap-3 text-sm">
              <span className={`font-mono text-xs ${b.remote ? 'text-gray-500' : 'text-gray-300'}`}>{b.remote ? 'remotes/' : ''}{b.name}</span>
              {b.name === branches.current && <span className="text-[10px] px-1.5 py-0.5 rounded bg-cyan-500/15 text-cyan-300 border border-cyan-400/40">текущая</span>}
              {!b.remote && b.name !== branches.current && (
                <button onClick={() => doCheckout(b.name, false)} className="text-xs px-2 py-0.5 rounded border border-gray-700 text-gray-400 hover:border-gray-500">
                  Переключиться
                </button>
              )}
              {!b.remote && <span className="font-mono text-[10px] text-gray-600">{b.sha}</span>}
            </div>
          ))}
        </div>
      ) : (
        <p className="text-sm text-gray-500">загрузка…</p>
      )}
      </div>
    </div>
  );
}

function ChangesSection({
  repoPath, status, setNotice, reload,
}: { repoPath: string; status: RepoStatus | null; setNotice: (n: Notice) => void; reload: () => void }) {
  const [stagedDiff, setStagedDiff] = useState<RepoDiff | null>(null);
  const [unstagedDiff, setUnstagedDiff] = useState<RepoDiff | null>(null);
  const [commitMsg, setCommitMsg] = useState('');
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<{ label: string; cid: string; run: (token: string) => void } | null>(null);

  const load = useCallback(async () => {
    const [st, un] = await Promise.all([reposDiff(repoPath, true), reposDiff(repoPath, false)]);
    if (st.status === 'done' && st.result.ok) setStagedDiff(st.result);
    if (un.status === 'done' && un.result.ok) setUnstagedDiff(un.result);
  }, [repoPath]);

  useEffect(() => { load(); }, [load]);

  // Обновить список файлов и диффы + общий статус (сомнений в том, откуда данные, не остётся).
  const refresh = useCallback(() => { load(); reload(); }, [load, reload]);

  const write = async (label: string, call: (token?: string) => ReturnType<typeof reposAdd>, token?: string) => {
    setBusy(true);
    const r = await call(token);
    setBusy(false);
    if (r.status === 'confirmation_required' && r.confirmation) {
      setPending({
        label: `${label} ${repoPath} (WRITE — подтвердите)`,
        cid: r.confirmation.id,
        run: t => { void write(label, call, t); },
      });
      return;
    }
    if (r.status === 'done') {
      const res = r.result as SimpleGitResult;
      if (res.ok) setNotice({ kind: 'ok', text: `${label}: OK${res.sha ? ' (' + res.sha + ')' : ''}` });
      else setNotice({ kind: 'err', text: res.error || `${label}: ошибка` });
    } else if (r.status === 'error') setNotice({ kind: 'err', text: r.error });
    else setNotice({ kind: 'err', text: `${label}: сервер вернул неожиданный статус` });
    load();
    reload();
  };

  return (
    <div className="space-y-4">
      {pending && <ConfirmationBar pending={pending} busy={busy} clear={() => setPending(null)} />}

      <RepoInfoCard repoPath={repoPath} status={status} />

      <div className="rounded-xl border border-gray-800 bg-gray-900/50 p-4 space-y-3">
        <h3 className="font-bold text-white">✏️ Коммит (по шагам)</h3>
        <div className="flex items-center gap-2">
          <input
            value={commitMsg}
            onChange={e => setCommitMsg(e.target.value)}
            placeholder="Сообщение коммита (пустое отклоняется)"
            className="flex-1 bg-gray-800/60 border border-gray-700 rounded-lg px-3 py-2 text-sm text-gray-200 outline-none focus:border-cyan-500/60"
          />
          <OpBtn busy={busy} label="git add -A" onClick={() => write('git add -A', t => reposAdd(repoPath, t))} />
          <OpBtn busy={busy} label="commit" onClick={() => write('commit', t => reposCommit(repoPath, commitMsg, t))} />
          <OpBtn busy={busy} label="push" onClick={() => write('push', t => reposPush(repoPath, t))} />
        </div>
      </div>

      <div className="rounded-xl border border-gray-800 bg-gray-900/50 p-4 space-y-2">
        <div className="flex items-center justify-between">
          <h3 className="font-bold text-white text-sm">Файлы с изменениями в этом репозитории ({status?.entries.length ?? 0})</h3>
          <div className="flex items-center gap-2">
            <button
              onClick={refresh}
              className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-gray-800 border border-gray-700 text-gray-200 hover:border-gray-500"
            >
              ↻ Обновить
            </button>
            <button
              data-testid="repos-discard-btn"
              disabled={busy || !status || status.entries.length === 0}
              onClick={() => write('Сброс незакоммиченных изменений', t => reposDiscard(repoPath, t))}
              title="git restore --staged . + git checkout -- . — отменить все незакоммиченные изменения (untracked не трогает)"
              className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-red-500/10 border border-red-400/50 text-red-300 hover:bg-red-500/20 disabled:opacity-40"
            >
              ✕ Сбросить изменения
            </button>
          </div>
        </div>
        {status && status.entries.length > 0 ? (
          <div className="space-y-1">
            {status.entries.map(e => (
              <div key={e.file} className="flex items-center gap-2 text-sm">
                <span
                  className={`font-mono text-[10px] px-1.5 py-0.5 rounded border ${
                    e.code.includes('D')
                      ? 'bg-red-500/10 border-red-400/40 text-red-300'
                      : e.code === '??'
                      ? 'bg-emerald-500/10 border-emerald-400/40 text-emerald-300'
                      : 'bg-amber-500/10 border-amber-400/40 text-amber-300'
                  }`}
                  title={e.code === '??' ? 'новый файл' : e.code.includes('D') ? 'удалён' : 'изменён'}
                >{e.code.trim() || '—'}</span>
                <span className="font-mono text-gray-300 flex-1 truncate" title={e.file}>{e.file}</span>
                {e.staged && <span className="text-[10px] px-1.5 py-0.5 rounded bg-cyan-500/10 border border-cyan-400/30 text-cyan-300">staged</span>}
                {e.unstaged && <span className="text-[10px] px-1.5 py-0.5 rounded bg-gray-800 border border-gray-700 text-gray-400">unstaged</span>}
              </div>
            ))}
          </div>
        ) : (
          <p className="text-xs text-gray-500">изменений нет — рабочее дерево чистое (если изменения есть в другой папке — откройте её в поле пути выше и нажмите «Открыть»)</p>
        )}
      </div>

      <DiffCard title="staged (--cached)" diff={stagedDiff} />
      <DiffCard title="unstaged" diff={unstagedDiff} />
    </div>
  );
}

function DiffCard({ title, diff }: { title: string; diff: RepoDiff | null }) {
  return (
    <div className="rounded-xl border border-gray-800 bg-gray-900/50 p-4 space-y-2">
      <h3 className="font-bold text-white text-sm">{title}</h3>
      {diff && diff.stat ? (
        <pre className="max-h-72 overflow-auto rounded-lg bg-gray-950 border border-gray-800 p-3 text-xs text-gray-300 whitespace-pre-wrap">{diff.stat}</pre>
      ) : (
        <p className="text-xs text-gray-500">пусто</p>
      )}
    </div>
  );
}

// ==== общий появляющийся бар подтверждения WRITE ====

function ConfirmationBar({
  pending, busy, clear,
}: {
  pending: { label: string; cid: string; run: (token: string) => void };
  busy: boolean;
  clear: () => void;
}) {
  return (
    <div role="alert" aria-live="assertive" className="rounded-xl border border-amber-500/50 bg-amber-500/10 p-4 space-y-3">
      <p className="text-sm text-amber-200 font-semibold">⚠️ Требуется подтверждение WRITE</p>
      <p className="text-sm text-amber-100">{pending.label}</p>
      <div className="flex items-center gap-2">
        <button
          disabled={busy}
          onClick={() => { const { run, cid } = pending; clear(); run(cid); }}
          className="px-4 py-2 rounded-lg text-sm font-semibold bg-emerald-500/15 border border-emerald-400/70 text-emerald-300 hover:bg-emerald-500/25 disabled:opacity-40"
        >
          Подтвердить
        </button>
        <button onClick={clear} className="px-4 py-2 rounded-lg text-sm border border-gray-700 text-gray-300 hover:border-gray-500">
          Отмена
        </button>
      </div>
    </div>
  );
}

function OpBtn({ busy, label, onClick, disabled }: { busy: boolean; label: string; onClick: () => void; disabled?: boolean }) {
  return (
    <button
      disabled={busy || disabled}
      onClick={onClick}
      className="px-3 py-2 rounded-lg text-sm font-semibold bg-gray-800 border border-gray-700 text-gray-200 hover:border-gray-500 disabled:opacity-40"
    >
      {label}
    </button>
  );
}

function SectionButton({ active, alert, onClick, children }: { active: boolean; alert?: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={`px-3 py-1.5 rounded-lg text-xs font-semibold border transition-all ${
        active
          ? 'bg-cyan-500/15 border-cyan-400/70 text-cyan-300'
          : alert
          ? 'bg-amber-500/15 border-amber-400/70 text-amber-300 hover:bg-amber-500/25'
          : 'bg-gray-800/50 border-gray-700/60 text-gray-300 hover:border-gray-600'
      }`}
    >
      {children}
    </button>
  );
}

function PluginGate({
  rp,
  setActiveTab,
}: {
  rp: PluginInfo | undefined;
  setActiveTab: (t: 'plugins') => void;
}) {
  return (
    <div className="rounded-xl border border-gray-800 bg-gray-900/50 p-6 space-y-3">
      <h3 className="font-bold text-white">Плагин «Репозитории» не активен</h3>
      {rp ? (
        <p className="text-sm text-gray-400">
          Статус плагина: <span className="font-mono">{rp.status}</span>
          {rp.last_error ? <> · ошибка: <span className="text-red-400 font-mono">{rp.last_error}</span></> : null}
        </p>
      ) : (
        <p className="text-sm text-gray-400">
          Плагин <span className="font-mono">repos</span> не установлен. Он доступен во встроенном каталоге плагинов.
        </p>
      )}
      <button
        type="button"
        onClick={() => setActiveTab('plugins')}
        className="px-4 py-2 rounded-lg text-sm font-semibold bg-cyan-500/15 border border-cyan-400/70 text-cyan-300 hover:bg-cyan-500/25"
      >
        🔌 Открыть «Плагины»
      </button>
    </div>
  );
}
