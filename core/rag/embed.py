# -*- coding: utf-8 -*-
"""core.rag.embed — локальные embeddings для RAG (lane31 RAG-DOCS, §9.1 R-115, issue #161).

Local-first (ADR-09): только локальный сервер (Ollama native POST /api/embed, legacy /api/embeddings fallback),
никаких внешних/cloud вызовов. URL валидируется guards.validate_url (loopback/private ок, link-local/metadata — нет).

Модель (в порядке приоритета): cfg['rag_embed_model'] → model registry (core.model_registry, kind=local,
purpose/capability 'embed' или 'embed' в имени, минимальный size_gb) → probe ollama /api/tags (короткий timeout)
→ DEFAULT_EMBED_MODEL ('nomic-embed-text').

Ленивая загрузка: HTTP-вызов только внутри embed()/probe, на import модуль stdlib-only (как core.model_registry).
Секреты не хранятся (SEC-02). При недоступности — EmbedUnavailable (вызывающий вернёт 503, без cloud-fallback).
"""
import json
import math
import threading
import urllib.request

from guards import validate_url

DEFAULT_EMBED_MODEL = 'nomic-embed-text'
DEFAULT_OLLAMA_URL = 'http://127.0.0.1:11434'
PROBE_TIMEOUT_SEC = 1.5
EMBED_TIMEOUT_SEC = 60.0


class EmbedUnavailable(Exception):
    """Embedding-модель/локальный сервер недоступны (offline) — без cloud-fallback (ADR-09)."""


def _cfg():
    try:
        from api.shared import load_cfg
        return load_cfg()
    except Exception:
        return {}


def _normalize(vec):
    n = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / n for x in vec]


def _http_json(url, payload, timeout):
    ok, reason = validate_url(url)
    if not ok:
        raise EmbedUnavailable('embed url rejected: %s' % reason)
    req = urllib.request.Request(url, data=json.dumps(payload).encode('utf-8'),
                                 headers={'Content-Type': 'application/json'}, method='POST')
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


def _http_get_json(url, timeout):
    ok, reason = validate_url(url)
    if not ok:
        raise EmbedUnavailable('probe url rejected: %s' % reason)
    req = urllib.request.Request(url, method='GET')
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


def _is_embed_entry(model_name, purposes=None, capabilities=None):
    name = str(model_name or '').lower()
    if 'embed' in name:
        return True
    for p in list(purposes or []) + list(capabilities or []):
        if 'embed' in str(p or '').lower():
            return True
    return False


def resolve_embed_model(cfg=None, probe=True):
    """(provider, model) для embeddings: cfg → registry (local + embed) → probe /api/tags → default. -> ('ollama', name)."""
    cfg = cfg if cfg is not None else _cfg()
    explicit = str(cfg.get('rag_embed_model') or '').strip()
    if explicit:
        return 'ollama', explicit
    try:
        from core.model_registry import get_registry
        entries = [m for m in get_registry().list()
                   if m.get('kind') == 'local' and _is_embed_entry(m.get('model'), m.get('purposes'), m.get('capabilities'))]
        if entries:
            entries.sort(key=lambda m: (float(m.get('size_gb') or 99.0), str(m.get('model'))))
            return str(entries[0].get('provider') or 'ollama'), str(entries[0]['model'])
    except Exception:
        pass
    if probe:
        base = str(cfg.get('ollama_url') or DEFAULT_OLLAMA_URL).rstrip('/')
        try:
            data = _http_get_json(base + '/api/tags', PROBE_TIMEOUT_SEC)
            candidates = []
            for m in data.get('models', []) or []:
                name = str(m.get('name') or m.get('model') or '')
                if name and _is_embed_entry(name):
                    size = m.get('size') or 0
                    candidates.append((float(size), name))
            if candidates:
                candidates.sort()
                return 'ollama', candidates[0][1]
        except Exception:
            pass
    return 'ollama', DEFAULT_EMBED_MODEL


class Embedder:
    """Ленивый клиент локальных embeddings: base_url (ollama_url из cfg) + model (resolve_embed_model)."""

    def __init__(self, base_url=None, model=None, cfg=None):
        self._cfg = cfg if cfg is not None else _cfg()
        self._base = str(base_url or self._cfg.get('ollama_url') or DEFAULT_OLLAMA_URL).rstrip('/')
        self._model = model or None
        self._lock = threading.Lock()

    def model(self, probe=True):
        with self._lock:
            if not self._model:
                self._model = resolve_embed_model(self._cfg, probe=probe)[1]
            return self._model

    def embed(self, texts):
        """Список L2-нормированных векторов для texts. Бросает EmbedUnavailable при offline/ошибке."""
        texts = [str(t) for t in (texts or [])]
        if not texts:
            return []
        model = self.model()
        try:
            data = _http_json(self._base + '/api/embed', {'model': model, 'input': texts}, EMBED_TIMEOUT_SEC)
            vecs = data.get('embeddings')
        except EmbedUnavailable:
            raise
        except Exception:
            vecs = []
            for t in texts:
                d = _http_json(self._base + '/api/embeddings', {'model': model, 'prompt': t}, EMBED_TIMEOUT_SEC)
                vecs.append(d.get('embedding'))
        if not vecs or any(not v for v in vecs):
            raise EmbedUnavailable('no embeddings from %s (model %s)' % (self._base, model))
        return [_normalize([float(x) for x in v]) for v in vecs]

    def available(self):
        try:
            self.embed(['ping'])
            return True
        except Exception:
            return False


_embedder = None
_lock = threading.Lock()


def get_embedder():
    global _embedder
    with _lock:
        if _embedder is None:
            _embedder = Embedder()
        return _embedder


def set_embedder(e):
    """Тесты: подмена singleton embedder (mock, без сети)."""
    global _embedder
    with _lock:
        _embedder = e
        return _embedder


def reset_embedder():
    global _embedder
    with _lock:
        _embedder = None
