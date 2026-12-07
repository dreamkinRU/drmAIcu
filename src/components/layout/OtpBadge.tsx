import { useEffect, useState } from 'react';
import Tooltip from '../ui/Tooltip';

interface OtpStatus {
  success: boolean;
  active: boolean;
  action: string | null;
  exp: string | null;
}

export default function OtpBadge() {
  const [status, setStatus] = useState<OtpStatus | null>(null);

  useEffect(() => {
    let stopped = false;
    let timer: number;
    async function poll() {
      try {
        const res = await fetch('/api/otp/current', { cache: 'no-store', signal: AbortSignal.timeout(4000) });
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

  if (!status || !status.active) return null;
  const tip = `Одноразовый ключ активен (${status.action ?? 'action'}) • действует до ${status.exp ?? '?'}. Сам код не показывается в шапке — он виден только в окне колокольчика или в вашем терминале.`;
  return (
    <Tooltip text={tip} position="bottom">
      <span
        aria-label="Активный одноразовый ключ"
        className="flex items-center gap-1.5 px-2 py-1.5 rounded-lg text-[11px] font-mono font-semibold border whitespace-nowrap border-amber-400/70 bg-amber-500/15 text-amber-300 shadow-[0_0_10px_rgba(245,158,11,0.25)]"
      >
        <span>🔑</span>
        <span>OTP {status.action ?? ''}</span>
      </span>
    </Tooltip>
  );
}
