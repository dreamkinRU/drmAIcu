# -*- coding: utf-8 -*-
"""R-127 · OPS-01 (lane33, issue #163): тесты doctor — core/doctor.py (read-only отчёт) + GET /api/doctor.

Проверяем: схему отчёта (overall ok/warn/error, per-check {id,name,status,detail,recommendation}),
обязательные проверки (python/node/git/ollama/порты 8080+5173/data_writable/dist/версия), бюджет времени
(≤15 мин, practically единицы секунд), read-only гарантию (прогона над tmp-базой не создаёт/не меняет
файлы), REST-эндпоинт (200 без Origin, Cache-Control: no-store) и CLI (python -m core.doctor --json).
"""
import json
import os
import socket
import subprocess
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from core import doctor as doc  # noqa: E402
from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402


def build_app():
    """Тот же wiring, что в main.py, но без nicegui (см. tests/test_e2e_api.py)."""
    app = FastAPI(title='drmAIcu doctor tests')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return app


@pytest.fixture(scope='module')
def client():
    return TestClient(build_app(), base_url='http://localhost:8080')


def test_report_schema_and_required_checks():
    report = doc.run_doctor()
    assert report['success'] is True
    assert report['read_only'] is True
    assert report['overall'] in doc.STATUSES
    assert 0 <= report['duration_ms'] <= doc.TIME_BUDGET_MS
    checks = report['checks']
    assert len(checks) == len(doc.CHECK_IDS)
    assert {c['id'] for c in checks} == set(doc.CHECK_IDS)
    required = {'python', 'node', 'git', 'ollama', 'port_8080', 'port_5173',
                'data_writable', 'dist', 'app_version'}
    assert required <= {c['id'] for c in checks}
    for c in checks:
        assert set(c) == {'id', 'name', 'status', 'detail', 'recommendation'}
        assert c['status'] in doc.STATUSES
        assert isinstance(c['detail'], str) and c['detail']
        assert isinstance(c['recommendation'], str)
        if c['status'] != doc.STATUS_OK:
            assert c['recommendation'], 'у warn/error должна быть рекомендация: %s' % c['id']


def test_overall_and_counts_consistent():
    report = doc.run_doctor()
    counts = {s: 0 for s in doc.STATUSES}
    for c in report['checks']:
        counts[c['status']] += 1
    assert report['counts'] == counts
    expected = (doc.STATUS_ERROR if counts[doc.STATUS_ERROR]
                else doc.STATUS_WARN if counts[doc.STATUS_WARN] else doc.STATUS_OK)
    assert report['overall'] == expected


def test_fast_well_under_15_min_budget():
    report = doc.run_doctor()
    assert report['duration_ms'] < 60_000, 'doctor должен выполняться секунды, а не минуты'


def test_python_check_ok_on_supported_version():
    c = doc.check_python()
    assert c['id'] == 'python'
    if sys.version_info >= (3, 12):
        assert c['status'] == doc.STATUS_OK


def test_node_missing_is_error_with_recommendation(monkeypatch):
    monkeypatch.setattr(doc.shutil, 'which', lambda name: None)
    c = doc.check_node()
    assert c['status'] == doc.STATUS_ERROR
    assert c['recommendation']


def test_git_missing_is_error(monkeypatch):
    monkeypatch.setattr(doc.shutil, 'which', lambda name: None)
    c = doc.check_git()
    assert c['status'] == doc.STATUS_ERROR
    assert c['recommendation']


def test_port_check_open_and_closed():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
        srv.bind(('127.0.0.1', 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        c = doc.check_port(port, 'port_test', 'Тестовый порт', 'поднимите сервис')
        assert c['status'] == doc.STATUS_OK
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        closed = s.getsockname()[1]
    c = doc.check_port(closed, 'port_test', 'Тестовый порт', 'поднимите сервис')
    assert c['status'] == doc.STATUS_WARN
    assert c['recommendation'] == 'поднимите сервис'


def test_data_writable_check_readonly_via_os_access(tmp_path):
    (tmp_path / 'data').mkdir()
    c = doc.check_data_writable(str(tmp_path))
    assert c['id'] == 'data_writable'
    assert c['status'] in (doc.STATUS_OK, doc.STATUS_ERROR)
    missing = doc.check_data_writable(str(tmp_path / 'no_such_base'))
    assert missing['status'] in (doc.STATUS_WARN, doc.STATUS_ERROR)


def test_run_doctor_does_not_write_anything(tmp_path):
    """Read-only гарантия: прогон doctor над tmp-базой не создаёт и не меняет файлы."""
    base = tmp_path / 'proj'
    (base / 'data').mkdir(parents=True)
    (base / 'dist').mkdir()
    (base / 'dist' / 'index.html').write_text('<html></html>', encoding='utf-8')
    (base / 'version.py').write_text("VERSION = '0.0.0-test'\n", encoding='utf-8')

    def snapshot(root):
        out = {}
        for r, _d, files in os.walk(root):
            for n in files:
                p = os.path.join(r, n)
                st = os.stat(p)
                out[os.path.relpath(p, root)] = (st.st_size, st.st_mtime_ns)
        return out

    before = snapshot(base)
    report = doc.run_doctor(base=str(base))
    after = snapshot(base)
    assert before == after, 'doctor изменил файловую систему: %s' % (
        {k for k in set(before) | set(after) if before.get(k) != after.get(k)})
    assert report['success'] is True
    ids = {c['id'] for c in report['checks']}
    assert {'data_writable', 'dist', 'git_repo', 'app_version'} <= ids
    git_repo = next(c for c in report['checks'] if c['id'] == 'git_repo')
    assert git_repo['status'] == doc.STATUS_WARN  # tmp-база — не git-репозиторий


def test_rest_doctor_endpoint_read_only_no_origin(client):
    r = client.get('/api/doctor')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert data['overall'] in doc.STATUSES
    assert data['read_only'] is True
    assert data['checks'] and len(data['checks']) == len(doc.CHECK_IDS)
    assert {c['id'] for c in data['checks']} == set(doc.CHECK_IDS)
    for c in data['checks']:
        assert set(c) == {'id', 'name', 'status', 'detail', 'recommendation'}
        assert c['status'] in doc.STATUSES
    assert data['counts']['ok'] + data['counts']['warn'] + data['counts']['error'] == len(data['checks'])
    assert r.headers.get('cache-control') == 'no-store'


def test_cli_json(tmp_path):
    env = dict(os.environ)
    env['PYTHONPATH'] = BASE + os.pathsep + env.get('PYTHONPATH', '')
    r = subprocess.run([sys.executable, '-m', 'core.doctor', '--json', '--base', BASE],
                       cwd=BASE, env=env, capture_output=True, text=True, timeout=180)
    assert r.returncode in (0, 1)
    report = json.loads(r.stdout)
    assert report['success'] is True and report['read_only'] is True
    assert report['overall'] in doc.STATUSES
    assert len(report['checks']) == len(doc.CHECK_IDS)
