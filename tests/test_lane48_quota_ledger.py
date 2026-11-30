# -*- coding: utf-8 -*-
"""lane48 R-171 QUOTA-LEDGER (issue #197, Wave 9 v4.1+ §9.4): unit + integration core/quota/ledger.py, REST /api/quota/*, CLI.

Unit:
- окна minute/day/week (UTC): запись usage после ответа, reset_at = конец окна, сброс при смене окна;
- hard-stop дневного бюджета из settings/limits (day_tokens/day_requests), per-provider override;
- reset token: single-use, TTL 15 мин, params-hash (provider/model);
- corrupt БД → fail-closed: status UNAVAILABLE без exception, read-only отдаёт UNAVAILABLE, mutating блокируется,
  агент не падает; отсутствующая запись НЕ блокирует (zeros, hard_stopped=False);
- CSV-экспорт; метрики quota.* в core/obs (OBS-01).

Integration:
- REST: GET /api/quota/summary, GET /api/quota/ledger — 200 без Origin (read-only, без guard);
  POST /api/quota/reset без Origin → 403 origin_required; с Origin без token → 409 confirmation_required;
  с валидным single-use token → 200 (строки удалены); повтор token → 403 confirmation_invalid;
- usage пишется из router/failover (fake): успешный hop → usage-строка; 429 + Retry-After → cooldown + счётчик;
- превышение day-лимита → core/router/matrix переключается на local (skipped why=ledger:day_tokens_exhausted).

Запуск: python -m pytest tests/test_lane48_quota_ledger.py -q
"""
import os
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import core.obs as obs  # noqa: E402
import core.quota as Q  # noqa: E402
import core.router as R  # noqa: E402
from core.plugins.confirmations import ConfirmationError  # noqa: E402
from core.quota import QuotaLedger  # noqa: E402
from core.router import failover as _fo  # noqa: E402
from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402

T0 = 1_800_000_000.0  # фиксированный now (2027-01-15T09:46:40Z)
GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}

TEST_CATALOG = {
    'schema_version': 1,
    'providers': {
        'ollama': {'tier': 'local', 'models': [{'model': 'local-fast', 'free': True}]},
        'groq': {'tier': 'cloud', 'models': [{'model': 'groq-free', 'free': True}]},
    },
}


def _quota_dir(tmp_path):
    return os.path.join(str(tmp_path), 'data', 'quota')


@pytest.fixture()
def env(tmp_path, monkeypatch):
    obs.reset()
    R.configure(str(tmp_path))
    led = QuotaLedger(_quota_dir(tmp_path))
    Q.set_ledger(led)
    monkeypatch.setattr(_fo, 'CONFIG_PATH', str(tmp_path / 'config.json'))
    monkeypatch.setattr(_fo, 'CONSENT_PATH', str(tmp_path / 'consent.json'))
    monkeypatch.setattr(_fo, 'JOURNAL_PATH', str(tmp_path / 'journal.jsonl'))
    monkeypatch.setattr(_fo, 'ROUTER_DIR', str(tmp_path))
    _fo.set_router(_fo.FailoverRouter(config={'cooldown_sec': 60, 'max_hops': 3}, catalog=TEST_CATALOG))
    yield SimpleNamespace(tmp=tmp_path, led=led)
    R.reset()
    Q.reset()
    obs.reset()


# ---------------------------------------------------------------- unit: окна minute/day/week

def _expected_reset(window, now):
    dt = datetime.fromtimestamp(now, tz=timezone.utc)
    if window == 'minute':
        start = dt.replace(second=0, microsecond=0)
        return (start + timedelta(minutes=1)).timestamp()
    if window == 'day':
        start = dt.replace(hour=0, minute=0, second=0, microsecond=0)
        return (start + timedelta(days=1)).timestamp()
    iso = dt.isocalendar()
    start = datetime.fromisocalendar(iso[0], iso[1], 1).replace(tzinfo=timezone.utc)
    return (start + timedelta(weeks=1)).timestamp()


def test_record_usage_writes_minute_day_week_windows(env):
    led = env.led
    r = led.record_usage('groq', 'groq-free', tokens=10, requests=1, now=T0)
    assert r['ok'] is True and r['status'] == 'OK'
    rows = {row['window']: row for row in led.ledger_rows(limit=100)['rows']}
    assert set(rows) == {'minute', 'day', 'week'}
    for w in ('minute', 'day', 'week'):
        assert rows[w]['used_tokens'] == 10 and rows[w]['used_requests'] == 1
        assert rows[w]['reset_at'] == _expected_reset(w, T0)
        assert rows[w]['provider'] == 'groq' and rows[w]['model'] == 'groq-free'


def test_record_usage_increments_same_window_and_resets_on_rollover(env):
    led = env.led
    led.record_usage('groq', 'm', tokens=10, requests=1, now=T0)
    led.record_usage('groq', 'm', tokens=15, requests=1, now=T0 + 5)
    rows = {row['window']: row for row in led.ledger_rows()['rows']}
    assert rows['minute']['used_tokens'] == 25 and rows['minute']['used_requests'] == 2
    assert rows['day']['used_tokens'] == 25
    # новый минутный период — сброс счётчиков окна minute
    led.record_usage('groq', 'm', tokens=5, requests=1, now=T0 + 61)
    rows = {row['window']: row for row in led.ledger_rows()['rows']}
    assert rows['minute']['used_tokens'] == 5 and rows['minute']['used_requests'] == 1
    assert rows['minute']['reset_at'] == _expected_reset('minute', T0 + 61)
    assert rows['day']['used_tokens'] == 30  # day не сбрасывается в пределах дня
    # новый день (та же ISO-неделя) — сброс day, week накапливается
    led.record_usage('groq', 'm', tokens=1, requests=1, now=T0 + 2 * 86400)
    rows = {row['window']: row for row in led.ledger_rows()['rows']}
    assert rows['day']['used_tokens'] == 1
    assert rows['week']['used_tokens'] == 31
    # новая ISO-неделя — сброс week
    led.record_usage('groq', 'm', tokens=1, requests=1, now=T0 + 8 * 86400)
    rows = {row['window']: row for row in led.ledger_rows()['rows']}
    assert rows['week']['used_tokens'] == 1
    assert rows['day']['used_tokens'] == 1


# ---------------------------------------------------------------- unit: hard-stop дневного бюджета

def test_hard_stop_day_tokens_from_limits(tmp_path):
    led = QuotaLedger(_quota_dir(tmp_path), limits={'day_tokens': 100, 'day_requests': None, 'per_provider': {}})
    assert led.check('groq', now=T0)['hard_stopped'] is False  # нет записей — не блокирует
    led.record_usage('groq', 'm', tokens=100, now=T0)
    chk = led.check('groq', now=T0)
    assert chk['status'] == 'OK'
    assert chk['hard_stopped'] is True and chk['reason'] == 'day_tokens_exhausted'
    assert chk['used_tokens_day'] == 100 and chk['remaining_day_tokens'] == 0


def test_hard_stop_day_requests_and_per_provider(tmp_path):
    led = QuotaLedger(_quota_dir(tmp_path),
                      limits={'day_tokens': None, 'day_requests': 5,
                              'per_provider': {'groq': {'day_tokens': 10, 'day_requests': None}}})
    led.record_usage('groq', 'm', tokens=10, requests=1, now=T0)
    chk = led.check('groq', now=T0)
    assert chk['hard_stopped'] is True and chk['reason'] == 'day_tokens_exhausted'  # per-provider override
    led2 = QuotaLedger(_quota_dir(tmp_path) + '2', limits={'day_tokens': None, 'day_requests': 2, 'per_provider': {}})
    led2.record_usage('openrouter', 'm', tokens=0, requests=2, now=T0)
    chk2 = led2.check('openrouter', now=T0)
    assert chk2['hard_stopped'] is True and chk2['reason'] == 'day_requests_exhausted'


def test_hard_stop_limits_from_settings_json(tmp_path):
    base = tmp_path
    (base / 'settings.json').write_text('{"quota": {"day_tokens": 50, "day_requests": 3}}', encoding='utf-8')
    led = QuotaLedger(_quota_dir(base), settings_path=str(base / 'settings.json'))
    lim = led.limits()
    assert lim['day_tokens'] == 50 and lim['day_requests'] == 3
    led.record_usage('groq', 'm', tokens=50, now=T0)
    assert led.check('groq', now=T0)['hard_stopped'] is True


def test_no_limits_no_hard_stop(tmp_path):
    led = QuotaLedger(_quota_dir(tmp_path))
    led.record_usage('groq', 'm', tokens=10**9, now=T0)
    chk = led.check('groq', now=T0)
    assert chk['hard_stopped'] is False and chk['day_tokens_limit'] is None


# ---------------------------------------------------------------- unit: cooldown (429 / Retry-After)

def test_record_rate_limit_cooldown_and_counter(env):
    led = env.led
    r = led.record_rate_limit('groq', 'groq-free', retry_after_sec=30, reason='quota_429', now=T0)
    assert r['ok'] is True and r['cooldown_sec'] == 30 and r['cooldown_until'] == T0 + 30 and r['hits'] == 1
    led.record_rate_limit('groq', 'groq-free', retry_after_sec=45, now=T0 + 10)
    chk = led.check('groq', now=T0 + 10)
    assert chk['cooldown_active'] is True and chk['cooldown_until'] == T0 + 10 + 45
    rows = led.ledger_rows()['cooldowns']
    assert rows and rows[0]['hits'] == 2 and rows[0]['provider'] == 'groq'
    chk_later = led.check('groq', now=T0 + 100)
    assert chk_later['cooldown_active'] is False


# ---------------------------------------------------------------- unit: reset token (single-use, TTL 15 мин, params-hash)

def test_reset_confirmation_single_use_and_params_hash(tmp_path):
    led = QuotaLedger(_quota_dir(tmp_path))
    item = led.create_reset_confirmation(provider='groq', model='m')
    assert item['id'] and item['expires_in'] == 900  # TTL 15 мин
    ok = led.consume_reset_confirmation(item['id'], provider='groq', model='m')
    assert ok['id'] == item['id']
    with pytest.raises(ConfirmationError):
        led.consume_reset_confirmation(item['id'], provider='groq', model='m')  # single-use: повтор → ошибка
    item2 = led.create_reset_confirmation(provider='groq', model='m')
    with pytest.raises(ConfirmationError):
        led.consume_reset_confirmation(item2['id'], provider='openrouter', model='m')  # params-hash mismatch


def test_reset_confirmation_ttl_expired(tmp_path):
    clock = {'t': T0}
    led = QuotaLedger(_quota_dir(tmp_path), now_fn=lambda: clock['t'])
    item = led.create_reset_confirmation()
    clock['t'] = T0 + 901  # > TTL 900
    with pytest.raises(ConfirmationError):
        led.consume_reset_confirmation(item['id'])


def test_reset_deletes_rows(env):
    led = env.led
    led.record_usage('groq', 'm', tokens=10, now=T0)
    led.record_rate_limit('groq', 'm', retry_after_sec=30, now=T0)
    r = led.reset()
    assert r['ok'] is True and r['deleted_usage'] == 3 and r['deleted_cooldowns'] == 1
    assert led.ledger_rows()['count'] == 0 and led.ledger_rows()['cooldowns'] == []
    r2 = led.reset(provider='groq')
    assert r2['ok'] is True and r2['deleted_usage'] == 0


# ---------------------------------------------------------------- unit: corrupt БД → fail-closed UNAVAILABLE

def test_corrupt_db_fail_closed_unavailable(tmp_path):
    d = _quota_dir(tmp_path)
    led = QuotaLedger(d)
    led.record_usage('groq', 'm', tokens=10, now=T0)
    assert led.status()['status'] == 'OK'
    with open(os.path.join(d, 'ledger.db'), 'wb') as f:
        f.write(b'this is not a sqlite database' * 100)
    led2 = QuotaLedger(d)  # не бросает
    assert led2.status()['status'] == 'UNAVAILABLE'
    s = led2.summary()  # read-only отдаёт UNAVAILABLE, без exception
    assert s['status'] == 'UNAVAILABLE' and s['entries'] == []
    lr = led2.ledger_rows()
    assert lr['status'] == 'UNAVAILABLE' and lr['rows'] == []
    ru = led2.record_usage('groq', 'm', tokens=1, now=T0)  # агент не падает
    assert ru['ok'] is False and ru['status'] == 'UNAVAILABLE'
    rr = led2.reset()  # mutating блокируется
    assert rr['ok'] is False and rr['blocked'] is True and rr['status'] == 'UNAVAILABLE'
    c = led2.check('groq', now=T0)
    assert c['status'] == 'UNAVAILABLE' and c['hard_stopped'] is False


def test_unknown_schema_version_fail_closed(tmp_path):
    import sqlite3
    d = _quota_dir(tmp_path)
    os.makedirs(d, exist_ok=True)
    conn = sqlite3.connect(os.path.join(d, 'ledger.db'))
    conn.execute('CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
    conn.execute("INSERT INTO meta(key, value) VALUES ('schema_version', '999')")
    conn.commit()
    conn.close()
    led = QuotaLedger(d)
    assert led.status()['status'] == 'UNAVAILABLE'
    assert 'schema_version' in led.status()['error']


# ---------------------------------------------------------------- unit: CSV + obs metrics

def test_csv_export(env):
    led = env.led
    led.record_usage('groq', 'groq-free', tokens=42, requests=2, now=T0)
    csv_text = led.to_csv()
    lines = [ln for ln in csv_text.splitlines() if ln.strip()]
    assert lines[0] == 'provider,model,window,used_tokens,used_requests,reset_at,updated_at'
    assert any(ln.startswith('groq,groq-free,day,42,2,') for ln in lines[1:])
    assert len(lines) == 4  # header + minute/day/week


def test_obs_metrics_quota_star(env):
    led = env.led
    led.record_usage('groq', 'm', tokens=10, now=T0)
    led.record_rate_limit('groq', 'm', retry_after_sec=30, now=T0)
    counters = obs.snapshot_metrics()['counters']
    assert any(k.startswith('quota.ledger.usage') for k in counters)
    assert any(k.startswith('quota.ledger.rate_limit') for k in counters)


# ---------------------------------------------------------------- integration: REST /api/quota/*

class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def build_app():
    app = FastAPI(title='drmAIcu lane48 quota-ledger e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return _LoopbackClient(app)


@pytest.fixture(scope='module')
def client():
    return TestClient(build_app(), base_url='http://localhost:8080')


def test_quota_router_registered():
    from api.routes_quota import router
    paths = {r.path for r in router.routes}
    assert {'/api/quota/summary', '/api/quota/ledger', '/api/quota/reset'} <= paths
    init = open(os.path.join(BASE, 'api', '__init__.py'), encoding='utf-8').read()
    assert 'quota_router' in init.split('ALL_ROUTERS = ')[1]


def test_rest_read_only_200_without_origin(env, client):
    env.led.record_usage('groq', 'groq-free', tokens=10, now=T0)
    r = client.get('/api/quota/summary')
    assert r.status_code == 200
    j = r.json()
    assert j['success'] is True and j['status'] == 'OK'
    assert any(p['provider'] == 'groq' for p in j['providers'])
    r2 = client.get('/api/quota/ledger', params={'limit': 50})
    assert r2.status_code == 200 and r2.json()['count'] == 3
    assert any(row['window'] == 'day' for row in r2.json()['rows'])


def test_rest_reset_origin_guard_403_without_origin(env, client):
    r = client.post('/api/quota/reset', json={})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'


def test_rest_reset_confirmation_flow_and_single_use(env, client):
    env.led.record_usage('groq', 'm', tokens=10, now=T0)
    # без token → 409 confirmation_required
    r = client.post('/api/quota/reset', json={}, headers=GOOD_ORIGIN)
    assert r.status_code == 409 and r.json()['code'] == 'confirmation_required'
    cid = r.json()['confirmation_id']
    assert cid and r.json()['ttl_sec'] == 900
    # невалидный token → 403 confirmation_invalid
    r_bad = client.post('/api/quota/reset', json={'confirmation_token': 'bogus'}, headers=GOOD_ORIGIN)
    assert r_bad.status_code == 403 and r_bad.json()['code'] == 'confirmation_invalid'
    # валидный single-use token → 200, строки удалены
    r_ok = client.post('/api/quota/reset', json={'confirmation_token': cid}, headers=GOOD_ORIGIN)
    assert r_ok.status_code == 200 and r_ok.json()['success'] is True
    assert r_ok.json()['reset']['deleted_usage'] == 3
    assert env.led.ledger_rows()['count'] == 0
    # повторное использование → 403
    r_reuse = client.post('/api/quota/reset', json={'confirmation_token': cid}, headers=GOOD_ORIGIN)
    assert r_reuse.status_code == 403 and r_reuse.json()['code'] == 'confirmation_invalid'


# ---------------------------------------------------------------- integration: usage из router/failover (fake)

def _simulate(client, script):
    return client.post('/api/failover/simulate', json={'task': {'kind': 'chat', 'q': 'hi', 'tokens': 7}, 'script': script},
                       headers=GOOD_ORIGIN)


def test_failover_writes_usage_after_ok_hop(env, client):
    r = _simulate(client, [{'status': 200, 'text': 'ok'}])
    assert r.status_code == 200 and r.json()['success'] is True
    hop = r.json()['hop']
    rows = env.led.ledger_rows()['rows']
    day = next((row for row in rows if row['window'] == 'day'), None)
    assert day is not None
    assert day['provider'] == hop['provider'] and day['model'] == hop['model']
    assert day['used_requests'] == 1 and day['used_tokens'] == 7


def test_failover_429_retry_after_writes_cooldown(env, client):
    r = _simulate(client, [
        {'status': 429, 'message': 'rate limit exceeded', 'headers': {'Retry-After': '30'}},
        {'status': 200, 'text': 'ok'},
    ])
    assert r.status_code == 200 and r.json()['success'] is True
    import time as _time
    cds = env.led.ledger_rows()['cooldowns']
    assert cds and cds[0]['provider'] == 'ollama' and cds[0]['hits'] == 1
    assert cds[0]['until_ts'] > _time.time()  # cooldown в будущем (Retry-After=30с от real now)
    chk = env.led.check('ollama')
    assert chk['cooldown_active'] is True
    counters = obs.snapshot_metrics()['counters']
    assert any(k.startswith('quota.ledger.rate_limit') for k in counters)


# ---------------------------------------------------------------- integration: day-limit → matrix переключается на local

def test_matrix_switches_to_local_on_day_limit(tmp_path):
    obs.reset()
    R.configure(str(tmp_path))
    led = QuotaLedger(_quota_dir(tmp_path), limits={'day_tokens': 10, 'day_requests': None, 'per_provider': {}})
    Q.set_ledger(led)
    try:
        m = R.get_matrix()
        led.record_usage('groq', 'llama-3.1-8b-versatile', tokens=100)  # day-limit превышен (real now, как в matrix.check)
        sim = m.simulate({'kind': 'chat', 'allow_cloud': True})
        assert sim['decision']['provider'] == 'ollama'  # local-first: cloud отброшен по ledger
        skipped = [t for t in sim['trace'] if t.get('skipped') and t.get('key', '').startswith('groq')]
        assert any('ledger:day_tokens_exhausted' in (s.get('why') or '') for s in skipped)
        # cooldown тоже блокирует cloud
        led.record_rate_limit('groq', 'llama-3.1-70b-versatile', retry_after_sec=600)
        sim2 = m.simulate({'kind': 'chat', 'allow_cloud': True})
        assert sim2['decision']['provider'] == 'ollama'
        assert any((s.get('why') or '') == 'ledger:cooldown' for s in sim2['trace'] if s.get('skipped'))
    finally:
        R.reset()
        Q.reset()
        obs.reset()


def test_matrix_fail_open_when_ledger_unavailable(tmp_path):
    obs.reset()
    R.configure(str(tmp_path))
    d = _quota_dir(tmp_path)
    led = QuotaLedger(d)
    with open(os.path.join(d, 'ledger.db'), 'wb') as f:
        f.write(b'garbage-not-sqlite' * 50)
    led_bad = QuotaLedger(d)
    assert led_bad.status()['status'] == 'UNAVAILABLE'
    Q.set_ledger(led_bad)
    try:
        m = R.get_matrix()
        sim = m.simulate({'kind': 'chat', 'allow_cloud': True})  # UNAVAILABLE не блокирует роутинг
        assert sim['decision']['provider']  # решение есть (local-first)
    finally:
        R.reset()
        Q.reset()
        obs.reset()


# ---------------------------------------------------------------- integration: CLI usage + CSV

def test_cli_usage_table_and_csv(env, capsys, tmp_path):
    import cli
    env.led.record_usage('groq', 'groq-free', tokens=42, requests=2, now=T0)
    rc = cli.main(['usage', '--base', str(env.tmp)])
    out = capsys.readouterr().out
    assert rc == 0
    assert 'groq' in out and 'day' in out and '42' in out
    assert 'quota ledger:' in out
    csv_path = str(tmp_path / 'usage.csv')
    rc2 = cli.main(['usage', '--base', str(env.tmp), '--csv', csv_path])
    assert rc2 == 0
    csv_text = open(csv_path, encoding='utf-8').read()
    assert csv_text.startswith('provider,model,window,used_tokens,used_requests,reset_at,updated_at')
    assert 'groq,groq-free,day,42,2,' in csv_text
