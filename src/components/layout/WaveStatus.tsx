import { useEffect, useState } from 'react';
import { loadWavesApi, type WaveInfo } from '../../services/api';

const DOT: Record<string, string> = {
  done: 'bg-emerald-400',
  doing: 'bg-amber-400',
  pending: 'bg-gray-600',
};

/** 5.1 Stage 6: компактный индикатор этапов волны в шапке (аддитивно, эталон не тронут). */
export default function WaveStatus() {
  const [waves, setWaves] = useState<WaveInfo[]>([]);
  useEffect(() => {
    let alive = true;
    void loadWavesApi().then((w) => { if (alive) setWaves(w); });
    const id = setInterval(() => { void loadWavesApi().then((w) => { if (alive) setWaves(w); }); }, 15000);
    return () => { alive = false; clearInterval(id); };
  }, []);
  if (!waves.length) return null;
  return (
    <span className="inline-flex items-center gap-1" data-testid="wave-status"
      title={waves.map((w) => `v${w.wave} #${w.pr ?? '—'} ${w.progress.done}/${w.progress.total}: ` +
        w.stages.map((s) => `${s.id}${s.status === 'done' ? '✓' : s.status === 'doing' ? '…' : '·'}`).join(' ')).join(' | ')}>
      {waves.map((w) => (
        <span key={w.wave} className="inline-flex items-center gap-0.5 rounded-md border border-gray-700 bg-gray-800/60 px-1.5 h-6">
          <span className="text-[10px] font-mono font-bold text-gray-300">v{w.wave}</span>
          {w.stages.map((s) => (
            <span key={s.id} className={`w-1.5 h-1.5 rounded-full ${DOT[s.status]}`} title={`stage ${s.id} ${s.name}: ${s.status}`} />
          ))}
        </span>
      ))}
    </span>
  );
}
