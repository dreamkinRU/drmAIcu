import { useEffect, useReducer, useState } from 'react';
import type { TabId, LogEntry } from '../../types';
import { fetchElevation } from '../../services/api';
import Tooltip from '../ui/Tooltip';
import { t } from '../../i18n';
import { usePrefs, updatePrefs, vis } from '../../utils/prefs';
import type { UiPrefs } from '../../utils/prefs';
import { useSystemResources } from '../../hooks/useSystemResources';
import { useTimerStats } from '../../utils/timerRegistry';
import EditWrap from '../ui/EditWrap';
import type { TimerStats } from '../../utils/timerRegistry';
import { FOOTER_ROW_H } from '../../utils/layout';

interface FooterProps {
  setActiveTab: (tab: TabId) => void;
  restarting: boolean;
  onRestart: () => void;
  logs: LogEntry[];
  selectedModel: string;
  patchStats: { pending?: number } | null;
  agentsActive: number;
  agentsTotal: number;
  ollamaStatus: 'checking' | 'online' | 'offline';
}

function Sparkline({ values, color, domain }: { values: (number | null)[]; color: string; domain?: [number, number] }) {
  const pts = values.filter((v): v is number => v !== null && Number.isFinite(v));
  if (pts.length < 2) return <svg width="64" height="21" aria-hidden="true" />;
  const min = domain ? domain[0] : Math.min(...pts);
  const max = domain ? domain[1] : Math.max(...pts);
  const span = max - min || 1;
  const step = 64 / (values.length - 1);
  const coords = values
    .map((v, i) => (v === null || !Number.isFinite(v) ? null : [i * step, 18 - ((Math.min(Math.max(v, min), max) - min) / span) * 16]))
    .filter((p): p is [number, number] => p !== null);
  const points = coords.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
  return (
    <svg width="64" height="21" aria-hidden="true">
      <polyline points={points} fill="none" stroke={color} strokeWidth="1.5" strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

function MetricSeg({
  label, value, sub, tooltip, color, samples, domain, extra,
}: {
  label: string;
  value: string;
  sub?: string;
  tooltip: string;
  color: string;
  samples: Array<{ key: number | null }>;
  domain?: [number, number];
  extra?: React.ReactNode;
}) {
  const values = samples.map(s => s.key);
  return (
    <Tooltip text={tooltip} position="top">
      <div className="flex items-center gap-1.5 px-1.5 h-7 rounded-md bg-gray-800/40 hover:bg-gray-800/70 select-none">
        <span className="text-[10px] font-bold text-gray-500 uppercase tracking-wide w-14 truncate">{label}</span>
        <span className="text-xs font-mono font-bold text-gray-200 whitespace-nowrap">{value}</span>
        <Sparkline values={values} color={color} domain={domain} />
        {extra}
        {sub && <span className="text-[10px] font-mono text-gray-500 whitespace-nowrap">{sub}</span>}
      </div>
    </Tooltip>
  );
}

function fmtUptime(sec: number | null | undefined): string {
  if (!sec || sec <= 0) return '—';
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = Math.floor(sec % 60);
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

const TIMER_ROWS: { key: keyof UiPrefs; labelKey: string; options: number[]; liveKey?: string }[] = [
  { key: 'updatesPollActiveSec', labelKey: 'settings.updatesPollActiveSec', options: [3, 5, 10, 15, 30, 60], liveKey: 'versions' },
  { key: 'updatesPollIdleSec', labelKey: 'settings.updatesPollIdleSec', options: [10, 15, 30, 60, 120, 300], liveKey: 'versions' },
  { key: 'updatesLocalPollSec', labelKey: 'settings.updatesLocalPollSec', options: [0, 10, 30, 60, 120, 300] },
  { key: 'resourcesPollSec', labelKey: 'settings.resourcesPollSec', options: [5, 10, 15, 30, 60], liveKey: 'resources' },
  { key: 'logsPollSec', labelKey: 'settings.logsPollSec', options: [5, 10, 15, 30, 60], liveKey: 'logs' },
  { key: 'logsTailLines', labelKey: 'settings.logsTailLines', options: [50, 100, 200, 500, 1000, 2000], liveKey: 'logs' },
];

function fmtClock(ts: number | null): string {
  if (!ts) return '—';
  const d = new Date(ts);
  const p = (n: number) => String(n).padStart(2, '0');
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

function RingIcon({ frac, color, label }: { frac: number; color: string; label: string }) {
  const size = 18;
  const r = 7;
  const c = 2 * Math.PI * r;
  const f = Math.max(0, Math.min(1, frac));
  return (
    <span className="relative inline-flex items-center justify-center shrink-0" style={{ width: size, height: size }} aria-hidden="true">
      <svg width={size} height={size} viewBox="0 0 18 18" className="-rotate-90 absolute inset-0">
        <circle cx="9" cy="9" r={r} fill="none" strokeWidth="2" className="stroke-gray-700" />
        <circle cx="9" cy="9" r={r} fill="none" stroke={color} strokeWidth="2" strokeLinecap="round"
          strokeDasharray={`${f * c} ${c}`} />
      </svg>
      <span className="text-[8px] leading-none">{label}</span>
    </span>
  );
}

function ringFrac(s: TimerStats | undefined, now: number): number {
  if (!s || !s.nextAt || s.intervalSec <= 0) return 0;
  return 1 - Math.max(0, Math.min(1, (s.nextAt - now) / (s.intervalSec * 1000)));
}

function TimersPult({ prefs }: { prefs: UiPrefs }) {
  const stats = useTimerStats();
  const [open, setOpen] = useState(false);
  const [, force] = useReducer((x: number) => x + 1, 0);
  useEffect(() => {
    const id = window.setInterval(force, 1000);
    return () => window.clearInterval(id);
  }, []);
  const now = Date.now();
  const v = stats['versions'];
  const res = stats['resources'];
  const logs = stats['logs'];
  const vState = !v ? '—' : v.paused ? t('footer.paused') : (v.intervalSec === prefs.updatesPollActiveSec ? t('footer.activeTab') : t('footer.background'));

  const chip = (s: TimerStats | undefined, icon: string, ring: React.ReactNode, title: string) => (
    <Tooltip text={title} position="top">
      <span className="flex items-center gap-1 px-1.5 h-7 rounded-md bg-gray-800/40 select-none">
        {ring ?? <span className="text-[11px]" aria-hidden="true">{icon}</span>}
        <span className="text-xs font-mono font-bold text-gray-200 whitespace-nowrap">{fmtClock(s?.nextAt ?? null)}</span>
      </span>
    </Tooltip>
  );

  return (
    <div className="relative flex items-center" data-testid="footer-timers">
      <button
        type="button"
        data-testid="footer-timers-toggle"
        onClick={() => setOpen(o => !o)}
        className="flex items-center gap-1 px-1.5 h-7 rounded-md bg-gray-800/40 hover:bg-gray-800/70 border border-transparent hover:border-emerald-400/40"
        title={t('footer.timersHint')}
      >
        <RingIcon frac={ringFrac(v, now)} color="#34d399" label="⏱" />
        <span className="text-[10px] font-bold text-gray-400">{t('footer.versions')}</span>
        <span className="text-xs font-mono font-bold text-gray-200 whitespace-nowrap">{fmtClock(v?.nextAt ?? null)}</span>
        <span className="text-[9px] font-mono text-gray-500 whitespace-nowrap">{vState} · {v ? `${v.intervalSec}с` : ''}{v?.paused ? ' ⏸' : ''}</span>
      </button>
      <span className="w-px h-4 bg-gray-700/70 mx-0.5" aria-hidden="true" />
      {chip(res, '⟳', null, `${t('settings.resourcesPollSec')}: ${prefs.resourcesPollSec}с · ${t('footer.next')} ${fmtClock(res?.nextAt ?? null)}`)}
      <span className="w-px h-4 bg-gray-700/70 mx-0.5" aria-hidden="true" />
      {chip(logs, '📜', null, `${t('settings.logsPollSec')}: ${prefs.logsPollSec}с · ${t('footer.next')} ${fmtClock(logs?.nextAt ?? null)}`)}

      {open && (
        <div className="absolute bottom-8 right-0 z-50 w-[26rem] rounded-xl border border-gray-700 bg-gray-900/95 backdrop-blur-md p-3 shadow-2xl" data-testid="footer-timers-popover">
          <div className="text-[10px] font-bold uppercase tracking-wider text-gray-500 mb-2">{t('footer.timers')}</div>
          <table className="w-full text-[11px]">
            <thead>
              <tr className="text-gray-500 text-left">
                <th className="font-bold pr-2"></th>
                <th className="font-bold pr-2"></th>
                <th className="font-bold pr-2">{t('footer.last')}</th>
                <th className="font-bold pr-2">{t('footer.next')}</th>
                <th className="font-bold pr-2">{t('footer.dur')}</th>
                <th className="font-bold"></th>
              </tr>
            </thead>
            <tbody>
              {TIMER_ROWS.map(row => {
                const s = row.liveKey ? stats[row.liveKey] : undefined;
                return (
                  <tr key={row.key} className="border-t border-gray-800/70">
                    <td className="py-1 pr-2 text-gray-300 whitespace-nowrap">{t(row.labelKey)}</td>
                    <td className="py-1 pr-2">
                      <select
                        data-testid={`footer-timer-${row.key}`}
                        value={Number(prefs[row.key])}
                        onChange={e => updatePrefs({ [row.key]: Number(e.target.value) } as Partial<UiPrefs>)}
                        className="bg-gray-800 border border-gray-700 rounded px-1 py-0.5 text-[11px] font-mono text-gray-200"
                      >
                        {row.options.map(o => <option key={o} value={o}>{o}</option>)}
                      </select>
                    </td>
                    <td className="py-1 pr-2 font-mono text-gray-400 whitespace-nowrap">{fmtClock(s?.lastAt ?? null)}</td>
                    <td className="py-1 pr-2 font-mono text-gray-200 whitespace-nowrap">{fmtClock(s?.nextAt ?? null)}</td>
                    <td className="py-1 pr-2 font-mono text-gray-400 whitespace-nowrap">{s?.durationMs != null ? `${s.durationMs}мс` : '—'}</td>
                    <td className="py-1 text-amber-300">{s?.paused ? '⏸' : ''}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function ServiceDot({ ok, label, tooltip }: { ok: boolean | null; label: string; tooltip: string }) {
  const color = ok === null ? 'bg-gray-600' : ok ? 'bg-emerald-400' : 'bg-red-400';
  return (
    <Tooltip text={tooltip} position="top">
      <span className="flex items-center gap-1 text-xs text-gray-400 whitespace-nowrap">
        <span className={`inline-block w-1.5 h-1.5 rounded-full ${color}`} aria-hidden="true" />
        {label}
      </span>
    </Tooltip>
  );
}

export default function Footer(props: FooterProps) {
  const { setActiveTab, restarting, onRestart, logs, selectedModel, patchStats, agentsActive, agentsTotal, ollamaStatus } = props;
  const [elev, setElev] = useState<{ supported?: boolean; admin?: boolean } | null>(null);
  useEffect(() => {
    void fetchElevation().then(setElev);
  }, []);
  const prefs = usePrefs();
  const { data, history } = useSystemResources();

  const ramSamples = history.map(s => ({ key: s.ramPct }));
  const vramSamples = history.map(s => ({ key: s.vramPct }));
  const cpuSamples = history.map(s => ({ key: s.cpu }));
  const netSamples = history.map(s => ({ key: s.netMbps }));
  const netInSamples = history.map(s => ({ key: s.netInMbps }));
  const netOutSamples = history.map(s => ({ key: s.netOutMbps }));

  const ramPct = data && data.ram_total_gb > 0 ? (data.ram_used_gb / data.ram_total_gb) * 100 : null;
  const vramPct = data && data.vram_total_gb > 0 ? (data.vram_used_gb / data.vram_total_gb) * 100 : null;
  const lastLog = logs.length > 0 ? logs[logs.length - 1] : null;
  const lastNet = history.length > 1 ? history[history.length - 1].netMbps : null;
  const lastCpu = history.length > 0 ? history[history.length - 1].cpu : null;

  const showMetrics = prefs.blocks.footerMetrics;
  const showStatus = prefs.blocks.footerStatus;
  const rows = (showMetrics ? 1 : 0) + (showStatus ? 1 : 0);
  if (rows === 0) return null;

  return (
    <footer className="fixed bottom-0 left-0 right-0 z-50 border-t border-gray-800 bg-gray-900/95 backdrop-blur-sm" style={{ height: rows * FOOTER_ROW_H }}>
      {showMetrics && (
        <div className="h-9 flex items-center gap-1 px-3 border-b border-gray-800/70 overflow-x-auto">
          <EditWrap group="footer" k="ram"><MetricSeg
            label={t('metric.ram')}
            value={data ? `${data.ram_used_gb.toFixed(1)}/${data.ram_total_gb.toFixed(0)} ГБ` : '—'}
            sub={ramPct !== null ? `${Math.round(ramPct)}%` : ''}
            tooltip={`RAM: ${data ? `${data.ram_used_gb.toFixed(1)} / ${data.ram_total_gb.toFixed(0)} ГБ (${Math.round(ramPct ?? 0)}%)` : '—'}`}
            color="#34d399"
            samples={ramSamples}
            domain={[0, 100]}
          />
          </EditWrap>
          <EditWrap group="footer" k="vram"><MetricSeg
            label={t('metric.vram')}
            value={data && data.vram_total_gb > 0 ? `${data.vram_used_gb.toFixed(1)}/${data.vram_total_gb.toFixed(0)} ГБ` : '—'}
            sub={vramPct !== null ? `${Math.round(vramPct)}%` : ''}
            tooltip={`VRAM: ${data && data.vram_total_gb > 0 ? `${data.vram_used_gb.toFixed(1)} / ${data.vram_total_gb.toFixed(0)} ГБ (${Math.round(vramPct ?? 0)}%)` : '—'}`}
            color="#e879f9"
            samples={vramSamples}
            domain={[0, 100]}
          />
          </EditWrap>
          <EditWrap group="footer" k="cpu"><MetricSeg
            label={t('metric.cpu')}
            value={lastCpu !== null ? `${lastCpu.toFixed(0)}%` : '—'}
            tooltip={`CPU: ${lastCpu !== null ? lastCpu.toFixed(1) + '%' : '—'}`}
            color="#38bdf8"
            samples={cpuSamples}
            domain={[0, 100]}
          />
          </EditWrap>
          <EditWrap group="footer" k="net"><MetricSeg
            label={t('metric.net')}
            value={lastNet !== null ? `${lastNet.toFixed(1)} МБ/с` : '—'}
            tooltip={`Сеть: всего ${lastNet !== null ? lastNet.toFixed(1) + ' МБ/с' : '—'} · ↓ входящий зелёный · ↑ исходящий красный`}
            color="#22c55e"
            samples={netSamples}
            extra={(
              <span className="flex items-center gap-0.5" aria-hidden="true">
                <Sparkline values={netInSamples.map(x => x.key)} color="#22c55e" />
                <Sparkline values={netOutSamples.map(x => x.key)} color="#ef4444" />
              </span>
            )}
          />
          </EditWrap>
        </div>
      )}
      {showStatus && (
        <div className="h-9 flex items-center justify-between gap-3 px-3 overflow-hidden">
          <div className="flex items-center gap-3 min-w-0">
            <EditWrap group="footer" k="logsBtn" className="inline-flex">
              <button onClick={() => setActiveTab('logs')} className="text-xs text-gray-500 hover:text-emerald-400 transition-colors whitespace-nowrap">
                ▪ {t('shell.logs')}
              </button>
            </EditWrap>
            <div className="flex items-center gap-3">
              {vis(prefs, 'footer', 'ollama') && <ServiceDot ok={ollamaStatus === 'online' ? true : ollamaStatus === 'offline' ? false : null} label="Ollama" tooltip={`Ollama: ${ollamaStatus}`} />}
              {vis(prefs, 'footer', 'patches') && <ServiceDot ok={(patchStats?.pending ?? 0) === 0} label={`Patches ${patchStats?.pending ?? 0}`} tooltip={`Patches: ${t('shell.actions')} ${patchStats?.pending ?? 0}`} />}
              {vis(prefs, 'footer', 'agents') && <ServiceDot ok={agentsActive > 0} label={`${t('tab.agents')} ${agentsActive}/${agentsTotal}`} tooltip={`${t('tab.agents')}: ${agentsActive}/${agentsTotal}`} />}
            </div>
            {vis(prefs, 'footer', 'model') && selectedModel && (
              <span className="text-xs font-mono text-gray-500 truncate max-w-[200px]" title={selectedModel}>
                {t('shell.model')}: {selectedModel}
              </span>
            )}
          </div>
          <div className="flex items-center gap-3 text-xs text-gray-500 whitespace-nowrap">
            <EditWrap group="footer" k="timers" className="inline-flex"><TimersPult prefs={prefs} /></EditWrap>
            <EditWrap group="footer" k="lastLog" className="inline-flex">
              {lastLog && (
                <span className="font-mono truncate max-w-[340px]" title={lastLog.message}>
                  {lastLog.time} · {lastLog.message}
                </span>
              )}
            </EditWrap>
            <EditWrap group="footer" k="uptime" className="inline-flex"><span className="font-mono">{t('shell.uptime')} {fmtUptime(data?.uptime_seconds)}</span></EditWrap>
            <EditWrap group="footer" k="lang" className="inline-flex"><span className="px-1.5 py-px rounded border border-gray-700 text-gray-400 font-bold">{prefs.language.toUpperCase()}</span></EditWrap>
            <EditWrap group="footer" k="restart" className="inline-flex">
              <button
                type="button"
                onClick={onRestart}
                disabled={restarting}
                title={elev?.supported && elev.admin === false ? t('shell.restartAdmin') : t('shell.restart')}
                className="relative -top-0.5 text-xs px-2 h-6 rounded-md border border-[#b87e4d]/70 text-[#d8935a] hover:bg-[#1e2938] disabled:opacity-50 whitespace-nowrap"
              >
                {restarting ? t('shell.restarting') : `⟳ ${t('shell.restart')}`}
              </button>
            </EditWrap>
          </div>
        </div>
      )}
    </footer>
  );
}
