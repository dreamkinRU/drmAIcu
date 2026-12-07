import { useState } from 'react';
import type { BranchRow, UpdateVersions } from '../../types';
import { mergePr, updatePrBranch, approveOtpAction } from '../../services/api';
import ConflictResolverModal from './ConflictResolverModal';
import WarningIcon from '../ui/WarningIcon';
import { useSystemResources } from '../../hooks/useSystemResources';
import { usePrefs, vis } from '../../utils/prefs';
import { t } from '../../i18n';
import EditWrap from '../ui/EditWrap';

interface AccordionState { commits: boolean; prs: boolean; merged: boolean; processes: boolean }

const shortSha = (sha?: string | null) => (sha ? sha.slice(0, 7) : '—');

const STATUS_STYLE: Record<string, string> = {
  open: 'border-sky-500/50 text-sky-300 bg-sky-500/10',
  draft: 'border-amber-500/50 text-amber-300 bg-amber-500/10',
  merged: 'border-gray-600 text-gray-400 bg-gray-800',
  none: 'border-gray-700 text-gray-500 bg-gray-800',
};

function statusLabel(status?: string): string {
  if (status === 'open') return t('um.statusOpen');
  if (status === 'draft') return t('um.statusDraft');
  if (status === 'merged') return t('um.statusMerged');
  return t('um.statusNone');
}

async function deleteBranch(branch: string): Promise<void> {
  try {
    await fetch('/api/updates/branch-delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ branch }),
    });
  } catch { /* server restart or old version */ }
}

function fmtUptime(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return m > 0 ? `${m}m ${s}s` : `${s}s`;
}

function DiagnoseButton() {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  const run = async () => {
    setBusy(true);
    setMsg('');
    try {
      const res = await fetch('/api/system/diagnose');
      const data = await res.json();
      setMsg(data?.success ? `OK, строк: ${(data.output || '').split('\n').length}` : (data?.code || 'error'));
    } catch {
      setMsg('error');
    } finally {
      setBusy(false);
    }
  };
  return (
    <span className="flex items-center gap-1">
      <button
        type="button"
        data-testid="um-diagnose"
        onClick={e => { e.stopPropagation(); void run(); }}
        disabled={busy}
        className="rounded-md border border-gray-600 bg-gray-800 px-2 py-0.5 text-[10px] font-bold text-gray-300 hover:border-emerald-400/60 hover:text-emerald-300 disabled:opacity-40"
        title="scripts/diagnose-processes.ps1 — one-shot диагностика процессов/портов"
      >
        {busy ? '…' : 'Диагностика'}
      </button>
      {msg && <span className="text-[9px] font-mono text-gray-500">{msg}</span>}
    </span>
  );
}

export default function UpdateMasterPanel({
  versions,
  busy,
  restarting,
  activity,
  steps,
  canApply,
  canRecover,
  restartPending,
  onApply,
  onRecover,
  onRestart,
  onRefreshVersions,
}: {
  versions: UpdateVersions | null;
  busy: boolean;
  restarting: boolean;
  activity: string;
  steps: { state: string }[];
  canApply: boolean;
  canRecover: boolean;
  restartPending: boolean;
  onApply: () => void;
  onRecover: () => void;
  onRestart: () => void;
  onRefreshVersions?: () => void;
}) {
  const prefs = usePrefs();
  const skins = prefs.skins;
  const [open, setOpen] = useState<AccordionState>({ commits: true, prs: true, merged: true, processes: false });
  const { data: resources } = useSystemResources();
  const processes = resources?.processes ?? [];
  const commits = versions?.behind?.commits ?? [];
  const commitCount = versions?.behind?.count ?? commits.length;
  const prs = versions?.open_prs ?? [];
  const merged = (versions?.merged_prs ?? []).slice(0, 8);
  const branches = versions?.branches ?? [];
  const disabled = busy || restarting;
  const doneSteps = steps.filter(s => s.state === 'done').length;
  const percent = busy && steps.length > 0 ? Math.round((doneSteps / steps.length) * 100) : 0;

  const toggle = (key: keyof AccordionState) => setOpen(prev => ({ ...prev, [key]: !prev[key] }));

  const [mergeBusy, setMergeBusy] = useState<number | null>(null);
  const [mergeMsg, setMergeMsg] = useState('');
  const [conflictFor, setConflictFor] = useState<number | null>(null);
  const pourPr = async (number: number) => {
    if (mergeBusy !== null) return;
    setMergeBusy(number);
    setMergeMsg('');
    const res = await mergePr(number);  // POST /api/updates/merge-pr {number} — только при green CI
    setMergeBusy(null);
    if (res && !res.success && res.code === 'merge_conflict') setConflictFor(number);
    setMergeMsg(
      res?.success
        ? `\u2713 #${res.number} ${res.note || '\u0432 main'}`
        : res
          ? `\u2717 ${res.error || 'merge failed'}${res.code ? ` [${res.code}]` : ''}`
          : '\u2717 \u043d\u0435\u0442 \u043e\u0442\u0432\u0435\u0442\u0430 \u043e\u0442 API (\u0441\u0435\u0442\u044c/\u043f\u0440\u043e\u043a\u0441\u0438)'
    );
    if (res?.success && onRefreshVersions) onRefreshVersions();
  };

  const goPr = async (number: number) => {
    if (mergeBusy !== null) return;
    setMergeBusy(number);
    setMergeMsg('');
    const res = await approveOtpAction(`merge:${number}`, number);  // «го!» — сигнал агенту, без секретов
    setMergeBusy(null);
    setMergeMsg(
      res?.success
        ? `\u2713 go! merge:${number} — \u043e\u0434\u043e\u0431\u0440\u0435\u043d\u043e \u0434\u043b\u044f \u0430\u0433\u0435\u043d\u0442\u0430`
        : `\u2717 ${res?.error || 'approve failed'}${res?.code ? ` [${res.code}]` : ''}`
    );
  };

  const refreshPr = async (number: number) => {
    if (mergeBusy !== null) return;
    setMergeBusy(number);
    setMergeMsg('');
    const res = await updatePrBranch(number);  // rebase на свежий main + rerun упавших CI; merge — только при green
    setMergeBusy(null);
    setMergeMsg(
      res?.success
        ? `\u2713 #${number} ${res.note || ''}`
        : `\u2717 ${res?.error || 'update failed'}${res?.code ? ` [${res.code}]` : ''}`
    );
    if (onRefreshVersions) onRefreshVersions();
  };

  const commitsList = (
    <div className="space-y-1 max-h-48 overflow-y-auto" data-testid="um-commits-list">
      {commits.length === 0 && <div className="text-[11px] text-gray-500">Нет входящих коммитов</div>}
      {commits.map(c => (
        <div key={c.sha} className="flex items-center justify-between gap-2 rounded-lg border border-gray-800 bg-gray-900/60 px-2 py-1.5">
          <div className="min-w-0">
            <div className="font-mono text-[11px] text-amber-300">#{shortSha(c.sha)}</div>
            <div className="truncate text-[11px] text-gray-300" title={c.subject}>{c.subject}</div>
          </div>
          <button
            type="button"
            data-testid={`um-apply-commit-${shortSha(c.sha)}`}
            disabled={disabled || !canApply}
            onClick={e => { e.stopPropagation(); onApply(); }}
            className="shrink-0 rounded-md border border-amber-400/60 bg-amber-400/10 px-2 py-0.5 text-[10px] font-bold text-amber-300 hover:bg-amber-400/20 disabled:opacity-40"
          >
            Залить
          </button>
        </div>
      ))}
    </div>
  );

  const prsError = versions?.open_prs_error ?? null;
  const prsAge = versions?.open_prs_age_sec;
  const prsList = (
    <div className="space-y-1 max-h-48 overflow-y-auto" data-testid="um-prs-list">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[9px] font-mono text-gray-600">
          {prsAge != null ? `кэш ${prsAge < 10 ? prsAge.toFixed(0) : Math.round(prsAge)}с` : ''}
        </span>
        {onRefreshVersions && (
          <button
            type="button"
            data-testid="um-refresh-prs"
            title="Сбросить кэш и перечитать PR с GitHub прямо сейчас"
            onClick={e => { e.stopPropagation(); onRefreshVersions(); }}
            className="rounded-md border border-gray-600 bg-gray-800 px-2 py-0.5 text-[10px] font-bold text-gray-300 hover:border-sky-400/60 hover:text-sky-300"
          >
            ⟳ обновить
          </button>
        )}
      </div>
      {prsError && (
        <div role="alert" data-testid="um-prs-error" className="rounded-md border border-amber-500/40 bg-amber-500/10 px-2 py-1 text-[10px] text-amber-300 break-all">
          PR не получены: {prsError}
        </div>
      )}
      {prs.length === 0 && !prsError && <div className="text-[11px] text-gray-500">Нет открытых PR</div>}
      {prs.map(pr => (
        <div key={pr.number} className="flex items-center justify-between gap-2 rounded-lg border border-gray-800 bg-gray-900/60 px-2 py-1.5" data-testid={`um-pr-row-${pr.number}`}>
          <div className="min-w-0">
            <div className="flex items-center gap-1.5 flex-wrap">
              <a href={pr.url || `https://github.com/dreamkinRU/drmAIcu/pull/${pr.number}`} target="_blank" rel="noopener noreferrer" className="font-mono text-[11px] text-sky-300 hover:underline font-bold">PR #{pr.number}</a>
              <span className={`px-1.5 py-px rounded-full border text-[9px] font-mono whitespace-nowrap ${
                pr.checks === 'green' ? 'border-emerald-500/50 text-emerald-300 bg-emerald-500/10'
                : pr.checks === 'red' ? 'border-red-500/50 text-red-300 bg-red-500/10'
                : pr.checks === 'pending' ? 'border-amber-500/50 text-amber-300 bg-amber-500/10'
                : 'border-gray-700 text-gray-400 bg-gray-800'
              }`}>{pr.checks === 'green' ? `✓ ${t('shell.prGreen')}` : pr.checks === 'red' ? `✗ ${t('shell.prRed')}` : pr.checks === 'pending' ? `⏳ ${t('shell.prPending')}` : t('shell.prNone')}</span>
              {pr.draft && <span className="px-1.5 py-px rounded-full border border-amber-500/50 text-amber-300 bg-amber-500/10 text-[9px] font-mono">{t('shell.prDraft')}</span>}
            </div>
            <div className="truncate text-[11px] text-gray-300" title={pr.title}>{pr.title}</div>
            <div className="flex items-center gap-1 flex-wrap text-[9px] font-mono text-gray-500">
              {(pr.areas || []).map(a => (
                <span key={a} className="px-1.5 py-px rounded-full border border-cyan-500/40 text-cyan-300 bg-cyan-500/10">{t(`shell.area.${a}`)}</span>
              ))}
              {pr.created_at && <span>{t('shell.prCreated')} {pr.created_at.slice(0, 10)}</span>}
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-1">
            <button
              type="button"
              data-testid={`um-apply-pr-${pr.number}`}
              disabled={disabled || mergeBusy !== null}
              onClick={e => { e.stopPropagation(); void pourPr(pr.number); }}
              className="shrink-0 rounded-md border border-sky-400/60 bg-sky-400/10 px-2 py-0.5 text-[10px] font-bold text-sky-300 hover:bg-sky-400/20 disabled:opacity-40"
            >
              {mergeBusy === pr.number ? '…' : 'Залить'}
            </button>
            {conflictFor === pr.number && (
              <button
                type="button"
                data-testid={`um-resolve-pr-${pr.number}`}
                title="Открыть окно разрешения конфликта (ADR-17)"
                onClick={e => { e.stopPropagation(); setConflictFor(pr.number); }}
                className="shrink-0 whitespace-nowrap rounded-md border border-red-400/60 bg-red-400/10 px-2 py-0.5 text-[10px] font-bold text-red-300 hover:bg-red-400/20"
              >
                <WarningIcon /> конфликт
              </button>
            )}
            <button
              type="button"
              data-testid={`um-update-pr-${pr.number}`}
              title={t('um.updateBranchTitle')}
              disabled={disabled || mergeBusy !== null}
              onClick={e => { e.stopPropagation(); void refreshPr(pr.number); }}
              className="shrink-0 whitespace-nowrap rounded-md border border-cyan-500/60 bg-cyan-500/10 px-2 py-0.5 text-[10px] font-bold text-cyan-300 hover:bg-cyan-500/20 disabled:opacity-40"
            >
              {mergeBusy === pr.number ? '…' : `⟳ ${t('um.updateBranch')}`}
            </button>
            <button
              type="button"
              data-testid={`um-go-pr-${pr.number}`}
              title={t('um.goAgentTitle')}
              disabled={disabled || mergeBusy !== null}
              onClick={e => { e.stopPropagation(); void goPr(pr.number); }}
              className="shrink-0 whitespace-nowrap rounded-md border border-emerald-500/60 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-bold text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-40"
            >
              {mergeBusy === pr.number ? '…' : `▶ ${t('um.goAgent')}`}
            </button>
          </div>
        </div>
      ))}
      {mergeMsg && <p role="status" data-testid="um-merge-msg" className={`mt-2 text-[11px] font-mono ${mergeMsg.startsWith('✓') ? 'text-emerald-300' : 'text-red-300'}`}>{mergeMsg}</p>}
    </div>
  );

  const mergedList = (
    <div className="space-y-1 max-h-48 overflow-y-auto" data-testid="um-merged-list">
      {merged.length === 0 && <div className="text-[11px] text-gray-500">Нет залитых PR</div>}
      {merged.map(m => (
        <div key={m.sha || m.number} className="flex items-center justify-between gap-2 rounded-lg border border-gray-800 bg-gray-900/60 px-2 py-1.5">
          <div className="min-w-0">
            <div className="font-mono text-[11px] text-emerald-300">PR #{m.number}</div>
            <div className="truncate text-[11px] text-gray-300" title={m.subject}>{m.subject}</div>
          </div>
          <span
            title={m.applied === true ? 'применён локально' : m.applied === false ? 'ещё не применён локально' : '?'}
            className={`inline-flex items-center justify-center w-4 h-4 rounded-full border text-[9px] font-bold shrink-0 ${
              m.applied === true ? 'border-emerald-500/50 text-emerald-300 bg-emerald-500/10'
              : m.applied === false ? 'border-gray-700 text-gray-500 bg-gray-800'
              : 'border-amber-500/50 text-amber-300 bg-amber-500/10'
            }`}
          >{m.applied === true ? '✓' : ''}</span>
        </div>
      ))}
    </div>
  );

  const cardShell = (
    key: 'commits' | 'prs' | 'merged',
    testId: string,
    title: string,
    count: number,
    accent: string,
    border: string,
    children: React.ReactNode,
  ) => (
    <div
      role="button"
      tabIndex={0}
      data-testid={testId}
      onClick={() => toggle(key)}
      onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle(key); } }}
      aria-expanded={open[key]}
      className={`flex h-full cursor-pointer flex-col rounded-xl border bg-gray-950/60 p-3 text-left transition-colors ${
        open[key] ? border : 'border-gray-800 hover:border-gray-600'
      }`}
    >
      <div className="flex items-center justify-between gap-1">
        <span className={`text-[10px] font-bold uppercase tracking-wider ${accent}`}>{title}</span>
        <span className={`${accent} text-[10px] transition-transform ${open[key] ? 'rotate-90' : ''}`}>▸</span>
      </div>
      <div className={`mt-1 text-2xl font-bold ${accent}`}>{count}</div>
      {open[key] && <div className="mt-2 min-h-0 flex-1">{children}</div>}
    </div>
  );

  const branchesRow = (b: BranchRow) => (
    <>
      {vis(prefs, 'master', 'branchPr') && (
        <td className="py-1.5 pr-2 font-mono text-[11px] text-gray-200 whitespace-nowrap">
          {b.pr ? (
            <a href={`https://github.com/dreamkinRU/drmAIcu/pull/${b.pr}`} target="_blank" rel="noopener noreferrer" className="text-sky-300 hover:underline font-bold">#{b.pr}</a>
          ) : '—'}
        </td>
      )}
      {vis(prefs, 'master', 'branchAhead') && <td className="py-1.5 pr-2 font-mono text-[11px] text-amber-300 whitespace-nowrap">{b.ahead ?? 0}</td>}
      {vis(prefs, 'master', 'branchName') && <td className="py-1.5 pr-2 font-mono text-[11px] text-gray-400 truncate" title={b.branch}>{b.branch}</td>}
      {vis(prefs, 'master', 'branchStatus') && (
        <td className="py-1.5 pr-2 whitespace-nowrap">
          <span className={`text-[9px] font-mono px-1.5 py-0.5 rounded-full border ${STATUS_STYLE[b.status ?? 'none'] ?? STATUS_STYLE.none}`}>{statusLabel(b.status)}</span>
        </td>
      )}
      {vis(prefs, 'master', 'branchAction') && (
        <td className="py-1.5 whitespace-nowrap">
          {b.pr ? (
            <a
              href={`https://github.com/dreamkinRU/drmAIcu/pull/${b.pr}`}
              target="_blank"
              rel="noopener noreferrer"
              className="rounded-md border border-sky-400/60 bg-sky-400/10 px-2 py-0.5 text-[10px] font-bold text-sky-300 hover:bg-sky-400/20"
            >
              {t('um.openPr')}
            </a>
          ) : b.status === 'merged' || b.status === 'none' ? (
            <button
              type="button"
              data-testid={`um-del-branch-${b.branch}`}
              disabled={disabled}
              onClick={() => void deleteBranch(b.branch)}
              className="rounded-md border border-red-500/50 bg-red-500/10 px-2 py-0.5 text-[10px] font-bold text-red-300 hover:bg-red-500/20 disabled:opacity-40"
            >
              {t('um.delBranch')}
            </button>
          ) : null}
        </td>
      )}
    </>
  );

  const branchesBlock = skins.branches === 'table' ? (
    <div className="overflow-x-auto" data-testid="um-branches-table">
      <table className="w-full table-fixed text-left">
        <thead>
          <tr className="text-[10px] uppercase tracking-wider text-gray-500">
            {vis(prefs, 'master', 'branchPr') && <th className="pb-1.5 pr-2 font-bold">{t('um.colPr')}</th>}
            {vis(prefs, 'master', 'branchAhead') && <th className="pb-1.5 pr-2 font-bold">{t('um.colAhead')}</th>}
            {vis(prefs, 'master', 'branchName') && <th className="w-[220px] pb-1.5 pr-2 font-bold">{t('um.colBranch')}</th>}
            {vis(prefs, 'master', 'branchStatus') && <th className="pb-1.5 pr-2 font-bold">{t('um.colStatus')}</th>}
            {vis(prefs, 'master', 'branchAction') && <th className="pb-1.5 font-bold">{t('um.colAction')}</th>}
          </tr>
        </thead>
        <tbody>
          {branches.map(b => <tr key={b.branch} className="border-t border-gray-800/70">{branchesRow(b)}</tr>)}
        </tbody>
      </table>
    </div>
  ) : skins.branches === 'cards' ? (
    <div className="grid grid-cols-1 md:grid-cols-2 gap-2" data-testid="um-branches-cards">
      {branches.map(b => (
        <div key={b.branch} className="rounded-lg border border-gray-800 bg-gray-900/60 px-2 py-1.5 flex items-center justify-between gap-2">
          <div className="min-w-0">
            <div className="font-mono text-[11px] text-gray-200 truncate" title={b.branch}>{b.branch}</div>
            <div className="text-[10px] text-gray-500 font-mono">PR {b.pr ? `#${b.pr}` : '—'} · {b.ahead ?? 0} коммитов вне main</div>
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
            <span className={`text-[9px] font-mono px-1.5 py-0.5 rounded-full border ${STATUS_STYLE[b.status ?? 'none'] ?? STATUS_STYLE.none}`}>{statusLabel(b.status)}</span>
            {b.pr ? (
              <a href={`https://github.com/dreamkinRU/drmAIcu/pull/${b.pr}`} target="_blank" rel="noopener noreferrer" className="text-[10px] font-bold text-sky-300 hover:underline">{t('um.openPr')}</a>
            ) : (
              <button type="button" data-testid={`um-del-branch-${b.branch}`} disabled={disabled} onClick={() => void deleteBranch(b.branch)} className="text-[10px] font-bold text-red-300 hover:underline disabled:opacity-40">{t('um.delBranch')}</button>
            )}
          </div>
        </div>
      ))}
    </div>
  ) : (
    <div className="space-y-0.5 font-mono text-[11px]" data-testid="um-branches-compact">
      {branches.map(b => (
        <div key={b.branch} className="flex items-center justify-between gap-2 border-b border-gray-800/60 py-1">
          <span className="text-gray-300 truncate" title={b.branch}>{b.branch}</span>
          <span className="text-gray-500 whitespace-nowrap">PR {b.pr ? `#${b.pr}` : '—'} · {b.ahead ?? 0} комм.</span>
          <span className={`text-[9px] px-1.5 py-px rounded-full border ${STATUS_STYLE[b.status ?? 'none'] ?? STATUS_STYLE.none}`}>{statusLabel(b.status)}</span>
        </div>
      ))}
    </div>
  );

  const processesBlock = skins.processes === 'chips' ? (
    <div className="flex flex-wrap gap-1.5" data-testid="um-processes-list">
      {processes.length === 0 && <div className="text-[11px] text-gray-500">{t('um.noProcesses')}</div>}
      {processes.map(p => (
        <span key={p.pid} className="rounded-md border border-gray-800 bg-gray-900/60 px-2 py-1 text-[10px] font-mono text-emerald-300" title={`${p.name} · pid ${p.pid}${p.port ? ` · порт ${p.port}` : ''} · ${fmtUptime(p.uptime_seconds)} · CPU ${p.cpu_percent ?? '—'}% · RAM ${p.ram_mb ?? '—'} МБ`}>
          {p.name} · {p.pid}{p.port ? `:${p.port}` : ''}
        </span>
      ))}
    </div>
  ) : skins.processes === 'table' ? (
    <div className="overflow-x-auto" data-testid="um-processes-list">
      <table className="w-full text-left">
        <thead>
          <tr className="text-[10px] uppercase tracking-wider text-gray-500">
            <th className="pb-1 pr-2 font-bold">процесс</th>
            <th className="pb-1 pr-2 font-bold">pid</th>
            <th className="pb-1 pr-2 font-bold">порт</th>
            <th className="pb-1 pr-2 font-bold">аптайм</th>
            <th className="pb-1 pr-2 font-bold">CPU</th>
            <th className="pb-1 font-bold">RAM</th>
          </tr>
        </thead>
        <tbody>
          {processes.map(p => (
            <tr key={p.pid} className="border-t border-gray-800/70 text-[11px] font-mono">
              <td className="py-1 pr-2 text-emerald-300">{p.name}</td>
              <td className="py-1 pr-2 text-gray-300">{p.pid}</td>
              <td className="py-1 pr-2 text-gray-400">{p.port ?? '—'}</td>
              <td className="py-1 pr-2 text-gray-400">{fmtUptime(p.uptime_seconds)}</td>
              <td className="py-1 pr-2 text-gray-400">{p.cpu_percent ?? '—'}%</td>
              <td className="py-1 text-gray-400">{p.ram_mb ?? '—'} МБ</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  ) : (
    <div className="space-y-1 max-h-48 overflow-y-auto" data-testid="um-processes-list">
      {processes.length === 0 && <div className="text-[11px] text-gray-500">{t('um.noProcesses')}</div>}
      {processes.map(p => (
        <div key={p.pid} className="flex items-center justify-between gap-2 rounded-lg border border-gray-800 bg-gray-900/60 px-2 py-1.5">
          <div className="min-w-0">
            <div className="font-mono text-[11px] text-emerald-300">
              {p.name} · pid {p.pid}{p.port ? ` · ${t('um.port')} ${p.port}` : ''}
            </div>
            <div className="text-[11px] text-gray-400 font-mono">
              ⏱ {fmtUptime(p.uptime_seconds)} · CPU {p.cpu_percent ?? '—'}% · RAM {p.ram_mb ?? '—'} МБ
            </div>
          </div>
        </div>
      ))}
    </div>
  );

  return (
    <>
    <section data-testid="update-master-panel" className="rounded-2xl border border-gray-800 bg-gray-900/60 p-4 space-y-4">
      {restartPending && (
        <div role="alert" data-testid="um-restart-pending" className="rounded-xl border border-cyan-500/50 bg-cyan-500/10 px-3 py-2 flex items-center justify-between gap-2 flex-wrap">
          <div className="min-w-0">
            <b className="text-xs font-bold text-cyan-300">Требуется перезапуск API</b>
            <div className="text-[11px] text-cyan-200/80">Перезапуск утверждён — watchdog перезапускает Core/UI (в его консоли: «restart requested by flag»). На Windows без прав администратора сначала подтвердите UAC-окно launcher. Страница обновится сама после перезапуска.</div>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              data-testid="um-restart-now"
              onClick={onRestart}
              disabled={disabled}
              className="px-3 py-1.5 rounded-lg text-xs font-bold border border-cyan-500/60 bg-cyan-500/10 text-cyan-300 hover:bg-cyan-500/20 disabled:opacity-40 whitespace-nowrap"
            >
              {restarting ? '…' : 'Перезапустить сейчас'}
            </button>
            <button
              type="button"
              data-testid="um-reload-page"
              onClick={() => window.location.reload()}
              className="px-3 py-1.5 rounded-lg text-xs font-bold border border-gray-600 bg-gray-800 text-gray-300 hover:border-cyan-500/60 hover:text-cyan-300 whitespace-nowrap"
            >
              Обновить страницу
            </button>
          </div>
        </div>
      )}

      {skins.cards === 'row3' && (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
          <EditWrap group="master" k="commits" className="h-full">{cardShell('commits', 'um-card-commits', 'Коммиты на GitHub', commitCount, 'text-amber-300', 'border-amber-400/70', commitsList)}</EditWrap>
          <EditWrap group="master" k="prs" className="h-full">{cardShell('prs', 'um-card-prs', 'PR открыты', prs.length, 'text-sky-300', 'border-sky-400/70', prsList)}</EditWrap>
          <EditWrap group="master" k="merged" className="h-full">{cardShell('merged', 'um-card-merged', t('um.mergedPrs'), merged.length, 'text-emerald-300', 'border-emerald-400/70', mergedList)}</EditWrap>
        </div>
      )}
      {skins.cards === 'stats' && (
        <div className="space-y-2">
          <div className="grid grid-cols-3 gap-2">
            {(
              [
                ['commits', 'um-card-commits', 'Коммиты', commitCount, 'text-amber-300', 'border-amber-400/70'],
                ['prs', 'um-card-prs', 'PR открыты', prs.length, 'text-sky-300', 'border-sky-400/70'],
                ['merged', 'um-card-merged', t('um.mergedPrs'), merged.length, 'text-emerald-300', 'border-emerald-400/70'],
              ] as const
            ).map(([key, testId, title, count, accent, border]) => (
              <EditWrap key={key} group="master" k={key}><button
                key={key}
                type="button"
                data-testid={testId}
                onClick={() => toggle(key)}
                className={`rounded-xl border bg-gray-950/60 px-3 py-2 text-left ${open[key] ? border : 'border-gray-800 hover:border-gray-600'}`}
              >
                <div className={`text-[10px] font-bold uppercase tracking-wider ${accent}`}>{title}</div>
                <div className={`text-xl font-bold ${accent}`}>{count}</div>
              </button></EditWrap>
            ))}
          </div>
          {open.commits && commitsList}
          {open.prs && prsList}
          {open.merged && mergedList}
        </div>
      )}
      {skins.cards === 'split' && (
        <div className="flex flex-col md:flex-row gap-2 items-start">
          <div className="w-full md:w-56 shrink-0 space-y-2">
            {(
              [
                ['commits', 'um-card-commits', 'Коммиты', commitCount, 'text-amber-300', 'border-amber-400/70'],
                ['prs', 'um-card-prs', 'PR открыты', prs.length, 'text-sky-300', 'border-sky-400/70'],
                ['merged', 'um-card-merged', t('um.mergedPrs'), merged.length, 'text-emerald-300', 'border-emerald-400/70'],
              ] as const
            ).map(([key, testId, title, count, accent, border]) => (
              <EditWrap key={key} group="master" k={key}><button
                key={key}
                type="button"
                data-testid={testId}
                onClick={() => toggle(key)}
                className={`w-full rounded-xl border bg-gray-950/60 px-3 py-2 text-left ${open[key] ? border : 'border-gray-800 hover:border-gray-600'}`}
              >
                <div className={`text-[10px] font-bold uppercase tracking-wider ${accent}`}>{title}</div>
                <div className={`text-lg font-bold ${accent}`}>{count}</div>
              </button></EditWrap>
            ))}
          </div>
          <div className="flex-1 min-w-0 w-full rounded-xl border border-gray-800 bg-gray-950/60 p-3">
            {open.commits && commitsList}
            {open.prs && prsList}
            {open.merged && mergedList}
            {!open.commits && !open.prs && !open.merged && <div className="text-[11px] text-gray-500">Выберите блок слева</div>}
          </div>
        </div>
      )}

      <EditWrap group="master" k="branches">
        <div className="rounded-xl border border-gray-800 bg-gray-950/60 p-3" data-testid="um-branches">
          <div className="text-[10px] font-bold uppercase tracking-wider text-fuchsia-300 mb-2">{t('um.branches')} · {branches.length}</div>
          {branches.length === 0 ? <div className="text-[11px] text-gray-500">{t('um.noBranches')}</div> : branchesBlock}
        </div>
      </EditWrap>

      <EditWrap group="master" k="processes">{skins.processes === 'accordion' ? (
        <div
          role="button"
          tabIndex={0}
          data-testid="um-card-processes"
          onClick={() => toggle('processes')}
          onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle('processes'); } }}
          aria-expanded={open.processes}
          className={`w-full cursor-pointer rounded-xl border bg-gray-950/60 p-3 text-left transition-colors ${
            open.processes ? 'border-emerald-400/70' : 'border-gray-800 hover:border-emerald-400/40'
          }`}
        >
          <div className="flex items-center justify-between gap-1">
            <span className="text-[10px] font-bold uppercase tracking-wider text-emerald-300">{t('um.processes')}</span>
            <span className="flex items-center gap-1">
              <DiagnoseButton />
              <span className={`text-emerald-300 text-[10px] transition-transform ${open.processes ? 'rotate-90' : ''}`}>▸</span>
            </span>
          </div>
          <div className="mt-1 text-2xl font-bold text-emerald-300">{processes.length}</div>
          {open.processes && <div className="mt-2">{processesBlock}</div>}
        </div>
      ) : (
        <div className="rounded-xl border border-gray-800 bg-gray-950/60 p-3">
          <div className="flex items-center justify-between mb-2">
            <span className="text-[10px] font-bold uppercase tracking-wider text-emerald-300">{t('um.processes')} · {processes.length}</span>
            <DiagnoseButton />
          </div>
          {processesBlock}
        </div>
      )}</EditWrap>

      <EditWrap group="master" k="progress">{busy && (
        <div data-testid="um-progress">
          <div className="mb-1 flex items-center justify-between gap-2">
            <span className="text-[11px] text-gray-400">{activity || 'Применение обновлений…'}</span>
            <span className="font-mono text-[11px] text-gray-500">{percent}%</span>
          </div>
          <div role="progressbar" aria-busy={busy} aria-label={activity || 'Применение обновлений'} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent} className="h-2 overflow-hidden rounded bg-gray-800">
            <div
              className="h-full rounded bg-emerald-400 transition-all"
              style={{ width: `${Math.max(percent, 8)}%` }}
            />
          </div>
        </div>
      )}</EditWrap>

      <EditWrap group="master" k="actions"><div className="flex flex-wrap items-center gap-2" data-testid="um-actions">
        <button
          type="button"
          data-testid="um-apply-all"
          onClick={onApply}
          disabled={disabled || !canApply}
          className="rounded-lg bg-emerald-500/20 border border-emerald-500/60 px-3 py-1.5 text-xs font-bold text-emerald-300 hover:bg-emerald-500/30 disabled:opacity-40"
        >
          {busy ? '…' : 'Закоммитить и смержить всё'}
        </button>
        {canRecover && (
          <button
            type="button"
            data-testid="um-recover"
            onClick={onRecover}
            disabled={disabled}
            className="rounded-lg border border-red-500/60 bg-red-500/10 px-3 py-1.5 text-xs font-bold text-red-200 hover:bg-red-500/20 disabled:opacity-40"
          >
            Восстановить
          </button>
        )}
      </div></EditWrap>
    </section>
    {conflictFor !== null && (
      <ConflictResolverModal
        number={conflictFor}
        onClose={() => setConflictFor(null)}
        onResolved={() => { setMergeMsg('✓ резолюция конфликта запушена в ветку PR — CI перезапущен'); setConflictFor(null); }}
      />
    )}
    </>
  );
}
