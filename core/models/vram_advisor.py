# -*- coding: utf-8 -*-
"""core.models.vram_advisor — lane28 MODEL-MGMT (issue #158): R-098 (LOCAL-04) VRAM offload-advisor.

Автоподбор `n_gpu_layers` под доступную VRAM и размер модели/контекст (рекомендация в UI ПЕРЕД запуском):

- Замер VRAM — `core.obs.sample_resources()` (nvidia-smi) + занятые claims R-071
  (`core.providers_profile.resource_view()`): budget = free − reserve − claims.
- Эвристика: веса = params_b × bytes_per_param(quant) (или size_gb файла ≈ веса);
  архитектура из params_b: hidden ≈ 4096·(pb/7)^0.25 (clamp 1024..16384), layers ≈ 32·(pb/7)^0.5 (clamp 8..320);
  KV-cache на токен = 4·layers·hidden байт (K,V × fp16) × safety 1.25.
- n_gpu_layers = floor(budget / (layer_gb + kv_gb/layers)), clamp [0, layers];
  mode: full (все слои на GPU) / partial / cpu (0 слоёв) / unknown.
- Принцип OBS-01 «unsupported ≠ 0»: без nvidia-smi (vram=null) advisor fail-open →
  `n_gpu_layers = -1` (llama.cpp: все слои на GPU), mode='unknown', fits=None — НЕ 0.

Метрики OBS-01: событие `models.advisor.recommend`, counter `models.advisor.recommendations`,
gauge `models.advisor.n_gpu_layers.last`. Read-only (никаких записей на диск).

Модуль stdlib-only на import.
"""
import math
import re

from core import obs

# bytes per param по квантованию (оценка для GGUF: q4 ~0.5 + overhead и т.п.)
QUANT_BPP = {
    'q4_0': 0.50, 'q4_1': 0.56, 'q4_k_m': 0.55, 'q4_k_s': 0.52,
    'q5_0': 0.66, 'q5_1': 0.72, 'q5_k_m': 0.70, 'q5_k_s': 0.68,
    'q6_k': 0.80, 'q8_0': 1.05, 'fp8': 1.05, 'fp8_e4m3': 1.05,
    'fp16': 2.0, 'f16': 2.0, 'bf16': 2.0, 'fp32': 4.0, 'f32': 4.0,
}
DEFAULT_BPP = 0.55  # ~q4_k_m, если квант неизвестен
KV_SAFETY = 1.25
DEFAULT_RESERVE_GB = 1.0
DEFAULT_CONTEXT_TOKENS = 8192

_GIB = 1024.0 ** 3


def quant_bpp(quant):
    """bytes/param по имени кванта (q4_k_m, q8_0, fp16...) или None."""
    q = str(quant or '').strip().lower()
    if not q:
        return None
    if q in QUANT_BPP:
        return QUANT_BPP[q]
    m = re.match(r'^q(\d)', q)
    if m:
        n = int(m.group(1))
        return {4: 0.55, 5: 0.70, 6: 0.80, 8: 1.05}.get(n, DEFAULT_BPP)
    if q.startswith('fp8') or q.startswith('e4m3'):
        return QUANT_BPP['fp8']
    if q in ('fp16', 'f16', 'bf16'):
        return 2.0
    if q in ('fp32', 'f32'):
        return 4.0
    return None


def estimate_arch(params_b):
    """(layers, hidden) из params_b. Масштабирование: hidden ≈ 4096·(pb/7)^0.25, layers ≈ 32·(pb/7)^0.5
    (проверка: 7B → 32×4096 ≈ 6.4B параметров; 70B → ~101×7280 ≈ 64B — близко к реальным архитектурам)."""
    pb = float(params_b)
    if pb <= 0:
        return None, None
    hidden = max(1024, min(16384, round(4096 * (pb / 7.0) ** 0.25)))
    layers = max(8, min(320, round(32 * (pb / 7.0) ** 0.5)))
    return layers, hidden


def kv_bytes_per_token(layers, hidden, safety=KV_SAFETY):
    """KV-cache на 1 токен: K,V × 2 байта (fp16) × hidden × layers × safety."""
    return 4.0 * layers * hidden * safety


def _parse_params_b(value):
    """'7b'/'7B'/'0.5b' → 7.0 / 0.5 (mlrd); None если не распарсили."""
    m = re.match(r'^\s*([0-9]+(?:\.[0-9]+)?)\s*[bB]\s*$', str(value or ''))
    if m:
        return float(m.group(1))
    try:
        return float(value) if value else None
    except (TypeError, ValueError):
        return None


def advise(size_gb=None, params_b=None, quant=None, context_tokens=DEFAULT_CONTEXT_TOKENS,
           vram_free_gb=None, vram_total_gb=None, vram_supported=None, reserve_gb=DEFAULT_RESERVE_GB,
           claims_gb=0.0):
    """R-098: рекомендация n_gpu_layers. Возвращает dict с mode/launch/оценками (см. module docstring)."""
    bpp = quant_bpp(quant) or DEFAULT_BPP
    pb = _parse_params_b(params_b)
    sg = None
    try:
        sg = float(size_gb) if size_gb is not None else None
    except (TypeError, ValueError):
        sg = None
    if pb is None and sg is not None:
        pb = sg * _GIB / 1e9 / bpp  # file size (GiB) ≈ weights → params_b (mlrd)
    if pb is not None and sg is None:
        sg = round(pb * 1e9 * bpp / _GIB, 2)  # weights_gb (GiB)
    weights_gb = sg if sg is not None else (round(pb * 1e9 * bpp / _GIB, 2) if pb is not None else None)
    layers, hidden = estimate_arch(pb) if pb is not None else (None, None)
    try:
        ctx = max(512, min(int(context_tokens or DEFAULT_CONTEXT_TOKENS), 1048576))
    except (TypeError, ValueError):
        ctx = DEFAULT_CONTEXT_TOKENS
    kv_gb = None
    if layers and hidden:
        kv_gb = round(kv_bytes_per_token(layers, hidden) * ctx / _GIB, 3)
    try:
        reserve = max(0.0, float(reserve_gb if reserve_gb is not None else DEFAULT_RESERVE_GB))
    except (TypeError, ValueError):
        reserve = DEFAULT_RESERVE_GB
    try:
        claims = max(0.0, float(claims_gb or 0.0))
    except (TypeError, ValueError):
        claims = 0.0

    out = {
        'ok': True,
        'model': {'size_gb': (round(sg, 2) if sg is not None else None), 'params_b': (round(pb, 2) if pb is not None else None),
                  'quant': str(quant or '') or None, 'bpp': bpp, 'weights_gb': weights_gb,
                  'layers': layers, 'hidden': hidden, 'context_tokens': ctx, 'kv_gb': kv_gb},
        'vram': {'supported': bool(vram_supported) if vram_supported is not None else None,
                 'free_gb': vram_free_gb, 'total_gb': vram_total_gb},
        'reserve_gb': round(reserve, 2), 'claims_gb': round(claims, 2),
        'n_gpu_layers': None, 'max_layers': layers, 'mode': 'unknown', 'fits': None,
        'est_vram_gb': None, 'layer_gb': None, 'budget_gb': None,
        'launch': None, 'reason': '',
    }
    if vram_supported is False or vram_free_gb is None:
        # OBS-01: unsupported ≠ 0 → fail-open, n_gpu_layers=-1 (все слои, llama.cpp)
        out['mode'] = 'unknown'
        out['n_gpu_layers'] = -1
        out['launch'] = {'n_gpu_layers': -1, 'n_ctx': ctx}
        out['reason'] = ('VRAM недоступен (unsupported ≠ 0, OBS-01): fail-open → n_gpu_layers=-1 (все слои на GPU, llama.cpp); '
                         'после замера (nvidia-smi) advisor пересчитает budget')
        return out
    free = float(vram_free_gb)
    budget = round(free - reserve - claims, 2)
    out['budget_gb'] = budget
    if weights_gb is None or not layers:
        out['mode'] = 'unknown'
        out['n_gpu_layers'] = -1
        out['launch'] = {'n_gpu_layers': -1, 'n_ctx': ctx}
        out['reason'] = 'недостаточно данных о модели (size_gb/params_b) — fail-open n_gpu_layers=-1'
        return out
    layer_gb = weights_gb / layers
    kv_per_layer = (kv_gb or 0.0) / layers
    per_layer = layer_gb + kv_per_layer
    out['layer_gb'] = round(layer_gb, 3)
    n = int(budget // per_layer) if per_layer > 0 else layers
    n = max(0, min(layers, n))
    out['n_gpu_layers'] = n
    out['est_vram_gb'] = round(n * per_layer, 2)
    out['launch'] = {'n_gpu_layers': n, 'n_ctx': ctx}
    if n >= layers:
        out['mode'] = 'full'
        out['fits'] = True
        out['reason'] = 'вся модель + KV(%d токенов) помещается в свободную VRAM (budget %.1f GB ≥ %.2f GB)' % (ctx, budget, weights_gb + (kv_gb or 0.0))
    elif n > 0:
        out['mode'] = 'partial'
        out['fits'] = False
        out['reason'] = 'на GPU влезает %d/%d слоёв (budget %.1f GB, слой+KV ≈ %.3f GB) — остальное в RAM (медленнее)' % (n, layers, budget, per_layer)
    else:
        out['mode'] = 'cpu'
        out['fits'] = False
        out['reason'] = 'свободной VRAM не хватает даже на 1 слой (budget %.1f GB < %.3f GB) — запуск на CPU' % (budget, per_layer)
    return out


def sample_vram():
    """Замер VRAM через core.obs (unsupported → supported=False, free=None — не 0, OBS-01)."""
    try:
        vram = obs.sample_resources().get('vram') or {}
    except Exception:
        vram = {}
    supported = bool(vram.get('supported'))
    used, total = vram.get('used_gb'), vram.get('total_gb')
    free = round(float(total) - float(used), 1) if supported and total is not None and used is not None else None
    return {'supported': supported, 'used_gb': used if supported else None,
            'total_gb': total if supported else None, 'free_gb': free, 'gpus': vram.get('gpus', 0)}


def claims_occupied_gb():
    """Занятая VRAM по claims R-071 (read-only)."""
    try:
        from core import providers_profile as pp
        return round(float((pp.resource_view() or {}).get('vram_occupied_claims_gb') or 0), 2)
    except Exception:
        return 0.0


def recommend(provider=None, model=None, size_gb=None, params_b=None, quant=None,
              context_tokens=DEFAULT_CONTEXT_TOKENS, reserve_gb=DEFAULT_RESERVE_GB):
    """R-098: рекомендация для модели из registry (size_gb/quant) или ad-hoc параметров + замер VRAM/claims."""
    reg_size = reg_quant = None
    if provider and model:
        try:
            from core import model_registry as mr
            entry = mr.get_registry().get(str(provider), str(model)) or {}
            reg_size = entry.get('size_gb')
            reg_quant = entry.get('quant')
        except Exception:
            entry = {}
    sg = size_gb if size_gb is not None else reg_size
    q = quant or reg_quant
    v = sample_vram()
    res = advise(size_gb=sg, params_b=params_b, quant=q, context_tokens=context_tokens,
                 vram_free_gb=v['free_gb'], vram_total_gb=v['total_gb'], vram_supported=v['supported'],
                 reserve_gb=reserve_gb, claims_gb=claims_occupied_gb())
    res['source'] = {'provider': provider, 'model': model,
                     'from_registry': bool(provider and model and (reg_size is not None or reg_quant))}
    try:
        obs.emit('models.advisor.recommend', 'advise %s/%s ctx=%s → n_gpu_layers=%s mode=%s est=%.2f GB' % (
            provider or '-', model or '-', res['model']['context_tokens'], res['n_gpu_layers'], res['mode'],
            res['est_vram_gb'] or 0.0), level='info', provider=str(provider or ''), model=str(model or ''),
            n_gpu_layers=res['n_gpu_layers'], mode=res['mode'])
        obs.inc('models.advisor.recommendations')
        if res['n_gpu_layers'] is not None:
            obs.gauge('models.advisor.n_gpu_layers.last', res['n_gpu_layers'])
    except Exception:
        pass
    return res


def overview():
    """Read-only: текущий замер VRAM + claims + reserved для UI advisor-панели."""
    v = sample_vram()
    return {'vram': v, 'claims_gb': claims_occupied_gb(), 'reserve_gb': DEFAULT_RESERVE_GB,
            'context_tokens_default': DEFAULT_CONTEXT_TOKENS,
            'policy': 'unsupported ≠ 0 (OBS-01): без nvidia-smi vram=null, advisor fail-open n_gpu_layers=-1'}
