import type { RepoStatus, RepoSyncPreview, RepoSyncResult, RepoSyncStep } from '../../types';

export type SyncTone = 'ok' | 'err' | 'warn' | 'info' | 'idle';

export interface IdentityWarning {
  kind: 'detached' | 'no_upstream';
  text: string;
}

/**
 * Read-only предупреждение об identity репозитория (R-008/GIT-UX-01):
 * detached HEAD / нет upstream — Sync fail closed (R-007/GIT-01).
 */
export function identityWarning(
  source: (Pick<RepoStatus, 'branch' | 'upstream'> & { detached?: boolean })
    | (Pick<RepoSyncPreview, 'branch' | 'upstream'> & { detached?: boolean })
    | null | undefined,
): IdentityWarning | null {
  if (!source) return null;
  const detached = source.detached === true || source.branch === 'HEAD';
  if (detached) {
    return {
      kind: 'detached',
      text: 'Detached HEAD: вы вне ветки, поэтому Sync заблокирован (fail closed). Сначала вернитесь на ветку, например: git checkout ' + (source.upstream || 'main'),
    };
  }
  if (!source.upstream) {
    return {
      kind: 'no_upstream',
      text: 'У ветки ' + (source.branch || '—') + ' нет upstream, поэтому Sync заблокирован (fail closed). Настройте tracking: git push -u origin ' + (source.branch || '<ветка>'),
    };
  }
  return null;
}

const SYNC_STEP_LABELS: Record<string, string> = {
  identity: 'Проверка ветки и upstream',
  add: 'git add -A',
  commit: 'Коммит локальных изменений',
  'pull --rebase': 'Получение с remote (pull --rebase)',
  identity_after_pull: 'Проверка ветки после pull',
  merged_pr_check: 'Последний merged PR',
  push: 'Отправка на remote (push)',
  push_verified: 'Проверка push (upstream = HEAD)',
};

export function syncStepLabel(step: unknown): string {
  const key = typeof step === 'string' ? step : '';
  return Object.prototype.hasOwnProperty.call(SYNC_STEP_LABELS, key) ? SYNC_STEP_LABELS[key] : key || '—';
}

export function syncStepTone(step: Pick<RepoSyncStep, 'ok'>): SyncTone {
  if (step.ok === false) return 'err';
  if (step.ok === true) return 'ok';
  return 'idle';
}

export function pushVerified(result: Pick<RepoSyncResult, 'steps'> | null | undefined): boolean {
  return !!result?.steps?.some(s => s.step === 'push_verified' && s.ok === true);
}

export function previewCompletenessLabel(complete: unknown): { tone: SyncTone; text: string } {
  return complete
    ? { tone: 'ok', text: 'Preview полный' }
    : { tone: 'warn', text: 'Preview неполный' };
}
