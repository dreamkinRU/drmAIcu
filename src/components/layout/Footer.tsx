import type { TabId, LogEntry } from '../../types';
import Tooltip from '../ui/Tooltip';
import { t } from '../../i18n';
import { usePrefs } from '../../utils/prefs';
import { useSystemResources } from '../../hooks/useSystemResources';

interface FooterProps {
  setActiveTab: (tab: TabId) => void;
  restarting: boolean;
  onRestart: () => void;
  logs: LogEntry[];
  selectedModel: string;
  patchStats: { pending?: number } | null;
  updateAvailable: boolean;
  agentsActive: number;
  agentsTotal: number;
  ollamaStatus: 'checking' | 'online' | 'offline';
}

function Sparkline({ values, color }: { values: (number | null)[]; color: string }) {
  const pts = values.filter((v): v is number => v !== null && Number.isFinite(v));
  if (pts.length < 2) return <svg width="56" height="14" aria-hidden="true" />;
  const min = Math.min(...pts);
  const max = Math.max(...pts);
  const span = max - min || 1;
  const step = 56 / (values.length - 1);
  const coords = values
    .map((v, i) => (v === null || !Number.isFinite(v) ? null : [i * step, 12 - ((v - min) / span) * 10]))
    .filter((p): p is [number, number] => p !== null);
  const points = coords.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
  return (
    <svg width="56" height="14" aria-hidden="true">
      <polyline points={points} fill="none" stroke={color} strokeWidth="1.5" strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

function MetricSeg({
  label, value, sub, tooltip, color, samples,
}: {
  label: string;
  value: string;
  sub?: string;
  tooltip: string;
  color: string;
  samples: Array<{ key: number | null }>;
}) {
  const values = samples.map(s => s.key);
  return (
    <Tooltip text={tooltip} position="top">
      <div className="flex items-center gap-1.5 px-1.5 h-7 rounded-md hover:bg-gray-800/60 select-none">
        <span className="text-[9px] font-bold text-gray-500 uppercase tracking-wide w-12 truncate">{label}</span>
        <span className="text-[11px] font-mono font-bold text-gray-200 whitespace-nowrap">{value}</span>
        <Sparkline values={values} color={color} />
        {sub && <span className="text-[9px] font-mono text-gray-600 whitespace-nowrap">{sub}</span>}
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

function ServiceDot({ ok, label, tooltip }: { ok: boolean | null; label: string; tooltip: string }) {
  const color = ok === null ? 'bg-gray-600' : ok ? 'bg-emerald-400' : 'bg-red-400';
  return (
    <Tooltip text={tooltip} position="top">
      <span className="flex items-center gap-1 text-[10px] text-gray-400 whitespace-nowrap">
        <span className={`inline-block w-1.5 h-1.5 rounded-full ${color}`} aria-hidden="true" />
        {label}
      </span>
    </Tooltip>
  );
}

export default function Footer(props: FooterProps) {
  const { setActiveTab, restarting, onRestart, logs, selectedModel, patchStats, updateAvailable, agentsActive, agentsTotal, ollamaStatus } = props;
  const prefs = usePrefs();
  const { data, history } = useSystemResources();

  const ramSamples = history.map(s => ({ ...s, key: s.ramPct }));
  const vramSamples = history.map(s => ({ ...s, key: s.vramPct }));
  const cpuSamples = history.map(s => ({ ...s, key: s.cpu }));
  const diskSamples = history.map(s => ({ ...s, key: s.diskMinFreePct }));
  const netSamples = history.map(s => ({ ...s, key: s.netMbps }));

  const minMax = (values: (number | null)[]) => {
    const pts = values.filter((v): v is number => v !== null && Number.isFinite(v));
    if (!pts.length) return '';
    return `${t('metric.min')} ${Math.min(...pts).toFixed(0)} · ${t('metric.max')} ${Math.max(...pts).toFixed(0)}`;
  };

  const ramPct = data && data.ram_total_gb > 0 ? (data.ram_used_gb / data.ram_total_gb) * 100 : null;
  const vramPct = data && data.vram_total_gb > 0 ? (data.vram_used_gb / data.vram_total_gb) * 100 : null;
  const diskMinFree = data?.disks?.length ? Math.min(...data.disks.map(d => Math.max(0, 100 - d.percent))) : null;
  const lastLog = logs.length > 0 ? logs[logs.length - 1] : null;

  return (
    <footer className="fixed bottom-0 left-0 right-0 z-50 border-t border-gray-800 bg-gray-900/95 backdrop-blur-sm" style={{ height: 72 }}>
      {prefs.blocks.footerMetrics && (
        <div className="h-9 flex items-center gap-1 px-3 border-b border-gray-800/70 overflow-x-auto">
          <MetricSeg
            label={t('metric.ram')}
            value={data ? `${data.ram_used_gb.toFixed(1)}/${data.ram_total_gb.toFixed(0)} ГБ` : '—'}
            sub={ramPct !== null ? `${Math.round(ramPct)}% ${minMax(ramSamples.map(s => s.key))}` : ''}
            tooltip={`RAM: ${data ? `${data.ram_used_gb.toFixed(1)} / ${data.ram_total_gb.toFixed(0)} ГБ (${Math.round(ramPct ?? 0)}%)` : '—'}`}
            color="#34d399"
            samples={ramSamples}
          />
          <MetricSeg
            label={t('metric.vram')}
            value={data && data.vram_total_gb > 0 ? `${data.vram_used_gb.toFixed(1)}/${data.vram_total_gb.toFixed(0)} ГБ` : '—'}
            sub={vramPct !== null ? `${Math.round(vramPct)}% ${minMax(vramSamples.map(s => s.key))}` : ''}
            tooltip={`VRAM: ${data && data.vram_total_gb > 0 ? `${data.vram_used_gb.toFixed(1)} / ${data.vram_total_gb.toFixed(0)} ГБ (${Math.round(vramPct ?? 0)}%)` : '—'}`}
            color="#e879f9"
            samples={vramSamples}
          />
          <MetricSeg
            label={t('metric.cpu')}
            value={data?.cpu_percent != null ? `${data.cpu_percent.toFixed(0)}%` : '—'}
            sub={minMax(cpuSamples.map(s => s.key))}
            tooltip={`CPU: ${data?.cpu_percent != null ? data.cpu_percent.toFixed(1) + '%' : '—'}`}
            color="#38bdf8"
            samples={cpuSamples}
          />
          <MetricSeg
            label={t('metric.diskMin')}
            value={diskMinFree !== null ? `${Math.round(diskMinFree)}%` : '—'}
            sub={minMax(diskSamples.map(s => s.key))}
            tooltip={data?.disks?.length ? data.disks.map(d => `${d.device} ${d.percent.toFixed(0)}% · ${d.used_gb.toFixed(0)}/${d.total_gb.toFixed(0)} ГБ`).join('\n') : '—'}
            color="#f59e0b"
            samples={diskSamples}
          />
          <MetricSeg
            label={t('metric.net')}
            value={history.length > 1 && history[history.length - 1].netMbps !== null ? `${history[history.length - 1].netMbps!.toFixed(1)} МБ/с` : '—'}
            sub={minMax(netSamples.map(s => s.key))}
            tooltip={t('metric.net')}
            color="#22c55e"
            samples={netSamples}
          />
        </div>
      )}
      {prefs.blocks.footerStatus && (
        <div className="h-9 flex items-center justify-between gap-3 px-3 overflow-hidden">
          <div className="flex items-center gap-3 min-w-0">
            <button onClick={() => setActiveTab('logs')} className="text-[10px] text-gray-500 hover:text-emerald-400 transition-colors whitespace-nowrap">
              ▪ {t('shell.logs')}
            </button>
            <button
              type="button"
              onClick={onRestart}
              disabled={restarting}
              className="text-[10px] px-2 h-6 rounded-md border border-[#b87e4d]/70 text-[#d8935a] hover:bg-[#1e2938] disabled:opacity-50 whitespace-nowrap"
            >
              {restarting ? t('shell.restarting') : `⟳ ${t('shell.restart')}`}
            </button>
            <div className="flex items-center gap-2.5">
              <ServiceDot ok={ollamaStatus === 'online' ? true : ollamaStatus === 'offline' ? false : null} label="Ollama" tooltip={`Ollama: ${ollamaStatus}`} />
              <ServiceDot ok={(patchStats?.pending ?? 0) === 0} label={`Patches ${(patchStats?.pending ?? 0)}`} tooltip={`Patches: ${t('shell.actions')} ${patchStats?.pending ?? 0}`} />
              <ServiceDot ok={!updateAvailable} label="Updates" tooltip={updateAvailable ? t('toast.newVersion') : t('shell.actual')} />
              <ServiceDot ok={agentsActive > 0} label={`${t('tab.agents')} ${agentsActive}/${agentsTotal}`} tooltip={`${t('tab.agents')}: ${agentsActive}/${agentsTotal}`} />
            </div>
            {selectedModel && (
              <span className="text-[10px] font-mono text-gray-500 truncate max-w-[180px]" title={selectedModel}>
                {t('shell.model')}: {selectedModel}
              </span>
            )}
          </div>
          <div className="flex items-center gap-3 text-[10px] text-gray-500 whitespace-nowrap">
            {lastLog && (
              <span className="font-mono truncate max-w-[320px]" title={lastLog.message}>
                {lastLog.time} · {lastLog.message}
              </span>
            )}
            <span className="font-mono">{t('shell.uptime')} {fmtUptime(data?.uptime_seconds)}</span>
            <span className="px-1.5 py-px rounded border border-gray-700 text-gray-400 font-bold">{prefs.language.toUpperCase()}</span>
          </div>
        </div>
      )}
    </footer>
  );
}
