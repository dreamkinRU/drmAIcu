import { useCallback, useEffect, useState } from 'react';
import Modal from '../ui/Modal';
import { t } from '../../i18n';
import { fetchOtpPending, issueOtp, type OtpPendingEntry } from '../../services/api';
import { formatMsk } from '../tabs/updatePresentation';

interface OtpRequestsModalProps {
  open: boolean;
  onClose: () => void;
}

interface IssuedState {
  otp: string;
  exp?: string;
}

export default function OtpRequestsModal({ open, onClose }: OtpRequestsModalProps) {
  const [pending, setPending] = useState<OtpPendingEntry[]>([]);
  const [issued, setIssued] = useState<Record<string, IssuedState>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [copied, setCopied] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    const list = await fetchOtpPending();
    setPending(list.filter(p => !p.expired));
  }, []);

  useEffect(() => {
    if (!open) return;
    void refresh();
    const timer = window.setInterval(() => void refresh(), 5000);
    return () => window.clearInterval(timer);
  }, [open, refresh]);

  const onIssue = async (action: string) => {
    if (busy) return;
    setBusy(action);
    setError('');
    const res = await issueOtp(action);
    setBusy(null);
    if (res?.success && res.otp) {
      setIssued(m => ({ ...m, [action]: { otp: res.otp!, exp: res.exp } }));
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
    <Modal isOpen={open} onClose={onClose} title={`🔔 ${t('otp.title')}`} maxWidth="max-w-xl">
      <div className="space-y-3 text-sm">
        <p className="text-xs text-gray-500">{t('otp.hint')}</p>
        {error && <div className="text-xs text-red-300 font-mono">{error}</div>}
        {pending.length === 0 && (
          <div className="text-xs text-gray-500 font-mono py-6 text-center">{t('otp.empty')}</div>
        )}
        {pending.map(p => {
          const got = issued[p.action];
          return (
            <div key={p.action} className="rounded-lg border border-amber-500/30 bg-gray-800/50 p-3 space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-mono font-bold text-amber-300">{p.action}</span>
                <span className="text-[10px] font-mono text-gray-500">exp {formatMsk(p.exp)}</span>
              </div>
              {p.pr ? <div className="text-[11px] font-mono text-gray-400">PR #{p.pr}</div> : null}
              {p.note ? <div className="text-[11px] text-gray-400">{p.note}</div> : null}
              <div className="text-[10px] font-mono text-gray-500">requested {formatMsk(p.requested_at)}</div>
              {got ? (
                <div className="flex items-center gap-2 pt-1">
                  <span className="text-xs font-mono font-bold text-emerald-300 select-all break-all">{got.otp}</span>
                  <button
                    type="button"
                    onClick={() => void onCopy(p.action)}
                    className="px-2 py-1 rounded-md text-[10px] font-bold border border-emerald-500/60 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20 whitespace-nowrap"
                  >
                    {copied === p.action ? `✓ ${t('otp.copied')}` : t('otp.copy')}
                  </button>
                </div>
              ) : (
                <div className="pt-1">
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
    </Modal>
  );
}
