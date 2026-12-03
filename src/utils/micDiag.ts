const DIAG_KEY = 'drmMicDiag';

export interface MicDiagSnapshot {
  at: number;
  mute?: Record<string, unknown> | null;
  power?: Record<string, unknown> | null;
}

export function loadMicDiag(): MicDiagSnapshot | null {
  try {
    const raw = localStorage.getItem(DIAG_KEY);
    if (!raw) return null;
    const j = JSON.parse(raw);
    if (!j || typeof j !== 'object' || typeof j.at !== 'number') return null;
    return j as MicDiagSnapshot;
  } catch {
    return null;
  }
}

export function saveMicDiag(patch: { mute?: Record<string, unknown> | null; power?: Record<string, unknown> | null }): void {
  try {
    const prev = loadMicDiag();
    const next: MicDiagSnapshot = {
      at: Date.now(),
      mute: 'mute' in patch ? patch.mute ?? null : prev?.mute ?? null,
      power: 'power' in patch ? patch.power ?? null : prev?.power ?? null,
    };
    localStorage.setItem(DIAG_KEY, JSON.stringify(next));
  } catch {
    void 0;
  }
}
