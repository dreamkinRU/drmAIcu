import {
  ExecOutcome,
  RepoPatchStatus,
  PluginConfirmation,
  ReposDiagnostics,
  RepoBranches,
  RepoDiff,
  RepoFileContent,
  RepoLog,
  RepoRemote,
  RepoStatus,
  RepoSyncResult,
  RepoSyncPreview,
  RepoLastSyncInfo,
  SimpleGitResult,
} from '../types';

/** id плагина «Репозитории». */
export const REPOS_PLUGIN_ID = 'repos';

/**
 * Вызов capability через Capability Gateway (плагин-агностично).
 * READ (auto) выполняется сразу; WRITE (confirm) возвращает confirmation_required —
 * повторный вызов с confirmation_token исполняет подтверждённую операцию.
 */

// Бэкенд возвращает сырой текст 'execution failed: permission not granted' без указания,
// какое именно разрешение нужно. READ-разрешения (repos.read) выдаются автоматически при
// установке плагина, WRITE-разрешения (repos.write, repos.sync) — только вручную.
// Превращаем сырье в понятное сообщение с путём исправления.
function permissionDeniedError<T>(capability: string): ExecOutcome<T> {
  const perm = capability.endsWith('.sync') ? 'repos.sync' : 'repos.write';
  return {
    status: 'error',
    code: 'permission_denied',
    error: (
      `Действие «${capability}» заблокировано: не выдано WRITE-разрешение «${perm}» плагина repos. ` +
      'READ-разрешения выдаются автоматически при установке, WRITE — только вручную. ' +
      `Путь исправления: вкладка «Плагины» → раздел «Разрешения» → плагин repos → выдать «${perm}» → повторить действие. ` +
      'Подробнее: вкладка «MD» → «USER_GUIDE.md» → раздел «Типовые ошибки и пути исправления».'
    ),
  };
}

export async function execCapability<T>(
  capability: string,
  params?: Record<string, unknown>,
  confirmationToken?: string,
): Promise<ExecOutcome<T>> {
  const empty: ExecOutcome<T> = { status: 'error', error: 'backend недоступен', code: 'network' };
  try {
    const res = await fetch(`/api/plugins/${REPOS_PLUGIN_ID}/exec`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ capability, params: params ?? {}, confirmation_token: confirmationToken }),
    });
    const data = await res.json().catch(() => null);
    if (!data) return empty;
    if (data.status === 'confirmation_required' && data.confirmation) {
      return { status: 'confirmation_required', confirmation: data.confirmation as PluginConfirmation };
    }
    if (data.success && data.status === 'done') {
      return { status: 'done', result: data.result as T };
    }
    const rawError = String(data.error || 'ошибка выполнения');
    const errCode = String(data.code || 'exec_failed');
    if (rawError.includes('permission not granted') || errCode === 'permission_denied') {
      return permissionDeniedError<T>(capability);
    }
    return { status: 'error', error: rawError, code: errCode };
  } catch {
    return empty;
  }
}

// ==== типизированные обёртки capabilities плагина repos (READ — авто) ====

export const reposDiagnostics = () =>
  execCapability<ReposDiagnostics>('repos.diagnostics');

export const reposStatus = (path: string) =>
  execCapability<RepoStatus>('repos.status', { path });

export const reposLog = (path: string, limit = 30) =>
  execCapability<RepoLog>('repos.log', { path, limit });

export const reposBranches = (path: string) =>
  execCapability<RepoBranches>('repos.branches', { path });

export const reposRemote = (path: string) =>
  execCapability<RepoRemote>('repos.remote', { path });

export const reposDiff = (path: string, staged: boolean) =>
  execCapability<RepoDiff>('repos.diff', { path, staged });

export const reposReadFile = (path: string, rel: string) =>
  execCapability<RepoFileContent>('repos.read_file', { path, rel });

// ==== WRITE — вызывать через execWrite с подтверждением ====

export const reposAdd = (path: string, token?: string) =>
  execCapability<SimpleGitResult>('repos.add', { path }, token);

export const reposCommit = (path: string, message: string, token?: string) =>
  execCapability<SimpleGitResult>('repos.commit', { path, message }, token);

export const reposPush = (path: string, token?: string) =>
  execCapability<SimpleGitResult>('repos.push', { path }, token);

export const reposPull = (path: string, rebase: boolean, token?: string) =>
  execCapability<SimpleGitResult>('repos.pull', { path, rebase }, token);

export const reposFetch = (path: string, token?: string) =>
  execCapability<SimpleGitResult>('repos.fetch', { path }, token);

export const reposCheckout = (path: string, branch: string, create: boolean, token?: string) =>
  execCapability<SimpleGitResult>('repos.checkout', { path, branch, create }, token);

/** Отмена незакоммиченных изменений (WRITE, с подтверждением): restore --staged + checkout -- . Untracked не трогает. */
export const reposDiscard = (path: string, token?: string) =>
  execCapability<SimpleGitResult & { discarded?: string[] }>('repos.discard', { path }, token);

export const reposSyncPreview = (path: string) =>
  execCapability<RepoSyncPreview>('repos.sync_preview', { path });

export const reposSync = (path: string, message: string, snapshot: string, token?: string) =>
  execCapability<RepoSyncResult>('repos.sync', { path, message, snapshot }, token);

/** PATCHMASTER-мост (только чтение): патчи, crash-журнал, несинхронизированные файлы патчей. */
export const reposPatchStatus = (path: string) =>
  execCapability<RepoPatchStatus>('repos.patch_status', { path });

/** Последний результат Sync (персистентно в state плагина — переживает обновление страницы). */
export const reposLastSync = (path: string) =>
  execCapability<RepoLastSyncInfo>('repos.last_sync', { path });

/** Состояние незавершённого rebase и конфликтующие файлы (READ). */
export const reposRebaseState = (path: string) =>
  execCapability<{ ok: boolean; active: boolean; conflicts: string[] }>('repos.rebase_state', { path });

/** Продолжить rebase после ручного разрешения конфликтов (WRITE, с подтверждением). */
export const reposRebaseContinue = (path: string, token?: string) =>
  execCapability<SimpleGitResult>('repos.rebase_continue', { path }, token);

/** Отменить незавершённый rebase (WRITE, с подтверждением). */
export const reposRebaseAbort = (path: string, token?: string) =>
  execCapability<SimpleGitResult>('repos.rebase_abort', { path }, token);

/** PUT настроек плагина (путь репозитория по умолчанию). */
export async function putRepoSettings(
  settings: Record<string, string | number | boolean>,
): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await fetch(`/api/plugins/${REPOS_PLUGIN_ID}/settings`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ settings }),
    });
    const data = await res.json().catch(() => null);
    return data?.success ? { ok: true } : { ok: false, error: String(data?.error || 'ошибка сохранения настроек') };
  } catch {
    return { ok: false, error: 'backend недоступен' };
  }
}
