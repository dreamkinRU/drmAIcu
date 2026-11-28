# -*- coding: utf-8 -*-
"""core.screen.vision — R-046 SCREEN-01: локальная vision-модель (Qwen2-VL или LLaVA-NeXT) для структурного описания UI.

Контракт: describe(image_png: bytes, prompt: str, model: str | None = None)
    -> {"text": str, "elements": [...], "model": str, "vram_mb": int}
(+ tier/elapsed_ms). vram_mb = занятая VRAM после вызова (MB), -1 если платформа не поддерживает мониторинг.

Local-first, VRAM-aware (паттерн core/voice/asr.py): tiers small/large, выбор по свободной VRAM,
при usage >= порога (0.85) — small + выгрузка остальных (Ollama keep_alive=0), метрика vram_budget_utilization < 85% sustained.
Модель грузится лениво (Ollama держит в VRAM после первого chat); облака НЕТ.
HTTP к Ollama — через requests (lazy), инъектируется http_post для тестов. Метрики OBS: screen.vision.*.
"""
import base64
import json
import re
import threading
import time
from collections import OrderedDict

from core import obs as _obs
from . import journal_append, load_config, load_catalog, ollama_base_url

VISION_TIERS = {
    'small': {'model': 'qwen2-vl-2b-instruct', 'vram_gb': 4.0,
              'repo': 'https://huggingface.co/Qwen/Qwen2-VL-2B-Instruct'},
    'large': {'model': 'qwen2-vl-7b-instruct', 'vram_gb': 9.0,
              'repo': 'https://huggingface.co/Qwen/Qwen2-VL-7B-Instruct'},
}
TIER_ORDER = ('small', 'large')

ELEMENTS_HINT = (
    'Ответь СТРОГО JSON: {"summary": "краткое описание экрана", "elements": '
    '[{"label": "подпись", "role": "button|input|text|window|other", "bbox": [x0, y0, x1, y1]}]}, '
    'где bbox — нормализованные координаты 0..1 (доля ширины/высоты).'
)


class VisionUnavailable(RuntimeError):
    """Vision-бэкенд недоступен (нет Ollama/модели/фейла)."""


def vram_usage(resources=None):
    """Доля занятой VRAM 0..1 или None, если платформа не поддерживается («unsupported != 0»)."""
    res = resources if resources is not None else _obs.sample_resources()
    v = (res or {}).get('vram') or {}
    if not v.get('supported') or not v.get('total_gb'):
        return None
    try:
        return float(v.get('used_gb') or 0) / float(v['total_gb'])
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def vram_used_mb(resources=None):
    """Занятая VRAM в MB (int) или -1, если мониторинг недоступен."""
    res = resources if resources is not None else _obs.sample_resources()
    v = (res or {}).get('vram') or {}
    if not v.get('supported'):
        return -1
    try:
        return int(round(float(v.get('used_gb') or 0) * 1024))
    except (TypeError, ValueError):
        return -1


def _free_vram_gb(resources=None):
    res = resources if resources is not None else _obs.sample_resources()
    v = (res or {}).get('vram') or {}
    if not v.get('supported') or not v.get('total_gb'):
        return None
    try:
        return max(0.0, float(v['total_gb']) - float(v.get('used_gb') or 0))
    except (TypeError, ValueError):
        return None


def pick_tier(preferred=None, resources=None, cfg=None):
    """VRAM-aware выбор tier: usage >= порога -> small; иначе самый большой tier, что влезает в free VRAM."""
    cfg = cfg or load_config()
    vcfg = cfg.get('vision') or {}
    threshold = float(vcfg.get('vram_evict_threshold', 0.85))
    usage = vram_usage(resources)
    if usage is not None and usage >= threshold:
        return 'small'
    free = _free_vram_gb(resources)
    if free is None:
        pref = preferred or vcfg.get('preferred_tier') or 'small'
        return pref if pref in VISION_TIERS else 'small'
    best = 'small'
    for tier in TIER_ORDER:
        if float(VISION_TIERS[tier]['vram_gb']) <= free:
            best = tier
    pref = preferred or vcfg.get('preferred_tier')
    if pref in VISION_TIERS and float(VISION_TIERS[pref]['vram_gb']) <= free and TIER_ORDER.index(pref) > TIER_ORDER.index(best):
        return pref
    return best


def tier_of_model(model):
    for tier, info in VISION_TIERS.items():
        if model == info['model']:
            return tier
    return None


def _default_http_post(url, payload, timeout):
    import requests
    r = requests.post(url, json=payload, timeout=timeout)
    r.raise_for_status()
    return r.json()


def ollama_models(base_url=None, http_get=None):
    """Список моделей локального Ollama (GET /api/tags); пустой список при недоступности."""
    base = (base_url or ollama_base_url()).rstrip('/')
    getter = http_get
    if getter is None:
        def getter(u, timeout):
            import requests
            r = requests.get(u, timeout=timeout)
            r.raise_for_status()
            return r.json()
    try:
        data = getter(base + '/api/tags', timeout=3)
        return [m.get('name', '') for m in (data or {}).get('models', []) if m.get('name')]
    except Exception as e:
        _obs.emit('screen.vision', 'ollama /api/tags failed', level='warning', error=str(e)[:120])
        return []


_JSON_BLOCK_RE = re.compile(r'(\{.*\}|\[.*\])', re.S)


def parse_elements(text):
    """Ленient-парсинг ответа VLM: (summary, elements). JSON-блок в тексте или fallback elements=[]."""
    raw = str(text or '')
    m = _JSON_BLOCK_RE.search(raw)
    if m:
        try:
            data = json.loads(m.group(1))
        except ValueError:
            data = None
        if isinstance(data, dict):
            summary = str(data.get('summary') or '')
            elements = data.get('elements')
            if isinstance(elements, list):
                clean = []
                for el in elements:
                    if not isinstance(el, dict):
                        continue
                    bbox = el.get('bbox')
                    if not (isinstance(bbox, (list, tuple)) and len(bbox) == 4):
                        bbox = None
                    clean.append({'label': str(el.get('label') or '')[:200],
                                  'role': str(el.get('role') or 'other')[:40],
                                  'bbox': [round(float(v), 4) for v in bbox] if bbox else None})
                return summary, clean
        if isinstance(data, list):
            return '', [{'label': str(el.get('label') or '')[:200] if isinstance(el, dict) else str(el)[:200],
                         'role': 'other', 'bbox': None} for el in data if isinstance(el, dict)] or []
    return raw.strip(), []


class VisionManager:
    """VRAM-aware VLM через локальный Ollama: ленивая «загрузка» (chat), eviction при VRAM >= порога (keep_alive=0)."""

    def __init__(self, base_dir=None, resources_fn=None, http_post=None, http_get=None):
        self._base_dir = base_dir
        self._resources_fn = resources_fn or (lambda: _obs.sample_resources())
        self._http_post = http_post or _default_http_post
        self._http_get = http_get
        self._loaded = OrderedDict()
        self._lock = threading.RLock()

    def _cfg(self):
        return load_config(self._base_dir)

    def _base_url(self):
        return ollama_base_url()

    def _maybe_evict(self, keep_model=None):
        cfg = self._cfg().get('vision') or {}
        threshold = float(cfg.get('vram_evict_threshold', 0.85))
        usage = vram_usage(self._resources_fn())
        if usage is None:
            return
        _obs.gauge('screen.vram.utilization', round(usage, 4))
        if usage < threshold:
            return
        with self._lock:
            for model in list(self._loaded.keys()):
                if model == keep_model:
                    continue
                self._loaded.pop(model, None)
                self._unload_model(model)
                _obs.emit('screen.vision.evict', 'VRAM eviction vision model', level='warning',
                          model=model, vram_usage=round(usage, 3))

    def _unload_model(self, model):
        """Best-effort выгрузка модели из VRAM Ollama (keep_alive=0)."""
        try:
            self._http_post(self._base_url() + '/api/generate',
                            {'model': model, 'keep_alive': 0, 'prompt': ''},
                            timeout=10)
        except Exception as e:
            _obs.emit('screen.vision.unload', 'unload failed (best-effort)', level='warning',
                      model=model, error=str(e)[:120])

    def _resolve_model(self, model):
        cfg = self._cfg().get('vision') or {}
        catalog = load_catalog(self._base_dir)
        tiers = dict(VISION_TIERS)
        for tier, info in (catalog.get('vision', {}).get('tiers') or {}).items():
            if info.get('model'):
                tiers[tier] = {'model': info['model'], 'vram_gb': float(info.get('vram_gb') or VISION_TIERS.get(tier, {}).get('vram_gb', 4.0))}
        if model:
            return model, tier_of_model(model) or 'custom'
        tier = pick_tier(cfg.get('preferred_tier'), resources=self._resources_fn(), cfg=self._cfg())
        return tiers[tier]['model'], tier

    def describe(self, image_png, prompt, model=None):
        if not image_png or not image_png.startswith(b'\x89PNG'):
            raise VisionUnavailable('ожидается PNG (\\x89PNG signature)')
        prompt = str(prompt or '').strip()
        if not prompt:
            raise VisionUnavailable('пустой prompt')
        model_name, tier = self._resolve_model(model)
        installed = ollama_models(base_url=self._base_url(), http_get=self._http_get)
        if installed and model_name not in installed and not any(m.startswith(model_name) for m in installed):
            raise VisionUnavailable('модель %r не установлена в локальном Ollama (ollama pull %s)' % (model_name, model_name))
        cfg = self._cfg().get('vision') or {}
        self._maybe_evict(keep_model=model_name)
        with self._lock:
            self._loaded[model_name] = time.time()
            self._loaded.move_to_end(model_name)
        payload = {
            'model': model_name,
            'messages': [{'role': 'user', 'content': prompt + '\n\n' + ELEMENTS_HINT,
                          'images': [base64.b64encode(image_png).decode('ascii')]}],
            'stream': False,
            'options': {'num_ctx': int(cfg.get('num_ctx', 8192))},
        }
        t0 = time.perf_counter()
        try:
            data = self._http_post(self._base_url() + '/api/chat', payload, timeout=float(cfg.get('timeout_sec', 120)))
        except Exception as e:
            _obs.emit('screen.vision', 'vision chat failed', level='error', model=model_name, error=str(e)[:120])
            raise VisionUnavailable('Ollama chat failed: %s' % str(e)[:200])
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        message = ((data or {}).get('message') or {})
        raw_text = str(message.get('content') or '')
        summary, elements = parse_elements(raw_text)
        text = summary or raw_text.strip()
        resources = self._resources_fn()
        vmb = vram_used_mb(resources)
        usage = vram_usage(resources)
        if usage is not None:
            _obs.gauge('screen.vram.utilization', round(usage, 4))
        _obs.inc('screen.vision.runs', model=model_name, tier=tier)
        _obs.gauge('screen.vision.last_ms', elapsed_ms)
        _obs.gauge('screen.vision.vram_mb.last', vmb)
        _obs.gauge('screen.vision.elements.last', len(elements))
        _obs.emit('screen.vision', 'described via %s (%s)' % (model_name, tier), model=model_name, tier=tier,
                  elements=len(elements), chars=len(text), elapsed_ms=elapsed_ms, vram_mb=vmb)
        journal_append({'kind': 'vision', 'model': model_name, 'tier': tier,
                        'prompt_chars': len(prompt), 'chars': len(text), 'elements': len(elements),
                        'elapsed_ms': elapsed_ms, 'vram_mb': vmb}, base_dir=self._base_dir)
        if cfg.get('unload_after_run', True):
            with self._lock:
                self._loaded.pop(model_name, None)
            self._unload_model(model_name)
        return {'text': text, 'elements': elements, 'model': model_name, 'vram_mb': vmb,
                'tier': tier, 'elapsed_ms': elapsed_ms, 'raw': raw_text[:4000]}


_MANAGER = None
_MANAGER_LOCK = threading.Lock()


def get_manager():
    global _MANAGER
    with _MANAGER_LOCK:
        if _MANAGER is None:
            _MANAGER = VisionManager()
        return _MANAGER


def describe(image_png: bytes, prompt: str, model: str = None):
    return get_manager().describe(image_png, prompt, model=model)
