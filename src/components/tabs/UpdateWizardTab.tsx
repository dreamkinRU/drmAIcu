import { t } from '../../i18n';
import { useUpdateWizard } from '../updates/useUpdateWizard';
import UpdateHeader from '../updates/UpdateHeader';
import UpdateJournalPanel from '../updates/UpdateJournalPanel';
import UpdateHistorySection from '../updates/UpdateHistorySection';
import UpdateMasterPanel from '../updates/UpdateMasterPanel';
import { cleanCommandOutput } from './updatePresentation';

export default function UpdateWizardTab({ visible, incomingRequest, onBusyChange, onOpenRepositories, appVersion, patchLog, skippedVersions, onUnskipVersion, sharedVersions, onRefreshVersions }: { visible: boolean; incomingRequest: number; onBusyChange: (busy: boolean) => void; onOpenRepositories: () => void; appVersion: string | null; patchLog?: string[]; skippedVersions: string[]; onUnskipVersion: (v: string) => void; sharedVersions?: import('../../types').UpdateVersions | null; onRefreshVersions?: () => void }) {
  const wiz = useUpdateWizard({ visible, incomingRequest, onBusyChange, externalVersions: sharedVersions });

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-1 xl:grid-cols-[62%_1fr] gap-4 items-start">
      <UpdateHeader
        versions={wiz.versions}
        updateAvailable={wiz.updateAvailable}
        appVersion={appVersion}
        journal={wiz.journal}
        versionError={wiz.versionError}
        versionErrorDetail={wiz.versionErrorDetail}
        diagnostics={wiz.diagnostics}
        busy={wiz.busy}
        restarting={wiz.restarting}
        progress={wiz.progress}
        activity={wiz.activity}
        state={wiz.state}
        upToDate={wiz.upToDate}
        localOnly={wiz.localOnly}
        canRecover={wiz.canRecover}
        onRecover={() => void wiz.recover()}
        onRestart={() => void wiz.restart()}
        canApply={wiz.canApply}
        steps={wiz.steps}
        skippedVersions={skippedVersions}
        onUnskipVersion={onUnskipVersion}
        onOpenRepositories={onOpenRepositories}
        onApplyIncoming={() => void wiz.run('/api/updates/incoming')}
      />

      <UpdateJournalPanel busy={wiz.busy} restarting={wiz.restarting} activity={wiz.activity} live={wiz.live} patchLog={patchLog} history={wiz.history} mergedPrs={wiz.versions?.merged_prs ?? null} />
      </div>

      <UpdateMasterPanel
        versions={wiz.versions}
        busy={wiz.busy}
        restarting={wiz.restarting}
        activity={wiz.activity}
        steps={wiz.steps}
        canApply={wiz.canApply}
        canRecover={wiz.canRecover}
        restartPending={wiz.restarting || wiz.state === 'RESTART_REQUIRED'}
        onApply={() => void wiz.run('/api/updates/incoming')}
        onRecover={() => void wiz.recover()}
        onRestart={() => void wiz.restart()}
        onRefreshVersions={onRefreshVersions}
      />
      {wiz.error && (
        <div role="alert" data-testid="updates-error" className="rounded-xl border border-red-500/40 bg-red-500/10 p-4 text-sm text-red-200 whitespace-pre-wrap">
          <b>{t('updates.errorTitle')}</b> {wiz.networkError ? t('updates.errorNetwork') : wiz.error}
          {wiz.networkError && wiz.error && <div className="mt-1 text-xs text-red-300/70">{wiz.error}</div>}
          <div className="mt-2">Путь исправления: установите указанную правку. Проверьте journal.json и journal.json.tmp для диагностики; не удаляйте резервные refs.</div>
          {wiz.canRetry && (
            <button
              type="button"
              data-testid="updates-retry"
              disabled={wiz.busy || wiz.restarting}
              onClick={() => void wiz.retry()}
              className="mt-2 rounded-lg border border-red-400/40 bg-red-500/10 px-3 py-1 text-xs font-semibold text-red-100 hover:bg-red-500/20 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {t('updates.retry')}
            </button>
          )}
        </div>
      )}

      {wiz.journal?.error && !wiz.canRecover && !['COMPLETED', 'FAILED', 'IDLE'].includes(wiz.journal?.state || '') && (
        <div role="alert" className="rounded-xl border border-red-500/30 bg-red-500/5 p-4 text-sm text-red-200 whitespace-pre-wrap">
          <b>Последняя ошибка из журнала:</b> {cleanCommandOutput(wiz.journal.error)}
        </div>
      )}

      <UpdateHistorySection history={wiz.history} mergedPrs={wiz.versions?.merged_prs ?? null} copyStatus={wiz.copyStatus} onCopy={item => void wiz.copyReport(item)} />

      <p className="text-xs text-gray-600">Безопасность: обновление разрешено только из официального HTTPS-репозитория drmAIcu. Журнал хранится локально в data/updater. Резервные refs называются вручную и не удаляются автоматически.</p>
    </div>
  );
}
