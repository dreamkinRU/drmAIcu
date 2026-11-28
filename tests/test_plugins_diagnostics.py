# -*- coding: utf-8 -*-
"""PLUG-02 (R-017): диагностика и расширяемость плагинов — self-check при старте,
health-эндпоинты, версионирование манифестов (registry vs диск vs каталог);
api/routes_plugins.py (read-only /api/plugins/{diagnostics,health,manifests},
зарегистрирован в main.py ОДНИМ include_router ДО plugin_router) + UI-статус в PluginsTab.tsx."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.plugins.manager import PluginManager
from core.plugins.models import version_tuple
from core.plugins import routes as plugin_routes

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

GOOD_PLUGIN = {
    'id': 'demo',
    'name': 'Demo Plugin',
    'version': '1.0.0',
    'description': 'Test plugin',
    'api_version': '1.0',
    'entry_point': 'plugin.py',
    'permissions': ['demo.storage.read'],
}

GOOD_PLUGIN_SRC = '''
def initialize(ctx):
    ctx.register_capability('demo.read_store', 'demo.storage.read', lambda p: {'ok': True}, 'auto')
    return True

def health():
    return {'items': 0}
'''


def _write_plugin(root, manifest=GOOD_PLUGIN, src=GOOD_PLUGIN_SRC):
    d = root / manifest['id']
    d.mkdir(parents=True, exist_ok=True)
    (d / 'plugin.json').write_text(json.dumps(manifest), encoding='utf-8')
    (d / 'plugin.py').write_text(src, encoding='utf-8')
    return d


@pytest.fixture()
def mgr(tmp_path):
    builtin = tmp_path / 'plugins_builtin'
    data = tmp_path / 'data_plugins'
    _write_plugin(builtin)
    m = PluginManager(base_dir=str(tmp_path), data_dir=str(data), builtin_dir=str(builtin))
    m.install('builtin:demo')
    return m


def test_version_tuple():
    assert version_tuple('1.2.3') == (1, 2, 3)
    assert version_tuple('2.0.0') > version_tuple('1.9.9')
    assert version_tuple('junk') == (0, 0, 0)
    assert version_tuple('') == (0, 0, 0)


def test_self_check_ok_after_install(mgr):
    report = mgr.self_check()
    assert report['ok'] is True
    assert report['core_api_version'] == '1.0'
    names = [c['name'] for c in report['checks']]
    assert 'data_dir:.' in names and 'registry_load' in names
    assert 'api_compatible:demo' in names and 'entry_point:demo' in names
    assert report['status_counts'].get('installed') == 1
    assert isinstance(report['manifests'], list) and report['manifests'][0]['id'] == 'demo'


def test_self_check_detects_broken_entry_point(mgr):
    os.remove(os.path.join(mgr.registry.get('demo').path, 'plugin.py'))
    report = mgr.self_check()
    assert report['ok'] is False
    bad = [c for c in report['checks'] if c['name'] == 'entry_point:demo']
    assert bad and bad[0]['ok'] is False


def test_manifest_versions_registry_disk_catalog(mgr):
    mv = {m['id']: m for m in mgr.manifest_versions()}
    assert mv['demo']['registry_version'] == '1.0.0'
    assert mv['demo']['manifest_version'] == '1.0.0'
    assert mv['demo']['catalog_version'] == '1.0.0'
    assert mv['demo']['update_available'] is False
    assert mv['demo']['api_compatible'] is True
    # каталог новее установленной -> update_available
    from pathlib import Path
    _write_plugin(Path(mgr.builtin_dir), manifest=dict(GOOD_PLUGIN, version='1.1.0'))
    mv = {m['id']: m for m in mgr.manifest_versions()}
    assert mv['demo']['update_available'] is True
    # манифест на диске расходится с registry -> заметно в diagnostics
    p = os.path.join(mgr.registry.get('demo').path, 'plugin.json')
    m = json.loads(open(p, encoding='utf-8').read())
    m['version'] = '9.9.9'
    open(p, 'w', encoding='utf-8').write(json.dumps(m))
    mv = {x['id']: x for x in mgr.manifest_versions()}
    assert mv['demo']['manifest_version'] == '9.9.9' and mv['demo']['registry_version'] == '1.0.0'


def test_health_all(mgr):
    mgr.enable('demo')
    health = {h['id']: h for h in mgr.health_all()}
    assert health['demo']['status'] == 'running'
    assert health['demo'].get('items') == 0  # из plugin.health()


def test_startup_self_check_stored_and_emitted(mgr, monkeypatch):
    from core import obs as _obs
    _obs.reset()
    monkeypatch.setattr(plugin_routes, '_manager', mgr)
    plugin_routes.startup_plugins()
    last = plugin_routes.get_last_self_check()
    assert last is not None and last['ok'] is True
    evs = _obs.query(kind='plugins.self_check')
    assert evs and evs[-1]['fields'].get('ok') is True


@pytest.fixture()
def client_with_tmp_manager(mgr, monkeypatch):
    import importlib
    main = importlib.import_module('main')
    from fastapi.testclient import TestClient
    old = plugin_routes._manager
    plugin_routes.set_manager(mgr)
    yield TestClient(main.app)
    plugin_routes.set_manager(old)


def test_routes_plugins_diagnostics_not_shadowed_by_pid(client_with_tmp_manager):
    c = client_with_tmp_manager
    r = c.get('/api/plugins/diagnostics')
    assert r.status_code == 200
    j = r.json()
    assert j['success'] is True and j['api_version'] == '1.0'
    assert j['self_check']['ok'] is True
    assert j['self_check']['status_counts'].get('installed') == 1
    assert isinstance(j['health'], list) and isinstance(j['manifests'], list)

    r = c.get('/api/plugins/health')
    assert r.status_code == 200 and r.json()['success'] is True
    assert any(h['id'] == 'demo' for h in r.json()['health'])

    r = c.get('/api/plugins/manifests')
    assert r.status_code == 200
    assert r.json()['manifests'][0]['id'] == 'demo'

    # старый маршрут /{pid} по-прежнему работает
    r = c.get('/api/plugins/demo')
    assert r.status_code == 200 and r.json()['plugin']['id'] == 'demo'
    # и diagnostics не перехватывается как pid
    r = c.get('/api/plugins/diagnostics')
    assert 'self_check' in r.json()


def test_routes_plugins_are_read_only(client_with_tmp_manager):
    c = client_with_tmp_manager
    # mutating на diagnostics-эндпоинтах не объявлены
    assert c.post('/api/plugins/diagnostics', json={}).status_code in (403, 405)
    assert c.delete('/api/plugins/health').status_code in (403, 405)
