// Dev file-watcher: пересборка dist/ при изменении исходников UI на лету.
// Запускается только в dev-режиме (launcher_supervisor.py --dev). Prod не держит watcher —
// триггер пересборки там только событие (git pull / merge PR) при старте/рестарте.
// Stdlib-only (fs.watch recursive, debounce 500 мс) — без новых зависимостей.
import { watch, existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const SRC = join(ROOT, 'src');
const UI_BUILD_FILE = join(ROOT, 'data', 'ui_build.json');
const DEBOUNCE_MS = 500;
const WATCHED_FILES = ['package.json', 'package-lock.json', 'vite.config.js', 'index.html', 'vite-rollback-plugin.js'];

let timer = null;
let building = false;
let queued = false;

function writeUiBuild(state, started = null, finished = null) {
  try {
    mkdirSync(dirname(UI_BUILD_FILE), { recursive: true });
    writeFileSync(UI_BUILD_FILE, JSON.stringify({ state, started, finished }), 'utf-8');
  } catch { /* тост — best effort */ }
}

function say(msg) {
  console.log(`[dev-watch ${new Date().toLocaleTimeString('ru-RU')}] ${msg}`);
}

function runBuild() {
  if (building) { queued = true; return; }
  building = true;
  const started = Date.now() / 1000;
  writeUiBuild('building', started);
  say('src changed — npm run build');
  const npm = process.platform === 'win32' ? 'npm.cmd' : 'npm';
  const child = spawn(npm, ['run', 'build'], { cwd: ROOT, stdio: 'inherit' });
  const finish = (code) => {
    building = false;
    writeUiBuild('done', started, Date.now() / 1000);
    say(`build finished (exit ${code})`);
    if (queued) { queued = false; schedule(); }
  };
  child.on('close', finish);
  child.on('error', (err) => { say(`build failed: ${err.message}`); finish(1); });
}

function schedule() {
  if (timer) clearTimeout(timer);
  timer = setTimeout(runBuild, DEBOUNCE_MS);
}

const watchers = [];
if (existsSync(SRC)) {
  watchers.push(watch(SRC, { recursive: true }, () => schedule()));
}
for (const name of WATCHED_FILES) {
  const p = join(ROOT, name);
  if (existsSync(p)) {
    watchers.push(watch(p, () => schedule()));
  }
}

say(`watching src/ + ${WATCHED_FILES.join(', ')} (debounce ${DEBOUNCE_MS}ms, watchers: ${watchers.length})`);
process.on('SIGINT', () => process.exit(0));
process.on('SIGTERM', () => process.exit(0));
