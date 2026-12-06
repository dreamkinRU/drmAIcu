import { useEffect, useState } from 'react';
import type { TabId, LogEntry } from '../../types';
import { fetchElevation } from '../../services/api';
import Tooltip from '../ui/Tooltip';
import { t } from '../../i18n';
import { usePrefs, updatePrefs } from '../../utils/prefs';
import type { UiPrefs } from '../../utils/prefs';
import { useSystemResources } from '../../hooks/useSystemResources';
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

const TIMER_ROWS: { key: keyof UiPrefs; labelKey: string; options: number[] }[] = [
  { key: 'updatesPollActiveSec', labelKey: 'settings.updatesPollActiveSec', options: [3, 5, 10, 15, 30, 60] },
  { key: 'updatesPollIdleSec', labelKey: 'settings.updatesPollIdleSec', options: [10, 15, 30, 60, 120, 300] },
  { key: 'updatesLocalPollSec', labelKey: 'settings.updatesLocalPollSec', options: [0, 10, 30, 60, 120, 300] },
  { key: 'resourcesPollSec', labelKey: 'settings.resourcesPollSec', options: [5, 10, 15, 30, 60] },
  { key: 'logsPollSec', labelKey: 'settings.logsPollSec', options: [5, 10, 15, 30, 60] },
  { key: 'logsTailLines', labelKey: 'settings.logsTailLines', options: [50, 100, 200, 500, 1000, 2000] },
];

function TimersPult({ prefs }: { prefs: UiPrefs }) {
  return (
    <details className="relative" data-testid="footer-timers">
      <summary
        className="cursor-pointer list-none text-[10px] font-mono text-gray-500 hover:text-emerald-300 whitespace-nowrap select-none"
        title={t('footer.timersHint')}
      >
        ⏱ v{prefs.updatesPollActiveSec}/{prefs.updatesPollIdleSec}с · res{prefs.resourcesPollSec}с · log{prefs.logsPollSec}с/{prefs.logsTailLines}
      </summary>
      <div className="absolute bottom-8 right-0 z-50 w-72 rounded-xl border border-gray-700 bg-gray-900/95 backdrop-blur-md p-3 shadow-2xl space-y-2">
        <div className="text-[10px] font-bold uppercase tracking-wider text-gray-500">{t('footer.timers')}</div>
        {TIMER_ROWS.map(row => (
          <label key={row.key} className="flex items-center justify-between gap-2 text-[11px] text-gray-300">
            <span className="truncate">{t(row.labelKey)}</span>
            <select
              data-testid={`footer-timer-${row.key}`}
              value={Number(prefs[row.key])}
              onChange={e => updatePrefs({ [row.key]: Number(e.target.value) } as Partial<UiPrefs>)}
              className="bg-gray-800 border border-gray-700 rounded px-1 py-0.5 text-[11px] font-mono text-gray-200"
            >
              {row.options.map(o => <option key={o} value={o}>{o}</option>)}
            </select>
          </label>
        ))}
      </div>
    </details>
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
          <MetricSeg
            label={t('metric.ram')}
            value={data ? `${data.ram_used_gb.toFixed(1)}/${data.ram_total_gb.toFixed(0)} ГБ` : '—'}
            sub={ramPct !== null ? `${Math.round(ramPct)}%` : ''}
            tooltip={`RAM: ${data ? `${data.ram_used_gb.toFixed(1)} / ${data.ram_total_gb.toFixed(0)} ГБ (${Math.round(ramPct ?? 0)}%)` : '—'}`}
            color="#34d399"
            samples={ramSamples}
            domain={[0, 100]}
          />
          <MetricSeg
            label={t('metric.vram')}
            value={data && data.vram_total_gb > 0 ? `${data.vram_used_gb.toFixed(1)}/${data.vram_total_gb.toFixed(0)} ГБ` : '—'}
            sub={vramPct !== null ? `${Math.round(vramPct)}%` : ''}
            tooltip={`VRAM: ${data && data.vram_total_gb > 0 ? `${data.vram_used_gb.toFixed(1)} / ${data.vram_total_gb.toFixed(0)} ГБ (${Math.round(vramPct ?? 0)}%)` : '—'}`}
            color="#e879f9"
            samples={vramSamples}
            domain={[0, 100]}
          />
          <MetricSeg
            label={t('metric.cpu')}
            value={lastCpu !== null ? `${lastCpu.toFixed(0)}%` : '—'}
            tooltip={`CPU: ${lastCpu !== null ? lastCpu.toFixed(1) + '%' : '—'}`}
            color="#38bdf8"
            samples={cpuSamples}
            domain={[0, 100]}
          />
          <MetricSeg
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
        </div>
      )}
      {showStatus && (
        <div className="h-9 flex items-center justify-between gap-3 px-3 overflow-hidden">
          <div className="flex items-center gap-3 min-w-0">
            <button onClick={() => setActiveTab('logs')} className="text-xs text-gray-500 hover:text-emerald-400 transition-colors whitespace-nowrap">
              ▪ {t('shell.logs')}
            </button>
            <div className="flex items-center gap-3">
              <ServiceDot ok={ollamaStatus === 'online' ? true : ollamaStatus === 'offline' ? false : null} label="Ollama" tooltip={`Ollama: ${ollamaStatus}`} />
              <ServiceDot ok={(patchStats?.pending ?? 0) === 0} label={`Patches ${patchStats?.pending ?? 0}`} tooltip={`Patches: ${t('shell.actions')} ${patchStats?.pending ?? 0}`} />
              <ServiceDot ok={agentsActive > 0} label={`${t('tab.agents')} ${agentsActive}/${agentsTotal}`} tooltip={`${t('tab.agents')}: ${agentsActive}/${agentsTotal}`} />
            </div>
            {selectedModel && (
              <span className="text-xs font-mono text-gray-500 truncate max-w-[200px]" title={selectedModel}>
                {t('shell.model')}: {selectedModel}
              </span>
            )}
          </div>
          <div className="flex items-center gap-3 text-xs text-gray-500 whitespace-nowrap">
            <TimersPult prefs={prefs} />
            {lastLog && (
              <span className="font-mono truncate max-w-[340px]" title={lastLog.message}>
                {lastLog.time} · {lastLog.message}
              </span>
            )}
            <span className="font-mono">{t('shell.uptime')} {fmtUptime(data?.uptime_seconds)}</span>
            <span className="px-1.5 py-px rounded border border-gray-700 text-gray-400 font-bold">{prefs.language.toUpperCase()}</span>
            <button
              type="button"
              onClick={onRestart}
              disabled={restarting}
              title={elev?.supported && elev.admin === false ? t('shell.restartAdmin') : t('shell.restart')}
              className="relative -top-0.5 text-xs px-2 h-6 rounded-md border border-[#b87e4d]/70 text-[#d8935a] hover:bg-[#1e2938] disabled:opacity-50 whitespace-nowrap"
            >
              {restarting ? t('shell.restarting') : `⟳ ${t('shell.restart')}`}
            </button>
          </div>
        </div>
      )}
    </footer>
  );
}
