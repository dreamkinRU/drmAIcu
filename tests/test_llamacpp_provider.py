"""lane32 R-073: тесты llama.cpp провайдера (core/providers/llamacpp.py).

Fake HTTP-сервер (http.server, ephemeral port) вместо llama-server + мок Popen.
"""
import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from core.providers.llamacpp import LlamaCppProvider, LlamaCppError, DEFAULT_PORT
from core import providers_profile as pp


class _FakeLlamaHandler(BaseHTTPRequestHandler):
    models = ['test-model.gguf']

    def log_message(self, *a):
        pass

    def _send(self, obj, code=200):
        body = json.dumps(obj).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == '/v1/models':
            self._send({'object': 'list', 'data': [{'id': m, 'object': 'model'} for m in _FakeLlamaHandler.models]})
        else:
            self._send({'error': 'not found'}, 404)

    def do_POST(self):
        if self.path == '/v1/chat/completions':
            length = int(self.headers.get('Content-Length') or 0)
            payload = json.loads(self.rfile.read(length) or b'{}')
            assert payload.get('messages'), 'messages required'
            self._send({
                'id': 'chatcmpl-1', 'object': 'chat.completion', 'model': payload.get('model'),
                'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': 'pong'}, 'finish_reason': 'stop'}],
                'usage': {'prompt_tokens': 5, 'completion_tokens': 1, 'total_tokens': 6},
            })
        else:
            self._send({'error': 'not found'}, 404)


@pytest.fixture()
def fake_server():
    srv = HTTPServer(('127.0.0.1', 0), _FakeLlamaHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield 'http://127.0.0.1:%d/v1' % srv.server_address[1]
    srv.shutdown()
    srv.server_close()


class _FakeProc:
    def __init__(self, args, **kw):
        self.args = args
        self.pid = 4242
        self._alive = True

    def poll(self):
        return None if self._alive else 0

    def terminate(self):
        self._alive = False

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self._alive = False


@pytest.fixture()
def gguf(tmp_path):
    p = tmp_path / 'test-model.gguf'
    p.write_bytes(b'GGUF' + b'\x00' * 2048)
    return str(p)


@pytest.fixture(autouse=True)
def _clean_claims():
    pp.reset_claims()
    yield
    pp.reset_claims()


def _provider(fake_server, **kw):
    return LlamaCppProvider(base_url=fake_server, popen_factory=_FakeProc, **kw)


def test_profile_registered():
    assert 'llamacpp' in pp.LOCAL_PROVIDER_IDS
    p = pp.profile_of('llamacpp')
    assert p and p['kind'] == 'local' and p['protocol'] == 'openai-compatible'
    assert pp.port_to_provider(8090) == 'llamacpp'
    assert pp.is_local('llamacpp') and pp.kind_of('llamacpp') == 'local'
    assert pp.resolve_base_url({}, 'llamacpp') == 'http://127.0.0.1:8090/v1'
    meta = pp.protocol_meta('llamacpp')
    assert meta['kind'] == 'local'


def test_health_and_list_models(fake_server):
    prov = _provider(fake_server)
    h = prov.health()
    assert h['ok'] and h['models'] == ['test-model.gguf']
    assert prov.list_models() == ['test-model.gguf']


def test_health_fail_closed():
    prov = LlamaCppProvider(base_url='http://127.0.0.1:1/v1')
    h = prov.health(timeout=0.5)
    assert h['ok'] is False and h['models'] == []
    with pytest.raises(LlamaCppError):
        prov.list_models(timeout=0.5)


def test_chat_ok(fake_server):
    prov = _provider(fake_server)
    res = prov.chat([{'role': 'user', 'content': 'ping'}])
    assert res['ok'] and res['content'] == 'pong' and res['model'] == 'test-model.gguf'
    assert res['usage']['total_tokens'] == 6


def test_chat_uses_model_from_server(fake_server):
    prov = _provider(fake_server)
    res = prov.chat([{'role': 'user', 'content': 'ping'}], model='')
    assert res['model'] == 'test-model.gguf'


def test_chat_bad_params(fake_server):
    prov = _provider(fake_server)
    with pytest.raises(LlamaCppError):
        prov.chat([])


def test_start_stop_hot_swap(fake_server, gguf):
    prov = _provider(fake_server)
    st = prov.start(gguf, wait_sec=2.0)
    assert st['ok'] and st['pid'] == 4242 and st['model'] == 'test-model.gguf'
    assert isinstance(st['n_gpu_layers'], int)
    status = prov.status()
    assert status['running'] and status['pid'] == 4242 and status['health']['ok']
    assert status['claim_id']

    # повторный start — fail-closed
    with pytest.raises(LlamaCppError) as ei:
        prov.start(gguf, wait_sec=0.1)
    assert ei.value.code == 'already_running'

    # hot-swap: stop+start, модель сменилась
    gguf2 = gguf.replace('test-model', 'other-model')
    with open(gguf2, 'wb') as f:
        f.write(b'GGUF' + b'\x01' * 2048)
    res = prov.hot_swap(gguf2, wait_sec=2.0)
    assert res['ok'] and res['hot_swap'] and res['restarted'] and res['previous_model'] == 'test-model.gguf'
    assert prov.status()['model'] == 'other-model.gguf'

    st2 = prov.stop()
    assert st2['ok'] and st2['stopped']
    assert prov.status()['running'] is False


def test_start_model_not_found(fake_server):
    prov = _provider(fake_server)
    with pytest.raises(LlamaCppError) as ei:
        prov.start('/nonexistent/model.gguf')
    assert ei.value.code == 'model_not_found'


def test_start_not_gguf(fake_server, tmp_path):
    p = tmp_path / 'model.bin'
    p.write_bytes(b'x')
    prov = _provider(fake_server)
    with pytest.raises(LlamaCppError) as ei:
        prov.start(str(p))
    assert ei.value.code == 'not_gguf'


def test_start_health_timeout_stops(gguf):
    prov = LlamaCppProvider(base_url='http://127.0.0.1:1/v1', popen_factory=_FakeProc)  # health не отвечает
    with pytest.raises(LlamaCppError) as ei:
        prov.start(gguf, wait_sec=0.2)
    assert ei.value.code == 'health_timeout'
    assert prov.status()['running'] is False
    assert prov.status()['claim_id'] is None


def test_spawn_failed_releases_claim(fake_server, gguf):
    def bad_popen(*a, **kw):
        raise OSError('no binary')
    prov = LlamaCppProvider(base_url=fake_server, popen_factory=bad_popen)
    with pytest.raises(LlamaCppError) as ei:
        prov.start(gguf, wait_sec=0.1)
    assert ei.value.code == 'spawn_failed'
    assert prov.status()['claim_id'] is None


def test_ssrf_guard_rejects_public_url():
    prov = LlamaCppProvider(base_url='http://93.184.216.34/v1')  # public IP — отклоняем (локальный провайдер)
    h = prov.health()
    assert h['ok'] is False and 'отклон' in (h.get('error') or '')
    with pytest.raises(LlamaCppError) as ei:
        prov.chat([{'role': 'user', 'content': 'x'}], model='m')  # model задан → сразу POST → url_rejected
    assert ei.value.code == 'url_rejected'


def test_n_gpu_layers_auto_cpu_when_no_vram(fake_server, gguf, monkeypatch):
    prov = _provider(fake_server)
    monkeypatch.setattr(prov, '_vram_free_gb', lambda: 0.5)  # мало VRAM → CPU
    assert prov._resolve_n_gpu_layers(gguf, 'auto') == 0
    monkeypatch.setattr(prov, '_vram_free_gb', lambda: 100.0)
    assert prov._resolve_n_gpu_layers(gguf, 'auto') == 999
    assert prov._resolve_n_gpu_layers(gguf, 12) == 12
    with pytest.raises(LlamaCppError):
        prov._resolve_n_gpu_layers(gguf, 'abc')


def test_matrix_knows_llamacpp():
    from core.router import matrix
    assert 'llamacpp' in matrix.LOCAL_PROVIDERS


def test_engine_routes_llamacpp():
    pytest.importorskip('ollama')  # agent_engine импортирует ollama на module level
    import agent_engine
    src = open(os.path.join(os.path.dirname(agent_engine.__file__), 'agent_engine.py'), encoding='utf-8').read()
    assert "'llamacpp'" in src and 'llamacpp_url' in src
