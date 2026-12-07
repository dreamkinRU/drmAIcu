import { useEffect, useRef, useState } from 'react';
import WarningIcon from '../ui/WarningIcon';
import { t } from '../../i18n';
import { issueOtp, type OtpPendingDiag, type OtpPendingEntry } from '../../services/api';
import type { OpenPr } from '../../types';
import { formatMsk } from '../tabs/updatePresentation';

interface OtpRequestsPopoverProps {
  pending: OtpPendingEntry[];
  diag: OtpPendingDiag | null;
  prs: OpenPr[];
  badgeCount: number;
  actionsCount: number;
  onRefresh: () => void;
  frontendStale: boolean;
  onRebuildFrontend: () => void;
  rebuildingFrontend: boolean;
  rebuildResult: { success: boolean; rebuilt?: boolean; error?: string } | null;
}

interface IssuedState {
  otp: string;
  exp?: string;
}

export default function OtpRequestsPopover({ pending, diag, prs, badgeCount, actionsCount, onRefresh, frontendStale, onRebuildFrontend, rebuildingFrontend, rebuildResult }: OtpRequestsPopoverProps) {
  const [open, setOpen] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const [issued, setIssued] = useState<Record<string, IssuedState>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [copied, setCopied] = useState<string | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  // close with a delay so the cursor can travel from the bell across the mt-1 gap into the popover
  const closeTimerRef = useRef<number | null>(null);
  const cancelScheduledClose = () => {
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    }
  };
  const scheduleClose = () => {
    cancelScheduledClose();
    closeTimerRef.current = window.setTimeout(() => setOpen(false), 500);
  };
  useEffect(() => () => cancelScheduledClose(), []);

  const visible = pending.filter(p => !p.expired && !p.merged);

  useEffect(() => {
    if (!open) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    onRefresh();
    const onDoc = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onDoc);
    return () => document.removeEventListener('mousedown', onDoc);
  }, [open, onRefresh]);

  const issuedRef = useRef(issued);
  issuedRef.current = issued;
  const attemptedRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    if (!open) return;
    const first = visible[0];
    if (first && !issuedRef.current[first.action] && !attemptedRef.current.has(first.action)) {
      attemptedRef.current.add(first.action);
      void onIssue(first.action);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, pending]);

  const onIssue = async (action: string) => {
    if (busy) return;
    setBusy(action);
    setError('');
    const res = await issueOtp(action);
    setBusy(null);
    if (res?.success && res.otp) {
      setIssued(m => ({ ...m, [action]: { otp: res.otp!, exp: res.exp } }));
      onRefresh();
    } else {
      setError(res?.error || t('otp.issueFailed'));
    }
  };

  const onCopy = async (action: string) => {
    const code = issued[action]?.otp;
    if (!code) return;
    try {
      await navigator.clipboard.writeText(code);
      setCopied(action);
      window.setTimeout(() => setCopied(c => (c === action ? null : c)), 1500);
    } catch {
      setError(t('otp.copyFailed'));
    }
  };

  return (
    <div className="relative" ref={ref} onMouseEnter={cancelScheduledClose} onMouseLeave={scheduleClose}>
      <button
        type="button"
        onClick={() => setOpen(o => !o)}
        onMouseEnter={() => { cancelScheduledClose(); setOpen(true); onRefresh(); }}
        className={`relative w-6 h-6 rounded-md flex items-center justify-center text-xs hover:bg-gray-800 ${badgeCount > 0 ? 'text-amber-300 hover:text-amber-200' : 'text-gray-400 hover:text-white'}`}
          aria-label={t('shell.actions')}
          aria-expanded={open}
        >
          <span aria-hidden="true">🔔</span>
          {badgeCount > 0 && (
            <span className="absolute -top-1 -right-1 min-w-[14px] h-[14px] px-0.5 rounded-full bg-amber-500 text-black text-[9px] font-bold flex items-center justify-center">
              {badgeCount}
            </span>
          )}
          {actionsCount > 0 && (
            <span className={`absolute min-w-[14px] h-[14px] px-0.5 rounded-full bg-red-500 text-white text-[9px] font-bold flex items-center justify-center ${badgeCount > 0 ? '-bottom-1 -left-1' : '-top-1 -right-1'}`}>
              {actionsCount}
            </span>
          )}
          {prs.length > 0 && (
            <span data-testid="bell-prs-badge" className={`absolute min-w-[14px] h-[14px] px-0.5 rounded-full bg-cyan-500 text-black text-[9px] font-bold flex items-center justify-center ${badgeCount === 0 && actionsCount === 0 ? '-top-1 -right-1' : '-bottom-1 -right-1'}`}>
              {prs.length}
            </span>
          )}
        </button>
      {open && (
        <div className="absolute right-0 top-full mt-1 w-96 max-w-[90vw] rounded-lg border border-gray-700 bg-gray-900 shadow-2xl p-3 z-[100] space-y-3 text-sm">
          {frontendStale && (
            <div data-testid="bell-frontend-stale" className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-2.5 space-y-1.5">
              <div className="text-xs font-bold text-amber-300"><WarningIcon /> {t('shell.frontendStale')}</div>
              {rebuildResult && (
                <div className={`text-[11px] font-mono ${rebuildResult.success ? 'text-emerald-300' : 'text-red-300'}`}>
                  {rebuildResult.success
                    ? `✓ ${t('shell.rebuiltOk')}`
                    : `✗ ${rebuildResult.error || t('shell.rebuildFailed')}`}
                </div>
              )}
              <div>
                <button
                  type="button"
                  data-testid="bell-rebuild-frontend"
                  onClick={onRebuildFrontend}
                  disabled={rebuildingFrontend}
                  className="px-2.5 py-1 rounded-lg text-[11px] font-bold border border-amber-500/60 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20 disabled:opacity-40 whitespace-nowrap"
                >
                  {rebuildingFrontend ? '…' : `🔨 ${t('shell.rebuildFrontend')}`}
                </button>
              </div>
            </div>
          )}
          <div>
            <div className="text-xs font-bold text-gray-200">🔔 {t('otp.title')}</div>
            <p className="text-[10px] text-gray-500 mt-0.5">{t('otp.hint')}</p>
          </div>
          {error && <div className="text-xs text-red-300 font-mono">{error}</div>}
          {visible.length === 0 && (
            <div className="py-3 text-center space-y-1">
              <div className="text-xs text-gray-500 font-mono">{t('otp.empty')}</div>
              {diag && (
                <div className={`text-[10px] font-mono break-all ${(!diag.gh_available || (diag.error && !diag.listed)) ? 'text-amber-400/80' : 'text-gray-600'}`}>
                  diag: gh={diag.gh_available ? 'ok' : 'missing'} listed={diag.listed ? 'ok' : 'no'}{diag.error ? ` · ${diag.error}` : ''}
                </div>
              )}
            </div>
          )}
          {prs.length > 0 && (
            <div data-testid="bell-open-prs">
              <div className="text-xs font-bold text-gray-200">📂 {t('shell.prs')} · {prs.length}</div>
              <div className="mt-1 space-y-1 max-h-40 overflow-y-auto">
                {prs.map(pr => (
                  <div key={pr.number} className="rounded-lg border border-gray-800 bg-gray-800/50 p-1.5">
                    <div className="flex items-center justify-between gap-2">
                      <a
                        href={pr.url || `https://github.com/dreamkinRU/drmAIcu/pull/${pr.number}`}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-[11px] font-mono text-emerald-300 hover:underline font-bold"
                      >
                        #{pr.number}
                      </a>
                      <span className={`text-[10px] font-mono px-1.5 py-0.5 rounded-full border whitespace-nowrap ${
                        pr.checks === 'green' ? 'border-emerald-500/50 text-emerald-300 bg-emerald-500/10'
                        : pr.checks === 'red' ? 'border-red-500/50 text-red-300 bg-red-500/10'
                        : pr.checks === 'pending' ? 'border-amber-500/50 text-amber-300 bg-amber-500/10'
                        : 'border-gray-700 text-gray-400 bg-gray-800'
                      }`}>{pr.checks === 'green' ? `\u2713 ${t('shell.prGreen')}` : pr.checks === 'red' ? `\u2717 ${t('shell.prRed')}` : pr.checks === 'pending' ? `\u2026 ${t('shell.prPending')}` : t('shell.prNone')}</span>
                    </div>
                    <div className="text-[11px] text-gray-400 truncate" title={pr.title}>{pr.title}</div>
                  </div>
                ))}
              </div>
            </div>
          )}
          <div className="space-y-2 max-h-72 overflow-y-auto">
            {visible.map(p => {
              const got = issued[p.action];
              return (
                <div key={p.action} className="rounded-lg border border-amber-500/30 bg-gray-800/50 p-2.5 space-y-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-mono font-bold text-amber-300">{p.action}</span>
                    <span data-testid="otp-exp" className="text-[10px] font-mono text-gray-500" title={formatMsk(p.exp)}>
                      {(() => {
                        const left = Math.max(0, Math.ceil((Date.parse(p.exp || '') - now) / 1000));
                        return t('otp.expLeft').replace('{s}', String(left));
                      })()}
                    </span>
                  </div>
                  {p.pr ? (
                    <div className="text-[11px] font-mono text-gray-400">
                      <a
                        href={`https://github.com/dreamkinRU/drmAIcu/pull/${p.pr}`}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-emerald-300 hover:underline font-bold"
                      >PR #{p.pr}</a>
                    </div>
                  ) : null}
                  {p.note ? <div className="text-[11px] text-gray-400 break-words">{p.note}</div> : null}
                  <div className="text-[10px] font-mono text-gray-500">requested {formatMsk(p.requested_at)}</div>
                  {got ? (
                    <div className="flex items-center gap-2 pt-0.5">
                      <button
                        type="button"
                        onClick={() => void onCopy(p.action)}
                        title={t('otp.copyOnClick')}
                        className="text-xs font-mono font-bold text-emerald-300 hover:text-emerald-200 select-all break-all text-left cursor-pointer underline decoration-dotted underline-offset-2"
                      >
                        {got.otp}
                      </button>
                      <button
                        type="button"
                        onClick={() => void onCopy(p.action)}
                        className="px-2 py-1 rounded-md text-[10px] font-bold border border-emerald-500/60 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20 whitespace-nowrap"
                      >
                        {copied === p.action ? `✓ ${t('otp.copied')}` : t('otp.copy')}
                      </button>
                    </div>
                  ) : (
                    <div className="pt-0.5">
                      <button
                        type="button"
                        onClick={() => void onIssue(p.action)}
                        disabled={busy !== null}
                        className="px-2.5 py-1 rounded-lg text-[11px] font-bold border border-amber-500/60 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20 disabled:opacity-40 whitespace-nowrap"
                      >
                        {busy === p.action ? '…' : `🔑 ${t('otp.issue')}`}
                      </button>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
