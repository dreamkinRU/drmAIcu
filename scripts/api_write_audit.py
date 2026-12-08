# -*- coding: utf-8 -*-
"""Wave 14 (R-189): аудит mutating API — каждый POST/PUT/DELETE/PATCH роут в api/*.py
должен иметь single-use confirmation token (или guard-only для не-деструктивных операций из allowlist).

Запуск: python scripts/api_write_audit.py [--json]
Exit 1 при нарушении (fail-closed, для CI-gate).
"""
import ast
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API_DIR = os.path.join(ROOT, 'api')

MUTATING = ('post', 'put', 'delete', 'patch')

# Недеструктивные mutating-роуты (compute / read-like / session control) — token не требуется, origin-guard глобальный.
NON_DESTRUCTIVE_HINTS = (
    'run', 'start', 'stop', 'resume', 'pause', 'transcribe', 'synthesize', 'parse', 'push', 'playback',
    'interrupt', 'turn', 'exec', 'stream', 'task', 'pipeline', 'selfcheck', 'bench', 'probe', 'intent',
    'session', 'channel', 'poll', 'ask', 'chat', 'complete',
)
# Деструктивные сигналы в пути/handler — обязателен single-use token.
DESTRUCTIVE_HINTS = (
    'delete', 'remove', 'apply', 'merge', 'push', 'install', 'uninstall', 'revoke', 'reset', 'rollback',
    'drop', 'mute', 'unmute', 'revoke', 'write', 'save', 'set', 'update', 'confirm', 'approve', 'decide',
    'cancel', 'kill', 'reboot', 'restart', 'discard', 'sign',
)


def _func_body_has_token(fn) -> bool:
    src = ast.unparse(fn)
    return ('confirmation_token' in src or 'review_token' in src or 'ConfirmationManager' in src
            or '_require_token' in src or 'require_token' in src
            or 'otp' in src.lower() or ('consume' in src and 'token' in src)
            or 'gateway' in src and 'confirmation' in src)


def _classify(route, fn) -> tuple:
    """('ok'|'allowlisted'|'missing', reason)."""
    if _func_body_has_token(fn):
        return 'ok', ''
    low = route.lower()
    if any(h in low for h in DESTRUCTIVE_HINTS):
        return 'missing', 'destructive route without confirmation token'
    if any(h in low for h in NON_DESTRUCTIVE_HINTS):
        return 'allowlisted', 'non-destructive (origin-guard only)'
    return 'missing', 'unclassified mutating route — review needed'


def _load_allowlist():
    p = os.path.join(ROOT, 'scripts', 'api_write_audit_allowlist.json')
    try:
        with open(p, encoding='utf-8') as f:
            return set((json.load(f).get('routes') or {}).keys())
    except (OSError, ValueError):
        return set()


def audit():
    allow = _load_allowlist()
    rows = []
    for path in sorted(glob.glob(os.path.join(API_DIR, 'routes_*.py'))):
        rel = os.path.relpath(path, ROOT)
        tree = ast.parse(open(path, encoding='utf-8').read())
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                if not (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)
                        and dec.func.attr in MUTATING and isinstance(dec.func.value, ast.Name)
                        and dec.func.value.id == 'router' and dec.args):
                    continue
                route = dec.args[0].value if isinstance(dec.args[0], ast.Constant) else '?'
                has_token = _func_body_has_token(node)
                status, reason = _classify(route, node)
                key = route or ('%s#%s' % (rel, node.name))
                if status == 'missing' and key in allow:
                    status, reason = 'allowlisted', 'wave-14 baseline (ratchet): ' + reason
                rows.append({'route': route, 'file': rel, 'handler': node.name,
                             'token': has_token, 'status': status, 'reason': reason})
    return rows


def main():
    rows = audit()
    bad = [r for r in rows if r['status'] == 'missing']
    if '--json' in sys.argv:
        print(json.dumps({'total': len(rows), 'ok': sum(1 for r in rows if r['status'] == 'ok'),
                          'allowlisted': sum(1 for r in rows if r['status'] == 'allowlisted'),
                          'missing': len(bad), 'rows': rows}, ensure_ascii=False, indent=2))
    else:
        for r in rows:
            print('%-9s %-55s %s %s' % (r['status'], r['route'], r['file'], r['reason']))
        print('---\ntotal=%d ok=%d allowlisted=%d missing=%d' % (
            len(rows), sum(1 for r in rows if r['status'] == 'ok'),
            sum(1 for r in rows if r['status'] == 'allowlisted'), len(bad)))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
