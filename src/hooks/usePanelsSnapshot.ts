import { useSyncExternalStore } from 'react';
import { getPrefs } from '../utils/prefs';

export interface PanelsSnapshot {
  plugins?: { success?: boolean; plugins?: unknown[]; data_warnings?: unknown };
  patches?: { success?: boolean; patches?: unknown[] };
  patch_stats?: { success?: boolean; stats?: unknown };
  skills?: { success?: boolean; skills?: unknown[]; metrics?: unknown };
}

let snapshot: PanelsSnapshot = {};
let lastAt = 0;
let timer: number | null = null;
const listeners = new Set<() => void>();

async function load() {
  if (typeof document !== 'undefined' && document.hidden) return;
  try {
    const res = await fetch('/api/panels-snapshot', { cache: 'no-store' });
    if (!res.ok) return;
    const data = await res.json();
    if (data?.success && data.panels) {
      snapshot = data.panels;
      lastAt = Date.now();
      listeners.forEach(l => l());
    }
  } catch { /* backend unavailable — keep last snapshot */ }
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  if (timer === null) {
    void load();
    timer = window.setInterval(() => { if (!document.hidden) void load(); }, getPrefs().pluginsPollSec * 1000);
  }
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0 && timer !== null) {
      window.clearInterval(timer);
      timer = null;
    }
  };
}

export function usePanelsSnapshot(enabled = true): PanelsSnapshot {
  const sub = enabled ? subscribe : () => () => {};
  return useSyncExternalStore(sub, () => snapshot);
}

export function getPanelsSnapshot(): PanelsSnapshot {
  return snapshot;
}

export function lastPanelsSnapshotAt(): number {
  return lastAt;
}
