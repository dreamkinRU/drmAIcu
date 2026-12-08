# -*- coding: utf-8 -*-
"""api.routes_providers — модели и конфигурация провайдеров (ollama/strata/lmstudio/bionic/облачные)."""
import asyncio
import json
import os
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from guards import validate_url
from .shared import BASE, CONFIG, GuardRejected, check_local_browser_request, load_cfg, rebuild_engine, get_engine
from core.plugins.confirmations import ConfirmationManager, ConfirmationError

router = APIRouter()

_MODELS_CM = None


def _models_cm():
    """Wave 18 (R-197): single-use confirmation tokens для деструктивных models-операций (TTL 15 мин)."""
    global _MODELS_CM
    if _MODELS_CM is None:
        _MODELS_CM = ConfirmationManager(path=os.path.join(BASE, 'data', 'models', 'confirmations.json'))
    return _MODELS_CM


def _require_token(body, operation, params):
    if not isinstance(body, dict):
        body = {}
    token = body.get('confirmation_token')
    cm = _models_cm()
    if not token:
        item = cm.create('api', operation, params, 'WRITE', 'default')
        return None, JSONResponse({'success': False, 'code': 'confirmation_required', 'operation': operation,
                                    'confirmation_id': item.get('id'), 'ttl_sec': item.get('expires_in'),
                                    'params': params}, status_code=409)
    try:
        cm.consume(token, 'api', operation, 'WRITE', 'default', params)
    except ConfirmationError as e:
        return None, JSONResponse({'success': False, 'code': 'confirmation_invalid', 'error': str(e)}, status_code=403)
    return True, None


def _record_provider_error(pid, status_code=None, headers=None, body=None, error=None, source='ping'):
    """R-090 (lane19 QUOTA-AUDIT, issue #144): записать recorded HTTP-ошибку провайдера в core/router/quota.py.

    Fail-soft (никогда не ломает ping); без сетевых вызовов; секреты не сохраняются (SEC-02).
    """
    try:
        from core.router import quota as router_quota
        router_quota.record_error(pid, status_code=status_code, headers=headers, body=body, error=error, source=source)
    except Exception:
        pass


def _resp_bits(r, limit=500):
    try:
        return dict(r.headers), str(getattr(r, 'text', '') or '')[:limit]
    except Exception:
        return None, ''


@router.get('/api/bionic/models')
def s_bionic_models(url: str = ''):
    try:
        import requests
        base = (url or load_cfg().get('bionic_url', 'http://localhost:1235/v1')).rstrip('/')
        ok, why = validate_url(base)
        if not ok:
            return JSONResponse({'success': False, 'error': 'URL отклонён: ' + why, 'models': []})
        r = requests.get(base + '/models', timeout=4)
        if r.status_code != 200:
            return JSONResponse({'success': False, 'error': f'HTTP {r.status_code}', 'models': []})
        ms = r.json().get('data', [])
        out = [{'name': m.get('id', ''), 'size_gb': 0} for m in ms if m.get('id') and 'embed' not in m.get('id', '').lower()]
        return JSONResponse({'success': True, 'models': out})
    except Exception as e:
        return JSONResponse({'success': False, 'error': str(e), 'models': []})


@router.get('/api/lmstudio/models')
def s_lmstudio_models(url: str = ''):
    try:
        import requests
        base = (url or load_cfg().get('lmstudio_url', 'http://localhost:1234/v1')).rstrip('/')
        ok, why = validate_url(base)
        if not ok:
            return JSONResponse({'success': False, 'error': 'URL отклонён: ' + why, 'models': []})
        r = requests.get(base + '/models', timeout=4)
        if r.status_code != 200:
            return JSONResponse({'success': False, 'error': f'HTTP {r.status_code}', 'models': []})
        ms = r.json().get('data', [])
        out = [{'name': m.get('id', ''), 'size_gb': 0} for m in ms if m.get('id') and 'embed' not in m.get('id', '').lower()]
        return JSONResponse({'success': True, 'models': out})
    except Exception as e:
        return JSONResponse({'success': False, 'error': str(e), 'models': []})


@router.get('/api/strata/models')
def s_strata_models(url: str = ''):
    try:
        import requests
        base = (url or load_cfg().get('strata_url', 'http://127.0.0.1:47831/v1')).rstrip('/')
        ok, why = validate_url(base)
        if not ok:
            return JSONResponse({'success': False, 'error': 'URL отклонён: ' + why, 'models': []})
        r = requests.get(base + '/models', timeout=4)
        if r.status_code != 200:
            return JSONResponse({'success': False, 'error': f'HTTP {r.status_code}', 'models': []})
        ms = r.json().get('data', [])
        out = [{'name': m.get('id', ''), 'size_gb': 0} for m in ms if m.get('id') and 'embed' not in m.get('id', '').lower()]
        return JSONResponse({'success': True, 'models': out})
    except Exception as e:
        return JSONResponse({'success': False, 'error': str(e), 'models': []})


@router.post('/api/providers/ping')
def s_providers_ping(payload: dict):
    import requests
    from concurrent.futures import ThreadPoolExecutor

    items = payload.get('providers') or []

    KNOWN_PROVIDER_BASE = {
        'groq': 'https://api.groq.com/openai/v1',
        'openrouter': 'https://openrouter.ai/api/v1',
        'together': 'https://api.together.xyz/v1',
    }

    def guarded_get(u, **kw):
        ok, why = validate_url(u)
        if not ok:
            raise ValueError('URL отклонён: ' + why)
        return requests.get(u, **kw)

    def check_one(item):
        pid = str(item.get('id', ''))
        url = str(item.get('url', '')).strip().rstrip('/')
        api_key = str(item.get('api_key', '')).strip()
        t0 = time.perf_counter()
        try:
            if pid == 'ollama':
                base = url or 'http://localhost:11434'
                r = guarded_get(base + '/api/tags', timeout=2.5)
                ms = int((time.perf_counter() - t0) * 1000)
                if r.status_code == 200:
                    models = [m.get('name', '') for m in r.json().get('models', []) if m.get('name')]
                    return pid, {'online': True, 'latency': ms, 'models': models}
                hdrs, text = _resp_bits(r)
                _record_provider_error(pid, status_code=r.status_code, headers=hdrs, body=text)
                return pid, {'online': False, 'latency': 0, 'models': [], 'error': f'HTTP {r.status_code}'}
            elif pid == 'gemini':
                if not api_key:
                    return pid, {'online': False, 'latency': 0, 'models': [], 'error': 'Нет ключа'}
                r = requests.get('https://generativelanguage.googleapis.com/v1beta/models', headers={'x-goog-api-key': api_key}, timeout=3.0)
                ms = int((time.perf_counter() - t0) * 1000)
                if r.status_code == 200:
                    return pid, {'online': True, 'latency': ms, 'models': ['gemini-1.5-flash', 'gemini-2.0-flash']}
                hdrs, text = _resp_bits(r)
                _record_provider_error(pid, status_code=r.status_code, headers=hdrs, body=text)
                return pid, {'online': False, 'latency': 0, 'models': [], 'error': f'HTTP {r.status_code}'}
            elif pid == 'huggingface':
                if not api_key:
                    return pid, {'online': False, 'latency': 0, 'models': [], 'error': 'Нет ключа'}
                r = requests.get('https://huggingface.co/api/whoami-v2', headers={'Authorization': f'Bearer {api_key}'}, timeout=3.0)
                ms = int((time.perf_counter() - t0) * 1000)
                if r.status_code == 200:
                    return pid, {'online': True, 'latency': ms, 'models': ['meta-llama/Llama-3.1-8B-Instruct', 'Qwen/Qwen2.5-Coder-32B-Instruct']}
                hdrs, text = _resp_bits(r)
                _record_provider_error(pid, status_code=r.status_code, headers=hdrs, body=text)
                return pid, {'online': False, 'latency': 0, 'models': [], 'error': f'HTTP {r.status_code}'}
            else:
                base = KNOWN_PROVIDER_BASE.get(pid)
                if base is not None:
                    if not api_key:
                        return pid, {'online': False, 'latency': 0, 'models': [], 'error': 'Нет API-ключа'}
                    headers = {'Authorization': f'Bearer {api_key}'}
                else:
                    if not url:
                        return pid, {'online': False, 'latency': 0, 'models': [], 'error': 'Нет URL'}
                    base = url
                    headers = {}
                r = guarded_get(base + '/models', headers=headers, timeout=2.5)
                ms = int((time.perf_counter() - t0) * 1000)
                if r.status_code == 200:
                    data = r.json().get('data', [])
                    models = [m.get('id', '') for m in data if m.get('id') and 'embed' not in m.get('id', '').lower()]
                    return pid, {'online': True, 'latency': ms, 'models': models}
                hdrs, text = _resp_bits(r)
                _record_provider_error(pid, status_code=r.status_code, headers=hdrs, body=text)
                return pid, {'online': False, 'latency': 0, 'models': [], 'error': f'HTTP {r.status_code}'}
        except Exception as e:
            _record_provider_error(pid, error=str(e)[:200])
            return pid, {'online': False, 'latency': 0, 'models': [], 'error': str(e)[:80]}

    statuses = {}
    if items:
        with ThreadPoolExecutor(max_workers=min(8, len(items))) as ex:
            for pid, st in ex.map(check_one, items):
                statuses[pid] = st
    return JSONResponse({'success': True, 'statuses': statuses})


@router.post('/api/providers/config')
def s_providers_config(payload: dict):
    try:
        cfg = load_cfg()
        if not isinstance(cfg, dict):
            cfg = {}
        updates = payload.get('config') or {}
        if isinstance(updates, dict):
            for k, v in updates.items():
                if isinstance(k, str) and isinstance(v, (str, int, float, bool, dict)):
                    cfg[k] = v
        tmp = CONFIG + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
        os.replace(tmp, CONFIG)

        rebuild_engine()
        return JSONResponse({'success': True, 'file': 'settings.json'})
    except Exception as e:
        return JSONResponse({'success': False, 'error': str(e)})


@router.get('/api/providers/protocols')
def s_providers_protocols(limit: int = 20):
    """AI-02 (R-019): read-only матрица протоколов провайдеров (kind/protocol/SSE/auth/limits/timeout),
    фактическая fallback-цепочка и последние метрики запусков (TTFT/elapsed/tps, provenance — R-020)."""
    e = get_engine()
    if not e:
        return JSONResponse({'success': False, 'error': 'Engine not loaded'}, status_code=503)
    try:
        limit = max(1, min(int(limit), 50))
    except (TypeError, ValueError):
        limit = 20
    return JSONResponse({'success': True,
                         'protocols': e.provider_protocols(),
                         'fallback_chain': e.fallback_chain(),
                         'runs': e.run_metrics(limit=limit)})


@router.get('/api/providers/capabilities')
def s_providers_capabilities():
    """AI-01 (R-018): READ-auto capabilities шлюза агента для providers/models (read-only)."""
    e = get_engine()
    if not e:
        return JSONResponse({'success': False, 'error': 'Engine not loaded'}, status_code=503)
    caps = [c for c in e.list_capabilities() if str(c.get('id', '')).startswith(('providers.', 'models.'))]
    return JSONResponse({'success': True, 'capabilities': caps})


@router.get('/api/ollama/models')
def s_models():
    try:
        import requests
        base = str(load_cfg().get('ollama_url', 'http://localhost:11434')).rstrip('/')
        ok, why = validate_url(base)
        if not ok:
            return JSONResponse({'success': False, 'error': 'URL отклонён: ' + why, 'models': []})
        r = requests.get(base + '/api/tags', timeout=5)
        ms = r.json().get('models', [])
        out = [{'name': m['name'], 'size_gb': round(m.get('size', 0) / 1073741824, 2)} for m in ms]
        return JSONResponse({'success': True, 'models': out})
    except Exception as e:
        return JSONResponse({'success': False, 'error': str(e), 'models': []})


@router.post('/api/ollama/pull')
async def s_pull(payload: dict):
    n = payload.get('name', '').strip()
    if not n:
        return JSONResponse({'success': False, 'error': 'no name'})
    try:
        import ollama
        await asyncio.to_thread(ollama.pull, n)
        return JSONResponse({'success': True, 'message': n + ' ready'})
    except Exception as e:
        return JSONResponse({'success': False, 'error': str(e)})


# ======================================================================
# lane17 LOCAL-CORE (issue #137): R-069 profile, R-070 ADR-09 policy,
# R-071 VRAM/resources, R-072 model registry. Mutating POST — глобальный
# local_origin_guard (require_origin=True, SEC-01); все URL — guards.validate_url.
# ======================================================================

@router.get('/api/providers/policy')
def s_providers_policy():
    """R-070 (ADR-09): политика local-first по умолчанию; cloud — только opt-in (allow_cloud)."""
    from core import providers_profile as pp
    cfg = load_cfg()
    pol = pp.policy(cfg)
    try:
        e = get_engine()
        if e is not None:
            pol['engine'] = e.local_policy()
    except Exception:
        pass
    return JSONResponse({'success': True, 'policy': pol})


@router.get('/api/providers/availability')
def s_providers_availability():
    """§12.3 п.1+п.4 (решения владельца 30.11.2026): какие облачные провайдеры/ключи реально доступны + какие локальные движки стоят.

    Read-only. Ключи НЕ раскрываются (SEC-02) — только bool api_key_configured. Cloud: id/base_url/enabled/api_key_configured/quota-лимиты/статус политики.
    Local engines: ollama/lmstudio/bionic/strata/llamacpp — наличие binary/модуля; для llamacpp — режимы external_server/embedded (встроенный llama.cpp, §12.5 R-073)."""
    import shutil
    from core import providers_profile as pp
    from core.router import quota as rq
    cfg = load_cfg()
    pol = pp.policy(cfg)
    cloud = []
    for pid in pp.CLOUD_PROVIDER_IDS:
        p = pp.profile_of(pid)
        key_cfg = p.get('key', '')
        configured = bool(str(cfg.get(key_cfg, '') or '').strip())
        enabled = bool(cfg.get('providers', {}).get(pid, False)) if isinstance(cfg.get('providers'), dict) else False
        if not pol.get('allow_cloud') or not configured:
            status = 'cloud_off'
        elif not enabled:
            status = 'disabled'
        else:
            status = 'available'
        cloud.append({
            'id': pid, 'kind': 'cloud', 'base_url': p.get('base_url', ''),
            'enabled': enabled, 'api_key_configured': configured,
            'quota': rq.PROVIDER_LIMITS.get(pid), 'status': status,
            # R-183: dynamic остаток free-tier (учтены x-ratelimit-* headers + локальные счётчики)
            'remaining': rq.remaining(pid),
        })
    local = []
    binary_map = {'ollama': 'ollama', 'lmstudio': 'lmstudio', 'llamacpp': 'llama-server'}
    for pid in pp.LOCAL_PROVIDER_IDS:
        bin_name = binary_map.get(pid, '')
        entry = {'id': pid, 'kind': 'local', 'binary': bool(bin_name and shutil.which(bin_name)),
                 'base_url': pp.resolve_base_url(cfg, pid)}
        if pid == 'llamacpp':
            from core.providers import llamacpp
            entry['modes'] = llamacpp.engine_modes()
        local.append(entry)
    voice_cloud = {}
    try:
        from core.voice import store as vstore
        vcfg = vstore.load_config()
        casr = vcfg.get('cloud_asr') or {}
        voice_cloud = {'enabled': bool(casr.get('enabled')), 'provider': str(casr.get('provider') or ''),
                       'url_configured': bool(str(casr.get('url') or '').strip())}
    except Exception:
        voice_cloud = {'enabled': False, 'provider': '', 'url_configured': False}
    return JSONResponse({
        'success': True,
        'policy': {'allow_cloud': bool(pol.get('allow_cloud')), 'no_cloud': pol.get('no_cloud')},
        'cloud': cloud,
        'local_engines': local,
        'voice_cloud_asr': voice_cloud,
        'voice_language': 'ru',
    })


@router.get('/api/providers/profiles')
def s_providers_profiles(probe: bool = True, timeout: float = 1.5):
    """R-069 (LOC-02): единый профиль провайдеров — capabilities, контекстные лимиты, health, деградации,
    TTFT-метрики (OBS-01), ресурсы (R-071). Read-only; локальные серверы пингуются локально (SSRF-guard),
    cloud НЕ пингуется (local-first)."""
    from core import providers_profile as pp
    try:
        timeout = max(0.2, min(float(timeout), 5.0))
    except (TypeError, ValueError):
        timeout = 1.5
    try:
        e = get_engine()
    except Exception:
        e = None
    snap = pp.profile_snapshot(load_cfg(), engine=e, timeout=timeout, probe_locals=bool(probe))
    return JSONResponse({'success': True, **snap})


@router.post('/api/providers/probe')
def s_providers_probe(payload: dict):
    """R-069/R-072: probe локальных серверов (SSRF-guard validate_url) + sync в matrix и model registry.
    body: {provider?: 'ollama'|'lmstudio'|'bionic'|'strata', url?: string, timeout?: sec}."""
    from core import providers_profile as pp
    from core import model_registry as mr
    from core.router import matrix as router_matrix
    cfg = load_cfg()
    provider = str((payload or {}).get('provider') or '').strip().lower()
    url = str((payload or {}).get('url') or '').strip()
    try:
        timeout = max(0.2, min(float((payload or {}).get('timeout') or 2.0), 5.0))
    except (TypeError, ValueError):
        timeout = 2.0
    targets = []
    if url:
        ok, why = validate_url(url)
        if not ok:
            return JSONResponse({'success': False, 'error': 'URL отклонён: ' + why}, status_code=400)
        targets.append(('auto', url))
    elif provider:
        if provider not in pp.LOCAL_PROVIDERS_SET:
            return JSONResponse({'success': False, 'error': 'unknown local provider: %r' % provider}, status_code=400)
        targets.append((provider, pp.resolve_base_url(cfg, provider)))
    else:
        for pid in pp.LOCAL_PROVIDER_IDS:
            targets.append((pid, pp.resolve_base_url(cfg, pid)))
    results = []
    for pid, base in targets:
        ok, why = validate_url(base)
        if not ok:
            results.append({'provider': pid, 'ok': False, 'models': [], 'error': 'URL отклонён: ' + why, 'latency_ms': 0})
            continue
        style = (pp.profile_of(pid) or {}).get('health_style')
        res = pp.probe(base, timeout=timeout, style=style)
        res['provider'] = pid if pid != 'auto' else (res.get('provider') or pp.port_to_provider(pp._port_of(base)) or 'ollama')
        res['base_url'] = base
        results.append(res)
        if res.get('ok'):
            prov = res['provider']
            non_embed = [m for m in res.get('models', []) if 'embed' not in m['model'].lower()]
            try:
                router_matrix.get_matrix().sync_local_models(base, timeout=timeout)
            except Exception:
                pass
            try:
                mr.get_registry().sync_probe(prov, non_embed)
            except Exception:
                pass
    ok_all = all(r.get('ok') for r in results)
    return JSONResponse({'success': True, 'ok': ok_all, 'results': results,
                         'registry_count': len(mr.get_registry().list())})


@router.get('/api/models/registry')
def s_models_registry():
    """R-072 (LOC-05): модельный реестр (размер/квант/last_used/назначения) + matrix-модели (read-only merge)."""
    from core import model_registry as mr
    from core.router import matrix as router_matrix
    reg = mr.get_registry()
    entries = {('%s/%s' % (e['provider'], e['model'])): e for e in reg.list()}
    merged = []
    try:
        for m in router_matrix.get_matrix().list_models():
            key = '%s/%s' % (m['provider'], m['model'])
            row = dict(m)
            row.update({('reg_' + k): v for k, v in entries.get(key, {}).items()})
            if key in entries:
                row.update({'size_gb': entries[key].get('size_gb'), 'quant': entries[key].get('quant'),
                            'purposes': entries[key].get('purposes'), 'last_used_at': entries[key].get('last_used_at'),
                            'usage_count': entries[key].get('usage_count')})
            merged.append(row)
    except Exception:
        pass
    return JSONResponse({'success': True, 'registry': reg.list(), 'registry_stats': reg.stats(),
                         'matrix_models': merged})


@router.post('/api/models/registry/upsert')
def s_models_registry_upsert(payload: dict):
    """R-072: создать/обновить запись реестра {provider, model, size_gb?, quant?, purposes?, name?}."""
    from core import model_registry as mr
    from core import providers_profile as pp
    body = payload or {}
    provider = str(body.get('provider') or '').strip()
    model = str(body.get('model') or '').strip()
    if not provider or not model:
        return JSONResponse({'success': False, 'error': 'provider and model required'}, status_code=400)
    purposes = body.get('purposes')
    if purposes is not None and not isinstance(purposes, (list, str)):
        return JSONResponse({'success': False, 'error': 'purposes must be list of %s' % list(pp.MODEL_PURPOSES)}, status_code=400)
    res = mr.get_registry().upsert(provider, model, size_gb=body.get('size_gb'), quant=body.get('quant'),
                                   purposes=purposes, name=body.get('name'), source='manual')
    if res is None:
        return JSONResponse({'success': False, 'error': 'invalid provider/model'}, status_code=400)
    return JSONResponse({'success': True, 'entry': res['entry'], 'saved': res['saved'], 'load_error': res['load_error']})


@router.post('/api/models/registry/remove')
def s_models_registry_remove(payload: dict):
    ok, err = _require_token(payload, 'models.registry.remove',
                             {'provider': str((payload or {}).get('provider') or ''), 'model': str((payload or {}).get('model') or '')})
    if err is not None:
        return err
    from core import model_registry as mr
    body = payload or {}
    res = mr.get_registry().remove(str(body.get('provider') or ''), str(body.get('model') or ''))
    return JSONResponse({'success': True, **res})


@router.post('/api/models/registry/touch')
def s_models_registry_touch(payload: dict):
    from core import model_registry as mr
    body = payload or {}
    entry = mr.get_registry().touch(str(body.get('provider') or ''), str(body.get('model') or ''),
                                    tokens=int(body.get('tokens') or 0))
    if entry is None:
        return JSONResponse({'success': False, 'error': 'provider and model required'}, status_code=400)
    return JSONResponse({'success': True, 'entry': entry})


@router.get('/api/models/resources')
def s_models_resources():
    """R-071 (LOC-04): VRAM/RAM + claims + приоритеты потребителей (screen>voice>agents>router) через
    ResourceGovernor. «unsupported ≠ 0» (OBS-01): без GPU vram=null, не 0."""
    from core import providers_profile as pp
    return JSONResponse({'success': True, 'resources': pp.resource_view()})


@router.post('/api/models/resources/claim')
def s_models_resources_claim(payload: dict):
    """R-071: VRAM-claim {consumer: screen|voice|agents|router, vram_gb, model?} с проверкой приоритета."""
    from core import providers_profile as pp
    body = payload or {}
    res = pp.register_claim(str(body.get('consumer') or ''), body.get('vram_gb'), model=str(body.get('model') or ''))
    status = 200 if res.get('ok') else 409
    return JSONResponse({'success': bool(res.get('ok')), **res}, status_code=status)


@router.post('/api/models/resources/release')
def s_models_resources_release(payload: dict):
    from core import providers_profile as pp
    res = pp.release_claim((payload or {}).get('claim_id'))
    return JSONResponse({'success': bool(res.get('ok')), **res}, status_code=200 if res.get('ok') else 404)


# ======================================================================
# lane19 QUOTA-AUDIT (issue #144): R-090 / QUOTA-01 — аудит лимитов/ошибок
# провайдеров (429/401/402/quota/rate-limit из recorded HTTP-ответов).
# Read-only GET + mutating POST record (глобальный local_origin_guard, SEC-01).
# ======================================================================

@router.get('/api/providers/quota-audit')
def s_providers_quota_audit():
    """R-090: аудит ошибок/лимитов всех провайдеров (class, daily/weekly счётчики, окна, источник, last). Read-only."""
    from core.router import quota as router_quota
    return JSONResponse({'success': True, 'audit': router_quota.error_audit(),
                         'generated_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())})


@router.get('/api/providers/quota-audit/{provider}')
def s_providers_quota_audit_one(provider: str):
    """R-090: аудит ошибок/лимитов одного провайдера. Read-only."""
    from core.router import quota as router_quota
    return JSONResponse({'success': True, 'audit': router_quota.error_audit(str(provider or '')),
                         'generated_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())})


@router.post('/api/providers/quota-audit/record')
def s_providers_quota_audit_record(payload: dict):
    """R-090: записать recorded ответ провайдера {provider, status_code?, headers?, body?, error?, source?}.

    Классификация quota_exhausted|auth_failed|rate_limited|server_error|unknown (fail-closed: unknown != quota),
    daily/weekly счётчики в core/router/quota.py. Mutating POST — глобальный origin-guard (SEC-01).
    """
    from core.router import quota as router_quota
    body = payload or {}
    provider = str(body.get('provider') or '').strip()
    if not provider:
        return JSONResponse({'success': False, 'error': 'provider required'}, status_code=400)
    headers = body.get('headers') if isinstance(body.get('headers'), dict) else None
    res = router_quota.record_error(provider, status_code=body.get('status_code'), headers=headers,
                                    body=body.get('body'), error=body.get('error'),
                                    source=str(body.get('source') or 'api'))
    return JSONResponse({'success': bool(res.get('ok')), **res})


# ======================================================================
# lane28 MODEL-MGMT (issue #158, §9.1): R-095 Local Model Manager + R-097 бенчмарки + R-098 VRAM-advisor.
# Read-only GET: /api/models/manager, /api/models/manager/jobs, /api/models/bench, /api/models/advisor.
# Mutating POST (явное действие пользователя: download/import-ollama/cancel/delete/bench run/recommend)
# — локальная проверка check_local_browser_request(require_origin=True, SEC-01) + глобальный
# local_origin_guard в main.py. HF-токен — только в Authorization-заголовке исходящего запроса,
# НЕ в ответах/state/логах (SEC-02). Все URL исходящих запросов — guards.validate_url (SSRF).
# ======================================================================

def _guard(request):
    """Локальная проверка mutating-запроса (как routes_screen._guard); глобальный middleware — в main.py."""
    if request is not None:
        try:
            check_local_browser_request(request, require_origin=True)
        except GuardRejected as e:
            return JSONResponse({'success': False, 'error': str(e), 'code': e.code}, status_code=e.status)
    return None


@router.get('/api/models/manager')
def s_models_manager():
    """R-095: кэш GGUF + jobs + stats (read-only)."""
    from core.models import manager as mm
    m = mm.get_manager()
    return JSONResponse({'success': True, 'cache': m.list_cache(), 'jobs': m.list_jobs(), 'stats': m.stats()})


@router.get('/api/models/manager/jobs')
def s_models_manager_jobs(limit: int = 100):
    """R-095: jobs с прогрессом (read-only)."""
    from core.models import manager as mm
    try:
        limit = max(1, min(int(limit), 500))
    except (TypeError, ValueError):
        limit = 100
    return JSONResponse({'success': True, 'jobs': mm.get_manager().list_jobs(limit=limit)})


@router.post('/api/models/manager/download')
def s_models_manager_download(request: Request, payload: dict):
    """R-095: скачать GGUF с HuggingFace (huggingface_hub, lazy-import). body: {repo_id, filename?, revision?, token?}.

    Только по явному действию (origin-guard). token — ТОЛЬКО в Authorization-заголовке запроса,
    не сохраняется в state и не логируется (SEC-02)."""
    g = _guard(request)
    if g:
        return g
    from core.models import manager as mm
    body = payload or {}
    res = mm.get_manager().start_download(repo_id=str(body.get('repo_id') or ''), filename=body.get('filename'),
                                          revision=body.get('revision'), token=body.get('token'))
    if not res.get('ok'):
        return JSONResponse({'success': False, 'error': res.get('error', 'failed')}, status_code=400)
    return JSONResponse({'success': True, 'job': res['job']})


@router.post('/api/models/manager/import-ollama')
def s_models_manager_import_ollama(request: Request, payload: dict):
    """R-095: импорт GGUF из кэша в Ollama (POST /api/create, Modelfile FROM). body: {name, repo_id, filename, url?, revision?}."""
    g = _guard(request)
    if g:
        return g
    from core.models import manager as mm
    body = payload or {}
    base = str(body.get('url') or '').strip() or str(load_cfg().get('ollama_url', 'http://localhost:11434')).rstrip('/')
    res = mm.get_manager().start_import_ollama(name=str(body.get('name') or ''), repo_id=str(body.get('repo_id') or ''),
                                               filename=str(body.get('filename') or ''), base_url=base,
                                               revision=body.get('revision'))
    if not res.get('ok'):
        return JSONResponse({'success': False, 'error': res.get('error', 'failed')}, status_code=400)
    return JSONResponse({'success': True, 'job': res['job']})


@router.post('/api/models/manager/cancel')
def s_models_manager_cancel(request: Request, payload: dict):
    """R-095: отмена job (download/import) — между chunk'ами, partial .tmp удаляется."""
    g = _guard(request)
    if g:
        return g
    ok, err = _require_token(payload, 'models.manager.cancel', {'job_id': str((payload or {}).get('job_id') or '')})
    if err is not None:
        return err
    from core.models import manager as mm
    res = mm.get_manager().cancel((payload or {}).get('job_id'))
    return JSONResponse({'success': bool(res.get('ok')), **res}, status_code=200 if res.get('ok') else 404)


@router.post('/api/models/manager/delete')
def s_models_manager_delete(request: Request, payload: dict):
    """R-095: удалить GGUF из кэша + запись files + registry (только по явному действию). body: {repo_id, filename}."""
    g = _guard(request)
    if g:
        return g
    ok, err = _require_token(payload, 'models.manager.delete',
                             {'repo_id': str((payload or {}).get('repo_id') or ''), 'filename': str((payload or {}).get('filename') or '')})
    if err is not None:
        return err
    from core.models import manager as mm
    body = payload or {}
    res = mm.get_manager().delete(str(body.get('repo_id') or ''), str(body.get('filename') or ''))
    return JSONResponse({'success': bool(res.get('ok')), **res}, status_code=200 if res.get('ok') else 400)


@router.get('/api/models/bench')
def s_models_bench():
    """R-097: детерминированные fixtures + история бенчмарков (read-only)."""
    from core.models import bench as mb
    return JSONResponse({'success': True, **mb.bench_view()})


@router.post('/api/models/bench/run')
def s_models_bench_run(request: Request, payload: dict):
    """R-097: прогон бенчмарка (tok/s, TTFT) на детерминированном fixture против локального сервера.
    body: {provider?, model, base_url?, fixture_id?, max_tokens?, timeout?}. URL — SSRF-guard validate_url;
    запуск — только по явному действию (origin-guard)."""
    g = _guard(request)
    if g:
        return g
    from core.models import bench as mb
    body = payload or {}
    model = str(body.get('model') or '').strip()
    if not model:
        return JSONResponse({'success': False, 'error': 'model required'}, status_code=400)
    entry = mb.run_bench(provider=str(body.get('provider') or 'ollama'), model=model,
                         base_url=body.get('base_url'), fixture_id=str(body.get('fixture_id') or 'smoke'),
                         max_tokens=body.get('max_tokens'), timeout=body.get('timeout'), cfg=load_cfg())
    return JSONResponse({'success': bool(entry.get('ok')), 'entry': entry})


@router.get('/api/models/advisor')
def s_models_advisor():
    """R-098: read-only overview — замер VRAM + claims + reserve («unsupported ≠ 0», OBS-01)."""
    from core.models import vram_advisor as va
    return JSONResponse({'success': True, **va.overview()})


@router.post('/api/models/advisor/recommend')
def s_models_advisor_recommend(request: Request, payload: dict):
    """R-098: рекомендация n_gpu_layers ПЕРЕД запуском. body: {provider?, model?, size_gb?, params_b?, quant?, context_tokens?, reserve_gb?}.

    Mutating POST (кнопка в UI) — origin-guard; сам расчёт read-only, на диск не пишет."""
    g = _guard(request)
    if g:
        return g
    from core.models import vram_advisor as va
    body = payload or {}
    res = va.recommend(provider=body.get('provider'), model=body.get('model'), size_gb=body.get('size_gb'),
                       params_b=body.get('params_b'), quant=body.get('quant'),
                       context_tokens=body.get('context_tokens') or va.DEFAULT_CONTEXT_TOKENS,
                       reserve_gb=body.get('reserve_gb'))
    return JSONResponse({'success': True, 'recommendation': res})


@router.get('/api/providers/local-scan')
def s_local_scan():
    """Read-only: scan well-known local model dirs + probe local provider ports.

    Диагностика «модели на диске есть, а панель их не видит»: панель опрашивает
    только запущенные серверы, диск не сканировался. Этот эндпоинт возвращает
    размеры/имена моделей по каталогам, env-переменные и статусы портов."""
    try:
        from core.providers.local_scan import diagnose
        return JSONResponse(diagnose())
    except Exception as e:
        return JSONResponse({'success': False, 'error': str(e)[:300]})
