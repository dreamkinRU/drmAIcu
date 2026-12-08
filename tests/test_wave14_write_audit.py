# -*- coding: utf-8 -*-
"""Wave 14 (R-189): gate-аудит mutating API — scripts/api_write_audit.py.

- текущий репо проходит (все known в allowlist, нет новых missing);
- новый деструктивный роут без token → missing (fail-closed);
- роут с confirmation_token в теле → ok.

Запуск: python -m pytest tests/test_wave14_write_audit.py -q
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.join(BASE, 'scripts'))

import api_write_audit as a  # noqa: E402


def test_current_repo_has_no_missing():
    rows = a.audit()
    bad = [r for r in rows if r['status'] == 'missing']
    assert not bad, 'new unprotected mutating routes: %s' % [r['route'] for r in bad]
    assert sum(1 for r in rows if r['status'] == 'ok') > 0


def test_new_destructive_route_without_token_fails(tmp_path, monkeypatch):
    bad_file = tmp_path / 'routes_zzz_wave14.py'
    bad_file.write_text(
        "from fastapi import APIRouter\nrouter = APIRouter()\n"
        "@router.post('/api/zzz/delete-all')\ndef f(payload: dict):\n    return {'ok': True}\n",
        encoding='utf-8')
    monkeypatch.setattr(a, 'API_DIR', str(tmp_path))
    rows = a.audit()
    hit = [r for r in rows if r['route'] == '/api/zzz/delete-all']
    assert hit and hit[0]['status'] == 'missing'


def test_route_with_token_is_ok(tmp_path, monkeypatch):
    ok_file = tmp_path / 'routes_zzz_wave14b.py'
    ok_file.write_text(
        "from fastapi import APIRouter\nrouter = APIRouter()\n"
        "@router.post('/api/zzz/apply')\ndef f(payload: dict):\n    token = payload.get('confirmation_token')\n    return {'ok': bool(token)}\n",
        encoding='utf-8')
    monkeypatch.setattr(a, 'API_DIR', str(tmp_path))
    rows = a.audit()
    hit = [r for r in rows if r['route'] == '/api/zzz/apply']
    assert hit and hit[0]['status'] == 'ok'


def test_cli_exit_code(tmp_path, monkeypatch):
    monkeypatch.setattr(a, 'API_DIR', str(tmp_path))
    (tmp_path / 'routes_zzz.py').write_text(
        "from fastapi import APIRouter\nrouter = APIRouter()\n"
        "@router.post('/api/zzz/merge')\ndef f(payload: dict):\n    return {}\n", encoding='utf-8')
    assert a.main() == 1
