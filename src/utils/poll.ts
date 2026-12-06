import { useEffect, useRef } from 'react';

/**
 * Uniform polling hook: runs callback immediately, then every intervalMs.
 * Pauses while the tab is hidden (document.hidden) and resumes on return.
 * Pass enabled=false to stop polling entirely (e.g. inactive app tab).
 */
export function usePoll(callback: () => void, intervalMs: number, enabled = true): void {
  const cbRef = useRef(callback);
  cbRef.current = callback;
  useEffect(() => {
    if (!enabled) return;
    let stopped = false;
    let timer: number | undefined;
    const tick = () => {
      if (stopped) return;
      void cbRef.current();
      timer = window.setTimeout(tick, intervalMs);
    };
    const start = () => {
      if (stopped || document.hidden) return;
      void cbRef.current();
      timer = window.setTimeout(tick, intervalMs);
    };
    const onVisibility = () => {
      window.clearTimeout(timer);
      if (!stopped && !document.hidden) start();
    };
    start();
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [enabled, intervalMs]);
}
