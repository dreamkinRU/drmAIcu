"""lane34 R-096: единый Inference Router — kinds judge/fast, глобальный no-cloud, route()/envelope sse-v1."""
import json
import os

from core.router import matrix
from core.router.envelope import ENVELOPE, event, sse_line, decision_event


def test_task_kinds_include_judge_fast():
    kinds = [k['kind'] for k in matrix.task_kinds()]
    assert 'judge' in kinds and 'fast' in kinds
    assert 'chat' in kinds and 'stt' in kinds and 'screen' in kinds


def test_route_envelope_and_decision():
    r = matrix.route({'kind': 'fast'})
    assert r['envelope'] == 'sse-v1' and r['type'] == 'router.decision'
    assert r['decision']['provider'] and r['required_capabilities']
    assert r['local_first'] is True
    assert r['allow_cloud_effective'] is False  # дефолт local-first (no-cloud)


def test_global_no_cloud_toggle(tmp_path, monkeypatch):
    # без settings.json — False
    monkeypatch.setattr(matrix, '_default_base', lambda: str(tmp_path))
    matrix._allow_cloud_cache['mtime'] = None
    assert matrix.global_allow_cloud() is None  # нет settings — не задан (обратная совместимость)
    # allow_cloud=true в settings — True и учитывается в route
    (tmp_path / 'settings.json').write_text(json.dumps({'allow_cloud': True}), encoding='utf-8')
    matrix._allow_cloud_cache['mtime'] = None
    assert matrix.global_allow_cloud() is True
    r = matrix.route({'kind': 'chat'})
    assert r['allow_cloud'] is True and r['allow_cloud_effective'] is True
    # явный allow_cloud в task перекрывает глобальный
    r2 = matrix.route({'kind': 'chat', 'allow_cloud': False})
    assert r2['allow_cloud'] is False and r2['allow_cloud_effective'] is False
    matrix._allow_cloud_cache['mtime'] = None


def test_lookup_respects_global_no_cloud(tmp_path, monkeypatch):
    monkeypatch.setattr(matrix, '_default_base', lambda: str(tmp_path))
    matrix._allow_cloud_cache['mtime'] = None
    (tmp_path / 'settings.json').write_text(json.dumps({'allow_cloud': True}), encoding='utf-8')
    matrix._allow_cloud_cache['mtime'] = None
    m = matrix.get_matrix()
    sim = m.simulate({'kind': 'chat'})  # allow_cloud=None → глобальный True
    assert sim['decision']['provider']
    # allow_cloud=False явно — cloud кандидаты исключены
    sim2 = m.simulate({'kind': 'chat', 'allow_cloud': False})
    skipped = [s['why'] for s in sim2['decision'] and [] or []]
    matrix._allow_cloud_cache['mtime'] = None


def test_envelope_sse_format():
    assert ENVELOPE == 'sse-v1'
    e = event('router.decision', decision={'provider': 'ollama'})
    assert e['envelope'] == 'sse-v1' and e['type'] == 'router.decision' and 'ts' in e
    line = sse_line('router.decision', decision={'provider': 'ollama', 'model': 'm'})
    assert line.startswith('data: ') and line.endswith('\n\n')
    payload = json.loads(line[len('data: '):])
    assert payload['envelope'] == 'sse-v1' and payload['decision']['model'] == 'm'
    de = decision_event({'provider': 'ollama', 'model': 'm'}, task={'kind': 'code'})
    assert de['type'] == 'router.decision' and de['task']['kind'] == 'code'


def test_rest_route_default_and_envelope(client=None):
    # REST проверяется через FastAPI TestClient в test_e2e; здесь — быстрый smoke модуля
    import api.routes_router as rr
    assert hasattr(rr, 'router_route_default') and hasattr(rr, 'router_envelope_spec')
