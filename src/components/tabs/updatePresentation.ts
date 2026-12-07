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

export function formatMsk(value?: string | null): string {
  if (!value) return '\u2014';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '\u2014';
  const parts = new Intl.DateTimeFormat('ru-RU', {
    timeZone: 'Europe/Moscow',
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hour12: false,
  }).formatToParts(date);
  const get = (type: string) => parts.find(p => p.type === type)?.value ?? '';
  return `${get('year')}.${get('month')}.${get('day')} ${get('hour')}.${get('minute')}`;
}

export function frontendFactsLabel(frontend: unknown): string {
  if (!frontend || typeof frontend !== 'object') return '—';
  const facts = frontend as FrontendFacts;
  if (!facts.built) return 'не собран';
  return `${facts.assets ?? 0} ассетов · отпечаток ${formatFingerprint(facts.fingerprint)} · сборка ${formatMsk(facts.updated_at)}`;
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

const JOURNAL_STEP_LABELS: Record<string, string> = {
  backup: 'Резервная копия локальных изменений',
  'backup:park': 'Парковка больших untracked-файлов (резерв)',
  'backup:stash': 'Stash локальных изменений (git stash)',
  'backup:bundle': 'Сборка backup-бандла (архив резерва)',
  merge: 'Вливка изменений: fast-forward до origin/main',
  'smoke:py_compile': 'Smoke-проверка Python (py_compile)',
  restore: 'Восстановление локальных изменений из резерва',
  environment: 'Подготовка окружения (зависимости)',
  python: 'Установка Python-зависимостей (pip install -r requirements.txt)',
  npm: 'Установка npm-зависимостей (npm ci)',
  frontend_build: 'Сборка фронтенда (npm run build)',
};

/** Человекочитаемое действие для journal-события (active_step) вместо сырого кода шага. */
export function journalStepLabel(step: unknown): string {
  if (typeof step !== 'string' || !step) return '—';
  return Object.prototype.hasOwnProperty.call(JOURNAL_STEP_LABELS, step) ? JOURNAL_STEP_LABELS[step] : step;
}

export interface MergedPrRef {
  number: number;
  title: string;
  sha?: string;
}

/** Влитые PR из incoming_commits journal-записи: subject вида "Merge PR #307: <title>". */
export function mergedPrsFromCommits(commits?: { sha?: string; subject?: string }[] | null): MergedPrRef[] {
  const out: MergedPrRef[] = [];
  for (const commit of commits || []) {
    const subject = typeof commit?.subject === 'string' ? commit.subject : '';
    const match = /#(\d+)/.exec(subject);
    if (!match) continue;
    const number = Number(match[1]);
    const title = subject.replace(/^[Mm]erge (?:PR|pull request) #\d+:?\s*/, '').trim() || subject;
    out.push({
      number,
      title: title.length > 160 ? title.slice(0, 157) + '…' : title,
      sha: typeof commit?.sha === 'string' ? commit.sha.slice(0, 12) : undefined,
    });
  }
  return out;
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

export function formatDurationSec(sec: number | null | undefined): string {
  if (sec === null || sec === undefined || !Number.isFinite(sec) || sec < 0) return '—';
  const total = Math.round(sec);
  const m = Math.floor(total / 60);
  const s = total % 60;
  return m > 0 ? `${m}:${String(s).padStart(2, '0')} мин` : `${s} с`;
}

/** v4.1.120#353 — версия + последний влитый PR; #manual когда PR-номер не определился (ручные коммиты). */
export function fmtVerPr(v: string | null | undefined, pr: number | null | undefined): string {
  if (!v) return '—';
  return `v${v} #${pr ?? 'manual'}`;
}

export function checkCountdown(lastCheckAt: number | null, now: number, intervalMs: number): { pct: number; secsLeft: number | null } {
  if (lastCheckAt === null || !Number.isFinite(lastCheckAt) || intervalMs <= 0) return { pct: 0, secsLeft: null };
  const elapsed = Math.max(0, now - lastCheckAt);
  return {
    pct: Math.min(100, (elapsed / intervalMs) * 100),
    secsLeft: Math.max(0, Math.ceil((intervalMs - elapsed) / 1000)),
  };
}

export interface StepTiming {
  durationSec: number | null;
  elapsedSec: number | null;
  etaSec: number | null;
}

const STEP1_DONE_STATES = ['CHECKED', 'APPLYING', 'CODE_UPDATED', 'RESTORING', 'PREPARING', 'RESTART_REQUIRED', 'COMPLETED', 'RECOVERY_REQUIRED', 'UPDATE_NEEDS_REPAIR'];
const STEP2_DONE_STATES = ['CODE_UPDATED', 'RESTORING', 'PREPARING', 'RESTART_REQUIRED', 'COMPLETED', 'UPDATE_NEEDS_REPAIR'];
const STEP3_DONE_STATES = ['RESTART_REQUIRED', 'COMPLETED'];

export function stepTimings(live: { created_at?: string; events?: { at?: string; state?: string }[] } | null | undefined, nowMs: number): StepTiming[] {
  const events = (live?.events || [])
    .map(e => ({ at: e.at ? Date.parse(e.at) : NaN, state: e.state || '' }))
    .filter(e => !Number.isNaN(e.at))
    .sort((a, b) => a.at - b.at);
  const start = live?.created_at && !Number.isNaN(Date.parse(live.created_at))
    ? Date.parse(live.created_at)
    : (events[0]?.at ?? nowMs);
  const at = (states: string[]) => events.find(e => states.includes(e.state))?.at ?? null;
  const b1 = at(STEP1_DONE_STATES);
  const b2 = at(STEP2_DONE_STATES);
  const b3 = at(STEP3_DONE_STATES);
  const durations: (number | null)[] = [
    b1 !== null ? (b1 - start) / 1000 : null,
    b1 !== null && b2 !== null ? (b2 - b1) / 1000 : null,
    b2 !== null && b3 !== null ? (b3 - b2) / 1000 : null,
  ];
  const done = durations.map(d => d !== null);
  const doneDurations = durations.filter((d): d is number => d !== null);
  const avg = doneDurations.length ? doneDurations.reduce((a, b) => a + b, 0) / doneDurations.length : null;
  const firstOpen = done.findIndex(d => !d);
  const lastEventAt = events.length ? events[events.length - 1].at : null;
  const lastBoundary = Math.max(start, b1 ?? -Infinity, b2 ?? -Infinity, b3 ?? -Infinity, lastEventAt ?? -Infinity);
  return [0, 1, 2].map(i => {
    if (done[i]) return { durationSec: durations[i], elapsedSec: null, etaSec: null };
    if (i === firstOpen) {
      return { durationSec: null, elapsedSec: (nowMs - lastBoundary) / 1000, etaSec: avg !== null ? avg * (3 - i) : null };
    }
    return { durationSec: null, elapsedSec: null, etaSec: avg !== null ? avg * (3 - i) : null };
  });
}

/** Может ли PR быть залит в main через панель: green ИЛИ none (draft без запущенного CI); red/pending — нет. */
export function canMergePr(checks: unknown): boolean {
  return checks === 'green' || checks === 'none';
}

/** Read-only признак наличия обновления по read-model версий (R-004/UPD-04): версия отличается ИЛИ origin/main впереди по коммитам (behind.count > 0, PR без релиз-бампа). */
export function versionTuple(value: unknown): [number, number, number] | null {
  if (typeof value !== 'string') return null;
  const m = /^(\d+)\.(\d+)\.(\d+)$/.exec(value.trim());
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null;
}

export function compareVersions(a: unknown, b: unknown): number {
  const ta = versionTuple(a);
  const tb = versionTuple(b);
  if (!ta || !tb) return 0;
  for (let i = 0; i < 3; i++) {
    if (ta[i] !== tb[i]) return ta[i] < tb[i] ? -1 : 1;
  }
  return 0;
}

export function isUpdateAvailable(versions: unknown): boolean {
  if (!versions || typeof versions !== 'object') return false;
  const v = versions as { installed?: string | null; cached_remote?: string | null; behind?: { count?: number } | null };
  if (!v.installed || !v.cached_remote) return false;
  // семвер-сравнение: апдейт только когда remote строго старше installed;
  // локально впереди (installed > cached_remote, stale ref) — не «даунгрейд»
  if (compareVersions(v.cached_remote, v.installed) > 0) return true;
  return Boolean(v.behind && typeof v.behind.count === 'number' && v.behind.count > 0);
}

export function updateAvailableLabel(versions: unknown): string {
  if (!versions || typeof versions !== 'object') return '—';
  const v = versions as { installed?: string | null; cached_remote?: string | null; behind?: { count?: number } | null };
  if (!v.installed || !v.cached_remote) return '—';
  if (compareVersions(v.cached_remote, v.installed) > 0) return 'да';
  if (v.behind && typeof v.behind.count === 'number' && v.behind.count > 0) return 'да';
  return 'нет';
}
