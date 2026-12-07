import { useEffect, useMemo, useState } from 'react';
import { fetchPrConflicts, resolvePrConflict } from '../../services/api';
import type { PrConflictFile, PrFileResolution, PrHunkChoice, ResolvePrResult } from '../../types';

type HunkChoice = { choice: PrHunkChoice; text: string };

export default function ConflictResolverModal({ number, onClose, onResolved }: { number: number; onClose: () => void; onResolved: (res: ResolvePrResult) => void }) {
  const [files, setFiles] = useState<PrConflictFile[] | null>(null);
  const [loadError, setLoadError] = useState('');
  const [sel, setSel] = useState(0);
  const [choices, setChoices] = useState<Record<string, Record<number, HunkChoice>>>({});
  const [resolved, setResolved] = useState<Record<string, boolean>>({});
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<ResolvePrResult | null>(null);

  useEffect(() => {
    let alive = true;
    void (async () => {
      const res = await fetchPrConflicts(number);
      if (!alive) return;
      if (res && res.success && res.files) {
        setFiles(res.files);
        setMessage(`Resolve conflict in ${res.files.map(f => f.path).slice(0, 3).join(', ')} (ADR-17) — PR #${number}`);
      } else {
        setLoadError((res && res.error) || 'не удалось получить конфликты');
      }
    })();
    return () => { alive = false; };
  }, [number]);

  const cur = files && files.length > 0 ? files[Math.min(sel, files.length - 1)] : null;

  const setChoice = (path: string, hunkId: number, choice: PrHunkChoice, text?: string) => {
    setChoices(prev => {
      const file = prev[path] || {};
      const old = file[hunkId];
      let nextText = text;
      if (choice === 'both' && nextText === undefined) {
        const f = files?.find(x => x.path === path);
        const h = f?.hunks.find(x => x.id === hunkId);
        nextText = ((h?.ours || []).join('\n') + '\n' + (h?.theirs || []).join('\n'));
      }
      return { ...prev, [path]: { ...file, [hunkId]: { choice, text: nextText ?? old?.text ?? '' } } };
    });
  };

  const fileDone = (f: PrConflictFile) => f.hunks.every(h => choices[f.path]?.[h.id]?.choice);
  const allDone = useMemo(() => (files || []).length > 0 && files!.every(f => resolved[f.path] && fileDone(f)), [files, choices, resolved]);

  const submit = async () => {
    if (!files || busy || !allDone) return;
    setBusy(true);
    setError('');
    const resolutions: PrFileResolution[] = files.map(f => ({
      path: f.path,
      resolved: true,
      hunks: f.hunks.map(h => ({ id: h.id, choice: choices[f.path][h.id].choice, text: choices[f.path][h.id].text })),
    }));
    const res = await resolvePrConflict(number, resolutions, message.trim() || undefined);
    setBusy(false);
    if (res && res.success) {
      setResult(res);
      onResolved(res);
    } else {
      setError((res && (res.error || res.code)) || 'ошибка резолюции');
    }
  };

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-black/70 p-4" data-testid="cr-modal" onClick={onClose}>
      <div className="flex max-h-[90vh] w-full max-w-5xl flex-col overflow-hidden rounded-xl border border-gray-700 bg-gray-950 shadow-2xl" onClick={e => e.stopPropagation()}>
        <div className="flex items-center justify-between border-b border-gray-800 px-4 py-2">
          <b className="text-sm text-gray-100">Разрешение конфликта PR #{number} (ADR-17)</b>
          <button type="button" data-testid="cr-close" onClick={onClose} className="text-gray-500 hover:text-white">✕</button>
        </div>
        {loadError && <div role="alert" data-testid="cr-load-error" className="border-b border-red-500/40 bg-red-500/10 px-4 py-2 text-xs text-red-300">{loadError}</div>}
        <div className="flex min-h-0 flex-1">
          <div className="w-56 shrink-0 space-y-1 overflow-y-auto border-r border-gray-800 p-2" data-testid="cr-filelist">
            {(files || []).map((f, i) => (
              <button
                key={f.path}
                type="button"
                data-testid={`cr-file-${i}`}
                onClick={() => setSel(i)}
                className={`block w-full truncate rounded-md px-2 py-1 text-left text-[11px] ${i === sel ? 'bg-sky-500/20 text-sky-200' : 'text-gray-400 hover:bg-gray-800'}`}
                title={f.path}
              >
                {resolved[f.path] && fileDone(f) ? '✓ ' : ''}{f.path} <span className="text-gray-600">({f.hunks.length})</span>
              </button>
            ))}
            {files && files.length === 0 && <div className="px-2 text-[11px] text-gray-500">Нет конфликтов</div>}
            {!files && !loadError && <div className="px-2 text-[11px] text-gray-500">Загрузка…</div>}
          </div>
          <div className="min-w-0 flex-1 overflow-y-auto p-3" data-testid="cr-diff">
            {cur && (
              <div className="space-y-3">
                <div className="font-mono text-[11px] text-gray-400">{cur.path}</div>
                {cur.hunks.map(h => {
                  const c = choices[cur.path]?.[h.id];
                  return (
                    <div key={h.id} className="overflow-hidden rounded-lg border border-gray-800" data-testid={`cr-hunk-${h.id}`}>
                      <div className="bg-red-500/10 px-2 py-1 font-mono text-[10px] text-red-300">main (ours)</div>
                      <pre className="overflow-x-auto bg-gray-900/60 px-2 py-1 font-mono text-[10px] text-red-200/80">{h.ours.join('\n') || '(пусто)'}</pre>
                      <div className="bg-emerald-500/10 px-2 py-1 font-mono text-[10px] text-emerald-300">PR (theirs)</div>
                      <pre className="overflow-x-auto bg-gray-900/60 px-2 py-1 font-mono text-[10px] text-emerald-200/80">{h.theirs.join('\n') || '(пусто)'}</pre>
                      <div className="flex flex-wrap items-center gap-3 border-t border-gray-800 bg-gray-950 px-2 py-1 text-[10px]">
                        {(['ours', 'theirs', 'both'] as PrHunkChoice[]).map(ch => (
                          <label key={ch} className="flex items-center gap-1 text-gray-300">
                            <input
                              type="radio"
                              name={`cr-hunk-${cur.path}-${h.id}`}
                              data-testid={`cr-choice-${h.id}-${ch}`}
                              checked={c?.choice === ch}
                              onChange={() => setChoice(cur.path, h.id, ch)}
                            />
                            {ch === 'ours' ? 'Оставить main' : ch === 'theirs' ? 'Взять PR' : 'Оба варианта'}
                          </label>
                        ))}
                      </div>
                      {c?.choice === 'both' && (
                        <textarea
                          data-testid={`cr-both-text-${h.id}`}
                          className="w-full border-t border-gray-800 bg-gray-900 px-2 py-1 font-mono text-[10px] text-gray-200"
                          rows={Math.min(12, Math.max(3, (c.text || '').split('\n').length))}
                          value={c.text}
                          onChange={e => setChoice(cur.path, h.id, 'both', e.target.value)}
                        />
                      )}
                    </div>
                  );
                })}
                <button
                  type="button"
                  data-testid="cr-mark-resolved"
                  disabled={!fileDone(cur)}
                  onClick={() => setResolved(prev => ({ ...prev, [cur.path]: true }))}
                  className="rounded-md border border-emerald-500/50 bg-emerald-500/10 px-3 py-1 text-[11px] font-bold text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-40"
                >
                  {resolved[cur.path] ? '✓ Файл решён' : 'Отметить файл решённым'}
                </button>
              </div>
            )}
          </div>
        </div>
        <div className="space-y-2 border-t border-gray-800 px-4 py-2">
          {error && <div role="alert" data-testid="cr-error" className="text-[11px] text-red-300">{error}</div>}
          {result && <div role="status" data-testid="cr-result" className="text-[11px] text-emerald-300">✓ Резолюция запушена в {result.head_ref}: {String(result.head || '').slice(0, 7)}</div>}
          <input
            type="text"
            data-testid="cr-message"
            value={message}
            onChange={e => setMessage(e.target.value)}
            placeholder="Сообщение коммита"
            className="w-full rounded-md border border-gray-700 bg-gray-900 px-2 py-1 text-[11px] text-gray-200"
          />
          <div className="flex items-center justify-between">
            <span className="text-[10px] text-gray-500">Коммит уйдёт в ветку PR (--force-with-lease), main не трогаем; CI перезапустится.</span>
            <button
              type="button"
              data-testid="cr-submit"
              disabled={busy || !allDone || !!result}
              onClick={() => void submit()}
              className="rounded-lg border border-sky-400/60 bg-sky-400/10 px-3 py-1 text-xs font-bold text-sky-300 hover:bg-sky-400/20 disabled:opacity-40"
            >
              {busy ? '…' : result ? 'Готово' : 'Залить резолюцию в ветку PR'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
