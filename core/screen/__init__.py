# -*- coding: utf-8 -*-
"""core.screen — захват экрана + локальная vision + OCR drmAIcu (Phase C, lane4 SCREEN-CAP: R-046/R-047, issue #106).

Local-first, VRAM-aware: capture (mss -> PIL.ImageGrab -> pyautogui, кэш скриншотов data/screen/shots),
vision-модели Qwen2-VL (или LLaVA-NeXT) tiers small/large через локальный Ollama с VRAM-aware выбором
и выгрузкой (keep_alive=0) при VRAM >= 85%, OCR-цепочка Tesseract -> PaddleOCR. Облако — НЕТ.
Модули stdlib-only на import; тяжёлые зависимости (mss / pillow / pyautogui / paddleocr / requests
для Ollama) — lazy import внутри функций. В тестах — моки/fixtures без скачивания моделей.
"""
import json
import os
import re
import threading
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCREEN_DIR = os.path.join(BASE, 'data', 'screen')
SHOTS_DIR = os.path.join(SCREEN_DIR, 'shots')
MODELS_DIR = os.path.join(SCREEN_DIR, 'models')
INDEX_DIR = os.path.join(SCREEN_DIR, 'index')
UIA_AUDIT_PATH = os.path.join(SCREEN_DIR, 'uia_audit.json')
CONFIG_PATH = os.path.join(SCREEN_DIR, 'config.json')
JOURNAL_PATH = os.path.join(SCREEN_DIR, 'journal.jsonl')
CATALOG_PATH = os.path.join(SCREEN_DIR, 'models.json')

MAX_JOURNAL_BYTES = 5 * 1024 * 1024
MAX_JOURNAL_READ = 500
MAX_SHOTS = 20

DEFAULT_CONFIG = {
    'capture': {
        'monitor': 0,
        'cache': True,
        'max_shots': MAX_SHOTS,
    },
    'vision': {
        'preferred_tier': 'small',
        'allow_cloud': False,  # lane55 R-176: local VLM first, cloud — только opt-in
        'max_image_px': 1920,
        'vram_evict_threshold': 0.85,
        'unload_after_run': True,
        'timeout_sec': 120,
        'num_ctx': 8192,
    },
    'ocr': {
        'engines': ['tesseract', 'paddleocr'],
        'langs': 'rus+eng',
        'min_conf': 0.0,
        'paddle_lang': 'ru',
    },
    'uia': {
        'max_apps': 12,
        'max_depth': 6,
        'max_nodes': 400,
        'interactive_min': 1,
        'sample_max': 8,
    },
    'index': {
        'max_entries': 50,
        'max_elements': 200,
        'query_limit_max': 50,
        'history_scan': 5,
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
    base = base_dir or SCREEN_DIR
    stored = _read_json(os.path.join(base, 'config.json'), {})
    return _deep_merge(DEFAULT_CONFIG, stored if isinstance(stored, dict) else {})


def save_config(cfg, base_dir=None):
    base = base_dir or SCREEN_DIR
    merged = _deep_merge(DEFAULT_CONFIG, cfg if isinstance(cfg, dict) else {})
    with _lock:
        _atomic_write_json(os.path.join(base, 'config.json'), merged)
    return merged


def redacted_config(cfg):
    return redact_obj(cfg)


def _ts_now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def journal_append(entry, base_dir=None):
    base = base_dir or SCREEN_DIR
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
    base = base_dir or SCREEN_DIR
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
    base = base_dir or SCREEN_DIR
    data = _read_json(os.path.join(base, 'models.json'), {})
    if not isinstance(data, dict) or not data:
        data = _read_json(CATALOG_PATH, {})
    return data if isinstance(data, dict) else {}


def ollama_base_url(base_dir=None):
    """Базовый URL локального Ollama из settings.json (ключ ollama_url), env DRMAICU_OLLAMA_URL, default localhost."""
    env = os.environ.get('DRMAICU_OLLAMA_URL', '').strip()
    if env:
        return env.rstrip('/')
    cfg = _read_json(os.path.join(BASE, 'settings.json'), {})
    if isinstance(cfg, dict) and cfg.get('ollama_url'):
        return str(cfg['ollama_url']).rstrip('/')
    return 'http://localhost:11434'


def installed_models(base_dir=None):
    """Каталог моделей + флаг installed: vision-модели проверяются по файлам в data/screen/models/** и по /api/tags Ollama (best-effort, без сети в тестах)."""
    base = base_dir or SCREEN_DIR
    catalog = load_catalog(base)
    models_dir = os.path.join(base, 'models')
    out = []
    vision = catalog.get('vision') or {}
    for tier, info in (vision.get('tiers') or {}).items():
        rel = (info or {}).get('file') or ((info or {}).get('model') or tier)
        path = os.path.join(models_dir, 'vision', rel)
        out.append({
            'id': tier,
            'kind': 'vision',
            'tier': tier,
            'model': (info or {}).get('model', ''),
            'vram_gb': (info or {}).get('vram_gb'),
            'repo': (info or {}).get('repo', ''),
            'file': os.path.relpath(path, base),
            'installed': os.path.isfile(path),
            'bytes': os.path.getsize(path) if os.path.isfile(path) else 0,
        })
    for alt in vision.get('alternatives') or []:
        rel = (alt or {}).get('file') or (alt.get('model') or alt.get('id') or 'model')
        path = os.path.join(models_dir, 'vision', rel)
        out.append({
            'id': alt.get('id', ''),
            'kind': 'vision',
            'tier': 'alternative',
            'model': alt.get('model', ''),
            'vram_gb': alt.get('vram_gb'),
            'repo': alt.get('repo', ''),
            'file': os.path.relpath(path, base),
            'installed': os.path.isfile(path),
            'bytes': os.path.getsize(path) if os.path.isfile(path) else 0,
        })
    ocr_cfg = catalog.get('ocr') or {}
    for engine, info in (ocr_cfg.get('engines') or {}).items():
        out.append({
            'id': engine,
            'kind': 'ocr',
            'engine': engine,
            'langs': (info or {}).get('langs', ''),
            'file': (info or {}).get('file', ''),
            'installed': False,
            'bytes': 0,
        })
    return out
