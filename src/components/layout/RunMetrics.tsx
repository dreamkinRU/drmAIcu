import { useCallback, useEffect, useState } from 'react';
import { loadRunsApi, loadRunActiveApi, cancelRunApi, type RunMetric } from '../../services/api';
import { t } from '../../i18n';

/** 5.2 Stage 6 (ui-phases): compact-индикатор последнего запуска агента в шапке (additive, эталон не тронут).
 *  Wave 12 (R-186): кнопка отмены активного run. Wave 13 (R-187): popover с историей запусков. */
export default function RunMetrics() {
  const [last, setLast] = useState<RunMetric | null>(null);
  const [runs, setRuns] = useState<RunMetric[]>([]);
  const [active, setActive] = useState(false);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    let alive = true;
    const tick = () => {
      if (!alive) return;
      void loadRunsApi(1).then((r) => { if (alive) setLast(r.length ? r[r.length - 1] : null); });
      void loadRunActiveApi().then((a) => { if (alive) setActive(a); });
    };
    tick();
    const id = setInterval(tick, 15000);
    return () => { alive = false; clearInterval(id); };
  }, []);
  const refresh = useCallback(() => {
    void loadRunsApi(1).then((r) => setLast(r.length ? r[r.length - 1] : null));
    void loadRunActiveApi().then(setActive);
  }, []);
  const onToggle = useCallback(() => {
    setOpen((o) => {
      if (!o) void loadRunsApi(10).then(setRuns);
      return !o;
    });
  }, []);
  const onCancel = useCallback(async () => {
    if (busy) return;
    setBusy(true);
    try {
      let r = await cancelRunApi();
      if (r && !r.success && r.code === 'confirmation_required' && r.confirmation_id) {
        if (window.confirm(t('header.cancelRunConfirm'))) {
          r = await cancelRunApi(r.confirmation_id);
        }
      }
      if (r && r.success && r.cancelled) refresh();
    } finally {
      setBusy(false);
    }
  }, [busy, refresh]);
  if (!last && !active) return null;
  const label = last ? `${last.mode} ${last.provider}/${last.model} · ${last.elapsed_sec}s · ttft ${last.ttft_sec}s · ${last.tokens} tok · ${last.tps} t/s` : '';
  return (
    <span className="relative inline-flex items-center" data-testid="run-metrics-wrap">
      <button
        type="button"
        data-testid="run-metrics"
        onClick={onToggle}
        className="inline-flex items-center h-6 px-1.5 rounded-md border border-gray-700 bg-gray-800/60 text-[10px] font-mono text-gray-300 hover:border-gray-500"
        title={label || t('header.runHistory')}
      >
        {last && (
          <>
            <span className="text-emerald-400 font-bold">{last.mode}</span>
            <span className="ml-1 truncate max-w-[10rem]">{last.provider}/{last.model}</span>
            <span className="ml-1 text-gray-400">{last.tps} t/s</span>
          </>
        )}
        {active && (
          <span
            role="button"
            tabIndex={0}
            data-testid="cancel-run"
            onClick={(e) => { e.stopPropagation(); void onCancel(); }}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.stopPropagation(); void onCancel(); } }}
            title={t('header.cancelRun')}
            className="ml-1 inline-flex items-center justify-center w-4 h-4 rounded hover:bg-red-500/20 text-red-400 cursor-pointer"
          >✕</span>
        )}
      </button>
      {open && (
        <span
          data-testid="run-metrics-popover"
          className="absolute top-8 right-0 z-50 w-[24rem] rounded-xl border border-gray-700 bg-gray-900/95 backdrop-blur-md p-3 shadow-2xl text-left"
        >
          <span className="block text-[10px] font-bold uppercase tracking-wider text-gray-500 mb-2">{t('header.runHistory')}</span>
          {runs.length === 0 && <span className="text-[11px] text-gray-500">{t('header.noRuns')}</span>}
          {runs.map((r, i) => (
            <span key={i} className="block border-t border-gray-800/70 py-1 text-[11px] font-mono text-gray-300">
              <span className="text-emerald-400 font-bold">{r.mode}</span>{' '}
              <span className="truncate">{r.provider}/{r.model}</span>{' '}
              <span className="text-gray-500">{r.elapsed_sec}s · ttft {r.ttft_sec}s · {r.tokens} tok · {r.tps} t/s</span>
            </span>
          ))}
        </span>
      )}
    </span>
  );
}
