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

export type UpdateStepState = 'done' | 'active' | 'pending';

export interface UpdateStepView {
  number: number;
  title: string;
  state: UpdateStepState;
}

const STEP1_DONE = ['CHECKED', 'APPLYING', 'CODE_UPDATED', 'RESTORING', 'PREPARING', 'RESTART_REQUIRED', 'COMPLETED', 'RECOVERY_REQUIRED', 'UPDATE_NEEDS_REPAIR'];
const STEP2_DONE = ['CODE_UPDATED', 'RESTORING', 'PREPARING', 'RESTART_REQUIRED', 'COMPLETED', 'UPDATE_NEEDS_REPAIR'];
const STEP3_DONE = ['RESTART_REQUIRED', 'COMPLETED'];

/** Видимые шаги мастера (R-004/UPD-04): done/active/pending по state journal/progress.
 * R-170/UPD-08: nothingToApply (state=CHECKED и behind=0 — входящих нет) — шаг 2 не «Выполняется…», а pending. */
export function updateSteps(state: unknown, nothingToApply = false): UpdateStepView[] {
  const s = typeof state === 'string' ? state : '';
  const titles = ['Проверка и план', 'Резервирование и обновление', 'Восстановление и окружение'];
  const doneFlags = [STEP1_DONE.includes(s), STEP2_DONE.includes(s), STEP3_DONE.includes(s)];
  // R-170/UPD-08: входящих обновлений нет — ни один шаг не «выполняется», все невыполненные pending
  const firstOpen = nothingToApply && s === 'CHECKED' ? -1 : doneFlags.findIndex(flag => !flag);
  return titles.map((title, i) => ({
    number: i + 1,
    title,
    state: doneFlags[i] ? 'done' : (firstOpen === i ? 'active' : 'pending'),
  }));
}

const ACTIVE_STEP_LABELS: Record<string, string> = {
  backup: 'Резервирование',
  merge: 'Fast-forward Git',
  restore: 'Восстановление файлов',
  python: 'Python зависимости',
  npm: 'npm ci',
  frontend_build: 'Сборка frontend',
};

export function activeStepLabel(step: unknown, fallback: string): string {
  return typeof step === 'string' && Object.prototype.hasOwnProperty.call(ACTIVE_STEP_LABELS, step)
    ? ACTIVE_STEP_LABELS[step]
    : fallback;
}

const OPERATION_LABELS: Record<string, string> = {
  incoming: 'Получение актуального плана GitHub (fetch)',
  check: 'Проверка Git',
  apply: 'Резервирование и обновление',
  prepare: 'Подготовка окружения',
  recover: 'Восстановление Git',
  restart: 'Перезапуск',
};

export function operationActivityLabel(path: string): string {
  const key = path.split('/').pop() || '';
  return Object.prototype.hasOwnProperty.call(OPERATION_LABELS, key) ? OPERATION_LABELS[key] : 'Выполнение операции';
}

const BLOCKER_HINTS: Array<[RegExp, string]> = [
  [/только для main/i, 'Переключитесь на ветку main (`git checkout main`) и проверьте, что upstream — origin/main.'],
  [/собственные коммиты/i, 'Опубликуйте локальные коммиты через Sync во вкладке «Репозитории» (или сбросьте ветку на origin/main).'],
  [/submodule/i, 'Submodule не поддерживают авто-резервирование — обновите их вручную.'],
  [/Git-конфликты/i, 'Сначала завершите merge/rebase вручную (`git status`, `git rebase --continue`).'],
  [/уже выполняются операции/i, 'Дождитесь завершения текущей git-операции и повторите проверку.'],
  [/package\.json изменен без package-lock/i, 'Восстановите пару package.json/package-lock.json из origin/main (`git checkout origin/main -- package.json package-lock.json`).'],
  [/миграций БД/i, 'Выполните миграции базы данных вручную до обновления.'],
];

/** Понятная block-инструкция (R-004/UPD-04): что сделать, чтобы снять блокировку. */
export function blockerHint(blocker: unknown): string {
  const text = typeof blocker === 'string' ? blocker : '';
  for (const [pattern, hint] of BLOCKER_HINTS) {
    if (pattern.test(text)) return hint;
  }
  return text;
}

export function formatBytes(value: unknown): string {
  const bytes = typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
  if (bytes === null) return '—';
  if (bytes < 1024) return `${bytes} Б`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} КБ`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} МБ`;
}

export function formatDate(value?: string | null): string {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString();
}

/** Read-only признак наличия обновления по read-model версий (R-004/UPD-04). */
export function updateAvailableLabel(versions: unknown): string {
  if (!versions || typeof versions !== 'object') return '—';
  const v = versions as { installed?: string | null; cached_remote?: string | null };
  if (!v.installed || !v.cached_remote) return '—';
  return v.installed === v.cached_remote ? 'нет' : 'да';
}
