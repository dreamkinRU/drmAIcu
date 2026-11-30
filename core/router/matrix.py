# -*- coding: utf-8 -*-
"""core.router.matrix — R-050 / LLM-ROUTER-01: capability matrix «задача → модель» (ADR-12).

Матрица: task × models × quotas × VRAM × success-rate. lookup(task) — чистый in-memory
(≤ 5 мс, без I/O): фильтр по capability/VRAM/quota, скоринг с local-first-бонусом
(local побеждает всегда, когда способен и ему хватает ресурсов; cloud — только когда
локального кандидата нет или он заблокирован VRAM/квотой). record_result(...) —
auto-update success-rate/attempts/latency и метрика local_model_utilization_rate.

Персистентность: data/router/matrix.json — STORAGE_CONTRACT §8.1 envelope
(owner 'core/router', schema_version=1, atomic_write_json, fail closed на unknown schema).

Модуль stdlib-only на import (urllib для probe — lazy); чужих тяжёлых зависимостей нет.

Lane21 ROUTER-TASK (issue #146, R-093 / ROUTE-02): роутинг по типу задачи — TASK_KINDS += stt/tts/screen
(screen -> vision, R-086); merge VRAM/purposes из core/model_registry (size_gb как VRAM-лимит,
purposes -> capabilities, lazy read-only); simulate(task) — read-only decision + reason trace без записи
state/метрик; task_kinds() — список типов задач.
Секреты/API-ключи НИГДЕ не хранятся (только OS credential store, SEC-02) — в matrix.json
только счётчики и флаги.
"""
import json
import os
import threading
import time
import urllib.error
import urllib.request

from guards import atomic_write_json, load_json_storage, storage_envelope, storage_write_guard, validate_url
from core import obs
from .quota import get_quota_tracker

MATRIX_SCHEMA_VERSION = 1
MATRIX_OWNER = 'core/router'

TASK_KINDS = ('chat', 'code', 'reasoning', 'vision', 'tools', 'summarize', 'long_context', 'stt', 'tts', 'screen', 'judge', 'fast')  # lane34 R-096: +judge/fast

# R-093 (ROUTE-02, lane21 issue #146): типы задач vibe/screen. 'screen' роутится через vision-контур (R-086):
# required capabilities для kind = TASK_KIND_CAPS[kind] или (kind,).
TASK_KIND_CAPS = {'screen': ('vision',), 'fast': ('chat',), 'judge': ('reasoning',)}  # lane34 R-096: fast→chat, judge→reasoning


# lane34 R-096: глобальный no-cloud toggle — settings.json allow_cloud (ADR-09), кэш по mtime
_allow_cloud_cache = {'mtime': None, 'value': False}


def global_allow_cloud(base_dir=None):
    """lane34 R-096: allow_cloud из settings.json (глобальный no-cloud toggle).

    None — если файла/ключа нет (обратная совместимость: allow_cloud не задан в task).
    Иначе bool. Кэш по mtime."""
    base = base_dir or _default_base()
    path = os.path.join(base, 'settings.json')
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return None
    if _allow_cloud_cache['mtime'] != mt:
        try:
            with open(path, 'r', encoding='utf-8') as f:
                cfg = json.load(f)
            _allow_cloud_cache['value'] = (bool(cfg.get('allow_cloud')) if isinstance(cfg, dict) and 'allow_cloud' in cfg else None)
        except Exception:
            _allow_cloud_cache['value'] = None
        _allow_cloud_cache['mtime'] = mt
    return _allow_cloud_cache['value']


TASK_KIND_LABELS = {
    'chat': 'чат', 'code': 'код (отдельный контур coder-моделей)', 'reasoning': 'рассуждения',
    'vision': 'vision (VLM)', 'tools': 'tool-calling', 'summarize': 'суммаризация',
    'long_context': 'длинный контекст', 'stt': 'распознавание речи (STT)', 'tts': 'синтез речи (TTS)',
    'screen': 'экранный контур (через vision, R-086)',
}

LOCAL_PROVIDERS = {'ollama', 'bionic', 'lmstudio', 'strata', 'llamacpp'}  # lane32 R-073
CLOUD_PROVIDERS = {'groq', 'openrouter', 'together', 'huggingface', 'gemini'}

VRAM_RESERVE_GB = 1.0
LOCAL_FIRST_BONUS = 1000.0
LOCAL_CODER_BONUS = 500.0           # lane49 R-172: vibe_coding — local coder-модель первой для code (ADR-12/§12.1)
PSEUDO_PROVIDERS = {'local', 'local.coder'}  # lane49 R-172: pseudo-провайдеры профилей — soft-preference, не hard-filter
SUCCESS_WEIGHT = 10.0
LATENCY_WEIGHT = 1.0
COST_WEIGHT = 5.0

LOOKUP_BUDGET_MS = 5

_DEFAULT_MODELS = [
    {'provider': 'ollama', 'model': 'qwen2.5-coder:1.5b', 'capabilities': ['chat', 'code', 'summarize'], 'vram_gb': 2.0, 'context_tokens': 32768},
    {'provider': 'ollama', 'model': 'qwen2.5-coder:14b', 'capabilities': ['chat', 'code', 'reasoning'], 'vram_gb': 10.0, 'context_tokens': 32768},
    {'provider': 'groq', 'model': 'llama-3.1-8b-versatile', 'capabilities': ['chat', 'summarize', 'tools'], 'free': True},
    {'provider': 'groq', 'model': 'llama-3.1-70b-versatile', 'capabilities': ['chat', 'reasoning', 'tools'], 'free': True},
    {'provider': 'openrouter', 'model': 'meta-llama/llama-3.1-8b-instruct:free', 'capabilities': ['chat', 'summarize'], 'free': True},
    {'provider': 'openrouter', 'model': 'qwen/qwen-2.5-coder-32b-instruct:free', 'capabilities': ['chat', 'code', 'reasoning'], 'free': True},
    {'provider': 'gemini', 'model': 'gemini-1.5-flash', 'capabilities': ['chat', 'vision', 'tools', 'summarize'], 'free': True},
    {'provider': 'together', 'model': 'meta-llama/Llama-3.1-8B-Instruct-Turbo', 'capabilities': ['chat', 'summarize']},
    {'provider': 'together', 'model': 'Qwen/Qwen2.5-Coder-32B-Instruct', 'capabilities': ['chat', 'code', 'reasoning']},
    {'provider': 'huggingface', 'model': 'meta-llama/Llama-3.1-8B-Instruct', 'capabilities': ['chat'], 'free': True},
    {'provider': 'huggingface', 'model': 'Qwen/Qwen2.5-Coder-32B-Instruct', 'capabilities': ['chat', 'code'], 'free': True},
    {'provider': 'bionic', 'model': '', 'capabilities': ['chat']},
    {'provider': 'lmstudio', 'model': '', 'capabilities': ['chat']},
    {'provider': 'strata', 'model': '', 'capabilities': ['chat']},
    # R-093: локальные stt/tts-модели по умолчанию (назначения из model_registry: stt/tts)
    {'provider': 'ollama', 'model': 'whisper-large-v3', 'capabilities': ['stt'], 'vram_gb': 3.0, 'context_tokens': 32768},
    {'provider': 'ollama', 'model': 'kokoro-82m', 'capabilities': ['tts'], 'vram_gb': 1.0, 'context_tokens': 32768},
]


def _default_base():
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _model_key(provider, model):
    return '%s/%s' % (str(provider or ''), str(model or ''))


def _guess_capabilities(model_name):
    """Эвристика capabilities по имени модели (для probe/sync локальных серверов)."""
    low = str(model_name or '').lower()
    caps = ['chat', 'summarize']
    if 'coder' in low or 'code' in low:
        caps.append('code')
    if any(t in low for t in ('vl', 'vision', 'llava', 'qwen2-vl', 'minicpm-v')):
        caps.append('vision')
    if '70b' in low or '72b' in low or 'deepseek' in low or 'r1' in low:
        caps.append('reasoning')
    if 'tool' in low or 'function' in low or '70b' in low or '8b' in low:
        caps.append('tools')
    # R-093: stt/tts по имени (whisper и т.п.)
    if 'whisper' in low or '-stt' in low or 'stt-' in low:
        caps.append('stt')
    if any(t in low for t in ('kokoro', 'piper', 'xtts', 'bark', 'melo', 'tts')):
        caps.append('tts')
    return caps


def _registry_entry(provider, model):
    """R-093: lazy read-only из core/model_registry (purposes + size_gb как VRAM-лимит). Fail-open: None."""
    try:
        from core import model_registry
        return model_registry.get_registry().get(str(provider or ''), str(model or ''))
    except Exception:
        return None


def probe_local_models(base_url, timeout=2.0):
    """fake-server-friendly probe локального OpenAI/Ollama-совместимого сервера: GET <base>/api/tags.

    Возвращает {'ok': bool, 'models': [{'model', 'size_gb'}], 'error': str, 'latency_ms': int}.
    SSRF-guard: validate_url (link-local/metadata/private без allowlist — отказ). Обрывы,
    таймауты, пустые и битые ответы — ok=False/[] без исключений наружу.
    """
    t0 = time.perf_counter()
    base = str(base_url or '').strip().rstrip('/')
    ok_url, why = validate_url(base) if base else (False, 'empty url')
    if not ok_url:
        return {'ok': False, 'models': [], 'error': 'URL отклонён: ' + why, 'latency_ms': int((time.perf_counter() - t0) * 1000)}
    try:
        req = urllib.request.Request(base + '/api/tags', headers={'Accept': 'application/json'})
        with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
            raw = resp.read(1024 * 1024)
        ms = int((time.perf_counter() - t0) * 1000)
        data = json.loads(raw.decode('utf-8', 'replace') or '{}')
        models = []
        for m in data.get('models', []) or []:
            name = m.get('name') or m.get('model')
            if not name:
                continue
            size_gb = round(float(m.get('size', 0) or 0) / 1073741824, 2)
            models.append({'model': str(name), 'size_gb': size_gb})
        return {'ok': True, 'models': models, 'error': '', 'latency_ms': ms}
    except Exception as e:
        ms = int((time.perf_counter() - t0) * 1000)
        return {'ok': False, 'models': [], 'error': '%s: %s' % (type(e).__name__, str(e)[:120]), 'latency_ms': ms}


class CapabilityMatrix:
    """In-memory matrix + envelope-персистентность. lookup — без I/O (≤ 5 мс)."""

    def __init__(self, data_dir):
        self.data_dir = os.path.abspath(data_dir)
        os.makedirs(self.data_dir, exist_ok=True)
        self.matrix_path = os.path.join(self.data_dir, 'matrix.json')
        self._lock = threading.RLock()
        self._models = {}
        self._stats = {'total_runs': 0, 'local_runs': 0, 'total_tokens': 0, 'local_tokens': 0, 'lookups': 0}
        self._vram_free_gb = None
        self._vram_supported = None
        self._vram_sampled_at = 0.0
        self._load_error = ''
        self._load()
        if not self._models:
            self._seed_defaults()

    # ---------------------------------------------------------- persistence

    def _load(self):
        res = load_json_storage(self.matrix_path, MATRIX_SCHEMA_VERSION)
        if res['state'] == 'OK' and isinstance(res['data'], dict):
            models = res['data'].get('models')
            stats = res['data'].get('stats')
            if isinstance(models, dict):
                self._models = {str(k): dict(v) for k, v in models.items() if isinstance(v, dict)}
            if isinstance(stats, dict):
                self._stats.update({k: v for k, v in stats.items() if isinstance(v, (int, float))})
            self._load_error = ''
        elif res['state'] == 'MISSING':
            self._load_error = ''
        else:
            self._load_error = '%s: %s' % (res['state'], res.get('error', ''))

    def _save(self):
        guard_err = storage_write_guard(self.matrix_path, MATRIX_SCHEMA_VERSION)
        if guard_err:
            self._load_error = (self._load_error + ' | ' if self._load_error else '') + guard_err
            return False
        payload = storage_envelope(MATRIX_OWNER, {'models': self._models, 'stats': self._stats}, MATRIX_SCHEMA_VERSION)
        atomic_write_json(self.matrix_path, payload)
        return True

    # ---------------------------------------------------------- models CRUD

    def _seed_defaults(self):
        with self._lock:
            for m in _DEFAULT_MODELS:
                self._upsert_model(m['provider'], m['model'], m.get('capabilities') or ['chat'],
                                    vram_gb=m.get('vram_gb'), context_tokens=m.get('context_tokens'),
                                    free=bool(m.get('free', False)), persist=False)
            self._save()

    def _upsert_model(self, provider, model, capabilities, vram_gb=None, context_tokens=None,
                      free=None, enabled=True, persist=True, name=None):
        key = _model_key(provider, model)
        kind = 'local' if provider in LOCAL_PROVIDERS else 'cloud'
        prev = self._models.get(key) or {}
        entry = {
            'provider': str(provider), 'model': str(model),
            'name': str(name or prev.get('name') or key),
            'kind': kind,
            'capabilities': sorted({str(c) for c in (capabilities or ['chat'])}),
            'vram_gb': float(vram_gb) if vram_gb is not None else prev.get('vram_gb'),
            'context_tokens': int(context_tokens) if context_tokens else prev.get('context_tokens'),
            'free': bool(free) if free is not None else bool(prev.get('free', False)),
            'enabled': bool(enabled) if enabled is not None else bool(prev.get('enabled', True)),
            'attempts': int(prev.get('attempts', 0)),
            'successes': int(prev.get('successes', 0)),
            'total_latency_ms': int(prev.get('total_latency_ms', 0)),
            'total_tokens': int(prev.get('total_tokens', 0)),
        }
        self._models[key] = entry
        if persist:
            self._save()
        return entry

    def register_model(self, provider, model, capabilities=None, vram_gb=None, context_tokens=None, free=None, enabled=True):
        with self._lock:
            return self._upsert_model(provider, model, capabilities or ['chat'], vram_gb=vram_gb,
                                      context_tokens=context_tokens, free=free, enabled=enabled)

    def sync_local_models(self, base_url, timeout=2.0):
        """probe локального сервера (fake-server в тестах) → регистрация моделей с эвристикой capabilities."""
        res = probe_local_models(base_url, timeout=timeout)
        added = []
        if res['ok']:
            provider = 'ollama'
            try:
                from urllib.parse import urlparse
                port = urlparse(str(base_url)).port or 11434
                provider = {1234: 'lmstudio', 1235: 'bionic', 47831: 'strata', 8090: 'llamacpp'}.get(port, 'ollama')  # lane32 R-073
            except Exception:
                pass
            with self._lock:
                for m in res['models']:
                    if 'embed' in m['model'].lower():
                        continue
                    entry = self._upsert_model(provider, m['model'], _guess_capabilities(m['model']),
                                               vram_gb=m['size_gb'], persist=False)
                    added.append({'provider': entry['provider'], 'model': entry['model'],
                                  'vram_gb': entry['vram_gb'], 'capabilities': entry['capabilities']})
                if added:
                    self._save()
        return {'ok': res['ok'], 'added': added, 'error': res['error'], 'latency_ms': res['latency_ms'], 'count': len(added)}

    def sync_from_engine(self, engine):
        """Мягкий sync кандидатов из agent_engine (lazy; engine может быть None)."""
        added = []
        try:
            candidates = engine._get_candidates() if engine is not None else []
        except Exception:
            candidates = []
        with self._lock:
            for c in candidates:
                provider = str(c.get('provider', ''))
                model = str(c.get('model', ''))
                if not provider:
                    continue
                if _model_key(provider, model) in self._models:
                    continue
                self._upsert_model(provider, model, _guess_capabilities(model or provider), persist=False)
                added.append({'provider': provider, 'model': model})
            if added:
                self._save()
        return added

    # ---------------------------------------------------------- resources

    def refresh_resources(self, max_age_sec=5.0):
        """Кэш VRAM (nvidia-smi может быть медленным — вызывать не чаще max_age_sec)."""
        now = time.time()
        with self._lock:
            if now - self._vram_sampled_at < max_age_sec and self._vram_sampled_at:
                return self._vram_free_gb
            try:
                vram = obs.sample_resources().get('vram') or {}
                if vram.get('supported'):
                    self._vram_free_gb = round(float(vram.get('total_gb') or 0) - float(vram.get('used_gb') or 0), 1)
                    self._vram_supported = True
                else:
                    # OBS-01: unsupported != 0 — None, фильтр VRAM не применяется
                    self._vram_free_gb = None
                    self._vram_supported = False
            except Exception:
                self._vram_free_gb = None
                self._vram_supported = None
            self._vram_sampled_at = now
            return self._vram_free_gb

    def set_vram_free_gb(self, value):
        with self._lock:
            self._vram_free_gb = None if value is None else float(value)
            self._vram_sampled_at = time.time()

    # ---------------------------------------------------------- lookup

    def _required_capabilities(self, task):
        caps = set()
        kind = str((task or {}).get('kind') or 'chat')
        if kind not in TASK_KINDS:
            kind = 'chat'
        # R-093: screen -> vision (vision-контур R-086)
        caps.update(TASK_KIND_CAPS.get(kind, (kind,)))
        if (task or {}).get('requires_vision'):
            caps.add('vision')
        if (task or {}).get('requires_tools'):
            caps.add('tools')
        return caps

    def _effective(self, m):
        """R-093: capabilities/VRAM модели + merge из model_registry (purposes -> capabilities, size_gb -> VRAM). Read-only."""
        reg = _registry_entry(m['provider'], m['model']) or {}
        caps = set(m.get('capabilities') or []) | {str(p) for p in (reg.get('purposes') or [])}
        vram_gb = m.get('vram_gb')
        if vram_gb is None and reg.get('size_gb') is not None:
            try:
                vram_gb = float(reg['size_gb'])
            except (TypeError, ValueError):
                vram_gb = None
        purposes = [str(p) for p in (reg.get('purposes') or [])]
        return caps, vram_gb, purposes

    def _evaluate(self, task):
        """R-093: общий scoring для lookup/simulate -> (scored desc, skipped, required). Read-only (без записи stats/obs)."""
        task = task if isinstance(task, dict) else {}
        required = self._required_capabilities(task)
        ctx_tokens = int(task.get('context_tokens') or 0)
        # lane17 R-070 (ADR-09): allow_cloud=False — cloud исключается из рассмотрения (только opt-in)
        allow_cloud = task.get('allow_cloud', None)
        if allow_cloud is None:
            allow_cloud = global_allow_cloud()  # lane34 R-096: дефолт — глобальный no-cloud toggle из settings
        # lane37 R-118: политика роутинга (preferred_provider_by_kind, no_cloud, max_vram_gb) поверх task
        try:
            from . import policy as _rpol
            task = _rpol.apply_to_task(task)
            allow_cloud = task.get('allow_cloud', allow_cloud)
            preferred = task.get('preferred_provider')
        except Exception:
            preferred = None
        profile = task.get('profile')
        with self._lock:
            models = list(self._models.values())
            vram_free = self._vram_free_gb
        quota = get_quota_tracker()
        ledger_chk = {}  # R-171: кэш check() per provider на один _evaluate (hot path ≤ 5 мс, без I/O)
        scored = []
        skipped = []
        for m in models:
            if not m.get('enabled', True):
                continue
            if preferred and preferred not in PSEUDO_PROVIDERS and str(m.get('provider')) != str(preferred):  # lane37 R-118 (lane49: pseudo 'local'/'local.coder' — не hard-filter)
                skipped.append({'key': _model_key(m['provider'], m['model']), 'why': 'policy:preferred=%s' % preferred, 'purposes': []})
                continue
            key = _model_key(m['provider'], m['model'])
            caps, vram_gb, purposes = self._effective(m)
            if not required <= caps:
                skipped.append({'key': key, 'why': 'capability', 'purposes': purposes})
                continue
            if ctx_tokens and m.get('context_tokens') and ctx_tokens > int(m['context_tokens']):
                skipped.append({'key': key, 'why': 'context_window'})
                continue
            if m['kind'] == 'local' and vram_free is not None and vram_gb is not None:
                if float(vram_gb) + VRAM_RESERVE_GB > vram_free:
                    skipped.append({'key': key, 'why': 'vram'})
                    continue
            if m['kind'] == 'cloud':
                if allow_cloud is False:
                    skipped.append({'key': key, 'why': 'cloud:opt-in(ADR-09)'})
                    continue
                rem = quota.remaining(m['provider'])
                if rem.get('hard_stopped'):
                    skipped.append({'key': key, 'why': 'quota:' + str(rem.get('reason', ''))})
                    continue
                # R-171 (lane48, issue #197): quota-ledger — day-limit hard-stop / cooldown после 429.
                # Превышение day-лимита -> cloud пропускается, роутер уходит на local. Fail-open: UNAVAILABLE не блокирует.
                try:
                    from core.quota import get_ledger
                    if m['provider'] not in ledger_chk:
                        ledger_chk[m['provider']] = get_ledger().check(m['provider'])
                    chk = ledger_chk[m['provider']]
                    if chk.get('status') == 'OK':
                        if chk.get('cooldown_active'):
                            skipped.append({'key': key, 'why': 'ledger:cooldown', 'purposes': purposes})
                            continue
                        if chk.get('hard_stopped'):
                            skipped.append({'key': key, 'why': 'ledger:' + str(chk.get('reason') or 'day_limit'), 'purposes': purposes})
                            continue
                except Exception:
                    pass
            attempts = int(m.get('attempts', 0))
            successes = int(m.get('successes', 0))
            success_rate = (successes / attempts) if attempts else 0.5
            avg_latency = (m.get('total_latency_ms', 0) / attempts) if attempts else 0.0
            latency_score = 1.0 / (1.0 + avg_latency / 1000.0) if attempts else 0.5
            cost = 0.0 if m['kind'] == 'local' else (0.0 if m.get('free') else 1.0)
            score = SUCCESS_WEIGHT * success_rate + LATENCY_WEIGHT * latency_score - COST_WEIGHT * cost
            if m['kind'] == 'local':
                score += LOCAL_FIRST_BONUS
            if preferred == 'local.coder' and m['kind'] == 'local' and 'code' in caps:  # lane49 R-172 vibe_coding: local.coder first
                score += LOCAL_CODER_BONUS
            scored.append({'entry': m, 'score': score, 'purposes': purposes})
        scored.sort(key=lambda s: s['score'], reverse=True)
        return scored, skipped, required, profile

    @staticmethod
    def _decide(scored, skipped, required, latency_ms, profile=None):
        if scored:
            best = scored[0]['entry']
            reason_parts = ['local-first (ADR-09)' if best['kind'] == 'local' else 'cloud (нет локального кандидата или он заблокирован VRAM/quota; opt-in ADR-09)']
            if profile:  # lane49 R-172: trace «почему выбрана модель» для профиля
                reason_parts.append('profile=%s' % profile)
            reason_parts.append('capabilities=%s' % ','.join(sorted(required)))
            if skipped:
                reason_parts.append('skipped: ' + '; '.join('%s(%s)' % (s['key'], s['why']) for s in skipped[:4]))
            decision = {'model': best['model'], 'provider': best['provider'], 'reason': '; '.join(reason_parts),
                        'latency_ms': latency_ms, 'candidates': len(scored)}
        else:
            decision = {'model': '', 'provider': '', 'reason': 'no candidate: ' + ('; '.join('%s(%s)' % (s['key'], s['why']) for s in skipped) or 'matrix empty'),
                        'latency_ms': latency_ms, 'candidates': 0}
        return decision

    def lookup(self, task):
        """task: {kind, context_tokens?, requires_vision?, requires_tools?, allow_cloud?} -> decision dict (<= 5 ms, без I/O)."""
        t0 = time.perf_counter()
        task = task if isinstance(task, dict) else {}
        scored, skipped, required, profile = self._evaluate(task)
        latency_ms = int((time.perf_counter() - t0) * 1000)
        with self._lock:
            self._stats['lookups'] = int(self._stats.get('lookups', 0)) + 1
        decision = self._decide(scored, skipped, required, latency_ms, profile=profile)
        try:
            obs.inc('router.lookup')
            obs.gauge('router.lookup_ms.last', latency_ms)
            obs.emit('router.lookup', 'lookup kind=%s -> %s/%s (%d ms, %d candidates)' % (
                task.get('kind', 'chat'), decision['provider'], decision['model'], latency_ms, decision['candidates']),
                level='info', kind_task=str(task.get('kind', 'chat')), provider=decision['provider'],
                model=decision['model'], latency_ms=latency_ms, candidates=decision['candidates'])
        except Exception:
            pass
        return decision

    def route(self, task):
        """lane34 R-096: единая точка роутинга = lookup + envelope (sse-v1) + required capabilities. Read-only."""
        task = task if isinstance(task, dict) else {}
        decision = self.lookup(task)
        required = sorted(self._required_capabilities(task))
        return {
            'envelope': 'sse-v1',
            'type': 'router.decision',
            'task': {'kind': str(task.get('kind') or 'chat')},
            'decision': decision,
            'required_capabilities': required,
            'allow_cloud': task.get('allow_cloud', global_allow_cloud()),
            'allow_cloud_effective': bool(task.get('allow_cloud') if task.get('allow_cloud') is not None else (global_allow_cloud() if global_allow_cloud() is not None else False)),
            'local_first': True,
            'profile': task.get('profile'),  # lane49 R-172: активный профиль (или None)
        }

    def simulate(self, task):
        """R-093 (ROUTE-02): read-only симуляция роутинга — decision + полный reason trace (scores + skipped).

        Ничего не пишет: ни stats, ни matrix.json, ни obs-метрики (в отличие от lookup/record_result)."""
        t0 = time.perf_counter()
        task = task if isinstance(task, dict) else {}
        scored, skipped, required, profile = self._evaluate(task)
        latency_ms = int((time.perf_counter() - t0) * 1000)
        decision = self._decide(scored, skipped, required, latency_ms, profile=profile)
        trace = []
        for s in scored:
            e = s['entry']
            trace.append({'key': _model_key(e['provider'], e['model']), 'provider': e['provider'],
                          'model': e['model'], 'kind': e['kind'], 'score': round(float(s['score']), 4),
                          'selected': False, 'purposes': s.get('purposes') or []})
        for s in skipped:
            trace.append({'key': s['key'], 'skipped': True, 'why': s['why'],
                          'purposes': s.get('purposes') or []})
        if scored:
            trace[0]['selected'] = True
        norm = {'kind': str(task.get('kind') or 'chat')}
        if task.get('context_tokens'):
            norm['context_tokens'] = int(task['context_tokens'])
        if task.get('requires_vision'):
            norm['requires_vision'] = True
        if task.get('requires_tools'):
            norm['requires_tools'] = True
        if task.get('allow_cloud') is not None:
            norm['allow_cloud'] = bool(task['allow_cloud'])
        return {'task': norm, 'decision': decision, 'trace': trace, 'latency_ms': latency_ms}

    # ---------------------------------------------------------- record_result

    def record_result(self, task, model, ok, latency_ms, tokens, provider=None):
        """Auto-update success-rate; возвращает обновлённую запись + метрики."""
        task = task if isinstance(task, dict) else {}
        provider = str(provider or '')
        model = str(model or '')
        key = _model_key(provider, model)
        with self._lock:
            entry = self._models.get(key)
            if entry is None:
                entry = self._upsert_model(provider, model, [str(task.get('kind') or 'chat')], persist=False)
            entry['attempts'] = int(entry.get('attempts', 0)) + 1
            if ok:
                entry['successes'] = int(entry.get('successes', 0)) + 1
            entry['total_latency_ms'] = int(entry.get('total_latency_ms', 0)) + max(0, int(latency_ms or 0))
            entry['total_tokens'] = int(entry.get('total_tokens', 0)) + max(0, int(tokens or 0))
            is_local = entry['kind'] == 'local'
            self._stats['total_runs'] = int(self._stats.get('total_runs', 0)) + 1
            self._stats['total_tokens'] = int(self._stats.get('total_tokens', 0)) + max(0, int(tokens or 0))
            if is_local:
                self._stats['local_runs'] = int(self._stats.get('local_runs', 0)) + 1
                self._stats['local_tokens'] = int(self._stats.get('local_tokens', 0)) + max(0, int(tokens or 0))
            saved = self._save()
            total_tokens = int(self._stats.get('total_tokens', 0))
            local_tokens = int(self._stats.get('local_tokens', 0))
            total_runs = int(self._stats.get('total_runs', 0))
            local_runs = int(self._stats.get('local_runs', 0))
            util = (local_tokens / total_tokens) if total_tokens else ((local_runs / total_runs) if total_runs else None)
            attempts = entry['attempts']
            success_rate = entry['successes'] / attempts if attempts else None
            avg_latency = entry['total_latency_ms'] / attempts if attempts else None
        try:
            obs.inc('router.result', provider=entry['provider'], ok=bool(ok))
            if util is not None:
                obs.gauge('router.local_model_utilization_rate', round(util, 4))
            obs.emit('router.result', 'result %s/%s ok=%s latency=%dms tokens=%d success_rate=%s' % (
                entry['provider'], entry['model'], bool(ok), int(latency_ms or 0), int(tokens or 0),
                None if success_rate is None else round(success_rate, 3)),
                level='info', provider=entry['provider'], model=entry['model'], ok=bool(ok),
                latency_ms=int(latency_ms or 0), tokens=int(tokens or 0))
        except Exception:
            pass
        return {'success': True, 'saved': saved, 'provider': entry['provider'], 'model': entry['model'],
                'attempts': attempts, 'success_rate': None if success_rate is None else round(success_rate, 4),
                'avg_latency_ms': None if avg_latency is None else round(avg_latency, 1),
                'local_model_utilization_rate': None if util is None else round(util, 4),
                'load_error': self._load_error}

    # ---------------------------------------------------------- read views

    def list_models(self):
        with self._lock:
            out = []
            for m in self._models.values():
                attempts = int(m.get('attempts', 0))
                _caps, vram_gb, purposes = self._effective(m)
                out.append({
                    'provider': m['provider'], 'model': m['model'], 'name': m.get('name', ''),
                    'kind': m['kind'], 'capabilities': sorted(_caps),
                    'purposes': purposes,
                    'vram_gb': vram_gb if vram_gb is not None else m.get('vram_gb'),
                    'context_tokens': m.get('context_tokens'),
                    'free': bool(m.get('free', False)), 'enabled': bool(m.get('enabled', True)),
                    'attempts': attempts, 'successes': int(m.get('successes', 0)),
                    'success_rate': round(m['successes'] / attempts, 4) if attempts else None,
                    'avg_latency_ms': round(m.get('total_latency_ms', 0) / attempts, 1) if attempts else None,
                })
            out.sort(key=lambda x: (x['kind'] != 'local', x['provider'], x['model']))
            return out

    def stats(self):
        with self._lock:
            stats = dict(self._stats)
            stats['models'] = len(self._models)
            stats['vram_free_gb'] = self._vram_free_gb
            stats['vram_supported'] = self._vram_supported
            stats['policy'] = {'local_first': True, 'cloud': 'opt-in (ADR-09); fallback только quota 429 (ADR-12)'}
            stats['task_kinds'] = [t['kind'] for t in task_kinds()]
            stats['load_error'] = self._load_error
            total_runs = int(stats.get('total_runs', 0))
            local_runs = int(stats.get('local_runs', 0))
            stats['local_model_utilization_rate'] = round(local_runs / total_runs, 4) if total_runs else None
            return stats


_matrix = None
_matrix_lock = threading.Lock()
_data_dir = None


def default_data_dir():
    base = _data_dir or _default_base()
    return os.path.join(base, 'data', 'router')


def configure(data_dir=None):
    """Тесты/стартап: задать data dir и сбросить синглтоны."""
    global _data_dir, _matrix
    with _matrix_lock:
        _data_dir = os.path.abspath(data_dir) if data_dir else None
        _matrix = None
        get_quota_tracker().configure(_data_dir)
        try:
            from core.quota import configure as _quota_ledger_configure, get_ledger as _get_quota_ledger
            _quota_ledger_configure(_data_dir)
            _get_quota_ledger()  # прогрев ledger view до первого lookup (hot path без I/O)
        except Exception:
            pass
        return default_data_dir()


def get_matrix():
    global _matrix
    with _matrix_lock:
        if _matrix is None:
            _matrix = CapabilityMatrix(default_data_dir())
        return _matrix


def set_matrix(m):
    global _matrix
    with _matrix_lock:
        _matrix = m
        return _matrix


def reset():
    """Сброс синглтонов (тесты)."""
    global _matrix
    with _matrix_lock:
        _matrix = None
    get_quota_tracker().reset()
    try:
        from core.quota import reset as _quota_ledger_reset
        _quota_ledger_reset()
    except Exception:
        pass


def lookup(task):
    """Модульный shortcut: get_matrix().lookup(task) -> {'model', 'provider', 'reason', 'latency_ms', ...}."""
    return get_matrix().lookup(task)


def record_result(task, model, ok, latency_ms, tokens, provider=None):
    """Модульный shortcut: auto-update success-rate в matrix."""
    return get_matrix().record_result(task, model, ok, latency_ms, tokens, provider=provider)


def route(task):
    """lane34 R-096: модульный shortcut — get_matrix().route(task) -> envelope sse-v1 + decision."""
    return get_matrix().route(task)


def simulate(task):
    """R-093 (ROUTE-02): модульный shortcut — read-only симуляция: get_matrix().simulate(task) -> {task, decision, trace, latency_ms}."""
    return get_matrix().simulate(task)


def task_kinds():
    """R-093: список типов задач роутера -> [{'kind', 'required_capabilities', 'label'}]."""
    out = []
    for k in TASK_KINDS:
        out.append({'kind': k,
                    'required_capabilities': list(TASK_KIND_CAPS.get(k, (k,))),
                    'label': TASK_KIND_LABELS.get(k, k)})
    return out
