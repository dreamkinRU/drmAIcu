# -*- coding: utf-8 -*-
"""lane28 MODEL-MGMT (issue #158): R-095 Local Model Manager — unit-тесты core/models/manager.py + e2e REST /api/models/manager/*.

- валидация repo_id/filename (path traversal, не-.gguf — отклоняются);
- envelope data/models/manager.json (owner 'core/models/manager', schema_version=1), fail closed на unknown schema (файл НЕ перезаписывается);
- download через инъектируемый fetch: прогресс, sha256, завершение → файл в cache/ + registry (provider 'llamacpp', kind 'local', source 'manager', поле file);
- отмена job (cancel_ev между chunk'ами) → status 'cancelled', partial .tmp удалён;
- delete → файл + запись files + registry удалены;
- restart → jobs 'queued'/'downloading' становятся 'interrupted';
- SEC-02: HF-токен НЕ попадает ни в manager.json, ни в obs-события, ни в ответ API;
- e2e: GET 200 read-only; POST без Origin → 403 origin_required, с loopback-Origin → 200/400.

Запуск: python -m pytest tests/test_model_manager.py -q
"""
import hashlib
import json
import os
import sys
import threading
import time

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import core.obs as obs  # noqa: E402
import core.router as R  # noqa: E402
from core import model_registry as mr  # noqa: E402
from core.models import manager as mm  # noqa: E402
from guards import storage_envelope  # noqa: E402

SECRET_TOKEN = 'hf_TESTSECRETTOKEN123'


@pytest.fixture()
def env(tmp_path, monkeypatch):
    obs.reset()
    R.configure(str(tmp_path))
    mr.configure(str(tmp_path))
    mm.configure(str(tmp_path))
    monkeypatch.setattr(mm, '_resolve_hf_url', lambda repo_id, filename, revision=None: 'https://huggingface.co/%s/resolve/%s' % (repo_id, filename))
    yield tmp_path
    mm.reset()
    mr.reset()
    R.reset()
    obs.reset()


def _data_models(tmp_path):
    return os.path.join(str(tmp_path), 'data', 'models')


def _wait_job(m, jid, timeout=10.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = m.get_job(jid)
        if j and j['status'] in ('done', 'error', 'cancelled'):
            return j
        time.sleep(0.05)
    return m.get_job(jid)


def _fake_fetch(payload=b'GGUF-FAKE-BYTES', chunks=4, gate=None):
    """Инъектируемый fetch: пишет payload chunk'ами в tmp, зовёт progress_cb; gate — Event для cancel-теста."""
    def fetch(url, tmp_path, headers=None, progress_cb=None, cancel_ev=None, **kw):
        assert headers is None or 'Authorization' in headers
        h = hashlib.sha256()
        per = max(1, len(payload) // chunks)
        done = 0
        with open(tmp_path, 'wb') as f:
            for i in range(0, len(payload), per):
                if cancel_ev is not None and cancel_ev.is_set():
                    raise mm._Cancelled()
                if gate is not None:
                    gate.wait(5)
                b = payload[i:i + per]
                f.write(b)
                h.update(b)
                done += len(b)
                if progress_cb:
                    progress_cb(done, len(payload))
        return {'bytes': done, 'total': len(payload), 'sha256': h.hexdigest()}
    return fetch


# ---------------------------------------------------------------- validation

def test_validate_repo_and_filename():
    assert mm.validate_repo_id('Qwen/Qwen2.5-Coder-7B-Instruct-GGUF')[0] is True
    for bad in ('', 'noslash', 'a/b/c', '../etc', 'a/..b', 'org/ name'):
        assert mm.validate_repo_id(bad)[0] is False, bad
    assert mm.validate_filename('qwen2.5-coder-7b-q4_k_m.gguf')[0] is True
    for bad in ('', '../x.gguf', '/abs/x.gguf', 'a\\b.gguf', 'model.bin', 'x.gguf:evil'):
        assert mm.validate_filename(bad)[0] is False, bad


# ---------------------------------------------------------------- download / cancel / delete / persistence

def test_download_success_registers_and_token_never_persisted(env):
    m = mm.LocalModelManager(_data_models(env), download_fn=_fake_fetch())
    res = m.start_download('Org/Model-GGUF', 'model-q4_k_m.gguf', token=SECRET_TOKEN)
    assert res['ok'] and res['job']['status'] in ('queued', 'downloading')
    job = _wait_job(m, res['job']['id'])
    assert job['status'] == 'done', job
    assert job['sha256'] == hashlib.sha256(b'GGUF-FAKE-BYTES').hexdigest()
    rel = os.path.join('Org', 'Model-GGUF', 'model-q4_k_m.gguf')
    assert os.path.isfile(os.path.join(m.cache_dir, rel))
    cache = m.list_cache()
    assert cache['files'][0]['repo_id'] == 'Org/Model-GGUF' and cache['total_gb'] >= 0
    # registry: llamacpp / local / manager / file
    entry = mr.get_registry().get('llamacpp', 'Org/Model-GGUF/model-q4_k_m.gguf')
    assert entry and entry['kind'] == 'local' and entry['source'] == 'manager'
    assert entry['file']['sha256'] == job['sha256'] and entry['file']['backend'] == 'llama.cpp'
    assert entry['quant'] == 'q4_k_m'
    assert mr.get_registry().stats()['with_file'] == 1
    # SEC-02: токен нигде не сохранён
    state_raw = open(m.state_path, encoding='utf-8').read()
    assert SECRET_TOKEN not in state_raw
    reg_raw = open(os.path.join(_data_models(env), 'registry.json'), encoding='utf-8').read()
    assert SECRET_TOKEN not in reg_raw
    evs = obs.query(limit=500)
    blob = json.dumps(evs, ensure_ascii=False)
    assert SECRET_TOKEN not in blob
    assert any(e['kind'] == 'models.manager.download' for e in evs)
    # envelope
    raw = json.loads(state_raw)
    assert raw['owner'] == 'core/models/manager' and raw['schema_version'] == 1
    # touch сохраняет file
    mr.get_registry().touch('llamacpp', 'Org/Model-GGUF/model-q4_k_m.gguf', tokens=5)
    assert mr.get_registry().get('llamacpp', 'Org/Model-GGUF/model-q4_k_m.gguf')['file']['sha256'] == job['sha256']


def test_download_validation_errors(env):
    m = mm.LocalModelManager(_data_models(env), download_fn=_fake_fetch())
    assert m.start_download('bad repo')['ok'] is False
    assert m.start_download('Org/M', filename='../evil.gguf')['ok'] is False
    assert m.start_download('Org/M', filename='x.bin')['ok'] is False


def test_cancel_download_removes_tmp(env):
    gate = threading.Event()
    m = mm.LocalModelManager(_data_models(env), download_fn=_fake_fetch(payload=b'x' * 4096, chunks=4096, gate=gate))
    res = m.start_download('Org/Slow-GGUF', 'slow-q8_0.gguf')
    jid = res['job']['id']
    time.sleep(0.2)
    gate.set()
    r = m.cancel(jid)
    assert r['ok'] is True
    job = _wait_job(m, jid)
    assert job['status'] == 'cancelled', job
    assert not os.path.isfile(os.path.join(m.cache_dir, 'Org', 'Slow-GGUF', 'slow-q8_0.gguf.tmp'))
    assert m.list_cache()['files'] == []
    assert m.cancel('nope')['ok'] is False


def test_delete_removes_file_index_and_registry(env):
    m = mm.LocalModelManager(_data_models(env), download_fn=_fake_fetch())
    jid = m.start_download('Org/Del-GGUF', 'del-q4_0.gguf')['job']['id']
    assert _wait_job(m, jid)['status'] == 'done'
    r = m.delete('Org/Del-GGUF', 'del-q4_0.gguf')
    assert r['ok'] and r['removed'] is True
    assert m.list_cache()['files'] == []
    assert mr.get_registry().get('llamacpp', 'Org/Del-GGUF/del-q4_0.gguf') is None
    assert m.delete('Org/Del-GGUF', 'del-q4_0.gguf')['removed'] is False
    assert m.delete('bad', 'x.gguf')['ok'] is False


def test_unknown_schema_fail_closed_no_overwrite(env):
    m = mm.LocalModelManager(_data_models(env), download_fn=_fake_fetch())
    m.start_download('Org/M', 'a-q4_0.gguf')
    path = m.state_path
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(storage_envelope('core/models/manager', {'jobs': {}, 'files': {}}, schema_version=99), f)
    m2 = mm.LocalModelManager(_data_models(env), download_fn=_fake_fetch())
    assert 'UNKNOWN_SCHEMA' in m2._load_error
    m2.delete('Org/M', 'a-q4_0.gguf')
    raw = json.loads(open(path, encoding='utf-8').read())
    assert raw['schema_version'] == 99, 'fail closed: файл с unknown schema не перезаписывается'


def test_restart_marks_active_jobs_interrupted(env):
    m = mm.LocalModelManager(_data_models(env), download_fn=_fake_fetch())
    job = m._new_job('download', repo_id='Org/M', filename='a-q4_0.gguf')
    m._update_job(job['id'], status='downloading')
    m._save()
    m2 = mm.LocalModelManager(_data_models(env), download_fn=_fake_fetch())
    assert m2.get_job(job['id'])['status'] == 'interrupted'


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


def test_manager_api_e2e(env, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api import ALL_ROUTERS
    from api.shared import local_origin_guard
    from core.plugins.routes import plugin_router
    import api.shared as shared
    import api.routes_providers as rprov

    cfg_path = os.path.join(str(env), 'settings.json')
    with open(cfg_path, 'w', encoding='utf-8') as f:
        json.dump({'ollama_url': 'http://127.0.0.1:11434'}, f)
    monkeypatch.setattr(shared, 'CONFIG', cfg_path)
    monkeypatch.setattr(rprov, 'CONFIG', cfg_path)
    monkeypatch.setattr(rprov, 'load_cfg', lambda: json.load(open(cfg_path, encoding='utf-8')))

    fake_manager = mm.LocalModelManager(_data_models(env), download_fn=_fake_fetch())
    mm.set_manager(fake_manager)

    app = FastAPI(title='drmAIcu lane28 manager e2e')
    app.middleware('http')(local_origin_guard)
    app.include_router(plugin_router)
    for router in ALL_ROUTERS:
        app.include_router(router)
    c = TestClient(_LoopbackClient(app), base_url='http://localhost:8080')

    r = c.get('/api/models/manager')
    assert r.status_code == 200 and r.json()['success'] and 'cache' in r.json() and 'jobs' in r.json()

    # mutating без Origin → 403 origin_required
    r = c.post('/api/models/manager/download', json={'repo_id': 'Org/E2E-GGUF', 'filename': 'm-q4_k_m.gguf', 'token': SECRET_TOKEN})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'
    assert SECRET_TOKEN not in r.text

    # bad input → 400
    r = c.post('/api/models/manager/download', json={'repo_id': 'bad'}, headers=GOOD_ORIGIN)
    assert r.status_code == 400 and r.json()['success'] is False

    # валидный download → 200, job; токен не в ответе
    r = c.post('/api/models/manager/download', json={'repo_id': 'Org/E2E-GGUF', 'filename': 'm-q4_k_m.gguf', 'token': SECRET_TOKEN}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['success'] is True
    jid = r.json()['job']['id']
    assert SECRET_TOKEN not in r.text
    job = _wait_job(fake_manager, jid)
    assert job['status'] == 'done', job

    r = c.get('/api/models/manager/jobs')
    assert r.status_code == 200 and any(j['id'] == jid for j in r.json()['jobs'])
    r = c.get('/api/models/manager')
    assert any(f['filename'] == 'm-q4_k_m.gguf' for f in r.json()['cache']['files'])

    # cancel без Origin → 403; delete без Origin → 403
    assert c.post('/api/models/manager/cancel', json={'job_id': jid}).status_code == 403
    assert c.post('/api/models/manager/delete', json={'repo_id': 'Org/E2E-GGUF', 'filename': 'm-q4_k_m.gguf'}).status_code == 403
    # delete с Origin → 200
    r = c.post('/api/models/manager/delete', json={'repo_id': 'Org/E2E-GGUF', 'filename': 'm-q4_k_m.gguf'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200 and r.json()['removed'] is True
    r = c.get('/api/models/manager')
    assert r.json()['cache']['files'] == []
    # токен нигде не осел
    assert SECRET_TOKEN not in open(fake_manager.state_path, encoding='utf-8').read()
    assert SECRET_TOKEN not in json.dumps(obs.query(limit=500), ensure_ascii=False)
