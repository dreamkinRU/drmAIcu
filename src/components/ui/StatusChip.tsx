import type { ReactNode } from 'react';

export type StatusTone = 'ok' | 'warn' | 'err' | 'info' | 'idle';

const TONE_CLASSES: Record<StatusTone, string> = {
  ok: 'border-emerald-500/50 text-emerald-300 bg-emerald-500/10',
  warn: 'border-amber-500/50 text-amber-300 bg-amber-500/10',
  err: 'border-red-500/50 text-red-300 bg-red-500/10',
  info: 'border-cyan-500/50 text-cyan-300 bg-cyan-500/10',
  idle: 'border-gray-700 text-gray-300 bg-gray-800',
};

const DOT_CLASSES: Record<StatusTone, string> = {
  ok: 'bg-emerald-400',
  warn: 'bg-amber-400',
  err: 'bg-red-400',
  info: 'bg-cyan-400',
  idle: 'bg-gray-500',
};

export default function StatusChip({ tone = 'idle', children, label }: { tone?: StatusTone; children: ReactNode; label?: string }) {
  return (
    <span
      role="status"
      aria-label={label}
      className={`inline-flex items-center gap-1.5 text-xs px-3 py-1.5 rounded-full border ${TONE_CLASSES[tone]}`}
    >
      <span aria-hidden="true" className={`inline-block h-1.5 w-1.5 rounded-full ${DOT_CLASSES[tone]}`} />
      {children}
    </span>
  );
}
