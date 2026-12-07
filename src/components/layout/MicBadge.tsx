import { useCallback, useEffect, useRef, useState } from 'react';
import Tooltip from '../ui/Tooltip';
import { t } from '../../i18n';
import { fetchMicPower, fetchMicLevel, setMicLevel } from '../../services/api';
import { isMicMuted, setMicMuted, onMicMuteChange } from '../../utils/micMute';
import { saveMicDiag } from '../../utils/micDiag';

interface LiveMic {
  stream: MediaStream;
  ctx: AudioContext;
  analyser: AnalyserNode;
  raf: number;
  buf: Uint8Array<ArrayBuffer>;
}

const isHardDeny = (err: any) => err?.name === 'NotAllowedError' || err?.name === 'SecurityError';

async function acquireMicStream(): Promise<MediaStream> {
  const md = navigator.mediaDevices;
  try {
    return await md.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });
  } catch (err: any) {
    if (isHardDeny(err)) throw err;
  }
  try {
    return await md.getUserMedia({ audio: true });
  } catch (err: any) {
    if (isHardDeny(err)) throw err;
  }
  let inputs: MediaDeviceInfo[] = [];
  try {
    inputs = (await md.enumerateDevices()).filter(d => d.kind === 'audioinput' && d.deviceId);
  } catch {
    inputs = [];
  }
  for (const dev of inputs) {
    try {
      return await md.getUserMedia({ audio: { deviceId: { exact: dev.deviceId } } });
    } catch (err: any) {
      if (isHardDeny(err)) throw err;
    }
  }
  throw new DOMException('no usable microphone', 'NotFoundError');
}

export default function MicBadge() {
  const [on, setOn] = useState(false);
  const [denied, setDenied] = useState<true | 'nodevice' | false>(false);
  const [level, setLevel] = useState(0);
  const [muted, setMuted] = useState(() => isMicMuted());
  const [micLevel, setMicLevelState] = useState(100);
  const lastLevelRef = useRef(100);
  const [sysErr, setSysErr] = useState('');
  const [admin, setAdmin] = useState<boolean | null>(null);
  const [lastCode, setLastCode] = useState('');
  const liveRef = useRef<LiveMic | null>(null);

  const stopAll = useCallback(() => {
    const live = liveRef.current;
    liveRef.current = null;
    if (live) {
      window.cancelAnimationFrame(live.raf);
      try {
        live.analyser.disconnect();
      } catch {
        void 0;
      }
      live.stream.getTracks().forEach(tr => tr.stop());
      void live.ctx.close().catch(() => undefined);
    }
    setOn(false);
    setLevel(0);
  }, []);

  const start = useCallback(async () => {
    if (liveRef.current) return;
    if (isMicMuted()) return;
    setDenied(false);
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      setDenied(true);
      setOn(false);
      return;
    }
    try {
      const stream = await acquireMicStream();
      stream.getTracks().forEach(tr => {
        tr.onended = () => stopAll();
      });
      const ctx = new AudioContext();
      if (ctx.state === 'suspended') {
        try {
          await ctx.resume();
        } catch {
          void 0;
        }
      }
      const src = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 512;
      src.connect(analyser);
      const buf = new Uint8Array(analyser.fftSize);
      const live: LiveMic = { stream, ctx, analyser, raf: 0, buf };
      liveRef.current = live;
      const tick = () => {
        const cur = liveRef.current;
        if (!cur) return;
        cur.analyser.getByteTimeDomainData(cur.buf);
        let sum = 0;
        for (let i = 0; i < cur.buf.length; i++) {
          const v = (cur.buf[i] - 128) / 128;
          sum += v * v;
        }
        setLevel(Math.min(1, Math.sqrt(sum / cur.buf.length) * 3));
        cur.raf = window.requestAnimationFrame(tick);
      };
      live.raf = window.requestAnimationFrame(tick);
      setDenied(false);
      setOn(true);
    } catch (err: any) {
      const name = err?.name || '';
      setDenied(name === 'NotFoundError' || name === 'OverconstrainedError' ? 'nodevice' : true);
      setOn(false);
      setLevel(0);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const perm = await navigator.permissions.query({ name: 'microphone' as PermissionName });
        if (!cancelled && perm.state === 'granted' && !isMicMuted()) void start();
      } catch {
        void 0;
      }
    })();
    return () => {
      cancelled = true;
      stopAll();
    };
  }, [start, stopAll]);

  useEffect(() => {
    void fetchMicLevel().then(v => {
      if (v !== null) {
        setMicLevelState(v);
        if (v > 0) lastLevelRef.current = v;
      }
    });
  }, []);

  useEffect(() => onMicMuteChange((m) => {
    setMuted(m);
    if (m) stopAll();
  }), [stopAll]);

  useEffect(() => {
    let cancelled = false;
    const poll = async () => {
      const st = await fetchMicPower();
      if (cancelled || !st || !st.supported) return;
      if (typeof st.admin === 'boolean') setAdmin(st.admin);
      saveMicDiag({ power: st as unknown as Record<string, unknown> });
      if (typeof st.muted !== 'boolean') return;
      const local = isMicMuted();
      if (st.muted && !local) {
        setMicMuted(true);
        setMuted(true);
        stopAll();
      } else if (!st.muted && local) {
        setMicMuted(false);
        setMuted(false);
      }
    };
    void poll();
    const id = window.setInterval(() => { if (!document.hidden) void poll(); }, 5000);
    return () => {
      cancelled = true;
      window.clearInterval(id);
    };
  }, [stopAll]);

  const pct = Math.round(level * 100);
  const tooltip = denied === 'nodevice' ? t('shell.micNoDevice') : denied ? t('shell.micDenied') : on ? t('shell.micOn') : micLevel === 0 ? t('shell.micMuted') : t('shell.micOff');
  const levelTip = ` · ур. ${micLevel}%`;
  const adminLabel = admin === null ? t('shell.micAdminUnknown') : admin ? t('shell.micAdminYes') : t('shell.micAdminNo');
  const statusLine = `${adminLabel} · ${t('shell.micLastCode')}: ${lastCode || '—'}`;
  const applyLevel = async (lv: number) => {
    const v = Math.max(0, Math.min(100, Math.round(lv)));
    setMicLevelState(v);
    if (v > 0) lastLevelRef.current = v;
    setLastCode('level=' + v);
    void setMicLevel(v);
    if (v === 0) {
      stopAll();
    } else if (!liveRef.current) {
      void start();
    }
  };

  // Клик по иконке — НЕ системный mute, а уровень=0 (или восстановить последний ненулевой).
  const onToggle = () => {
    void applyLevel(micLevel > 0 ? 0 : (lastLevelRef.current || 100));
  };
  const fillW = on ? Math.max(8, pct) : 0;

  return (
    <div className="relative group">
    <Tooltip text={`${tooltip} · ${pct}%${levelTip}${sysErr ? ` [${sysErr}]` : ''} · ${statusLine}`} position="bottom">
      <button
        type="button"
        onClick={onToggle}
        aria-pressed={on}
        aria-label={t('shell.mic')}
        title="клик = уровень 0 / восстановить; наведите — ползунок уровня"
        className="flex items-center gap-1.5 w-[120px] h-6 px-2 rounded-md bg-[#0b0f19] select-none"
      >
        {on && micLevel > 0 ? (
          <svg aria-hidden="true" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="#ffffff" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" className="shrink-0">
            <rect x="9" y="2.5" width="6" height="11" rx="3" />
            <path d="M5 11a7 7 0 0 0 14 0M12 18v3.5" />
          </svg>
        ) : (
          <svg aria-hidden="true" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="#ef4444" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" className="shrink-0">
            <rect x="9" y="2.5" width="6" height="11" rx="3" />
            <path d="M5 11a7 7 0 0 0 14 0M12 18v3.5M3.5 3.5l17 17" />
          </svg>
        )}
        <span className="relative flex-1 h-1.5 rounded-full overflow-visible" aria-hidden="true">
          <span
            className={`absolute inset-y-0 left-0 rounded-full ${micLevel === 0 ? 'bg-gray-600' : 'bg-[#22c55e]'}`}
            style={{ width: `${micLevel}%` }}
          />
          {on && fillW > 0 && micLevel > 0 && (
            <span
              className="absolute top-1/2 -translate-y-1/2 w-1.5 h-1.5 rounded-full bg-[#4ade80]"
              style={{ left: `calc(${fillW}% - 3px)` }}
            />
          )}
        </span>
      </button>
    </Tooltip>
      <div className="absolute top-7 left-0 z-50 hidden group-hover:block rounded-lg border border-gray-700 bg-gray-900/95 backdrop-blur-md px-2 py-1.5 shadow-xl" data-testid="mic-level-slider">
        <input
          type="range"
          min={0}
          max={100}
          value={micLevel}
          aria-label="уровень микрофона"
          onChange={e => void applyLevel(Number(e.target.value))}
          className="w-28 accent-emerald-400"
        />
        <span className="ml-1 text-[10px] font-mono text-gray-300">{micLevel}%</span>
      </div>
    </div>
  );
}
