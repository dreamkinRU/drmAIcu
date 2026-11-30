# -*- coding: utf-8 -*-
"""core.screen.bench — lane55 SCREEN-STAB (issue #204): R-176 — bench computer-use (fake screen, 5–10 сценариев).

run_bench(actions, scenarios) прогоняет сценарии через UIAActions (в тестах — fake UIA/input/indexer,
без реального экрана), считает success_rate и uia_first_share, пишет метрики OBS
(`screen.computer_use.success_rate`, `screen.computer_use_success_rate`, `screen.uia_first_share`),
counter `screen.computer_use.bench`, journal `kind=computer_use_bench` и persistent-отчёт
`data/screen/computer_use_bench.json` (envelope STORAGE_CONTRACT §8.1: owner, schema_version,
atomic replace, fail-closed на unknown schema — guards.load_json_storage).

Fail-closed: UIA недоступен → vision-fallback (с логом, без падения); guardrails violation →
block + alert (счётчик в отчёте `guardrails_violations` — на bench-цели должен быть 0).
Пороги (R-141): BENCH_TARGETS success_rate >= 0.80 на fake-наборе, uia_first_share >= 0.50.

Модуль stdlib-only на import; все зависимости — core.obs/core.screen/guards (lazy-heavy не нужны).
"""
import os
import threading
import time
from datetime import datetime, timezone

import guards
from core import obs as _obs
from core import screen as _screen
from core.screen import guardrails as _guardrails
from core.screen import uia_actions as _uia_actions

SCHEMA_VERSION = 1
BENCH_FILENAME = 'computer_use_bench.json'
BENCH_OWNER = 'core/screen'

# R-141 acceptance: пороги bench (fake-набор)
BENCH_TARGETS = {
    'computer_use_bench_success_rate_min': 0.80,
    'uia_first_share_min': 0.50,
}

# 8 сценариев на fake screen (UIA-дерево + vision-index моки — в tests/test_lane55_screen_stab.py)
DEFAULT_SCENARIOS = [
    {'name': 'click-save-button', 'action': 'click',
     'params': {'target': 'Сохранить'}, 'expect_backend': 'uia'},
    {'name': 'double-click-file', 'action': 'double_click',
     'params': {'target': 'отчёт.txt'}, 'expect_backend': 'uia'},
    {'name': 'type-into-edit', 'action': 'type',
     'params': {'target': 'Текст документа', 'text': 'привет мир'}, 'expect_backend': 'uia'},
    {'name': 'hotkey-ctrl-s', 'action': 'hotkey',
     'params': {'keys': ['ctrl', 's']}, 'expect_backend': 'input'},
    {'name': 'select-list-item', 'action': 'select',
     'params': {'target': 'Пункт списка'}, 'expect_backend': 'uia'},
    {'name': 'expand-tree-node', 'action': 'expand',
     'params': {'target': 'Дерево узлов'}, 'expect_backend': 'uia'},
    {'name': 'scroll-pane-down', 'action': 'scroll',
     'params': {'target': 'Область прокрутки', 'amount': 5}, 'expect_backend': 'uia'},
    {'name': 'click-vision-only-button', 'action': 'click',
     'params': {'target': 'Vision-only кнопка'}, 'expect_backend': 'index'},
]


def _ts():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _base(base_dir=None):
    return base_dir or _screen.SCREEN_DIR


def bench_path(base_dir=None):
    return os.path.join(_base(base_dir), BENCH_FILENAME)


def run_bench(actions=None, scenarios=None, base_dir=None, write=True):
    """
    R-176 bench: прогон сценариев через UIAActions.execute (dry_run=False, но backend'и fake в тестах).
    -> report dict {'total','passed','failed','success_rate','uia_first_share','guardrails_violations',
                    'targets','scenarios','at','elapsed_ms'}; пишет OBS gauges/counters + journal +
    atomic envelope-отчёт data/screen/computer_use_bench.json (redaction SEC-02).
    """
    acts = actions if actions is not None else _uia_actions.get_actions()
    base = _base(base_dir)
    scenarios = list(scenarios) if scenarios else list(DEFAULT_SCENARIOS)
    t0 = time.perf_counter()
    violations0 = _guardrails.violation_summary()['total']
    results = []
    for sc in scenarios:
        sc = sc if isinstance(sc, dict) else {'name': str(sc), 'action': 'click', 'params': {}}
        try:
            r = acts.execute(str(sc.get('action') or ''), dict(sc.get('params') or {}))
        except Exception as e:
            r = {'success': False, 'code': 'exception', 'error': str(e)[:200]}
        r = r if isinstance(r, dict) else {'success': False, 'code': 'bad_result'}
        results.append({
            'name': str(sc.get('name') or sc.get('action') or '?'),
            'action': str(sc.get('action') or ''),
            'success': bool(r.get('success')),
            'backend': r.get('backend'),
            'code': r.get('code'),
            'expect_backend': sc.get('expect_backend'),
        })
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    total = len(results)
    passed = sum(1 for r in results if r['success'])
    success_rate = round(passed / total, 4) if total else None
    share = _uia_actions.uia_first_share()
    violations = max(0, _guardrails.violation_summary()['total'] - violations0)
    if success_rate is not None:
        _obs.gauge('screen.computer_use.success_rate', success_rate)
        _obs.gauge('screen.computer_use_success_rate', success_rate)
    if share is not None:
        _obs.gauge('screen.uia_first_share', share)
    target_rate = float(BENCH_TARGETS['computer_use_bench_success_rate_min'])
    _obs.inc('screen.computer_use.bench', result='ok' if (success_rate is not None and success_rate >= target_rate) else 'below_target',
             scenarios=total)
    _obs.gauge('screen.computer_use.bench.last_ms', elapsed_ms)
    report = {
        'schema_version': SCHEMA_VERSION, 'kind': 'computer_use-bench', 'at': _ts(),
        'total': total, 'passed': passed, 'failed': total - passed,
        'success_rate': success_rate, 'uia_first_share': share,
        'guardrails_violations': violations,
        'targets': dict(BENCH_TARGETS),
        'scenarios': results,
        'elapsed_ms': elapsed_ms,
    }
    report = _screen.redact_obj(report)
    if write:
        path = bench_path(base)
        with _LOCK:
            lock_err = guards.storage_write_guard(path, SCHEMA_VERSION)
            if lock_err:
                raise RuntimeError('bench report locked (unknown schema, no downgrade): %s' % lock_err)
            guards.atomic_write_json(path, guards.storage_envelope(BENCH_OWNER, report, SCHEMA_VERSION))
    _screen.journal_append({'kind': 'computer_use_bench', 'total': total, 'passed': passed,
                            'success_rate': success_rate, 'uia_first_share': share,
                            'guardrails_violations': violations, 'elapsed_ms': elapsed_ms}, base_dir=base)
    _obs.emit('screen.computer_use.bench', 'bench: %d/%d ok (success_rate=%s, uia_first_share=%s, violations=%d)'
              % (passed, total, success_rate, share, violations),
              level='info' if (success_rate is not None and success_rate >= target_rate and violations == 0) else 'warning',
              total=total, passed=passed, success_rate=success_rate, uia_first_share=share,
              guardrails_violations=violations, elapsed_ms=elapsed_ms)
    return report


def load_bench(base_dir=None):
    """Кэшированный последний bench-отчёт (envelope, fail-closed: unknown schema → None) или None."""
    res = guards.load_json_storage(bench_path(base_dir), SCHEMA_VERSION)
    if res.get('state') == 'OK' and isinstance(res.get('data'), dict):
        return res['data']
    return None


def bench_status(base_dir=None):
    """Read-only статус последнего bench: available/at/метрики/пороги/state файла."""
    path = bench_path(base_dir)
    res = guards.load_json_storage(path, SCHEMA_VERSION)
    data = res.get('data') if isinstance(res.get('data'), dict) else None
    return {
        'available': res.get('state') == 'OK' and data is not None,
        'state': res.get('state'),
        'error': res.get('error') or '',
        'bench_path': os.path.relpath(path, _base(base_dir)),
        'at': (data or {}).get('at'),
        'total': (data or {}).get('total'),
        'passed': (data or {}).get('passed'),
        'success_rate': (data or {}).get('success_rate'),
        'uia_first_share': (data or {}).get('uia_first_share'),
        'guardrails_violations': (data or {}).get('guardrails_violations'),
        'targets': dict(BENCH_TARGETS),
    }


_LOCK = threading.Lock()
