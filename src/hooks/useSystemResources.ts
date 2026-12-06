import { useSyncExternalStore } from 'react';
import { fetchSystemResources, SystemResources } from '../services/api';
import { getPrefs } from '../utils/prefs';
import { registerTimer, reportTick, setTimerPaused, unregisterTimer } from '../utils/timerRegistry';

export interface ResourceSample {
  t: number;
  ramPct: number;
  vramPct: number;
  cpu: number | null;
  diskMinFreePct: number | null;
  netMbps: number | null;
  netInMbps: number | null;
  netOutMbps: number | null;
}

let data: SystemResources | null = null;
let history: ResourceSample[] = [];
let prevNet: { recv: number; sent: number; t: number } | null = null;
let lastCpu: number | null = null;
let lastNetMbps: number | null = null;
let timer: number | null = null;
let visHandler: (() => void) | null = null;
const listeners = new Set<() => void>();

async function poll(): Promise<void> {
  if (typeof document !== 'undefined' && document.hidden) return; // pause when tab hidden
  const intervalMs = getPrefs().resourcesPollSec * 1000;
  const started = performance.now();
  const next = await fetchSystemResources();
  reportTick('resources', performance.now() - started, intervalMs, false);
  if (!next) return;
  const now = Date.now();
  const ramPct = next.ram_total_gb > 0 ? (next.ram_used_gb / next.ram_total_gb) * 100 : 0;
  const vramPct = next.vram_total_gb > 0 ? (next.vram_used_gb / next.vram_total_gb) * 100 : 0;
  const diskMinFreePct = next.disks && next.disks.length > 0
    ? Math.min(...next.disks.map(d => Math.max(0, 100 - d.percent)))
    : null;
  let netMbps: number | null = null;
  let netInMbps: number | null = null;
  let netOutMbps: number | null = null;
  if (next.net && prevNet) {
    const dt = (now - prevNet.t) / 1000;
    if (dt > 0 && next.net.recv >= prevNet.recv && next.net.sent >= prevNet.sent) {
      netInMbps = ((next.net.recv - prevNet.recv) * 8) / dt / 1e6;
      netOutMbps = ((next.net.sent - prevNet.sent) * 8) / dt / 1e6;
      netMbps = netInMbps + netOutMbps;
    }
  }
  if (next.net) prevNet = { recv: next.net.recv, sent: next.net.sent, t: now };
  if (next.cpu_percent != null) lastCpu = next.cpu_percent;
  if (netMbps !== null) lastNetMbps = netMbps;
  const cpu = next.cpu_percent ?? lastCpu;
  const netShown = netMbps ?? lastNetMbps;
  data = next;
  history = [...history, { t: now, ramPct, vramPct, cpu, diskMinFreePct, netMbps: netShown, netInMbps, netOutMbps }].slice(-60);
  listeners.forEach(l => l());
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  if (timer === null) {
    registerTimer('resources', getPrefs().resourcesPollSec);
    visHandler = () => setTimerPaused('resources', document.hidden);
    document.addEventListener('visibilitychange', visHandler);
    void poll();
    timer = window.setInterval(() => { if (!document.hidden) void poll(); }, getPrefs().resourcesPollSec * 1000);
  }
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0 && timer !== null) {
      window.clearInterval(timer);
      timer = null;
      if (visHandler) document.removeEventListener('visibilitychange', visHandler);
      visHandler = null;
      unregisterTimer('resources');
    }
  };
}

export function useSystemResources(): { data: SystemResources | null; history: ResourceSample[] } {
  const d = useSyncExternalStore(subscribe, () => data);
  const h = useSyncExternalStore(subscribe, () => history);
  return { data: d, history: h };
}
