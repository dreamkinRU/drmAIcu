import assert from 'node:assert/strict';
import { identityWarning, syncStepLabel, syncStepTone, pushVerified, previewCompletenessLabel } from '../src/components/repos/syncPresentation.ts';

// R-008/GIT-UX-01: identity-предупреждения (fail closed из R-007)
assert.equal(identityWarning(null), null);
assert.equal(identityWarning({ branch: 'main', upstream: 'origin/main' }), null);
const detached = identityWarning({ branch: 'HEAD', upstream: '' });
assert.equal(detached.kind, 'detached');
assert.match(detached.text, /Detached HEAD/);
assert.match(detached.text, /fail closed/);
assert.equal(identityWarning({ branch: 'main', upstream: '', detached: true }).kind, 'detached');
const noUpstream = identityWarning({ branch: 'feature-x', upstream: '' });
assert.equal(noUpstream.kind, 'no_upstream');
assert.match(noUpstream.text, /git push -u origin feature-x/);
assert.equal(identityWarning({ branch: 'HEAD', upstream: 'origin/main', detached: false }).kind, 'detached');

// русские подписи шагов Sync
assert.equal(syncStepLabel('identity'), 'Проверка ветки и upstream');
assert.equal(syncStepLabel('pull --rebase'), 'Получение с remote (pull --rebase)');
assert.equal(syncStepLabel('push_verified'), 'Проверка push (upstream = HEAD)');
assert.equal(syncStepLabel('custom_step'), 'custom_step');
assert.equal(syncStepLabel(undefined), '—');

assert.equal(syncStepTone({ ok: true }), 'ok');
assert.equal(syncStepTone({ ok: false }), 'err');
assert.equal(syncStepTone({}), 'idle');

assert.equal(pushVerified({ steps: [{ step: 'push', ok: true }, { step: 'push_verified', ok: true, head: 'abc', upstream_sha: 'abc' }] }), true);
assert.equal(pushVerified({ steps: [{ step: 'push', ok: true }] }), false);
assert.equal(pushVerified({ steps: [{ step: 'push_verified', ok: false }] }), false);
assert.equal(pushVerified(null), false);

assert.deepEqual(previewCompletenessLabel(true), { tone: 'ok', text: 'Preview полный' });
assert.deepEqual(previewCompletenessLabel(false), { tone: 'warn', text: 'Preview неполный' });
assert.deepEqual(previewCompletenessLabel(undefined), { tone: 'warn', text: 'Preview неполный' });

console.log('test_ui_presentation: syncPresentation assertions passed');
