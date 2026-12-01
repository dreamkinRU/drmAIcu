const MUTE_KEY = 'drmMicMuted';
const CHANNEL = 'drmaicu-mic-mute';

export function isMicMuted(): boolean {
  try {
    return localStorage.getItem(MUTE_KEY) === '1';
  } catch {
    return false;
  }
}

export function setMicMuted(muted: boolean): void {
  try {
    localStorage.setItem(MUTE_KEY, muted ? '1' : '0');
    const bc = new BroadcastChannel(CHANNEL);
    bc.postMessage(muted ? 'muted' : 'unmuted');
    bc.close();
  } catch {
    void 0;
  }
}

export function onMicMuteChange(cb: (muted: boolean) => void): () => void {
  const onStorage = (e: StorageEvent) => {
    if (e.key === MUTE_KEY) cb(isMicMuted());
  };
  let bc: BroadcastChannel | null = null;
  try {
    bc = new BroadcastChannel(CHANNEL);
    bc.onmessage = () => cb(isMicMuted());
  } catch {
    bc = null;
  }
  window.addEventListener('storage', onStorage);
  return () => {
    window.removeEventListener('storage', onStorage);
    try {
      bc?.close();
    } catch {
      void 0;
    }
  };
}
