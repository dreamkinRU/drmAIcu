# -*- coding: utf-8 -*-
"""core.models.bench — lane28 MODEL-MGMT (issue #158): R-097 (LOCAL-03) бенчмарки локальных моделей.

tok/s + TTFT на ДЕТЕРМИНИРОВАННЫХ fixtures (temperature=0, фиксированные prompt'ы) против локальных
серверов: Ollama `POST /api/chat` (NDJSON stream) и OpenAI-compatible `POST /v1/chat/completions` (SSE).

- Fixtures — источник в `data/models/bench/fixtures.json` (детерминированные, в git);
  fallback — встроенный DEFAULT_FIXTURES (если файла нет).
- История: `data/models/bench/history.json` — envelope STORAGE_CONTRACT §8.1 (owner 'core/models/bench',
  schema_version=1, atomic, fail closed на unknown schema, cap 200 записей). Runtime в .gitignore.
- Метрики OBS-01: событие `models.bench.run`, counter `models.bench.runs`, gauges
  `models.bench.ttft_sec.last` / `models.bench.tps.last` / `models.bench.tokens.last`.
- Безопасность: base_url — `guards.validate_url` (SSRF, loopback/private ок для локальных серверов);
  запуск — только по явному mutating-действию (origin-guard, SEC-01); в истории base_url redacted.

Модуль stdlib-only на import. Transport инъектируемый (tests): `transport(url, body_bytes, headers, timeout)`
→ итератор bytes-чанков ответа.
"""
import hashlib
import json
import os
import threading
import time
import urllib.request

from guards import atomic_write_json, load_json_storage, storage_envelope, storage_write_guard, validate_url
from core import obs

BENCH_SCHEMA_VERSION = 1
BENCH_OWNER = 'core/models/bench'
HISTORY_CAP = 200

DEFAULT_FIXTURES = [
    {'id': 'smoke', 'label': 'Smoke (deterministic)', 'prompt': 'Repeat exactly: OK', 'max_tokens': 16, 'temperature': 0.0},
    {'id': 'code', 'label': 'Code (deterministic)',
     'prompt': 'Write a Python function is_even(n) that returns True for even n. Reply with code only.',
     'max_tokens': 128, 'temperature': 0.0},
    {'id': 'summarize', 'label': 'Summarize (deterministic)',
     'prompt': 'Summarize in one sentence: The quick brown fox jumps over the lazy dog.',
     'max_tokens': 64, 'temperature': 0.0},
]


def _now_iso():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def default_data_dir():
    from core.models import manager as mm
    return mm.default_data_dir()


def fixtures_path(data_dir=None):
    return os.path.join(os.path.abspath(data_dir or default_data_dir()), 'bench', 'fixtures.json')


def load_fixtures(data_dir=None):
    """Детерминированные fixtures из data/models/bench/fixtures.json (read-only; fallback DEFAULT_FIXTURES)."""
    path = fixtures_path(data_dir)
    try:
        with open(path, 'r', encoding='utf-8') as f:
            raw = json.load(f)
        items = raw.get('fixtures') if isinstance(raw, dict) else None
        if isinstance(items, list) and items:
            out = []
            for it in items:
                if isinstance(it, dict) and it.get('id') and it.get('prompt'):
                    out.append({'id': str(it['id']), 'label': str(it.get('label') or it['id']),
                                'prompt': str(it['prompt']),
                                'max_tokens': int(it.get('max_tokens') or 64),
                                'temperature': float(it.get('temperature') if it.get('temperature') is not None else 0.0)})
            if out:
                return out
    except (OSError, ValueError):
        pass
    return [dict(f) for f in DEFAULT_FIXTURES]


def get_fixture(fixture_id, data_dir=None):
    fid = str(fixture_id or 'smoke')
    for f in load_fixtures(data_dir):
        if f['id'] == fid:
            return f
    return None


def _http_stream(url, body_bytes, headers=None, timeout=60.0):
    """POST url, отдаёт итератор bytes-чанков тела ответа. Каждый redirect-hop — validate_url."""
    ok, why = validate_url(url)
    if not ok:
        raise RuntimeError('URL отклонён SSRF-guard: %s' % why)
    req = urllib.request.Request(url, data=body_bytes,
                                 headers={'Content-Type': 'application/json', 'Accept': 'application/x-ndjson, text/event-stream, */*', **(headers or {})})

    class _VRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            ok2, why2 = validate_url(newurl)
            if not ok2:
                raise urllib.error.URLError('redirect отклонён SSRF-guard: %s' % why2)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    opener = urllib.request.build_opener(_VRedirect)
    resp = opener.open(req, timeout=timeout)
    try:
        while True:
            b = resp.read(64 * 1024)
            if not b:
                break
            yield b
    finally:
        resp.close()


def _parse_ollama_ndjson(chunks):
    """NDJSON-стрим ollama /api/chat: ttft — первый chunk с message.content; токены — непустые content."""
    t0 = time.perf_counter()
    ttft = None
    tokens = 0
    buf = b''
    done = False
    finish = ''
    for chunk in chunks:
        buf += chunk
        while b'\n' in buf:
            line, buf = buf.split(b'\n', 1)
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line.decode('utf-8', 'replace'))
            except ValueError:
                continue
            msg = obj.get('message') or {}
            content = msg.get('content') or ''
            if content and ttft is None:
                ttft = time.perf_counter() - t0
            if content:
                tokens += 1
            if obj.get('done'):
                done = True
                finish = str(obj.get('done_reason') or '')
    elapsed = time.perf_counter() - t0
    return {'ttft_sec': ttft, 'tokens': tokens, 'elapsed_sec': elapsed, 'done': done, 'finish_reason': finish}


def _parse_openai_sse(chunks):
    """SSE-стрим /v1/chat/completions: ttft — первый delta.content; токены — непустые delta.content."""
    t0 = time.perf_counter()
    ttft = None
    tokens = 0
    buf = b''
    done = False
    finish = ''
    for chunk in chunks:
        buf += chunk
        while b'\n' in buf:
            line, buf = buf.split(b'\n', 1)
            line = line.strip()
            if not line.startswith(b'data:'):
                continue
            payload = line[5:].strip()
            if payload == b'[DONE]':
                done = True
                continue
            try:
                obj = json.loads(payload.decode('utf-8', 'replace'))
            except ValueError:
                continue
            choices = obj.get('choices') or []
            if choices:
                delta = choices[0].get('delta') or {}
                content = delta.get('content') or ''
                if content and ttft is None:
                    ttft = time.perf_counter() - t0
                if content:
                    tokens += 1
                fr = choices[0].get('finish_reason')
                if fr:
                    finish = str(fr)
    elapsed = time.perf_counter() - t0
    return {'ttft_sec': ttft, 'tokens': tokens, 'elapsed_sec': elapsed, 'done': done, 'finish_reason': finish}


def run_bench(provider, model, base_url=None, fixture_id='smoke', max_tokens=None, timeout=60.0,
              transport=None, cfg=None, data_dir=None):
    """R-097: прогон бенчмарка. Возвращает запись результата (и пишет в history + OBS-01).

    provider: ollama|lmstudio|bionic|strata (стиль из providers_profile); base_url — явный (validate_url)
    или из cfg. transport — инъекция для tests: (url, body_bytes, headers, timeout) → итератор bytes."""
    from core import providers_profile as pp
    prov = str(provider or 'ollama').strip().lower()
    model = str(model or '').strip()
    if not model:
        return {'ok': False, 'error': 'model required'}
    p = pp.profile_of(prov)
    if p is None or p['kind'] != 'local':
        return {'ok': False, 'error': 'unknown local provider: %r' % provider}
    base = str(base_url or '').strip() or pp.resolve_base_url(cfg or {}, prov)
    ok, why = validate_url(base)
    if not ok:
        return {'ok': False, 'error': 'URL отклонён SSRF-guard: %s' % why}
    fixture = get_fixture(fixture_id, data_dir) or get_fixture('smoke', data_dir)
    num_predict = int(max_tokens or fixture['max_tokens'])
    num_predict = max(1, min(num_predict, fixture['max_tokens']))
    try:
        timeout = max(5.0, min(float(timeout), 600.0))
    except (TypeError, ValueError):
        timeout = 60.0
    prompt = fixture['prompt']
    msg = [{'role': 'user', 'content': prompt}]
    style = p.get('health_style') or 'tags'
    if style == 'tags':
        url = base.rstrip('/') + '/api/chat'
        payload = {'model': model, 'messages': msg, 'stream': True,
                   'options': {'num_predict': num_predict, 'temperature': fixture.get('temperature', 0.0)}}
        parser = _parse_ollama_ndjson
    else:
        url = base.rstrip('/') + '/v1/chat/completions'
        payload = {'model': model, 'messages': msg, 'stream': True,
                   'max_tokens': num_predict, 'temperature': fixture.get('temperature', 0.0)}
        parser = _parse_openai_sse
    body = json.dumps(payload).encode('utf-8')
    stream = transport or _http_stream
    entry = {'ts': _now_iso(), 'provider': prov, 'model': model, 'fixture_id': fixture['id'],
             'prompt_sha256': hashlib.sha256(prompt.encode('utf-8')).hexdigest()[:16],
             'base_url': obs._redact(base), 'ok': False, 'ttft_sec': None, 'elapsed_sec': None,
             'tokens': 0, 'tps': None, 'finish_reason': '', 'error': ''}
    try:
        res = parser(stream(url, body, None, timeout))
        entry.update({'ok': bool(res['tokens'] > 0), 'ttft_sec': (round(res['ttft_sec'], 3) if res['ttft_sec'] is not None else None),
                      'elapsed_sec': round(res['elapsed_sec'], 3), 'tokens': res['tokens'],
                      'finish_reason': res['finish_reason']})
        gen = res['elapsed_sec'] - (res['ttft_sec'] or 0.0)
        entry['tps'] = round(res['tokens'] / gen, 2) if gen > 0 else (round(res['tokens'] / res['elapsed_sec'], 2) if res['elapsed_sec'] > 0 else None)
        if not entry['ok']:
            entry['error'] = 'no tokens streamed (done=%s)' % res['done']
    except Exception as e:
        entry['error'] = obs._redact('%s: %s' % (type(e).__name__, str(e)[:200]))
    record_history(entry, data_dir=data_dir)
    try:
        obs.emit('models.bench.run', 'bench %s/%s fixture=%s ttft=%s tps=%s tokens=%s ok=%s' % (
            prov, model, fixture['id'], entry['ttft_sec'], entry['tps'], entry['tokens'], entry['ok']),
            level='info' if entry['ok'] else 'warning', provider=prov, model=model,
            fixture=fixture['id'], ttft_sec=entry['ttft_sec'], tps=entry['tps'], tokens=entry['tokens'])
        obs.inc('models.bench.runs', provider=prov, model=model, ok=str(entry['ok']).lower())
        if entry['ok']:
            obs.gauge('models.bench.ttft_sec.last', entry['ttft_sec'] or 0.0)
            obs.gauge('models.bench.tps.last', entry['tps'] or 0.0)
            obs.gauge('models.bench.tokens.last', entry['tokens'])
    except Exception:
        pass
    return entry


def history_path(data_dir=None):
    return os.path.join(os.path.abspath(data_dir or default_data_dir()), 'bench', 'history.json')


def _load_history(data_dir=None):
    res = load_json_storage(history_path(data_dir), BENCH_SCHEMA_VERSION)
    if res['state'] == 'OK' and isinstance(res['data'], dict):
        items = res['data'].get('history')
        if isinstance(items, list):
            return [e for e in items if isinstance(e, dict)], ''
        return [], ''
    if res['state'] == 'MISSING':
        return [], ''
    return [], '%s: %s' % (res['state'], res.get('error', ''))


def record_history(entry, data_dir=None):
    """Append в data/models/bench/history.json (envelope, cap HISTORY_CAP, fail closed — не затирает unknown schema)."""
    path = history_path(data_dir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with _bench_lock:
        items, load_err = _load_history(data_dir)
        if load_err:
            return False
        items.append(dict(entry))
        items = items[-HISTORY_CAP:]
        guard_err = storage_write_guard(path, BENCH_SCHEMA_VERSION)
        if guard_err:
            return False
        atomic_write_json(path, storage_envelope(BENCH_OWNER, {'history': items}, BENCH_SCHEMA_VERSION))
        return True


def list_history(limit=100, data_dir=None):
    items, load_err = _load_history(data_dir)
    items.sort(key=lambda e: e.get('ts') or '', reverse=True)
    return items[:max(1, int(limit))], load_err


def bench_view(data_dir=None):
    items, load_err = list_history(limit=100, data_dir=data_dir)
    return {'fixtures': load_fixtures(data_dir), 'history': items, 'load_error': load_err,
            'path': history_path(data_dir)}


_bench_lock = threading.RLock()
