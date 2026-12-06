import type { UpdateHistoryRecord } from '../../types';
import { fmtVerPr, formatDate, updateStateLabel } from '../tabs/updatePresentation';

const shortSha = (sha?: string | null) => (sha ? `#${sha.slice(0, 8)}` : '—');

export default function UpdateReport({ item, prFor }: { item: UpdateHistoryRecord; prFor?: (head?: string | null) => number | null }) {
  const summary = item.change_summary || {};
  const envTracked = (item.environment_steps?.length ?? 0) > 0
    || 'requirements_changed' in summary || 'npm_lock_changed' in summary || 'frontend_changed' in summary;
  const env = (step: string, required: boolean | undefined) => {
    const result = item.environment_steps?.find(x => x.step === step);
    if (result) return result.ok ? 'Выполнен' : 'Ошибка';
    if (required === false) return 'Не требовалось';
    return 'Не запускался';
  };
  const startedAt = item.started_at || item.created_at;
  const finishedAt = item.finished_at || item.updated_at || item.created_at;
  const duration = typeof item.duration_seconds === 'number'
    ? item.duration_seconds
    : (startedAt && item.updated_at && item.updated_at !== startedAt
      ? Math.max(0, Math.round((Date.parse(item.updated_at) - Date.parse(startedAt)) / 1000))
      : null);
  const rows: Array<[string, string]> = [
    ['Обновление исходников', item.new_head ? (item.new_head === item.remote_head ? 'Выполнен' : 'Не совпадает с целевым') : 'Нет данных'],
    ['Резервирование', item.backup_verified ? 'Выполнен' : item.local_changes === false ? 'Не требовалось' : 'Нет данных'],
    ['Восстановление Git', item.local_changes === false ? 'Не требовалось' : item.local_changes_restored ? 'Выполнен' : 'Нет данных'],
    ...(envTracked ? [
      ['Python', env('python', summary.requirements_changed)],
      ['npm', env('npm', summary.npm_lock_changed)],
      ['Сборка frontend', env('frontend_build', summary.frontend_changed)],
    ] as Array<[string, string]> : []),
    ['Перезапуск', item.restart_verified_at ? 'Выполнен' : item.restart_required === false ? 'Не требовался' : 'Нет данных'],
  ];
  const bad = (status: string) => status === 'Ошибка' || status === 'Не совпадает с целевым';
  return <div className="space-y-2 text-sm text-gray-300">
    <div className="font-mono">{fmtVerPr(item.current_version, prFor ? prFor(item.old_head) : null)} → {fmtVerPr(item.target_version, prFor ? prFor(item.new_head || item.remote_head) : null)} · {updateStateLabel(item.state)}</div>
    <div className="font-mono text-xs text-gray-400">
      {item.id ? `Операция ${item.id.slice(0, 8)} · ` : ''}{shortSha(item.old_head)} → {shortSha(item.new_head || item.remote_head)}{item.error_code ? ` · код: ${item.error_code}` : ''}
    </div>
    <div>Начало: {formatDate(startedAt)} · Окончание: {formatDate(finishedAt)}</div>
    <div>Продолжительность: {duration !== null ? duration + ' сек.' : 'Нет данных'}</div>
    {item.manual && <div className="text-xs text-amber-300">{item.note || 'Ручное обновление мастером'}</div>}
    {rows.map(([label, status]) => <div key={label} className="flex justify-between gap-2 border-t border-gray-800 pt-1"><span>{label}</span><span className={status === 'Выполнен' ? 'text-emerald-300' : bad(status) ? 'text-red-300' : 'text-gray-400'}>{status}</span></div>)}
    {!envTracked && <div className="border-t border-gray-800 pt-1 text-xs text-gray-500">Окружение: не отслеживалось (запись до введения журнала окружения).</div>}
    <details><summary className="cursor-pointer text-cyan-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 rounded">Журнал этапов и коды завершения</summary>
      <div className="mt-2 max-h-64 overflow-auto space-y-1 font-mono text-xs">
        {(item.events || []).map((e, i) => <div key={i}>{formatDate(e.at)} · {updateStateLabel(e.state)} {e.step || ''} {e.code || ''}</div>)}
        {(item.environment_steps || []).map(e => <div key={e.step}>{e.step}: {e.ok ? 'PASS' : 'FAIL'} · exit {e.code ?? '—'} {e.diagnostic || ''}</div>)}
        {!item.events?.length && <div>Подробные события операции не сохранены.</div>}
      </div>
    </details>
    <div className="text-xs text-gray-500">Архив содержит структурированную диагностику, без полного вывода команд.</div>
  </div>;
}
