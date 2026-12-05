import { useState } from 'react';
import type { UpdateVersions } from '../../types';
import type { UpdateStepView } from '../tabs/updatePresentation';

interface AccordionState { commits: boolean; prs: boolean }

const shortSha = (sha?: string | null) => (sha ? sha.slice(0, 7) : '—');

export default function UpdateMasterPanel({
  versions,
  busy,
  restarting,
  activity,
  steps,
  upToDate,
  canApply,
  canRecover,
  onApply,
  onCheck,
  onRecover,
  onRestart,
}: {
  versions: UpdateVersions | null;
  busy: boolean;
  restarting: boolean;
  activity: string;
  steps: UpdateStepView[];
  upToDate: boolean;
  canApply: boolean;
  canRecover: boolean;
  onApply: () => void;
  onCheck: () => void;
  onRecover: () => void;
  onRestart: () => void;
}) {
  const [open, setOpen] = useState<AccordionState>({ commits: true, prs: true });
  const commits = versions?.behind?.commits ?? [];
  const commitCount = versions?.behind?.count ?? commits.length;
  const prs = versions?.merged_prs ?? [];
  const disabled = busy || restarting;
  const doneSteps = steps.filter(s => s.state === 'done').length;
  const percent = busy && steps.length > 0 ? Math.round((doneSteps / steps.length) * 100) : upToDate ? 100 : 0;
  const barLabel = busy ? (activity || 'Применение обновлений…') : upToDate ? 'Синхронизировано' : 'Нет активной операции';

  const toggle = (key: keyof AccordionState) => setOpen(prev => ({ ...prev, [key]: !prev[key] }));

  return (
    <section data-testid="update-master-panel" className="rounded-2xl border border-gray-800 bg-gray-900/60 p-4 space-y-4">
      <div className="grid grid-cols-1 md:grid-cols-2 gap-2 items-start">
        <button
          type="button"
          data-testid="um-card-commits"
          onClick={() => toggle('commits')}
          aria-expanded={open.commits}
          className={`rounded-xl border bg-gray-950/60 p-3 text-left transition-colors ${
            open.commits ? 'border-amber-400/70' : 'border-gray-800 hover:border-amber-400/40'
          }`}
        >
          <div className="flex items-center justify-between gap-1">
            <span className="text-[10px] font-bold uppercase tracking-wider text-amber-300">Коммиты на GitHub</span>
            <span className={`text-amber-300 text-[10px] transition-transform ${open.commits ? 'rotate-90' : ''}`}>▸</span>
          </div>
          <div className="mt-1 text-2xl font-bold text-amber-300">{commitCount}</div>
          {open.commits && (
            <div className="mt-2 space-y-1 max-h-48 overflow-y-auto" data-testid="um-commits-list">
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
          )}
        </button>

        <button
          type="button"
          data-testid="um-card-prs"
          onClick={() => toggle('prs')}
          aria-expanded={open.prs}
          className={`rounded-xl border bg-gray-950/60 p-3 text-left transition-colors ${
            open.prs ? 'border-sky-400/70' : 'border-gray-800 hover:border-sky-400/40'
          }`}
        >
          <div className="flex items-center justify-between gap-1">
            <span className="text-[10px] font-bold uppercase tracking-wider text-sky-300">PR смержено</span>
            <span className={`text-sky-300 text-[10px] transition-transform ${open.prs ? 'rotate-90' : ''}`}>▸</span>
          </div>
          <div className="mt-1 text-2xl font-bold text-sky-300">{prs.length}</div>
          {open.prs && (
            <div className="mt-2 space-y-1 max-h-48 overflow-y-auto" data-testid="um-prs-list">
              {prs.length === 0 && <div className="text-[11px] text-gray-500">Нет смерженных PR</div>}
              {prs.map(m => (
                <div key={m.sha || m.number} className="flex items-center justify-between gap-2 rounded-lg border border-gray-800 bg-gray-900/60 px-2 py-1.5">
                  <div className="min-w-0">
                    <div className="font-mono text-[11px] text-sky-300">PR #{m.number ?? '—'} · {shortSha(m.sha)}</div>
                    <div className="truncate text-[11px] text-gray-300" title={m.subject}>{m.subject ?? '—'}</div>
                  </div>
                  {m.applied === true ? (
                    <span className="shrink-0 rounded-md border border-emerald-400/60 bg-emerald-400/10 px-2 py-0.5 text-[10px] font-bold text-emerald-300">Залито ✓</span>
                  ) : (
                    <button
                      type="button"
                      data-testid={`um-apply-pr-${m.number ?? 'x'}`}
                      disabled={disabled || !canApply}
                      onClick={e => { e.stopPropagation(); onApply(); }}
                      className="shrink-0 rounded-md border border-sky-400/60 bg-sky-400/10 px-2 py-0.5 text-[10px] font-bold text-sky-300 hover:bg-sky-400/20 disabled:opacity-40"
                    >
                      Залить
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </button>

      </div>

      <div data-testid="um-progress">
        <div className="mb-1 flex items-center justify-between gap-2">
          <span className="text-[11px] text-gray-400">{barLabel}</span>
          <span className="font-mono text-[11px] text-gray-500">{percent}%</span>
        </div>
        <div role="progressbar" aria-busy={busy} aria-label={barLabel} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent} className="h-2 overflow-hidden rounded bg-gray-800">
          <div
            className={`h-full rounded transition-all ${busy ? 'bg-emerald-400' : upToDate ? 'bg-emerald-500/70' : 'bg-gray-700'}`}
            style={{ width: `${Math.max(percent, busy ? 8 : 0)}%` }}
          />
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2" data-testid="um-actions">
        <button
          type="button"
          data-testid="um-apply-all"
          onClick={onApply}
          disabled={disabled || !canApply}
          className="rounded-lg bg-emerald-500/20 border border-emerald-500/60 px-3 py-1.5 text-xs font-bold text-emerald-300 hover:bg-emerald-500/30 disabled:opacity-40"
        >
          {busy ? '…' : 'Обновить сейчас'}
        </button>
        <button
          type="button"
          data-testid="um-check"
          onClick={onCheck}
          disabled={disabled}
          className="rounded-lg border border-gray-700 bg-gray-800/60 px-3 py-1.5 text-xs font-bold text-gray-300 hover:border-cyan-500/60 hover:text-cyan-300 disabled:opacity-40"
        >
          Проверить обновления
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
        <button
          type="button"
          data-testid="um-restart"
          onClick={onRestart}
          disabled={disabled || restarting}
          className="rounded-lg border border-cyan-500/60 bg-cyan-500/10 px-3 py-1.5 text-xs font-bold text-cyan-300 hover:bg-cyan-500/20 disabled:opacity-40"
        >
          {restarting ? '…' : 'Перезапуск'}
        </button>
      </div>
    </section>
  );
}
