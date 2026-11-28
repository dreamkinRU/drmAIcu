import { useState } from 'react';
import { PatchInfo } from '../../types';
import { PatchStats } from '../../services/api';
import Modal from '../ui/Modal';

interface PatchesTabProps {
  patches: PatchInfo[];
  patchStats: PatchStats;
  selectedPatch: PatchInfo | null;
  patchPreview: any;
  applyingPatch: boolean;
  patchFilter: 'all' | 'pending' | 'applied' | 'errors';
  setPatchFilter: (filter: 'all' | 'pending' | 'applied' | 'errors') => void;
  patchLog: string[];
  previewPatch: (patch: PatchInfo) => void;
  applyPatch: (patch: PatchInfo) => void;
  rollbackLastPatch: () => void;
  archivePatch: (filename: string) => void;
  deletePatch: (filename: string) => void;
  applyAllPending: () => void;
  setSelectedPatch: (patch: PatchInfo | null) => void;
  setPatchPreview: (preview: any) => void;
}

export default function PatchesTab({
  patches, patchStats, selectedPatch, patchPreview, applyingPatch,
  patchFilter, setPatchFilter, patchLog,
  previewPatch, applyPatch, rollbackLastPatch,
  archivePatch, deletePatch, applyAllPending,
  setSelectedPatch, setPatchPreview,
}: PatchesTabProps) {
  const [recoverMsg, setRecoverMsg] = useState('');
  const statsAny = patchStats as any;
  const engineBlocked = !!(statsAny.locked || statsAny.journal_pending);
  const runRecover = async () => {
    setRecoverMsg('');
    try {
      const res = await fetch('/api/patches/recover', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      const data = await res.json();
      setRecoverMsg(data.action === 'none' ? 'Pending crash-journal нет' : `Recovery: ${data.action}${data.patch_id ? ' · patch ' + data.patch_id : ''}${data.recovered ? ' · восстановлено: ' + data.recovered.join(', ') : ''}`);
    } catch {
      setRecoverMsg('Ошибка сети');
    }
  };

  const filteredPatches = patches.filter(p => {
    if (patchFilter === 'pending') return !p.is_applied && !p.error;
    if (patchFilter === 'applied') return p.is_applied;
    if (patchFilter === 'errors') return p.error;
    return true;
  });

  return (
    <div className="space-y-6">
      <div className="flex justify-between items-center">
        <div>
          <h2 className="text-2xl font-bold">🔄 Система автопатчей</h2>
          <p className="text-sm text-gray-400 mt-1">Сканирование JSON/TXT-патчей в patch/ и Загрузках</p>
        </div>
        <div className="flex gap-2">
          <button
            onClick={rollbackLastPatch}
            disabled={applyingPatch}
            className="px-4 py-2 rounded-lg bg-red-500/20 border border-red-500/50 text-red-400 text-sm font-bold hover:bg-red-500/30"
          >
            ↩ Откатить
          </button>
          <button
            onClick={applyAllPending}
            disabled={applyingPatch || !patchStats.pending}
            className="px-4 py-2 rounded-lg bg-gradient-to-r from-emerald-500 to-cyan-500 text-white text-sm font-bold disabled:opacity-50"
          >
            ⚡ Применить все ({patchStats.pending || 0})
          </button>
        </div>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-5 gap-4">
        <div className="rounded-xl border border-gray-700 bg-gray-900/50 p-4">
          <div className="text-xs text-gray-500">Всего</div>
          <div className="text-2xl font-bold text-white">{patchStats.total || 0}</div>
        </div>
        <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/5 p-4">
          <div className="text-xs text-emerald-400">Применено</div>
          <div className="text-2xl font-bold text-emerald-400">{patchStats.applied || 0}</div>
        </div>
        <div className="rounded-xl border border-yellow-500/30 bg-yellow-500/5 p-4">
          <div className="text-xs text-yellow-400">Ожидают</div>
          <div className="text-2xl font-bold text-yellow-400">{patchStats.pending || 0}</div>
        </div>
        <div className="rounded-xl border border-red-500/30 bg-red-500/5 p-4">
          <div className="text-xs text-red-400">С ошибками</div>
          <div className="text-2xl font-bold text-red-400">{patchStats.errors || 0}</div>
        </div>
        <div className="rounded-xl border border-blue-500/30 bg-blue-500/5 p-4">
          <div className="text-xs text-blue-400">Бэкапов</div>
          <div className="text-2xl font-bold text-blue-400">{patchStats.backups_count || 0}</div>
        </div>
      </div>

      {engineBlocked && <section className="rounded-xl border border-red-500/40 bg-red-500/10 p-4 space-y-2">
        <h3 className="font-bold text-red-300">PATCHMASTER заблокирован / требуется восстановление</h3>
        <p className="text-sm text-red-200">{statsAny.journal_lock_reason || 'Есть незавершённая транзакция (crash-journal). Восстановите journal/backup до нового применения патчей.'}</p>
        <button onClick={runRecover} disabled={applyingPatch} className="px-4 py-2 rounded-lg text-sm border border-red-400/50 text-red-200 hover:bg-red-500/10 disabled:opacity-50">Восстановить journal/backup</button>
        {recoverMsg && <p role="status" className="text-xs text-gray-300">{recoverMsg}</p>}
      </section>}
      {(applyingPatch || patchLog.length > 0) && <section className="rounded-xl border border-cyan-500/40 p-4 space-y-2">
        <h3 className="font-bold text-cyan-200">Статус применения патчей</h3>
        {applyingPatch && <p role="status" className="text-cyan-300">Операция выполняется. Не запускайте повторное применение.</p>}
        <div role="log" className="max-h-40 overflow-auto font-mono text-xs space-y-1">{patchLog.slice(-30).map((line, i) => <div key={i}>{line}</div>)}</div>
        <p className="text-xs text-gray-400">Сообщения текущего сеанса. Подтверждённые применения сохраняются в манифесте ниже.</p>
      </section>}
      {!!patchStats.reports?.length && <section className="rounded-xl border border-emerald-500/30 p-4 space-y-2">
        <h3 className="font-bold text-emerald-300">Последние применённые патчи — отчёты из манифеста</h3>
        {patchStats.reports.map((report, i) => <details key={report.patch_id + i} open={i === 0} className="rounded border border-gray-700 p-3">
          <summary className="cursor-pointer text-sm">#{report.patch_id} · {report.applied_at || "Дата неизвестна"} · {report.files.length} файл(ов)</summary>
          <div className="text-sm mt-2 space-y-1">
            <p className="text-emerald-300">Изменения зарегистрированы в манифесте</p>
            <p>Резервных копий: {report.backup_count}</p>
            <p className={report.archive_status === "archived" ? "text-emerald-300" : "text-amber-300"}>Архив: {({archived:"перемещён",failed:"не завершён — можно повторить через В архив",not_found:"источник не найден или не совпадает",pending:"результат не подтверждён",unknown:"нет исторических данных"} as Record<string,string>)[report.archive_status] || report.archive_status}</p>
            {report.archive_name && <p className="font-mono text-xs">{report.archive_name}</p>}
            <ul className="font-mono text-xs max-h-40 overflow-auto">{report.files.map((f,j) => <li key={j}>{f}</li>)}</ul>
          </div>
        </details>)}
      </section>}
      <div className="flex gap-2">
        {(['all', 'pending', 'applied', 'errors'] as const).map(f => (
          <button
            key={f}
            onClick={() => setPatchFilter(f)}
            className={`px-4 py-2 rounded-lg text-sm font-bold transition-all ${
              patchFilter === f
                ? 'bg-emerald-500/20 text-emerald-400 border border-emerald-500/50'
                : 'bg-gray-800 text-gray-400 border border-gray-700'
            }`}
          >
            {f === 'all' ? '📋 Все' : f === 'pending' ? '⏳ Ожидают' : f === 'applied' ? '✅ Применены' : '❌ С ошибками'}
          </button>
        ))}
      </div>

      <div className="space-y-3">
        {filteredPatches.map(patch => (
          <div
            key={patch.filename}
            className={`rounded-xl border-2 p-4 transition-all ${
              patch.is_applied
                ? 'border-emerald-500/30 bg-emerald-500/5'
                : patch.error
                ? 'border-red-500/30 bg-red-500/5'
                : 'border-gray-700 bg-gray-900/50 hover:border-cyan-500/30'
            }`}
          >
            <div className="flex justify-between items-start gap-4">
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-3 mb-2 flex-wrap">
                  <span className="px-2 py-1 rounded bg-gray-800 text-xs font-mono text-cyan-400">
                    #{patch.patch_id}
                  </span>
                  <span className="font-bold text-white truncate">{patch.target_file}</span>
                  {patch.is_applied && (
                    <span className="px-2 py-0.5 rounded text-xs bg-emerald-500/20 text-emerald-400">
                      ПРИМЕНЕН
                    </span>
                  )}
                  {patch.error && (
                    <span className="px-2 py-0.5 rounded text-xs bg-red-500/20 text-red-400">
                      ОШИБКА
                    </span>
                  )}
                </div>
                <p className="text-sm text-gray-400 mb-2">{patch.description}</p>
                <div className="flex gap-4 flex-wrap text-xs text-gray-500">
                  <span>👤 {patch.author}</span>
                  <span>📄 {patch.content_length} символов</span>
                </div>
              </div>
              <div className="flex gap-2 shrink-0">
                <button
                  onClick={() => previewPatch(patch)}
                  className="px-3 py-1.5 rounded bg-gray-700 hover:bg-gray-600 text-gray-300 text-xs font-bold"
                >
                  👁 Просмотр
                </button>
                {!patch.is_applied && !patch.error && (
                  <button
                    onClick={() => applyPatch(patch)}
                    disabled={applyingPatch}
                    className="px-3 py-1.5 rounded bg-emerald-500 hover:bg-emerald-600 text-white text-xs font-bold disabled:opacity-50"
                  >
                    ✅ Применить
                  </button>
                )}
                <button
                  onClick={() => archivePatch(patch.filename)}
                  className="px-3 py-1.5 rounded bg-blue-500/20 hover:bg-blue-500/30 text-blue-400 text-xs font-bold"
                >
                  📦 В архив
                </button>
                <button
                  onClick={() => deletePatch(patch.filename)}
                  className="px-3 py-1.5 rounded bg-red-500/20 hover:bg-red-500/30 text-red-400 text-xs font-bold"
                >
                  🗑 Удалить
                </button>
              </div>
            </div>
          </div>
        ))}
        {patches.length === 0 && (
          <div className="text-center py-12 text-gray-500 border-2 border-dashed border-gray-700 rounded-xl">
            <p className="text-lg mb-2">📂 Нет патчей в patch/ и Загрузках</p>
          </div>
        )}
      </div>

      <Modal
        isOpen={!!selectedPatch && !!patchPreview}
        onClose={() => {
          setSelectedPatch(null);
          setPatchPreview(null);
        }}
        title={selectedPatch ? `Превью патча #${selectedPatch.patch_id}` : ''}
      >
        {patchPreview?.success ? (
          <div className="space-y-4">
            <div className="p-4 rounded-lg bg-emerald-500/10 border border-emerald-500/30 text-emerald-400">
              ✅ {patchPreview.message}
            </div>
            {patchPreview.snapshot_id && <p className="text-xs font-mono text-gray-400">snapshot_id: {String(patchPreview.snapshot_id).slice(0, 16)}… · multi-file snapshot проверен</p>}
            {Array.isArray(patchPreview.operations) && patchPreview.operations.length > 0 && (
              <ul className="font-mono text-xs max-h-32 overflow-auto text-gray-400 space-y-1">
                {patchPreview.operations.map((op: any, i: number) => (
                  <li key={i}>{op.target_file} · expected_sha {String(op.expected_sha || '—').slice(0, 12)}</li>
                ))}
              </ul>
            )}
            <div className="grid grid-cols-2 gap-4 text-sm">
              <div className="p-3 rounded bg-gray-800">
                <div className="text-gray-500 text-xs">Старый размер</div>
                <div className="font-bold">
                  {patchPreview.old_size} байт / {patchPreview.old_lines} строк
                </div>
              </div>
              <div className="p-3 rounded bg-gray-800">
                <div className="text-gray-500 text-xs">Новый размер</div>
                <div className="font-bold">
                  {patchPreview.new_size} байт / {patchPreview.new_lines} строк
                </div>
              </div>
            </div>
            <div className="flex gap-3">
              <button
                onClick={() => {
                  setSelectedPatch(null);
                  setPatchPreview(null);
                }}
                className="flex-1 py-3 rounded-lg bg-gray-700 hover:bg-gray-600 text-white font-bold"
              >
                Отмена
              </button>
              <button
                onClick={() => {
                  if (selectedPatch) {
                    const pvOps: any[] = Array.isArray(patchPreview?.operations) ? patchPreview.operations : [];
                    const baseOps: any[] = Array.isArray((selectedPatch as any).operations) && (selectedPatch as any).operations.length ? (selectedPatch as any).operations : [];
                    const ops = baseOps.map((op: any) => {
                      const pv = pvOps.find((o: any) => o.target_file === op.target_file);
                      return pv && pv.base_sha ? { ...op, expected_sha: pv.base_sha } : op;
                    });
                    applyPatch({ ...selectedPatch, ...(ops.length ? { operations: ops } : {}) } as any);
                  }
                  setSelectedPatch(null);
                  setPatchPreview(null);
                }}
                disabled={applyingPatch || !!selectedPatch?.is_applied || patches.some(p => p.patch_id === selectedPatch?.patch_id && p.is_applied)}
                className="flex-1 py-3 rounded-lg bg-gradient-to-r from-emerald-500 to-cyan-500 text-white font-bold disabled:opacity-50"
              >
                ✅ Применить
              </button>
            </div>
          </div>
        ) : patchPreview ? (
          <div className="p-4 rounded-lg bg-red-500/10 border border-red-500/30 text-red-400">
            ❌ {patchPreview.error}
          </div>
        ) : null}
      </Modal>
    </div>
  );
}
