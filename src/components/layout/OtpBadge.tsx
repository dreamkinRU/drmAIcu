import { useEffect, useRef, useState } from 'react';

interface OtpStatus {
  success: boolean;
  active: boolean;
  otp: string | null;
  action: string | null;
  exp: string | null;
}

// Минималистичный OTP-бейдж: тонкий индикатор в шапке; по клику — поповер с кодом.
export default function OtpBadge() {
  const [status, setStatus] = useState<OtpStatus | null>(null);
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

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
        // backend недоступен — индикатор скрыт
      }
      if (!stopped) timer = window.setTimeout(poll, 5000);
    }
    void poll();
    return () => { stopped = true; window.clearTimeout(timer); };
  }, []);

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onDoc);
    return () => document.removeEventListener('mousedown', onDoc);
  }, [open]);

  if (!status || !status.active || !status.otp) return null;

  const short = status.otp.length > 12 ? status.otp.slice(0, 6) + '…' + status.otp.slice(-4) : status.otp;

  async function copy() {
    try {
      await navigator.clipboard.writeText(status.otp!);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1200);
    } catch {
      // clipboard недоступен
    }
  }

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={() => setOpen(v => !v)}
        aria-label="Одноразовый ключ"
        className="flex items-center gap-1.5 px-2 py-1.5 rounded-lg text-[11px] font-semibold border border-amber-400/50 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20 transition-colors"
      >
        <span className="w-1.5 h-1.5 rounded-full bg-amber-400 animate-pulse" />
        <span className="font-mono">OTP {short}</span>
      </button>
      {open && (
        <div className="absolute right-0 top-full mt-2 w-72 rounded-xl border border-gray-700 bg-gray-900/95 shadow-xl p-3 z-50">
          <div className="text-[11px] uppercase tracking-wide text-gray-400 mb-1">Одноразовый ключ</div>
          <div className="flex items-center gap-2">
            <code className="flex-1 font-mono text-[13px] text-amber-200 break-all">{status.otp}</code>
            <button
              type="button"
              onClick={copy}
              className="px-2 py-1 rounded-md text-[11px] border border-gray-600 text-gray-300 hover:border-gray-400"
            >
              {copied ? '✓' : 'копир.'}
            </button>
          </div>
          <div className="mt-2 text-[11px] text-gray-400 font-mono truncate">действие: {status.action ?? '—'}</div>
          <div className="text-[11px] text-gray-500 font-mono">истекает: {status.exp ?? '—'}</div>
        </div>
      )}
    </div>
  );
}
