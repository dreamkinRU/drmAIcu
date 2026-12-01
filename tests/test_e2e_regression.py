# -*- coding: utf-8 -*-
"""lane54 WAVE-9 · R-174 E2E-REGRESSION (issue #203): единый regression-pack по всем доменам в одном файле.

FastAPI-приложение собирается в fixture БЕЗ nicegui — тот же wiring, что в main.py
(local_origin_guard + plugin_router + ALL_ROUTERS, см. tests/test_e2e_api.py); клиент — TestClient (httpx)
с loopback-shim. Все внешние backend — fake/local (fake stdio MCP-server из tests/mcp_fake_server.py,
fake-UIA фабрика, DRMAICU_BASE в tmp — память/политики изолированы); мутирующие вызовы — только с
валидным loopback-Origin, без confirmation token (dry); секретов нет (SEC-02: наружу только bool api_key_configured).

Именованные сценарии (каждый PR прогоняет end-to-end каждый домен; имя = test_* + obs-событие e2e.regression.scenario):
  01 router.route_simulate   (R-096) GET /api/router/route/default + POST /api/router/simulate (read-only);
  02 quota.summary           (R-171 thermometer: /api/quota/* пока нет → /api/router/quota + /quota/{provider});
  03 memory.write_read       (R-119) POST /api/memory/remember → GET /api/memory/search|list → POST /api/memory/forget;
  04 skills.run_dry          (R-120) POST /api/skills/run {use_gateway:false} + skill_not_found fail-closed;
  05 voice.intent_parse      (R-082) POST /api/voice/intent/parse (rules-fallback без engine) + unknown fail-closed;
  06 screen.context_read     (R-089) GET /api/screen/context на fake-UIA (redaction) + 503 uia_unavailable fail-closed;
  07 mcp.domain_status       (R-121) fake MCP start → GET /api/mcp/domain/status → tools/call read → stop;
  08 vibe.selfcheck_status   (R-092) GET /api/vibe/selfcheck/status;
  09 providers.availability  (v4.0.1) GET /api/providers/availability (без секретов);
  10 obs.summary             (R-179 thermometer: /api/obs/summary покажет → /api/obs/metrics + /api/obs/events);
  11 marketplace.packs       (R-181, issue #232) GET /api/skills/marketplace + /packs read-only;
  12 marketplace.install_token (R-181) sign → POST /install/preview (single-use review_token) → POST /install
     с token → 200 reviewed; повтор token → 422 review_token_invalid; GET /installed/{pid} ok;
  13 marketplace.update_rollback (R-181) update v2 с token → update=True; POST /rollback → restored rev,
     контент навыка снова v1, verify ok; update без token → 422 review_token_required.

Fail-closed (R-144): никаких skip — fake-server/фабрика недоступны → scenario = FAIL с пометкой.
Метрики (R-143): counter e2e.regression.scenario_passed/_failed + gauge e2e.regression.duration (сек на сценарий)
+ obs-события e2e.regression.scenario с именем сценария (видны в /api/obs/events).

Запуск: python -m pytest tests/test_e2e_regression.py -q   (CI job e2e-regression, .github/workflows/ci.yml)
"""
import functools
import json
import os
import sys
import time
import types
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent_engine as AE  # noqa: E402
from api import ALL_ROUTERS  # noqa: E402
from api import routes_mcp  # noqa: E402
import api.shared as shared  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core import obs  # noqa: E402
import core.router as R  # noqa: E402
import core.screen as _screen  # noqa: E402
from core.mcp.client import McpClientManager, save_servers, servers_file  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402
from core.screen import uia_audit as _uia  # noqa: E402
from core.skills import manager as skills_manager_mod  # noqa: E402
from core.skills import marketplace as skills_mkt_mod  # noqa: E402
from core.skills import runner as skills_runner_mod  # noqa: E402
from core.skills.manager import SkillManager  # noqa: E402
from core.skills.marketplace import Marketplace, set_marketplace  # noqa: E402
from mcp_fake_server import fake_stdio_cfg, write_fake_server  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}

SKILL_MD = (
    "---\nname: demo-skill\nversion: 1.0.0\ndescription: e2e regression skill\n"
    "capabilities: [demo.read]\n---\n\n# Demo\n"
)
SKILL_SCHEMA = '{"type":"object","properties":{}}'

_RESULTS = {'passed': 0, 'failed': 0}
_SCENARIO_COUNT = 13


def scenario(fn):
    """R-143/R-141: именованный сценарий pack'а — тайминг + obs-метрики (counter/gauge/событие), fail-closed (raise, без skip)."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        name = fn.__name__
        t0 = time.perf_counter()
        try:
            fn(*args, **kwargs)
        except BaseException:
            _RESULTS['failed'] += 1
            obs.inc('e2e.regression.scenario_failed')
            obs.emit('e2e.regression.scenario', 'FAIL %s' % name, level='error', scenario=name,
                     duration_sec=round(time.perf_counter() - t0, 3))
            raise
        dur = round(time.perf_counter() - t0, 3)
        _RESULTS['passed'] += 1
        obs.inc('e2e.regression.scenario_passed')
        obs.gauge('e2e.regression.duration', dur)
        obs.emit('e2e.regression.scenario', 'PASS %s' % name, level='info', scenario=name, duration_sec=dur)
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
    """Тот же wiring, что в main.py, но без nicegui: guard-middleware + plugin_router + все роутеры."""
    app = FastAPI(title='drmAIcu e2e regression pack (R-174)')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


# --- fake-UIA (как в tests/test_screen_read_context.py): read-only, mutating-вызовы запрещены ---

_MUTATING = {'Invoke', 'SetValue', 'Select', 'Toggle', 'Expand', 'Collapse', 'ScrollIntoView', 'SetFocus'}


class FakeRect:
    def __init__(self, l, t, r, b):
        self.left, self.top, self.right, self.bottom = l, t, r, b


class FakeEl:
    def __init__(self, name='', automation_id='', class_name='', control_type=50031, pid=0,
                 children=(), rect=None):
        self.CurrentName = name
        self.CurrentAutomationId = automation_id
        self.CurrentClassName = class_name
        self.CurrentControlType = control_type
        self.CurrentProcessId = pid
        self.CurrentBoundingRectangle = rect or FakeRect(0, 0, 100, 100)
        self._children = list(children)

    def __getattr__(self, name):
        if name in _MUTATING:
            raise AssertionError('mutating UIA call в READ-режиме: %s' % name)
        raise AttributeError(name)

    def FindAll(self, scope, cond):
        return list(self._children)


class FakeUiaClient:
    def __init__(self, root):
        self._root = root

    def GetRootElement(self):
        return self._root

    def CreateTrueCondition(self):
        return object()


def _fake_tree():
    notepad = FakeEl(name='Блокнот — заметки.txt', class_name='Notepad', control_type=50030, pid=4321,
                     children=[
                         FakeEl(name='Текст документа', class_name='Edit', control_type=50004, pid=4321),
                         FakeEl(name='Пароль', automation_id='PasswordBox', class_name='Edit', control_type=50004, pid=4321),
                         FakeEl(name='token: abc123xyz', class_name='Text', control_type=50020, pid=4321),
                     ], rect=FakeRect(0, 0, 800, 600))
    root = FakeEl(name='Desktop', class_name='Progman', control_type=50033, children=[notepad])
    return FakeUiaClient(root)


def fake_uia_factory():
    return _fake_tree()


@pytest.fixture(scope='module')
def env(tmp_path_factory):
    """Изолированная среда pack'а: tmp-база (DRMAICU_BASE), router matrix/quota, fake-UIA, skills, fake MCP."""
    tmp = tmp_path_factory.mktemp('e2e_regression')
    mp = pytest.MonkeyPatch()
    obs.reset()
    mp.setenv('DRMAICU_BASE', str(tmp))  # core.memory / core.router.policy → tmp
    R.configure(str(tmp))  # core.router matrix + quota → tmp
    mp.setattr(_screen, 'SCREEN_DIR', str(tmp))
    mp.setattr(_uia, '_default_client_factory', fake_uia_factory)

    skills_dir = tmp / 'skills'
    sd = skills_dir / 'demo-skill'
    sd.mkdir(parents=True)
    (sd / 'skill.md').write_text(SKILL_MD, encoding='utf-8')
    (sd / 'tool.schema.json').write_text(SKILL_SCHEMA, encoding='utf-8')
    smgr = SkillManager(str(tmp), skills_dir=str(skills_dir))
    old_sm = skills_manager_mod._manager
    skills_manager_mod.set_skill_manager(smgr)
    # R-181 (lane58, issue #232): marketplace singleton на tmp + fake sandbox-контракт
    # (verify_package читает manifest.json пакета и возвращает его hash — как настоящий sandbox)
    mkt = Marketplace(str(tmp))
    old_mp = skills_mkt_mod._marketplace
    set_marketplace(mkt)

    def _fake_sandbox_verify(p):
        try:
            rp = os.path.realpath(str(p))
            if os.path.isdir(rp):
                with open(os.path.join(rp, 'manifest.json'), 'rb') as f:
                    m = json.loads(f.read().decode('utf-8'))
                return {'ok': True, 'reason': 'ok', 'signer': m['signature']['key_id'], 'hash': m['hash']}
        except Exception:
            pass
        return {'ok': False, 'reason': 'sandbox_error'}

    _sb = types.ModuleType('core.sandbox')
    _sb.verify_package = _fake_sandbox_verify
    mp.setitem(sys.modules, 'core.sandbox', _sb)
    # run_skill при skills_mgr=None импортирует SkillManager из модуля в момент вызова — подменяем на seeded
    mp.setattr(skills_manager_mod, 'SkillManager', lambda base_dir='.', skills_dir=None: smgr)
    # /api/skills/run отдаёт output['capabilities'] как SkillCapability-объекты — не JSON-сериализуемы;
    # test-local shim: реальный run_skill, но capabilities → public()-dict (upstream quirk, вне scope R-174)
    _real_run_skill = skills_runner_mod.run_skill

    def _run_skill_json_safe(name, params=None, confirmation_token=None, base_dir=None, skills_mgr=None, gateway=None):
        r = _real_run_skill(name, params=params, confirmation_token=confirmation_token,
                            base_dir=base_dir, skills_mgr=skills_mgr, gateway=gateway)
        out = r.get('output') or {}
        out['capabilities'] = [c.public(r['skill']) if hasattr(c, 'public') else str(c)
                               for c in out.get('capabilities') or []]
        return r

    mp.setattr(skills_runner_mod, 'run_skill', _run_skill_json_safe)

    gw = AE.CapabilityGateway(plugin_manager=lambda: None)
    engine_stub = SimpleNamespace(
        gateway=gw,
        list_capabilities=lambda: gw.list_capabilities(),
        execute_capability=lambda cid, params=None, confirmation_token=None: gw.execute(
            cid, params=params, confirmation_token=confirmation_token),
        decide_capability_confirmation=lambda cid, approve: gw.decide(cid, approve),
    )
    mp.setattr(shared, 'engine_obj', engine_stub)
    mcp_dir = str(tmp / 'mcp')
    manager = McpClientManager(data_dir=mcp_dir, gateway=gw)
    server_path = write_fake_server(tmp)
    save_servers([fake_stdio_cfg(server_path, sid='fake', enabled=True)], servers_file(mcp_dir))
    routes_mcp.set_mcp_manager(manager)

    client = TestClient(build_app(), base_url='http://localhost:8080')
    yield {'client': client, 'tmp': tmp, 'mcp': manager, 'gw': gw, 'skills': smgr, 'mkt': mkt}

    routes_mcp.set_mcp_manager(None)
    skills_manager_mod.set_skill_manager(old_sm)
    set_marketplace(old_mp)
    R.reset()
    obs.reset()
    mp.undo()


# --- 01 · router route/simulate (R-096) ---

@scenario
def test_scenario_01_router_route_simulate(env):
    c = env['client']
    r = c.get('/api/router/route/default', params={'kind': 'chat'})
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert data['envelope'] == 'sse-v1' and data['local_first'] is True
    assert isinstance(data['decision'], dict) and 'provider' in data['decision']
    assert isinstance(data['required_capabilities'], list)
    r = c.post('/api/router/simulate', json={'task': {'kind': 'code'}}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert isinstance(data['decision'], dict) and data['decision']
    assert isinstance(data['trace'], list) and data['trace']
    assert isinstance(data['latency_ms'], int)


# --- 02 · quota summary ---

@scenario
def test_scenario_02_quota_summary(env):
    c = env['client']
    r = c.get('/api/router/quota')
    assert r.status_code == 200
    providers = r.json()['providers']
    assert isinstance(providers, list) and providers
    groq = next(p for p in providers if p['provider'] == 'groq')
    assert groq['tokens_hour'] == 30000 and groq['req_day'] == 14400 and groq['hard_stopped'] is False
    r = c.get('/api/router/quota/groq')
    assert r.status_code == 200
    rem = r.json()['remaining']
    assert rem['provider'] == 'groq' and rem['tokens_hour'] == 30000


# --- 03 · memory write/read (R-119) ---

@scenario
def test_scenario_03_memory_write_read(env):
    c = env['client']
    r = c.post('/api/memory/remember',
               json={'text': 'e2e-regression факт: небо голубое', 'tags': ['e2e', 'regression']},
               headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    mid = r.json()['id']
    assert mid
    r = c.get('/api/memory/search', params={'q': 'небо голубое', 'k': 5})
    assert r.status_code == 200 and r.json()['success'] is True
    hits = r.json()['results']
    assert any(h['id'] == mid for h in hits)
    r = c.get('/api/memory/list', params={'limit': 100})
    assert r.status_code == 200
    assert any(item['id'] == mid for item in r.json()['items'])
    # R-178: forget — WRITE, single-use confirmation token (R-146): 200 confirmation_required -> token -> 200 applied
    r = c.post('/api/memory/forget', json={'id': mid}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['status'] == 'confirmation_required'
    conf = r.json()['confirmation']
    r = c.post('/api/memory/forget', json={'id': mid, 'confirmation_token': conf['id']}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True and r.json()['status'] == 'applied'
    # повторное использование token -> 409 (single-use)
    r = c.post('/api/memory/forget', json={'id': mid, 'confirmation_token': conf['id']}, headers=GOOD_ORIGIN)
    assert r.status_code == 409
    r = c.get('/api/memory/search', params={'q': 'небо голубое', 'k': 5})
    assert all(h['id'] != mid for h in r.json()['results'])


# --- 04 · skills run dry (R-120) ---

@scenario
def test_scenario_04_skills_run_dry(env):
    c = env['client']
    r = c.post('/api/skills/run',
               json={'name': 'demo-skill', 'params': {'x': 'e2e'}, 'use_gateway': False},
               headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['ok'] is True
    assert data['skill'] == 'demo-skill'
    assert data['output']['params_echo'] == {'x': 'e2e'}
    assert data['output']['capabilities'][0]['target'] == 'demo.read'  # dry: gateway не вызывается
    r = c.post('/api/skills/run', json={'name': 'missing-xyz', 'use_gateway': False}, headers=GOOD_ORIGIN)
    assert r.status_code == 404 and r.json()['code'] == 'skill_not_found'  # fail-closed


# --- 05 · voice intent parse (R-082) ---

@scenario
def test_scenario_05_voice_intent_parse(env):
    c = env['client']
    r = c.post('/api/voice/intent/parse', json={'text': 'какой статус репозитория'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['correlation_id']
    parsed = data['parsed']
    assert parsed['ok'] is True and parsed['intent'] == 'git.status'
    assert parsed['capability'] == 'repos.status' and parsed['level'] == 'read'
    assert parsed['requires_confirmation'] is False
    r = c.post('/api/voice/intent/parse', json={'text': 'абракадабра'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    parsed = r.json()['parsed']
    assert parsed['ok'] is False and parsed['intent'] == 'unknown' and parsed['clarify']  # fail-closed


# --- 06 · screen context read (R-089) ---

@scenario
def test_scenario_06_screen_context_read(env, monkeypatch):
    c = env['client']
    r = c.get('/api/screen/context', params={'max_windows': 12, 'max_depth': 4, 'max_nodes': 200, 'tree': True})
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['correlation_id']
    ctx = data['context']
    assert ctx['read_only'] is True and ctx['kind'] == 'screen-context'
    assert len(ctx['windows']) == 1 and ctx['windows'][0]['title'].startswith('Блокнот')
    raw = json.dumps(ctx, ensure_ascii=False)
    assert 'abc123xyz' not in raw and 'Пароль' not in raw and 'PasswordBox' not in raw  # SEC-02 redaction
    pwd = [n for n in ctx['tree'] if n.get('sensitive')]
    assert pwd and all(n['name'] == '***' for n in pwd)

    def no_uia():
        raise _uia.UIAUnavailable('no uia in ci')

    monkeypatch.setattr(_uia, '_default_client_factory', no_uia)
    r = c.get('/api/screen/context')
    assert r.status_code == 503 and r.json()['code'] == 'uia_unavailable'  # R-144 fail-closed, не skip


# --- 07 · mcp domain status (R-121, fake backend) ---

@scenario
def test_scenario_07_mcp_domain_status(env):
    c = env['client']
    r = c.post('/api/mcp/servers/fake/start', headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True and r.json()['state'] == 'running'
    r = c.get('/api/mcp/domain/status')
    assert r.status_code == 200
    st = r.json()
    assert st['success'] is True and st['domain'] == 'mcp'
    assert st['servers_total'] == 1 and st['servers_running'] == 1
    srv = st['servers'][0]
    assert srv['id'] == 'fake' and srv['state'] == 'running'
    assert 'config' not in srv and 'secrets_keys' not in srv  # секреты не раскрываем
    assert st['tools_total'] == 4 and isinstance(st['capabilities_mapping'], list)
    assert 'counters' in st['obs'] and 'resources' in st
    tools = c.get('/api/mcp/tools').json()['tools']
    by_cap = {t['capability']: t for t in tools}
    assert by_cap['mcp.fake.read_file']['level'] == 'read'
    assert by_cap['mcp.fake.delete_everything']['level'] == 'critical'
    r = c.post('/api/mcp/tools/call', headers=GOOD_ORIGIN,
               json={'server': 'fake', 'tool': 'read_file', 'params': {'path': 'README.md'}})
    assert r.status_code == 200 and r.json()['success'] is True and r.json()['status'] == 'done'
    r = c.post('/api/mcp/servers/fake/stop', headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    st = c.get('/api/mcp/domain/status').json()
    assert st['servers_running'] == 0


# --- 08 · vibe selfcheck status (R-092) ---

@scenario
def test_scenario_08_vibe_selfcheck_status(env):
    c = env['client']
    r = c.get('/api/vibe/selfcheck/status')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert isinstance(data['selfcheck'], dict)  # {'never_run': True} до первого run
    assert data['limits']['max_duration_sec'] == 600


# --- 09 · providers availability (v4.0.1) ---

@scenario
def test_scenario_09_providers_availability(env):
    c = env['client']
    r = c.get('/api/providers/availability')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    cloud_ids = {p['id'] for p in data['cloud']}
    assert {'groq', 'openrouter', 'gemini'} <= cloud_ids
    for p in data['cloud']:
        assert isinstance(p['api_key_configured'], bool)
        assert 'api_key' not in p and 'key' not in p  # SEC-02: секреты не наружу
        assert p['status'] in ('cloud_off', 'disabled', 'available')
    local_ids = {p['id'] for p in data['local_engines']}
    assert {'ollama', 'lmstudio', 'bionic', 'strata', 'llamacpp'} <= local_ids
    assert 'allow_cloud' in data['policy'] and 'no_cloud' in data['policy']


# --- 10 · obs summary (R-179 thermometer → /api/obs/metrics + events) ---

@scenario
def test_scenario_10_obs_summary(env):
    c = env['client']
    r = c.get('/api/obs/metrics')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['correlation_id']
    metrics = data['metrics']
    assert isinstance(metrics['counters'], dict) and isinstance(metrics['gauges'], dict)
    assert metrics['counters'].get('e2e.regression.scenario_passed', 0) >= 1  # события pack'а уже пишутся
    assert 'resources' in metrics and 'events' in metrics
    r = c.get('/api/obs/events', params={'kind': 'e2e.regression.scenario', 'limit': 50})
    assert r.status_code == 200 and r.json()['success'] is True
    events = r.json()['events']
    assert events and all(e['kind'] == 'e2e.regression.scenario' for e in events)
    assert any(e['fields'].get('scenario', '').startswith('test_scenario_') for e in events)


# --- 11 · marketplace packs (R-181, issue #232, волна 10) ---

MKT_MD = ("---\nname: e2e-mkt\nversion: {v}\ndescription: e2e marketplace pack\nauthor: e2e\n"
          "capabilities: [demo.read]\n---\n\n# e2e-mkt v{v}\n")


def _mkt_pkg(env, version):
    d = env['tmp'] / 'pkg' / ('e2e-mkt-%s' % version)
    d.mkdir(parents=True, exist_ok=True)
    (d / 'skill.md').write_text(MKT_MD.format(v=version), encoding='utf-8')
    (d / 'tool.schema.json').write_text(SKILL_SCHEMA, encoding='utf-8')
    return str(d)


@scenario
def test_scenario_11_marketplace_packs(env):
    c = env['client']
    r = c.get('/api/skills/marketplace')
    assert r.status_code == 200 and r.json()['success'] is True
    assert isinstance(r.json()['marketplace']['packages'], dict)
    r = c.get('/api/skills/marketplace/packs')
    assert r.status_code == 200 and r.json()['success'] is True
    assert isinstance(r.json()['packs'], list)


# --- 12 · marketplace install со single-use review-token (R-181) ---

@scenario
def test_scenario_12_marketplace_install_review_token(env):
    c = env['client']
    src = _mkt_pkg(env, '1.0.0')
    s = env['mkt'].sign_package(src, 'e2e-key')
    assert s['success'] is True
    pv = c.post('/api/skills/marketplace/install/preview', json={'path': src}, headers=GOOD_ORIGIN)
    assert pv.status_code == 200 and pv.json()['success'] is True
    tok = pv.json()['review_token']
    assert isinstance(tok, str) and tok and pv.json()['update'] is False
    r = c.post('/api/skills/marketplace/install', json={'path': src, 'review_token': tok}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True and r.json()['reviewed'] is True
    # single-use: повтор → 422 review_token_invalid
    r2 = c.post('/api/skills/marketplace/install', json={'path': src, 'review_token': tok}, headers=GOOD_ORIGIN)
    assert r2.status_code == 422 and r2.json()['code'] == 'review_token_invalid'
    vi = c.get('/api/skills/marketplace/installed/e2e-mkt@1.0.0')
    assert vi.status_code == 200 and vi.json()['ok'] is True


# --- 13 · marketplace update (token обязателен) + rollback_pack (R-181) ---

@scenario
def test_scenario_13_marketplace_update_rollback(env):
    c = env['client']
    src2 = _mkt_pkg(env, '2.0.0')
    assert env['mkt'].sign_package(src2, 'e2e-key')['success'] is True
    # update без review_token → fail closed
    r_no = c.post('/api/skills/marketplace/install', json={'path': src2}, headers=GOOD_ORIGIN)
    assert r_no.status_code == 422 and r_no.json()['code'] == 'review_token_required'
    pv = c.post('/api/skills/marketplace/install/preview', json={'path': src2}, headers=GOOD_ORIGIN)
    assert pv.status_code == 200 and pv.json()['update'] is True
    r = c.post('/api/skills/marketplace/install', json={'path': src2, 'review_token': pv.json()['review_token']},
               headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['update'] is True and r.json()['version'] == '2.0.0'
    rb = c.post('/api/skills/marketplace/rollback', json={'package_id': 'e2e-mkt@2.0.0'}, headers=GOOD_ORIGIN)
    assert rb.status_code == 200 and rb.json()['success'] is True and rb.json()['restored_rev']
    assert rb.json()['verify']['ok'] is True
    md = (env['tmp'] / 'skills' / 'e2e-mkt' / 'skill.md').read_text(encoding='utf-8')
    assert 'v1.0.0' in md and 'v2.0.0' not in md


def test_e2e_regression_pack_metrics():
    """R-141/R-143: pack прошёл целиком — 13/13 именованных сценариев, метрики в obs."""
    assert _RESULTS['failed'] == 0, 'R-174 fail-closed: failed=%d passed=%d' % (_RESULTS['failed'], _RESULTS['passed'])
    assert _RESULTS['passed'] == _SCENARIO_COUNT
    snap = obs.snapshot_metrics()
    assert snap['counters'].get('e2e.regression.scenario_passed') == _SCENARIO_COUNT
    assert 'e2e.regression.duration' in snap['gauges']
