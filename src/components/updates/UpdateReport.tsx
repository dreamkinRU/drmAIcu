import type { UpdateHistoryRecord } from '../../types';
import { formatDate, updateStateLabel } from '../tabs/updatePresentation';

export default function UpdateReport({ item }: { item: UpdateHistoryRecord }) {
  const summary = item.change_summary || {};
  const env = (step: string, required: boolean | undefined) => {
    const result = item.environment_steps?.find(x => x.step === step);
    if (result) return result.ok ? 'Выполнен' : 'Ошибка';
    if (required === false) return 'Не требуется';
    return 'Нет данных';
  };
  const rows: Array<[string, string]> = [
    ['Обновление исходников', item.new_head && item.new_head === item.remote_head ? 'Выполнен' : 'Нет данных'],
    ['Резервирование', item.backup_verified ? 'Выполнен' : item.local_changes === false ? 'Не требуется' : 'Нет данных'],
    ['Восстановление Git', item.local_changes === false ? 'Не требуется' : item.local_changes_restored ? 'Выполнен' : 'Нет данных'],
    ['Python', env('python', summary.requirements_changed)],
    ['npm', env('npm', summary.npm_lock_changed)],
    ['Сборка frontend', env('frontend_build', summary.frontend_changed)],
    ['Перезапуск', item.restart_verified_at ? 'Выполнен' : item.restart_required === false ? 'Не требуется' : 'Нет данных'],
  ];
  return <div className="space-y-2 text-sm text-gray-300">
    <div className="font-mono">{item.current_version ? `v${item.current_version}` : '—'} → {item.target_version ? `v${item.target_version}` : '—'} · {updateStateLabel(item.state)}</div>
    <div>Начало: {formatDate(item.started_at)} · Окончание: {formatDate(item.finished_at || item.updated_at)}</div>
    <div>Продолжительность: {typeof item.duration_seconds === 'number' ? item.duration_seconds + ' сек.' : 'Нет данных'}</div>
    {item.manual && <div className="text-xs text-amber-300">{item.note || 'Ручное обновление вне мастера'}</div>}
    {rows.map(([label, status]) => <div key={label} className="flex justify-between gap-2 border-t border-gray-800 pt-1"><span>{label}</span><span className={status === 'Выполнен' ? 'text-emerald-300' : status === 'Ошибка' ? 'text-red-300' : 'text-gray-400'}>{status}</span></div>)}
    <details><summary className="cursor-pointer text-cyan-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 rounded">Журнал этапов и коды завершения</summary>
      <div className="mt-2 max-h-64 overflow-auto space-y-1 font-mono text-xs">
        {(item.events || []).map((e, i) => <div key={i}>{formatDate(e.at)} · {updateStateLabel(e.state)} {e.step || ''} {e.code || ''}</div>)}
        {(item.environment_steps || []).map(e => <div key={e.step}>{e.step}: {e.ok ? 'PASS' : 'FAIL'} · exit {e.code ?? '—'} {e.diagnostic || ''}</div>)}
        {!item.events?.length && <div>Подробные события старой операции не сохранены.</div>}
      </div>
    </details>
    <div className="text-xs text-gray-500">Архив содержит структурированную диагностику, без необязательного вывода команд.</div>
  </div>;
}
