import assert from 'node:assert/strict';
import { cleanCommandOutput, updateStateLabel, hasNpmWarnings, formatFingerprint, frontendFactsLabel, patchesSummaryText, updateSteps, activeStepLabel, operationActivityLabel, blockerHint, formatBytes, formatDate, updateAvailableLabel, canMergePr, formatMsk, formatDurationSec, stepTimings, checkCountdown, fmtVerPr } from '../src/components/tabs/updatePresentation.ts';

assert.equal(cleanCommandOutput('\x1b[32mPASS\x1b[0m\r\nnext'), 'PASS\nnext');
assert.equal(cleanCommandOutput('\x1b]8;;https://example.com\x1b\\link\x1b]8;;\x1b\\'), 'link');
assert.equal(cleanCommandOutput('\x9b36mtext\x1b[39m'), 'text');
assert.equal(cleanCommandOutput('plain [32m text'), 'plain [32m text');
assert.equal(cleanCommandOutput(undefined), '');
assert.equal([ 'out', 'err' ].map(cleanCommandOutput).join('\n'), 'out\nerr');
assert.equal(updateStateLabel('COMPLETED'), 'Завершено');
assert.equal(updateStateLabel('RESTART_REQUIRED'), 'Требуется перезапуск');
assert.equal(updateStateLabel('FUTURE_STATE'), 'FUTURE_STATE');
assert.equal(updateStateLabel('toString'), 'toString');
assert.equal(hasNpmWarnings({step:'npm',ok:true,stderr:'\x1b[33mnpm warn deprecated recharts\x1b[0m'}), true);
assert.equal(hasNpmWarnings({step:'npm',ok:false,stderr:'npm warn deprecated'}), false);
assert.equal(hasNpmWarnings({step:'npm',ok:true,stderr:'npm error ERESOLVE'}), false);
assert.equal(hasNpmWarnings({step:'frontend_build',ok:true,stderr:'npm warn example'}), false);
assert.equal(formatFingerprint('ab'.repeat(32)), 'sha256:' + 'ab'.repeat(6));
assert.equal(formatFingerprint('AB'.repeat(32)), '—');
assert.equal(formatFingerprint('xyz'), '—');
assert.equal(formatFingerprint(null), '—');
assert.equal(frontendFactsLabel(null), '—');
assert.equal(frontendFactsLabel({built: false}), 'не собран');
assert.equal(frontendFactsLabel({built: true, assets: 7, fingerprint: 'cd'.repeat(32)}), '7 ассетов · отпечаток sha256:' + 'cd'.repeat(6) + ' · сборка —');
assert.equal(frontendFactsLabel({built: true, assets: 0, fingerprint: null}), '0 ассетов · отпечаток — · сборка —');
assert.equal(patchesSummaryText(null), 'PATCHMASTER недоступен');
assert.equal(patchesSummaryText({available: false}), 'PATCHMASTER недоступен');
assert.equal(patchesSummaryText({available: true, total: 5, applied: 2, pending: 3, locked: false, journal_pending: false}), 'всего 5 · применено 2 · ожидают 3 · блокировка: нет');
assert.equal(patchesSummaryText({available: true, total: 1, applied: 1, pending: 0, journal_pending: true}), 'всего 1 · применено 1 · ожидают 0 · блокировка: да');

// R-004/UPD-04: видимые шаги прогресса (done/active/pending)
assert.deepEqual(updateSteps('IDLE').map(s => s.state), ['active', 'pending', 'pending']);
assert.deepEqual(updateSteps('CHECKED').map(s => s.state), ['done', 'active', 'pending']);
assert.deepEqual(updateSteps('APPLYING').map(s => s.state), ['done', 'active', 'pending']);
assert.deepEqual(updateSteps('CODE_UPDATED').map(s => s.state), ['done', 'done', 'active']);
assert.deepEqual(updateSteps('COMPLETED').map(s => s.state), ['done', 'done', 'done']);
assert.deepEqual(updateSteps('RESTART_REQUIRED').map(s => s.state), ['done', 'done', 'done']);
assert.deepEqual(updateSteps('FAILED').map(s => s.state), ['active', 'pending', 'pending']);
assert.deepEqual(updateSteps(undefined).map(s => s.number), [1, 2, 3]);
// R-170/UPD-08: CHECKED + входящих нет (behind=0) — шаг 2 не active
assert.deepEqual(updateSteps('CHECKED', true).map(x => x.state), ['done', 'pending', 'pending']);
assert.deepEqual(updateSteps('CHECKED', false).map(x => x.state), ['done', 'active', 'pending']);
assert.deepEqual(updateSteps('APPLYING', true).map(x => x.state), ['done', 'active', 'pending']);
assert.equal(updateSteps('CHECKED')[0].title, 'Проверка и план');

assert.equal(activeStepLabel('npm', 'fallback'), 'npm ci');
assert.equal(activeStepLabel('backup', 'fallback'), 'Резервирование');
assert.equal(activeStepLabel('unknown_step', 'fallback'), 'fallback');
assert.equal(activeStepLabel(undefined, 'fallback'), 'fallback');

assert.equal(operationActivityLabel('/api/updates/incoming'), 'Получение актуального плана GitHub (fetch)');
assert.equal(operationActivityLabel('/api/updates/check'), 'Проверка Git');
assert.equal(operationActivityLabel('/api/updates/apply'), 'Резервирование и обновление');
assert.equal(operationActivityLabel('/api/updates/prepare'), 'Подготовка окружения');
assert.equal(operationActivityLabel('/api/updates/recover'), 'Восстановление Git');
assert.equal(operationActivityLabel('/api/updates/whatever'), 'Выполнение операции');

// block-инструкции (UPD-04)
assert.match(blockerHint('Автообновление поддерживается только для main, отслеживающий origin/main.'), /git checkout main/);
assert.match(blockerHint('Локальная ветка содержит собственные коммиты (ahead=2).'), /Sync/);
assert.match(blockerHint('Есть незавершённые Git-конфликты; сначала завершите merge/rebase вручную.'), /merge\/rebase/);
assert.match(blockerHint('package.json изменен без package-lock.json — зависимости нельзя воспроизводимо.'), /package-lock\.json/);
assert.match(blockerHint('Обнаружены файлы миграций БД; требуется отдельная проверка миграций до обновления.'), /миграц/);
assert.equal(blockerHint('какая-то неизвестная блокировка'), 'какая-то неизвестная блокировка');
assert.equal(blockerHint(42), '');

assert.equal(formatBytes(undefined), '—');
assert.equal(formatBytes(-5), '—');
assert.equal(formatBytes(512), '512 Б');
assert.equal(formatBytes(2048), '2.0 КБ');
assert.equal(formatBytes(5 * 1024 * 1024), '5.0 МБ');

assert.equal(formatDate(undefined), '—');
assert.equal(formatDate('not-a-date'), '—');
assert.notEqual(formatDate('2026-11-28T10:00:00+03:00'), '—');

assert.equal(updateAvailableLabel(null), '—');
assert.equal(updateAvailableLabel({installed: null, cached_remote: '3.19.14'}), '—');
assert.equal(updateAvailableLabel({installed: '3.19.13', cached_remote: '3.19.13'}), 'нет');
assert.equal(updateAvailableLabel({installed: '3.19.13', cached_remote: '3.19.14'}), 'да');
assert.equal(updateAvailableLabel({installed: '4.1.13', cached_remote: '4.1.13', behind: {count: 0}}), 'нет');
assert.equal(updateAvailableLabel({installed: '4.1.13', cached_remote: '4.1.13', behind: {count: 2}}), 'да');
assert.equal(updateAvailableLabel({installed: '4.1.13', cached_remote: '4.1.13', behind: null}), 'нет');
assert.equal(canMergePr('green'), true);
assert.equal(canMergePr('none'), true);
assert.equal(canMergePr('pending'), false);
assert.equal(canMergePr('red'), false);
assert.equal(canMergePr(undefined), false);

console.log('25 presentation assertions passed + UPD-04 helpers (steps/labels/blockers/format) passed');

// UI shell: MSK formatting, durations, step timings
assert.equal(formatMsk(undefined), '—');
assert.equal(formatMsk('not-a-date'), '—');
assert.equal(formatMsk('2026-11-30T12:00:00+00:00'), '2026.11.30 15.00');
assert.equal(formatMsk('2026-11-30T21:05:00+00:00'), '2026.12.01 00.05');
assert.equal(formatDurationSec(null), '—');
assert.equal(formatDurationSec(-3), '—');
assert.equal(formatDurationSec(5), '5 с');
assert.equal(formatDurationSec(65), '1:05 мин');

const t0 = Date.parse('2026-11-30T12:00:00+00:00');
const live = {
  created_at: '2026-11-30T12:00:00+00:00',
  events: [
    { at: '2026-11-30T12:00:10+00:00', state: 'CHECKED' },
    { at: '2026-11-30T12:01:10+00:00', state: 'CODE_UPDATED' },
    { at: '2026-11-30T12:03:10+00:00', state: 'COMPLETED' },
  ],
};
const timingsDone = stepTimings(live, t0 + 200000);
assert.deepEqual(timingsDone.map(t => t.durationSec), [10, 60, 120]);
assert.deepEqual(timingsDone.map(t => t.elapsedSec), [null, null, null]);

const liveActive = {
  created_at: '2026-11-30T12:00:00+00:00',
  events: [
    { at: '2026-11-30T12:00:10+00:00', state: 'CHECKED' },
    { at: '2026-11-30T12:00:40+00:00', state: 'APPLYING' },
  ],
};
const timingsActive = stepTimings(liveActive, t0 + 70000);
assert.equal(timingsActive[0].durationSec, 10);
assert.equal(timingsActive[1].elapsedSec, 30);
assert.equal(timingsActive[1].etaSec, 20);
assert.equal(timingsActive[2].etaSec, 10);

const timingsIdle = stepTimings(null, t0);
assert.deepEqual(timingsIdle.map(t => t.durationSec), [null, null, null]);
assert.equal(timingsIdle[0].elapsedSec, 0);

console.log('UI shell presentation assertions passed (formatMsk/formatDurationSec/stepTimings)');

// checkCountdown: 10s auto-check progress bar
assert.deepEqual(checkCountdown(null, 1000, 10000), { pct: 0, secsLeft: null });
assert.deepEqual(checkCountdown(1000, 1000, 10000), { pct: 0, secsLeft: 10 });
assert.deepEqual(checkCountdown(1000, 6000, 10000), { pct: 50, secsLeft: 5 });
assert.deepEqual(checkCountdown(1000, 11000, 10000), { pct: 100, secsLeft: 0 });
console.log('checkCountdown assertions passed');

// isUpdateAvailable: версия ИЛИ behind > 0 (PR без релиз-бампа тоже виден как обновление)
import { isUpdateAvailable } from '../src/components/tabs/updatePresentation.ts';
assert.equal(isUpdateAvailable(null), false);
assert.equal(isUpdateAvailable({ installed: '4.1.15', cached_remote: '4.1.15', behind: { count: 0 } }), false);
assert.equal(isUpdateAvailable({ installed: '4.1.15', cached_remote: '4.1.15', behind: { count: 2, commits: [{ sha: 'abc' }] } }), true);
assert.equal(isUpdateAvailable({ installed: '4.1.14', cached_remote: '4.1.15', behind: { count: 0 } }), true);
console.log('isUpdateAvailable assertions passed');

// семвер-сравнение: локально впереди (installed > cached_remote) — НЕ апдейт, никакого «даунгрейда»
import { compareVersions, versionTuple } from '../src/components/tabs/updatePresentation.ts';
import { isUpdateAvailable as isUpd } from '../src/components/tabs/updatePresentation.ts';
assert.equal(compareVersions('4.1.24', '4.1.22'), 1);
assert.equal(compareVersions('4.1.22', '4.1.24'), -1);
assert.equal(compareVersions('4.1.24', '4.1.24'), 0);
assert.equal(compareVersions('4.10.0', '4.9.9'), 1);
assert.deepEqual(versionTuple('4.1.24'), [4, 1, 24]);
assert.equal(versionTuple('4.1'), null);
assert.equal(updateAvailableLabel({installed: '4.1.24', cached_remote: '4.1.22'}), 'нет');
assert.equal(isUpd({installed: '4.1.24', cached_remote: '4.1.22'}), false);
assert.equal(isUpd({installed: '4.1.22', cached_remote: '4.1.24'}), true);

// journalStepLabel / mergedPrsFromCommits: понятные действия и влитые PR в журнале обновлений
import { journalStepLabel, mergedPrsFromCommits } from '../src/components/tabs/updatePresentation.ts';
assert.equal(journalStepLabel('merge'), 'Вливка изменений: fast-forward до origin/main');
assert.equal(journalStepLabel('backup:stash'), 'Stash локальных изменений (git stash)');
assert.equal(journalStepLabel('smoke:py_compile'), 'Smoke-проверка Python (py_compile)');
assert.equal(journalStepLabel('frontend_build'), 'Сборка фронтенда (npm run build)');
assert.equal(journalStepLabel('some_new_step'), 'some_new_step');
assert.equal(journalStepLabel(undefined), '—');
assert.equal(journalStepLabel(''), '—');
assert.deepEqual(mergedPrsFromCommits(undefined), []);
assert.deepEqual(mergedPrsFromCommits([{ sha: 'abc123', subject: 'fix: minor tweak' }]), []);
assert.deepEqual(
  mergedPrsFromCommits([
    { sha: 'a8d8b0f1234567890', subject: 'Merge PR #307: perf(updates): ускорены опросы мастера' },
    { sha: 'deadbeef', subject: 'chore(release): auto version 4.1.36' },
  ]),
  [{ number: 307, title: 'perf(updates): ускорены опросы мастера', sha: 'a8d8b0f12345' }],
);
assert.deepEqual(
  mergedPrsFromCommits([{ subject: 'Merge pull request #42 from branch' }]),
  [{ number: 42, title: 'from branch', sha: undefined }],
);
console.log('journalStepLabel/mergedPrsFromCommits assertions passed');

assert.equal(fmtVerPr('4.1.120', 353), 'v4.1.120 #353');
assert.equal(fmtVerPr('4.1.120', null), 'v4.1.120 #manual');
assert.equal(fmtVerPr('4.1.120', undefined), 'v4.1.120 #manual');
assert.equal(fmtVerPr(null, 353), '—');
assert.equal(fmtVerPr(undefined, null), '—');
console.log('fmtVerPr assertions passed');
