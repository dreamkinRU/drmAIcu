# -*- coding: utf-8 -*-
"""R-053 / LLM-ROUTER-04 (lane4 FAILOVER, issue #109): триггер переключения — ТОЛЬКО cloud quota 429.

ADR-12 §12.1 вариант A: classify_error -> 'quota_429' только при HTTP 429; timeout/abort/5xx/
context_overflow/сообщение без статуса — None (переключения нет, никаких эвристик).
Запуск: python -m pytest tests/test_failover_triggers.py -q
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.router import triggers  # noqa: E402
from core.router.triggers import ProviderError  # noqa: E402


def test_429_is_the_only_switch_trigger():
    assert triggers.SWITCH_TRIGGERS == frozenset({'quota_429'})
    assert triggers.classify_error(status_code=429) == 'quota_429'
    assert triggers.should_switch(status_code=429) is True
    assert triggers.classify_error(status_code='429') == 'quota_429'


def test_non_429_statuses_do_not_switch():
    for code in (400, 401, 403, 404, 500, 502, 503, 504):
        assert triggers.classify_error(status_code=code, kind='http') is None, code
        assert triggers.should_switch(status_code=code, kind='http') is False, code


def test_timeout_abort_context_overflow_never_switch():
    for kind in ('timeout', 'abort', 'connection', 'context_overflow'):
        assert triggers.classify_error(kind=kind) is None, kind
        assert triggers.classify_error(kind=kind, message='quota exceeded 429 rate limit') is None, kind
        assert triggers.should_switch(kind=kind, status_code=200) is False, kind


def test_message_without_429_status_is_not_a_trigger():
    assert triggers.classify_error(message='quota_exceeded rate_limit too many requests') is None
    assert triggers.should_switch(message='429 Too Many Requests') is False


def test_429_with_rate_limit_headers():
    trigger = triggers.classify_error(status_code=429, message='rate limit',
                                      headers={'Retry-After': '30', 'X-RateLimit-Remaining': '0'})
    assert trigger == 'quota_429'
    rl = triggers.parse_rate_limit_headers({'Retry-After': '30', 'X-RateLimit-Remaining': '0',
                                            'X-RateLimit-Limit': '100', 'X-RateLimit-Reset': '1700000000'})
    assert rl == {'retry_after_sec': 30, 'remaining': 0, 'limit': 100, 'reset_sec': 1700000000}


def test_parse_rate_limit_headers_none_when_absent():
    assert triggers.parse_rate_limit_headers({}) is None
    assert triggers.parse_rate_limit_headers({'content-type': 'application/json'}) is None


def test_provider_error_carries_status_kind_headers():
    e = ProviderError('rate limited', status_code=429, kind='http', headers={'Retry-After': '5'})
    assert e.status_code == 429 and e.kind == 'http' and e.headers['retry-after'] == '5'
    assert triggers.should_switch(status_code=e.status_code, message=e.message, headers=e.headers, kind=e.kind) is True
    e2 = ProviderError('boom', kind='abort')
    assert e2.status_code is None
    assert triggers.should_switch(status_code=e2.status_code, message=e2.message, kind=e2.kind) is False


def test_describe_trigger():
    assert '429' in triggers.describe_trigger('quota_429')
    assert triggers.describe_trigger(None) == ''


# --- R-091 (lane20 FALLBACK-CHAIN, issue #145): local-hop триггеры health/timeout ---

def test_r091_local_trigger_constants():
    assert triggers.LOCAL_SWITCH_TRIGGERS == frozenset({'local_unavailable', 'timeout'})
    assert triggers.ALL_SWITCH_TRIGGERS == frozenset({'quota_429', 'local_unavailable', 'timeout'})
    assert triggers.SWITCH_TRIGGERS == frozenset({'quota_429'}), 'ADR-12 §12.1 не меняется'


def test_classify_hop_error_429_any_tier():
    assert triggers.classify_hop_error('local', status_code=429) == 'quota_429'
    assert triggers.classify_hop_error('cloud_free', status_code=429, kind='http') == 'quota_429'
    assert triggers.classify_hop_error('cloud_paid', status_code='429') == 'quota_429'


def test_classify_hop_error_local_health_and_timeout():
    assert triggers.classify_hop_error('local', kind='timeout') == 'timeout'
    assert triggers.classify_hop_error('local', kind='abort') == 'local_unavailable'
    assert triggers.classify_hop_error('local', kind='connection') == 'local_unavailable'
    assert triggers.classify_hop_error('local', kind='conn_reset') == 'local_unavailable'
    assert triggers.classify_hop_error('local', status_code=500, kind='http') is None
    assert triggers.classify_hop_error('local', kind='context_overflow') is None


def test_classify_hop_error_cloud_stays_429_only():
    assert triggers.classify_hop_error('cloud_free', kind='timeout') is None
    assert triggers.classify_hop_error('cloud_free', kind='abort') is None
    assert triggers.classify_hop_error('cloud_paid', status_code=500, kind='http') is None


def test_should_switch_hop_local_triggers_opt_in():
    assert triggers.should_switch_hop('local', status_code=429) is True
    assert triggers.should_switch_hop('local', kind='timeout') is False, 'дефолт — строгий 429-only'
    assert triggers.should_switch_hop('local', kind='timeout', local_triggers={'timeout'}) is True
    assert triggers.should_switch_hop('local', kind='abort', local_triggers=frozenset({'local_unavailable'})) is True
    assert triggers.should_switch_hop('cloud_free', kind='timeout', local_triggers={'timeout', 'local_unavailable'}) is False


def test_describe_trigger_r091():
    assert 'local_unavailable' in triggers.describe_trigger('local_unavailable')
    assert 'timeout' in triggers.describe_trigger('timeout')
