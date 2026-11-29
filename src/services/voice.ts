import type {
  VoiceAuditResponse,
  VoiceAuditRunResponse,
  VoiceChannelPushResponse,
  VoiceChannelStateResponse,
  VoiceJournalEntry,
  VoiceMetricsResponse,
  VoiceModelsResponse,
  VoiceStatusResponse,
  VoiceSynthResponse,
  VoiceTtsConfigResponse,
  VoiceTurnResponse,
  VoiceVoicesResponse,
} from '../types';

// ============================================================================
// Голосовой интерфейс (lane3 VOICE R-033..R-037 + lane16 §8.4 R-080/R-081/R-083)
// ============================================================================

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
      body: JSON.stringify(body ?? {}),
    });
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

export function voiceStatusApi(): Promise<VoiceStatusResponse | null> {
  return getJson<VoiceStatusResponse>('/api/voice/status');
}

export function voiceModelsApi(): Promise<VoiceModelsResponse | null> {
  return getJson<VoiceModelsResponse>('/api/voice/models');
}

export function voiceMetricsApi(limit = 50): Promise<VoiceMetricsResponse | null> {
  return getJson<VoiceMetricsResponse>(`/api/voice/metrics?limit=${limit}`);
}

export function voiceJournalApi(limit = 30): Promise<VoiceJournalEntry[] | null> {
  return getJson<{ success: boolean; journal: VoiceJournalEntry[] }>(`/api/voice/journal?limit=${limit}`)
    .then((r) => (r && r.success ? r.journal : null));
}

export function voiceTranscribeApi(audioB64: string, language = 'ru', tier?: string, durationSec?: number): Promise<Record<string, unknown> | null> {
  return postJson<Record<string, unknown>>('/api/voice/transcribe', {
    audio_b64: audioB64,
    language,
    ...(tier ? { tier } : {}),
    ...(durationSec !== undefined ? { duration_sec: durationSec } : {}),
  });
}

export function voiceSynthesizeApi(text: string, voice?: string, speed?: number): Promise<VoiceSynthResponse | null> {
  return postJson<VoiceSynthResponse>('/api/voice/synthesize', {
    text,
    ...(voice ? { voice } : {}),
    ...(speed !== undefined ? { speed } : {}),
  });
}

export function voiceTurnApi(text: string, synthesize = true): Promise<VoiceTurnResponse | null> {
  return postJson<VoiceTurnResponse>('/api/voice/turn', { text, synthesize });
}

export function voiceCloudConsentApi(enabled: boolean, note: string): Promise<{ success: boolean; consent?: { enabled: boolean } } | null> {
  return postJson('/api/voice/cloud-consent', { enabled, note });
}

// --- lane16 §8.4 ---

export function voiceAuditApi(): Promise<VoiceAuditResponse | null> {
  return getJson<VoiceAuditResponse>('/api/voice/audit');
}

export interface VoiceAuditSample {
  audio_b64: string;
  reference?: string;
  duration_sec?: number;
}

export function voiceAuditRunApi(benchmark = false, samples?: VoiceAuditSample[], tiers?: string[]): Promise<VoiceAuditRunResponse | null> {
  return postJson<VoiceAuditRunResponse>('/api/voice/audit/run', {
    benchmark,
    ...(samples && samples.length ? { samples } : {}),
    ...(tiers && tiers.length ? { tiers } : {}),
  });
}

export function voiceVoicesApi(): Promise<VoiceVoicesResponse | null> {
  return getJson<VoiceVoicesResponse>('/api/voice/voices');
}

export interface VoiceTtsConfigPatch {
  voice?: string;
  speed?: number;
  enabled?: boolean;
  speak_answers?: boolean;
}

export function voiceTtsConfigApi(patch: VoiceTtsConfigPatch): Promise<VoiceTtsConfigResponse | null> {
  return postJson<VoiceTtsConfigResponse>('/api/voice/tts/config', patch);
}

export function voiceChannelStateApi(): Promise<VoiceChannelStateResponse | null> {
  return getJson<VoiceChannelStateResponse>('/api/voice/channel/state');
}

export function voiceChannelPushApi(chunkB64: string, ptt: boolean | null, transcribe = true): Promise<VoiceChannelPushResponse | null> {
  return postJson<VoiceChannelPushResponse>('/api/voice/channel/push', { chunk_b64: chunkB64, ptt, transcribe });
}

export function voiceChannelResetApi(): Promise<VoiceChannelStateResponse | null> {
  return postJson<VoiceChannelStateResponse>('/api/voice/channel/reset', {});
}
