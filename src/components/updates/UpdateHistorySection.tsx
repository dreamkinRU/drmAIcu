import type { UpdateHistoryRecord } from '../../types';
import UpdateReport from './UpdateReport';
import { formatDate, updateStateLabel } from '../tabs/updatePresentation';

export default function UpdateHistorySection({
  history,
  copyStatus,
  onCopy,
}: {
  history: UpdateHistoryRecord[];
  copyStatus: string;
  onCopy: (item: UpdateHistoryRecord) => void;
}) {
  return (
    <section className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-2">
      <h3 className="font-bold text-white">История обновлений</h3>
      {!history.length && <p className="text-sm text-gray-400">Архив пока пуст. Завершённые операции сохраняются перед следующей проверкой.</p>}
      {history.map(item => <details key={item.id} className="rounded-lg border border-gray-800 p-3 text-sm">
        <summary className="cursor-pointer text-gray-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 rounded">{item.current_version ? `v${item.current_version}` : '—'} → {item.target_version ? `v${item.target_version}` : (item.remote_head ? `#${item.remote_head.slice(0, 8)}` : '—')} · {updateStateLabel(item.state)} · {formatDate(item.finished_at || item.updated_at)}</summary>
        <div className="mt-3"><UpdateReport item={item} /></div>
        <button className="mt-3 rounded border border-gray-600 px-3 py-1 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400" onClick={() => onCopy(item)}>
          Копировать отчёт
        </button>
      </details>)}
      {copyStatus && <p role="status" className="text-sm text-gray-300">{copyStatus}</p>}
    </section>
  );
}
