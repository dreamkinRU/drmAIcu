# -*- coding: utf-8 -*-
"""R-051 / LLM-ROUTER-02 (lane4 ROUTER Phase C, issue #108): unit-тесты core/router/quota.py.

- free-tier лимиты (Groq 30k tok/h + 14.4k req/day и др.), remaining() с hour/day окнами (UTC);
- consume() hard-stop: tokens_hour_exhausted / req_day_exhausted / daily_cost_cap_exceeded —
  счётчики НЕ списываются, НЕТ silent fallback на paid;
- apply_headers() — auto-refresh из rate-limit headers (ADR-16);
- персистентность data/router/quota.json (envelope §8.1, fail closed), в state НЕТ секретов (SEC-02);
- метрики: cloud_quota_burn_rate < 30k tok/h (Groq), события router.quota.hard_stop.

Запуск: python -m pytest tests/test_router_quota.py -q
"""
import json
import os
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import core.obs as obs  # noqa: E402
import core.router as R  # noqa: E402
from core.router.quota import QuotaExceeded, QuotaTracker  # noqa: E402
from guards import storage_envelope  # noqa: E402

T0 = 1_800_000_000.0  # фиксированный now (UTC day boundary считаем относительно него)


@pytest.fixture()
def qenv(tmp_path):
    obs.reset()
    R.configure(str(tmp_path))
    yield R.get_quota_tracker(), tmp_path
    R.reset()
    obs.reset()


# ---------------------------------------------------------------- remaining / defaults

def test_remaining_defaults_groq_free_tier(qenv):
    q, _ = qenv
    rem = q.remaining('groq', now=T0)
    assert rem['tokens_hour'] == 30000
    assert rem['req_day'] == 14400
    assert rem['free'] is True
    assert rem['hard_stopped'] is False
    assert rem['daily_cost_cap_usd'] is None


def test_remaining_unknown_limit_is_none(qenv):
    q, _ = qenv
    rem = q.remaining('huggingface', now=T0)
    assert rem['tokens_hour'] is None and rem['req_day'] is None


def test_remaining_all_lists_known_providers(qenv):
    q, _ = qenv
    pids = {p['provider'] for p in q.remaining_all(now=T0)}
    assert {'groq', 'openrouter', 'gemini', 'together', 'huggingface'} <= pids


# ---------------------------------------------------------------- consume hard-stop

def test_consume_hard_stop_tokens_hour(qenv):
    q, _ = qenv
    r = q.consume('groq', 30000, now=T0)
    assert r['ok'] and r['remaining']['tokens_hour'] == 0
    r2 = q.consume('groq', 1, now=T0)
    assert r2['ok'] is False and r2['code'] == 'tokens_hour_exhausted'
    rem = q.remaining('groq', now=T0)
    assert rem['hard_stopped'] is True and rem['reason'] == 'tokens_hour_exhausted'
    assert rem['used_tokens_hour'] == 30000, 'при hard-stop счётчики не списываются'


def test_consume_hard_stop_req_day(tmp_path):
    q = QuotaTracker(str(tmp_path), limits={'testp': {'tokens_hour': None, 'req_day': 2, 'free': True}})
    assert q.consume('testp', 0, now=T0)['ok']
    assert q.consume('testp', 0, now=T0)['ok']
    r = q.consume('testp', 0, now=T0)
    assert r['ok'] is False and r['code'] == 'req_day_exhausted'


def test_consume_hard_stop_daily_cost_cap(tmp_path):
    q = QuotaTracker(str(tmp_path), daily_cost_cap_usd=1.0)
    r = q.consume('paidp', 10, cost_usd=1.0, now=T0)
    assert r['ok'] and r['remaining']['daily_cost_cap_usd'] == 1.0
    r2 = q.consume('paidp', 10, cost_usd=0.01, now=T0)
    assert r2['ok'] is False and r2['code'] == 'daily_cost_cap_exceeded'
    rem = q.remaining('paidp', now=T0)
    assert rem['hard_stopped'] is True and rem['reason'] == 'daily_cost_cap_exceeded'
    assert rem['used_cost_day_usd'] == 1.0


def test_try_consume_raises_quota_exceeded(qenv):
    q, _ = qenv
    q.consume('groq', 30000, now=T0)
    with pytest.raises(QuotaExceeded) as ei:
        q.try_consume('groq', 5, now=T0)
    assert ei.value.code == 'tokens_hour_exhausted'


# ---------------------------------------------------------------- windows

def test_hour_window_resets(qenv):
    q, _ = qenv
    assert q.consume('groq', 29000, now=T0)['ok']
    rem = q.remaining('groq', now=T0 + 3601)
    assert rem['used_tokens_hour'] == 0 and rem['tokens_hour'] == 30000


def test_day_window_resets(qenv):
    q, _ = qenv
    assert q.consume('groq', 100, now=T0)['ok']
    rem = q.remaining('groq', now=T0 + 86400)
    assert rem['used_req_day'] == 0 and rem['req_day'] == 14400 and rem['used_cost_day_usd'] == 0.0


# ---------------------------------------------------------------- headers (ADR-16)

def test_apply_headers_refresh_remaining(qenv):
    q, _ = qenv
    q.consume('groq', 1000, now=T0)
    res = q.apply_headers('groq', {
        'X-RateLimit-Remaining-Tokens': '500',
        'X-RateLimit-Remaining-Requests': '7',
        'X-RateLimit-Limit-Tokens': '30000',
    }, now=T0)
    assert res['ok'] and res['parsed'] >= 2
    rem = res['remaining']
    assert rem['tokens_hour'] == 500, 'min(локальный 29000, header 500) = 500'
    assert rem['req_day'] == 7


def test_headers_can_trigger_hard_stop(qenv):
    q, _ = qenv
    q.apply_headers('gemini', {'x-ratelimit-remaining-requests': '0'}, now=T0)
    rem = q.remaining('gemini', now=T0)
    assert rem['hard_stopped'] is True and rem['reason'] == 'req_day_exhausted'


# ---------------------------------------------------------------- persistence / secrets

def test_persistence_envelope_and_fail_closed(qenv):
    q, tmp = qenv
    q.consume('groq', 1234, now=T0)
    path = os.path.join(str(tmp), 'data', 'router', 'quota.json')
    assert os.path.isfile(path)
    raw = json.loads(open(path, encoding='utf-8').read())
    assert raw['owner'] == 'core/router' and raw['schema_version'] == 1
    assert raw['data']['providers']['groq']['hour']['tokens'] == 1234
    q2 = QuotaTracker(os.path.join(str(tmp), 'data', 'router'))
    assert q2.remaining('groq', now=T0)['used_tokens_hour'] == 1234
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(storage_envelope('core/router', {'providers': {}}, schema_version=77), f)
    q3 = QuotaTracker(os.path.join(str(tmp), 'data', 'router'))
    assert 'UNKNOWN_SCHEMA' in q3._load_error
    r = q3.consume('groq', 10, now=T0)
    assert r['saved'] is False
    assert json.loads(open(path, encoding='utf-8').read())['schema_version'] == 77


def test_state_contains_no_secrets(qenv):
    q, tmp = qenv
    q.consume('groq', 100, cost_usd=0.001, now=T0)
    q.apply_headers('groq', {'x-ratelimit-remaining-tokens': '29900', 'authorization': 'Bearer sk-test'}, now=T0)
    path = os.path.join(str(tmp), 'data', 'router', 'quota.json')
    raw = open(path, encoding='utf-8').read()
    assert 'sk-test' not in raw and 'api_key' not in raw and 'password' not in raw
    data = json.loads(raw)
    st = data['data']['providers']['groq']
    assert set(st.keys()) <= {'hour', 'day', 'headers', 'daily_cost_cap_usd', 'audit'}, 'lane19 R-090: + audit'
    assert set(st.get('headers', {}).keys()) <= {'limit_requests', 'remaining_requests', 'limit_tokens',
                                                 'remaining_tokens', 'reset_requests_epoch', 'reset_tokens_epoch',
                                                 'retry_after_sec', 'ts'}, 'в headers только rate-limit оценки, без секретов'
    # lane19 R-090: record_error пишет аудит, но без секретов (headers не сохраняются raw, detail redacted)
    q.record_error('groq', status_code=429, headers={'Retry-After': '30', 'Authorization': 'Bearer sk-test'},
                   body={'error': {'message': 'Rate limit, api_key=sk-test'}}, source='test', now=T0)
    raw2 = open(path, encoding='utf-8').read()
    assert 'sk-test' not in raw2 and 'Bearer' not in raw2 and 'authorization' not in raw2.lower()
    au = json.loads(raw2)['data']['providers']['groq']['audit']
    assert au['last']['class'] == 'rate_limited' and au['last']['retry_after_sec'] == 30
    assert au['day']['quota_events'] == 1 and au['sources'].get('test') == 1
    assert set(au.keys()) <= {'total', 'by_class', 'sources', 'last', 'day', 'week'}
    assert set(au['last'].keys()) <= {'ts', 'class', 'status_code', 'is_quota', 'retry_after_sec', 'source', 'detail'}


# ---------------------------------------------------------------- metrics

def test_burn_rate_gauge_under_30k(qenv):
    q, _ = qenv
    q.consume('groq', 29000, now=T0)
    g = obs.snapshot_metrics()['gauges']
    assert g['router.quota.burn_tokens_per_hour.groq'] == 29000 < 30000


def test_hard_stop_event_and_counter(qenv):
    q, _ = qenv
    q.consume('groq', 30000, now=T0)
    q.consume('groq', 1, now=T0)
    evs = obs.query(kind='router.quota.hard_stop')
    assert evs and evs[-1]['fields'].get('code') == 'tokens_hour_exhausted'
    counters = obs.snapshot_metrics()['counters']
    assert counters.get('router.quota.hard_stop:code=tokens_hour_exhausted,provider=groq') == 1
    assert counters.get('router.quota.consume:provider=groq') == 1


def test_reset_clears_state(qenv):
    q, _ = qenv
    q.consume('groq', 5000, now=T0)
    res = q.reset('groq')
    assert res['ok']
    rem = q.remaining('groq', now=T0)
    assert rem['used_tokens_hour'] == 0 and rem['tokens_hour'] == 30000
