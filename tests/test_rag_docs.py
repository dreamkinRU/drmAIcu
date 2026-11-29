# -*- coding: utf-8 -*-
"""R-115 (lane31 RAG-DOCS, §9.1, issue #161): локальный RAG по docs/ — индекс, поиск, REST /api/rag/*.

Embeddings в тестах — mock/mock-like (FakeEmbedder, без сети и без скачивания моделей): детерминированный
bag-of-words вектор, поэтому запрос с теми же словами, что в документе, даёт максимальный cosine.
Индекс строится на временной docs-папке (tmp_path), реальный репозиторий не трогается.
"""
import json
import hashlib
import math
import os

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import ALL_ROUTERS
from api.shared import local_origin_guard
from core import rag
from core.rag import index as rag_index
from core.rag import search as rag_search
from guards import load_json_storage

GOOD_ORIGIN = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


class FakeEmbedder:
    """Bag-of-words векторы (dim=64), L2-нормированные: пересечение токенов запроса/чанка -> высокий score."""

    dim = 64

    def __init__(self):
        self.calls = 0
        self.texts = []

    def model(self, probe=True):
        return 'fake-embed'

    def embed(self, texts):
        self.calls += 1
        out = []
        for t in texts:
            self.texts.append(str(t))
            v = [0.0] * self.dim
            for tok in str(t).lower().replace(',', ' ').replace('.', ' ').split():
                v[int.from_bytes(hashlib.sha256(tok.encode('utf-8')).digest()[:8], 'little') % self.dim] += 1.0  # детерминированно (hash() зависит от PYTHONHASHSEED)
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out


def _mk(base, rel, text):
    p = os.path.join(base, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w', encoding='utf-8') as f:
        f.write(text)


@pytest.fixture()
def docs_env(tmp_path):
    """Временный "репозиторий" с docs + временный data/rag + FakeEmbedder в singleton'ах core.rag."""
    base = str(tmp_path / 'repo')
    _mk(base, 'README.md', '# drmAIcu\n\nLocal-first AI assistant with smart routing and failover chain.\n')
    _mk(base, 'docs/ROUTER.md', '# Router\n\nSmart routing of tasks between local and cloud providers.\nFailover chain switches provider on quota 429.\n')
    _mk(base, 'docs/VOICE.md', '# Voice\n\nLocal ASR faster-whisper and TTS piper with push-to-talk.\n')
    _mk(base, 'docs/sub/deep.md', '# deep\n\nshould not be indexed (docs/sub)\n')
    _mk(base, 'src/notes.md', '# src\n\nnot a doc\n')
    rag.configure_index(base=base, data_dir=str(tmp_path / 'data' / 'rag'))
    emb = FakeEmbedder()
    rag.set_embedder(emb)
    yield base, emb
    rag.reset_index()
    rag.reset_embedder()


def _build_app():
    app = FastAPI(title='drmAIcu rag tests')
    app.middleware('http')(local_origin_guard)
    for r in ALL_ROUTERS:
        app.include_router(r)
    return app


@pytest.fixture()
def client():
    return TestClient(_build_app(), base_url='http://localhost:8080')


# ---------------------------------------------------------------- core: состав и чанкинг


def test_iter_doc_names_scans_root_and_docs_only(docs_env):
    base, _ = docs_env
    names = rag_index.iter_doc_names(base)
    assert names == ['README.md', 'docs/ROUTER.md', 'docs/VOICE.md']
    assert 'docs/sub/deep.md' not in names and 'src/notes.md' not in names


def test_read_doc_blocks_escape_and_non_doc(docs_env):
    base, _ = docs_env
    assert rag_index.read_doc(base, 'docs/ROUTER.md').startswith('# Router')
    assert rag_index.read_doc(base, '../outside.md') is None
    assert rag_index.read_doc(base, 'src/notes.md') is None
    assert rag_index.read_doc(base, 'docs/missing.md') is None


def test_chunk_text_groups_paragraphs_and_splits_long():
    text = '# H\n\npara one\n\npara two'
    assert rag_index.chunk_text(text, max_chars=100, overlap=10) == ['# H\npara one\npara two']
    long_para = 'word ' * 100  # 500 chars, один абзац
    chunks = rag_index.chunk_text(long_para, max_chars=120, overlap=20)
    assert len(chunks) > 1
    assert all(len(c) <= 120 for c in chunks)
    assert chunks[0].startswith('word')


# ---------------------------------------------------------------- core: индекс


def test_build_index_envelope_and_idempotent(docs_env):
    base, emb = docs_env
    ix = rag.get_index()
    r1 = ix.build(emb)
    assert r1['docs'] == 3 and r1['chunks'] > 0
    assert r1['embedded'] == r1['chunks'] and r1['reused'] == 0 and r1['removed_docs'] == 0
    assert r1['model'] == 'fake-embed' and r1['dim'] == FakeEmbedder.dim
    assert os.path.isfile(ix.index_path)
    raw = load_json_storage(ix.index_path, rag_index.INDEX_SCHEMA_VERSION)
    assert raw['state'] == 'OK'
    env = json.loads(open(ix.index_path, 'r', encoding='utf-8').read())
    assert env['owner'] == 'core/rag' and env['schema_version'] == 1
    assert raw['data']['meta']['chunks'] == r1['chunks']
    # повторный reindex идемпотентен: все векторы переиспользованы, ничего не пересчитано
    r2 = ix.build(emb)
    assert r2['embedded'] == 0 and r2['reused'] == r1['chunks'] and r2['chunks'] == r1['chunks']
    # изменение одного документа пересчитывает только его (остальные векторы переиспользованы)
    _mk(base, 'docs/VOICE.md', '# Voice\n\n brand new content about wake word and barge-in\n')
    r3 = ix.build(emb)
    assert r3['embedded'] >= 1 and r3['reused'] + r3['embedded'] == r1['chunks']
    assert r3['docs'] == 3
    # удаление документа выпадает из индекса
    os.unlink(os.path.join(base, 'docs/ROUTER.md'))
    r4 = ix.build(emb)
    assert r4['removed_docs'] == 1 and r4['docs'] == 2
    stats = ix.stats()
    assert stats['exists'] is True and stats['docs'] == 2 and stats['chunks'] == r4['chunks']


def test_build_force_recomputes_all(docs_env):
    _, emb = docs_env
    ix = rag.get_index()
    r1 = ix.build(emb)
    r2 = ix.build(emb, force=True)
    assert r2['embedded'] == r1['chunks'] and r2['reused'] == 0


# ---------------------------------------------------------------- core: поиск


def test_search_topk_paths_and_scores(docs_env):
    _, emb = docs_env
    rag.get_index().build(emb)
    res = rag_search.search('failover chain quota 429 routing', k=3)
    assert res['index_ready'] is True and res['k'] == 3
    assert res['results'], 'ожидались результаты'
    assert res['results'][0]['doc'] == 'docs/ROUTER.md'
    scores = [r['score'] for r in res['results']]
    assert scores == sorted(scores, reverse=True)
    for r in res['results']:
        assert set(r) >= {'doc', 'chunk', 'score', 'text'}
        assert r['doc'].endswith('.md')
    res2 = rag_search.search('asr tts piper voice', k=999)
    assert res2['k'] == rag_search.MAX_K and res2['results'][0]['doc'] == 'docs/VOICE.md'


def test_search_empty_index_hint(docs_env):
    res = rag_search.search('anything')
    assert res['index_ready'] is False and res['results'] == []
    assert 'reindex' in res['hint']


# ---------------------------------------------------------------- REST API


def test_api_status_read_only(docs_env, client):
    r = client.get('/api/rag/status')
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True
    assert data['embed_model'] == 'fake-embed'
    assert data['index']['exists'] is False and data['index']['chunks'] == 0


def test_api_search_requires_origin(docs_env, client):
    r = client.post('/api/rag/search', json={'query': 'router'})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'


def test_api_reindex_requires_origin(docs_env, client):
    r = client.post('/api/rag/reindex', json={})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'


def test_api_reindex_then_search(docs_env, client):
    r = client.post('/api/rag/reindex', json={}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['docs'] == 3 and data['chunks'] > 0
    assert data['embedded'] == data['chunks'] and data['model'] == 'fake-embed'
    # повторный reindex идемпотентен через API
    r2 = client.post('/api/rag/reindex', json={}, headers=GOOD_ORIGIN)
    assert r2.json()['reused'] == data['chunks'] and r2.json()['embedded'] == 0
    # search (read-only POST, но под глобальным origin-guard)
    rs = client.post('/api/rag/search', json={'query': 'push-to-talk ASR TTS', 'k': 2}, headers=GOOD_ORIGIN)
    assert rs.status_code == 200
    sdata = rs.json()
    assert sdata['success'] is True and sdata['index_ready'] is True
    assert sdata['results'][0]['doc'] == 'docs/VOICE.md'
    assert 0.0 < sdata['results'][0]['score'] <= 1.0 + 1e-6
    # пустой query -> 400
    rb = client.post('/api/rag/search', json={'query': '  '}, headers=GOOD_ORIGIN)
    assert rb.status_code == 400 and rb.json()['code'] == 'query_required'
    # status после reindex
    st = client.get('/api/rag/status').json()
    assert st['index']['exists'] is True and st['index']['docs'] == 3


def test_api_search_on_empty_index_returns_hint(docs_env, client):
    r = client.post('/api/rag/search', json={'query': 'router'}, headers=GOOD_ORIGIN)
    assert r.status_code == 200
    data = r.json()
    assert data['success'] is True and data['index_ready'] is False and data['results'] == []
    assert 'reindex' in data['hint']


# ---------------------------------------------------------------- repo-hygiene


def test_gitignore_covers_data_rag():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, '.gitignore'), 'r', encoding='utf-8') as f:
        lines = [ln.strip() for ln in f.read().splitlines()]
    assert 'data/rag/' in lines, '.gitignore должен содержать data/rag/ (индекс не коммитится)'
