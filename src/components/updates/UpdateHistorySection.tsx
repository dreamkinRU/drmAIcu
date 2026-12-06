import type { MergedPr, UpdateHistoryRecord } from '../../types';
import UpdateReport from './UpdateReport';
import { fmtVerPr, formatDate, updateStateLabel } from '../tabs/updatePresentation';

export default function UpdateHistorySection({
  history,
  mergedPrs,
  copyStatus,
  onCopy,
}: {
  history: UpdateHistoryRecord[];
  mergedPrs?: MergedPr[] | null;
  copyStatus: string;
  onCopy: (item: UpdateHistoryRecord) => void;
}) {
  // #N для записи истории — по sha её head среди merge-коммитов origin/main; иначе #manual
  const prFor = (head?: string | null): number | null => {
    if (!head) return null;
    const h = head.slice(0, 12);
    const hit = (mergedPrs || []).find(p => p.sha && (p.sha === h || head.startsWith(p.sha) || p.sha.startsWith(h)));
    return typeof hit?.number === 'number' ? hit.number : null;
  };
  return (
    <section className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-2">
      <h3 className="font-bold text-white">История обновлений</h3>
      {!history.length && <p className="text-sm text-gray-400">Архив пока пуст. Завершённые операции сохраняются перед следующей проверкой.</p>}
      {history.map(item => <details key={item.id} className="rounded-lg border border-gray-800 p-3 text-sm">
        <summary className="cursor-pointer text-gray-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 rounded">{fmtVerPr(item.current_version, prFor(item.old_head))} → {item.target_version ? fmtVerPr(item.target_version, prFor(item.new_head || item.remote_head)) : (item.remote_head ? `#${item.remote_head.slice(0, 8)}` : '—')} · {updateStateLabel(item.state)} · {formatDate(item.finished_at || item.updated_at)}</summary>
        <div className="mt-3"><UpdateReport item={item} prFor={prFor} /></div>
        <button className="mt-3 rounded border border-gray-600 px-3 py-1 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400" onClick={() => onCopy(item)}>
          Копировать отчёт
        </button>
      </details>)}
      {copyStatus && <p role="status" className="text-sm text-gray-300">{copyStatus}</p>}
    </section>
  );
}
