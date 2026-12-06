import { useSyncExternalStore } from 'react';

export interface TimerStats {
  intervalSec: number;
  lastAt: number | null;
  nextAt: number | null;
  durationMs: number | null;
  paused: boolean;
}

const stats: Record<string, TimerStats> = {};
const listeners = new Set<() => void>();
let snapshot: Readonly<Record<string, TimerStats>> = {};

function emit(): void {
  snapshot = { ...stats };
  listeners.forEach(l => l());
}

export function registerTimer(key: string, intervalSec: number): void {
  if (!stats[key]) {
    stats[key] = { intervalSec, lastAt: null, nextAt: null, durationMs: null, paused: typeof document !== 'undefined' && document.hidden };
    emit();
  }
}

export function unregisterTimer(key: string): void {
  if (stats[key]) {
    delete stats[key];
    emit();
  }
}

export function reportTick(key: string, durationMs: number, intervalMs: number, paused: boolean): void {
  const now = Date.now();
  stats[key] = {
    intervalSec: intervalMs / 1000,
    lastAt: now,
    nextAt: now + intervalMs,
    durationMs: Math.round(durationMs),
    paused,
  };
  emit();
}

export function setTimerPaused(key: string, paused: boolean): void {
  const cur = stats[key];
  if (cur && cur.paused !== paused) {
    stats[key] = { ...cur, paused };
    emit();
  }
}

export function getTimerStats(): Readonly<Record<string, TimerStats>> {
  return snapshot;
}

export function useTimerStats(): Readonly<Record<string, TimerStats>> {
  return useSyncExternalStore(
    (l) => { listeners.add(l); return () => listeners.delete(l); },
    () => snapshot,
  );
}
