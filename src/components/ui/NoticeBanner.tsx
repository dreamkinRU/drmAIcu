import type { ReactNode } from 'react';

export type NoticeKind = 'ok' | 'warn' | 'err';

const KIND_CLASSES: Record<NoticeKind, string> = {
  ok: 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300',
  warn: 'bg-amber-500/10 border-amber-500/40 text-amber-300',
  err: 'bg-red-500/10 border-red-500/40 text-red-300',
};

export default function NoticeBanner({
  kind,
  children,
  onDismiss,
  dismissLabel = 'Закрыть уведомление',
}: {
  kind: NoticeKind;
  children: ReactNode;
  onDismiss?: () => void;
  dismissLabel?: string;
}) {
  return (
    <div
      role={kind === 'err' ? 'alert' : 'status'}
      className={`flex items-start gap-3 px-4 py-2.5 rounded-lg border text-sm ${KIND_CLASSES[kind]}`}
    >
      <span className="flex-1 whitespace-pre-wrap break-words">{children}</span>
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          aria-label={dismissLabel}
          className="shrink-0 rounded px-1.5 py-0.5 text-xs opacity-70 hover:opacity-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-current"
        >
          ✕
        </button>
      )}
    </div>
  );
}
