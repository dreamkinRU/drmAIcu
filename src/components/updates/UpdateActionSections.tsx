import type { UpdateJournal } from '../../types';
import { blockerHint, formatBytes } from '../tabs/updatePresentation';
import { EnvironmentStepList } from './UpdateJournalPanel';
import Metric from './Metric';

export default function UpdateActionSections({
  journal,
  state,
  busy,
  restarting,
  canCheck,
  canApply,
  confirmed,
  setConfirmed,
  upToDate,
  environmentRepair,
  canPrepare,
  canRecover,
  onRun,
  onRestart,
  onRecoverManual,
}: {
  journal: UpdateJournal | null;
  state: string;
  busy: boolean;
  restarting: boolean;
  canCheck: boolean;
  canApply: boolean;
  confirmed: boolean;
  setConfirmed: (value: boolean) => void;
  upToDate: boolean;
  environmentRepair: boolean;
  canPrepare: boolean;
  canRecover: boolean;
  onRun: (path: string, operationId?: string, manualConfirmation?: boolean) => void;
  onRestart: () => void;
  onRecoverManual: () => void;
}) {
  const blockers = journal?.blockers || [];
  const idle = !busy && !restarting && (state === 'IDLE' || state === 'COMPLETED');
  if (idle) {
    return (
      <section className="rounded-xl border border-gray-800 bg-gray-900/60 px-4 py-2.5 flex items-center gap-3 flex-wrap">
        <span className="text-xs font-mono text-gray-500">Действия · автопроверка каждые 10с</span>
        <button disabled={!canCheck || busy || restarting} onClick={() => onRun('/api/updates/check')} className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-cyan-500/15 border border-cyan-400/50 text-cyan-200 hover:bg-cyan-500/25 disabled:opacity-40 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400">
          Проверить обновления
        </button>
      </section>
    );
  }
  return (
    <>
      <section className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
        <div className="flex items-center gap-2">
          <span className="text-cyan-300 font-bold">01</span>
          <h3 className="font-bold text-white">Проверить обновления и построить план</h3>
        </div>
        <p className="text-sm text-gray-400">Выполняется fetch официального репозитория, анализ входящих коммитов и локальных изменений. Рабочие файлы не изменяются.</p>
        <button disabled={!canCheck || busy || restarting} onClick={() => onRun('/api/updates/check')} className="px-4 py-2 rounded-lg text-sm font-semibold bg-cyan-500/15 border border-cyan-400/50 text-cyan-200 hover:bg-cyan-500/25 disabled:opacity-40 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400">
          {busy ? 'Проверка…' : 'Проверить обновления'}
        </button>
        {journal && (
          <div className="grid grid-cols-2 md:grid-cols-4 gap-2 text-sm">
            <Metric label="Ветка" value={journal.branch || '—'} />
            <Metric label="Локальных коммитов" value={String(journal.ahead ?? '—')} />
            <Metric label="Входящих коммитов" value={String(journal.behind ?? '—')} />
            <Metric label="Локальных файлов" value={String(journal.local_files?.length ?? 0)} />
          </div>
        )}
        {journal?.local_files?.length ? (
          <div className="rounded-lg border border-amber-500/30 bg-amber-500/5 p-3">
            <div className="text-sm font-semibold text-amber-200">Локальные изменения будут сохранены в отдельный Git backup ref</div>
            <ul className="mt-2 space-y-1 text-xs font-mono text-gray-300 max-h-40 overflow-auto">
              {journal.local_files.map(file => <li key={file}>{file}</li>)}
            </ul>
            <p className="text-xs text-gray-400 mt-2">Будет создан отдельный backup ref. Staged-состояние восстанавливается отдельно. Игнорируемые файлы не затрагиваются.</p>
          </div>
        ) : null}
        {journal?.incoming_commits?.length ? (
          <div className="space-y-1">
            <div className="text-xs uppercase tracking-wide text-gray-500">Входящие коммиты</div>
            {journal.incoming_commits.map(commit => (
              <div key={commit.sha} className="text-xs text-gray-300"><code className="text-cyan-300">{commit.sha.slice(0, 8)}</code> · {commit.subject}</div>
            ))}
          </div>
        ) : null}

        {state === 'CHECKED' && journal?.change_summary?.files?.length ? (
          <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-3">
            <div className="text-xs uppercase tracking-wide text-gray-500">Файлы, которые попадут в обновление ({journal.change_summary.files.length})</div>
            <ul className="mt-2 space-y-1 text-xs font-mono text-gray-300 max-h-40 overflow-auto">
              {journal.change_summary.files.map(file => <li key={file}>{file}</li>)}
            </ul>
          </div>
        ) : null}
        {journal?.migration_files?.length ? (
          <div className="rounded-lg border border-red-500/30 bg-red-500/5 p-3 text-sm text-red-200">
            Обнаружены миграции, которые мастер не запускает автоматически:
            <ul className="list-disc ml-5 mt-1">{journal.migration_files.map(file => <li key={file}>{file}</li>)}</ul>
          </div>
        ) : null}
        {!upToDate && blockers.length > 0 && (
          <div className="rounded-lg border border-red-500/30 bg-red-500/5 p-3 text-sm text-red-200 space-y-1" role="alert">
            <b>Обновление заблокировано:</b>
            <ul className="list-disc ml-5 space-y-1">
              {blockers.map(item => (
                <li key={item}>
                  {item}
                  <div className="text-xs text-red-200/80 mt-0.5">Что делать: {blockerHint(item)}</div>
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>

      <section className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
        <div className="flex items-center gap-2">
          <span className="text-cyan-300 font-bold">02</span>
          <h3 className="font-bold text-white">Создать backup и обновить исходники</h3>
        </div>
        <p className="text-sm text-gray-400">Локальные изменения сохраняются в отдельную ссылку Git, проверяются, затем выполняется только fast-forward. Commit, push, rebase и reset не используются.</p>
        <label className="flex items-start gap-2 text-sm text-gray-300">
          <input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} disabled={!canApply || busy} className="mt-1 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400" />
          Я проверил план и подтверждаю резервирование локальных изменений и обновление исходников.
        </label>
        <button disabled={!canApply || !confirmed || busy || restarting} onClick={() => onRun('/api/updates/apply', journal?.id)} className="px-4 py-2 rounded-lg text-sm font-semibold bg-amber-500/15 border border-amber-400/50 text-amber-200 hover:bg-amber-500/25 disabled:opacity-40 focus:outline-none focus-visible:ring-2 focus-visible:ring-amber-400">
          Выполнить шаг 2
        </button>
        {journal?.backup_ref && <p className="text-xs text-emerald-300">Backup: <code>{journal.backup_ref}</code> {journal.backup_verified ? '· проверен' : '· проверка не завершена'}</p>}
        {journal?.backup_bundle && (
          <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/5 p-3 text-xs text-emerald-200">
            Внешняя копия проверена: <code>{journal.backup_bundle.path}</code>
            <div className="text-gray-400 mt-1">Размер: {formatBytes(journal.backup_bundle.size_bytes)} · SHA-256: <code>{journal.backup_bundle.sha256}</code></div>
          </div>
        )}
      </section>

      <section className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
        <div className="flex items-center gap-2">
          <span className="text-cyan-300 font-bold">03</span>
          <h3 className="font-bold text-white">Восстановить изменения и подготовить окружение</h3>
        </div>
        <p className="text-sm text-gray-400">Восстановление выполняется с индексом Git. Затем при необходимости обновляются Python/npm-зависимости и собирается frontend. При конфликте резервная копия остаётся нетронутой.</p>
        {!upToDate && state !== 'COMPLETED' && state !== 'RESTART_REQUIRED' && <button disabled={!canPrepare || busy || restarting} onClick={() => onRun('/api/updates/prepare', journal?.id)} className="px-4 py-2 rounded-lg text-sm font-semibold bg-emerald-500/15 border border-emerald-400/50 text-emerald-200 hover:bg-emerald-500/25 disabled:opacity-40 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400">
          {environmentRepair ? 'Повторить подготовку окружения' : 'Выполнить шаг 3'}
        </button>}
        {upToDate && <p className="text-sm text-emerald-300">Новых обновлений нет. Подготовка окружения не требуется.</p>}
        {state === 'COMPLETED' && <p className="text-sm text-emerald-300">Все обязательные этапы завершены. Отчёт сохранён в истории.</p>}
        {environmentRepair && <p className="text-sm text-amber-200">Git восстановлен. Повторите только незавершённые шаги окружения. При EPERM остановите старый Vite/watchdog и приостановите MEGA.</p>}
        {canRecover && (
          <div className="rounded-lg border border-red-500/30 bg-red-500/5 p-3 space-y-2">
            <p className="text-sm text-red-200">Требуется восстановление. Не удаляйте backup ref и не запускайте новую операцию обновления.</p>
            <div className="flex items-center gap-2 flex-wrap">
              <button disabled={busy} onClick={() => onRun('/api/updates/recover', journal?.id)} className="px-4 py-2 rounded-lg text-sm border border-red-400/50 text-red-200 hover:bg-red-500/10 disabled:opacity-40 focus:outline-none focus-visible:ring-2 focus-visible:ring-red-400">Повторить восстановление локальных изменений</button>
              <button disabled={busy} onClick={onRecoverManual} className="px-4 py-2 rounded-lg text-sm border border-amber-400/50 text-amber-200 hover:bg-amber-500/10 disabled:opacity-40 focus:outline-none focus-visible:ring-2 focus-visible:ring-amber-400">Я вручную восстановил и проверил локальные изменения</button>
            </div>
          </div>
        )}
        {journal?.restart_required && state === 'RESTART_REQUIRED' && (
          <div className="rounded-lg border border-amber-500/30 bg-amber-500/5 p-3 text-sm text-amber-200">
            Для загрузки обновлённого ядра и статистического интерфейса требуется перезапуск drmAIcu. Если проверка не прошла, исправьте права и повторно откройте мастер. <div className="mt-3"><button disabled={busy || restarting} onClick={onRestart} className="rounded-lg border border-amber-400 px-4 py-2 disabled:opacity-40 focus:outline-none focus-visible:ring-2 focus-visible:ring-amber-400">{restarting ? 'Ожидаем перезапуск…' : 'Перезапустить drmAIcu'}</button></div>
          </div>
        )}
        {journal?.restart_verified_at && (
          <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/5 p-3 text-sm text-emerald-200">
            Перезапуск подтверждён: версия {journal.restart_health?.version || '—'}, HEAD {journal.restart_health?.head?.slice(0, 12) || '—'}, API отвечает. {journal.restart_verified_at}
          </div>
        )}
        <EnvironmentStepList steps={journal?.environment_steps} />
      </section>
    </>
  );
}
