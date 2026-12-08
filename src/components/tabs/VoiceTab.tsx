import { useCallback, useEffect, useRef, useState } from 'react';
import { isMicMuted, onMicMuteChange } from '../../utils/micMute';
import DomainStatusPanel from '../ui/DomainStatusPanel';
import type {
  VoiceAuditResponse,
  VoiceChannelState,
  VoiceJournalEntry,
  VoiceMetricsResponse,
  VoiceModelsResponse,
  VoiceSessionState,
  VoiceStatusResponse,
  VoiceTtsStatus,
  VoiceTurnResponse,
  VoiceWakeWordStatus,
} from '../../types';
import {
  voiceAuditApi,
  voiceAuditRunApi,
  voiceChannelPushApi,
  voiceChannelResetApi,
  voiceChannelStateApi,
  voiceCloudConsentApi,
  voiceJournalApi,
  voiceMetricsApi,
  voiceModelsApi,
  voiceSessionConfigApi,
  voiceSessionInterruptApi,
  voiceSessionPlaybackApi,
  voiceSessionPushApi,
  voiceSessionStartApi,
  voiceSessionStateApi,
  voiceSessionStopApi,
  voiceSessionWakewordApi,
  voiceStatusApi,
  voiceSynthesizeApi,
  voiceTtsConfigApi,
  voiceTurnApi,
  voiceVoicesApi,
} from '../../services/voice';
import { callWithConfirmation } from '../../services/api';
import { usePoll } from '../../utils/poll';
import { usePrefs } from '../../utils/prefs';

interface MicCapture {
  ctx: AudioContext;
  stream: MediaStream;
  src: MediaStreamAudioSourceNode;
  proc: ScriptProcessorNode;
}

function pcm16ToB64(input: Float32Array): string {
  const pcm = new Int16Array(input.length);
  for (let i = 0; i < input.length; i++) {
    const s = Math.max(-1, Math.min(1, input[i]));
    pcm[i] = s < 0 ? s * 32768 : s * 32767;
  }
  const bytes = new Uint8Array(pcm.buffer);
  let bin = '';
  for (let i = 0; i < bytes.length; i += 0x8000) {
    bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  }
  return btoa(bin);
}

function chip(ok: boolean, label: string) {
  return (
    <span
      className={`px-2 py-0.5 rounded-md text-[11px] font-semibold border ${
        ok ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300' : 'bg-gray-800 border-gray-700 text-gray-400'
      }`}
      title={label}
    >
      {ok ? '●' : '○'} {label}
    </span>
  );
}

function gb(v: number | null | undefined) {
  return v === null || v === undefined ? '—' : `${v} GB`;
}

export default function VoiceTab() {
  const [status, setStatus] = useState<VoiceStatusResponse | null>(null);
  const [models, setModels] = useState<VoiceModelsResponse | null>(null);
  const [metrics, setMetrics] = useState<VoiceMetricsResponse | null>(null);
  const [journal, setJournal] = useState<VoiceJournalEntry[]>([]);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [turn, setTurn] = useState<VoiceTurnResponse | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  // lane16 §8.4
  const [channel, setChannel] = useState<VoiceChannelState | null>(null);
  const [audit, setAudit] = useState<VoiceAuditResponse | null>(null);
  const [ttsStatus, setTtsStatus] = useState<VoiceTtsStatus | null>(null);
  const [micOn, setMicOn] = useState(false);
  const [pttHeld, setPttHeld] = useState(false);
  const [auditBusy, setAuditBusy] = useState(false);
  const [ttsVoice, setTtsVoice] = useState('');
  const [ttsSpeed, setTtsSpeed] = useState(1.0);
  const [ttsEnabled, setTtsEnabled] = useState(true);
  const [speakAnswers, setSpeakAnswers] = useState(true);
  const micRef = useRef<MicCapture | null>(null);
  const pttRef = useRef(false);
  // lane25 §8.4 R-084
  const [session, setSession] = useState<VoiceSessionState | null>(null);
  const [wakeWord, setWakeWord] = useState<VoiceWakeWordStatus | null>(null);
  const [wakeEnabled, setWakeEnabled] = useState(false);
  const [bargeIn, setBargeIn] = useState(true);
  const [sessionBusy, setSessionBusy] = useState(false);
  const sessionRef = useRef<VoiceSessionState | null>(null);

  useEffect(() => {
    sessionRef.current = session;
  }, [session]);

  const refresh = useCallback(async () => {
    const [s, m, mt, j, ch, au, v, sess, ww] = await Promise.all([
      voiceStatusApi(),
      voiceModelsApi(),
      voiceMetricsApi(50),
      voiceJournalApi(30),
      voiceChannelStateApi(),
      voiceAuditApi(),
      voiceVoicesApi(),
      voiceSessionStateApi(),
      voiceSessionWakewordApi(),
    ]);
    if (s) setStatus(s);
    if (m) setModels(m);
    if (mt) setMetrics(mt);
    if (j) setJournal(j);
    if (ch && ch.success) setChannel(ch.channel);
    if (au && au.success) setAudit(au);
    if (v && v.success) setTtsStatus(v.tts);
    if (sess && sess.success) {
      setSession(sess.session);
      setBargeIn(sess.session.barge_in);
    }
    if (ww && ww.success) {
      setWakeWord(ww.wakeword);
      setWakeEnabled(ww.wakeword.enabled);
    }
  }, []);

  const prefs = usePrefs();
  usePoll(() => { void refresh(); }, prefs.panelsPollSec * 1000);

  useEffect(() => {
    if (ttsStatus) {
      setTtsVoice((prev) => prev || String(ttsStatus.voice || ''));
      setTtsSpeed(ttsStatus.speed);
      setTtsEnabled(ttsStatus.enabled);
    }
  }, [ttsStatus]);

  useEffect(() => {
    const cfg = (status?.config?.tts ?? {}) as Record<string, unknown>;
    if (typeof cfg.speak_answers === 'boolean') return;
    const loop = (status?.config?.loop ?? {}) as Record<string, unknown>;
    if (typeof loop.synthesize_answers === 'boolean') setSpeakAnswers(loop.synthesize_answers);
  }, [status]);

  useEffect(() => {
    return () => {
      const mic = micRef.current;
      micRef.current = null;
      if (mic) {
        try {
          mic.proc.disconnect();
          mic.src.disconnect();
          void mic.ctx.close();
          mic.stream.getTracks().forEach((t) => t.stop());
        } catch {
          /* noop */
        }
      }
    };
  }, []);

  const playB64 = (b64: string) => {
    try {
      const a = new Audio('data:audio/wav;base64,' + b64);
      a.onended = () => {
        const sess = sessionRef.current;
        if (sess && sess.active) void voiceSessionPlaybackApi(true);
      };
      audioRef.current = a;
      void a.play().catch(() => setNotice('Автовоспроизведение заблокировано браузером'));
    } catch {
      setNotice('Не удалось воспроизвести аудио');
    }
  };

  const pushChunk = useCallback(async (b64: string, ptt: boolean | null) => {
    const sess = sessionRef.current;
    if (sess && sess.active) {
      const r = await voiceSessionPushApi(b64, ptt);
      if (!r || !r.success) return;
      setSession(r.session);
      if (r.segment?.transcript) setText(r.segment.transcript);
      if (r.turn) {
        if (r.turn.transcript) setText(r.turn.transcript);
        if (r.turn.audio_b64) playB64(r.turn.audio_b64);
        setTurn({ success: r.turn.success, answer: r.turn.answer, error: r.turn.error, intent: r.turn.intent, capability: r.turn.capability, confirmation_required: r.turn.confirmation_required, e2e_ms: r.turn.e2e_ms, correlation_id: r.correlation_id });
      }
      const barge = (r.events || []).find((e) => e.type === 'barge_in');
      if (barge) setNotice('Barge-in (R-084): озвучка остановлена — слушаю…');
      return;
    }
    const r = await voiceChannelPushApi(b64, ptt, true);
    if (!r || !r.success) return;
    setChannel(r.channel);
    if (r.segment?.transcript) setText(r.segment.transcript);
  }, []);

  useEffect(() => onMicMuteChange((m) => { if (m) stopMic(); }), []);

  const startMic = async () => {
    if (micRef.current) return;
    if (isMicMuted()) {
      setNotice('Микрофон полностью выключен бейджем в шапке консоли — включите его там');
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      });
      const ctx = new AudioContext({ sampleRate: 16000 });
      const src = ctx.createMediaStreamSource(stream);
      const proc = ctx.createScriptProcessor(2048, 1, 1);
      proc.onaudioprocess = (e) => {
        void pushChunk(pcm16ToB64(e.inputBuffer.getChannelData(0)), pttRef.current ? true : null);
      };
      src.connect(proc);
      proc.connect(ctx.destination);
      micRef.current = { ctx, stream, src, proc };
      stream.getTracks().forEach((t) => { t.onended = () => stopMic(); });
      setMicOn(true);
      setNotice('Микрофон включён (R-081): VAD ловит речь, удерживайте PTT для push-to-talk — аудио только локально');
    } catch {
      setNotice('Микрофон недоступен (нужен localhost/HTTPS и разрешение на микрофон)');
    }
  };

  const stopMic = () => {
    const mic = micRef.current;
    micRef.current = null;
    if (pttRef.current) {
      pttRef.current = false;
      setPttHeld(false);
      void pushChunk('', false);
    }
    if (mic) {
      try {
        mic.proc.disconnect();
        mic.src.disconnect();
        void mic.ctx.close();
        mic.stream.getTracks().forEach((t) => t.stop());
      } catch {
        /* noop */
      }
    }
    setMicOn(false);
    void callWithConfirmation(async (tok) => (await voiceChannelResetApi(tok)) ?? { success: false }, 'Сбросить голосовой канал?').then((r) => {
      if (r && (r as any).success) setChannel((r as any).channel);
    });
  };

  const pttDown = () => {
    pttRef.current = true;
    setPttHeld(true);
    void pushChunk('', true);
  };

  const pttUp = () => {
    pttRef.current = false;
    setPttHeld(false);
    void pushChunk('', false);
  };

  const runTurn = async () => {
    if (!text.trim() || busy) return;
    setBusy(true);
    setNotice(null);
    const r = await voiceTurnApi(text.trim(), true);
    setBusy(false);
    if (!r) {
      setNotice('Сервер недоступен');
      return;
    }
    setTurn(r);
    if (r.success) {
      setNotice(r.confirmation_required ? 'Требуется подтверждение (WRITE) — скажите «подтверждаю»' : null);
      if (r.audio_b64) playB64(r.audio_b64);
      void refresh();
    } else {
      setNotice(r.error || 'Ошибка turn');
    }
  };

  const synth = async () => {
    if (!text.trim() || busy) return;
    setBusy(true);
    const r = await voiceSynthesizeApi(text.trim(), ttsVoice || undefined, ttsSpeed);
    setBusy(false);
    if (r && r.success && r.audio_b64) {
      playB64(r.audio_b64);
      setNotice(`TTS: ${r.elapsed_ms} мс, голос ${r.voice}`);
      void refresh();
    } else {
      setNotice((r && r.error) || 'TTS недоступен (модель не скачана — см. data/voice/README.md)');
    }
  };

  const toggleConsent = async (enabled: boolean) => {
    const r = await callWithConfirmation(
      async (tok) => (await voiceCloudConsentApi(enabled, enabled ? 'Включено из UI (R-037 opt-in)' : 'Выключено из UI', tok)) ?? { success: false },
      enabled ? 'Включить cloud ASR fallback (opt-in)?' : 'Выключить cloud ASR fallback?'
    );
    setNotice(r && r.success ? `Cloud ASR fallback: ${enabled ? 'ВКЛ (opt-in)' : 'ВЫКЛ'}` : 'Не удалось сменить согласие');
    void refresh();
  };

  const runAudit = async () => {
    setAuditBusy(true);
    setNotice(null);
    const r = await voiceAuditRunApi(false);
    setAuditBusy(false);
    if (r && r.success && r.report) {
      setAudit({ success: true, audit: r.report, last_report: r.report });
      setNotice(`STT-аудит (R-080): preferred tier = ${r.report.recommendations.preferred_tier}, отчёт в data/voice/stt_audit.json`);
      void refresh();
    } else {
      setNotice((r && r.error) || 'Аудит не выполнен');
    }
  };

  const saveTtsConfig = async () => {
    const r = await voiceTtsConfigApi({
      voice: ttsVoice || undefined,
      speed: ttsSpeed,
      enabled: ttsEnabled,
      speak_answers: speakAnswers,
    });
    setNotice(
      r && r.success
        ? `TTS (R-083): голос ${String((r.tts || {}).voice ?? ttsVoice)}, скорость ${String((r.tts || {}).speed ?? ttsSpeed)}, включён=${String((r.tts || {}).enabled ?? ttsEnabled)}, озвучка ответов=${String((r.loop || {}).synthesize_answers ?? speakAnswers)}`
        : (r && r.error) || 'Не удалось сохранить TTS-настройки'
    );
    void refresh();
  };

  // lane25 §8.4 R-084: dialog-сессия
  const startSession = async (wake: boolean) => {
    setSessionBusy(true);
    setNotice(null);
    const r = await voiceSessionStartApi(wake ? { mode: 'wake', wake_word: true } : { mode: 'dialog' });
    setSessionBusy(false);
    if (r && r.success) {
      setSession(r.session);
      setNotice(`Диалог (R-084): сессия ${r.session.session_id ?? '—'} · state=${r.session.state} · ASR tier=${r.asr_tier ?? '—'} · VRAM-claims: ${(r.claims || []).length}`);
    } else {
      setNotice((r && r.error) || 'Не удалось стартовать dialog-сессию');
    }
    void refresh();
  };

  const stopSession = async () => {
    setSessionBusy(true);
    const r = await voiceSessionStopApi();
    setSessionBusy(false);
    if (r && r.success) setSession(r.session);
    void refresh();
  };

  const interruptSession = async () => {
    const r = await voiceSessionInterruptApi('ui');
    if (r && r.success) {
      setSession(r.session);
      const a = audioRef.current;
      if (a) {
        try {
          a.pause();
          a.currentTime = 0;
        } catch {
          /* noop */
        }
      }
      setNotice('Barge-in (R-084): озвучка остановлена');
    }
    void refresh();
  };

  const saveDialogConfig = async () => {
    const r = await voiceSessionConfigApi({ wake_word_enabled: wakeEnabled, barge_in: bargeIn });
    setNotice(
      r && r.success
        ? `Диалог (R-084): wake word=${wakeEnabled ? 'ВКЛ (opt-in)' : 'ВЫКЛ (по умолчанию)'} · barge_in=${bargeIn ? 'да' : 'нет'}`
        : (r && r.error) || 'Не удалось сохранить конфиг диалога'
    );
    void refresh();
  };

  const res = status?.resources;
  const gauges = metrics?.gauges || {};
  const counters = metrics?.counters || {};
  const auditReport = audit?.audit;
  const recording = Boolean(channel?.recording) || pttHeld;
  const sessionActive = Boolean(session?.active);
  const sessionSpeaking = Boolean(session?.speaking);

  return (
    <div className="space-y-6">
      <DomainStatusPanel title="Домен Voice (R-124/R-134) — backends / loop e2e / PTT-канал / метрики" url="/api/voice/domain/status" />
      <div className="flex items-center justify-between flex-wrap gap-2">
        <h2 className="text-2xl font-bold">🎙 Голосовой интерфейс</h2>
        <div className="flex items-center gap-2 flex-wrap">
          {status &&
            Object.entries(status.backends).map(([k, v]) => (
              <span key={k}>{chip(v.available, k)}</span>
            ))}
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-2">
          <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Ресурсы (OBS-01)</h3>
          <div className="text-xs text-gray-400 space-y-1">
            <div>RAM: {gb(res?.ram.used_gb)} / {gb(res?.ram.total_gb)} {res?.ram.supported ? '' : '(недоступно)'}</div>
            <div>VRAM: {gb(res?.vram.used_gb)} / {gb(res?.vram.total_gb)} {res?.vram.supported ? '' : '(нет GPU)'}</div>
            <div>ASR eviction при VRAM ≥ 85% · tiers: {status ? Object.keys(status.tiers).join(', ') : '—'}</div>
          </div>
        </div>
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-2">
          <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Метрики voice</h3>
          <div className="text-xs text-gray-400 space-y-1 font-mono">
            <div>e2e p50: {gauges['voice.e2e_ms.p50'] ?? '—'} мс (цель ≤ {metrics?.targets.voice_e2e_p50_ms_max} мс)</div>
            <div>e2e last: {gauges['voice.e2e_ms.last'] ?? '—'} мс · p95: {gauges['voice.e2e_ms.p95'] ?? '—'} мс</div>
            <div>TTS p95: {gauges['voice.tts.p95_ms'] ?? '—'} мс (цель ≤ {metrics?.targets.tts_p95_ms_max} мс) · last: {gauges['voice.tts.last_ms'] ?? '—'}</div>
            <div>ASR last: {gauges['voice.asr.last_ms'] ?? '—'} мс · turn'ов: {counters['voice.turns'] ?? 0} · VAD false-triggers: {counters['voice.vad.false_triggers'] ?? 0}</div>
          </div>
        </div>
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-2">
          <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Cloud ASR fallback (R-037)</h3>
          <div className="text-xs text-gray-400 space-y-2">
            <div>
              Consent: {status?.consent.enabled ? (
                <span className="text-amber-300 font-semibold">ВКЛ (opt-in)</span>
              ) : (
                <span className="text-emerald-300 font-semibold">ВЫКЛ (по умолчанию)</span>
              )}
              {status?.consent.note ? <span className="block text-gray-500 mt-1">«{status.consent.note}»</span> : null}
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={status?.consent.enabled}
                onClick={() => void toggleConsent(true)}
                className="px-3 py-1.5 rounded-lg text-xs font-semibold border border-amber-500/50 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20 disabled:opacity-40"
              >
                Разрешить cloud ASR
              </button>
              <button
                type="button"
                disabled={!status?.consent.enabled}
                onClick={() => void toggleConsent(false)}
                className="px-3 py-1.5 rounded-lg text-xs font-semibold border border-gray-700 text-gray-300 hover:border-gray-500 disabled:opacity-40"
              >
                Выключить
              </button>
            </div>
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
        <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">
          🎚 Микрофонный канал (R-081): VAD + PTT → полное локальное распознавание
        </h3>
        <div className="flex items-center gap-3 flex-wrap">
          <button
            type="button"
            onClick={() => (micOn ? stopMic() : void startMic())}
            className={`px-4 py-2 rounded-lg text-xs font-bold border ${
              micOn
                ? 'border-red-500/60 bg-red-500/10 text-red-300 hover:bg-red-500/20'
                : 'border-emerald-500/50 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20'
            }`}
          >
            {micOn ? '■ Стоп микрофон' : '🎙 Включить микрофон'}
          </button>
          <button
            type="button"
            disabled={!micOn}
            onPointerDown={pttDown}
            onPointerUp={pttUp}
            onPointerLeave={() => (pttHeld ? pttUp() : undefined)}
            onContextMenu={(e) => e.preventDefault()}
            className={`px-4 py-2 rounded-lg text-xs font-bold border select-none touch-none ${
              pttHeld
                ? 'border-red-500 bg-red-500/30 text-red-200'
                : 'border-cyan-500/50 text-cyan-300 hover:bg-cyan-500/10 disabled:opacity-40'
            }`}
            title="Push-to-talk: удерживайте кнопку"
          >
            {pttHeld ? '● PTT …' : '🎤 PTT (удерживать)'}
          </button>
          <span
            className={`px-2 py-1 rounded-md text-[11px] font-bold border ${
              recording
                ? 'bg-red-500/15 border-red-500/50 text-red-300 animate-pulse'
                : 'bg-gray-800 border-gray-700 text-gray-400'
            }`}
          >
            {recording ? '● ИДЁТ ЗАПИСЬ' : `○ ${channel?.vad_state ?? 'idle'}`}
          </span>
          <span className="text-[11px] text-gray-500 font-mono">
            {channel ? `сегментов: ${channel.segments} · буфер: ${channel.buffered_bytes} Б · local_only: ${channel.local_only ? 'да' : 'нет'}` : '—'}
          </span>
        </div>
        <div className="text-[11px] text-gray-500">
          Аудио не покидает машину: канал → ASR local_only (cloud — только явный opt-in R-037 вне канала). Распознанный сегмент подставляется в поле ниже.
          {channel?.last_transcript ? <span className="block text-gray-300 mt-1">Последний transcript: «{channel.last_transcript}»</span> : null}
        </div>
      </div>

      <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
        <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">
          💬 Диалог (R-084): сессия + barge-in + wake word — поверх R-081..R-083
        </h3>
        <div className="flex items-center gap-3 flex-wrap">
          <button
            type="button"
            disabled={sessionBusy}
            onClick={() => (sessionActive ? void stopSession() : void startSession(false))}
            className={`px-4 py-2 rounded-lg text-xs font-bold border ${
              sessionActive
                ? 'border-red-500/60 bg-red-500/10 text-red-300 hover:bg-red-500/20'
                : 'border-emerald-500/50 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20'
            } disabled:opacity-40`}
          >
            {sessionActive ? '■ Стоп диалога' : '▶ Диалог (VAD)'}
          </button>
          <button
            type="button"
            disabled={sessionBusy || !wakeWord?.available}
            onClick={() => (sessionActive ? void stopSession() : void startSession(true))}
            title={wakeWord ? wakeWord.reason : 'wake word статус неизвестен'}
            className="px-4 py-2 rounded-lg text-xs font-bold border border-fuchsia-500/50 bg-fuchsia-500/10 text-fuchsia-300 hover:bg-fuchsia-500/20 disabled:opacity-40"
          >
            ▶ Диалог + wake word
          </button>
          <button
            type="button"
            disabled={!sessionActive || !sessionSpeaking}
            onClick={() => void interruptSession()}
            className="px-4 py-2 rounded-lg text-xs font-bold border border-amber-500/50 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20 disabled:opacity-40"
            title="Barge-in: остановить озвучку и слушать"
          >
            ✋ Barge-in
          </button>
          <span
            className={`px-2 py-1 rounded-md text-[11px] font-bold border ${
              sessionSpeaking
                ? 'bg-amber-500/15 border-amber-500/50 text-amber-300 animate-pulse'
                : sessionActive && session?.state === 'armed'
                  ? 'bg-fuchsia-500/15 border-fuchsia-500/50 text-fuchsia-300'
                  : sessionActive
                    ? 'bg-emerald-500/15 border-emerald-500/50 text-emerald-300'
                    : 'bg-gray-800 border-gray-700 text-gray-400'
            }`}
          >
            {sessionActive ? `● ${session?.state ?? ''}${sessionSpeaking ? ' (TTS)' : ''}` : '○ idle'}
          </span>
          <span className="text-[11px] text-gray-500 font-mono">
            {session
              ? `сессия ${session.session_id ?? '—'} · turn'ов: ${session.turns}/${session.max_turns} · claims: ${session.claims.length} · ASR ${session.asr_tier ?? '—'} · local_only: ${session.local_only ? 'да' : 'нет'}`
              : '—'}
          </span>
        </div>
        <div className="flex items-center gap-4 flex-wrap text-xs">
          <label className="flex items-center gap-1.5 text-gray-300 cursor-pointer" title="vad.wake_word.enabled — строго opt-in, по умолчанию ВЫКЛ; openWakeWord локально, маленькая модель">
            <input type="checkbox" checked={wakeEnabled} onChange={(e) => setWakeEnabled(e.target.checked)} />
            Wake word (opt-in{wakeWord ? (wakeWord.available ? `, ${wakeWord.model}` : ` — недоступен: ${wakeWord.reason}`) : ''})
          </label>
          <label className="flex items-center gap-1.5 text-gray-300 cursor-pointer" title="Речь во время TTS останавливает воспроизведение">
            <input type="checkbox" checked={bargeIn} onChange={(e) => setBargeIn(e.target.checked)} />
            Barge-in
          </label>
          <button
            type="button"
            onClick={() => void saveDialogConfig()}
            className="px-3 py-1.5 rounded-lg text-xs font-semibold border border-cyan-500/50 text-cyan-300 hover:bg-cyan-500/10"
          >
            Сохранить
          </button>
          {wakeWord && (
            <span className={`text-[11px] ${wakeWord.available ? 'text-emerald-300' : 'text-amber-300'}`}>
              openWakeWord: {wakeWord.available ? 'доступен' : 'нет'} · порог {wakeWord.threshold} · VRAM ~{wakeWord.vram_gb} GB
            </span>
          )}
        </div>
        {session?.last_turn && (
          <div className="rounded-lg border border-gray-800 bg-gray-950 p-3 text-xs space-y-1">
            <div className="text-gray-500">
              последний turn: <span className="text-gray-300">{session.last_turn.intent}</span>
              {typeof session.last_turn.e2e_ms === 'number' ? <> · e2e: <span className="text-gray-300">{session.last_turn.e2e_ms} мс</span></> : null}
              {session.last_turn.has_audio ? <span className="text-amber-300"> · озвучен</span> : null}
            </div>
            {session.last_turn.answer ? <div className="text-gray-200 whitespace-pre-wrap">{session.last_turn.answer}</div> : null}
          </div>
        )}
        <div className="text-[11px] text-gray-500">
          Непрерывный диалог: несколько реплик подряд без PTT (сессия с таймаутом молчания {session?.session_timeout_sec ?? 30} с). Barge-in — речь во время TTS останавливает озвучку. При простое {session?.idle_unload_sec ?? 60} с ASR/wake word выгружаются (VRAM-claims, R-071). Аудио не покидает машину (local_only).
        </div>
      </div>

      <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
        <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Voice loop (R-036): текст → intent → Capability Gateway → TTS</h3>
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={3}
          placeholder="Например: «выполни agent.context.read» (WRITE-запрос потребует подтверждения) или просто вопрос локальной модели…"
          className="w-full rounded-lg bg-gray-950 border border-gray-700 px-3 py-2 text-sm text-gray-100 focus:border-cyan-500 outline-none"
        />
        <div className="flex gap-2 flex-wrap">
          <button
            type="button"
            disabled={busy || !text.trim()}
            onClick={() => void runTurn()}
            className="px-4 py-2 rounded-lg text-xs font-bold bg-gradient-to-r from-cyan-500 to-blue-500 text-white hover:from-cyan-600 hover:to-blue-600 disabled:opacity-50"
          >
            {busy ? '…' : '▶ Turn (ASR→gateway→TTS)'}
          </button>
          <button
            type="button"
            disabled={busy || !text.trim()}
            onClick={() => void synth()}
            className="px-4 py-2 rounded-lg text-xs font-bold border border-cyan-500/50 text-cyan-300 hover:bg-cyan-500/10 disabled:opacity-50"
          >
            🔊 Синтез
          </button>
          {turn?.audio_b64 && (
            <button
              type="button"
              onClick={() => playB64(turn.audio_b64!)}
              className="px-4 py-2 rounded-lg text-xs font-bold border border-gray-700 text-gray-300 hover:border-gray-500"
            >
              ↻ Повторить ответ
            </button>
          )}
        </div>
        {notice && <div className="text-xs text-amber-300">{notice}</div>}
        {turn && (
          <div className="rounded-lg border border-gray-800 bg-gray-950 p-3 text-xs space-y-1">
            <div className="text-gray-500">
              intent: <span className="text-gray-300">{turn.intent}</span>
              {turn.capability ? <> · capability: <span className="text-cyan-300">{turn.capability}</span></> : null}
              {turn.confirmation_required ? <span className="text-amber-300"> · требуется подтверждение WRITE</span> : null}
              {typeof turn.e2e_ms === 'number' ? <> · e2e: <span className="text-gray-300">{turn.e2e_ms} мс</span></> : null}
            </div>
            <div className="text-gray-200 whitespace-pre-wrap">{turn.answer || turn.error}</div>
          </div>
        )}
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
          <div className="flex items-center justify-between flex-wrap gap-2">
            <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">STT-аудит (R-080): модель → поддержка</h3>
            <button
              type="button"
              disabled={auditBusy}
              onClick={() => void runAudit()}
              className="px-3 py-1.5 rounded-lg text-xs font-semibold border border-cyan-500/50 text-cyan-300 hover:bg-cyan-500/10 disabled:opacity-50"
            >
              {auditBusy ? '…' : '▶ Запустить аудит'}
            </button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="text-left text-gray-500 border-b border-gray-800">
                  <th className="py-1 pr-3">tier</th>
                  <th className="py-1 pr-3">модель</th>
                  <th className="py-1 pr-3">VRAM</th>
                  <th className="py-1 pr-3">disk</th>
                  <th className="py-1 pr-3">WER ru (est)</th>
                  <th className="py-1 pr-3">latency</th>
                  <th className="py-1 pr-3">installed</th>
                </tr>
              </thead>
              <tbody>
                {(auditReport?.matrix || []).map((m) => (
                  <tr key={m.tier} className="border-b border-gray-800/60 text-gray-300" title={m.role}>
                    <td className="py-1 pr-3 font-mono">{m.tier}</td>
                    <td className="py-1 pr-3 font-mono text-[11px]">{m.model}</td>
                    <td className="py-1 pr-3 font-mono">{m.vram_gb} GB</td>
                    <td className="py-1 pr-3 font-mono">{m.disk_gb ?? '—'} GB</td>
                    <td className="py-1 pr-3 font-mono">{m.wer_ru_est ?? '—'}</td>
                    <td className="py-1 pr-3">{m.latency_class ?? '—'}</td>
                    <td className="py-1 pr-3">{m.installed ? <span className="text-emerald-300">да</span> : <span className="text-gray-500">нет</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {auditReport?.recommendations && (
            <div className="text-[11px] text-gray-400 space-y-1">
              <div>
                preferred tier: <span className="text-cyan-300 font-mono">{auditReport.recommendations.preferred_tier}</span> · long audio:{' '}
                <span className="text-cyan-300 font-mono">{auditReport.recommendations.long_audio_tier}</span> · цели: WER ≤{' '}
                {auditReport.targets.wer_target}, p95 ≤ {auditReport.targets.p95_ms_target} мс
              </div>
              {auditReport.recommendations.notes.map((n, i) => (
                <div key={i} className="text-gray-500">• {n}</div>
              ))}
              {auditReport.last_report_at ? <div className="text-gray-600">последний отчёт: {auditReport.last_report_at} (data/voice/stt_audit.json)</div> : null}
            </div>
          )}
        </div>
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
          <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">🔊 Локальный TTS-ответ (R-083)</h3>
          <div className="flex items-center gap-2 flex-wrap text-xs">
            <label className="text-gray-400">Голос:</label>
            <select
              value={ttsVoice}
              onChange={(e) => setTtsVoice(e.target.value)}
              className="rounded-lg bg-gray-950 border border-gray-700 px-2 py-1.5 text-xs text-gray-100"
            >
              {(ttsStatus?.voices || []).map((v) => (
                <option key={v.id} value={v.id}>
                  {v.id} ({v.language}){v.installed ? '' : ' — не скачан'}
                </option>
              ))}
            </select>
            <label className="text-gray-400 ml-2">Скорость: {ttsSpeed.toFixed(1)}×</label>
            <input
              type="range"
              min={ttsStatus?.min_speed ?? 0.5}
              max={ttsStatus?.max_speed ?? 2.0}
              step={0.1}
              value={ttsSpeed}
              onChange={(e) => setTtsSpeed(Number(e.target.value))}
              className="w-32"
            />
          </div>
          <div className="flex items-center gap-4 flex-wrap text-xs">
            <label className="flex items-center gap-1.5 text-gray-300 cursor-pointer">
              <input type="checkbox" checked={ttsEnabled} onChange={(e) => setTtsEnabled(e.target.checked)} />
              TTS включён
            </label>
            <label className="flex items-center gap-1.5 text-gray-300 cursor-pointer" title="loop.synthesize_answers — озвучивать ответы агента в voice loop">
              <input type="checkbox" checked={speakAnswers} onChange={(e) => setSpeakAnswers(e.target.checked)} />
              Озвучивать ответы агента
            </label>
            <button
              type="button"
              onClick={() => void saveTtsConfig()}
              className="px-3 py-1.5 rounded-lg text-xs font-semibold border border-cyan-500/50 text-cyan-300 hover:bg-cyan-500/10"
            >
              Сохранить
            </button>
          </div>
          <div className="text-[11px] text-gray-500">
            Синтез локальный (Piper/Kokoro, без сети). Каталог голосов — data/voice/models.json; бинарники в data/voice/models/tts/ (не в git).
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-2">
          <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Модели (data/voice/models)</h3>
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="text-left text-gray-500 border-b border-gray-800">
                  <th className="py-1 pr-3">id</th>
                  <th className="py-1 pr-3">kind</th>
                  <th className="py-1 pr-3">vram</th>
                  <th className="py-1">installed</th>
                </tr>
              </thead>
              <tbody>
                {(models?.models || []).map((m) => (
                  <tr key={m.kind + ':' + m.id} className="border-b border-gray-800/60 text-gray-300">
                    <td className="py-1 pr-3 font-mono">{m.id}</td>
                    <td className="py-1 pr-3">{m.kind}</td>
                    <td className="py-1 pr-3 font-mono">{m.vram_gb ?? '—'}</td>
                    <td className="py-1">{m.installed ? <span className="text-emerald-300">да</span> : <span className="text-gray-500">нет</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="text-[11px] text-gray-500">Бинарники не в git — загрузка вручную по data/voice/README.md и docs/VOICE.md</div>
        </div>
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-2">
          <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Журнал (что услышано/сказано)</h3>
          <div className="space-y-1 max-h-64 overflow-y-auto text-xs">
            {journal.length === 0 && <div className="text-gray-500">Пока пусто</div>}
            {journal.slice().reverse().map((j, i) => (
              <div key={i} className="rounded-md bg-gray-950 border border-gray-800 px-2 py-1">
                <div className="text-gray-500 font-mono text-[10px]">{j.ts} · {j.kind}{j.correlation_id ? ` · ${j.correlation_id}` : ''}</div>
                {j.heard ? <div className="text-gray-300">🎤 {j.heard}</div> : null}
                {j.answer ? <div className="text-gray-400">🔊 {j.answer}</div> : null}
                {j.text ? <div className="text-gray-400">🔊 {j.text}</div> : null}
                {j.kind === 'channel' ? <div className="text-cyan-300/80">канал R-081 · local_only · {j.duration_sec ?? '?'} с</div> : null}
                {j.kind === 'audit' ? <div className="text-cyan-300/80">аудит R-080 · preferred {String(j.preferred_tier ?? '?')}</div> : null}
                {j.kind === 'tts_config' ? <div className="text-cyan-300/80">TTS-конфиг R-083</div> : null}
                {j.kind === 'consent' ? <div className="text-amber-300/80">cloud ASR: {j.cloud_asr_enabled ? 'ВКЛ' : 'ВЫКЛ'}</div> : null}
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
