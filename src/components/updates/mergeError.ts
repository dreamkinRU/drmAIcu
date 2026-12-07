import { t } from '../../i18n';
import type { MergePrResult } from '../../services/api';

const CODE_KEYS: Record<string, string> = {
  pr_checks_not_green: 'shell.mergeErrChecksNotGreen',
  merge_conflict: 'shell.mergeErrConflict',
  pr_rebased_onto_main: 'shell.mergeErrRebased',
  pr_head_mismatch: 'shell.mergeErrHeadMismatch',
  dirty_worktree: 'shell.mergeErrDirty',
  not_main_branch: 'shell.mergeErrNotMain',
  not_main_upstream: 'shell.mergeErrNotMainUpstream',
  merge_failed: 'shell.mergeErrFailed',
  pr_not_open: 'shell.mergeErrNotOpen',
  invalid_pr_number: 'shell.mergeErrInvalidNumber',
};

export function mergePrError(res: MergePrResult | null | undefined): string {
  if (!res) return t('shell.mergeNoResponse');
  const code = res.code || '';
  const key = CODE_KEYS[code];
  if (key) return t(key);
  return res?.error || t('shell.mergeFailed');
}
