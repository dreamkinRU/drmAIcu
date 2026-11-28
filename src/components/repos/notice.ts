export type Notice = { kind: 'ok' | 'err' | 'warn'; text: string } | null;

export const PATH_STORAGE_KEY = 'drmAIcu.repos.defaultPath';
const NOTICE_KEY = 'drmAIcu.repos.notice';

// STICKY NOTICE: ошибка сохраняется в sessionStorage — страница перезагружается
// после Sync, но текст ошибки остаётся видимым, пока пользователь не закроет его.
export function loadStickyNotice(): Notice {
  try {
    const raw = sessionStorage.getItem(NOTICE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed && (parsed.kind === 'ok' || parsed.kind === 'err' || parsed.kind === 'warn') && typeof parsed.text === 'string') {
        return parsed;
      }
    }
  } catch { /* повреждённые данные игнорируем */ }
  return null;
}

export function storeNotice(n: Notice) {
  try {
    if (n) sessionStorage.setItem(NOTICE_KEY, JSON.stringify(n));
    else sessionStorage.removeItem(NOTICE_KEY);
  } catch { /* домашний режим без sessionStorage — просто не сохраняем */ }
}
