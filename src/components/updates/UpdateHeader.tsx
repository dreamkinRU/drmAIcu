import { useState } from 'react';
import type {
  UpdateDiagnostics,
  UpdateJournal,
  UpdateProgress,
  UpdateVersions,
} from '../../types';
import {
  activeStepLabel,
  fmtVerPr,
  formatFingerprint,
  formatMsk,
  frontendFactsLabel,
} from '../tabs/updatePresentation';
import type { UpdateStepView } from '../tabs/updatePresentation';
import { t } from '../../i18n';
import { pushMain, mergePr, retestPr } from '../../services/api';
import { canMergePr } from '../tabs/updatePresentation';

interface GroupRowProps {
  icon: string;
  title: string;
  accent: string;
  chip?: { text: string; tone: 'ok' | 'warn' | 'idle' };
  testId?: string;
  children: React.ReactNode;
}

function GroupRow({ icon, title, accent, chip, testId, children }: GroupRowProps) {
  return (
    <div data-testid={testId} className="rounded-xl border border-gray-800 bg-gray-950/60 p-3">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <span aria-hidden="true" className="text-sm">{icon}</span>
          <span className={`text-xs font-bold uppercase tracking-wider ${accent}`}>{title}</span>
        </div>
        {chip && (
          <span className={`ml-auto text-[10px] font-mono px-2 py-0.5 rounded-full border whitespace-nowrap ${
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
  versionErrorDetail,
  diagnostics,
  busy,
  restarting,
  progress,
  activity,
  state,
  upToDate,
  localOnly,
  canRecover,
  onRecover,
  onRestart,
  canApply,
  skippedVersions,
  onUnskipVersion,
  steps,
  onOpenRepositories,
  onApplyIncoming,
}: {
  versions: UpdateVersions | null;
  updateAvailable: boolean | null;
  appVersion: string | null;
  journal: UpdateJournal | null;
  versionError: boolean;
  versionErrorDetail?: string;
  diagnostics: UpdateDiagnostics | null;
  busy: boolean;
  restarting: boolean;
  progress: UpdateProgress | null;
  activity: string;
  state: string;
  upToDate: boolean;
  localOnly: boolean;
  canRecover: boolean;
  onRecover: () => void;
  onRestart: () => void;
  canApply: boolean;
  steps: UpdateStepView[];
  skippedVersions: string[];
  onUnskipVersion: (v: string) => void;
  onOpenRepositories: () => void;
  onApplyIncoming: () => void;
}) {
  const showProgress = busy || ['APPLYING', 'RESTORING', 'PREPARING'].includes(state);
  const dates = versions?.dates;
  const remoteLabel = versions?.cached_remote || '—';
  // vX#N: номер последнего PR считается от своего ref (origin/main / локальный HEAD); #manual при ручных коммитах
  const remoteTag = fmtVerPr(versions?.cached_remote, versions?.last_pr?.remote);
  const installedTag = fmtVerPr(versions?.installed, versions?.last_pr?.installed);
  const runningTag = versions?.running ? fmtVerPr(versions.running, versions?.last_pr?.installed) : (appVersion ? `v${appVersion}` : '…');

  const prs = versions?.open_prs ?? [];
  const greenPrsCount = prs.filter(p => p.checks === 'green').length;
  const mergedPrs = versions?.merged_prs ?? [];
  const behind = versions?.behind ?? null;
  const unpushed = versions?.unpushed ?? null;
  const dirtyCount = versions?.dirty_count ?? null;
  const notAppliedCount = mergedPrs.filter(m => m.applied === false).length;
  const restartPending = state === 'RESTART_REQUIRED';

  const [diffOpen, setDiffOpen] = useState(false);
  const [pushBusy, setPushBusy] = useState(false);
  const [pushMsg, setPushMsg] = useState('');
  const onPushMain = async () => {
    if (pushBusy) return;
    setPushBusy(true);
    setPushMsg('');
    const res = await pushMain();
    setPushBusy(false);
    setPushMsg(res?.success ? (res.pushed ? `✓ ${t('shell.pushedOk')} (${res.count})` : t('shell.nothingToPush')) : `✗ ${res?.error || t('shell.pushFailed')}`);
  };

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
      msg = res
        ? `✗ ${res.error || t('shell.mergeFailed')}${res.code ? ` [${res.code}]` : ''}`
        : `✗ ${t('shell.mergeNoResponse')}`;
    } else if (res.already_merged) {
      // повторный залив: PR уже в main — сразу уходим на применение обновления, без ручного клика
      msg = `ℹ ${res.note || `PR #${res.number} уже залит`}`;
      onApplyIncoming();
    } else {
      const parts = [`✓ ${t('shell.mergedOk')} #${res.number} (${String(res.head || '').slice(0, 7)})`];
      if (res.frontend_rebuilt === true) parts.push(t('shell.mergedUiRebuilt'));
      else if (res.frontend_rebuilt === false) parts.push(t('shell.mergedUiStale'));
      if (res.restart_required) parts.push(t('shell.mergedRestartNeeded'));
      msg = parts.join(' · ');
    }
    setMergeMsg(m => ({ ...m, [number]: msg }));
    if (res?.success && !res.already_merged) onApplyIncoming();
  };

  const [retestBusy, setRetestBusy] = useState<number | null>(null);
  const [retestMsg, setRetestMsg] = useState<Record<number, string>>({});
  const onRetestPr = async (number: number) => {
    if (retestBusy !== null) return;
    setRetestBusy(number);
    setRetestMsg(m => ({ ...m, [number]: '' }));
    const res = await retestPr(number);
    setRetestBusy(null);
    const msg = !res?.success
      ? `✗ ${res?.error || t('shell.retestFailed')}`
      : res.rerun
        ? `↻ ${t('shell.retestDone').replace('{n}', String(res.rerun))}`
        : `ℹ ${res.note || t('shell.retestNone')}`;
    setRetestMsg(m => ({ ...m, [number]: msg }));
  };

  const attention: string[] = [];
  if ((behind?.count ?? 0) > 0) attention.push(`${behind?.count} ${t('shell.attnBehind')}`);
  if (notAppliedCount > 0) attention.push(`${notAppliedCount} ${t('shell.attnNotApplied')}`);
  if ((unpushed?.count ?? 0) > 0) attention.push(`${unpushed?.count} ${t('shell.attnUnpushed')}`);
  if ((dirtyCount ?? 0) > 0) attention.push(`${dirtyCount} ${t('shell.attnDirty')}`);
  if (prs.length > 0) attention.push(`${prs.length} ${t('shell.attnOpenPrs')}`);
  if (restartPending) attention.push(t('shell.attnRestart'));
  if (versions?.running && versions?.installed && versions.running !== versions.installed) {
    attention.push(t('shell.attnVersionMismatch').replace('{running}', versions.running).replace('{installed}', versions.installed));
  }
  // dist старше коммита HEAD — фронт не пересобран после обновления
  {
    const fe = versions?.frontend;
    const feDate = fe?.updated_at ? Date.parse(fe.updated_at) : NaN;
    const headDate = versions?.dates?.installed ? Date.parse(versions.dates.installed) : NaN;
    if (fe?.built && !Number.isNaN(feDate) && !Number.isNaN(headDate) && feDate < headDate - 60000) {
      attention.push(t('shell.attnFrontendStale'));
    }
  }

  return (
    <div data-testid="updates-master" className="rounded-2xl border border-cyan-500/30 bg-gradient-to-br from-gray-900 to-gray-950 p-4 space-y-3">
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <h2 className="text-lg font-bold text-white">{t('shell.masterTitle')}</h2>
      </div>

      {canRecover && (
        <div role="alert" data-testid="updates-recover-banner" className="rounded-xl border border-red-500/50 bg-red-500/10 px-3 py-2 flex items-center justify-between gap-2 flex-wrap">
          <div className="min-w-0">
            <b className="text-xs font-bold text-red-300">\u26a0 {t('shell.recoverTitle')}</b>
            <div className="text-[11px] text-red-200/80">{t('shell.recoverHint')}</div>
          </div>
          <button
            type="button"
            data-testid="updates-recover-btn"
            onClick={onRecover}
            disabled={busy || restarting}
            className="px-3 py-1.5 rounded-lg text-xs font-bold border border-red-500/60 bg-red-500/10 text-red-200 hover:bg-red-500/20 disabled:opacity-40 whitespace-nowrap"
          >
            {busy ? '\u2026' : `\u27f3 ${t('shell.recoverBtn')}`}
          </button>
        </div>
      )}

      {attention.length > 0 ? (
        <div role="alert" className="rounded-xl border border-amber-500/50 bg-amber-500/10 px-3 py-2 space-y-1">
          <div className="flex items-center justify-between gap-2 flex-wrap">
            <b className="text-xs font-bold text-amber-300">⚠ {t('shell.attnTitle')} · {attention.length}</b>
            {canApply && (
              <button
                type="button"
                onClick={onApplyIncoming}
                disabled={busy || restarting}
                className="px-3 py-1.5 rounded-lg text-xs font-bold border border-amber-500/60 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20 disabled:opacity-40 whitespace-nowrap"
              >
                {t('shell.applyIncoming')}
              </button>
            )}
            {restartPending && (
              <button
                type="button"
                data-testid="updates-restart-btn"
                onClick={onRestart}
                disabled={busy || restarting}
                className="px-3 py-1.5 rounded-lg text-xs font-bold border border-cyan-500/60 bg-cyan-500/10 text-cyan-300 hover:bg-cyan-500/20 disabled:opacity-40 whitespace-nowrap"
              >
                {restarting ? '\u2026' : `\u27f3 ${t('shell.restartNow')}`}
              </button>
            )}
          </div>
          <ul className="text-[11px] font-mono text-amber-200/90 space-y-0.5">
            {attention.map((a, i) => <li key={i}>• {a}</li>)}
          </ul>
        </div>
      ) : null}

      <div className="grid grid-cols-1 md:grid-cols-3 gap-2 items-start">
        <GroupRow
          testId="updates-col-github"
          icon="⇪"
          title={t('shell.colGithub')}
          accent="text-cyan-400"
          chip={updateAvailable ? { text: `⇪ ${remoteTag} · behind ${behind?.count ?? 0}`, tone: 'warn' } : { text: remoteTag, tone: 'ok' }}
        >
          <Kv k={t('shell.version')} v={remoteTag} warn={updateAvailable === true} />
          <Kv k={t('shell.date')} v={formatMsk(dates?.cached_remote)} />
          {skippedVersions.includes(remoteLabel) && (
            <div className="pt-1 flex items-center gap-2 flex-wrap" data-testid="updates-skipped-note">
              <span className="text-[11px] text-gray-500">{t('shell.skippedVersions').replace('{list}', skippedVersions.join(', '))}</span>
              <button type="button" data-testid="updates-unskip" onClick={() => onUnskipVersion(remoteLabel)}
                className="px-2 py-0.5 rounded-md text-[10px] font-bold border border-gray-600 bg-gray-800 text-gray-300 hover:border-cyan-500/60 hover:text-cyan-300">
                {t('shell.unskipVersion')}
              </button>
            </div>
          )}
          {(behind?.count ?? 0) > 0 && (
            <div className="pt-1">
              <div className="text-[10px] font-bold uppercase tracking-wider text-gray-500">{t('shell.incoming')} · {behind?.count}</div>
              <div className="mt-1 space-y-0.5 max-h-24 overflow-y-auto">
                {(behind?.commits || []).slice(0, 6).map(c => (
                  <div key={c.sha} className="text-[11px] font-mono text-gray-400 truncate" title={c.subject}>
                    <span className="text-cyan-300">{c.sha.slice(0, 7)}</span> {c.subject}
                  </div>
                ))}
              </div>
            </div>
          )}
          {state === 'CHECKED' && (journal?.change_summary?.files?.length ?? 0) > 0 && (
            <div className="pt-1" data-testid="updates-change-summary">
              <div className="flex items-center gap-2 flex-wrap">
                <div className="text-[10px] font-bold uppercase tracking-wider text-gray-500">
                  {t('shell.changeFiles').replace('{n}', String(journal?.change_summary?.files?.length ?? 0))}
                </div>
                {(() => {
                  const files = journal?.change_summary?.files || [];
                  const cs = journal?.change_summary;
                  const risk = (journal?.migration_files?.length ?? 0) > 0 || files.includes('package.json') || files.includes('main.py') || !!cs?.requirements_changed
                    ? 'high'
                    : (files.some(f => f.endsWith('.py') || f.startsWith('src/')) ? 'medium' : 'low');
                  const riskCls = risk === 'high' ? 'border-red-500/50 bg-red-500/10 text-red-300' : risk === 'medium' ? 'border-amber-500/50 bg-amber-500/10 text-amber-300' : 'border-emerald-500/50 bg-emerald-500/10 text-emerald-300';
                  const riskKey = risk === 'high' ? 'shell.riskHigh' : risk === 'medium' ? 'shell.riskMedium' : 'shell.riskLow';
                  return <span data-testid="updates-risk-badge" className={`px-1.5 py-0.5 rounded border text-[10px] font-bold ${riskCls}`}>{t(riskKey)}</span>;
                })()}
                {!!journal?.change_summary?.diff_stat && (
                  <button type="button" data-testid="updates-diff-toggle" onClick={() => setDiffOpen(v => !v)}
                    className="px-1.5 py-0.5 rounded border border-gray-700 bg-gray-800 text-[10px] font-bold text-gray-300 hover:border-cyan-500/60 hover:text-cyan-300">
                    {diffOpen ? t('shell.hideDiff') : t('shell.showDiff')}
                  </button>
                )}
              </div>
              <div className="mt-1 space-y-0.5 max-h-24 overflow-y-auto">
                {(journal?.change_summary?.files || []).slice(0, 8).map(f => (
                  <div key={f} className="text-[11px] font-mono text-gray-500 truncate" title={f}>{f}</div>
                ))}
              </div>
              {diffOpen && !!journal?.change_summary?.diff_stat && (
                <pre data-testid="updates-diff-stat" className="mt-1 max-h-48 overflow-y-auto rounded-md bg-gray-950 border border-gray-800 p-2 text-[10px] font-mono text-gray-400 whitespace-pre-wrap">{journal.change_summary.diff_stat}</pre>
              )}
              {(journal?.migration_files?.length ?? 0) > 0 && (
                <div className="mt-1 inline-block px-1.5 py-0.5 rounded border border-amber-500/50 bg-amber-500/10 text-[10px] font-bold text-amber-300">
                  {t('shell.migrationFiles').replace('{n}', String(journal?.migration_files?.length ?? 0))}
                </div>
              )}
            </div>
          )}
          {prs.length > 0 && (
            <div className="pt-1">
              <div className="text-[10px] font-bold uppercase tracking-wider text-gray-500">
                {t('shell.prs')} · {prs.length}{greenPrsCount > 0 ? ` · ${greenPrsCount} ✓` : ''}
              </div>
              <div className="mt-1 space-y-1 max-h-36 overflow-y-auto">
                {prs.map(pr => (
                  <div key={pr.number} className="rounded-lg border border-gray-800 bg-gray-900/60 p-1.5 space-y-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[11px] font-mono text-gray-200">
                        <a href={pr.url || `https://github.com/dreamkinRU/drmAIcu/pull/${pr.number}`} target="_blank" rel="noopener noreferrer" className="text-emerald-300 hover:underline font-bold">#{pr.number}</a>
                      </span>
                      <span className={`text-[10px] font-mono px-1.5 py-0.5 rounded-full border whitespace-nowrap ${
                        pr.checks === 'green' ? 'border-emerald-500/50 text-emerald-300 bg-emerald-500/10'
                        : pr.checks === 'red' ? 'border-red-500/50 text-red-300 bg-red-500/10'
                        : pr.checks === 'pending' ? 'border-amber-500/50 text-amber-300 bg-amber-500/10'
                        : 'border-gray-700 text-gray-400 bg-gray-800'
                      }`}>{pr.checks === 'green' ? `✓ ${t('shell.prGreen')}` : pr.checks === 'red' ? `✗ ${t('shell.prRed')}` : pr.checks === 'pending' ? `… ${t('shell.prPending')}` : t('shell.prNone')}</span>
                    </div>
                    <div className="text-[11px] text-gray-400 truncate" title={pr.title}>{pr.title}</div>
                    <div className="flex items-center gap-1 flex-wrap text-[9px] font-mono text-gray-500">
                      {pr.draft && (
                        <span className="px-1.5 py-px rounded-full border border-amber-500/50 text-amber-300 bg-amber-500/10">{t('shell.prDraft')}</span>
                      )}
                      {(pr.areas || []).map(a => (
                        <span key={a} className="px-1.5 py-px rounded-full border border-cyan-500/40 text-cyan-300 bg-cyan-500/10">{t(`shell.area.${a}`)}</span>
                      ))}
                      <span>{t('shell.prUpdated')} {formatMsk(pr.updated_at)}</span>
                    </div>
                    {canMergePr(pr.checks) && (
                      <div className="flex items-center gap-1">
                        <button
                          type="button"
                          onClick={() => void onMergePr(pr.number)}
                          disabled={mergeBusy !== null}
                          className={`px-2 py-0.5 rounded-md text-[10px] font-bold border whitespace-nowrap disabled:opacity-40 ${
                            pr.checks === 'green'
                              ? 'border-emerald-500/60 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20'
                              : 'border-amber-500/60 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20'
                          }`}
                        >
                          {mergeBusy === pr.number ? '…' : `🔀 ${t('shell.mergePrUpdate')}`}
                        </button>
                      </div>
                    )}
                    {mergeMsg[pr.number] ? <div className={`text-[10px] font-mono break-all ${mergeMsg[pr.number].startsWith('✓') ? 'text-emerald-300' : mergeMsg[pr.number].startsWith('ℹ') ? 'text-cyan-300' : 'text-red-300'}`}>{mergeMsg[pr.number]}</div> : null}
                    {(pr.checks === 'red' || pr.checks === 'none') && (
                      <div className="flex items-center gap-1">
                        <button
                          type="button"
                          data-testid={`pr-retest-${pr.number}`}
                          onClick={() => void onRetestPr(pr.number)}
                          disabled={retestBusy !== null}
                          title={t('shell.retestCiTip')}
                          className="px-2 py-0.5 rounded-md text-[10px] font-bold border border-cyan-500/60 bg-cyan-500/10 text-cyan-300 hover:bg-cyan-500/20 disabled:opacity-40 whitespace-nowrap"
                        >
                          {retestBusy === pr.number ? '…' : `↻ ${t('shell.retestCi')}`}
                        </button>
                      </div>
                    )}
                    {retestMsg[pr.number] ? <div className={`text-[10px] font-mono break-all ${retestMsg[pr.number].startsWith('↻') ? 'text-cyan-300' : retestMsg[pr.number].startsWith('ℹ') ? 'text-gray-400' : 'text-red-300'}`}>{retestMsg[pr.number]}</div> : null}
                  </div>
                ))}
              </div>
            </div>
          )}
          {mergedPrs.length > 0 && (
            <details className="pt-1 group" data-testid="updates-merged-prs">
              <summary className="cursor-pointer select-none list-none [&::-webkit-details-marker]:hidden text-[10px] font-bold uppercase tracking-wider text-gray-500 hover:text-gray-300"><span className="inline-block mr-1 transition-transform group-open:rotate-90">▸</span>{t('shell.mergedPrs')} ⇪ · {mergedPrs.length}</summary>
              <div className="mt-1 space-y-0.5 max-h-32 overflow-y-auto">
                {mergedPrs.map(m => (
                  <div key={m.sha || m.number} className="flex items-center justify-between gap-2 text-[11px] font-mono text-gray-400" title={m.subject}>
                    <span className="truncate">
                      <a
                        href={`https://github.com/dreamkinRU/drmAIcu/pull/${m.number}`}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-emerald-300 hover:underline font-bold"
                      >#{m.number}</a> {m.subject}
                    </span>
                    <span
                      title={m.applied === true ? t('shell.appliedYes') : m.applied === false ? t('shell.appliedNo') : t('shell.appliedUnknown')}
                      className={`inline-flex items-center justify-center w-4 h-4 rounded-full border text-[9px] font-bold ${
                        m.applied === true ? 'border-emerald-500/50 text-emerald-300 bg-emerald-500/10'
                        : m.applied === false ? 'border-gray-700 text-gray-500 bg-gray-800'
                        : 'border-amber-500/50 text-amber-300 bg-amber-500/10'
                      }`}
                    >{m.applied === true ? '✓' : ''}</span>
                  </div>
                ))}
              </div>
            </details>
          )}
        </GroupRow>

        <GroupRow
          testId="updates-col-installed"
          icon="💾"
          title={t('shell.colInstalled')}
          accent="text-emerald-400"
          chip={{ text: installedTag, tone: 'ok' }}
        >
          <Kv k={t('shell.version')} v={installedTag} />
          <Kv k={t('shell.date')} v={formatMsk(dates?.installed)} />
          <Kv k={t('shell.head')} v={diagnostics?.git?.head ? String(diagnostics.git.head).slice(0, 12) : '—'} />
          <Kv k={t('shell.branch')} v={diagnostics?.git?.branch || '—'} />
          <Kv k={t('shell.remote')} v={diagnostics?.git?.upstream || '—'} />
          <Kv k="Unpushed" v={String(unpushed?.count ?? 0)} warn={(unpushed?.count ?? 0) > 0} />
          <Kv k={t('shell.dirty')} v={dirtyCount === null ? '—' : String(dirtyCount)} warn={(dirtyCount ?? 0) > 0} />
          {(unpushed?.count ?? 0) > 0 && (
            <div className="space-y-0.5 max-h-24 overflow-y-auto pt-1">
              {(unpushed?.commits || []).map(c => (
                <div key={c.sha} className="text-[11px] font-mono text-gray-400 truncate" title={c.subject}>
                  <span className="text-sky-300">{c.sha.slice(0, 7)}</span> {c.subject}
                </div>
              ))}
            </div>
          )}
          <div className="flex items-center gap-2 pt-1">
            <button
              type="button"
              onClick={() => void onPushMain()}
              disabled={pushBusy || (unpushed?.count ?? 0) === 0}
              className="px-3 py-1.5 rounded-lg text-xs font-bold border border-sky-500/60 bg-sky-500/10 text-sky-300 hover:bg-sky-500/20 disabled:opacity-40 whitespace-nowrap"
            >
              {pushBusy ? '…' : `↑ ${t('shell.pushMain')}`}
            </button>
            {pushMsg && <span className={`text-[11px] font-mono ${pushMsg.startsWith('✓') ? 'text-emerald-300' : 'text-red-300'}`}>{pushMsg}</span>}
          </div>
        </GroupRow>

        <GroupRow
          testId="updates-col-running"
          icon="▶"
          title={t('shell.colRunning')}
          accent="text-cyan-400"
          chip={{ text: runningTag, tone: 'ok' }}
        >
          <Kv k={t('shell.version')} v={runningTag} />
          <Kv k={t('shell.date')} v={formatMsk(dates?.running)} />
          <Kv k={t('shell.pid')} v={versions?.process?.pid ? String(versions.process.pid) : '—'} />
          <Kv k="dist/" v={frontendFactsLabel(versions?.frontend)} />
          <Kv k="Отпечаток" v={formatFingerprint(versions?.frontend?.fingerprint)} />
        </GroupRow>
      </div>


      <div className="flex items-baseline justify-between gap-3">
      {versionError && <p role="status" className="text-left text-xs text-amber-300">{t('shell.versionError')}{versionErrorDetail ? ` · ${versionErrorDetail}` : ''}</p>}
      </div>
      {showProgress && <div role="status" className="text-sm text-cyan-200">
        {activeStepLabel(progress?.active_step, activity)}
      </div>}
      {upToDate && !localOnly && <div className="rounded-lg border border-emerald-500/30 p-2.5 text-xs text-emerald-200">{t('shell.upToDate')}</div>}
      {localOnly && <div className="rounded-lg border border-amber-500/40 p-2.5 text-xs text-amber-200">{t('shell.localOnly')} <button onClick={onOpenRepositories} className="underline focus:outline-none focus-visible:ring-2 focus-visible:ring-amber-300 rounded">{t('shell.repositories')}</button>.</div>}
    </div>
  );
}
