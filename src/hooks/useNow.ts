import { useEffect, useState } from 'react';

/**
 * Локальные «часы» (1 Гц по умолчанию): таймер живёт внутри компонента,
 * который реально тикает, — не ре-рендерит всё дерево App каждую секунду.
 */
export function useNow(intervalMs = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), intervalMs);
    return () => window.clearInterval(id);
  }, [intervalMs]);
  return now;
}
