# -*- coding: utf-8 -*-
"""lane17 LOCAL-CORE (issue #137): R-069 (LOC-02) единый профиль провайдеров + R-070 (LOC-03) ADR-09
local-first + R-071 (LOC-04) VRAM/resources — unit-тесты core/providers_profile.py + интеграция
agent_engine / core/router/matrix + e2e REST /api/providers/{policy,profiles,probe} и /api/models/resources/*.

- PROVIDER_PROTOCOL_META из core.providers_profile проходит core.audit.validate_provider_meta (unification AI-02);
- ADR-09: cloud в engine только при allow_cloud opt-in; _get_candidates local-first; matrix lookup allow_cloud=False;
- probe fake-server (tags + openai /models), SSRF-блок (metadata/link-local/file://);
- R-071: unsupported != 0 (OBS-01), claims с приоритетами screen>voice>agents>router, ResourceGovernor slot;
- e2e: read-only GET 200; mutating POST без Origin -> 403 origin_required, с loopback-Origin -> 200.

Запуск: python -m pytest tests/test_providers_profile.py -q
"""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import core.obs as obs  # noqa: E402
import core.router as R  # noqa: E402
from core import providers_profile as pp  # noqa: E402
from core import model_registry as mr  # noqa: E402
from core.audit import validate_provider_meta  # noqa: E402
import agent_engine as AE  # noqa: E402


@pytest.fixture()
def lane_env(tmp_path, monkeypatch):
    obs.reset()
    R.configure(str(tmp_path))
    mr.configure(str(tmp_path))
    pp.reset_claims()
    yield tmp_path
    R.reset()
    mr.reset()
    pp.reset_claims()
    obs.reset()


# ---------------------------------------------------------------- fake server (tags + /models)

class _FakeHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == '/api/tags':
            body = json.dumps({'models': [
                {'name': 'qwen2.5-coder:7b', 'size': 5 * 1073741824},
                {'name': 'qwen2-vl-7b', 'size': 6 * 1073741824},
                {'name': 'whisper-large-v3', 'size': 3 * 1073741824},
                {'name': 'nomic-embed-text', 'size': 1073741824},
            ]}).encode()
        elif self.path == '/models':
            body = json.dumps({'data': [
                {'id': 'qwen2.5-coder:7b'}, {'id': 'llava:13b'}, {'id': 'nomic-embed-text'},
            ]}).encode()
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def fake_server():
    srv = ThreadingHTTPServer(('127.0.0.1', 0), _FakeHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield 'http://127.0.0.1:%d' % srv.server_address[1]
    srv.shutdown()
    srv.server_close()


# ---------------------------------------------------------------- R-069 meta / unification

def test_protocol_meta_all_passes_audit_and_matches_router_sets():
    meta = pp.protocol_meta_all()
    assert set(meta) == set(pp.LOCAL_PROVIDER_IDS) | set(pp.CLOUD_PROVIDER_IDS)
    for pid, m in meta.items():
        assert validate_provider_meta(pid, m) == [], (pid, validate_provider_meta(pid, m))
    assert set(pp.LOCAL_PROVIDER_IDS) == R.matrix.LOCAL_PROVIDERS
    assert set(pp.CLOUD_PROVIDER_IDS) == R.matrix.CLOUD_PROVIDERS
    assert AE.PROVIDER_PROTOCOL_META == meta, 'agent_engine.PROVIDER_PROTOCOL_META — из providers_profile (AI-02)'


def test_local_profiles_have_limits_health_capabilities():
    for pid in pp.LOCAL_PROVIDER_IDS:
        p = pp.profile_of(pid)
        assert p['kind'] == 'local' and p['health_path'].startswith('/')
        assert p['timeout_sec'] == 120.0 and p['capabilities']
    ollama = pp.profile_of('ollama')
    assert ollama['limits_bounds']['num_ctx'] == [512, 131072]
    cl = pp.context_limits('ollama', 'qwen2.5-coder:7b', {'default_num_ctx': 999999, 'model_settings': {}})
    assert cl['limits']['num_ctx'] == 131072, 'clamp num_ctx'
    assert cl['context_tokens'] == 131072


def test_guess_capabilities_purposes_quant():
    assert 'code' in pp.guess_capabilities('qwen2.5-coder:7b')
    assert 'vision' in pp.guess_capabilities('qwen2-vl-7b')
    assert 'stt' in pp.guess_capabilities('whisper-large-v3')
    assert 'tts' in pp.guess_capabilities('piper-ru')
    assert set(pp.guess_purposes('qwen2-vl-7b')) <= set(pp.MODEL_PURPOSES)
    assert 'vision' in pp.guess_purposes('qwen2-vl-7b')
    assert pp.guess_quant('qwen2.5-coder:7b-q4_K_M') == 'Q4_K_M'
    assert pp.guess_quant('llama3-fp16') == 'FP16'
    assert pp.guess_quant('mistral') is None


# ---------------------------------------------------------------- R-070 ADR-09 policy

def test_policy_default_local_first_cloud_opt_in_off(lane_env):
    pol = pp.policy({})
    assert pol['local_first'] is True and pol['allow_cloud'] is False and pol['cloud'] == 'opt-in'
    assert pol['status'] == 'ACCEPTED' and pol['adr'] == 'ADR-09'
    assert pp.policy({'allow_cloud': True})['allow_cloud'] is True


def test_engine_candidates_local_first_and_cloud_gated_by_opt_in(lane_env):
    e = AE.AgentEngine({}, log_callback=lambda *a, **k: None)
    provs = [c['provider'] for c in e._get_candidates()]
    assert provs[0] == 'ollama'
    assert set(provs) == {'ollama', 'lmstudio', 'bionic', 'strata'}, provs
    assert e.local_policy()['allow_cloud'] is False

    e2 = AE.AgentEngine({'groq_api_key': 'sk-test'}, log_callback=lambda *a, **k: None)
    assert 'groq' not in [c['provider'] for c in e2._get_candidates()], 'ADR-09: без opt-in cloud вне цепочки'
    assert e2.providers['groq'] is False
    # api_key_configured отражает наличие ключа (не эмит secrets), enabled — opt-in
    protos = {p['id']: p for p in e2.provider_protocols()}
    assert protos['groq']['api_key_configured'] is True and protos['groq']['enabled'] is False
    assert 'sk-test' not in str(protos)

    e3 = AE.AgentEngine({'groq_api_key': 'sk-test', 'allow_cloud': True}, log_callback=lambda *a, **k: None)
    provs3 = [c['provider'] for c in e3._get_candidates()]
    assert provs3[:5] == ['ollama', 'ollama', 'lmstudio', 'bionic', 'strata'] and 'groq' in provs3, 'local-first порядок, cloud после'
    assert e3.providers['groq'] is True


def test_matrix_lookup_allow_cloud_false_blocks_cloud(lane_env):
    m = R.get_matrix()
    d = m.lookup({'kind': 'chat', 'requires_vision': True, 'allow_cloud': False})
    assert d['model'] == '' and d['candidates'] == 0, d
    assert 'opt-in(ADR-09)' in d['reason'], d['reason']
    d2 = m.lookup({'kind': 'chat', 'requires_vision': True})
    assert d2['provider'] == 'gemini', 'без allow_cloud=false — прежнее поведение (fallback ADR-12)'
    d3 = m.lookup({'kind': 'code'})
    assert 'local-first (ADR-09)' in d3['reason'], d3['reason']
    stats = m.stats()
    assert stats['policy']['local_first'] is True


# ---------------------------------------------------------------- probe / health (fake-server)

def test_probe_tags_and_openai_styles(fake_server):
    res = pp.probe(fake_server, timeout=2.0, style='tags')
    assert res['ok'] and len(res['models']) == 4
    qwen = next(m for m in res['models'] if m['model'] == 'qwen2.5-coder:7b')
    assert qwen['size_gb'] == 5.0
    res2 = pp.probe(fake_server, timeout=2.0, style='openai')
    assert res2['ok'] and {m['model'] for m in res2['models']} == {'qwen2.5-coder:7b', 'llava:13b', 'nomic-embed-text'}


def test_probe_ssrf_blocked():
    assert not pp.probe('http://169.254.169.254/latest', timeout=0.5)['ok']
    assert not pp.probe('file:///etc/passwd', timeout=0.5)['ok']
    assert not pp.probe('', timeout=0.5)['ok']


def _serve_once(handler_cls):
    srv = ThreadingHTTPServer(('127.0.0.1', 0), handler_cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, 'http://127.0.0.1:%d' % srv.server_address[1]


def test_probe_ignores_system_proxy_env(monkeypatch):
    monkeypatch.setenv('HTTP_PROXY', 'http://127.0.0.1:9')
    monkeypatch.setenv('HTTPS_PROXY', 'http://127.0.0.1:9')
    monkeypatch.setenv('http_proxy', 'http://127.0.0.1:9')
    monkeypatch.setenv('https_proxy', 'http://127.0.0.1:9')
    srv, base = _serve_once(_FakeHandler)
    try:
        res = pp.probe(base, timeout=2.0, style='tags')
        assert res['ok'] and len(res['models']) == 4, res
    finally:
        srv.shutdown()
        srv.server_close()


def test_probe_large_tags_payload_not_truncated():
    import gzip as _gzip

    class _Big(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            models = [{'name': 'model-%d:70b' % i, 'size': 40 * 1073741824,
                       'digest': 'sha256:' + 'ab' * 32} for i in range(9000)]
            body = json.dumps({'models': models}).encode()
            assert len(body) > 1024 * 1024
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv, base = _serve_once(_Big)
    try:
        res = pp.probe(base, timeout=5.0, style='tags')
        assert res['ok'] and len(res['models']) == 9000, (res['ok'], len(res['models']), res['error'][:80])
    finally:
        srv.shutdown()
        srv.server_close()

    class _Gzip(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            raw = json.dumps({'models': [{'name': 'qwen:7b', 'size': 1}]}).encode()
            body = _gzip.compress(raw)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Encoding', 'gzip')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv, base = _serve_once(_Gzip)
    try:
        res = pp.probe(base, timeout=2.0, style='tags')
        assert res['ok'] and [m['model'] for m in res['models']] == ['qwen:7b'], res
    finally:
        srv.shutdown()
        srv.server_close()


def test_probe_http_error_and_empty_models():
    class _Err(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            body = b'nope'
            self.send_response(500)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv, base = _serve_once(_Err)
    try:
        res = pp.probe(base, timeout=2.0, style='tags')
        assert not res['ok'] and 'HTTP 500' in res['error'], res
    finally:
        srv.shutdown()
        srv.server_close()

    class _Empty(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            body = b'{"models": []}'
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv, base = _serve_once(_Empty)
    try:
        res = pp.probe(base, timeout=2.0, style='tags')
        assert res['ok'] and res['models'] == [], res
    finally:
        srv.shutdown()
        srv.server_close()


def test_health_snapshot_fake_ollama(lane_env, fake_server):
    cfg = {'ollama_url': fake_server, 'lmstudio_url': 'http://127.0.0.1:1', 'bionic_url': 'http://127.0.0.1:1', 'strata_url': 'http://127.0.0.1:1'}
    rows = {r['id']: r for r in pp.health_snapshot(cfg, timeout=1.5)}
    assert rows['ollama']['status'] == 'ok' and rows['ollama']['models_count'] == 4
    assert rows['lmstudio']['status'] == 'offline'
    assert rows['groq']['status'] == 'cloud_off', 'cloud не пингуется и без opt-in — cloud_off'
    assert rows['groq']['online'] is None
    snap = pp.profile_snapshot(cfg, timeout=1.0)
    assert snap['policy']['adr'] == 'ADR-09'
    assert set(snap['context_limits']) == set(pp.LOCAL_PROVIDER_IDS)
    assert 'providers' in snap and 'resources' in snap and 'ttft' in snap


def test_ttft_stats_aggregates_runs(lane_env):
    obs.reset()
    obs.record_run({'mode': 'stream', 'provider': 'ollama', 'model': 'm1', 'elapsed_sec': 2.0, 'ttft_sec': 0.4, 'tokens': 100, 'tps': 50.0})
    obs.record_run({'mode': 'stream', 'provider': 'ollama', 'model': 'm1', 'elapsed_sec': 4.0, 'ttft_sec': 0.8, 'tokens': 200, 'tps': 60.0})
    st = pp.ttft_stats()
    row = next(r for r in st['per_model'] if r['provider'] == 'ollama' and r['model'] == 'm1')
    assert row['runs'] == 2 and row['avg_ttft_sec'] == 0.6 and row['last_ttft_sec'] == 0.8
    prov = next(r for r in st['per_provider'] if r['provider'] == 'ollama')
    assert prov['runs'] == 2 and prov['avg_tps'] == 55.0


# ---------------------------------------------------------------- R-071 resources / claims

def test_resource_view_unsupported_is_not_zero(lane_env, monkeypatch):
    monkeypatch.setattr(obs, 'sample_resources', lambda: {'ram': {'supported': True}, 'vram': {'supported': False, 'used_gb': None, 'total_gb': None, 'gpus': 0}})
    view = pp.resource_view()
    assert view['vram']['supported'] is False
    assert view['vram']['used_gb'] is None and view['vram']['total_gb'] is None and view['vram']['free_gb'] is None, 'unsupported != 0'
    res = pp.register_claim('agents', 5.0, model='m1')
    assert res['ok'] and res['vram_unknown'] is True, 'fail-open при недоступном VRAM'
    assert pp.release_claim(res['claim_id'])['ok'] is True


def test_claims_priority_and_vram_block(lane_env, monkeypatch):
    def fake_res():
        return {'ram': {}, 'vram': {'supported': True, 'used_gb': 2.0, 'total_gb': 8.0, 'gpus': 1}}
    monkeypatch.setattr(obs, 'sample_resources', fake_res)
    pp.reset_claims()
    screen = pp.register_claim('screen', 5.0, model='qwen2-vl-7b')
    assert screen['ok'] and screen['free_gb'] == 6.0
    voice = pp.register_claim('voice', 1.0, model='whisper')
    assert voice['ok'], 'voice проходит: free_after = 6.0 - 5.0(screen, выше приоритета) = 1.0'
    agents = pp.register_claim('agents', 2.0, model='qwen-14b')
    assert not agents['ok'] and agents['reason'] == 'vram', agents
    assert any(h['consumer'] in ('screen', 'voice') for h in agents['held_by']), 'held_by — держатели VRAM выше приоритета'
    assert pp.release_claim(screen['claim_id'])['ok']
    agents2 = pp.register_claim('agents', 2.0, model='qwen-14b')
    assert agents2['ok'], 'после release screen хватает VRAM'


def test_admit_local_model_uses_resource_governor(lane_env, monkeypatch):
    monkeypatch.setattr(obs, 'sample_resources', lambda: {'ram': {}, 'vram': {'supported': True, 'used_gb': 0.0, 'total_gb': 24.0, 'gpus': 1}})
    pp.reset_claims()
    res = pp.admit_local_model('agents', 4.0, model='qwen2.5-coder:7b')
    assert res['ok'] and res['slot'] is True and res['claim_id'], res
    view = pp.resource_view()
    assert view['governor'] is not None and view['governor']['max_concurrent_calls'] == 16
    assert view['vram_occupied_claims_gb'] == 4.0
    assert pp.release_claim(res['claim_id'])['ok']
    assert pp.register_claim('bogus', 1.0)['ok'] is False, 'неизвестный consumer отклонён'


def test_engine_record_run_touches_registry(lane_env):
    e = AE.AgentEngine({}, log_callback=lambda *a, **k: None)
    e._record_run('stream', 'ollama', 'qwen2.5-coder:7b', 2.0, 0.5, 123, 60.0)
    entry = mr.get_registry().get('ollama', 'qwen2.5-coder:7b')
    assert entry and entry['usage_count'] == 1 and entry['total_tokens'] == 123 and entry['last_used_at']
    assert entry['source'] == 'engine'


# ---------------------------------------------------------------- e2e REST

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def _build_app(engine):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api import ALL_ROUTERS
    from api.shared import local_origin_guard
    from core.plugins.routes import plugin_router
    import api.routes_providers as rprov

    rprov.get_engine = lambda: engine  # noqa: hermetic engine
    app = FastAPI(title='drmAIcu lane17 e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return TestClient(_LoopbackClient(app), base_url='http://localhost:8080')


def test_api_policy_profiles_resources_registry_e2e(lane_env, fake_server, monkeypatch):
    import api.shared as shared
    cfg_path = os.path.join(str(lane_env), 'settings.json')
    with open(cfg_path, 'w', encoding='utf-8') as f:
        json.dump({'ollama_url': fake_server, 'allow_cloud': False}, f)
    monkeypatch.setattr(shared, 'CONFIG', cfg_path)
    import api.routes_providers as rprov
    monkeypatch.setattr(rprov, 'CONFIG', cfg_path)
    monkeypatch.setattr(rprov, 'load_cfg', lambda: json.load(open(cfg_path, encoding='utf-8')))
    engine = AE.AgentEngine({'ollama_url': fake_server}, log_callback=lambda *a, **k: None)
    c = _build_app(engine)

    r = c.get('/api/providers/policy')
    assert r.status_code == 200 and r.json()['policy']['allow_cloud'] is False

    r = c.get('/api/providers/profiles?probe=false')
    assert r.status_code == 200
    j = r.json()
    assert j['success'] and j['policy']['adr'] == 'ADR-09'
    rows = {p['id']: p for p in j['providers']}
    assert rows['ollama']['kind'] == 'local' and rows['groq']['kind'] == 'cloud'

    # mutating без Origin -> 403 origin_required
    r = c.post('/api/models/registry/upsert', json={'provider': 'ollama', 'model': 'm1'})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'
    r = c.post('/api/models/resources/claim', json={'consumer': 'agents', 'vram_gb': 1.0})
    assert r.status_code == 403

    # с loopback-Origin -> 200
    r = c.post('/api/models/registry/upsert', json={'provider': 'ollama', 'model': 'qwen2.5-coder:7b', 'purposes': ['chat', 'code', 'bogus'], 'quant': 'q4_k_m'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success']
    entry = r.json()['entry']
    assert entry['purposes'] == ['chat', 'code'], 'неизвестные purposes отбрасываются'
    assert entry['quant'] == 'q4_k_m'

    r = c.get('/api/models/registry')
    assert r.status_code == 200 and r.json()['success']
    assert any(e['model'] == 'qwen2.5-coder:7b' for e in r.json()['registry'])

    r = c.post('/api/providers/probe', json={'url': fake_server, 'timeout': 2.0}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success']
    assert any(res['ok'] for res in r.json()['results'])
    assert r.json()['registry_count'] >= 2, 'probe синхронизировал реестр (без embed)'

    # SSRF: metadata-URL отклонён и в probe, и в GET-/models
    r = c.post('/api/providers/probe', json={'url': 'http://169.254.169.254/latest'}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['success'] is False
    r = c.get('/api/bionic/models?url=http://169.254.169.254/x')
    assert r.status_code == 200 and r.json()['success'] is False and 'отклон' in r.json()['error']
    r = c.get('/api/ollama/models')  # из конфига fake_server — ок
    assert r.status_code == 200

    # resources: claim/release
    r = c.post('/api/models/resources/claim', json={'consumer': 'screen', 'vram_gb': 2.0, 'model': 'vl'}, headers=GOOD_ORIGIN)
    assert r.status_code in (200, 409)
    j = r.json()
    if j['success']:
        cid = j['claim_id']
        r2 = c.get('/api/models/resources')
        assert r2.status_code == 200 and any(cl['id'] == cid for cl in r2.json()['resources']['claims'])
        r3 = c.post('/api/models/resources/release', json={'claim_id': cid}, headers=GOOD_ORIGIN)
        assert r3.status_code == 200 and r3.json()['success']
    r = c.post('/api/models/resources/claim', json={'consumer': 'nope', 'vram_gb': 1}, headers=GOOD_ORIGIN)
    assert r.status_code == 409
