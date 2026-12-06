import { useState } from 'react';
import type { UpdateVersions } from '../../types';
import { mergePr } from '../../services/api';
import { useSystemResources } from '../../hooks/useSystemResources';
import { t } from '../../i18n';

interface AccordionState { commits: boolean; prs: boolean; processes: boolean }

const shortSha = (sha?: string | null) => (sha ? sha.slice(0, 7) : '—');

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
}) {
  const [open, setOpen] = useState<AccordionState>({ commits: true, prs: true, processes: false });
  const { data: resources } = useSystemResources();
  const processes = resources?.processes ?? [];
  const commits = versions?.behind?.commits ?? [];
  const commitCount = versions?.behind?.count ?? commits.length;
  const prs = versions?.open_prs ?? [];
  const disabled = busy || restarting;
  const doneSteps = steps.filter(s => s.state === 'done').length;
  const percent = busy && steps.length > 0 ? Math.round((doneSteps / steps.length) * 100) : 0;

  const toggle = (key: keyof AccordionState) => setOpen(prev => ({ ...prev, [key]: !prev[key] }));

  const [mergeBusy, setMergeBusy] = useState<number | null>(null);
  const [mergeMsg, setMergeMsg] = useState('');
  const pourPr = async (number: number, force = false) => {
    if (mergeBusy !== null) return;
    setMergeBusy(number);
    setMergeMsg('');
    const res = await mergePr(number, force);  // POST /api/updates/merge-pr {number, force}
    setMergeBusy(null);
    setMergeMsg(
      res?.success
        ? `\u2713 #${res.number} ${res.forced ? '\u0437\u0430\u043b\u0438\u0442 \u0432 main \u0431\u0435\u0437 \u043f\u0440\u043e\u0432\u0435\u0440\u043e\u043a' : (res.note || '\u0432 main')}`
        : res
          ? `\u2717 ${res.error || 'merge failed'}${res.code ? ` [${res.code}]` : ''}`
          : '\u2717 нет ответа от API (сеть/прокси)'
    );
  };

  return (
    <section data-testid="update-master-panel" className="rounded-2xl border border-gray-800 bg-gray-900/60 p-4 space-y-4">
      {restartPending && (
        <div role="alert" data-testid="um-restart-pending" className="rounded-xl border border-cyan-500/50 bg-cyan-500/10 px-3 py-2 flex items-center justify-between gap-2 flex-wrap">
          <div className="min-w-0">
            <b className="text-xs font-bold text-cyan-300">Требуется перезапуск API</b>
            <div className="text-[11px] text-cyan-200/80">Перезапуск уже запрошен — watchdog перезапускает Core/UI (в его консоли: «restart requested by flag»). На Windows без прав админа сначала подтвердите UAC-окно launcher. Страница обновится сама после перезапуска.</div>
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
            <span className="text-[10px] font-bold uppercase tracking-wider text-sky-300">PR открыты</span>
            <span className={`text-sky-300 text-[10px] transition-transform ${open.prs ? 'rotate-90' : ''}`}>▸</span>
          </div>
          <div className="mt-1 text-2xl font-bold text-sky-300">{prs.length}</div>
          {open.prs && (
            <div className="mt-2 space-y-1 max-h-48 overflow-y-auto" data-testid="um-prs-list">
              {prs.length === 0 && <div className="text-[11px] text-gray-500">Нет открытых PR</div>}
              {prs.map(pr => (
                <div key={pr.number} className="flex items-center justify-between gap-2 rounded-lg border border-gray-800 bg-gray-900/60 px-2 py-1.5">
                  <div className="min-w-0">
                    <div className="font-mono text-[11px] text-sky-300">PR #{pr.number}</div>
                    <div className="truncate text-[11px] text-gray-300" title={pr.title}>{pr.title}</div>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                      <button
                        type="button"
                        data-testid={`um-apply-pr-${pr.number}`}
                        disabled={disabled || mergeBusy !== null}
                        onClick={e => { e.stopPropagation(); void pourPr(pr.number); }}
                        className="shrink-0 rounded-md border border-sky-400/60 bg-sky-400/10 px-2 py-0.5 text-[10px] font-bold text-sky-300 hover:bg-sky-400/20 disabled:opacity-40"
                      >
                        {mergeBusy === pr.number ? '…' : '\u0417\u0430\u043b\u0438\u0442\u044c'}
                      </button>
                      {pr.checks !== 'green' && pr.checks !== 'none' && (
                        <button
                          type="button"
                          data-testid={`um-force-pr-${pr.number}`}
                          title="Слить в main несмотря на красный/ожидающий CI"
                          disabled={disabled || mergeBusy !== null}
                          onClick={e => { e.stopPropagation(); void pourPr(pr.number, true); }}
                          className="shrink-0 whitespace-nowrap rounded-md border border-amber-400/60 bg-amber-400/10 px-2 py-0.5 text-[10px] font-bold text-amber-300 hover:bg-amber-400/20 disabled:opacity-40"
                        >
                          {mergeBusy === pr.number ? '…' : '\u0417\u0430\u043b\u0438\u0442\u044c \u0431\u0435\u0437 \u043f\u0440\u043e\u0432\u0435\u0440\u043e\u043a'}
                        </button>
                      )}
                  </div>
                </div>
              ))}
            </div>
          )}
          {mergeMsg && <p role="status" data-testid="um-merge-msg" className={`mt-2 text-[11px] font-mono ${mergeMsg.startsWith('\u2713') ? 'text-emerald-300' : 'text-red-300'}`}>{mergeMsg}</p>}
        </button>
      </div>

      {busy && (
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
      )}

      <button
        type="button"
        data-testid="um-card-processes"
        onClick={() => toggle('processes')}
        aria-expanded={open.processes}
        className={`w-full rounded-xl border bg-gray-950/60 p-3 text-left transition-colors ${
          open.processes ? 'border-emerald-400/70' : 'border-gray-800 hover:border-emerald-400/40'
        }`}
      >
        <div className="flex items-center justify-between gap-1">
          <span className="text-[10px] font-bold uppercase tracking-wider text-emerald-300">{t('um.processes')}</span>
          <span className={`text-emerald-300 text-[10px] transition-transform ${open.processes ? 'rotate-90' : ''}`}>▸</span>
        </div>
        <div className="mt-1 text-2xl font-bold text-emerald-300">{processes.length}</div>
        {open.processes && (
          <div className="mt-2 space-y-1 max-h-48 overflow-y-auto" data-testid="um-processes-list">
            {processes.length === 0 && <div className="text-[11px] text-gray-500">{t('um.noProcesses')}</div>}
            {processes.map(p => (
              <div key={p.pid} className="flex items-center justify-between gap-2 rounded-lg border border-gray-800 bg-gray-900/60 px-2 py-1.5">
                <div className="min-w-0">
                  <div className="font-mono text-[11px] text-emerald-300">
                    {p.name} · pid {p.pid}{p.port ? ` · ${t('um.port')} ${p.port}` : ''}
                  </div>
                  <div className="text-[11px] text-gray-400 font-mono">
                    ⏱ {Math.floor(p.uptime_seconds / 60)}m {Math.floor(p.uptime_seconds % 60)}s
                    {' · '}CPU {p.cpu_percent ?? '—'}%
                    {' · '}RAM {p.ram_mb ?? '—'} МБ
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </button>

      <div className="flex flex-wrap items-center gap-2" data-testid="um-actions">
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
      </div>
    </section>
  );
}
