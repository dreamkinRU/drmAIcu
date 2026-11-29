# -*- coding: utf-8 -*-
"""core.rag.index — построение/хранение embeddings-индекса по документации проекта (lane31 RAG-DOCS, §9.1 R-115, issue #161).

Состав документов — тот же, что GET /api/docs/list (R-168): *.md корня проекта + docs/*.md (только guards.is_doc_rel,
чтение через realpath-ограничение корнем, symlink наружу не читается). Чанкинг по абзацам/заголовкам,
длинные абзацы режутся по MAX_CHARS с OVERLAP.

Индекс — data/rag/index.json (gitignored): STORAGE_CONTRACT §8.1 envelope (owner 'core/rag', schema_version=1,
atomic_write_json, fail closed на unknown schema — storage_write_guard). Reindex идемпотентен: документ с
неизменным sha256 переиспользует старые векторы, удалённые документы выпадают из индекса.

Модуль stdlib-only на import (как core.model_registry); embedder передаётся извне (duck-typing: .embed(), .model()).
"""
import hashlib
import os
import threading
import time

from guards import atomic_write_json, is_doc_rel, load_json_storage, storage_envelope, storage_write_guard
from patch_engine import read_text

INDEX_OWNER = 'core/rag'
INDEX_SCHEMA_VERSION = 1
MAX_CHARS = 1200
OVERLAP = 180
VECTOR_PRECISION = 5


def default_base():
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def iter_doc_names(base=None):
    """Список rel-путей индексируемых документов (корень *.md + docs/*.md), как в /api/docs/list; только is_doc_rel."""
    base = base or default_base()
    names = []
    try:
        names.extend(f for f in os.listdir(base)
                     if f.lower().endswith('.md') and os.path.isfile(os.path.join(base, f)))
    except OSError:
        pass
    docs_dir = os.path.join(base, 'docs')
    try:
        names.extend('docs/' + f for f in os.listdir(docs_dir)
                     if f.lower().endswith('.md') and os.path.isfile(os.path.join(docs_dir, f)))
    except OSError:
        pass
    return sorted(n for n in names if is_doc_rel(n))


def read_doc(base, rel):
    """Текст документа или None: is_doc_rel + realpath не выходит за base + файл существует. Symlink наружу — None."""
    if not is_doc_rel(rel):
        return None
    p = os.path.normpath(os.path.join(base, rel))
    try:
        real_p = os.path.realpath(p)
        real_base = os.path.realpath(base)
        if os.path.commonpath([real_base, real_p]) != real_base:
            return None
    except ValueError:
        return None
    if not os.path.isfile(p):
        return None
    return read_text(p)


def doc_sha(text):
    return hashlib.sha256(str(text or '').encode('utf-8', 'replace')).hexdigest()


def chunk_text(text, max_chars=MAX_CHARS, overlap=OVERLAP):
    """Чанкинг: абзацы (пустые строки) и заголовки склеиваются до max_chars; длинный абзац режется с overlap. -> [str]."""
    text = str(text or '').replace('\r\n', '\n').replace('\r', '\n')
    paragraphs = []
    cur = []
    for ln in text.split('\n'):
        if ln.strip() == '':
            if cur:
                paragraphs.append('\n'.join(cur))
                cur = []
        else:
            cur.append(ln)
    if cur:
        paragraphs.append('\n'.join(cur))
    chunks = []
    buf = ''
    for para in paragraphs:
        if len(para) > max_chars:
            if buf:
                chunks.append(buf)
                buf = ''
            start = 0
            while start < len(para):
                chunks.append(para[start:start + max_chars])
                start += max(1, max_chars - overlap)
            continue
        if buf and len(buf) + 1 + len(para) > max_chars:
            chunks.append(buf)
            tail = buf[-overlap:] if overlap else ''
            buf = (tail + '\n' + para) if tail else para
        else:
            buf = (buf + '\n' + para) if buf else para
    if buf:
        chunks.append(buf)
    return [c.strip() for c in chunks if c.strip()]


class RagIndex:
    """In-memory индекс + envelope-персистентность в data/rag/index.json."""

    def __init__(self, base=None, data_dir=None):
        self.base = os.path.abspath(base or default_base())
        self.data_dir = os.path.abspath(data_dir or os.path.join(self.base, 'data', 'rag'))
        self.index_path = os.path.join(self.data_dir, 'index.json')
        self._lock = threading.RLock()
        self._data = None
        self._load_error = ''
        self._load()

    def _load(self):
        res = load_json_storage(self.index_path, INDEX_SCHEMA_VERSION)
        if res['state'] == 'OK' and isinstance(res['data'], dict) and isinstance(res['data'].get('chunks'), list):
            self._data = res['data']
            self._load_error = ''
        else:
            self._data = None
            self._load_error = '' if res['state'] == 'MISSING' else '%s: %s' % (res['state'], res.get('error', ''))

    def data(self):
        with self._lock:
            return self._data

    def stats(self):
        with self._lock:
            meta = (self._data or {}).get('meta', {}) or {}
            size = os.path.getsize(self.index_path) if os.path.exists(self.index_path) else 0
            return {'exists': self._data is not None,
                    'docs': int(meta.get('docs') or 0), 'chunks': int(meta.get('chunks') or 0),
                    'model': meta.get('model', ''), 'dim': int(meta.get('dim') or 0),
                    'updated_at': meta.get('updated_at', ''),
                    'size_bytes': size, 'path': self.index_path, 'load_error': self._load_error}

    def build(self, embedder, force=False, progress=None):
        """Reindex: читает все docs, чанкит, считает embeddings (переиспользует векторы неизменённых sha256). -> stats."""
        with self._lock:
            t0 = time.time()
            names = iter_doc_names(self.base)
            old = self._data or {'meta': {}, 'chunks': []}
            old_by_doc = {}
            for ch in old.get('chunks', []):
                if isinstance(ch, dict):
                    old_by_doc.setdefault(ch.get('doc'), []).append(ch)
            new_chunks = []
            embedded = reused = 0
            for name in names:
                text = read_doc(self.base, name)
                if text is None:
                    continue
                sha = doc_sha(text)
                prev = old_by_doc.get(name) or []
                if prev and not force and prev[0].get('doc_sha') == sha:
                    new_chunks.extend(prev)
                    reused += len(prev)
                    continue
                parts = chunk_text(text)
                vecs = embedder.embed(parts) if parts else []
                for i, (ctext, vec) in enumerate(zip(parts, vecs)):
                    new_chunks.append({
                        'id': hashlib.sha256(('%s:%s' % (name, ctext)).encode('utf-8', 'replace')).hexdigest()[:16],
                        'doc': name, 'idx': i, 'doc_sha': sha, 'text': ctext,
                        'vector': [round(float(x), VECTOR_PRECISION) for x in vec],
                    })
                embedded += len(parts)
                if progress:
                    progress(name, len(parts))
            new_docs = {c.get('doc') for c in new_chunks}
            removed_docs = len(set(old_by_doc) - new_docs)
            try:
                model = str(embedder.model(probe=False))
            except Exception:
                try:
                    model = str(embedder.model())
                except Exception:
                    model = ''
            dim = len(new_chunks[0]['vector']) if new_chunks else int((old.get('meta') or {}).get('dim') or 0)
            now = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
            meta = {'model': model, 'dim': dim,
                    'docs': len(new_docs), 'chunks': len(new_chunks),
                    'max_chars': MAX_CHARS, 'overlap': OVERLAP,
                    'created_at': (old.get('meta') or {}).get('created_at') or now,
                    'updated_at': now}
            data = {'meta': meta, 'chunks': new_chunks}
            guard_err = storage_write_guard(self.index_path, INDEX_SCHEMA_VERSION)
            if guard_err:
                self._load_error = guard_err
            else:
                atomic_write_json(self.index_path, storage_envelope(INDEX_OWNER, data, INDEX_SCHEMA_VERSION))
                self._load_error = ''
            self._data = data
            return {'docs': len(new_docs), 'chunks': len(new_chunks),
                    'embedded': embedded, 'reused': reused, 'removed_docs': removed_docs,
                    'model': model, 'dim': dim,
                    'duration_ms': int((time.time() - t0) * 1000),
                    'path': self.index_path}


_index = None
_index_cfg = {}
_lock = threading.Lock()


def configure_index(base=None, data_dir=None):
    """Тесты/стартап: задать base и data dir и сбросить singleton."""
    global _index, _index_cfg
    with _lock:
        _index_cfg = {'base': base, 'data_dir': data_dir}
        _index = None
        return dict(_index_cfg)


def get_index():
    global _index
    with _lock:
        if _index is None:
            _index = RagIndex(**_index_cfg)
        return _index


def set_index(ix):
    global _index
    with _lock:
        _index = ix
        return _index


def reset_index():
    global _index
    with _lock:
        _index = None
