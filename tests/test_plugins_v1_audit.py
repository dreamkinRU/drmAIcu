# -*- coding: utf-8 -*-
"""PLUG-01 (R-016) audit: приёмка Plugin System v1.0.

Фиксирует поверхность v1.0: registry, loader, permissions, confirmations
(single-use token, TTL 15 мин, params-hash), Resource Governor, Capability
Gateway (register_capability: manifest-declared permission + minimum policy
READ auto / WRITE confirm / CRITICAL critical), docs PLUGIN_SYSTEM/PLUGIN_API_CONTRACT
и UI PluginsTab.tsx.
"""
import io
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.plugins import api as api_mod
from core.plugins import confirmations, models, permissions, resource_governor
from core.plugins.manager import PluginManager

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CORE_MODULES = [
    'api.py', 'atomicio.py', 'confirmations.py', 'events.py', 'lifecycle.py',
    'loader.py', 'manager.py', 'models.py', 'permissions.py', 'registry.py',
    'resource_governor.py', 'routes.py', 'secrets.py', 'settings.py',
    'worker.py', 'worker_process.py',
]


def test_plugin_api_version_is_1_0():
    assert models.PLUGIN_API_VERSION == '1.0'


def test_core_plugin_modules_present():
    for name in CORE_MODULES:
        assert os.path.isfile(os.path.join(BASE, 'core', 'plugins', name)), 'нет core/plugins/%s' % name


def test_resource_governor_surface():
    assert hasattr(resource_governor, 'PluginResourceGovernor')
    assert hasattr(resource_governor, 'PluginResourceLimitError')


def test_permission_levels_read_write_critical():
    assert permissions.permission_level('demo.storage.read') == models.PermissionLevel.READ.value
    assert permissions.permission_level('demo.storage.write') == models.PermissionLevel.WRITE.value
    assert permissions.permission_level('repos.sync') == models.PermissionLevel.WRITE.value
    assert permissions.permission_level('demo.storage.merge') == models.PermissionLevel.CRITICAL.value
    assert permissions.permission_level('demo.storage.delete') == models.PermissionLevel.CRITICAL.value
    with pytest.raises(ValueError):
        permissions.permission_level('demo.storage.unknown')


def test_minimum_policy_read_auto_write_confirm_critical():
    assert api_mod._minimum_policy('demo', 'demo.storage.read', models.PermissionLevel.READ.value) == 'auto'
    assert api_mod._minimum_policy('demo', 'demo.storage.write', models.PermissionLevel.WRITE.value) == 'confirm'
    assert api_mod._minimum_policy('demo', 'demo.storage.merge', models.PermissionLevel.CRITICAL.value) == 'critical'
    # allowlist auto-WRITE только для явно перечисленных (plugin, permission)
    assert api_mod._minimum_policy('repos', 'repos.sync', models.PermissionLevel.WRITE.value) == 'auto'
    assert ('demo', 'demo.storage.write') not in api_mod.AUTO_CONFIRMED_CAPABILITIES


class _FakeRegistry:
    def __init__(self, rec):
        self._rec = rec

    def get(self, pid):
        return self._rec if pid == self._rec.id else None


class _FakeManager:
    def __init__(self, rec):
        self.registry = _FakeRegistry(rec)


def _api_with_permissions(perms):
    rec = models.PluginRecord(id='demo', name='Demo', version='1.0.0', description='t',
                              api_version='1.0', entry_point='plugin.py', permissions=list(perms))
    return api_mod.PluginAPI(_FakeManager(rec), 'demo')


def test_register_capability_requires_manifest_permission():
    ctx = _api_with_permissions(['demo.storage.read'])
    with pytest.raises(ValueError, match='not declared in plugin manifest'):
        ctx.register_capability('demo.write_store', 'demo.storage.write', lambda p: {}, 'confirm')


def test_register_capability_rejects_weaker_policy_and_duplicates():
    ctx = _api_with_permissions(['demo.storage.read', 'demo.storage.write', 'demo.storage.merge'])
    with pytest.raises(ValueError, match='weaker than required'):
        ctx.register_capability('demo.read_store', 'demo.storage.write', lambda p: {}, 'auto')
    ctx.register_capability('demo.read_store', 'demo.storage.read', lambda p: {}, 'auto')
    with pytest.raises(ValueError, match='already registered'):
        ctx.register_capability('demo.read_store', 'demo.storage.read', lambda p: {}, 'auto')
    caps = ctx.capabilities()
    assert caps[0]['policy'] == 'auto' and caps[0]['permission'] == 'demo.storage.read'


def test_confirmation_token_single_use_ttl_15min_params_hash():
    assert confirmations.TTL_SECONDS == 900  # 15 минут
    t = [1000.0]
    cm = confirmations.ConfirmationManager(path=None, ttl=confirmations.TTL_SECONDS, now=lambda: t[0])
    item = cm.create('demo', 'demo.write_store', {'item': 'x'}, 'demo.storage.write', 'confirm')
    assert item['expires_in'] == 900

    with pytest.raises(confirmations.ConfirmationError, match='params'):
        cm.consume(item['id'], 'demo', 'demo.write_store', 'demo.storage.write', 'confirm', {'item': 'y'})
    with pytest.raises(confirmations.ConfirmationError, match='context'):
        cm.consume(item['id'], 'demo', 'demo.other', 'demo.storage.write', 'confirm', {'item': 'x'})

    cm.consume(item['id'], 'demo', 'demo.write_store', 'demo.storage.write', 'confirm', {'item': 'x'})
    with pytest.raises(confirmations.ConfirmationError, match='already used'):
        cm.consume(item['id'], 'demo', 'demo.write_store', 'demo.storage.write', 'confirm', {'item': 'x'})

    item2 = cm.create('demo', 'demo.write_store', {'item': 'z'}, 'demo.storage.write', 'confirm')
    t[0] += 901
    with pytest.raises(confirmations.ConfirmationError, match='expired'):
        cm.consume(item2['id'], 'demo', 'demo.write_store', 'demo.storage.write', 'confirm', {'item': 'z'})


def test_manager_gateway_surface_and_docs_ui():
    for attr in ('exec', 'confirm', 'pending_confirmations', 'permissions_status'):
        assert hasattr(PluginManager, attr), 'PluginManager.%s' % attr
    for rel in ('docs/PLUGIN_SYSTEM.md', 'docs/PLUGIN_API_CONTRACT.md'):
        text = io.open(os.path.join(BASE, rel), encoding='utf-8', newline='').read()
        assert len(text) > 1000, rel
    assert 'Capability Gateway' in io.open(os.path.join(BASE, 'docs', 'PLUGIN_API_CONTRACT.md'),
                                           encoding='utf-8', newline='').read()
    assert os.path.isfile(os.path.join(BASE, 'src', 'components', 'tabs', 'PluginsTab.tsx'))
