import { useEffect, useState } from 'react';
import { loadRunsApi, type RunMetric } from '../../services/api';

/** 5.2 Stage 6 (ui-phases): компактный индикатор последнего запуска агента в шапке (additive, эталон не тронут). */
export default function RunMetrics() {
  const [last, setLast] = useState<RunMetric | null>(null);
  useEffect(() => {
    let alive = true;
    const tick = () => { void loadRunsApi(1).then((r) => { if (alive) setLast(r.length ? r[r.length - 1] : null); }); };
    tick();
    const id = setInterval(tick, 15000);
    return () => { alive = false; clearInterval(id); };
  }, []);
  if (!last) return null;
  const label = `${last.mode} ${last.provider}/${last.model} · ${last.elapsed_sec}s · ttft ${last.ttft_sec}s · ${last.tokens} tok · ${last.tps} t/s`;
  return (
    <span data-testid="run-metrics"
      className="inline-flex items-center h-6 px-1.5 rounded-md border border-gray-700 bg-gray-800/60 text-[10px] font-mono text-gray-300"
      title={label}>
      <span className="text-emerald-400 font-bold">{last.mode}</span>
      <span className="ml-1 truncate max-w-[10rem]">{last.provider}/{last.model}</span>
      <span className="ml-1 text-gray-400">{last.tps} t/s</span>
    </span>
  );
}
