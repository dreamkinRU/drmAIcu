"""lane37 R-117 (LOCAL): единый health всех локальных движков (ollama/llamacpp/lmstudio/bionic/strata).

Read-only: probe каждого локального провайдера из providers_profile + агрегация + рекомендации.
Модуль stdlib-only на import (providers_profile — lazy).
"""
import time


def local_health_all(config=None, timeout=1.5):
    """-> {'ok', 'engines': [{provider, ok, models, latency_ms, base_url, error}], 'summary': {...}, 'generated_at'}."""
    from core import providers_profile as pp
    cfg = config if isinstance(config, dict) else {}
    engines = []
    for pid in pp.LOCAL_PROVIDER_IDS:
        t0 = time.perf_counter()
        res = pp.probe_provider(cfg, pid, timeout=timeout)
        engines.append({
            'provider': pid,
            'ok': bool(res.get('ok')),
            'models': res.get('models') or [],
            'latency_ms': res.get('latency_ms') if res.get('latency_ms') is not None else int((time.perf_counter() - t0) * 1000),
            'base_url': res.get('base_url') or pp.resolve_base_url(cfg, pid),
            'error': res.get('error') or '',
        })
    online = [e for e in engines if e['ok']]
    total_models = sum(len(e['models']) for e in online)
    return {
        'ok': bool(online),
        'engines': engines,
        'summary': {'online': len(online), 'total': len(engines), 'models': total_models,
                    'providers_online': [e['provider'] for e in online]},
        'policy': 'local-first (ADR-09); cloud — только opt-in/quota 429',
        'generated_at': time.time(),
    }


def local_recommendations(health):
    """Эвристики: что поднять/докачать."""
    recs = []
    for e in health.get('engines', []):
        if e['provider'] == 'ollama' and not e['ok']:
            recs.append('Ollama не отвечает — запустите `ollama serve` (или launcher поднимет сам)')
        if e['provider'] == 'llamacpp' and not e['ok']:
            recs.append('llama.cpp (:8090) не запущен — `llama-server -m <gguf> --port 8090` или Model Manager')
        if e['ok'] and not e['models']:
            recs.append('%s онлайн, но моделей нет — скачайте (ollama pull / Model Manager / llamacpp)' % e['provider'])
    if not recs:
        recs.append('все локальные движки в норме или modèles загружены')
    return recs
