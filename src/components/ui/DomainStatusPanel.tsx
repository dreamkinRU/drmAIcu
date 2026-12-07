import { useEffect, useState } from 'react';
import { getPrefs } from '../../utils/prefs';
import { POLL_INTERVALS } from '../../utils/constants';
import { t } from '../../i18n';
import WarningIcon from './WarningIcon';
import type { DomainStatusResponse } from '../../types';

interface DomainStatusPanelProps {
  title: string;
  url: string;
  intervalMs?: number;
}

const SKIP_KEYS = new Set(['success', 'correlation_id', 'generated_at']);

function renderValue(v: unknown): string {
  if (v === null || v === undefined) return '—';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}

export default function DomainStatusPanel({ title, url, intervalMs }: DomainStatusPanelProps) {
  const [data, setData] = useState<DomainStatusResponse | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const res = await fetch(url, { cache: 'no-store' });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const j = (await res.json()) as DomainStatusResponse;
        if (!alive) return;
        setData(j.success ? j : null);
        setErr(j.success ? null : j.error || 'error');
      } catch (e) {
        if (alive) setErr(String(e));
      }
    };
    void load();
    const iv = setInterval(() => { if (!document.hidden) void load(); }, intervalMs ?? POLL_INTERVALS.DOMAIN_STATUS);
    return () => {
      alive = false;
      clearInterval(iv);
    };
  }, [url, intervalMs]);

  const entries = data ? Object.entries(data).filter(([k]) => !SKIP_KEYS.has(k)) : [];

  return (
    <section className="rounded-xl border border-gray-700/60 bg-gray-900/40 p-4">
      <div className="flex items-center justify-between flex-wrap gap-2 mb-2">
        <h3 className="text-sm font-bold text-emerald-300">{title}</h3>
        <div className="flex items-center gap-2">
          <span
            className={`px-2 py-0.5 rounded-md text-[11px] font-semibold border ${
              err
                ? 'bg-red-500/10 border-red-500/40 text-red-300'
                : 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300'
            }`}
          >
            {err ? <><WarningIcon /> ошибка</> : data ? '● live' : '…'}
          </span>
          <button
            type="button"
            onClick={() => setOpen(o => !o)}
            aria-expanded={open}
            className="px-2 py-0.5 rounded-md text-[11px] font-semibold border border-gray-600 text-gray-300 hover:border-gray-400"
          >
            {open ? t('domain.hideDetails') : t('domain.showDetails')}
          </button>
        </div>
      </div>
      {err && <p className="text-xs text-red-300 mb-2">{err}</p>}
      {data && open && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
          {entries.map(([k, v]) => (
            <div key={k} className="rounded-lg bg-gray-800/50 border border-gray-700/50 p-2">
              <div className="text-[11px] text-gray-400 font-mono mb-1">{k}</div>
              {typeof v === 'object' && v !== null ? (
                <pre className="text-[11px] text-gray-200 overflow-x-auto max-h-40 whitespace-pre-wrap break-all">
                  {JSON.stringify(v, null, 1).slice(0, 1200)}
                </pre>
              ) : (
                <div className="text-xs text-gray-100 font-mono break-all">{renderValue(v)}</div>
              )}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
