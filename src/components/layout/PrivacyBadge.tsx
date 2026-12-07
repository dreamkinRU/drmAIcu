import { useEffect, useState } from 'react';
import Tooltip from '../ui/Tooltip';
import type { PrivacyStatus } from '../../types';

export default function PrivacyBadge() {
  const [status, setStatus] = useState<PrivacyStatus | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let stopped = false;
    let timer: number;
    async function poll() {
      try {
        const res = await fetch('/api/privacy/status', { cache: 'no-store', signal: AbortSignal.timeout(4000) });
        if (res.ok) {
          const data = await res.json();
          if (!stopped && data.success) setStatus(data);
        }
      } catch {
        // backend недоступен — бейдж скрыт
      }
      if (!stopped && !document.hidden) timer = window.setTimeout(poll, 5000);
    }
    void poll();
    return () => { stopped = true; window.clearTimeout(timer); };
  }, []);

  async function toggle() {
    if (busy || !status) return;
    setBusy(true);
    try {
      const res = await fetch('/api/privacy/mode', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: !status.privacy_mode }),
      });
      const data = await res.json();
      if (data.success) setStatus(data);
    } catch {
      // ignore — poll подхватит актуальный статус
    } finally {
      setBusy(false);
    }
  }

  if (!status) return null;
  const on = status.privacy_mode;
  const cls = on
    ? 'border-rose-400/70 bg-rose-500/15 text-rose-300 hover:bg-rose-500/25 shadow-[0_0_10px_rgba(244,63,94,0.25)]'
    : 'border-gray-600/70 bg-gray-800/50 text-gray-400 hover:border-gray-500 hover:text-gray-200';
  const tip = on
    ? `Приватный режим ON (R-099): внешние вызовы запрещены fail-closed, redaction секретов включён${status.updated_at ? ' • ' + status.updated_at : ''} — клик, чтобы выключить`
    : 'Приватный режим OFF: внешние вызовы разрешены — клик, чтобы включить (R-099)';
  return (
    <Tooltip text={tip} position="bottom">
      <button type="button" onClick={toggle} disabled={busy} aria-label="Переключить приватный режим"
        className={`flex items-center gap-1 px-2 py-1.5 rounded-lg text-[11px] font-semibold border transition-all whitespace-nowrap disabled:opacity-50 ${cls}`}>
        <span>{on ? '🔒' : '🌐'}</span>
        <span>{on ? 'PRIVACY ON' : 'PRIVACY OFF'}</span>
      </button>
    </Tooltip>
  );
}
