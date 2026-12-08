import { useEffect, useState } from 'react';
import { loadWavesApi, type WaveInfo } from '../../services/api';
import { t } from '../../i18n';

const DOT: Record<string, string> = {
  done: 'bg-emerald-400',
  doing: 'bg-amber-400',
  pending: 'bg-gray-600',
};

const STAGE_LABEL: Record<string, string> = {
  done: 'header.stageDone',
  doing: 'header.stageDoing',
  pending: 'header.stagePending',
};

/** 5.1 Stage 6: compact-индикатор этапов волн в шапке (additive, эталон не тронут).
 *  Wave 13 (R-188): popover со списком волн/этапов по клику. */
export default function WaveStatus() {
  const [waves, setWaves] = useState<WaveInfo[]>([]);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    let alive = true;
    void loadWavesApi().then((w) => { if (alive) setWaves(w); });
    const id = setInterval(() => { void loadWavesApi().then((w) => { if (alive) setWaves(w); }); }, 30000);
    return () => { alive = false; clearInterval(id); };
  }, []);
  if (!waves.length) return null;
  return (
    <span className="relative inline-flex items-center" data-testid="wave-status-wrap">
      <button
        type="button"
        data-testid="wave-status"
        onClick={() => setOpen((o) => !o)}
        className="inline-flex items-center gap-1 hover:opacity-80"
        title={waves.map((w) => `v${w.wave} #${w.pr ?? '—'} ${w.progress.done}/${w.progress.total}: ` +
          w.stages.map((s) => `${s.id}${s.status === 'done' ? '✓' : s.status === 'doing' ? '…' : '·'}`).join(' ')).join(' | ')}
      >
        {waves.map((w) => (
          <span key={w.wave} className="inline-flex items-center gap-0.5 rounded-md border border-gray-700 bg-gray-800/60 px-1.5 h-6">
            <span className="text-[10px] font-mono font-bold text-gray-300">v{w.wave}</span>
            {w.stages.map((s) => (
              <span key={s.id} className={`w-1.5 h-1.5 rounded-full ${DOT[s.status]}`} title={`stage ${s.id} ${s.name}: ${s.status}`} />
            ))}
          </span>
        ))}
      </button>
      {open && (
        <span
          data-testid="wave-status-popover"
          className="absolute top-8 right-0 z-50 w-[22rem] rounded-xl border border-gray-700 bg-gray-900/95 backdrop-blur-md p-3 shadow-2xl text-left"
        >
          <span className="block text-[10px] font-bold uppercase tracking-wider text-gray-500 mb-2">{t('header.wavesTitle')}</span>
          {waves.map((w) => (
            <span key={w.wave} className="block border-t border-gray-800/70 py-1">
              <span className="text-[11px] font-mono font-bold text-gray-200">v{w.wave}</span>
              <span className="ml-1 text-[10px] text-gray-500">{w.progress.done}/{w.progress.total}{w.pr ? ` · PR #${w.pr}` : ''}</span>
              <span className="block mt-0.5">
                {w.stages.map((s) => (
                  <span key={s.id} className="inline-flex items-center gap-1 mr-2 text-[10px] text-gray-400">
                    <span className={`w-1.5 h-1.5 rounded-full ${DOT[s.status]}`} />
                    {s.id}.{s.name} · {t(STAGE_LABEL[s.status] || 'header.stagePending')}
                  </span>
                ))}
              </span>
            </span>
          ))}
        </span>
      )}
    </span>
  );
}
