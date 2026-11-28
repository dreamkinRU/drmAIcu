import { useCallback, useEffect, useRef, useState } from 'react';
import type {
  VoiceJournalEntry,
  VoiceMetricsResponse,
  VoiceModelsResponse,
  VoiceStatusResponse,
  VoiceSynthResponse,
  VoiceTurnResponse,
} from '../../types';

async function getJson<T>(url: string): Promise<T | null> {
  try {
    const res = await fetch(url, { cache: 'no-store' });
    if (!res.ok) return null;
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

async function postJson<T>(url: string, body: unknown): Promise<T | null> {
  try {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    return (await res.json()) as T;
  } catch {
    return null;
  }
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

  const refresh = useCallback(async () => {
    const [s, m, mt, j] = await Promise.all([
      getJson<VoiceStatusResponse>('/api/voice/status'),
      getJson<VoiceModelsResponse>('/api/voice/models'),
      getJson<VoiceMetricsResponse>('/api/voice/metrics?limit=50'),
      getJson<{ success: boolean; journal: VoiceJournalEntry[] }>('/api/voice/journal?limit=30'),
    ]);
    if (s) setStatus(s);
    if (m) setModels(m);
    if (mt) setMetrics(mt);
    if (j && j.success) setJournal(j.journal);
  }, []);

  useEffect(() => {
    void refresh();
    const t = window.setInterval(() => void refresh(), 5000);
    return () => window.clearInterval(t);
  }, [refresh]);

  const playB64 = (b64: string) => {
    try {
      const a = new Audio('data:audio/wav;base64,' + b64);
      audioRef.current = a;
      void a.play().catch(() => setNotice('Автовоспроизведение заблокировано браузером'));
    } catch {
      setNotice('Не удалось воспроизвести аудио');
    }
  };

  const runTurn = async () => {
    if (!text.trim() || busy) return;
    setBusy(true);
    setNotice(null);
    const r = await postJson<VoiceTurnResponse>('/api/voice/turn', { text: text.trim(), synthesize: true });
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
    const r = await postJson<VoiceSynthResponse>('/api/voice/synthesize', { text: text.trim() });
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
    const r = await postJson<{ success: boolean; consent?: { enabled: boolean } }>('/api/voice/cloud-consent', {
      enabled,
      note: enabled ? 'Включено из UI (R-037 opt-in)' : 'Выключено из UI',
    });
    setNotice(r && r.success ? `Cloud ASR fallback: ${enabled ? 'ВКЛ (opt-in)' : 'ВЫКЛ'}` : 'Не удалось сменить согласие');
    void refresh();
  };

  const res = status?.resources;
  const gauges = metrics?.gauges || {};
  const counters = metrics?.counters || {};

  return (
    <div className="space-y-6">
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
          <div className="text-[11px] text-gray-500">Бинарники не в git — загрузка описана в data/voice/README.md и docs/VOICE.md</div>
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
                {j.kind === 'consent' ? <div className="text-amber-300/80">cloud ASR: {j.cloud_asr_enabled ? 'ВКЛ' : 'ВЫКЛ'}</div> : null}
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
