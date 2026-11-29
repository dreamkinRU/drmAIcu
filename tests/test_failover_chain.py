# -*- coding: utf-8 -*-
"""R-052 / LLM-ROUTER-03 (lane4 FAILOVER, issue #109): failover-цепочка local -> cloud free -> cloud paid.

Fake-провайдеры (429 / timeout / обрыв / 5xx): переключение ТОЛЬКО на 429; circuit breaker
(cooldown 60 с, max_hops 3); журнал переключений + OBS counters; consent на paid — opt-in.
Запуск: python -m pytest tests/test_failover_chain.py -q
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import obs as _obs  # noqa: E402
from core.router import failover as _fo  # noqa: E402
from core.router import triggers  # noqa: E402
from core.router.triggers import ProviderError  # noqa: E402

TEST_CATALOG = {
    'schema_version': 1,
    'providers': {
        'ollama': {'tier': 'local', 'models': [{'model': 'local-fast', 'free': True}]},
        'lmstudio': {'tier': 'local', 'models': [{'model': '', 'free': True}]},
        'groq': {'tier': 'cloud', 'models': [{'model': 'groq-free', 'free': True}, {'model': 'groq-paid', 'free': False}]},
        'openrouter': {'tier': 'cloud', 'models': [{'model': 'or-free', 'free': True}, {'model': 'or-paid', 'free': False}]},
    },
}


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    _obs.reset()
    monkeypatch.setattr(_fo, 'CONFIG_PATH', str(tmp_path / 'config.json'))
    monkeypatch.setattr(_fo, 'CONSENT_PATH', str(tmp_path / 'consent.json'))
    monkeypatch.setattr(_fo, 'JOURNAL_PATH', str(tmp_path / 'journal.jsonl'))
    monkeypatch.setattr(_fo, 'ROUTER_DIR', str(tmp_path))
    yield tmp_path


def make_router(now=None):
    # Детерминированный chain: без matrix-lookup (он зависит от локального окружения/каталога)
    _fo._matrix_lookup = lambda task=None: None
    _fo._matrix_record_result = lambda *a, **k: None
    return _fo.FailoverRouter(config={'cooldown_sec': 60, 'max_hops': 3}, catalog=TEST_CATALOG, now=now)


def script_call(steps):
    """Fake provider: steps — dicts {status|kind, message, headers, text}; дальше — 200 ok."""
    state = {'i': 0}

    def call(hop, task):
        i = state['i']
        state['i'] = i + 1
        step = steps[i] if i < len(steps) else {'status': 200, 'text': 'ok'}
        kind = str(step.get('kind') or '')
        if kind == 'timeout':
            raise ProviderError('simulated timeout', kind='timeout')
        if kind in ('abort', 'connection'):
            raise ProviderError('connection reset by peer', kind='abort')
        if kind == 'context_overflow':
            raise ProviderError('context length exceeded', kind='context_overflow')
        status = step.get('status', 200)
        if int(status) >= 400:
            raise ProviderError(step.get('message') or ('HTTP %s' % status), status_code=int(status),
                                kind='http', headers=step.get('headers') or {})
        return step.get('text') or 'ok'

    return call


def generic_boom_call(hop, task):
    raise ConnectionError('connection refused')


# --- цепочка ---------------------------------------------------------------

def test_chain_order_local_first_then_cloud_free_paid_excluded_without_consent():
    r = make_router()
    chain, excluded, _ = r.build_chain({'kind': 'code'})
    tiers = [h['tier'] for h in chain]
    assert tiers == ['local', 'local', 'cloud_free', 'cloud_free']
    assert chain[0]['provider'] == 'ollama' and chain[0]['model'] == 'local-fast'
    assert all(h['tier'] != 'cloud_paid' for h in chain)
    assert {h['model'] for h in excluded} == {'groq-paid', 'or-paid'}
    assert any('opt-in' in h['reason'] for h in excluded)


def test_chain_includes_paid_only_with_opt_in_consent():
    r = make_router()
    _fo.set_consent(True, 'test opt-in')
    chain, excluded, _ = r.build_chain({})
    assert any(h['tier'] == 'cloud_paid' for h in chain)
    assert excluded == []
    assert _fo.get_consent()['enabled'] is True


def test_local_default_model_hop_allowed():
    r = make_router()
    chain, _, _ = r.build_chain({})
    assert any(h['provider'] == 'lmstudio' and h['model'] == '' for h in chain)


# --- run: 429 -> switch ------------------------------------------------------

def test_run_ok_on_first_hop_no_switch():
    r = make_router()
    res = r.run({'q': 'hi'}, call=script_call([{'status': 200, 'text': 'answer'}]))
    assert res['success'] is True and res['hops_used'] == 1
    assert res['hop']['provider'] == 'ollama'
    assert res['result'] == 'answer'
    assert len(res['attempts']) == 1 and res['attempts'][0]['trigger'] is None
    snap = _obs.snapshot_metrics()
    assert snap['counters'].get('router.hops:ok=1,provider=ollama,tier=local') == 1
    assert not any(k.startswith('router.switches') for k in snap['counters'])
    jr = _fo.journal_read()
    assert any(j['kind'] == 'hop_ok' for j in jr)


def test_run_429_switches_to_next_hop_and_trips_breaker():
    r = make_router()
    res = r.run({'q': 'hi'}, call=script_call([
        {'status': 429, 'message': 'rate limit exceeded', 'headers': {'Retry-After': '30', 'X-RateLimit-Remaining': '0'}},
        {'status': 200, 'text': 'cloud answer'},
    ]))
    assert res['success'] is True
    assert res['hops_used'] == 2
    assert res['hop']['provider'] == 'lmstudio' or res['hop']['tier'] == 'local'
    assert res['attempts'][0]['trigger'] == 'quota_429'
    assert res['attempts'][0]['status_code'] == 429
    assert res['attempts'][0]['rate_limit']['retry_after_sec'] == 30
    key0 = _fo.CircuitBreaker.key(res['attempts'][0]['hop'])
    assert r.breaker.state(res['attempts'][0]['hop']) == 'open'
    snap = _obs.snapshot_metrics()
    assert snap['counters'].get('router.switches:provider=ollama,tier=local') == 1
    assert snap['counters'].get('router.breaker.trips:provider=ollama') == 1
    kinds = [j['kind'] for j in _fo.journal_read()]
    assert 'switch' in kinds
    sw = next(j for j in _fo.journal_read() if j['kind'] == 'switch')
    assert sw['trigger'] == 'quota_429' and sw['from'].startswith('ollama:') and sw['to']


def test_run_all_429_exhausts_after_max_hops():
    r = make_router()
    res = r.run({'q': 'hi'}, call=script_call([{'status': 429}] * 10))
    assert res['success'] is False and res['exhausted'] is True
    assert res['hops_used'] == 3
    assert len(res['attempts']) == 3
    assert all(a['trigger'] == 'quota_429' for a in res['attempts'])
    assert any(j['kind'] == 'exhausted' for j in _fo.journal_read())


# --- run: НЕ-429 -> переключения нет (строго 429-only) -----------------------

@pytest.mark.parametrize('step', [
    {'kind': 'timeout', 'message': 'read timeout'},
    {'kind': 'abort', 'message': 'connection reset'},
    {'kind': 'context_overflow', 'message': 'context overflow'},
    {'status': 500, 'message': 'internal error'},
    {'status': 503, 'message': 'unavailable'},
    {'status': 401, 'message': 'unauthorized'},
])
def test_run_non_429_never_switches(step):
    r = make_router()
    res = r.run({'q': 'hi'}, call=script_call([step, {'status': 200, 'text': 'must not be reached'}]))
    assert res['success'] is False
    assert res['trigger'] is None
    assert len(res['attempts']) == 1, 'не-429 ошибка не должна вызывать переключение (ADR-12 §12.1)'
    assert r.breaker.snapshot() == {}, 'breaker не должен открываться на не-429'
    snap = _obs.snapshot_metrics()
    assert not any(k.startswith('router.switches') for k in snap['counters'])
    assert any(k.startswith('router.non_trigger_failures') for k in snap['counters'])
    assert any(j['kind'] == 'no_switch' for j in _fo.journal_read())


def test_run_generic_exception_is_abort_no_switch():
    r = make_router()
    res = r.run({'q': 'hi'}, call=generic_boom_call)
    assert res['success'] is False and res['kind'] == 'abort' and res['trigger'] is None
    assert len(res['attempts']) == 1


# --- circuit breaker cooldown --------------------------------------------------

def test_breaker_open_skips_hop_within_cooldown_then_allows_after():
    now = [1000.0]
    r = make_router(now=lambda: now[0])
    res = r.run({'q': 'a'}, call=script_call([{'status': 429}, {'status': 200, 'text': 'second'}]))
    assert res['success'] is True and res['hops_used'] == 2
    first = res['attempts'][0]['hop']
    assert r.breaker.state(first) == 'open'
    now[0] = 1000.0 + 30  # < cooldown 60
    res2 = r.run({'q': 'b'}, call=script_call([{'status': 200, 'text': 'x'}]))
    assert res2['attempts'][0].get('skipped') == 'breaker_open'
    assert any(j['kind'] == 'skip_breaker' for j in _fo.journal_read())
    now[0] = 1000.0 + 61  # cooldown прошёл
    res3 = r.run({'q': 'c'}, call=script_call([{'status': 200, 'text': 'back'}]))
    assert res3['success'] is True and res3['attempts'][0]['hop'] == first
    assert res3['attempts'][0].get('skipped') is None


def test_max_hops_respected():
    r = make_router()
    r._cfg['max_hops'] = 2
    res = r.run({'q': 'hi'}, call=script_call([{'status': 429}] * 10))
    assert res['hops_used'] == 2 and len(res['attempts']) == 2


# --- explain (R-053 приёмка) ----------------------------------------------------

def test_explain_shows_where_and_why():
    r = make_router()
    e = r.explain({'kind': 'code', 'prompt': 'test'}, correlation_id='cid-1')
    assert e['policy']['switch_trigger'] == 'quota_429_only'
    assert e['policy']['switch_triggers'] == ['quota_429']
    assert e['policy']['cooldown_sec'] == 60 and e['policy']['max_hops'] == 3
    assert e['first_hop']['provider'] == 'ollama'
    assert e['chain'][0]['tier'] == 'local' and 'local-first' in e['chain'][0]['reason']
    assert any(h['tier'] == 'cloud_free' for h in e['chain'])
    assert e['excluded'] and all(h['tier'] == 'cloud_paid' for h in e['excluded'])
    assert 'opt-in' in e['excluded'][0]['reason']
    assert e['correlation_id'] == 'cid-1'
    assert all('breaker' in h and 'quota' in h for h in e['chain'])


# --- store: consent/config/journal/redaction ------------------------------------

def test_consent_default_off_and_persisted():
    assert _fo.get_consent()['enabled'] is False
    c = _fo.set_consent(True, 'ui opt-in', correlation_id='c1')
    assert c['enabled'] is True and _fo.get_consent()['enabled'] is True
    with open(_fo.CONSENT_PATH, 'r', encoding='utf-8') as f:
        raw = json.load(f)
    assert raw['enabled'] is True
    assert _fo.load_config()['paid_opt_in'] is True
    assert any(j['kind'] == 'consent' and j['paid_enabled'] is True for j in _fo.journal_read())


def test_save_config_whitelist_only():
    cfg = _fo.save_config({'cooldown_sec': 5, 'max_hops': 2, 'evil': 'nope'})
    assert cfg['cooldown_sec'] == 5 and cfg['max_hops'] == 2
    assert 'evil' not in cfg
    with open(_fo.CONFIG_PATH, 'r', encoding='utf-8') as f:
        raw = json.load(f)
    assert 'evil' not in raw


def test_journal_redaction_of_secrets():
    _fo.journal_append({'kind': 'switch', 'api_key': 'sk-secret-123', 'note': 'token: abcdef',
                        'nested': {'password': 'x', 'ok': 1}})
    rows = _fo.journal_read()
    assert rows[-1]['api_key'] == '***'
    assert rows[-1]['nested']['password'] == '***'
    assert rows[-1]['nested']['ok'] == 1
    assert 'abcdef' not in json.dumps(rows)


def test_redact_obj():
    out = _fo.redact_obj({'Authorization': 'Bearer abc', 'x': 'token=zzz', 'n': 5, 'l': ['secret=1']})
    assert out['Authorization'] == '***' and out['n'] == 5
    assert 'zzz' not in json.dumps(out) and 'abc' not in json.dumps(out)


def test_guarded_base_url_ssrf():
    ok, why = _fo.guarded_base_url('https://api.groq.com/openai/v1')
    assert ok is True, why
    ok2, why2 = _fo.guarded_base_url('http://169.254.169.254/latest/meta-data')
    assert ok2 is False and 'link-local' in why2


def test_resolve_api_key_env_only():
    import os
    os.environ['DRMAICU_GROQ_API_KEY'] = 'test-key-zzz'
    try:
        assert _fo.resolve_api_key('groq') == 'test-key-zzz'
    finally:
        del os.environ['DRMAICU_GROQ_API_KEY']
    assert _fo.resolve_api_key('groq') == ''


def test_status_snapshot():
    r = make_router()
    s = r.status(correlation_id='s1')
    assert s['policy']['switch_trigger'] == 'quota_429_only'
    assert s['consent']['enabled'] is False
    assert len(s['chain']) == 4 and s['breakers'] == {}
    assert set(s['quota'].keys()) == {h['provider'] for h in s['chain']}


# --- R-091 (lane20 FALLBACK-CHAIN, issue #145): авто-цепочка local -> cloud-A -> cloud-B ---

def make_router_r091(probe=None, **cfg_over):
    cfg = {'cooldown_sec': 60, 'max_hops': 3}
    cfg.update(cfg_over)
    _fo._matrix_lookup = lambda task=None: None
    _fo._matrix_record_result = lambda *a, **k: None
    return _fo.FailoverRouter(config=cfg, catalog=TEST_CATALOG, probe=probe)


def test_r091_allow_cloud_false_in_task_excludes_cloud_from_chain():
    r = make_router()
    chain, excluded, _ = r.build_chain({'allow_cloud': False})
    assert chain and all(h['tier'] == 'local' for h in chain)
    assert {h['provider'] for h in chain} == {'ollama', 'lmstudio'}
    assert excluded and all(h['tier'] != 'local' for h in excluded)
    assert any('ADR-09' in h['reason'] for h in excluded)


def test_r091_allow_cloud_false_run_never_touches_cloud():
    r = make_router()
    res = r.run({'q': 'x', 'allow_cloud': False}, call=script_call([{'status': 429}] * 10))
    assert res['success'] is False and res['exhausted'] is True
    assert res['chain_len'] == 2 and res['hops_used'] == 2
    assert {a['hop']['provider'] for a in res['attempts']} == {'ollama', 'lmstudio'}


def test_r091_allow_cloud_false_via_config_json():
    _fo.save_config({'allow_cloud': False})
    r = make_router()
    chain, excluded, _ = r.build_chain({})
    assert all(h['tier'] == 'local' for h in chain)
    assert _fo.load_config()['allow_cloud'] is False
    _fo.save_config({'allow_cloud': True})
    chain2, _, _ = r.build_chain({})
    assert any(h['tier'] == 'cloud_free' for h in chain2)


def test_r091_allow_cloud_from_settings_json_and_task_priority(monkeypatch, tmp_path):
    sp = tmp_path / 'settings.json'
    sp.write_text(json.dumps({'allow_cloud': False}), encoding='utf-8')
    monkeypatch.setattr(_fo, 'SETTINGS_PATH', str(sp))
    r = make_router()
    chain, _, _ = r.build_chain({})
    assert all(h['tier'] == 'local' for h in chain), 'ADR-09: без opt-in цепочка не участвует в cloud'
    chain2, _, _ = r.build_chain({'allow_cloud': True})
    assert any(h['tier'] == 'cloud_free' for h in chain2), 'task.allow_cloud имеет приоритет над settings.json'


def test_r091_local_timeout_switches_when_enabled():
    r = make_router_r091(local_switch_triggers=['timeout'])
    res = r.run({'q': 'x'}, call=script_call([{'kind': 'timeout'}, {'status': 200, 'text': 'lmstudio ok'}]))
    assert res['success'] is True and res['hops_used'] == 2
    assert res['attempts'][0]['trigger'] == 'timeout'
    assert r.breaker.state(res['attempts'][0]['hop']) == 'open'
    snap = _obs.snapshot_metrics()
    assert snap['counters'].get('router.local_switches:provider=ollama,trigger=timeout') == 1
    sw = next(j for j in _fo.journal_read() if j['kind'] == 'switch')
    assert sw['trigger'] == 'timeout' and sw['from'].startswith('ollama:')


def test_r091_local_unavailable_switches_when_enabled():
    r = make_router_r091(local_switch_triggers=['local_unavailable', 'timeout'])
    res = r.run({'q': 'x'}, call=script_call([{'kind': 'abort'}, {'status': 200, 'text': 'next'}]))
    assert res['success'] is True and res['attempts'][0]['trigger'] == 'local_unavailable'
    assert _obs.snapshot_metrics()['counters'].get('router.local_switches:provider=ollama,trigger=local_unavailable') == 1


def test_r091_local_triggers_default_off_keeps_adr12():
    r = make_router()
    res = r.run({'q': 'x'}, call=script_call([{'kind': 'timeout'}, {'status': 200, 'text': 'no'}]))
    assert res['success'] is False and res['attempts'][0]['trigger'] is None
    assert not any(k.startswith('router.local_switches') for k in _obs.snapshot_metrics()['counters'])


def test_r091_cloud_timeout_never_switches_even_with_local_triggers():
    r = make_router_r091(local_switch_triggers=['timeout', 'local_unavailable'])
    res = r.run({'q': 'x'}, call=script_call([
        {'status': 429}, {'status': 429}, {'kind': 'timeout'}, {'status': 200, 'text': 'must not reach'}],
    ))
    # ollama 429 -> lmstudio 429 -> groq-free timeout: cloud — строго 429-only (ADR-12), no switch
    assert res['success'] is False and res['trigger'] is None
    assert len(res['attempts']) == 3 and res['attempts'][-1]['hop']['tier'] == 'cloud_free'
    assert res['attempts'][-1]['trigger'] is None
    assert not any(k.startswith('router.local_switches') for k in _obs.snapshot_metrics()['counters'])


def test_r091_health_check_skips_down_local_hop():
    r = make_router_r091(health_check=True, probe=lambda hop: {'ok': hop.get('provider') != 'ollama', 'latency_ms': 5})
    res = r.run({'q': 'x'}, call=script_call([{'status': 200, 'text': 'lmstudio answer'}]))
    assert res['success'] is True and res['hops_used'] == 1
    assert res['attempts'][0]['skipped'] == 'health_down'
    assert res['hop']['provider'] == 'lmstudio'
    snap = _obs.snapshot_metrics()
    assert snap['counters'].get('router.health.skipped:provider=ollama,tier=local') == 1
    assert any(j['kind'] == 'skip_health' and j['hop'].startswith('ollama:') for j in _fo.journal_read())
    assert r.breaker.snapshot() == {}


def test_r091_health_check_fail_open_when_local_ok():
    r = make_router_r091(health_check=True, probe=lambda hop: {'ok': True, 'latency_ms': 2})
    res = r.run({'q': 'x'}, call=script_call([{'status': 200, 'text': 'ollama answer'}]))
    assert res['success'] is True and res['hop']['provider'] == 'ollama'
    assert res['attempts'][0].get('skipped') is None


def test_r091_chain_order_policy_reorders_chain():
    r = make_router_r091(chain_order=['groq', 'ollama'])
    chain, _, _ = r.build_chain({})
    provs = [h['provider'] for h in chain]
    assert provs[:2] == ['groq', 'ollama']
    assert provs[2:] == ['lmstudio', 'openrouter']


def test_r091_explain_and_status_expose_policy():
    r = make_router_r091(local_switch_triggers=['timeout'], health_check=True, chain_order=['groq'])
    e = r.explain({'kind': 'chat'}, correlation_id='cid-r091')
    pol = e['policy']
    assert pol['switch_trigger'] == 'quota_429_only' and pol['switch_triggers'] == ['quota_429']
    assert pol['local_switch_triggers'] == ['timeout']
    assert pol['all_switch_triggers'] == ['local_unavailable', 'quota_429', 'timeout']
    assert pol['allow_cloud'] is True and pol['health_check'] is True and pol['chain_order'] == ['groq']
    assert e['allow_cloud'] is True
    e2 = r.explain({'allow_cloud': False})
    assert e2['allow_cloud'] is False
    assert all(h['tier'] == 'local' for h in e2['chain'])
    assert e2['excluded'] and all('ADR-09' in h['reason'] for h in e2['excluded'])
    s = r.status(correlation_id='s-r091')
    assert s['policy']['allow_cloud'] is True
    assert s['policy']['local_switch_triggers'] == ['timeout']
    assert s['policy']['all_switch_triggers'] == ['local_unavailable', 'quota_429', 'timeout']


def test_r091_save_config_whitelists_r091_keys():
    cfg = _fo.save_config({'allow_cloud': False, 'local_switch_triggers': ['timeout', 'bogus'],
                           'chain_order': ['groq'], 'health_check': True, 'evil': 1})
    assert cfg['allow_cloud'] is False
    assert cfg['local_switch_triggers'] == ['timeout']
    assert cfg['chain_order'] == ['groq'] and cfg['health_check'] is True
    assert 'evil' not in cfg
