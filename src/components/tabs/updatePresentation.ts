export function cleanCommandOutput(value: unknown): string {
  if (typeof value !== 'string') return '';
  return value
    .replace(/\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/g, '')
    .replace(/(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]/g, '')
    .replace(/\x1b[@-_]/g, '')
    .replace(/\r\n?/g, '\n');
}

const STATE_LABELS: Record<string, string> = {
  IDLE: 'Ожидание', CHECKED: 'План готов', APPLYING: 'Обновление',
  CODE_UPDATED: 'Исходники обновлены', RESTORING: 'Восстановление',
  PREPARING: 'Подготовка окружения', RESTART_REQUIRED: 'Требуется перезапуск',
  COMPLETED: 'Завершено', FAILED: 'Ошибка',
  RECOVERY_REQUIRED: 'Требуется восстановление', UPDATE_NEEDS_REPAIR: 'Требуется исправление',
};

export function updateStateLabel(state: unknown): string {
  return typeof state === 'string' ? (Object.prototype.hasOwnProperty.call(STATE_LABELS, state) ? STATE_LABELS[state] : state) : '—';
}

export function hasNpmWarnings(step: {step?: string; ok?: boolean; stdout?: unknown; stderr?: unknown}): boolean {
  return step.step === 'npm' && step.ok === true && [step.stdout, step.stderr].some(value => /^\s*npm\s+warn(?:ing)?\b/im.test(cleanCommandOutput(value)));
}

export function formatFingerprint(value: unknown): string {
  return typeof value === 'string' && /^[0-9a-f]{64}$/.test(value) ? 'sha256:' + value.slice(0, 12) : '—';
}

export interface FrontendFacts {
  built?: boolean;
  assets?: number;
  fingerprint?: string | null;
  updated_at?: string | null;
}

export function frontendFactsLabel(frontend: unknown): string {
  if (!frontend || typeof frontend !== 'object') return '—';
  const facts = frontend as FrontendFacts;
  if (!facts.built) return 'не собран';
  return `${facts.assets ?? 0} ассетов · ${formatFingerprint(facts.fingerprint)}`;
}

export interface PatchesOverview {
  available?: boolean;
  total?: number;
  applied?: number;
  pending?: number;
  locked?: boolean;
  journal_pending?: boolean;
}

export function patchesSummaryText(patches: unknown): string {
  if (!patches || typeof patches !== 'object' || !(patches as PatchesOverview).available) return 'PATCHMASTER недоступен';
  const p = patches as PatchesOverview;
  const locked = p.locked || p.journal_pending ? 'да' : 'нет';
  return `всего ${p.total ?? 0} · применено ${p.applied ?? 0} · ожидают ${p.pending ?? 0} · блокировка: ${locked}`;
}
