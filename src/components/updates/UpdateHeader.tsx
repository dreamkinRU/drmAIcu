import { useEffect, useState } from 'react';
import type {
  UpdateDiagnostics,
  UpdateJournal,
  UpdateProgress,
  UpdateVersions,
} from '../../types';
import StatusChip from '../ui/StatusChip';
import {
  activeStepLabel,
  formatDate,
  formatFingerprint,
  formatMsk,
  frontendFactsLabel,
  stepTimings,
  formatDurationSec,
  updateStateLabel,
} from '../tabs/updatePresentation';
import type { UpdateStepView } from '../tabs/updatePresentation';
import { t } from '../../i18n';
import { pushMain, mergePr } from '../../services/api';
import { canMergePr } from '../tabs/updatePresentation';

interface GroupRowProps {
  icon: string;
  title: string;
  accent: string;
  chip?: { text: string; tone: 'ok' | 'warn' | 'idle' };
  children: React.ReactNode;
}

function GroupRow({ icon, title, accent, chip, children }: GroupRowProps) {
  return (
    <div className="rounded-xl border border-gray-800 bg-gray-950/60 p-3">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <span aria-hidden="true" className="text-sm">{icon}</span>
          <span className={`text-xs font-bold uppercase tracking-wider ${accent}`}>{title}</span>
        </div>
        {chip && (
          <span className={`text-[10px] font-mono px-2 py-0.5 rounded-full border whitespace-nowrap ${
            chip.tone === 'warn' ? 'border-amber-500/50 text-amber-300 bg-amber-500/10'
            : chip.tone === 'ok' ? 'border-emerald-500/50 text-emerald-300 bg-emerald-500/10'
            : 'border-gray-700 text-gray-400 bg-gray-800'
          }`}>{chip.text}</span>
        )}
      </div>
      <div className="mt-2 space-y-1 text-xs">{children}</div>
    </div>
  );
}

function Kv({ k, v, warn }: { k: string; v: string; warn?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-3 font-mono">
      <span className="text-gray-500 shrink-0">{k}</span>
      <span className={`text-gray-200 text-right break-all ${warn ? 'text-amber-300' : ''}`}>{v}</span>
    </div>
  );
}

export default function UpdateHeader({
  versions,
  updateAvailable,
  appVersion,
  journal,
  versionError,
  diagnostics,
  busy,
  restarting,
  progress,
  activity,
  state,
  upToDate,
  localOnly,
  canRecover,
  canApply,
  steps,
  onOpenRepositories,
  onApplyIncoming,
  lastVersionCheckAt,
}: {
  versions: UpdateVersions | null;
  updateAvailable: boolean | null;
  appVersion: string | null;
  journal: UpdateJournal | null;
  versionError: boolean;
  diagnostics: UpdateDiagnostics | null;
  busy: boolean;
  restarting: boolean;
  progress: UpdateProgress | null;
  activity: string;
  state: string;
  upToDate: boolean;
  localOnly: boolean;
  canRecover: boolean;
  canApply: boolean;
  steps: UpdateStepView[];
  onOpenRepositories: () => void;
  onApplyIncoming: () => void;
  lastVersionCheckAt: number | null;
}) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);
  const showProgress = busy || ['APPLYING', 'RESTORING', 'PREPARING'].includes(state);
  const live = progress?.events?.length ? progress : journal;
  const timings = stepTimings(live, now);
  const dates = versions?.dates;
  const remoteLabel = versions?.cached_remote || '—';
  const installedLabel = versions?.installed || '—';


  const incoming = (journal?.incoming_commits || []).slice(0, 3);
  const unpushed = versions?.unpushed ?? null;
  const [pushBusy, setPushBusy] = useState(false);
  const [pushMsg, setPushMsg] = useState('');
  const onPushMain = async () => {
    if (pushBusy) return;
    setPushBusy(true);
    setPushMsg('');
    const res = await pushMain();
    setPushBusy(false);
    setPushMsg(res?.success ? (res.pushed ? `\u2713 ${t('shell.pushedOk')} (${res.count})` : t('shell.nothingToPush')) : `\u2717 ${res?.error || t('shell.pushFailed')}`);
  };

  const prs = versions?.open_prs ?? [];
  const greenPrsCount = prs.filter(p => p.checks === 'green').length;
  const mergedPrs = versions?.merged_prs ?? [];
  const [mergeBusy, setMergeBusy] = useState<number | null>(null);
  const [mergeMsg, setMergeMsg] = useState<Record<number, string>>({});
  const onMergePr = async (number: number) => {
    if (mergeBusy !== null) return;
    setMergeBusy(number);
    setMergeMsg(m => ({ ...m, [number]: '' }));
    const res = await mergePr(number);
    setMergeBusy(null);
    let msg: string;
    if (!res?.success) {
      msg = `\u2717 ${res?.error || t('shell.mergeFailed')}`;
    } else {
      const parts = [`\u2713 ${t('shell.mergedOk')} #${res.number} (${String(res.head || '').slice(0, 7)})`];
      if (res.frontend_rebuilt === true) parts.push(t('shell.mergedUiRebuilt'));
      else if (res.frontend_rebuilt === false) parts.push(t('shell.mergedUiStale'));
      if (res.restart_required) parts.push(t('shell.mergedRestartNeeded'));
      msg = parts.join(' \u00b7 ');
    }
    setMergeMsg(m => ({ ...m, [number]: msg }));
    if (res?.success) onApplyIncoming();
  };

  return (
    <div className="rounded-2xl border border-cyan-500/30 bg-gradient-to-br from-gray-900 to-gray-950 p-4 space-y-3">
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <h2 className="text-lg font-bold text-white">🔄 Мастер обновления drmAIcu</h2>
        <div className="flex items-center gap-2 flex-wrap justify-end">
        {updateAvailable !== null && (
          <StatusChip tone={updateAvailable ? 'warn' : 'ok'} label={updateAvailable ? (remoteLabel !== installedLabel ? `Доступна v${remoteLabel}` : `обновление · behind ${versions?.behind?.count ?? journal?.behind ?? 0}`) : 'актуальна'}>
            {updateAvailable ? (remoteLabel !== installedLabel ? `⬇ Доступна v${remoteLabel}` : `⬇ обновление · behind ${versions?.behind?.count ?? journal?.behind ?? 0}`) : `✓ v${versions?.running || appVersion || '…'} актуальна`}
          </StatusChip>
        )}
        <StatusChip
          tone={state === 'COMPLETED' ? 'ok' : canRecover ? 'err' : 'idle'}
          label={localOnly ? 'Локальные изменения' : updateStateLabel(state)}
        >
          {localOnly ? 'Локальные изменения' : `${updateStateLabel(state)} · ${formatMsk(journal?.updated_at)} МСК`}
        </StatusChip>
        </div>
      </div>

      <div className="space-y-2">
        <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
        <GroupRow
          icon="🐍"
          title="Бэкенд · version.py"
          accent="text-emerald-400"
          chip={updateAvailable ? { text: `▲ доступна v${remoteLabel}`, tone: 'warn' } : { text: 'актуальна', tone: 'ok' }}
        >
          <Kv k="Запущена" v={`v${versions?.running || appVersion || '—'} · ${formatMsk(dates?.running)} МСК`} />
          <Kv k="Установлена (Git)" v={`v${installedLabel} · ${formatMsk(dates?.installed)} МСК`} />
          <Kv k="Удалённая (GitHub origin/main)" warn={updateAvailable === true} v={`v${remoteLabel} · ${formatMsk(dates?.cached_remote)} МСК`} />
          {(journal?.behind || journal?.ahead) ? <Kv k="Коммиты" v={`behind ${journal.behind} · ahead ${journal.ahead}`} /> : null}
          {incoming.length > 0 && (
            <div className="text-[11px] text-gray-500 font-mono truncate" title={incoming.map(c => `${c.sha?.slice(0, 7)} ${c.subject}`).join('\n')}>
              входящие: {incoming.map(c => `${String(c.sha || '').slice(0, 7)} ${c.subject}`).join(' · ')}
            </div>
          )}
        </GroupRow>

        <GroupRow
          icon="⚛"
          title="Фронтенд · dist/"
          accent="text-cyan-400"
          chip={{ text: versions?.frontend?.built ? 'собран' : 'не собран', tone: versions?.frontend?.built ? 'ok' : 'idle' }}
        >
          <Kv k="Сборка dist" v={`сборка ${formatMsk(versions?.frontend?.updated_at)} МСК · ${versions?.frontend?.assets ?? 0} ассетов`} />
          <Kv k="Отпечаток" v={formatFingerprint(versions?.frontend?.fingerprint)} />
        </GroupRow>
        </div>

        {unpushed && unpushed.count > 0 && (
        <GroupRow
          icon="↑"
          title={`${t('shell.unpushed')}: ${unpushed.count}`}
          accent="text-sky-400"
          chip={{ text: unpushed.commits[0] ? unpushed.commits[0].sha.slice(0, 7) : `${unpushed.count}`, tone: 'warn' }}
        >
          <div className="space-y-1 max-h-32 overflow-y-auto">
            {unpushed.commits.map(c => (
              <div key={c.sha} className="text-[11px] font-mono text-gray-400 truncate" title={c.subject}>
                <span className="text-sky-300">{c.sha.slice(0, 7)}</span> {c.subject}
              </div>
            ))}
          </div>
          <div className="flex items-center gap-2 pt-1">
            <button
              type="button"
              onClick={() => void onPushMain()}
              disabled={pushBusy}
              className="px-3 py-1.5 rounded-lg text-xs font-bold border border-sky-500/60 bg-sky-500/10 text-sky-300 hover:bg-sky-500/20 disabled:opacity-40 whitespace-nowrap"
            >
              {pushBusy ? '…' : `↑ ${t('shell.pushMain')}`}
            </button>
            {pushMsg && <span className={`text-[11px] font-mono ${pushMsg.startsWith('✓') ? 'text-emerald-300' : 'text-red-300'}`}>{pushMsg}</span>}
          </div>
        </GroupRow>
        )}

        {mergedPrs.length > 0 && (
        <GroupRow
          icon="\u2713"
          title={`${t('shell.mergedPrs')} \u00b7 ${mergedPrs.length}`}
          accent="text-emerald-400"
          chip={{ text: 'main', tone: 'ok' }}
        >
          <div className="space-y-1 max-h-32 overflow-y-auto">
            {mergedPrs.map(m => (
              <div key={m.sha || m.number} className="text-[11px] font-mono text-gray-400 truncate" title={m.subject}>
                <a
                  href={`https://github.com/dreamkinRU/drmAIcu/pull/${m.number}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-emerald-300 hover:underline font-bold"
                >#{m.number}</a>{' '}
                <span className="text-gray-500">{m.sha}</span> {m.subject}
              </div>
            ))}
          </div>
        </GroupRow>
        )}

        {prs.length > 0 && (
        <GroupRow
          icon="🔀"
          title={`${t('shell.prs')} · ${prs.length}`}
          accent="text-emerald-400"
          chip={greenPrsCount > 0 ? { text: `${greenPrsCount} \u2713 ${t('shell.prGreen')}`, tone: 'ok' } : { text: `${prs.length} open`, tone: 'idle' }}
        >
          <div className="space-y-1.5 max-h-40 overflow-y-auto">
            {prs.map(pr => (
              <div key={pr.number} className="rounded-lg border border-gray-800 bg-gray-900/60 p-2 space-y-1">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] font-mono text-gray-200 truncate" title={pr.title}>
                    {pr.url ? (
                      <a href={pr.url} target="_blank" rel="noopener noreferrer" className="text-emerald-300 hover:underline font-bold">#{pr.number}</a>
                    ) : (
                      <span className="font-bold">#{pr.number}</span>
                    )}{' '}{pr.title}
                  </span>
                  <span className={`text-[10px] font-mono px-1.5 py-0.5 rounded-full border whitespace-nowrap ${
                    pr.checks === 'green' ? 'border-emerald-500/50 text-emerald-300 bg-emerald-500/10'
                    : pr.checks === 'red' ? 'border-red-500/50 text-red-300 bg-red-500/10'
                    : pr.checks === 'pending' ? 'border-amber-500/50 text-amber-300 bg-amber-500/10'
                    : 'border-gray-700 text-gray-400 bg-gray-800'
                  }`}>{pr.checks === 'green' ? `\u2713 ${t('shell.prGreen')}` : pr.checks === 'red' ? `\u2717 ${t('shell.prRed')}` : pr.checks === 'pending' ? `\u2026 ${t('shell.prPending')}` : t('shell.prNone')}</span>
                </div>
                <div className="text-[10px] font-mono text-gray-500 truncate">
                  {pr.head}{pr.sha ? ` · ${pr.sha.slice(0, 7)}` : ''}
                  {pr.url && (
                    <a href={pr.url} target="_blank" rel="noopener noreferrer" className="ml-1 text-cyan-400 hover:underline" title={t('shell.prOpenGithub')}>↗ {t('shell.prOpenGithub')}</a>
                  )}
                </div>
                <div className="flex items-center gap-1 flex-wrap">
                  {pr.draft && (
                    <span className="text-[9px] font-mono px-1.5 py-px rounded-full border border-amber-500/50 text-amber-300 bg-amber-500/10">{t('shell.prDraft')}</span>
                  )}
                  {(pr.areas || []).map(a => (
                    <span key={a} className="text-[9px] font-mono px-1.5 py-px rounded-full border border-cyan-500/40 text-cyan-300 bg-cyan-500/10">{t(`shell.area.${a}`)}</span>
                  ))}
                  <span className="text-[9px] font-mono text-gray-500">{t('shell.prUpdated')} {formatMsk(pr.updated_at)}</span>
                  {canMergePr(pr.checks) && (
                    <button
                      type="button"
                      onClick={() => void onMergePr(pr.number)}
                      disabled={mergeBusy !== null}
                      title={pr.checks === 'green' ? undefined : t('shell.mergeNoCiHint')}
                      className={`ml-auto px-2.5 py-1 rounded-lg text-[11px] font-bold border whitespace-nowrap disabled:opacity-40 ${
                        pr.checks === 'green'
                          ? 'border-emerald-500/60 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20'
                          : 'border-amber-500/60 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20'
                      }`}
                    >
                      {mergeBusy === pr.number ? '\u2026' : `\ud83d\udd00 ${t('shell.mergePrUpdate')}`}
                    </button>
                  )}
                  {mergeMsg[pr.number] ? <span className={`text-[10px] font-mono ${mergeMsg[pr.number].startsWith('\u2713') ? 'text-emerald-300' : 'text-red-300'}`}>{mergeMsg[pr.number]}</span> : null}
                </div>
              </div>
            ))}
          </div>
        </GroupRow>
        )}

        <GroupRow icon="⏱" title="Шаги мастера" accent="text-gray-300" chip={{ text: showProgress ? 'выполняется' : 'ожидание', tone: showProgress ? 'warn' : 'idle' }}>
          <div className="flex flex-wrap gap-1.5">
            {steps.map((step, i) => {
              const timing = timings[i];
              const label = step.state === 'done'
                ? `✓ за ${formatDurationSec(timing.durationSec)}`
                : step.state === 'active'
                ? `… прошло ${formatDurationSec(timing.elapsedSec)} · ETA ~${formatDurationSec(timing.etaSec)}`
                : `ожидает · ETA ~${formatDurationSec(timing.etaSec)}`;
              return (
                <span
                  key={step.number}
                  className={`text-[10px] font-mono px-2 py-1 rounded-md border ${
                    step.state === 'done' ? 'border-emerald-500/40 text-emerald-300 bg-emerald-500/5'
                    : step.state === 'active' ? 'border-cyan-500/50 text-cyan-300 bg-cyan-500/10'
                    : 'border-gray-700 text-gray-500 bg-gray-900/70'
                  }`}
                  title={`${step.number}. ${step.title}`}
                >
                  {step.number} {step.title} — {label}
                </span>
              );
            })}
          </div>
        </GroupRow>
      </div>

      <div className="flex items-center justify-between gap-3 rounded-lg border border-gray-800 bg-gray-900/70 px-3 py-2">
        <span className={`text-xs font-mono ${updateAvailable ? 'text-amber-300' : 'text-gray-400'}`}>
          {updateAvailable
            ? `v${installedLabel} → v${remoteLabel} доступно на GitHub origin/main`
            : `v${installedLabel} актуальна (проверено ${formatMsk(journal?.updated_at)} МСК)`}
        </span>
        <button
          type="button"
          onClick={onApplyIncoming}
          disabled={!canApply || busy || restarting}
          className="px-3 py-1.5 rounded-lg text-xs font-bold border border-amber-500/60 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20 disabled:opacity-40 whitespace-nowrap"
        >
          Применить обновление вручную
        </button>
      </div>

      <div className="flex items-baseline justify-between gap-3">
      {diagnostics && <details className="text-xs text-gray-400"><summary className="cursor-pointer text-cyan-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 rounded">Диагностика Update Manager (структурированная, без вывода команд)</summary>
        <div className="mt-2 space-y-1 font-mono">
          <div>journal: {diagnostics.journal?.state || '—'} · error: {diagnostics.journal?.error_code || '—'} · history: {diagnostics.history_records ?? 0} · backups: {diagnostics.backups?.bundles ?? 0}</div>
          <div>git: {diagnostics.git?.branch || '—'} → {diagnostics.git?.upstream || '—'} · head {diagnostics.git?.head?.slice(0, 12) || '—'}</div>
          <div>frontend dist: {frontendFactsLabel(diagnostics.frontend)}</div>
        </div>
      </details>}
      {versionError && <p role="status" className="ml-auto text-right text-xs text-amber-300">Снимок Git-версии недоступен; повторяю попытку автоматически.</p>}
      </div>
      {showProgress && <div role="status" className="text-sm text-cyan-200">
        {activeStepLabel(progress?.active_step, activity)}
      </div>}
      {upToDate && !localOnly && <div className="rounded-lg border border-emerald-500/30 p-2.5 text-xs text-emerald-200">По последней проверке входящих коммитов нет.</div>}
      {localOnly && <div className="rounded-lg border border-amber-500/40 p-2.5 text-xs text-amber-200">Нет входящих коммитов. Для публикации локальных изменений используйте <button onClick={onOpenRepositories} className="underline focus:outline-none focus-visible:ring-2 focus-visible:ring-amber-300 rounded">Репозитории</button>.</div>}
      <p className="text-[11px] text-gray-600">{formatDate(journal?.created_at) !== '—' ? `Последняя операция: ${formatDate(journal?.created_at)}. ` : ''}Обновление применяется только по вашей команде.</p>
    </div>
  );
}
