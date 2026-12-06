import { useEffect, useRef } from 'react';
import { registerTimer, reportTick, setTimerPaused, unregisterTimer } from './timerRegistry';

/**
 * Uniform polling hook: runs callback immediately, then every intervalMs.
 * Pauses while the tab is hidden (document.hidden) and resumes on return.
 * Pass enabled=false to stop polling entirely (e.g. inactive app tab).
 * Pass key to report live stats (last/next/duration/paused) into the timer registry (footer pult).
 */
export function usePoll(callback: () => void, intervalMs: number, enabled = true, key?: string): void {
  const cbRef = useRef(callback);
  cbRef.current = callback;
  useEffect(() => {
    if (key) registerTimer(key, intervalMs / 1000);
    return () => { if (key) unregisterTimer(key); };
  }, [key]);
  useEffect(() => {
    if (!enabled) return;
    let stopped = false;
    let timer: number | undefined;
    const run = () => {
      if (key) {
        const started = performance.now();
        void cbRef.current();
        reportTick(key, performance.now() - started, intervalMs, document.hidden);
      } else {
        void cbRef.current();
      }
    };
    const tick = () => {
      if (stopped) return;
      run();
      timer = window.setTimeout(tick, intervalMs);
    };
    const start = () => {
      if (stopped || document.hidden) return;
      run();
      timer = window.setTimeout(tick, intervalMs);
    };
    const onVisibility = () => {
      window.clearTimeout(timer);
      if (key) setTimerPaused(key, document.hidden);
      if (!stopped && !document.hidden) start();
    };
    start();
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [enabled, intervalMs, key]);
}
