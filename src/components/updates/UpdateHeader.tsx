import type {
  UpdateDiagnostics,
  UpdateJournal,
  UpdatePatchesOverview,
  UpdateProgress,
  UpdateVersions,
} from '../../types';
import StatusChip from '../ui/StatusChip';
import ProgressBar from '../ui/ProgressBar';
import Metric from './Metric';
import {
  activeStepLabel,
  formatDate,
  formatFingerprint,
  frontendFactsLabel,
  patchesSummaryText,
  updateStateLabel,
} from '../tabs/updatePresentation';
import type { UpdateStepView } from '../tabs/updatePresentation';

export default function UpdateHeader({
  versions,
  updateAvailable,
  appVersion,
  journal,
  patchesOverview,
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
  steps,
  onOpenRepositories,
}: {
  versions: UpdateVersions | null;
  updateAvailable: boolean | null;
  appVersion: string | null;
  journal: UpdateJournal | null;
  patchesOverview: UpdatePatchesOverview | null;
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
  steps: UpdateStepView[];
  onOpenRepositories: () => void;
}) {
  const showProgress = busy || ['APPLYING', 'RESTORING', 'PREPARING'].includes(state);
  return (
    <div className="rounded-2xl border border-cyan-500/30 bg-gradient-to-br from-gray-900 to-gray-950 p-5 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-white">🔄 Мастер обновления drmAIcu</h2>
          <p className="text-sm text-gray-400 mt-1">Ручной мастер или входящая синхронизация одним нажатием на зелёную кнопку в шапке. При ошибке процесс останавливается.</p>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          {updateAvailable !== null && (
            <StatusChip tone={updateAvailable ? 'warn' : 'ok'} label={updateAvailable ? 'Доступно обновление' : 'Версия актуальна'}>
              {updateAvailable ? 'Доступно обновление' : 'Версия актуальна'}
            </StatusChip>
          )}
          <StatusChip
            tone={state === 'COMPLETED' ? 'ok' : canRecover ? 'err' : 'idle'}
            label={localOnly ? 'Локальные изменения' : upToDate ? 'Актуальная версия' : updateStateLabel(state)}
          >
            {localOnly ? 'Локальные изменения' : upToDate ? 'Актуальная версия' : updateStateLabel(state)}
          </StatusChip>
        </div>
      </div>
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
        <Metric label="Запущенная версия" value={versions?.running || appVersion || journal?.running_version || 'Не определена'} />
        <Metric label="Установленная версия (Git)" value={versions ? versions.installed || 'HEAD недоступен' : versionError ? 'Нет данных' : 'Загрузка…'} />
        <Metric label="GitHub (локальный origin/main)" value={versions ? versions.cached_remote || 'Нет локального ref' : versionError ? 'Нет данных' : 'Загрузка…'} />
        <Metric label="Frontend (фактическая сборка dist)" value={versions ? frontendFactsLabel(versions.frontend) : versionError ? 'Нет данных' : 'Загрузка…'} />
      </div>
      {patchesOverview && <p className="text-xs text-gray-400">Патчи (единый источник обновлений, PATCHMASTER): {patchesSummaryText(patchesOverview)}</p>}
      <p className="text-xs text-gray-400">Последняя проверка мастера: {formatDate(journal?.created_at)}. Версия origin/main читается из локального Git ref, не является онлайн-проверкой. Для свежего fetch нажмите «Проверить обновления».</p>
      {versionError && <p role="status" className="text-xs text-amber-300">Снимок Git-версий недоступен; повторяем чтение автоматически.</p>}
      {diagnostics && <details className="text-xs text-gray-400"><summary className="cursor-pointer text-cyan-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 rounded">Диагностика Update Manager (структурированная, без вывода команд)</summary>
        <div className="mt-2 space-y-1 font-mono">
          <div>journal: {diagnostics.journal?.state || '—'} · error: {diagnostics.journal?.error_code || '—'} · orphan tmp: {diagnostics.journal?.orphan_tmp ? 'да' : 'нет'} · lock file: {diagnostics.lock?.present ? 'на месте' : 'нет'} · history: {diagnostics.history_records ?? 0} · backup bundles: {diagnostics.backups?.bundles ?? 0} ({diagnostics.backups?.bytes ?? 0} байт)</div>
          <div>git: {diagnostics.git?.branch || '—'} → {diagnostics.git?.upstream || '—'} · remote official: {diagnostics.git?.remote_official === false ? 'НЕТ' : 'да'} · head {diagnostics.git?.head?.slice(0, 12) || '—'}</div>
          <div>restart: pending={String(diagnostics.restart?.pending ?? false)} · pid={diagnostics.restart?.pid ?? '—'} · alive={String(diagnostics.restart?.pid_alive ?? '—')} · verified={diagnostics.restart?.verified_at || '—'}</div>
          <div>frontend dist: {frontendFactsLabel(diagnostics.frontend)} · {formatFingerprint(diagnostics.frontend?.fingerprint)}</div>
        </div>
      </details>}
      {showProgress && <div role="status" className="space-y-2 text-sm text-cyan-200">
        <div>{activeStepLabel(progress?.active_step, activity)}</div>
        <ProgressBar label={activeStepLabel(progress?.active_step, activity)} active />
        <div className="text-xs text-gray-400">Операция выполняется. Процент и время окончания неизвестны.</div>
      </div>}
      {upToDate && !localOnly && <div className="rounded-lg border border-emerald-500/30 p-3 text-sm text-emerald-200">По последней проверке новых входящих коммитов нет.</div>}
      {localOnly && <div className="rounded-lg border border-amber-500/40 p-3 text-sm text-amber-200">Нет входящих коммитов. Для публикации локальных изменений используйте <button onClick={onOpenRepositories} className="underline focus:outline-none focus-visible:ring-2 focus-visible:ring-amber-300 rounded">Репозитории</button>.</div>}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
        {steps.map(step => (
          <div
            key={step.number}
            aria-current={step.state === 'active' ? 'step' : undefined}
            className={`rounded-xl border p-3 ${
              step.state === 'done'
                ? 'border-emerald-500/40 bg-emerald-500/5'
                : step.state === 'active'
                ? 'border-cyan-500/50 bg-cyan-500/10'
                : 'border-gray-700 bg-gray-900/70'
            }`}
          >
            <div className="text-xs text-gray-500">ШАГ {step.number}</div>
            <div className="font-semibold text-sm text-gray-100 mt-1">{step.title}</div>
            <div className={`text-xs mt-2 ${step.state === 'done' ? 'text-emerald-300' : step.state === 'active' ? 'text-cyan-300' : 'text-gray-500'}`}>
              {step.state === 'done' ? 'Завершён' : step.state === 'active' ? 'Выполняется…' : 'Ожидает выполнения'}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
