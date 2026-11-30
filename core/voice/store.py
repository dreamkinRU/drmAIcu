# -*- coding: utf-8 -*-
"""core.voice.store — конфиг, cloud-consent, journal и каталог моделей voice (data/voice/**).

data/voice/models/ и data/voice/keys/ — runtime (бинарники/ключи, не коммитятся, см. .gitignore);
в репозитории лежат только README.md и models.json (каталог: что и куда класть).
Journal — append-only JSONL с redaction (SEC-02) и cap по размеру. Consent (R-037) — явный opt-in,
по умолчанию ВЫКЛ.
"""
import json
import os
import re
import threading
from datetime import datetime, timezone

from . import VOICE_DIR, CATALOG_PATH

MAX_JOURNAL_BYTES = 5 * 1024 * 1024
MAX_JOURNAL_READ = 500

VOICE_LANGUAGE = 'ru'  # RU-only голосовой интерфейс (решение владельца 30.11.2026, §12.3 п.2)

DEFAULT_CONFIG = {
    'language': VOICE_LANGUAGE,
    'asr': {
        'preferred_tier': 'medium',
        'max_audio_sec': 30,
        'long_audio_sec': 8,
        'hybrid_confidence': 0.6,
        'vram_evict_threshold': 0.85,
        'max_loaded_models': 2,
        'audit': {
            'wer_target': 0.12,
            'p95_ms_target': 1500,
            'report_file': 'stt_audit.json',
        },
    },
    'vad': {
        'enabled': True,
        'sample_rate': 16000,
        'energy_threshold': 0.02,
        'min_speech_ms': 250,
        'hangover_ms': 400,
        'frame_ms': 30,
        'push_to_talk': True,
        'wake_word': {'enabled': False},
    },
    'tts': {
        'enabled': True,
        'voice': 'ru-RU-dmitri-medium',
        'speed': 1.0,
        'min_speed': 0.5,
        'max_speed': 2.0,
    },
    'cloud_asr': {
        'enabled': False,
        'provider': '',
        'url': '',
        'timeout_sec': 30,
    },
    'loop': {
        'synthesize_answers': True,
        'max_answer_chars': 600,
    },
}

_SECRET_KEY_RE = re.compile(r'(?i)(password|passwd|token|secret|api[_-]?key|authorization|credential)')

_lock = threading.RLock()


def _redact(value):
    try:
        from api.shared import redact_text
        return redact_text(value)
    except Exception:
        text = str(value or '')
        return _SECRET_KEY_RE.sub('***', text)


def redact_obj(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            key = str(k)
            if isinstance(v, str):
                out[key] = '***' if _SECRET_KEY_RE.search(key) else _redact(v)
            else:
                out[key] = redact_obj(v)
        return out
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v) for v in obj]
    if isinstance(obj, str):
        return _redact(obj)
    return obj


def _deep_merge(base, extra):
    out = dict(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _atomic_write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='') as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _atomic_write_json(path, obj):
    _atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2))


def _read_json(path, default):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, (dict, list)) else default
    except Exception:
        return default


def load_config(base_dir=None):
    base = base_dir or VOICE_DIR
    stored = _read_json(os.path.join(base, 'config.json'), {})
    merged = _deep_merge(DEFAULT_CONFIG, stored if isinstance(stored, dict) else {})
    merged['language'] = VOICE_LANGUAGE  # RU-only (решение владельца, §12.3 п.2)
    return merged


def save_config(cfg, base_dir=None):
    base = base_dir or VOICE_DIR
    merged = _deep_merge(DEFAULT_CONFIG, cfg if isinstance(cfg, dict) else {})
    merged['language'] = VOICE_LANGUAGE  # RU-only: любой другой язык принудительно 'ru'
    with _lock:
        _atomic_write_json(os.path.join(base, 'config.json'), merged)
    return merged


def get_consent(base_dir=None):
    base = base_dir or VOICE_DIR
    data = _read_json(os.path.join(base, 'consent.json'), {})
    if not isinstance(data, dict):
        data = {}
    return {
        'enabled': bool(data.get('enabled')),
        'note': str(data.get('note') or ''),
        'at': str(data.get('at') or ''),
    }


def set_consent(enabled, note='', base_dir=None):
    base = base_dir or VOICE_DIR
    consent = {
        'enabled': bool(enabled),
        'note': _redact(str(note or '')[:500]),
        'at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
    }
    with _lock:
        _atomic_write_json(os.path.join(base, 'consent.json'), consent)
    return consent


def _ts_now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def journal_append(entry, base_dir=None):
    base = base_dir or VOICE_DIR
    path = os.path.join(base, 'journal.jsonl')
    row = dict(entry or {})
    row['ts'] = _ts_now()
    row = redact_obj(row)
    line = json.dumps(row, ensure_ascii=False, default=str)
    with _lock:
        os.makedirs(base, exist_ok=True)
        with open(path, 'a', encoding='utf-8', newline='') as f:
            f.write(line + '\n')
            f.flush()
            os.fsync(f.fileno())
        try:
            if os.path.getsize(path) > MAX_JOURNAL_BYTES:
                with open(path, 'r', encoding='utf-8') as f:
                    lines = f.readlines()
                keep = lines[-(MAX_JOURNAL_READ):]
                _atomic_write_text(path, ''.join(keep))
        except OSError:
            pass
    return row


def journal_read(limit=50, base_dir=None):
    base = base_dir or VOICE_DIR
    path = os.path.join(base, 'journal.jsonl')
    try:
        with open(path, 'r', encoding='utf-8') as f:
            lines = f.readlines()
    except OSError:
        return []
    try:
        limit = max(1, min(int(limit), MAX_JOURNAL_READ))
    except (TypeError, ValueError):
        limit = 50
    rows = []
    for ln in lines[-limit:]:
        ln = ln.strip()
        if not ln:
            continue
        try:
            rows.append(json.loads(ln))
        except ValueError:
            continue
    return rows


def load_catalog(base_dir=None):
    base = base_dir or VOICE_DIR
    data = _read_json(os.path.join(base, 'models.json'), {})
    if not isinstance(data, dict) or not data:
        data = _read_json(CATALOG_PATH, {})
    return data if isinstance(data, dict) else {}


def installed_models(base_dir=None):
    """Каталог моделей + флаг installed (файл лежит в data/voice/models/**). Бинарники не читаем, только stat."""
    base = base_dir or VOICE_DIR
    catalog = load_catalog(base)
    models_dir = os.path.join(base, 'models')
    out = []
    asr = catalog.get('asr') or {}
    for tier, info in (asr.get('tiers') or {}).items():
        rel = (info or {}).get('file') or ((info or {}).get('model') or tier)
        path = os.path.join(models_dir, 'asr', rel)
        out.append({
            'id': tier,
            'kind': 'asr',
            'tier': tier,
            'model': (info or {}).get('model', ''),
            'vram_gb': (info or {}).get('vram_gb'),
            'repo': (info or {}).get('repo', ''),
            'file': os.path.relpath(path, base),
            'installed': os.path.isfile(path),
            'bytes': os.path.getsize(path) if os.path.isfile(path) else 0,
        })
    tts = catalog.get('tts') or {}
    for voice in tts.get('voices') or []:
        rel = voice.get('file') or voice.get('id')
        path = os.path.join(models_dir, 'tts', rel)
        out.append({
            'id': voice.get('id', ''),
            'kind': 'tts',
            'voice': voice.get('id', ''),
            'language': voice.get('language', ''),
            'url': voice.get('url', ''),
            'file': os.path.relpath(path, base),
            'installed': os.path.isfile(path),
            'bytes': os.path.getsize(path) if os.path.isfile(path) else 0,
        })
    ww = catalog.get('wakeword') or {}
    for name, info in (ww.get('models') or {}).items():
        rel = (info or {}).get('file') or (name + '.onnx')
        path = os.path.join(models_dir, 'wakeword', rel)
        out.append({
            'id': name,
            'kind': 'wakeword',
            'file': os.path.relpath(path, base),
            'url': (info or {}).get('url', ''),
            'installed': os.path.isfile(path),
            'bytes': os.path.getsize(path) if os.path.isfile(path) else 0,
        })
    return out


def redacted_config(cfg):
    return redact_obj(cfg)


def save_runtime_json(name, obj, base_dir=None):
    """Runtime-JSON в data/voice/ (например stt_audit.json, R-080): atomic write; имя — простое имя файла, без путей."""
    base = base_dir or VOICE_DIR
    name = os.path.basename(str(name or ''))
    if not name:
        raise ValueError('bad runtime json name: %r' % (name,))
    with _lock:
        _atomic_write_json(os.path.join(base, name), obj)
    return obj


def load_runtime_json(name, default=None, base_dir=None):
    """Чтение runtime-JSON из data/voice/ (default при отсутствии/повреждении)."""
    base = base_dir or VOICE_DIR
    name = os.path.basename(str(name or ''))
    if not name:
        return default
    return _read_json(os.path.join(base, name), default)
