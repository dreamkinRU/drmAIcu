# -*- coding: utf-8 -*-
"""R-131 · E2E-01 (lane33, issue #163): набор из 20 типовых e2e-задач через REST (без моков backend-логики).

FastAPI-приложение собирается в fixture БЕЗ nicegui (тот же wiring, что в main.py: local_origin_guard +
plugin_router + ALL_ROUTERS — см. tests/test_e2e_api.py), клиент — fastapi.testclient.TestClient (httpx)
с loopback-shim. Сценарии — только чтение REST (GET) + fake-git-репозиторий для repos.status через
POST /api/plugins/repos/exec с валидным loopback-Origin (mutating вызовы — только с Origin, без него 403).

Задачи (20): version, status, doctor, docs/list, md read (root + docs/), patches list/stats/progress,
plugins list+diagnostics+health, repos status + diagnostics (fake-git), screen status, screen-auto status,
updates state + overview, agents capabilities, security audit + obs metrics.

Метрика успеха R-131: ≥90% (18/20) локально без ollama/nicegui — задачи, которым нужен пакет ollama
(agents capabilities) или git-бинарник (repos), помечены skipif; итог считает test_e2e_metric_ge_90pct.
"""
import functools
import importlib.util
import os
import shutil
import subprocess
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from api import ALL_ROUTERS  # noqa: E402
from api.routes_plugins import router as plugins_diag_router  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core.plugins import routes as plugin_routes  # noqa: E402
from core.plugins.manager import PluginManager  # noqa: E402
from version import VERSION  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}
HAVE_GIT = shutil.which('git') is not None
HAVE_OLLAMA_PKG = importlib.util.find_spec('ollama') is not None
needs_git = pytest.mark.skipif(not HAVE_GIT, reason='git-бинарник не найден в PATH')
needs_ollama_pkg = pytest.mark.skipif(not HAVE_OLLAMA_PKG, reason='пакет ollama не установлен (slim-окружение без requirements.txt)')

_RESULTS = {'passed': 0, 'failed': 0, 'skipped': 0}
_SKIP_EXC = getattr(pytest.skip, 'Exception', ())


def task(fn):
    """Счётчик метрики R-131: pass/fail/skip по каждой типовой задаче."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            fn(*args, **kwargs)
        except BaseException as exc:
            if _SKIP_EXC and isinstance(exc, _SKIP_EXC):
                _RESULTS['skipped'] += 1
            else:
                _RESULTS['failed'] += 1
            raise
        _RESULTS['passed'] += 1
    return wrapper


class _LoopbackClient:
    """ASGI-shim: в проде сервер слушает 127.0.0.1, поэтому клиент loopback (см. tests/test_e2e_api.py)."""

    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    """Тот же wiring, что в main.py, но без nicegui: diag-роутер плагинов ДО plugin_router (как в main.py)."""
    app = FastAPI(title='drmAIcu e2e typical tasks (R-131)')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugins_diag_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    app.include_router(plugin_routes.plugin_router)
    return _LoopbackClient(app)


@pytest.fixture(scope='module')
def client():
    return TestClient(build_app(), base_url='http://localhost:8080')


def make_repo(tmp):
    """fake-git-репозиторий (как в tests/test_repos_*): init -b main + один коммит."""
    repo = str(tmp / 'repo')
    os.makedirs(repo)

    def g(*args):
        subprocess.run(['git'] + list(args), cwd=repo, check=True, capture_output=True)

    g('init', '-b', 'main')
    g('config', 'user.name', 'e2e-tester')
    g('config', 'user.email', 'e2e@example.com')
    g('config', 'commit.gpgsign', 'false')
    with open(os.path.join(repo, 'README.md'), 'w', encoding='utf-8') as f:
        f.write('fake repo for e2e\n')
    g('add', '-A')
    g('commit', '-m', 'init')
    return repo


@pytest.fixture(scope='module')
def repos_env(tmp_path_factory):
    """Изолированный PluginManager (tmp data) + fake-git-репо; manager возвращается на место после модуля."""
    tmp = tmp_path_factory.mktemp('e2e_repos')
    repo = make_repo(tmp)
    mgr = PluginManager(base_dir=str(tmp), data_dir=str(tmp / 'data'),
                        builtin_dir=os.path.join(BASE, 'plugins'))
    prev = plugin_routes._manager
    plugin_routes.set_manager(mgr)
    try:
        yield {'repo': repo, 'mgr': mgr}
    finally:
        plugin_routes.set_manager(prev)


# --- 20 типовых задач ---

@task
def test_01_version(client):
    """Задача 1: GET /api/version — единый источник версии (version.py)."""
    r = client.get('/api/version')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert data['version'] == VERSION and data['version']


@task
def test_02_status(client):
    """Задача 2: GET /api/status — ollama online/offline, guardian, провайдеры."""
    r = client.get('/api/status')
    assert r.status_code == 200
    data = r.json()
    assert data['ollama'] in ('online', 'offline')
    assert data['guardian'] == 'active'
    assert isinstance(data['version'], str) and data['version']
    for key in ('groq', 'openrouter', 'gemini'):
        assert isinstance(data['providers'][key], bool)


@task
def test_03_doctor(client):
    """Задача 3: GET /api/doctor (R-127) — read-only отчёт ok/warn/error."""
    r = client.get('/api/doctor')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['read_only'] is True
    assert data['overall'] in ('ok', 'warn', 'error')
    assert data['checks'] and data['duration_ms'] <= data['time_budget_ms']
    for c in data['checks']:
        assert c['status'] in ('ok', 'warn', 'error')
        assert {'id', 'name', 'status', 'detail', 'recommendation'} <= set(c)
    assert r.headers.get('cache-control') == 'no-store'


@task
def test_04_docs_list(client):
    """Задача 4: GET /api/docs/list — все *.md корня и docs/."""
    r = client.get('/api/docs/list')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert data['count'] == len(data['docs']) and data['count'] > 10
    names = {d['name'] for d in data['docs']}
    assert 'README.md' in names and 'docs/ROADMAP_CONSOLIDATED.md' in names
    for d in data['docs']:
        assert {'name', 'title', 'description', 'deprecated'} <= set(d)


@task
def test_05_md_read_root(client):
    """Задача 5: GET /api/md/README.md — чтение MD из корня."""
    r = client.get('/api/md/README.md')
    assert r.status_code == 200
    data = r.json()
    assert not data.get('error')
    assert 'drmAIcu' in data['content']


@task
def test_06_md_read_nested_docs(client):
    """Задача 6: GET /api/md/docs/OPERATIONS.md — чтение MD из docs/."""
    r = client.get('/api/md/docs/OPERATIONS.md')
    assert r.status_code == 200
    data = r.json()
    assert not data.get('error')
    assert 'launcher' in data['content'].lower()


@task
def test_07_patches_list(client):
    """Задача 7: GET /api/patches/list — список патчей PATCHMASTER."""
    r = client.get('/api/patches/list')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert isinstance(data['patches'], list)


@task
def test_08_patches_stats(client):
    """Задача 8: GET /api/patches/stats — статистика патчей."""
    r = client.get('/api/patches/stats')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert isinstance(data['stats'], dict)


@task
def test_09_patches_progress(client):
    """Задача 9: GET /api/patches/progress — прогресс применения (read-only, no-store)."""
    r = client.get('/api/patches/progress')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert 'progress' in data
    assert r.headers.get('cache-control') == 'no-store'


@task
def test_10_plugins_list_and_catalog(client):
    """Задача 10: GET /api/plugins + /api/plugins/catalog — реестр и builtin-каталог (repos доступен)."""
    r = client.get('/api/plugins')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert isinstance(data['plugins'], list)
    assert data['api_version']
    r = client.get('/api/plugins/catalog')
    assert r.status_code == 200
    cat = r.json()['catalog']
    repos = [e for e in cat if e.get('manifest') and e['manifest'].get('id') == 'repos']
    assert repos and repos[0]['available'] is True


@task
def test_11_plugins_diagnostics(client):
    """Задача 11: GET /api/plugins/diagnostics (PLUG-02) — self-check + health + manifests."""
    r = client.get('/api/plugins/diagnostics')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    for key in ('self_check', 'startup_self_check', 'health', 'manifests', 'data_warnings'):
        assert key in data


@task
def test_12_plugins_health(client):
    """Задача 12: GET /api/plugins/health — health всех плагинов."""
    r = client.get('/api/plugins/health')
    assert r.status_code == 200
    assert r.json()['success'] is True


@task
@needs_git
def test_13_repos_status_fake_git_repo(client, repos_env):
    """Задача 13: repos.status через REST exec на fake-git-репо (install/enable — с Origin, read — auto)."""
    r = client.post('/api/plugins/install', json={'source': 'builtin:repos'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    r = client.post('/api/plugins/repos/enable', headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    r = client.post('/api/plugins/repos/exec',
                    json={'capability': 'repos.status', 'params': {'path': repos_env['repo']}},
                    headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['status'] == 'done'
    res = data['result']
    assert res['ok'] is True
    assert res['branch'] == 'main'
    assert res['ahead'] == 0 and res['behind'] == 0
    assert res['detached'] is False


@task
@needs_git
def test_14_repos_diagnostics(client, repos_env):
    """Задача 14: repos.diagnostics через REST exec — Git CLI доступен."""
    r = client.post('/api/plugins/repos/exec',
                    json={'capability': 'repos.diagnostics', 'params': {}},
                    headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['status'] == 'done'
    res = data['result']
    assert res['git'] is True
    assert 'git version' in res['version']


@task
def test_15_screen_status(client):
    """Задача 15: GET /api/screen/status — backends (lazy-probe), ресурсы, tiers."""
    r = client.get('/api/screen/status')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert isinstance(data['backends'], dict) and data['backends']
    assert 'tesseract' in data['backends']
    assert 'resources' in data and 'vision_tiers' in data


@task
def test_16_screen_auto_status(client):
    """Задача 16: GET /api/screen-auto/status — autonomous всегда False, backends, limits."""
    r = client.get('/api/screen-auto/status')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert data['autonomous'] is False
    assert isinstance(data['backends'], dict)
    assert isinstance(data['limits'], dict) and data['limits']


@task
def test_17_updates_state(client):
    """Задача 17: GET /api/updates/state — read-only состояние Update Manager (журнал)."""
    r = client.get('/api/updates/state')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert isinstance(data['journal'], dict)
    assert 'state' in data['journal']


@task
def test_18_updates_overview(client):
    """Задача 18: GET /api/updates/overview — read-only read-model (версии/прогресс/диагностика/патчи)."""
    r = client.get('/api/updates/overview')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    overview = data['overview']
    assert {'versions', 'progress', 'diagnostics', 'patches'} <= set(overview)
    assert isinstance(overview['versions']['running'], str) and overview['versions']['running']
    assert r.headers.get('cache-control') == 'no-store'


@task
@needs_ollama_pkg
def test_19_agents_capabilities(client):
    """Задача 19: GET /api/agents/capabilities — Capability Gateway (AI-01/R-018). Нужен пакет ollama (agent_engine)."""
    r = client.get('/api/agents/capabilities')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    caps = data['capabilities']
    assert isinstance(caps, list) and caps
    for c in caps:
        # built-in caps: level ∈ read/write/critical; plugin caps (после repos enable) — level = permission
        assert c['id'] and c['permission'] and isinstance(c['level'], str) and c['level']


@task
def test_20_security_audit_and_obs_metrics(client):
    """Задача 20: GET /api/security/audit (карта mutating API + guard) + GET /api/obs/metrics (OBS-01)."""
    r = client.get('/api/security/audit')
    assert r.status_code == 200
    data = r.json()
    assert data['count'] == len(data['mutating_api']) and data['count'] > 5
    assert data['guard']['require_origin'] is True and data['guard']['loopback_only'] is True
    assert all(e['guard'] for e in data['mutating_api'])
    r = client.get('/api/obs/metrics')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert isinstance(data['metrics'], dict)


def test_e2e_metric_ge_90pct():
    """Метрика R-131: успех ≥90% (18/20) — passed/(passed+failed); skip (нет ollama/git) считаются отдельно."""
    done = _RESULTS['passed'] + _RESULTS['failed']
    rate = (_RESULTS['passed'] / done) if done else 1.0
    assert rate >= 0.9, (
        'R-131 метрика провалена: passed=%d failed=%d skipped=%d rate=%.2f (нужно ≥0.90)'
        % (_RESULTS['passed'], _RESULTS['failed'], _RESULTS['skipped'], rate))
