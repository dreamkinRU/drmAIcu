# -*- coding: utf-8 -*-
"""core.providers_profile — lane17 LOCAL-CORE (issue #137): R-069 (LOC-02) единый профиль провайдеров,
R-070 (LOC-03) политика local-first по умолчанию (ADR-09 ACCEPTED), R-071 (LOC-04) VRAM/resource-менеджмент.

Единый источник правды о профилях провайдеров (Ollama / LM Studio / BIONIC / STRATA + cloud):
- `LOCAL_PROFILES` / `CLOUD_PROFILES` — kind/protocol/streaming/auth/health/timeout/limits/контекстные лимиты;
  `agent_engine.PROVIDER_PROTOCOL_META` строится отсюда (unification-план AI-02, R-066 п.4).
- `policy(config)` — ADR-09: local-first жёстко, cloud — только явный opt-in (`allow_cloud` в settings.json)
  с видимой пометкой в UI/логах; fallback на cloud — только quota 429 (ADR-12, владелец failover-lane).
- `probe()` / `health_snapshot()` — health локальных серверов (SSRF-guard `guards.validate_url`, loopback/private ок);
  cloud НЕ пингуется (local-first: никаких внешних вызовов по умолчанию).
- `ttft_stats()` — TTFT/TPS-агрегаты по провайдеру/модели из `core.obs` runs (OBS-01, read-only emit).
- R-090 (lane19 QUOTA-AUDIT, issue #144): `quota_audit_view(pid)` / `quota_audit_all()` — read-only view
  аудита лимитов/ошибок провайдеров из `core/router/quota.py` (lazy import, None/[] при недоступности);
  в `health_snapshot()` каждая row получает `quota_audit`, в `profile_snapshot()` — top-level `quota_audit`.
- R-071: `resource_view()` / `register_claim()` / `admit_local_model()` — occupied VRAM, приоритеты
  потребителей (screen > voice > agents > router) через ResourceGovernor (core.plugins.resource_governor,
  read-only import) + VRAM-claims; принцип OBS-01 «unsupported ≠ 0»: без nvidia-smi vram = {supported: false,
  used_gb: null, total_gb: null}, admit fail-open с флагом vram_unknown — никогда 0.0.

Секреты/API-ключи НЕ хранятся и НЕ логируются (SEC-02): base_url проходит redaction (`core.obs._redact`).
Модуль stdlib-only на import (requests — lazy внутри probe).
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from guards import validate_url
from core import obs

PROFILE_SCHEMA_VERSION = 1

LOCAL_PROVIDER_IDS = ('ollama', 'lmstudio', 'bionic', 'strata', 'llamacpp')
CLOUD_PROVIDER_IDS = ('groq', 'openrouter', 'together', 'huggingface', 'gemini')

# lane32 R-073: llamacpp на отдельном порту 8090 (8080 занят backend drmAIcu)
PORT_TO_PROVIDER = {11434: 'ollama', 1234: 'lmstudio', 1235: 'bionic', 47831: 'strata', 8090: 'llamacpp'}

# R-072: назначения моделей (реестр)
MODEL_PURPOSES = ('chat', 'vision', 'stt', 'tts', 'code')

# R-071: приоритеты потребителей VRAM (меньше = выше приоритет)
CONSUMER_PRIORITY = {'screen': 0, 'voice': 1, 'agents': 2, 'router': 3}

DEFAULT_LOCAL_TIMEOUT_SEC = 120.0
DEFAULT_CLOUD_TIMEOUT_SEC = 60.0
DEFAULT_CONTEXT_TOKENS = 32768

_OLLAMA_LIMITS_TEXT = 'num_ctx/num_predict/temperature via get_model_settings (clamped)'

LOCAL_PROFILES = {
    'ollama': {
        'id': 'ollama', 'kind': 'local', 'protocol': 'ollama-native', 'streaming': 'native', 'auth': 'none',
        'url_key': 'ollama_url', 'default_url': 'http://127.0.0.1:11434',
        'health_path': '/api/tags', 'health_style': 'tags', 'timeout_sec': DEFAULT_LOCAL_TIMEOUT_SEC,
        'limits': _OLLAMA_LIMITS_TEXT,
        'limits_bounds': {'num_ctx': [512, 131072], 'num_predict': [128, 16384], 'temperature': [0.0, 2.0]},
        'context_tokens_default': DEFAULT_CONTEXT_TOKENS, 'capabilities': ['chat', 'code', 'vision', 'stt', 'tts', 'tools'],
    },
    'lmstudio': {
        'id': 'lmstudio', 'kind': 'local', 'protocol': 'openai-compatible', 'streaming': 'sse', 'auth': 'optional',
        'url_key': 'lmstudio_url', 'default_url': 'http://localhost:1234/v1',
        'health_path': '/models', 'health_style': 'openai', 'timeout_sec': DEFAULT_LOCAL_TIMEOUT_SEC,
        'limits': None, 'limits_bounds': None, 'context_tokens_default': DEFAULT_CONTEXT_TOKENS,
        'capabilities': ['chat', 'code', 'vision', 'tools'],
    },
    'bionic': {
        'id': 'bionic', 'kind': 'local', 'protocol': 'openai-compatible', 'streaming': 'sse', 'auth': 'optional',
        'url_key': 'bionic_url', 'default_url': 'http://localhost:1235/v1',
        'health_path': '/models', 'health_style': 'openai', 'timeout_sec': DEFAULT_LOCAL_TIMEOUT_SEC,
        'limits': None, 'limits_bounds': None, 'context_tokens_default': DEFAULT_CONTEXT_TOKENS,
        'capabilities': ['chat', 'code', 'vision', 'tools'],
    },
    'strata': {
        'id': 'strata', 'kind': 'local', 'protocol': 'openai-compatible', 'streaming': 'sse', 'auth': 'optional',
        'url_key': 'strata_url', 'default_url': 'http://127.0.0.1:47831/v1',
        'health_path': '/models', 'health_style': 'openai', 'timeout_sec': DEFAULT_LOCAL_TIMEOUT_SEC,
        'limits': None, 'limits_bounds': None, 'context_tokens_default': DEFAULT_CONTEXT_TOKENS,
        'capabilities': ['chat', 'code', 'vision', 'tools'],
    },
    # lane32 R-073 LOC-01b: llama.cpp (llama-server, GGUF) — отдельно от ollama; порт 8090, чтобы не биться с backend :8080
    'llamacpp': {
        'id': 'llamacpp', 'kind': 'local', 'protocol': 'openai-compatible', 'streaming': 'sse', 'auth': 'none',
        'url_key': 'llamacpp_url', 'default_url': 'http://127.0.0.1:8090/v1',
        'health_path': '/models', 'health_style': 'openai', 'timeout_sec': DEFAULT_LOCAL_TIMEOUT_SEC,
        'limits': 'n_gpu_layers / ctx-size via llama-server CLI (VRAM-учёт через ResourceGovernor)', 'limits_bounds': None,
        'context_tokens_default': DEFAULT_CONTEXT_TOKENS,
        'capabilities': ['chat', 'code', 'vision', 'tools'],
    },
}

CLOUD_PROFILES = {
    'groq': {'id': 'groq', 'kind': 'cloud', 'protocol': 'openai-compatible', 'streaming': 'sse', 'auth': 'required',
             'base_url': 'https://api.groq.com/openai/v1', 'key': 'groq_api_key',
             'health_path': '/models', 'health_style': 'openai', 'timeout_sec': DEFAULT_CLOUD_TIMEOUT_SEC, 'limits': None},
    'openrouter': {'id': 'openrouter', 'kind': 'cloud', 'protocol': 'openai-compatible', 'streaming': 'sse', 'auth': 'required',
                   'base_url': 'https://openrouter.ai/api/v1', 'key': 'openrouter_api_key',
                   'health_path': '/models', 'health_style': 'openai', 'timeout_sec': DEFAULT_CLOUD_TIMEOUT_SEC, 'limits': None},
    'together': {'id': 'together', 'kind': 'cloud', 'protocol': 'openai-compatible', 'streaming': 'sse', 'auth': 'required',
                 'base_url': 'https://api.together.xyz/v1', 'key': 'together_api_key',
                 'health_path': '/models', 'health_style': 'openai', 'timeout_sec': DEFAULT_CLOUD_TIMEOUT_SEC, 'limits': None},
    'huggingface': {'id': 'huggingface', 'kind': 'cloud', 'protocol': 'hf-inference', 'streaming': 'none', 'auth': 'required',
                    'base_url': 'https://api-inference.huggingface.co', 'key': 'hf_api_key',
                    'health_path': '/api/whoami-v2', 'health_style': 'openai', 'timeout_sec': DEFAULT_CLOUD_TIMEOUT_SEC, 'limits': None},
    'gemini': {'id': 'gemini', 'kind': 'cloud', 'protocol': 'gemini-native', 'streaming': 'native', 'auth': 'required',
               'base_url': 'https://generativelanguage.googleapis.com/v1beta', 'key': 'gemini_api_key',
               'health_path': '/v1beta/models', 'health_style': 'openai', 'timeout_sec': DEFAULT_CLOUD_TIMEOUT_SEC, 'limits': None},
}

_ALL_PROFILES = {**LOCAL_PROFILES, **CLOUD_PROFILES}


def _redact(value):
    try:
        return obs._redact(str(value or ''))
    except Exception:
        return str(value or '')


LOCAL_PROVIDERS_SET = frozenset(LOCAL_PROVIDER_IDS)
CLOUD_PROVIDERS_SET = frozenset(CLOUD_PROVIDER_IDS)

_LOCAL_KEY_CFG = {'lmstudio': 'lmstudio_api_key', 'bionic': 'bionic_api_key', 'strata': 'strata_api_key'}


def is_local(pid):
    return str(pid or '') in LOCAL_PROVIDERS_SET


def kind_of(pid):
    pid = str(pid or '')
    if pid in LOCAL_PROVIDERS_SET:
        return 'local'
    if pid in CLOUD_PROVIDERS_SET:
        return 'cloud'
    return ''


def profile_of(pid):
    return _ALL_PROFILES.get(str(pid or ''))


def protocol_meta(pid):
    """Запись в формате agent_engine.PROVIDER_PROTOCOL_META (unification AI-02, R-066 п.4)."""
    p = profile_of(pid)
    if not p:
        return None
    meta = {'kind': p['kind'], 'protocol': p['protocol'], 'streaming': p['streaming'], 'auth': p['auth'],
            'health_path': p['health_path'], 'timeout_sec': p['timeout_sec'], 'limits': p.get('limits')}
    if p['kind'] == 'local':
        meta['url_key'] = p['url_key']
        meta['default_url'] = p['default_url']
    else:
        meta['base_url'] = p['base_url']
        meta['key'] = p['key']
    return meta


def protocol_meta_all():
    """PROVIDER_PROTOCOL_META целиком (single source of truth)."""
    return {pid: protocol_meta(pid) for pid in list(LOCAL_PROVIDER_IDS) + list(CLOUD_PROVIDER_IDS)}


# ---------------------------------------------------------------- R-070 policy (ADR-09)

def policy(config):
    """ADR-09 (ACCEPTED): local-first по умолчанию; cloud — только явный opt-in (`allow_cloud`), пометка в UI/логах."""
    cfg = config if isinstance(config, dict) else {}
    allow_cloud = bool(cfg.get('allow_cloud', False))
    return {
        'adr': 'ADR-09',
        'status': 'ACCEPTED',
        'local_first': True,
        'cloud': 'opt-in',
        'allow_cloud': allow_cloud,
        'cloud_fallback': 'quota_429_only (ADR-12, владелец failover-lane)',
        'marker': 'LOCAL-FIRST' if not allow_cloud else 'LOCAL-FIRST + CLOUD OPT-IN',
        'note': 'локальная модель по умолчанию; облачный провайдер — только явный opt-in (allow_cloud=true) или quota 429',
    }


def resolve_base_url(config, pid):
    cfg = config if isinstance(config, dict) else {}
    p = profile_of(pid)
    if not p:
        return ''
    if p['kind'] == 'local':
        return str(cfg.get(p['url_key']) or p['default_url']).rstrip('/')
    return p['base_url']


def health_url(config, pid):
    base = resolve_base_url(config, pid)
    p = profile_of(pid)
    if not base or not p:
        return ''
    return base + p['health_path']


def timeout_sec(pid):
    p = profile_of(pid)
    return float(p['timeout_sec']) if p else DEFAULT_LOCAL_TIMEOUT_SEC


def context_limits(pid, model, config):
    """Контекстные лимиты модели: ollama — num_ctx/num_predict/temperature (clamp), прочие — оценка context window."""
    cfg = config if isinstance(config, dict) else {}
    p = profile_of(pid)
    model = str(model or '')
    out = {'provider': str(pid or ''), 'model': model, 'context_tokens': estimate_context_tokens(model, p),
           'limits': None, 'bounds': None}
    if pid == 'ollama':
        bounds = (p or {}).get('limits_bounds') or {}
        all_ms = cfg.get('model_settings') if isinstance(cfg.get('model_settings'), dict) else {}
        m_cfg = all_ms.get(model) if model and isinstance(all_ms.get(model), dict) else {}
        default_ctx = int(cfg.get('default_num_ctx', 8192) or 8192)
        num_ctx = int(m_cfg.get('num_ctx', default_ctx) or default_ctx)
        num_predict = int(m_cfg.get('num_predict', 2048) or 2048)
        temperature = float(m_cfg.get('temperature', 0.25) if m_cfg.get('temperature') is not None else 0.25)
        lo, hi = bounds.get('num_ctx', [512, 131072])
        out['limits'] = {'num_ctx': max(lo, min(hi, num_ctx)), 'num_predict': max(bounds['num_predict'][0], min(bounds['num_predict'][1], num_predict)),
                         'temperature': max(bounds['temperature'][0], min(bounds['temperature'][1], temperature))}
        out['bounds'] = bounds
        out['context_tokens'] = out['limits']['num_ctx']
    return out


def estimate_context_tokens(model, profile=None):
    """Эвристика context window по имени модели; для локальных дефолт profile.context_tokens_default."""
    low = str(model or '').lower()
    for tok in ('128k', '131072'):
        if tok in low:
            return 131072
    for tok in ('64k', '65536'):
        if tok in low:
            return 65536
    for tok in ('32k', '32768'):
        if tok in low:
            return 32768
    if profile and profile.get('context_tokens_default'):
        return int(profile['context_tokens_default'])
    return DEFAULT_CONTEXT_TOKENS


def guess_capabilities(model_name):
    """Эвристика capabilities по имени модели (как matrix._guess_capabilities + stt/tts)."""
    low = str(model_name or '').lower()
    caps = ['chat']
    if 'coder' in low or 'code' in low:
        caps.append('code')
    if any(t in low for t in ('vl', 'vision', 'llava', 'qwen2-vl', 'minicpm-v', '-v-')):
        caps.append('vision')
    if '70b' in low or '72b' in low or 'deepseek' in low or 'r1' in low:
        caps.append('reasoning')
    if 'tool' in low or 'function' in low or '70b' in low or '8b' in low:
        caps.append('tools')
    if 'whisper' in low or 'asr' in low or 'stt' in low:
        caps.append('stt')
    if 'tts' in low or 'piper' in low or 'silero' in low or 'kokoro' in low:
        caps.append('tts')
    return caps


def guess_purposes(model_name):
    """Назначения модели (R-072) из имени: подмножество MODEL_PURPOSES."""
    caps = set(guess_capabilities(model_name))
    out = ['chat']
    if 'code' in caps:
        out.append('code')
    if 'vision' in caps:
        out.append('vision')
    if 'stt' in caps:
        out.append('stt')
    if 'tts' in caps:
        out.append('tts')
    return [p for p in MODEL_PURPOSES if p in out]


def guess_quant(model_name):
    """Квантование из имени модели (q4_K_M, q8_0, fp16, bf16, f16, f32, fp8...) или None."""
    import re
    low = str(model_name or '').lower()
    m = re.search(r'\b(q\d+(?:_[0-9a-z]+)*|fp8|fp16|f16|bf16|f32|fp32)\b', low)
    if m:
        return m.group(1).upper()
    return None


def port_to_provider(port):
    try:
        return PORT_TO_PROVIDER.get(int(port))
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- R-090 quota/error audit (lane19, issue #144; read-only, lazy)

def quota_audit_view(pid):
    """R-090: read-only аудит ошибок/лимитов провайдера из core/router/quota.py (None при недоступности)."""
    try:
        from core.router import quota as router_quota
        return router_quota.get_quota_tracker().error_audit(str(pid or ''))
    except Exception:
        return None


def quota_audit_all():
    """R-090: read-only аудит всех известных провайдеров ([] при недоступности)."""
    try:
        from core.router import quota as router_quota
        return router_quota.get_quota_tracker().error_audit()
    except Exception:
        return []


# ---------------------------------------------------------------- probe / health (SSRF-guard)

def probe(base_url, timeout=2.0, style=None):
    """Probe локального сервера: style 'tags' → GET <base>/api/tags (Ollama), 'openai' → GET <base>/models.

    Возвращает {'ok', 'provider', 'models': [{'model', 'size_gb'}], 'error', 'latency_ms'}.
    SSRF-guard: `guards.validate_url` (link-local/metadata/private — только если allowlist; по умолчанию запрещены
    link-local/multicast/reserved, loopback/private разрешены для локальных серверов).
    Без реальных внешних вызовов: только к переданному base_url.
    """
    t0 = time.perf_counter()
    base = str(base_url or '').strip().rstrip('/')
    ok_url, why = validate_url(base) if base else (False, 'empty url')
    if not ok_url:
        return {'ok': False, 'provider': port_to_provider(_port_of(base)), 'models': [],
                'error': 'URL отклонён: ' + why, 'latency_ms': int((time.perf_counter() - t0) * 1000)}
    if not style:
        style = 'tags' if _port_of(base) in (None, 11434) else 'openai'
    path = '/api/tags' if style == 'tags' else '/models'
    provider = port_to_provider(_port_of(base)) or ('ollama' if style == 'tags' else '')
    try:
        import requests
        session = requests.Session()
        session.trust_env = False
        r = session.get(base + path, headers={'Accept': 'application/json'}, timeout=float(timeout))
        ms = int((time.perf_counter() - t0) * 1000)
        if r.status_code != 200:
            return {'ok': False, 'provider': provider, 'models': [],
                    'error': 'HTTP %d' % r.status_code, 'latency_ms': ms}
        try:
            data = r.json()
        except ValueError:
            return {'ok': False, 'provider': provider, 'models': [],
                    'error': 'invalid JSON from %s' % path, 'latency_ms': ms}
        if not isinstance(data, dict):
            data = {}
        models = []
        if style == 'tags':
            for m in data.get('models', []) or []:
                name = m.get('name') or m.get('model')
                if not name:
                    continue
                size_gb = round(float(m.get('size', 0) or 0) / 1073741824, 2)
                models.append({'model': str(name), 'size_gb': size_gb})
        else:
            for m in data.get('data', []) or []:
                mid = m.get('id', '')
                if mid:
                    models.append({'model': str(mid), 'size_gb': None})
        return {'ok': True, 'provider': provider, 'models': models, 'error': '', 'latency_ms': ms}
    except Exception as e:
        ms = int((time.perf_counter() - t0) * 1000)
        return {'ok': False, 'provider': provider, 'models': [], 'error': '%s: %s' % (type(e).__name__, str(e)[:120]), 'latency_ms': ms}


def _port_of(base):
    try:
        from urllib.parse import urlparse
        return urlparse(str(base)).port
    except Exception:
        return None


def probe_provider(config, pid, timeout=2.0):
    """Probe одного локального провайдера по конфигу: resolve base_url → validate_url → probe."""
    p = profile_of(pid)
    if not p or p['kind'] != 'local':
        return {'ok': False, 'provider': str(pid or ''), 'models': [], 'error': 'not a local provider', 'latency_ms': 0}
    base = resolve_base_url(config, pid)
    res = probe(base, timeout=timeout, style=p.get('health_style'))
    res['provider'] = pid
    res['base_url'] = _redact(base)
    return res


def ttft_stats():
    """TTFT/TPS-агрегаты из core.obs runs (OBS-01): per provider/model + per provider."""
    try:
        snap = obs.snapshot_metrics()
        runs = snap.get('runs_recent') or snap.get('runs') or []
    except Exception:
        runs = []
    per_model = {}
    per_provider = {}
    for r in runs:
        if not isinstance(r, dict):
            continue
        prov = str(r.get('provider') or '')
        model = str(r.get('model') or '')
        ttft = r.get('ttft_sec')
        elapsed = r.get('elapsed_sec')
        tps = r.get('tps')
        key = '%s/%s' % (prov, model)
        a = per_model.setdefault(key, {'provider': prov, 'model': model, 'runs': 0, 'ttft_sum': 0.0, 'elapsed_sum': 0.0, 'tps_sum': 0.0, 'last_ttft_sec': None})
        a['runs'] += 1
        a['ttft_sum'] += float(ttft or 0)
        a['elapsed_sum'] += float(elapsed or 0)
        a['tps_sum'] += float(tps or 0)
        a['last_ttft_sec'] = None if ttft is None else round(float(ttft), 2)
        b = per_provider.setdefault(prov, {'provider': prov, 'runs': 0, 'ttft_sum': 0.0, 'tps_sum': 0.0, 'last_ttft_sec': None})
        b['runs'] += 1
        b['ttft_sum'] += float(ttft or 0)
        b['tps_sum'] += float(tps or 0)
        b['last_ttft_sec'] = None if ttft is None else round(float(ttft), 2)
    for a in per_model.values():
        a['avg_ttft_sec'] = round(a['ttft_sum'] / a['runs'], 3) if a['runs'] else None
        a['avg_elapsed_sec'] = round(a['elapsed_sum'] / a['runs'], 3) if a['runs'] else None
        a['avg_tps'] = round(a['tps_sum'] / a['runs'], 2) if a['runs'] else None
        for k in ('ttft_sum', 'elapsed_sum', 'tps_sum'):
            a.pop(k, None)
    for b in per_provider.values():
        b['avg_ttft_sec'] = round(b['ttft_sum'] / b['runs'], 3) if b['runs'] else None
        b['avg_tps'] = round(b['tps_sum'] / b['runs'], 2) if b['runs'] else None
        b.pop('ttft_sum', None)
        b.pop('tps_sum', None)
    return {'per_model': sorted(per_model.values(), key=lambda x: x['provider'] + '/' + x['model']),
            'per_provider': sorted(per_provider.values(), key=lambda x: x['provider'])}


def _degradation(status, kind, allow_cloud):
    if status == 'offline':
        return 'сервер не отвечает → следующий локальный провайдер (local-first), cloud — только opt-in/429'
    if status == 'cloud_off':
        return 'cloud не используется по умолчанию (ADR-09): нужен opt-in allow_cloud=true (+ключ) или quota 429 (ADR-12)'
    if status == 'degraded':
        return 'online, но моделей нет → загрузите модель (ollama pull / LM Studio load) или выберите другой локальный сервер'
    if status == 'disabled':
        return 'провайдер выключен в конфиге'
    return ''


def health_snapshot(config, engine=None, timeout=1.5, probe_locals=True):
    """Health всех провайдеров для UI (R-069). Локальные — probe (параллельно); cloud НЕ пингуется (local-first)."""
    cfg = config if isinstance(config, dict) else {}
    pol = policy(cfg)
    providers = engine.providers if engine is not None and getattr(engine, 'providers', None) else {}
    rows = []
    local_ids = [pid for pid in LOCAL_PROVIDER_IDS]

    def _one(pid):
        p = profile_of(pid)
        enabled = bool(providers.get(pid, True)) if pid in LOCAL_PROVIDER_IDS else bool(providers.get(pid, False))
        row = {'id': pid, 'kind': p['kind'], 'protocol': p['protocol'], 'streaming': p['streaming'], 'auth': p['auth'],
               'enabled': enabled, 'base_url': _redact(resolve_base_url(cfg, pid)), 'health_path': p['health_path'],
               'timeout_sec': p['timeout_sec'], 'health_style': p.get('health_style', ''),
               'online': None, 'latency_ms': 0, 'models_count': 0, 'status': 'disabled', 'degradation': '',
               'quota_audit': quota_audit_view(pid)}
        if pid in LOCAL_PROVIDER_IDS:
            key_cfg = _LOCAL_KEY_CFG.get(pid, '')
            row['api_key_configured'] = bool(key_cfg and str(cfg.get(key_cfg, '') or '').strip())
        else:
            row['api_key_configured'] = bool(str(cfg.get(p.get('key', ''), '') or '').strip())
        if p['kind'] == 'cloud':
            # local-first: cloud НЕ пингуется; статус — по политике ADR-09 (opt-in + ключ)
            if not pol['allow_cloud'] or not row['api_key_configured']:
                row['status'] = 'cloud_off'
                row['online'] = None
                row['error'] = '' if pol['allow_cloud'] else 'ADR-09: cloud без opt-in (allow_cloud) не используется'
            elif not enabled:
                row['status'] = 'disabled'
            else:
                row['status'] = 'cloud_opt_in'
                row['online'] = None
                row['error'] = 'cloud включён opt-in (ADR-09); пинг — только через /api/providers/ping'
        elif not enabled:
            row['status'] = 'disabled'
        elif probe_locals:
            res = probe_provider(cfg, pid, timeout=timeout)
            row['online'] = bool(res['ok'])
            row['latency_ms'] = res.get('latency_ms', 0)
            row['models_count'] = len(res.get('models', []))
            row['models'] = [m['model'] for m in res.get('models', [])][:50]
            row['error'] = res.get('error', '')
            row['status'] = 'ok' if res['ok'] and row['models_count'] else ('degraded' if res['ok'] else 'offline')
        else:
            row['status'] = 'unknown'
        row['degradation'] = _degradation(row['status'] if row['status'] in ('offline', 'degraded', 'disabled', 'cloud_off') else 'ok', p['kind'], pol['allow_cloud'])
        return row

    if probe_locals and local_ids:
        with ThreadPoolExecutor(max_workers=min(4, len(local_ids))) as ex:
            local_rows = list(ex.map(_one, local_ids))
        rows.extend(local_rows)
        rows.extend([_one(pid) for pid in CLOUD_PROVIDER_IDS])
    else:
        rows = [_one(pid) for pid in list(LOCAL_PROVIDER_IDS) + list(CLOUD_PROVIDER_IDS)]
    return rows


# ---------------------------------------------------------------- R-071 resources / VRAM

_res_lock = threading.RLock()
_claims = {}
_claim_seq = 0
_governor = None


def _get_governor():
    """ResourceGovernor (core.plugins.resource_governor, read-only): admission concurrency для agent-consumer."""
    global _governor
    with _res_lock:
        if _governor is None:
            try:
                from core.plugins.resource_governor import PluginResourceGovernor
                _governor = PluginResourceGovernor(max_workers=8, max_concurrent_calls=16)
            except Exception:
                _governor = False
        return _governor or None


def _vram_sample():
    try:
        vram = obs.sample_resources().get('vram') or {}
    except Exception:
        vram = {}
    supported = bool(vram.get('supported'))
    if supported:
        used = vram.get('used_gb')
        total = vram.get('total_gb')
        free = round(float(total or 0) - float(used or 0), 1) if (total is not None and used is not None) else None
    else:
        used = None
        total = None
        free = None
    return {'supported': supported, 'used_gb': used, 'total_gb': total, 'gpus': vram.get('gpus', 0),
            'free_gb': free, 'raw': vram}


def resource_view():
    """R-071: VRAM/RAM + claims + приоритеты потребителей. «unsupported ≠ 0» (OBS-01): без GPU — null, не 0."""
    v = _vram_sample()
    with _res_lock:
        claims = sorted(_claims.values(), key=lambda c: (CONSUMER_PRIORITY.get(c['consumer'], 99), c['id']))
        occupied = round(sum(float(c.get('vram_gb') or 0) for c in claims), 2)
    gov = _get_governor()
    try:
        ram = obs.sample_resources().get('ram') or {}
    except Exception:
        ram = {}
    view = {
        'vram': {'supported': v['supported'], 'used_gb': v['used_gb'], 'total_gb': v['total_gb'],
                 'free_gb': v['free_gb'], 'gpus': v['gpus']},
        'vram_occupied_claims_gb': occupied,
        'vram_free_after_claims_gb': (round(v['free_gb'] - occupied, 1) if v['free_gb'] is not None else None),
        'ram': ram,
        'claims': claims,
        'consumer_priority': dict(CONSUMER_PRIORITY),
        'governor': {'max_workers': getattr(gov, 'max_workers', None), 'max_concurrent_calls': getattr(gov, 'max_concurrent_calls', None),
                     'worker_count': getattr(gov, 'worker_count', None)} if gov else None,
        'policy': 'unsupported != 0 (OBS-01): без nvidia-smi vram=null и admit fail-open (vram_unknown)',
        'sampled_at': time.time(),
    }
    return view


def register_claim(consumer, vram_gb, model='', meta=None):
    """Зарегистрировать VRAM-claim потребителя (screen/voice/agents/router) с проверкой приоритета и free VRAM."""
    global _claim_seq
    consumer = str(consumer or '')
    if consumer not in CONSUMER_PRIORITY:
        return {'ok': False, 'error': 'unknown consumer: %r (ожидается %s)' % (consumer, sorted(CONSUMER_PRIORITY))}
    try:
        gb = float(vram_gb or 0)
    except (TypeError, ValueError):
        return {'ok': False, 'error': 'vram_gb must be a number'}
    v = _vram_sample()
    with _res_lock:
        _claim_seq += 1
        cid = 'claim-%d' % _claim_seq
        claim = {'id': cid, 'consumer': consumer, 'vram_gb': round(gb, 2), 'model': str(model or ''),
                 'priority': CONSUMER_PRIORITY[consumer], 'ts': time.time(), 'meta': meta if isinstance(meta, dict) else {}}
        occupied_higher = round(sum(float(c.get('vram_gb') or 0) for c in _claims.values()
                                      if CONSUMER_PRIORITY.get(c['consumer'], 99) <= CONSUMER_PRIORITY[consumer]), 2)
        if v['free_gb'] is not None:
            free_after = round(v['free_gb'] - occupied_higher, 1)
            if gb > max(0.0, free_after):
                held_by = sorted(_claims.values(), key=lambda c: CONSUMER_PRIORITY.get(c['consumer'], 99))
                return {'ok': False, 'claim_id': None, 'reason': 'vram', 'free_gb': v['free_gb'],
                        'occupied_by_higher_priority_gb': occupied_higher,
                        'held_by': [{'id': c['id'], 'consumer': c['consumer'], 'vram_gb': c.get('vram_gb'), 'model': c.get('model')} for c in held_by],
                        'vram_unknown': False}
        _claims[cid] = claim
    try:
        obs.gauge('local.vram_occupied_claims_gb', round(sum(float(c.get('vram_gb') or 0) for c in _claims.values()), 2))
        obs.emit('local.resource.claim', 'claim %s consumer=%s vram_gb=%s model=%s' % (cid, consumer, claim['vram_gb'], claim['model']),
                 level='info', consumer=consumer, vram_gb=claim['vram_gb'], model=claim['model'])
    except Exception:
        pass
    return {'ok': True, 'claim_id': cid, 'consumer': consumer, 'vram_gb': claim['vram_gb'],
            'free_gb': v['free_gb'], 'vram_unknown': v['free_gb'] is None}


def release_claim(claim_id):
    with _res_lock:
        claim = _claims.pop(str(claim_id or ''), None)
    if claim is None:
        return {'ok': False, 'error': 'claim not found: %r' % claim_id}
    try:
        obs.emit('local.resource.release', 'release %s consumer=%s' % (claim['id'], claim['consumer']), level='info', consumer=claim['consumer'])
    except Exception:
        pass
    return {'ok': True, 'released': claim['id'], 'consumer': claim['consumer']}


def admit_local_model(consumer, vram_gb, model='', timeout=5.0):
    """R-071: admission локальной модели — ResourceGovernor call-slot (concurrency) + VRAM-claim с приоритетом."""
    gov = _get_governor()
    if gov is not None:
        try:
            acquired = gov.acquire_call(timeout)
        except Exception:
            acquired = False
        if not acquired:
            return {'ok': False, 'reason': 'governor_concurrency', 'error': 'ResourceGovernor: concurrency limit reached'}
        try:
            res = register_claim(consumer, vram_gb, model=model, meta={'via': 'ResourceGovernor'})
            res['slot'] = True
            if not res.get('ok'):
                gov.release_call()
                res['slot'] = False
            return res
        except Exception:
            gov.release_call()
            raise
    res = register_claim(consumer, vram_gb, model=model, meta={'via': 'claims-only'})
    res['slot'] = False
    return res


def reset_claims():
    """Сброс claims (tests)."""
    global _claim_seq, _governor
    with _res_lock:
        _claims.clear()
        _claim_seq = 0
        _governor = None


# ---------------------------------------------------------------- snapshot для UI / API

def profile_snapshot(config, engine=None, timeout=1.5, probe_locals=True):
    """Единый профиль провайдеров для UI (R-069): meta + health + degradation + TTFT + policy + resources."""
    cfg = config if isinstance(config, dict) else {}
    return {
        'schema_version': PROFILE_SCHEMA_VERSION,
        'policy': policy(cfg),
        'providers': health_snapshot(cfg, engine=engine, timeout=timeout, probe_locals=probe_locals),
        'context_limits': {pid: context_limits(pid, '', cfg) for pid in LOCAL_PROVIDER_IDS},
        'ttft': ttft_stats(),
        'resources': resource_view(),
        'quota_audit': quota_audit_all(),
        'generated_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
    }
