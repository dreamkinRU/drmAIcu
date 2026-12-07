import { useEffect, useState } from 'react';
import { t } from '../../i18n';
import { fetchMicPower, setMicPowerMuted, type MicPowerState } from '../../services/api';
import { loadMicDiag, type MicDiagSnapshot } from '../../utils/micDiag';
import { isMicMuted, setMicMuted } from '../../utils/micMute';

const DIAG_KEY = 'drmMicDiag';

export default function MicDiagPanel() {
  const [power, setPower] = useState<MicPowerState | null>(null);
  const [diag, setDiag] = useState<MicDiagSnapshot | null>(() => loadMicDiag());
  const [muted, setMuted] = useState<boolean>(() => isMicMuted());
  const [devBusy, setDevBusy] = useState(false);
  const [devMsg, setDevMsg] = useState('');

  // Полное отключение микрофона на уровне устройства (PnP/диспетчер задач) — отдельная фича:
  // POST /api/system/mic-mute, требует admin (UAC) или вернёт partial/reboot_required.
  const onToggleDevice = async () => {
    if (devBusy) return;
    setDevBusy(true);
    setDevMsg('');
    const next = !muted;
    const res = await setMicPowerMuted(next);
    setMicMuted(next);
    setMuted(next);
    setDevBusy(false);
    if (res && res.success) {
      setDevMsg(next ? t('diag.mic.deviceDisabled') : t('diag.mic.deviceEnabled'));
    } else {
      const code = (res as Record<string, unknown> | null)?.code;
      setDevMsg(`✗ ${t('diag.mic.deviceFailed')} ${code ? `(${String(code)})` : ''}`);
    }
    void fetchMicPower().then(st => { if (st) setPower(st); });
  };

  useEffect(() => {
    let cancelled = false;
    const poll = async () => {
      const st = await fetchMicPower();
      if (!cancelled && st) setPower(st);
    };
    void poll();
    const iv = window.setInterval(() => { if (!document.hidden) void poll(); }, 5000);
    const onStorage = (e: StorageEvent) => {
      if (e.key === DIAG_KEY) setDiag(loadMicDiag());
    };
    window.addEventListener('storage', onStorage);
    setDiag(loadMicDiag());
    return () => {
      cancelled = true;
      window.clearInterval(iv);
      window.removeEventListener('storage', onStorage);
    };
  }, []);

  const admin = power?.admin ?? (diag?.power?.admin as boolean | undefined) ?? null;
  const lastMute = diag?.mute ?? null;
  const at = diag?.at ? new Date(diag.at).toLocaleTimeString() : null;

  return (
    <section className="rounded-xl border border-gray-700/60 bg-gray-900/40 p-4">
      <div className="flex items-center justify-between flex-wrap gap-2 mb-2">
        <h3 className="text-sm font-bold text-cyan-300">{t('diag.mic.title')}</h3>
        <span
          className={`px-2 py-0.5 rounded-md text-[11px] font-semibold border ${
            admin === false
              ? 'bg-amber-500/10 border-amber-500/40 text-amber-300'
              : 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300'
          }`}
        >
          {admin === null ? 'admin: ?' : admin ? t('diag.mic.adminYes') : t('diag.mic.adminNo')}
        </span>
      </div>
      {power && power.supported && (
        <div className="mb-3 text-xs text-gray-300 font-mono flex flex-wrap gap-x-4 gap-y-1">
          <span>GET mic-power: muted={String(power.muted)}</span>
          <span>device={power.device ?? '—'}</span>
          <span>
            devices={power.devices && power.devices.length > 0
              ? power.devices.map(d => `${d.name} ${d.ok ? 'ok' : 'off'}`).join('; ')
              : '—'}
          </span>
          <span>privacy={power.privacy ?? '—'}</span>
        </div>
      )}
      <div className="text-[11px] text-gray-400 font-mono mb-1">
        {t('diag.mic.lastMute')}{at ? ` · ${at}` : ''}
      </div>
      {lastMute ? (
        <pre className="text-[11px] text-gray-200 bg-gray-800/50 border border-gray-700/50 rounded-lg p-2 overflow-x-auto max-h-64 whitespace-pre-wrap break-all">
          {JSON.stringify(lastMute, null, 1)}
        </pre>
      ) : (
        <p className="text-xs text-gray-500">{t('diag.mic.none')}</p>
      )}
      <div className="mt-3 flex items-center gap-2 flex-wrap">
        <button
          type="button"
          data-testid="mic-device-disable"
          onClick={() => void onToggleDevice()}
          disabled={devBusy || !power?.supported}
          title={t('diag.mic.deviceHint')}
          className={`px-2.5 py-1 rounded-lg text-[11px] font-bold border whitespace-nowrap disabled:opacity-40 ${
            muted
              ? 'border-emerald-500/60 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20'
              : 'border-red-500/60 bg-red-500/10 text-red-300 hover:bg-red-500/20'
          }`}
        >
          {devBusy ? '…' : muted ? `⏻ ${t('diag.mic.deviceEnable')}` : `⏻ ${t('diag.mic.deviceDisable')}`}
        </button>
        {devMsg && <span className={`text-[11px] font-mono ${devMsg.startsWith('✗') ? 'text-red-300' : 'text-emerald-300'}`}>{devMsg}</span>}
      </div>
    </section>
  );
}
