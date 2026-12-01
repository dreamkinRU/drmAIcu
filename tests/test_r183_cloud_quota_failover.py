"""R-183 CLOUD-QUOTA-FAILOVER (ADR-16, wave 10, issue #231) — backend-only.

Трекинг free-tier лимитов провайдеров (Groq 30k tok/h + 14.4k req/day, OpenRouter, Gemini, HF,
Together) с auto-refresh из rate-limit headers (429/Retry-After/x-ratelimit-*), failover-цепочка
local -> cloud free -> cloud paid (поверх R-091/R-171), daily cost cap без silent fallback на paid,
matrix skip why=quota:* / why=ledger:*, obs-метрики router.quota.* / failover.* и builtin-алерты
при исчерпании free-tier / цепочки (core/alerts BUILTIN_RULES).

Unit + fake-HTTP интеграционные (ThreadingHTTPServer, loopback). Запуск:
python -m pytest tests/test_r183_cloud_quota_failover.py -q
"""
import json
import os
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import alerts, obs  # noqa: E402
from core.quota import QuotaLedger, set_ledger  # noqa: E402
from core.router import failover as _fo  # noqa: E402
from core.router import quota as rq  # noqa: E402
from core.router.matrix import CapabilityMatrix  # noqa: E402
from core.router.triggers import ProviderError  # noqa: E402

TEST_CATALOG = {
    'schema_version': 1,
    'providers': {
        'ollama': {'tier': 'local', 'models': [{'model': 'local-fast', 'free': True}]},
        'groq': {'tier': 'cloud', 'models': [{'model': 'groq-free', 'free': True}]},
        'openrouter': {'tier': 'cloud', 'models': [{'model': 'or-free', 'free': True}]},
    },
}


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    obs.reset()
    monkeypatch.setenv('DRMAICU_BASE', str(tmp_path))
    monkeypatch.setattr(rq, 'default_data_dir', lambda: str(tmp_path / 'router'))
    rq.set_quota_tracker(rq.QuotaTracker(str(tmp_path / 'router')))
    set_ledger(QuotaLedger(str(tmp_path / 'quota')))
    monkeypatch.setattr(alerts, '_base', lambda: str(tmp_path))
    alerts._cache['mtime'] = None
    alerts._cache['data'] = None
    monkeypatch.setattr(_fo, 'CONFIG_PATH', str(tmp_path / 'config.json'))
    monkeypatch.setattr(_fo, 'CONSENT_PATH', str(tmp_path / 'consent.json'))
    monkeypatch.setattr(_fo, 'JOURNAL_PATH', str(tmp_path / 'journal.jsonl'))
    monkeypatch.setattr(_fo, 'ROUTER_DIR', str(tmp_path))
    _fo._matrix_lookup = lambda task=None: None
    _fo._matrix_record_result = lambda *a, **k: None
    yield tmp_path
    rq.reset()


def make_tracker(tmp_path, **kw):
    return rq.QuotaTracker(str(tmp_path / 'router'), **kw)


# ---------------------------------------------------------------- unit: free-tier hard-stop

def test_groq_free_tier_limits_and_hard_stop_codes(tmp_path):
    t = make_tracker(tmp_path)
    lim = t.limits_for('groq')
    assert lim['tokens_hour'] == 30000 and lim['req_day'] == 14400 and lim['free'] is True
    r = t.consume('groq', tokens=30000)
    assert r['ok'] is True
    r = t.consume('groq', tokens=1)
    assert r['ok'] is False and r['code'] == 'tokens_hour_exhausted'
    assert r['remaining']['hard_stopped'] is True
    r2 = t.consume('groq', tokens=0, request=False)
    assert r2['ok'] is False and r2['code'] == 'tokens_hour_exhausted'


def test_req_day_hard_stop_and_counters_not_charged(tmp_path):
    t = make_tracker(tmp_path, limits={'groq': {'tokens_hour': None, 'req_day': 2, 'free': True}})
    assert t.consume('groq', tokens=0)['ok'] is True
    assert t.consume('groq', tokens=0)['ok'] is True
    r = t.consume('groq', tokens=0)
    assert r['ok'] is False and r['code'] == 'req_day_exhausted'
    rem = t.remaining('groq')
    assert rem['used_req_day'] == 2  # hard-stop не списывает счётчики


def test_daily_cost_cap_no_silent_paid_fallback(tmp_path):
    t = make_tracker(tmp_path, daily_cost_cap_usd=0.01,
                     limits={'together': {'tokens_hour': None, 'req_day': None, 'free': False}})
    assert t.consume('together', tokens=10, cost_usd=0.005)['ok'] is True
    r = t.consume('together', tokens=10, cost_usd=0.01)
    assert r['ok'] is False and r['code'] == 'daily_cost_cap_exceeded'
    assert r['remaining']['hard_stopped'] is True


def test_apply_headers_auto_refresh_can_hard_stop(tmp_path):
    t = make_tracker(tmp_path)
    r = t.apply_headers('groq', {
        'X-RateLimit-Remaining-Tokens': '0',
        'X-RateLimit-Remaining-Requests': '12',
        'Retry-After': '30',
    })
    assert r['ok'] is True and r['parsed'] == 3
    rem = t.remaining('groq')
    assert rem['hard_stopped'] is True and rem['reason'] == 'tokens_hour_exhausted'
    assert rem['tokens_hour'] == 0 and rem['req_day'] == 12


# ---------------------------------------------------------------- unit: matrix skip + builtin alerts

def test_matrix_skip_quota_and_ledger(tmp_path):
    t = make_tracker(tmp_path, limits={'groq': {'tokens_hour': 10, 'req_day': 5, 'free': True}})
    rq.set_quota_tracker(t)
    t.consume('groq', tokens=10)
    assert t.remaining('groq')['hard_stopped'] is True
    m = CapabilityMatrix(str(tmp_path / 'matrix'))
    m.register_model('groq', 'groq-free', capabilities={'code'}, free=True)
    m.register_model('ollama', 'local-fast', capabilities={'code'}, free=True)
    scored, skipped, required, _ = m._evaluate({'kind': 'code', 'allow_cloud': True})
    whys = {s['key']: s['why'] for s in skipped}
    assert whys.get('groq/groq-free', '').startswith('quota:')
    assert any(s['entry']['provider'] == 'ollama' for s in scored)

    t2 = make_tracker(tmp_path / 'x', limits={'openrouter': {'tokens_hour': None, 'req_day': 1, 'free': True}})
    t2.consume('openrouter', tokens=0)  # исчерпали req_day=1
    rq.set_quota_tracker(t2)
    led = QuotaLedger(str(tmp_path / 'quota2'))
    led.record_rate_limit('groq', 'groq-free', retry_after_sec=60, reason='quota_429')
    set_ledger(led)
    scored, skipped, required, _ = m._evaluate({'kind': 'code', 'allow_cloud': True})
    whys = {s['key']: s['why'] for s in skipped}
    assert whys.get('groq/groq-free', '').startswith('ledger:')


def test_builtin_alert_free_tier_exhausted(tmp_path):
    assert alerts.check_alerts()['active'] == []
    t = make_tracker(tmp_path, limits={'groq': {'tokens_hour': 5, 'req_day': None, 'free': True}})
    rq.set_quota_tracker(t)
    assert t.consume('groq', tokens=5)['ok'] is True
    assert t.consume('groq', tokens=1)['ok'] is False
    active = alerts.check_alerts()['active']
    hit = [a for a in active if a.get('builtin') and a['name'] == 'cloud-free-tier-exhausted']
    assert hit and hit[0]['severity'] == 'critical' and hit[0]['metric'].startswith('router.quota.hard_stop')


def test_builtin_alert_failover_chain_exhausted():
    assert alerts.check_alerts()['active'] == []
    obs.inc('router.failover.exhausted')
    active = alerts.check_alerts()['active']
    hit = [a for a in active if a.get('builtin') and a['name'] == 'failover-chain-exhausted']
    assert hit and hit[0]['severity'] == 'critical'


# ---------------------------------------------------------------- fake-HTTP интеграция

class _FakeProviderHandler(BaseHTTPRequestHandler):
    """mode 'first429': 1-й запрос -> 429 + Retry-After + x-ratelimit (remaining 0), далее -> 200.
    mode 'all429': все запросы -> 429."""

    hits = {'n': 0}
    mode = 'first429'

    def log_message(self, *args):
        pass

    def do_POST(self):
        _FakeProviderHandler.hits['n'] += 1
        length = int(self.headers.get('Content-Length') or 0)
        if length:
            self.rfile.read(length)
        if _FakeProviderHandler.mode == 'all429' or _FakeProviderHandler.hits['n'] == 1:
            body = json.dumps({'error': {'message': 'Rate limit reached', 'type': 'rate_limit'}}).encode()
            self.send_response(429)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Retry-After', '30')
            self.send_header('X-RateLimit-Remaining-Requests', '0')
            self.send_header('X-RateLimit-Remaining-Tokens', '0')
        else:
            body = json.dumps({'choices': [{'message': {'content': 'ok'}}]}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('X-RateLimit-Remaining-Requests', '13')
            self.send_header('X-RateLimit-Remaining-Tokens', '29999')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope='module')
def fake_provider():
    _FakeProviderHandler.hits = {'n': 0}
    _FakeProviderHandler.mode = 'first429'
    srv = ThreadingHTTPServer(('127.0.0.1', 0), _FakeProviderHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield 'http://127.0.0.1:%d/chat/completions' % srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def http_call(url_map):
    """call(hop, task): реальный HTTP POST к fake-провайдеру; >=400 -> ProviderError; headers -> quota tracker."""
    def call(hop, task):
        url = url_map[hop.get('provider')]
        req = urllib.request.Request(url, data=json.dumps({'messages': [{'role': 'user', 'content': 'hi'}]}).encode(),
                                     headers={'Content-Type': 'application/json'}, method='POST')
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                headers = dict(resp.headers.items())
                rq.get_quota_tracker().apply_headers(hop.get('provider', ''), headers)
                return resp.read().decode('utf-8', 'replace')
        except urllib.error.HTTPError as e:
            headers = dict(e.headers.items())
            rq.get_quota_tracker().apply_headers(hop.get('provider', ''), headers)
            raise ProviderError('HTTP %s' % e.code, status_code=e.code, kind='http', headers=headers)
    return call


def make_router():
    return _fo.FailoverRouter(config={'cooldown_sec': 60, 'max_hops': 3}, catalog=TEST_CATALOG)


def test_failover_fake_http_429_switch_headers_refresh_and_ledger_cooldown(fake_provider):
    r = make_router()
    chain, _, _ = r.build_chain({'kind': 'code', 'allow_cloud': True})
    assert [h['provider'] for h in chain][:2] == ['ollama', 'groq'] or chain[0]['tier'] == 'local'
    url_map = {'groq': fake_provider, 'openrouter': fake_provider, 'ollama': fake_provider}

    def call(hop, task):
        if hop.get('tier') == 'local':
            raise ProviderError('HTTP 429', status_code=429, kind='http', headers={'Retry-After': '5'})
        return http_call(url_map)(hop, task)

    res = r.run({'kind': 'code', 'allow_cloud': True, 'tokens': 10}, call=call, correlation_id='r183-t1')
    assert res['success'] is True
    assert res['hop']['provider'] in ('groq', 'openrouter')
    att = res['attempts']
    switched = [a for a in att if a.get('trigger') == 'quota_429' and a['hop'].get('provider') == 'groq']
    assert switched, att
    assert switched[0].get('rate_limit', {}).get('retry_after_sec') == 30
    snap = obs.snapshot_metrics()['counters']
    assert any(k.startswith('router.switches') for k in snap)
    assert any(k.startswith('router.quota.headers') or k == 'router.quota.consume:provider=groq' or
               k.startswith('router.quota.consume') for k in snap)
    chk = __import__('core.quota', fromlist=['get_ledger']).get_ledger().check('groq')
    assert chk['cooldown_active'] is True
    rem = rq.get_quota_tracker().remaining('groq')
    assert rem['hard_stopped'] is True and rem['reason'] == 'tokens_hour_exhausted'
    active = alerts.check_alerts()['active']
    assert any(a.get('builtin') and a['name'] == 'cloud-free-tier-exhausted' for a in active)


def test_failover_fake_http_all_429_chain_exhausted_alert(fake_provider):
    _FakeProviderHandler.mode = 'all429'
    try:
        _run_all_429(fake_provider)
    finally:
        _FakeProviderHandler.mode = 'first429'


def _run_all_429(fake_provider):
    r = make_router()

    def call(hop, task):
        if hop.get('tier') == 'local':
            raise ProviderError('HTTP 429', status_code=429, kind='http', headers={'Retry-After': '5'})
        return http_call({'groq': fake_provider, 'openrouter': fake_provider})(hop, task)

    res = r.run({'kind': 'code', 'allow_cloud': True}, call=call, correlation_id='r183-t2')
    assert res['success'] is False and res.get('exhausted') is True
    snap = obs.snapshot_metrics()['counters']
    assert snap.get('router.failover.exhausted', 0) >= 1
    active = alerts.check_alerts()['active']
    assert any(a.get('builtin') and a['name'] == 'failover-chain-exhausted' for a in active)
