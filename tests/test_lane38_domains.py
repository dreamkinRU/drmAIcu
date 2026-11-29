"""lane38: R-119 memory, R-122 vibe presets, R-123 obs alerts."""
import json
import os

from core import memory as mem
from core import alerts
from core.vibe import presets as vpresets
from core import obs


def test_memory_remember_search_forget(tmp_path, monkeypatch):
    monkeypatch.setattr(mem, '_base', lambda: str(tmp_path))
    r = mem.remember('Любит dark theme и RU-язык', tags=['ui', 'pref'])
    assert r['ok'] and r['id']
    mem.remember('Проект на FastAPI + Vite', tags=['stack'])
    lst = mem.list_memory()
    assert len(lst) == 2
    res = mem.search_memory('dark theme')
    assert res['ok'] and res['results'] and 'dark' in res['results'][0]['text'].lower()
    res2 = mem.search_memory('fastapi vite')
    assert res2['results'] and 'FastAPI' in res2['results'][0]['text']
    assert mem.search_memory('')['results'] == []
    f = mem.forget(r['id'])
    assert f['ok'] and len(mem.list_memory()) == 1
    assert mem.forget('nope')['ok'] is False


def test_alerts_rules_and_check(tmp_path, monkeypatch):
    monkeypatch.setattr(alerts, '_base', lambda: str(tmp_path))
    alerts._cache['mtime'] = None
    assert alerts.load_rules()['rules'] == []
    r = alerts.save_rules([{'name': 'много ошибок', 'metric': 'errors.total', 'op': 'gt', 'threshold': 0, 'severity': 'critical'}])
    assert r['success']
    alerts._cache['mtime'] = None
    assert len(alerts.load_rules()['rules']) == 1
    # без метрики — нет алерта
    assert alerts.check_alerts()['active'] == []
    obs.reset()
    obs.inc('errors.total', 5)
    a = alerts.check_alerts()
    assert a['ok'] and len(a['active']) == 1 and a['active'][0]['severity'] == 'critical'
    # битый файл — fail-closed на []
    open(alerts.alerts_path(), 'w', encoding='utf-8').write('{"schema": 99}')
    alerts._cache['mtime'] = None
    assert alerts.load_rules()['rules'] == []
    obs.reset()


def test_vibe_presets_defaults_and_save(tmp_path, monkeypatch):
    monkeypatch.setattr(vpresets, '_base', lambda: str(tmp_path))
    vpresets._cache['mtime'] = None
    p = vpresets.load_presets()
    assert 'default' in p['presets'] and p['presets']['default']['mode'] == 'single'
    r = vpresets.save_preset('fast', {'mode': 'pipeline', 'max_iterations': 2, 'apply': False})
    assert r['success'] and r['preset']['mode'] == 'pipeline'
    vpresets._cache['mtime'] = None
    p2 = vpresets.load_presets()
    assert p2['presets']['fast']['max_iterations'] == 2
    # bad
    assert vpresets.save_preset('', {'mode': 'single'})['success'] is False
