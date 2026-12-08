import { useCallback, useEffect, useState } from 'react';
import { loadRunsApi, loadRunActiveApi, cancelRunApi, type RunMetric } from '../../services/api';
import { t } from '../../i18n';

/** 5.2 Stage 6 (ui-phases): compact-индикатор последнего запуска агента в шапке (additive, эталон не тронут).
 *  Wave 12 (R-186): рядом кнопка отмены активного run (POST /api/agents/cancel, single-use token). */
export default function RunMetrics() {
  const [last, setLast] = useState<RunMetric | null>(null);
  const [active, setActive] = useState(false);
  const [busy, setBusy] = useState(false);
  const refresh = useCallback(() => {
    void loadRunsApi(1).then((r) => setLast(r.length ? r[r.length - 1] : null));
    void loadRunActiveApi().then(setActive);
  }, []);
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
    <span data-testid="run-metrics"
      className="inline-flex items-center h-6 px-1.5 rounded-md border border-gray-700 bg-gray-800/60 text-[10px] font-mono text-gray-300"
      title={label}>
      {last && (
        <>
          <span className="text-emerald-400 font-bold">{last.mode}</span>
          <span className="ml-1 truncate max-w-[10rem]">{last.provider}/{last.model}</span>
          <span className="ml-1 text-gray-400">{last.tps} t/s</span>
        </>
      )}
      {active && (
        <button
          type="button"
          data-testid="cancel-run"
          onClick={onCancel}
          disabled={busy}
          title={t('header.cancelRun')}
          className="ml-1 inline-flex items-center justify-center w-4 h-4 rounded hover:bg-red-500/20 text-red-400 disabled:opacity-50"
        >✕</button>
      )}
    </span>
  );
}
