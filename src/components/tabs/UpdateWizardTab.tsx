import { useState } from 'react';
import ConfirmDialog from '../ui/ConfirmDialog';
import { useUpdateWizard } from '../updates/useUpdateWizard';
import UpdateHeader from '../updates/UpdateHeader';
import UpdateJournalPanel from '../updates/UpdateJournalPanel';
import UpdateActionSections from '../updates/UpdateActionSections';
import UpdateHistorySection from '../updates/UpdateHistorySection';
import UpdateReport from '../updates/UpdateReport';
import { cleanCommandOutput } from './updatePresentation';

export default function UpdateWizardTab({ visible, incomingRequest, onBusyChange, onOpenRepositories, appVersion, patchLog, lastVersionCheckAt }: { visible: boolean; incomingRequest: number; onBusyChange: (busy: boolean) => void; onOpenRepositories: () => void; appVersion: string | null; patchLog?: string[]; lastVersionCheckAt: number | null }) {
  const wiz = useUpdateWizard({ visible, incomingRequest, onBusyChange });
  const [recoverConfirmOpen, setRecoverConfirmOpen] = useState(false);

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-1 xl:grid-cols-[62%_1fr] gap-4 items-start">
      <UpdateHeader
        versions={wiz.versions}
        updateAvailable={wiz.updateAvailable}
        appVersion={appVersion}
        journal={wiz.journal}
        versionError={wiz.versionError}
        diagnostics={wiz.diagnostics}
        busy={wiz.busy}
        restarting={wiz.restarting}
        progress={wiz.progress}
        activity={wiz.activity}
        state={wiz.state}
        upToDate={wiz.upToDate}
        localOnly={wiz.localOnly}
        canRecover={wiz.canRecover}
        canApply={wiz.canApply}
        steps={wiz.steps}
        onOpenRepositories={onOpenRepositories}
        onApplyIncoming={() => void wiz.run('/api/updates/incoming')}
        onCheck={() => void wiz.run('/api/updates/check')}
        canCheck={wiz.canCheck}
        lastVersionCheckAt={lastVersionCheckAt}
      />

      <UpdateJournalPanel busy={wiz.busy} restarting={wiz.restarting} activity={wiz.activity} live={wiz.live} patchLog={patchLog} history={wiz.history} />
      </div>

      {wiz.latestReport && <section className="rounded-xl border border-emerald-500/40 bg-emerald-500/5 p-4 space-y-2">
        <h3 className="text-lg font-bold text-emerald-300">{wiz.state === 'COMPLETED' ? 'Обновление успешно завершено' : 'Последнее успешное обновление'}</h3>
        <UpdateReport item={wiz.latestReport} />
      </section>}
      {wiz.error && (
        <div role="alert" className="rounded-xl border border-red-500/40 bg-red-500/10 p-4 text-sm text-red-200 whitespace-pre-wrap">
          <b>Операция не завершена:</b> {wiz.error}<div className="mt-2">Путь исправления: установите указанную правку. Проверьте journal.json и journal.json.tmp для диагностики; не удаляйте резервные refs.</div>
        </div>
      )}

      {wiz.journal?.error && (
        <div role="alert" className="rounded-xl border border-red-500/30 bg-red-500/5 p-4 text-sm text-red-200 whitespace-pre-wrap">
          <b>Последняя ошибка из журнала:</b> {cleanCommandOutput(wiz.journal.error)}
        </div>
      )}

      <UpdateActionSections
        journal={wiz.journal}
        state={wiz.state}
        busy={wiz.busy}
        restarting={wiz.restarting}
        canCheck={wiz.canCheck}
        canApply={wiz.canApply}
        confirmed={wiz.confirmed}
        setConfirmed={wiz.setConfirmed}
        upToDate={wiz.upToDate}
        environmentRepair={wiz.environmentRepair}
        canPrepare={wiz.canPrepare}
        canRecover={wiz.canRecover}
        onRun={(path, operationId, manualConfirmation) => void wiz.run(path, operationId, manualConfirmation)}
        onRestart={() => void wiz.restart()}
        onRecoverManual={() => setRecoverConfirmOpen(true)}
      />

      <UpdateHistorySection history={wiz.history} copyStatus={wiz.copyStatus} onCopy={item => void wiz.copyReport(item)} />

      <ConfirmDialog
        open={recoverConfirmOpen}
        danger
        title="Подтверждение ручного восстановления"
        message={'Подтверждаете, что вручную разорвали конфликты и проверили восстановленные локальные файлы? Резервная копия останется сохранённой.'}
        confirmLabel="Да, вручную восстановил"
        onConfirm={() => {
          setRecoverConfirmOpen(false);
          void wiz.run('/api/updates/recover', wiz.journal?.id, true);
        }}
        onCancel={() => setRecoverConfirmOpen(false)}
      />

      <p className="text-xs text-gray-600">Безопасность: обновление разрешено только из официального HTTPS-репозитория drmAIcu. Журнал хранится локально в data/updater. Резервные refs называются вручную и не удаляются автоматически.</p>
    </div>
  );
}
