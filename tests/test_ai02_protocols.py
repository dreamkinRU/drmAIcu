# -*- coding: utf-8 -*-
"""AI-02 (R-019): аудит протоколов провайдеров — матрица провайдеров (kind/protocol/SSE/auth/limits/timeout),
fallback-цепочка, TTFT-метрики (запись в run_history + core.obs), REST GET /api/providers/protocols."""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent_engine as AE
from core import obs as _obs

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _engine(cfg=None):
    return AE.AgentEngine({'ollama_url': 'http://127.0.0.1:11434', **(cfg or {})},
                          log_callback=lambda m, l: None)


def test_provider_protocols_matrix_complete():
    e = _engine({'groq_api_key': 'sk-test'})
    protos = {p['id']: p for p in e.provider_protocols()}
    assert set(protos) == {'ollama', 'bionic', 'lmstudio', 'strata', 'llamacpp', 'groq', 'openrouter', 'together',
                           'huggingface', 'gemini'}  # lane32 R-073
    assert protos['ollama']['kind'] == 'local' and protos['ollama']['protocol'] == 'ollama-native'
    assert protos['ollama']['streaming'] == 'native' and protos['ollama']['auth'] == 'none'
    assert protos['ollama']['limits']  # num_ctx/num_predict
    for pid in ('bionic', 'lmstudio', 'strata'):
        assert protos[pid]['protocol'] == 'openai-compatible' and protos[pid]['streaming'] == 'sse'
        assert protos[pid]['auth'] == 'optional'
    assert protos['llamacpp']['kind'] == 'local' and protos['llamacpp']['protocol'] == 'openai-compatible'  # lane32 R-073
    for pid in ('groq', 'openrouter', 'together'):
        assert protos[pid]['kind'] == 'cloud' and protos[pid]['streaming'] == 'sse'
        assert protos[pid]['auth'] == 'required'
    assert protos['huggingface']['streaming'] == 'none'
    assert protos['gemini']['protocol'] == 'gemini-native'
    # ключи не отдаются, только флаг
    assert protos['groq']['api_key_configured'] is True
    assert protos['openrouter']['api_key_configured'] is False
    assert 'sk-test' not in str(protos)
    # base_url проходит redaction (userinfo затирается)
    e2 = _engine({'ollama_url': 'http://user:secret@127.0.0.1:11434'})
    p2 = {p['id']: p for p in e2.provider_protocols()}
    assert 'user:secret' not in p2['ollama']['base_url'] and '***' in p2['ollama']['base_url']


def test_fallback_chain_matches_candidates():
    e = _engine({'groq_api_key': 'k'})
    chain = e.fallback_chain()
    cands = e._get_candidates()
    assert len(chain) == len(cands)
    assert [c['order'] for c in chain] == list(range(1, len(chain) + 1))
    assert [(c['provider'], c['model']) for c in chain] == [(c['provider'], c['model']) for c in cands]
    # local-first: ollama впереди облака
    assert chain[0]['provider'] == 'ollama'


def test_record_run_and_run_metrics():
    e = _engine()
    _obs.reset()
    e._record_run('stream', 'ollama', 'm1', 2.0, 0.4, 100, 50.0, provenance={'mode': 'stream'})
    e._record_run('council', 'ollama', 'm2', 3.0, None, 200, 66.0, provenance={'mode': 'council'})
    runs = e.run_metrics()
    assert len(runs) == 2
    assert runs[0]['ttft_sec'] == 0.4 and runs[0]['provenance']['mode'] == 'stream'
    assert runs[1]['ttft_sec'] == 3.0  # ttft=None -> elapsed
    snap = _obs.snapshot_metrics()
    assert snap['counters']['llm.runs'] == 2
    assert snap['gauges']['llm.ttft_sec.last'] == 3.0
    assert len(_obs.query(kind='llm.run')) == 2


class _FakeOllama:
    def chat(self, model, messages, stream=False, options=None):
        return [{'message': {'content': 'hello'}}, {'message': {'content': ' world'}}]

    def list(self):
        return {'models': [{'name': 'm1'}]}


def test_stream_task_meta_has_provenance_and_records_ttft():
    e = _engine()
    e._ollama = _FakeOllama()
    _obs.reset()

    async def run():
        return [ev async for ev in e.stream_task('hi', provider='ollama', model='m1')]

    evs = asyncio.run(run())
    meta = [ev for ev in evs if ev['type'] == 'meta'][0]
    assert meta['provider'] == 'ollama' and meta['model'] == 'm1'
    assert meta['ttft_sec'] >= 0 and meta['tps'] > 0
    prov = meta['provenance']
    assert prov['mode'] == 'stream' and prov['provider'] == 'ollama'
    assert prov['prompt_sha256'] == AE._prompt_sha('hi')
    runs = e.run_metrics()
    assert runs and runs[-1]['mode'] == 'stream' and runs[-1]['provenance']['mode'] == 'stream'
    assert _obs.snapshot_metrics()['counters'].get('llm.runs') == 1


def test_protocols_rest_endpoint():
    import importlib
    main = importlib.import_module('main')
    from fastapi.testclient import TestClient
    c = TestClient(main.app)
    r = c.get('/api/providers/protocols')
    assert r.status_code == 200
    j = r.json()
    assert j['success'] is True
    assert any(p['id'] == 'ollama' for p in j['protocols'])
    assert isinstance(j['fallback_chain'], list) and j['fallback_chain']
    assert isinstance(j['runs'], list)
    assert 'sk-' not in r.text
