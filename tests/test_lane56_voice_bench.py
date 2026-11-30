# -*- coding: utf-8 -*-
"""lane56 WAVE-9 (issue #205, ROADMAP_CONSOLIDATED §9.4 R-177 VOICE-QUALITY): тесты core/voice/bench.py + REST /api/voice/bench/*.

- фразы: data/voice/bench/ru_phrases.json в git (~50 RU reference-фраз, schema_version=1);
- WER считается корректно (unit: нормализация регистра/пунктуации + edit-distance, агрегация по фразам через fake asr_fn);
- p95 считается корректно (детерминированные задержки fake tts/asr, сверка с core.voice.tts.percentile);
- превышение порога (WER > 0.06 / p95 > 800 ms) → alerts в entry + gauges voice.bench.* → алерт R-123 (check_alerts, GET /api/obs/alerts);
- таймаут/ошибка TTS → fail-метрика (p95 = timeout, errors++, alert);
- fail-closed: нет локальных моделей → local_model_missing, status UNAVAILABLE, bench не падает (REST 503);
- история data/voice/bench/history.json — envelope (owner core/voice/bench, schema_version=1), cap, fail-closed unknown schema;
- REST: GET /api/voice/bench 200 без Origin (read-only); POST /api/voice/bench/run без Origin → 403, с loopback-Origin → 200/400/503.

Запуск: python -m pytest tests/test_lane56_voice_bench.py -q
"""
import json
import os
import shutil
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from api import ALL_ROUTERS  # noqa: E402
from api.shared import local_origin_guard  # noqa: E402
from core import alerts as _alerts  # noqa: E402
from core import obs as _obs  # noqa: E402
from core.plugins.routes import plugin_router  # noqa: E402
from core.voice import bench as _bench  # noqa: E402
from core.voice import local_models as _lm  # noqa: E402
from core.voice import store as _store  # noqa: E402
from core.voice import tts as _tts  # noqa: E402
from guards import storage_envelope  # noqa: E402

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    _obs.reset()
    monkeypatch.setattr(_store, 'VOICE_DIR', str(tmp_path))
    src = os.path.join(BASE, 'data', 'voice', 'bench', 'ru_phrases.json')
    dst_dir = os.path.join(str(tmp_path), 'bench')
    os.makedirs(dst_dir, exist_ok=True)
    shutil.copy(src, os.path.join(dst_dir, 'ru_phrases.json'))
    yield tmp_path
    _obs.reset()


def _install_asr(tmp_path, tier):
    info = next(e for e in _lm.catalog_entries('asr', str(tmp_path)) if e['id'] == tier)
    d = os.path.join(str(tmp_path), 'models', 'asr', info['file'])
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, 'model.bin'), 'wb') as f:
        f.write(b'\x00' * 16)
    return d


def _install_tts(tmp_path, voice_id):
    info = next(e for e in _lm.catalog_entries('tts', str(tmp_path)) if e['id'] == voice_id)
    p = os.path.join(str(tmp_path), 'models', 'tts', info['file'])
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'wb') as f:
        f.write(b'ONNX')
    with open(p + '.json', 'wb') as f:
        f.write(b'{}')
    return p


def _install_models(tmp_path, tier='medium', voice='ru-RU-dmitri-medium'):
    _install_asr(tmp_path, tier)
    _install_tts(tmp_path, voice)


def _good_tts(text, voice=None):
    return text.encode('utf-8'), 100.0


def _good_asr(audio, tier):
    return audio.decode('utf-8'), 50.0


def _bad_asr(audio, tier):
    return 'zzz zzz zzz', 50.0


def _slow_tts(text, voice=None):
    return b'wav', 5000.0


# ---------------------------------------------------------------- phrases / WER / p95 unit

def test_phrases_file_in_git():
    path = os.path.join(BASE, 'data', 'voice', 'bench', 'ru_phrases.json')
    raw = json.loads(open(path, encoding='utf-8').read())
    assert raw['schema_version'] == 1
    phrases = raw['phrases']
    assert len(phrases) >= 50, len(phrases)
    ids = [p['id'] for p in phrases]
    assert len(set(ids)) == len(ids)
    assert all(p['text'].strip() for p in phrases)
    loaded = _bench.load_phrases(os.path.join(BASE, 'data', 'voice'))
    assert len(loaded) == len(phrases)
    fallback = _bench.load_phrases('/nonexistent-dir-xyz')
    assert len(fallback) == len(_bench.DEFAULT_PHRASES) and fallback[0]['text']


def test_wer_unit():
    assert _bench.wer('Привет, мир!', 'привет мир') == 0.0  # регистр/пунктуация нормализуются
    assert _bench.wer('раз два три четыре', 'раз два три пять') == 0.25  # 1 замена из 4 слов
    assert _bench.wer('раз два три четыре', 'раз два три четыре раз два') == 0.5  # 2 вставки, N=4 слова reference
    assert _bench.wer('', '') == 0.0
    assert _bench.wer('слово', '') == 1.0
    assert _bench.wer('', 'слово') == 1.0


def test_run_bench_ok_fake_deterministic(env):
    _install_models(env)
    entry = _bench.run_bench(asr_fn=_good_asr, tts_fn=_good_tts, base_dir=str(env))
    assert entry['ok'] is True and entry['status'] == 'ok' and entry['alerts'] == []
    assert entry['asr']['medium']['wer'] == 0.0 and entry['asr']['medium']['wer_ok'] is True
    assert entry['asr']['medium']['n'] == entry['phrases'] >= 50
    assert entry['tts']['p95_ms'] == 100.0 and entry['tts']['p95_ok'] is True and entry['tts']['errors'] == 0
    # история: envelope + запись
    raw = json.loads(open(_bench.history_path(str(env)), encoding='utf-8').read())
    assert raw['owner'] == 'core/voice/bench' and raw['schema_version'] == 1 and len(raw['data']['history']) == 1
    assert raw['data']['history'][0]['ok'] is True
    # OBS-01 метрики
    snap = _obs.snapshot_metrics()
    assert snap['counters'].get('voice.bench.runs:result=ok') == 1
    assert snap['gauges'].get('voice.bench.asr_wer') == 0.0
    assert snap['gauges'].get('voice.bench.tts_p95_ms') == 100.0
    assert any(e['kind'] == 'voice.bench.run' for e in _obs.query(limit=100))


def test_p95_counts(env):
    _install_models(env)
    state = {'n': 0}

    def tts_ms(text, voice=None):
        state['n'] += 1
        return b'wav', float(25 * state['n'])  # 25, 50, 75, ...

    entry = _bench.run_bench(asr_fn=_good_asr, tts_fn=tts_ms, limit=20, base_dir=str(env))
    expected = _tts.percentile([25.0 * n for n in range(1, 21)], 95)
    assert entry['tts']['p95_ms'] == expected and expected is not None and expected > 400
    assert entry['tts']['p50_ms'] == _tts.percentile([25.0 * n for n in range(1, 21)], 50)
    assert entry['asr']['medium']['ms_p95'] == 50.0


# ---------------------------------------------------------------- thresholds -> alerts (R-123)

def test_threshold_breach_alert(env):
    _install_models(env)
    entry = _bench.run_bench(asr_fn=_bad_asr, tts_fn=_slow_tts, base_dir=str(env))
    assert entry['ok'] is False
    kinds = [a.split(':')[0] for a in entry['alerts']]
    assert 'asr_wer' in kinds and 'tts_p95_ms' in kinds
    assert entry['asr']['medium']['wer'] == 1.0 and entry['asr']['medium']['wer_ok'] is False
    assert entry['tts']['p95_ms'] == 5000.0 and entry['tts']['p95_ok'] is False
    snap = _obs.snapshot_metrics()
    assert snap['gauges']['voice.bench.asr_wer'] == 1.0
    assert snap['gauges']['voice.bench.tts_p95_ms'] == 5000.0
    assert snap['counters'].get('voice.bench.runs:result=fail') == 1
    assert snap['counters'].get('voice.bench.alerts:kind=asr_wer') == 1
    assert snap['counters'].get('voice.bench.alerts:kind=tts_p95_ms') == 1
    # R-123: правила по метрикам → активные алерты
    rules = [
        {'name': 'voice-bench-wer', 'metric': 'voice.bench.asr_wer', 'op': 'gt', 'threshold': 0.06, 'severity': 'critical'},
        {'name': 'voice-bench-tts', 'metric': 'voice.bench.tts_p95_ms', 'op': 'gt', 'threshold': 800, 'severity': 'warn'},
    ]
    assert _alerts.save_rules(rules, base=str(env))['success'] is True
    res = _alerts.check_alerts(base=str(env))
    assert res['ok'] is True
    metrics = {a['metric'] for a in res['active']}
    assert {'voice.bench.asr_wer', 'voice.bench.tts_p95_ms'} <= metrics
    sev = {a['metric']: a['severity'] for a in res['active']}
    assert sev['voice.bench.asr_wer'] == 'critical'


def test_tts_timeout_fail_metric(env):
    _install_models(env)
    entry = _bench.run_bench(asr_fn=_good_asr, tts_fn=_slow_tts, tts_timeout_sec=0.05, base_dir=str(env))
    # все синтезы > таймаута → fail-метрика: p95 = timeout (50 ms)... но порог 800 → ок по p95, но errors > 0 → fail
    assert entry['tts']['errors'] == entry['phrases']
    assert entry['tts']['p95_ok'] is False
    assert any(a.startswith('tts_p95_ms') for a in entry['alerts'])
    assert entry['asr']['medium']['errors'] == entry['phrases']  # нет audio → ошибки ASR
    assert entry['ok'] is False

    def boom(text, voice=None):
        raise RuntimeError('tts exploded')

    entry2 = _bench.run_bench(asr_fn=_good_asr, tts_fn=boom, base_dir=str(env))
    assert entry2['tts']['errors'] == entry2['phrases'] and entry2['ok'] is False


# ---------------------------------------------------------------- fail-closed / history envelope

def test_missing_models_fail_closed(env):
    st = _bench.status(base_dir=str(env))
    assert st['status'] == 'unavailable' and st['code'] == 'local_model_missing'
    entry = _bench.run_bench(base_dir=str(env))  # не падает
    assert entry['ok'] is False and entry['code'] == 'local_model_missing' and entry['status'] == 'unavailable'
    hist, err = _bench.list_history(base_dir=str(env))
    assert err == '' and hist[0]['code'] == 'local_model_missing'
    assert _obs.snapshot_metrics()['counters'].get('voice.bench.runs:result=unavailable') == 1
    assert _bench.run_bench(tier='mega', base_dir=str(env))['code'] == 'unknown_tier'


def test_history_envelope_cap_failclosed(env):
    for i in range(_bench.HISTORY_CAP + 10):
        assert _bench.record_history({'ts': 't%d' % i, 'ok': True}, base_dir=str(env)) is True
    raw = json.loads(open(_bench.history_path(str(env)), encoding='utf-8').read())
    assert raw['owner'] == 'core/voice/bench' and raw['schema_version'] == 1
    assert len(raw['data']['history']) == _bench.HISTORY_CAP
    # fail-closed на unknown schema: запись отклоняется, файл не затирается
    with open(_bench.history_path(str(env)), 'w', encoding='utf-8') as f:
        json.dump(storage_envelope('core/voice/bench', {'history': []}, schema_version=99), f)
    assert _bench.record_history({'ts': 'tX', 'ok': True}, base_dir=str(env)) is False
    raw = json.loads(open(_bench.history_path(str(env)), encoding='utf-8').read())
    assert raw['schema_version'] == 99
    _hist, err = _bench.list_history(base_dir=str(env))
    assert 'UNKNOWN_SCHEMA' in err


# ---------------------------------------------------------------- e2e REST

class _LoopbackClient:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            scope = dict(scope)
            scope['client'] = ('127.0.0.1', 50000)
        await self.asgi_app(scope, receive, send)


def _client():
    app = FastAPI(title='drmAIcu lane56 voice bench e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    return TestClient(_LoopbackClient(app), base_url='http://localhost:8080')


def test_voice_bench_api_e2e(env, monkeypatch):
    c = _client()
    # read-only GET — без Origin, 200
    r = c.get('/api/voice/bench')
    assert r.status_code == 200 and r.json()['success'] is True
    body = r.json()
    assert body['phrases_count'] >= 50 and body['thresholds'] == {'asr_wer': 0.06, 'tts_p95_ms': 800.0}
    assert body['status'] == 'unavailable' and body['code'] == 'local_model_missing'  # нет моделей в tmp
    assert body['history'] == [] and body['latest'] is None

    # POST без Origin → 403 origin_required (глобальный guard)
    r = c.post('/api/voice/bench/run', json={})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'

    # POST с loopback-Origin, но нет моделей → 503 local_model_missing (fail-closed, не падает)
    r = c.post('/api/voice/bench/run', json={}, headers=GOOD_ORIGIN)
    assert r.status_code == 503 and r.json()['code'] == 'local_model_missing' and r.json()['status'] == 'unavailable'

    # unknown tier → 400
    r = c.post('/api/voice/bench/run', json={'tier': 'mega'}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['code'] == 'unknown_tier'

    # fake deterministic модели (CI: только пайплайн и пороги) → 200 ok
    _install_models(env)
    monkeypatch.setattr(_bench, '_default_asr_fn', lambda audio, tier, base_dir=None: _good_asr(audio, tier))
    monkeypatch.setattr(_bench, '_default_tts_fn', lambda text, voice=None, base_dir=None: _good_tts(text, voice))
    r = c.post('/api/voice/bench/run', json={}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True, r.text
    entry = r.json()['entry']
    assert entry['ok'] is True and entry['asr']['medium']['wer'] == 0.0 and entry['tts']['p95_ok'] is True
    r = c.get('/api/voice/bench')
    assert r.status_code == 200
    body = r.json()
    assert body['status'] == 'ok' and body['latest']['ok'] is True and len(body['history']) == 2

    # превышение порога → алерт в /api/obs/alerts (R-123)
    monkeypatch.setenv('DRMAICU_BASE', str(env))
    assert _alerts.save_rules([
        {'name': 'voice-bench-wer', 'metric': 'voice.bench.asr_wer', 'op': 'gt', 'threshold': 0.06, 'severity': 'critical'},
    ])['success'] is True
    monkeypatch.setattr(_bench, '_default_asr_fn', lambda audio, tier, base_dir=None: _bad_asr(audio, tier))
    monkeypatch.setattr(_bench, '_default_tts_fn', lambda text, voice=None, base_dir=None: _slow_tts(text, voice))
    r = c.post('/api/voice/bench/run', json={}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is False
    assert r.json()['entry']['alerts']
    r = c.get('/api/obs/alerts')
    assert r.status_code == 200 and r.json()['success'] is True
    active = {a['metric']: a for a in r.json()['active']}
    assert 'voice.bench.asr_wer' in active and active['voice.bench.asr_wer']['severity'] == 'critical'
    assert active['voice.bench.asr_wer']['value'] == 1.0
    # отчёт в /api/voice/bench видит все записи истории (unavailable + ok + fail)
    r = c.get('/api/voice/bench')
    assert len(r.json()['history']) == 3 and r.json()['latest']['ok'] is False
