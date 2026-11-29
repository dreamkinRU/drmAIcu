# -*- coding: utf-8 -*-
"""core.model_registry — lane17 LOCAL-CORE (issue #137): R-072 (LOC-05) модельный реестр.

Реестр моделей: размер (size_gb), квантование (quant), последнее использование (last_used_at / usage_count /
total_tokens), назначение (purposes: chat/vision/STT/TTS/code — `core.providers_profile.MODEL_PURPOSES`).
Фундамент для §8.4/§8.5 (voice/screen потребляют этот реестр).

Персистентность: `data/models/registry.json` — STORAGE_CONTRACT §8.1 envelope
(owner 'core/model_registry', schema_version=1, atomic_write_json, fail closed на unknown schema —
файл НЕ перезаписывается). Runtime-файлы в .gitignore, в git — только data/models/README.md.

`touch()` вызывается из agent_engine._record_run (каждый запуск модели отмечает last_used) — lazy, fail-open.
Секреты НЕ хранятся (SEC-02). Модуль stdlib-only на import.
"""
import os
import threading
import time

from guards import atomic_write_json, load_json_storage, storage_envelope, storage_write_guard
from core import obs
from core.providers_profile import MODEL_PURPOSES, guess_capabilities, guess_purposes, guess_quant, kind_of

REGISTRY_SCHEMA_VERSION = 1
REGISTRY_OWNER = 'core/model_registry'

# lane28 MODEL-MGMT (issue #158, R-095): GGUF-файлы llama.cpp (core/models/manager.py) регистрируются
# под provider 'llamacpp' как kind='local' (вне LOCAL_PROVIDER_IDS — это не HTTP-провайдер).
EXTRA_LOCAL_KINDS = {'llamacpp': 'local'}


def _default_base():
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _model_key(provider, model):
    return '%s/%s' % (str(provider or ''), str(model or ''))


def _now_iso():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def _norm_purposes(purposes):
    if not purposes:
        return []
    if isinstance(purposes, str):
        purposes = [purposes]
    out = []
    for p in purposes:
        p = str(p or '').strip().lower()
        if p in MODEL_PURPOSES and p not in out:
            out.append(p)
    return [p for p in MODEL_PURPOSES if p in out]


class ModelRegistry:
    """In-memory реестр + envelope-персистентность (data/models/registry.json)."""

    def __init__(self, data_dir):
        self.data_dir = os.path.abspath(data_dir)
        os.makedirs(self.data_dir, exist_ok=True)
        self.registry_path = os.path.join(self.data_dir, 'registry.json')
        self._lock = threading.RLock()
        self._models = {}
        self._load_error = ''
        self._load()

    # ---------------------------------------------------------- persistence

    def _load(self):
        res = load_json_storage(self.registry_path, REGISTRY_SCHEMA_VERSION)
        if res['state'] == 'OK' and isinstance(res['data'], dict):
            models = res['data'].get('models')
            if isinstance(models, dict):
                self._models = {str(k): dict(v) for k, v in models.items() if isinstance(v, dict)}
            self._load_error = ''
        elif res['state'] == 'MISSING':
            self._load_error = ''
        else:
            self._load_error = '%s: %s' % (res['state'], res.get('error', ''))

    def _save(self):
        guard_err = storage_write_guard(self.registry_path, REGISTRY_SCHEMA_VERSION)
        if guard_err:
            self._load_error = (self._load_error + ' | ' if self._load_error else '') + guard_err
            return False
        payload = storage_envelope(REGISTRY_OWNER, {'models': self._models}, REGISTRY_SCHEMA_VERSION)
        atomic_write_json(self.registry_path, payload)
        return True

    # ---------------------------------------------------------- CRUD

    def upsert(self, provider, model, size_gb=None, quant=None, purposes=None, name=None, source=None, capabilities=None,
               kind=None, file=None):
        """Создать/обновить запись модели. purposes — подмножество MODEL_PURPOSES (неизвестные отбрасываются).
lane28 R-095: kind — явный override (напр. 'local' для llamacpp), file — dict метаданных GGUF-файла
({path, sha256, repo_id, revision, backend}) из core/models/manager.py; file сохраняется при последующих touch."""
        provider = str(provider or '')
        model = str(model or '')
        if not provider or not model:
            return None
        key = _model_key(provider, model)
        now = _now_iso()
        with self._lock:
            prev = self._models.get(key) or {}
            entry = {
                'provider': provider,
                'model': model,
                'name': str(name or prev.get('name') or key),
                'kind': str(kind or kind_of(provider) or EXTRA_LOCAL_KINDS.get(provider) or prev.get('kind') or ''),
                'size_gb': (round(float(size_gb), 2) if size_gb is not None else prev.get('size_gb')),
                'quant': (str(quant).strip().lower() or None) if quant is not None else (prev.get('quant') or guess_quant(model)),
                'purposes': _norm_purposes(purposes) if purposes is not None else (prev.get('purposes') or guess_purposes(model)),
                'capabilities': sorted(set(capabilities)) if capabilities is not None else (prev.get('capabilities') or sorted(set(guess_capabilities(model)))),
                'source': str(source or prev.get('source') or 'manual'),
                'file': (dict(file) if isinstance(file, dict) else prev.get('file')),
                'last_used_at': prev.get('last_used_at'),
                'usage_count': int(prev.get('usage_count', 0)),
                'total_tokens': int(prev.get('total_tokens', 0)),
                'created_at': prev.get('created_at') or now,
                'updated_at': now,
            }
            self._models[key] = entry
            saved = self._save()
        try:
            obs.emit('models.registry.upsert', 'upsert %s (size_gb=%s quant=%s purposes=%s)' % (
                key, entry['size_gb'], entry['quant'], ','.join(entry['purposes'])),
                level='info', provider=provider, model=model, source=entry['source'])
        except Exception:
            pass
        return {'entry': entry, 'saved': saved, 'load_error': self._load_error}

    def touch(self, provider, model, tokens=0):
        """Отметить использование модели (last_used_at/usage_count/total_tokens). Fail-open: создаёт запись при отсутствии."""
        provider = str(provider or '')
        model = str(model or '')
        if not provider or not model:
            return None
        key = _model_key(provider, model)
        now = _now_iso()
        with self._lock:
            prev = self._models.get(key) or {}
            entry = dict(prev)
            entry.update({
                'provider': provider, 'model': model,
                'name': prev.get('name') or key,
                'kind': prev.get('kind') or kind_of(provider) or EXTRA_LOCAL_KINDS.get(provider),
                'size_gb': prev.get('size_gb'),
                'quant': prev.get('quant') or guess_quant(model),
                'purposes': prev.get('purposes') or guess_purposes(model),
                'capabilities': prev.get('capabilities') or sorted(set(guess_capabilities(model))),
                'source': prev.get('source') or 'engine',
                'last_used_at': now,
                'usage_count': int(prev.get('usage_count', 0)) + 1,
                'total_tokens': int(prev.get('total_tokens', 0)) + max(0, int(tokens or 0)),
                'created_at': prev.get('created_at') or now,
                'updated_at': now,
            })
            self._models[key] = entry
            self._save()
        try:
            obs.inc('models.registry.touch', provider=provider)
        except Exception:
            pass
        return entry

    def sync_probe(self, provider, models):
        """Merge результатов probe (R-069/R-072): [{model, size_gb}] → upsert(source='probe')."""
        added = []
        with self._lock:
            for m in models or []:
                name = str(m.get('model') or '')
                if not name:
                    continue
                res = self.upsert(provider, name, size_gb=m.get('size_gb'), source='probe')
                if res:
                    added.append(res['entry'])
        return added

    def get(self, provider, model):
        with self._lock:
            entry = self._models.get(_model_key(provider, model))
            return dict(entry) if entry else None

    def list(self):
        with self._lock:
            out = [dict(v) for v in self._models.values()]
        out.sort(key=lambda x: (x.get('kind') != 'local', x.get('provider', ''), x.get('model', '')))
        return out

    def remove(self, provider, model):
        key = _model_key(provider, model)
        with self._lock:
            existed = self._models.pop(key, None)
            saved = self._save() if existed is not None else False
        if existed is not None:
            try:
                obs.emit('models.registry.remove', 'remove %s' % key, level='info', provider=provider, model=model)
            except Exception:
                pass
        return {'removed': existed is not None, 'saved': saved}

    def stats(self):
        with self._lock:
            models = list(self._models.values())
            return {
                'models': len(models),
                'local_models': sum(1 for m in models if m.get('kind') == 'local'),
                'total_size_gb': round(sum(float(m.get('size_gb') or 0) for m in models), 2),
                'total_usage_count': sum(int(m.get('usage_count') or 0) for m in models),
                'purposes': {p: sum(1 for m in models if p in (m.get('purposes') or [])) for p in MODEL_PURPOSES},
                'with_file': sum(1 for m in models if isinstance(m.get('file'), dict)),
                'load_error': self._load_error,
                'path': self.registry_path,
            }


_registry = None
_registry_lock = threading.Lock()
_data_dir = None


def default_data_dir():
    base = _data_dir or _default_base()
    return os.path.join(base, 'data', 'models')


def configure(data_dir=None):
    """Тесты/стартап: задать data dir и сбросить singleton."""
    global _data_dir, _registry
    with _registry_lock:
        _data_dir = os.path.abspath(data_dir) if data_dir else None
        _registry = None
        return default_data_dir()


def get_registry():
    global _registry
    with _registry_lock:
        if _registry is None:
            _registry = ModelRegistry(default_data_dir())
        return _registry


def set_registry(r):
    global _registry
    with _registry_lock:
        _registry = r
        return _registry


def reset():
    """Сброс singleton (tests)."""
    global _registry
    with _registry_lock:
        _registry = None
