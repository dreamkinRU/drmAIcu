import { useEffect, useState } from 'react';
import { getPrefs } from '../../utils/prefs';
import { POLL_INTERVALS } from '../../utils/constants';
import type { ObsAlert, ObsSummaryMetric, ObsSummaryResponse, ObsSummaryStatus } from '../../types';

const STATUS_STYLE: Record<ObsSummaryStatus, string> = {
  OK: 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300',
  DEGRADED: 'bg-yellow-500/10 border-yellow-500/40 text-yellow-300',
  UNAVAILABLE: 'bg-red-500/10 border-red-500/40 text-red-300',
};

function StatusBadge({ status }: { status: ObsSummaryStatus }) {
  return (
    <span className={`px-2 py-0.5 rounded-md text-[11px] font-semibold border whitespace-nowrap ${STATUS_STYLE[status]}`}>
      {status}
    </span>
  );
}

function MetricRow({ m }: { m: ObsSummaryMetric }) {
  const color = m.ok === null ? 'text-gray-400' : m.ok ? 'text-emerald-300' : 'text-red-300';
  const value = m.value === null ? '—' : String(m.value);
  const op = m.op === 'le' ? '≤' : '≥';
  return (
    <div className={`flex justify-between gap-2 text-[11px] font-mono ${color}`}>
      <span className="truncate" title={m.metric}>{m.metric}</span>
      <span className="whitespace-nowrap">{value} {op} {m.threshold}</span>
    </div>
  );
}

export default function ObsSummaryPanel() {
  const [data, setData] = useState<ObsSummaryResponse | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const res = await fetch('/api/obs/summary', { cache: 'no-store' });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const j = (await res.json()) as ObsSummaryResponse;
        if (!alive) return;
        setData(j.success ? j : null);
        setErr(j.success ? null : j.error || 'error');
      } catch (e) {
        if (alive) setErr(String(e));
      }
    };
    void load();
    const iv = setInterval(() => { if (!document.hidden) void load(); }, POLL_INTERVALS.OBS_SUMMARY);
    return () => {
      alive = false;
      clearInterval(iv);
    };
  }, []);

  const domains = data ? Object.values(data.domains) : [];

  return (
    <section className="rounded-xl border border-gray-700/60 bg-gray-900/40 p-4">
      <div className="flex items-center justify-between flex-wrap gap-2 mb-2">
        <h3 className="text-sm font-bold text-cyan-300">
          R-179 · OBS-дашборд «этап / порог / результат» · /api/obs/summary
          {data?.correlation_id ? ` · cid ${data.correlation_id}` : ''}
        </h3>
        {data && <StatusBadge status={data.status} />}
      </div>
      {err && <p className="text-xs text-red-300 mb-2">{err}</p>}
      {data && data.alerts.active.length > 0 && (
        <div className="mb-3 rounded-lg border border-red-500/40 bg-red-500/5 p-2 space-y-1" data-testid="obs-alerts">
          <div className="text-[11px] font-bold text-red-300">Активные алерты ({data.alerts.active.length}) · /api/obs/alerts</div>
          {data.alerts.active.slice(0, 8).map((a, i) => {
            const al = a as unknown as ObsAlert;
            const sevCls = al.severity === 'critical' ? 'border-red-500/60 text-red-300 bg-red-500/15'
              : al.severity === 'warn' ? 'border-yellow-500/50 text-yellow-300 bg-yellow-500/10'
              : 'border-gray-500/50 text-gray-300 bg-gray-500/10';
            return (
              <div key={i} className="flex items-center gap-2 text-[11px] font-mono text-gray-300" data-testid={`obs-alert-${i}`}>
                <span className={`px-1.5 py-0.5 rounded border text-[10px] font-bold ${sevCls}`}>{String(al.severity || 'warn').toUpperCase()}</span>
                <span className="truncate" title={String(al.name)}>{String(al.name)}</span>
                <span className="text-gray-500 whitespace-nowrap">{String(al.metric)}: {String(al.value)} {String(al.op)} {String(al.threshold)}</span>
              </div>
            );
          })}
        </div>
      )}
      {data && (
        <div className="overflow-x-auto">
          <table className="w-full text-xs border-collapse">
            <thead>
              <tr className="text-left text-gray-400 border-b border-gray-700/60">
                <th className="py-1 pr-3 font-semibold">Этап</th>
                <th className="py-1 pr-3 font-semibold">Метрики → пороги (§10.1)</th>
                <th className="py-1 font-semibold">Статус</th>
              </tr>
            </thead>
            <tbody>
              {domains.map(d => (
                <tr key={d.domain} className="border-b border-gray-800/60 align-top">
                  <td className="py-2 pr-3 font-mono text-gray-200 whitespace-nowrap">{d.domain}</td>
                  <td className="py-2 pr-3 min-w-[220px]">
                    {d.metrics.length === 0 && <span className="text-gray-500">—</span>}
                    <div className="space-y-0.5">
                      {d.metrics.map(m => <MetricRow key={m.metric} m={m} />)}
                    </div>
                    {d.error && <div className="text-[11px] text-red-300 mt-1">{d.error}</div>}
                  </td>
                  <td className="py-2"><StatusBadge status={d.status} /></td>
                </tr>
              ))}
              <tr className="border-b border-gray-800/60 align-top">
                <td className="py-2 pr-3 font-mono text-gray-200 whitespace-nowrap">vibe</td>
                <td className="py-2 pr-3 text-[11px] font-mono text-gray-300">
                  {data.vibe.available === false
                    ? 'нет state (UNAVAILABLE)'
                    : `runs=${String(data.vibe.runs_total ?? '—')} 1st-iter=${String(data.vibe.first_iteration_success_rate ?? '—')} success=${String(data.vibe.success_rate ?? '—')} tokens=${String(data.vibe.tokens_total ?? '—')}`}
                </td>
                <td className="py-2"><StatusBadge status={data.vibe.status} /></td>
              </tr>
              <tr className="align-top">
                <td className="py-2 pr-3 font-mono text-gray-200 whitespace-nowrap">alerts</td>
                <td className="py-2 pr-3 text-[11px] font-mono text-gray-300">
                  checked={data.alerts.checked ?? 0} active={data.alerts.active.length}
                  {data.alerts.active.slice(0, 5).map((a, i) => (
                    <span key={i} className="block text-yellow-300">{String(a.name)} ({String(a.severity)})</span>
                  ))}
                </td>
                <td className="py-2"><StatusBadge status={data.alerts.status} /></td>
              </tr>
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
