# agent_engine.py
# Version: единый источник — version.py (B68 FIX P2-21)

import asyncio
import hashlib
import os
import re
import threading
import time
import ollama
from collections import deque
from typing import List, Dict, AsyncGenerator
from version import VERSION as MASS_VERSION
from core.kernel import RunContext, BoundedStreamQueue  # 5.0.0 Stage 3: kernel facade (без смены поведения)
from core import obs as _obs
from core import providers_profile as _pp
from core.plugins.confirmations import ConfirmationManager, ConfirmationError
from core.plugins.permissions import permission_level

# фасад ядра: публичный re-export для потребителей agent_engine
KERNEL_FACADE = (RunContext, BoundedStreamQueue)


CAPABILITY_ID_RE = re.compile(r'^[a-z][a-z0-9_]*\.[a-z0-9_.]+$')

GATEWAY_TTL_SECONDS = 900

# AI-03 (R-020): критерии судьи council (зеркалят judge_instruction в stream_council).
JUDGE_CRITERIA = ['comparative_analysis', 'correctness', 'completeness', 'logic', 'practical_value']

# AI-02 (R-019): статическая матрица протоколов провайдеров (base_url/ключи подставляются из config).
# AI-02 (R-019) + lane17 R-069 (LOC-02): матрица протоколов — single source of truth в
# core.providers_profile (unification-план AI-02, R-066 п.4); base_url/ключи подставляются из config.
PROVIDER_PROTOCOL_META = _pp.protocol_meta_all()


def _prompt_sha(prompt):
    """AI-03 provenance: короткий sha256 промпта (без раскрытия содержимого)."""
    return hashlib.sha256(str(prompt or '').encode('utf-8', 'ignore')).hexdigest()[:16]

GATEWAY_POLICY_BY_LEVEL = {'read': 'auto', 'write': 'confirm', 'critical': 'critical'}


class GatewayError(Exception):
    def __init__(self, code, message, errors=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.errors = errors or []


def _type_ok(t, v):
    if t == 'string':
        return isinstance(v, str)
    if t == 'number':
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    if t == 'boolean':
        return isinstance(v, bool)
    if t == 'array':
        return isinstance(v, list)
    if t == 'object':
        return isinstance(v, dict)
    return True


def validate_params(schema, params):
    """Валидатор подмножества JSON Schema: type/required/enum/minimum/maximum/minItems/maxItems/items."""
    errors = []
    if schema is None:
        return errors
    if not isinstance(params, dict):
        return ['params must be an object']
    props = schema.get('properties') or {}
    for req in schema.get('required') or []:
        if req not in params:
            errors.append('missing required param: %s' % req)
    for key, spec in props.items():
        if key not in params:
            continue
        v = params[key]
        t = spec.get('type')
        if t and not _type_ok(t, v):
            errors.append('param %r must be of type %s' % (key, t))
            continue
        if 'enum' in spec and v not in spec['enum']:
            errors.append('param %r must be one of %r' % (key, spec['enum']))
        if t == 'number' and isinstance(v, (int, float)):
            if 'minimum' in spec and v < spec['minimum']:
                errors.append('param %r must be >= %s' % (key, spec['minimum']))
            if 'maximum' in spec and v > spec['maximum']:
                errors.append('param %r must be <= %s' % (key, spec['maximum']))
        if t == 'array' and isinstance(v, list):
            if 'minItems' in spec and len(v) < spec['minItems']:
                errors.append('param %r must have at least %d items' % (key, spec['minItems']))
            if 'maxItems' in spec and len(v) > spec['maxItems']:
                errors.append('param %r must have at most %d items' % (key, spec['maxItems']))
            it = (spec.get('items') or {}).get('type')
            for i, el in enumerate(v):
                if it and not _type_ok(it, el):
                    errors.append('param %r[%d] must be of type %s' % (key, i, it))
    return errors


class AgentCapability:
    def __init__(self, capability_id, permission, handler, schema=None, description='', source='agent'):
        self.id = capability_id
        self.permission = permission
        self.handler = handler
        self.schema = schema or None
        self.description = description
        self.source = source


class CapabilityGateway:
    """
    Шлюз структурированных действий AI-агента (AI-01 / R-018).

    capability ID вида `<namespace>.<name>`; params валидируются по schema capability;
    READ выполняется сразу (auto), WRITE/CRITICAL — только после подтверждения single-use
    токеном (TTL 15 мин, привязка к params-hash). Capabilities вида `<plugin_id>.<capability>`
    делегируются в Capability Gateway плагинов (core.plugins, свой confirm/токен).
    """

    def __init__(self, engine=None, plugin_manager=None, ttl=GATEWAY_TTL_SECONDS, now=None):
        self._engine = engine
        self._plugin_manager = plugin_manager
        self._confirmations = ConfirmationManager(path=None, ttl=ttl, now=now)
        self._caps = {}
        self._lock = threading.Lock()
        self._register_builtin()

    def _cfg(self):
        return (getattr(self._engine, 'config', None) if self._engine is not None else None) or {}

    def _register_builtin(self):
        self.register(AgentCapability(
            'agent.context.read', 'agent.read', self._cap_context_read,
            schema={
                'type': 'object',
                'required': ['files'],
                'properties': {
                    'files': {'type': 'array', 'minItems': 1, 'maxItems': 10, 'items': {'type': 'string'}},
                    'max_chars': {'type': 'number', 'minimum': 100, 'maximum': 40000},
                },
            },
            description='Read-only чтение файлов проекта (safe_path, внутри BASE)'))
        self.register(AgentCapability(
            'providers.status', 'providers.read', self._cap_providers_status,
            schema={
                'type': 'object',
                'properties': {
                    'providers': {'type': 'array', 'maxItems': 8, 'items': {'type': 'object'}},
                },
            },
            description='Read-only ping провайдеров (GET /api/tags|/models, validate_url, без ключей в ответе)'))
        self.register(AgentCapability(
            'models.list', 'models.read', self._cap_models_list,
            schema={
                'type': 'object',
                'required': ['provider'],
                'properties': {
                    'provider': {'type': 'string', 'enum': ['ollama', 'lmstudio', 'strata', 'bionic', 'llamacpp']},  # lane32 R-073
                },
            },
            description='Read-only список моделей локального провайдера'))

    def register(self, cap):
        with self._lock:
            if cap.id in self._caps:
                raise ValueError('capability already registered: %s' % cap.id)
            self._caps[cap.id] = cap

    def _get_plugin_manager(self):
        pm = self._plugin_manager
        if callable(pm):
            try:
                return pm()
            except Exception:
                return None
        if pm is not None:
            return pm
        try:
            from core.plugins import routes as _plugin_routes
            return _plugin_routes.get_manager()
        except Exception:
            return None

    def _cap_context_read(self, params):
        from patch_engine import safe_path, read_text
        max_chars = int(params.get('max_chars') or 12000)
        out = []
        for rel in params.get('files') or []:
            rel = str(rel).strip()
            fp = safe_path(rel) if rel else None
            if not fp or not os.path.isfile(fp):
                out.append({'path': rel, 'error': 'not found or outside project root'})
                continue
            try:
                txt = read_text(fp)
                truncated = len(txt) > max_chars
                if truncated:
                    txt = txt[:max_chars] + '\n... [обрезано по max_chars]'
                out.append({'path': rel, 'chars': len(txt), 'truncated': truncated, 'content': txt})
            except Exception as e:
                out.append({'path': rel, 'error': str(e)[:200]})
        return {'files': out}

    def _cap_providers_status(self, params):
        import requests
        from guards import validate_url
        cfg = self._cfg()
        defaults = {
            'ollama': cfg.get('ollama_url', 'http://127.0.0.1:11434'),
            'lmstudio': cfg.get('lmstudio_url', 'http://localhost:1234/v1'),
            'strata': cfg.get('strata_url', 'http://127.0.0.1:47831/v1'),
            'bionic': cfg.get('bionic_url', 'http://localhost:1235/v1'),
            'llamacpp': cfg.get('llamacpp_url', 'http://127.0.0.1:8090/v1'),  # lane32 R-073
        }
        statuses = {}
        for item in params.get('providers') or []:
            if not isinstance(item, dict):
                continue
            pid = str(item.get('id', '')).strip()
            if not pid:
                continue
            base = str(item.get('url') or defaults.get(pid) or '').strip().rstrip('/')
            if not base:
                statuses[pid] = {'online': False, 'latency': 0, 'models': [], 'error': 'no url'}
                continue
            ok, why = validate_url(base)
            if not ok:
                statuses[pid] = {'online': False, 'latency': 0, 'models': [], 'error': 'URL отклонён: ' + why}
                continue
            suffix = '/api/tags' if pid == 'ollama' else '/models'
            t0 = time.perf_counter()
            try:
                r = requests.get(base + suffix, timeout=2.5)
                ms = int((time.perf_counter() - t0) * 1000)
                if r.status_code == 200:
                    if pid == 'ollama':
                        models = [m.get('name', '') for m in r.json().get('models', []) if m.get('name')]
                    else:
                        models = [m.get('id', '') for m in r.json().get('data', []) if m.get('id') and 'embed' not in str(m.get('id')).lower()]
                    statuses[pid] = {'online': True, 'latency': ms, 'models': models}
                else:
                    statuses[pid] = {'online': False, 'latency': ms, 'models': [], 'error': 'HTTP %d' % r.status_code}
            except Exception as e:
                statuses[pid] = {'online': False, 'latency': 0, 'models': [], 'error': str(e)[:120]}
        return {'statuses': statuses}

    def _cap_models_list(self, params):
        import requests
        from guards import validate_url
        cfg = self._cfg()
        pid = params.get('provider')
        defaults = {
            'ollama': (cfg.get('ollama_url', 'http://127.0.0.1:11434'), '/api/tags'),
            'lmstudio': (cfg.get('lmstudio_url', 'http://localhost:1234/v1'), '/models'),
            'strata': (cfg.get('strata_url', 'http://127.0.0.1:47831/v1'), '/models'),
            'bionic': (cfg.get('bionic_url', 'http://localhost:1235/v1'), '/models'),
            'llamacpp': (cfg.get('llamacpp_url', 'http://127.0.0.1:8090/v1'), '/models'),  # lane32 R-073
        }
        base, suffix = defaults[pid]
        ok, why = validate_url(base)
        if not ok:
            raise GatewayError('url_rejected', 'URL отклонён: ' + why)
        r = requests.get(base + suffix, timeout=3)
        if r.status_code != 200:
            raise GatewayError('provider_error', 'HTTP %d от %s' % (r.status_code, pid))
        if pid == 'ollama':
            models = [{'name': m.get('name', ''), 'size_gb': round(m.get('size', 0) / 1073741824, 2)}
                      for m in r.json().get('models', []) if m.get('name')]
        else:
            models = [{'name': m.get('id', ''), 'size_gb': 0}
                      for m in r.json().get('data', []) if m.get('id') and 'embed' not in str(m.get('id')).lower()]
        return {'provider': pid, 'models': models}

    def list_capabilities(self):
        out = []
        with self._lock:
            caps = list(self._caps.values())
        for c in caps:
            try:
                level = permission_level(c.permission)
            except ValueError:
                level = c.permission
            out.append({'id': c.id, 'permission': c.permission, 'level': level,
                        'policy': GATEWAY_POLICY_BY_LEVEL.get(level, 'confirm'),
                        'schema': c.schema, 'description': c.description, 'source': c.source})
        mgr = self._get_plugin_manager()
        if mgr is not None:
            try:
                for rec in mgr.registry.all():
                    if getattr(rec, 'status', '') != 'running':
                        continue
                    try:
                        info = mgr.info(rec.id)
                    except Exception:
                        continue
                    for pc in info.get('capabilities') or []:
                        out.append({'id': '%s.%s' % (rec.id, pc.get('name', '')),
                                    'permission': pc.get('permission'), 'level': pc.get('permission'),
                                    'policy': pc.get('policy'), 'schema': None,
                                    'description': pc.get('description', ''), 'source': 'plugin:%s' % rec.id})
            except Exception:
                pass
        return out

    def pending_confirmations(self):
        return self._confirmations.pending('agent')

    def execute(self, capability_id, params=None, confirmation_token=None):
        cid = str(capability_id or '').strip()
        if not CAPABILITY_ID_RE.match(cid):
            return {'success': False, 'code': 'invalid_capability_id',
                    'error': 'invalid capability id: %r' % (capability_id,)}
        params = params if isinstance(params, dict) else {}
        cap = self._caps.get(cid)
        if cap is not None:
            return self._execute_builtin(cap, params, confirmation_token)
        plugin_id, _, pcap = cid.partition('.')
        mgr = self._get_plugin_manager()
        rec = None
        if mgr is not None:
            try:
                rec = mgr.registry.get(plugin_id)
            except Exception:
                rec = None
        if rec is None:
            return {'success': False, 'code': 'unknown_capability', 'error': 'unknown capability: %s' % cid}
        try:
            r = mgr.exec(plugin_id, pcap, params=params, confirmation_token=confirmation_token)
        except Exception as e:
            return {'success': False, 'code': 'capability_failed', 'error': str(e)[:200]}
        out = {'success': True, 'capability': cid, 'source': 'plugin:%s' % plugin_id}
        if isinstance(r, dict):
            out.update(r)
        else:
            out['status'] = 'done'
            out['result'] = r
        return out

    def _execute_builtin(self, cap, params, confirmation_token):
        errors = validate_params(cap.schema, params)
        if errors:
            return {'success': False, 'code': 'invalid_params', 'capability': cap.id,
                    'errors': errors, 'error': '; '.join(errors)}
        try:
            level = permission_level(cap.permission)
        except ValueError as e:
            return {'success': False, 'code': 'invalid_permission', 'capability': cap.id, 'error': str(e)}
        policy = GATEWAY_POLICY_BY_LEVEL.get(level, 'confirm')
        if policy == 'auto':
            if confirmation_token:
                return {'success': False, 'code': 'unexpected_confirmation', 'capability': cap.id,
                        'error': 'this capability does not require confirmation'}
            try:
                result = cap.handler(params)
            except GatewayError as e:
                return {'success': False, 'code': e.code, 'capability': cap.id, 'error': e.message}
            except Exception as e:
                return {'success': False, 'code': 'capability_failed', 'capability': cap.id, 'error': str(e)[:200]}
            return {'success': True, 'status': 'done', 'capability': cap.id, 'permission': level, 'result': result}
        if confirmation_token:
            try:
                self._confirmations.consume(confirmation_token, plugin_id='agent', capability=cap.id,
                                            permission=cap.permission, policy=policy, params=params)
            except ConfirmationError as e:
                return {'success': False, 'code': 'confirmation_invalid', 'capability': cap.id, 'error': str(e)}
            try:
                result = cap.handler(params)
            except Exception as e:
                return {'success': False, 'code': 'capability_failed', 'capability': cap.id, 'error': str(e)[:200]}
            return {'success': True, 'status': 'done', 'capability': cap.id, 'permission': level, 'result': result}
        conf = self._confirmations.create('agent', cap.id, params, cap.permission, policy)
        return {'success': True, 'status': 'confirmation_required', 'capability': cap.id, 'permission': level,
                'confirmation': conf}

    def decide(self, cid, approve):
        if approve:
            item = self._confirmations.peek(cid)
            if item is None:
                return {'success': False, 'code': 'confirmation_invalid',
                        'error': 'unknown or already used confirmation'}
            return self.execute(item['capability'], params=item.get('params') or {}, confirmation_token=cid)
        try:
            self._confirmations.reject(cid)
            return {'success': True, 'status': 'rejected', 'confirmation_id': cid}
        except ConfirmationError as e:
            return {'success': False, 'code': 'confirmation_invalid', 'error': str(e)}


class AgentEngine:
    def __init__(self, config, **kwargs):
        self.config = config
        self.log = kwargs.get('log_callback', lambda msg, lvl: print(f"[{lvl}] {msg}"))

        # lane17 R-070 (LOC-03, ADR-09 ACCEPTED): local-first жёстко; cloud — только явный opt-in (allow_cloud).
        self.policy = _pp.policy(config)
        allow_cloud = self.policy['allow_cloud']

        self.providers = {
            'ollama': True,
            'bionic': True,
            'lmstudio': True,
            'strata': True,
            'llamacpp': True,  # lane32 R-073
            'groq': bool(config.get('groq_api_key', '').strip()) and allow_cloud,
            'huggingface': bool(config.get('hf_api_key', '').strip()) and allow_cloud,
            'openrouter': bool(config.get('openrouter_api_key', '').strip()) and allow_cloud,
            'gemini': bool(config.get('gemini_api_key', '').strip()) and allow_cloud,
            'together': bool(config.get('together_api_key', '').strip()) and allow_cloud
        }

        self.log(f"Agent engine v{MASS_VERSION} initialized", "SUCCESS")
        self.log(f"[ADR-09] local-first: ON; cloud: {'OPT-IN ON' if allow_cloud else 'OFF (только fallback по quota 429, ADR-12)'}", "INFO")
        self.log("Available providers:", "INFO")
        for provider, active in self.providers.items():
            status = "OK" if active else "NO"
            self.log(f"  [{status}] {provider.upper()}", "INFO")
        self.log("=" * 60, "INFO")

        self._clients = {}
        self._init_clients()

        self.gateway = CapabilityGateway(engine=self)

        # AI-02/AI-03 (R-019/R-020): история запусков с метриками TTFT и provenance.
        self.run_history = deque(maxlen=50)
        self.last_run_context = None  # 5.2: RunContext последнего stream_task

    def provider_protocols(self) -> List[Dict]:
        """AI-02 (R-019): матрица протоколов провайдеров — kind/protocol/SSE/limits/fallback.

        base_url проходит через redaction (SEC-02), ключи nunca не отдаются (только флаг configured)."""
        out = []
        for pid, meta in PROVIDER_PROTOCOL_META.items():
            key = meta.get('key')
            base = meta.get('base_url') or self.config.get(meta.get('url_key', ''), meta.get('default_url', ''))
            try:
                base = _obs._redact(str(base or ''))
            except Exception:
                pass
            out.append({
                'id': pid,
                'kind': meta['kind'],
                'protocol': meta['protocol'],
                'streaming': meta['streaming'],
                'auth': meta['auth'],
                'api_key_configured': bool(key and str(self.config.get(key, '') or '').strip()),
                'base_url': base,
                'health_path': meta['health_path'],
                'timeout_sec': meta['timeout_sec'],
                'limits': meta.get('limits'),
                'enabled': bool(self.providers.get(pid)),
                'client_initialized': (pid == 'ollama' and getattr(self, '_ollama', None) is not None)
                                      or (pid in self._clients),
            })
        return out

    def fallback_chain(self) -> List[Dict]:
        """AI-02 (R-019): фактическая fallback-цепочка (порядок попыток провайдер/модель)."""
        return [{'order': i + 1, 'provider': c['provider'], 'model': c['model'], 'name': c['name']}
                for i, c in enumerate(self._get_candidates())]

    def local_policy(self) -> Dict:
        """lane17 R-070 (ADR-09): политика local-first (cloud — только opt-in allow_cloud)."""
        return _pp.policy(self.config)

    def provider_profiles(self) -> Dict:
        """lane17 R-069 (LOC-02): единый профиль провайдеров (capabilities/лимиты/health/TTFT/ресурсы) для UI."""
        return _pp.profile_snapshot(self.config, engine=self)

    def _record_run(self, mode: str, provider, model, elapsed, ttft, tokens, tps, provenance=None) -> Dict:
        """AI-02/AI-03: метрики запуска (TTFT/elapsed/tps) + provenance — в историю и core.obs (OBS-01)."""
        entry = {
            'mode': str(mode or 'task'),
            'provider': str(provider or ''),
            'model': str(model or ''),
            'elapsed_sec': round(float(elapsed or 0), 2),
            'ttft_sec': round(float(ttft if ttft is not None else (elapsed or 0)), 2),
            'tokens': int(tokens or 0),
            'tps': round(float(tps or 0), 1),
            'provenance': provenance or {},
        }
        self.run_history.append(entry)
        try:
            _obs.record_run(entry)
        except Exception:
            pass
        try:
            from core import model_registry as _mr
            _mr.get_registry().touch(entry['provider'], entry['model'], tokens=entry['tokens'])
        except Exception:
            pass
        return entry

    def run_metrics(self, limit: int = 20) -> List[Dict]:
        """AI-02/AI-03: read-only история последних запусков (метрики + provenance)."""
        rows = list(self.run_history)
        try:
            limit = max(1, min(int(limit), 50))
        except (TypeError, ValueError):
            limit = 20
        return rows[-limit:]

    @staticmethod
    def _parse_judge_winner(text: str, responses: List[Dict]):
        """AI-03: парсит вердикт судьи ('#N', 'Agent #N', 'Вариант N', 'Variant N') -> индекс ответа или None."""
        t = str(text or '')
        m = re.search(r'#\s*(\d+)', t) or re.search(
            r'(?i)(?:agent|вариант|variant|ответ|response)\b[^0-9\n]{0,24}?(\d+)', t)
        if not m:
            return None
        n = int(m.group(1))
        if 1 <= n <= len(responses):
            return n - 1
        return None

    def list_capabilities(self) -> List[Dict]:
        return self.gateway.list_capabilities()

    def execute_capability(self, capability_id: str, params: Dict = None, confirmation_token: str = None) -> Dict:
        return self.gateway.execute(capability_id, params=params, confirmation_token=confirmation_token)

    def decide_capability_confirmation(self, cid: str, approve: bool) -> Dict:
        return self.gateway.decide(cid, approve)

    def _init_clients(self):
        from openai import AsyncOpenAI

        self._ollama = ollama.Client(
            host=self.config.get('ollama_url', 'http://127.0.0.1:11434')
        )

        if self.providers.get('bionic'):
            self._clients['bionic'] = AsyncOpenAI(
                base_url=self.config.get('bionic_url', 'http://localhost:1235/v1'),
                api_key=self.config.get('bionic_api_key', 'lm-studio'),
                timeout=120.0
            )

        if self.providers.get('lmstudio'):
            self._clients['lmstudio'] = AsyncOpenAI(
                base_url=self.config.get('lmstudio_url', 'http://localhost:1234/v1'),
                api_key=self.config.get('lmstudio_api_key', 'lm-studio'),
                timeout=120.0
            )

        if self.providers.get('strata'):
            self._clients['strata'] = AsyncOpenAI(
                base_url=self.config.get('strata_url', 'http://127.0.0.1:47831/v1'),
                api_key=self.config.get('strata_api_key', 'strata'),
                timeout=120.0
            )

        if self.providers.get('llamacpp'):  # lane32 R-073
            self._clients['llamacpp'] = AsyncOpenAI(
                base_url=self.config.get('llamacpp_url', 'http://127.0.0.1:8090/v1'),
                api_key=self.config.get('llamacpp_api_key', 'llamacpp'),
                timeout=120.0
            )

        if self.providers['groq']:
            self._clients['groq'] = AsyncOpenAI(
                base_url="https://api.groq.com/openai/v1",
                api_key=self.config.get('groq_api_key', ''),
                timeout=60.0
            )

        if self.providers['openrouter']:
            self._clients['openrouter'] = AsyncOpenAI(
                base_url="https://openrouter.ai/api/v1",
                api_key=self.config.get('openrouter_api_key', ''),
                timeout=60.0
            )

        if self.providers['together']:
            self._clients['together'] = AsyncOpenAI(
                base_url="https://api.together.xyz/v1",
                api_key=self.config.get('together_api_key', ''),
                timeout=60.0
            )

        if self.providers['huggingface']:
            self._clients['huggingface'] = {
                'api_key': self.config.get('hf_api_key', ''),
                'timeout': 60.0
            }

    def _get_candidates(self) -> List[Dict]:
        # lane17 R-070 (ADR-09): local-first — локальные провайдеры всегда первые в цепочке;
        # cloud — только при opt-in (allow_cloud) и идут после локальных.
        candidates = []

        if self.providers['ollama']:
            candidates.extend([
                {"provider": "ollama", "model": "qwen2.5-coder:1.5b", "name": "Ollama: Qwen 1.5B"},
                {"provider": "ollama", "model": "qwen2.5-coder:14b", "name": "Ollama: Qwen 14B"}
            ])

        if self.providers['lmstudio']:
            candidates.append({"provider": "lmstudio", "model": "", "name": "LM Studio: default"})
        if self.providers['bionic']:
            candidates.append({"provider": "bionic", "model": "", "name": "Bionic: default"})
        if self.providers['strata']:
            candidates.append({"provider": "strata", "model": "", "name": "Strata: default"})
        if self.providers.get('llamacpp'):  # lane32 R-073: только GGUF-модели из registry (без них сервер не запущен — не добавляем default)
            try:
                from core import model_registry
                reg = model_registry.get_registry()
                for m in [m for m in reg.list() if m.get('provider') == 'llamacpp']:
                    candidates.append({"provider": "llamacpp", "model": m['model'], "name": "llama.cpp: %s" % m['model']})
            except Exception:
                pass

        if self.providers['groq']:
            candidates.extend([
                {"provider": "groq", "model": "llama-3.1-8b-versatile", "name": "Groq: Llama 8B"},
                {"provider": "groq", "model": "llama-3.1-70b-versatile", "name": "Groq: Llama 70B"}
            ])

        if self.providers['openrouter']:
            candidates.extend([
                {"provider": "openrouter", "model": "meta-llama/llama-3.1-8b-instruct:free", "name": "OpenRouter: Llama 8B (free)"},
                {"provider": "openrouter", "model": "qwen/qwen-2.5-coder-32b-instruct:free", "name": "OpenRouter: Qwen 32B (free)"}
            ])

        if self.providers['gemini']:
            candidates.append({
                "provider": "gemini",
                "model": "gemini-1.5-flash",
                "name": "Gemini: 1.5 Flash"
            })

        if self.providers['together']:
            candidates.extend([
                {"provider": "together", "model": "meta-llama/Llama-3.1-8B-Instruct-Turbo", "name": "Together: Llama 8B"},
                {"provider": "together", "model": "Qwen/Qwen2.5-Coder-32B-Instruct", "name": "Together: Qwen 32B"}
            ])

        if self.providers['huggingface']:
            candidates.extend([
                {"provider": "huggingface", "model": "meta-llama/Llama-3.1-8B-Instruct", "name": "HF: Llama 8B"},
                {"provider": "huggingface", "model": "Qwen/Qwen2.5-Coder-32B-Instruct", "name": "HF: Qwen 32B"}
            ])

        return candidates

    def _get_judge_model(self) -> Dict:
        if self.providers['groq']:
            return {"provider": "groq", "model": "llama-3.1-70b-versatile", "name": "Groq: Llama 70B (judge)"}
        elif self.providers['openrouter']:
            return {"provider": "openrouter", "model": "qwen/qwen-2.5-coder-32b-instruct:free", "name": "OpenRouter: Qwen 32B (judge)"}
        elif self.providers['together']:
            return {"provider": "together", "model": "Qwen/Qwen2.5-Coder-32B-Instruct", "name": "Together: Qwen 32B (judge)"}
        else:
            return {"provider": "ollama", "model": "qwen2.5-coder:14b", "name": "Ollama: Qwen 14B (judge)"}

    def get_model_settings(self, model: str = "") -> Dict:
        all_ms = self.config.get("model_settings") or {}
        if not isinstance(all_ms, dict):
            all_ms = {}
        m_cfg = all_ms.get(model) if model and isinstance(all_ms.get(model), dict) else {}
        default_ctx = int(self.config.get("default_num_ctx", 8192) or 8192)
        num_ctx = int(m_cfg.get("num_ctx", default_ctx) or default_ctx)
        num_predict = int(m_cfg.get("num_predict", 2048) or 2048)
        temperature = float(m_cfg.get("temperature", 0.25) if m_cfg.get("temperature") is not None else 0.25)
        bounds = (_pp.profile_of('ollama') or {}).get('limits_bounds') or {
            "num_ctx": [512, 131072], "num_predict": [128, 16384], "temperature": [0.0, 2.0]}
        return {
            "num_ctx": max(bounds["num_ctx"][0], min(bounds["num_ctx"][1], num_ctx)),
            "num_predict": max(bounds["num_predict"][0], min(bounds["num_predict"][1], num_predict)),
            "temperature": max(bounds["temperature"][0], min(bounds["temperature"][1], temperature)),
        }

    def verify_code_draft(self, draft_text: str = "") -> List[str]:
        issues = []
        txt = draft_text or ""
        low = txt.lower()
        if ("http://" in low) or ("https://" in low) or ("cdnjs" in low) or ("unpkg" in low):
            issues.append("обнаружены внешние ссылки или CDN")
        if "todo" in low or "placeholder" in low or "notimplementederror" in low:
            issues.append("обнаружены незавершённые заглушки/TODO")
        open_braces = txt.count("{") - txt.count("}")
        open_parens = txt.count("(") - txt.count(")")
        if abs(open_braces) > 1:
            issues.append(f"несбалансированные фигурные скобки ({txt.count('{')} / {txt.count('}')})")
        if abs(open_parens) > 1:
            issues.append(f"несбалансированные круглые скобки ({txt.count('(')} / {txt.count(')')})")
        return issues

    async def _query_ollama(self, model: str, messages: List[Dict], timeout: float = 120.0) -> str:
        m_cfg = self.get_model_settings(model)
        loop = asyncio.get_running_loop()
        def do_request():
            return self._ollama.chat(
                model=model,
                messages=messages,
                options={"num_predict": m_cfg["num_predict"], "num_ctx": m_cfg["num_ctx"], "temperature": m_cfg["temperature"]},
            )
        response = await asyncio.wait_for(loop.run_in_executor(None, do_request), timeout=timeout)
        return response['message']['content']



    async def run_task(self, prompt: str, status_callback=None, mode: str = "full", model: str = None, provider: str = None) -> str:
        self.log("=" * 70, "INFO")
        self.log(f"TASK: {prompt[:80]}", "INFO")
        self.log(f"MODE: {mode}", "INFO")
        if model and provider:
            self.log(f"TARGET: {provider} / {model}", "INFO")
            candidates = [{"provider": provider, "model": model, "name": f"{provider}: {model}"}]
        else:
            candidates = self._get_candidates()
        self.log("=" * 70, "INFO")
        active_providers = set(c['provider'].upper() for c in candidates)
        self.log(f"Active providers: {', '.join(sorted(active_providers))}", "INFO")
        self.log(f"Total models: {len(candidates)}", "INFO")
        if status_callback:
            status_callback(f"Sending to {len(candidates)} models...")

        def _all_failed():
            if status_callback:
                status_callback("All models failed")
            self.log("All models failed", "ERROR")
            return {
                "success": False,
                "result": "",
                "error": "All models failed",
                "providers": [c["provider"] for c in candidates],
                "candidates": candidates
            }

        # B59 FIX (P2-12): режим Fast — возвращаем ПЕРВЫЙ УСПЕШНО готовый ответ,
        # а не ждём самый медленный запрос: инкрементальный сбор, не прошедшие модели отменяются
        if mode == "fast":
            raw = [asyncio.ensure_future(self.get_code_response(c, prompt)) for c in candidates]
            self.log(f"Fast race: {len(raw)} models, first success wins", "INFO")
            winner = None
            try:
                for fut in asyncio.as_completed(raw):
                    try:
                        res = await fut
                    except Exception as ext:
                        res = ext
                    if isinstance(res, Exception):
                        self.log(f"[ERR] {res}", "ERROR")
                    elif isinstance(res, dict) and res.get("code"):
                        winner = res
                        break
                    else:
                        self.log(f"[WARN] {res['candidate']['name']}: {res.get('error')}", "WARN")
            finally:
                for t in raw:
                    if not t.done():
                        t.cancel()
                if raw:
                    await asyncio.gather(*raw, return_exceptions=True)
            if winner is None:
                self.log("Fast: no model answered", "ERROR")
                return _all_failed()
            winner_name = winner['candidate']['name']
            if status_callback:
                status_callback(f"Fast: {winner_name}")
            self.log(f"Fast: {winner_name}", "SUCCESS")
            return {
                "success": True,
                "result": winner["code"],
                "error": None,
                "providers": [winner['candidate']['provider']]
            }

        tasks = [self.get_code_response(c, prompt) for c in candidates]
        self.log("Parallel query...", "INFO")
        results = await asyncio.gather(*tasks, return_exceptions=True)
        valid_responses = []
        for res in results:
            if isinstance(res, Exception):
                self.log(f"[ERR] Critical: {res}", "ERROR")
            elif isinstance(res, dict) and res.get("code"):
                valid_responses.append(res)
            elif isinstance(res, dict):
                self.log(f"[WARN] {res['candidate']['name']}: {res.get('error')}", "WARN")
        self.log(f"Success: {len(valid_responses)} of {len(candidates)}", "INFO")
        if valid_responses:
            answered = [r['candidate']['name'] for r in valid_responses]
            self.log(f"Answered: {', '.join(answered)}", "SUCCESS")
        if not valid_responses:
            return _all_failed()
        winning_providers = [r['candidate']['provider'] for r in valid_responses]
        if mode == "fast":
            winner = valid_responses[0]['candidate']['name']
            if status_callback:
                status_callback(f"Fast: {winner}")
            self.log(f"Fast: {winner}", "SUCCESS")
            return {
                "success": True,
                "result": valid_responses[0]["code"],
                "error": None,
                "providers": winning_providers
            }
        if len(valid_responses) == 1:
            if status_callback:
                status_callback("1 response")
            self.log("Only 1 response", "INFO")
            return {
                "success": True,
                "result": valid_responses[0]["code"],
                "error": None,
                "providers": winning_providers
            }
        if status_callback:
            status_callback("Judge...")
        judge_result = await self.judge_responses(prompt, valid_responses)
        if judge_result.get("code"):
            if status_callback:
                status_callback("Judge selected")
            return {
                "success": True,
                "result": judge_result["code"],
                "error": None,
                "providers": [r['candidate']['provider'] for r in valid_responses]
            }
        else:
            self.log("Judge failed, taking first", "WARN")
            if status_callback:
                status_callback("Taking first")
            return {
                "success": True,
                "result": valid_responses[0]["code"],
                "error": "Judge failed",
                "providers": [r["candidate"]["provider"] for r in valid_responses]
            }

    async def _ollama_chat_fallback(self, prompt: str, provider: str, model: str, system_prompt: str = None) -> AsyncGenerator[Dict, None]:
        """B58 FIX: режим 'all' — ротационный failover по цепочке кандидатов
        от внешних к локальным. B60 FIX: явное событие ошибки со списком
        исключённых провайдеров, если не ответил ни один."""
        target_provider = (provider or "ollama").lower()
        target_model = (model or "").strip()
        sys_msg = (system_prompt or "").strip() or "You are a helpful AI assistant and expert programmer. Answer clearly and concisely in the user's language. When writing code, return clean code without markdown code fences."
        messages = [
            {"role": "system", "content": sys_msg},
            {"role": "user", "content": prompt}
        ]

        if target_provider == "all":
            attempts = self._get_candidates()
        else:
            if not target_model:
                target_model = await self._resolve_default_model(target_provider)
            attempts = [{"provider": target_provider, "model": target_model, "name": f"{target_provider}: {target_model}"}]

        self.log(f"[STREAM] failover chain: {len(attempts)} candidates", "INFO")
        exhausted = []
        for idx, cand in enumerate(attempts):
            cprov = cand["provider"]
            cmodel = cand["model"]
            if cprov in ("bionic", "lmstudio", "strata") and (not cmodel or cmodel == "default"):
                cmodel = await self._resolve_default_model(cprov)
                cand = {"provider": cprov, "model": cmodel, "name": f"{cprov}: {cmodel}"}
            self.log(f"[STREAM] attempt {idx + 1}: {cprov} / {cmodel}", "INFO")
            queue: asyncio.Queue = asyncio.Queue()
            loop = asyncio.get_running_loop()
            stop_flag = {"stop": False}

            m_cfg = self.get_model_settings(cmodel)
            def worker(provider_name, model_name, cfg=m_cfg):
                try:
                    if provider_name == "ollama":
                        stream = self._ollama.chat(model=model_name, messages=messages, stream=True, options={"num_predict": cfg["num_predict"], "num_ctx": cfg["num_ctx"], "temperature": cfg["temperature"]})
                        for part in stream:
                            if stop_flag["stop"]:
                                break
                            chunk = part.get("message", {}).get("content", "")
                            if chunk:
                                loop.call_soon_threadsafe(queue.put_nowait, ("chunk", chunk))
                    else:
                        client = self._clients.get(provider_name)
                        if not client:
                            raise Exception(f"Client {provider_name} not initialized")
                        resp = asyncio.run(client.chat.completions.create(
                            model=model_name,
                            messages=messages,
                            temperature=0.3,
                            stream=True
                        ))
                        for part in resp:
                            if stop_flag["stop"]:
                                break
                            delta = part.choices[0].delta.content if part.choices else None
                            if delta:
                                loop.call_soon_threadsafe(queue.put_nowait, ("chunk", delta))
                    loop.call_soon_threadsafe(queue.put_nowait, ("done", None))
                except Exception as err:
                    loop.call_soon_threadsafe(queue.put_nowait, ("error", str(err)))

            fut = loop.run_in_executor(None, worker, cprov, cmodel)
            chunked = False
            try:
                while True:
                    kind, val = await queue.get()
                    if kind == "chunk":
                        chunked = True
                        yield {"type": "chunk", "content": val}
                    elif kind == "error":
                        raise Exception(val)
                    elif kind == "done":
                        break
                if not chunked:
                    raise Exception("пустой ответ провайдера")
            except asyncio.CancelledError:
                self.log(f"[STREAM] Cancelled: {cprov}/{cmodel}", "WARN")
                raise
            except Exception as e:
                self.log(f"[STREAM ERR] {cprov}/{cmodel}: {str(e)[:120]}", "ERROR")
                exhausted.append({"provider": cprov, "model": cmodel, "error": str(e)})
                yield {"type": "failover", "provider": cprov, "model": cmodel, "error": str(e), "next": (idx + 1) < len(attempts)}
                continue
            finally:
                stop_flag["stop"] = True
                if not fut.done():
                    fut.cancel()

            yield {"type": "done", "provider": cprov, "model": cmodel}
            return

        yield {
            "type": "error",
            "error": "Ответ не получен ни от одного провайдера в цепочке failover",
            "providers": [e["provider"] for e in exhausted],
            "details": exhausted
        }

    async def _query_openai_style(self, provider: str, model: str, messages: List[Dict], timeout: float = 60.0) -> str:
        client = self._clients.get(provider)
        if not client:
            raise Exception(f"Client {provider} not initialized")

        if provider == 'llamacpp' and not model:  # lane32 R-073: llama-server отдаёт загруженную модель через /v1/models
            model = await self._llamacpp_default_model(client)
        response = await asyncio.wait_for(
            client.chat.completions.create(model=model, messages=messages, temperature=0.3),
            timeout=timeout
        )
        return response.choices[0].message.content

    async def _llamacpp_default_model(self, client) -> str:  # lane32 R-073
        try:
            resp = await asyncio.wait_for(client.models.list(), timeout=5.0)
            rows = [m.id for m in (resp.data or []) if getattr(m, 'id', '') and 'embed' not in m.id.lower()]
            return rows[0] if rows else ''
        except Exception:
            return ''

    async def _query_gemini(self, model: str, messages: List[Dict], timeout: float = 60.0) -> str:
        import aiohttp

        api_key = self.config.get('gemini_api_key', '')
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers = {"x-goog-api-key": api_key}

        contents = []
        for msg in messages:
            role = "model" if msg["role"] == "assistant" else "user"
            contents.append({
                "role": role,
                "parts": [{"text": msg["content"]}]
            })

        payload = {
            "contents": contents,
            "generationConfig": {
                "temperature": 0.3,
                "maxOutputTokens": 1000
            }
        }

        async with aiohttp.ClientSession() as session:
            async with session.post(url, headers=headers, json=payload, timeout=aiohttp.ClientTimeout(total=timeout)) as response:
                if response.status != 200:
                    error_text = await response.text()
                    raise Exception(f"Gemini API error {response.status}: {error_text[:100]}")
                result = await response.json()
                return result['candidates'][0]['content']['parts'][0]['text']

    async def _query_huggingface(self, model: str, messages: List[Dict], timeout: float = 60.0) -> str:
        import aiohttp
        api_key = self.config.get('hf_api_key', '')
        url = f"https://api-inference.huggingface.co/models/{model}"
        headers = {"Authorization": f"Bearer {api_key}"}
        prompt = messages[-1]['content']
        async with aiohttp.ClientSession() as session:
            async with session.post(url, headers=headers, json={"inputs": prompt}, timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
                if resp.status != 200:
                    error_text = await resp.text()
                    raise Exception(f"HF API error {resp.status}: {error_text[:100]}")
                result = await resp.json()
                return result[0]['generated_text']

    async def _query_model(self, candidate: Dict, messages: List[Dict], timeout: float = 120.0) -> str:
        provider = candidate['provider']
        model = candidate['model']

        if provider == 'ollama':
            return await self._query_ollama(model, messages, timeout)
        elif provider in ['groq', 'openrouter', 'together', 'bionic', 'lmstudio', 'strata', 'llamacpp']:  # lane32 R-073
            return await self._query_openai_style(provider, model, messages, timeout)
        elif provider == 'gemini':
            return await self._query_gemini(model, messages, timeout)
        elif provider == 'huggingface':
            return await self._query_huggingface(model, messages, timeout)
        else:
            raise Exception(f"Unknown provider: {provider}")

    async def get_code_response(self, candidate: Dict, prompt: str) -> Dict:
        provider = candidate['provider'].upper()
        model_name = candidate['name']

        self.log(f"[{provider}] {model_name}...", "INFO")

        messages = [
            {"role": "system", "content": "You are an expert programmer in Python and VBA. Write clean, efficient code. Return ONLY code without explanations."},
            {"role": "user", "content": prompt}
        ]

        max_retries = 2
        for attempt in range(max_retries + 1):
            try:
                code = await self._query_model(candidate, messages, timeout=120.0)
                self.log(f"[OK] [{provider}] {model_name}: {len(code)} chars", "SUCCESS")
                return {"candidate": candidate, "code": code, "error": None}
            except asyncio.TimeoutError:
                if attempt < max_retries:
                    self.log(f"[{provider}] Retry {attempt+2}/{max_retries+1}...", "WARN")
                    await asyncio.sleep(2)
                    continue
                self.log(f"[{provider}] {model_name}: TIMEOUT", "ERROR")
                return {"candidate": candidate, "code": None, "error": "Timeout"}
            except Exception as e:
                self.log(f"[ERR] [{provider}] {model_name}: {str(e)[:60]}", "ERROR")
                return {"candidate": candidate, "code": None, "error": str(e)}

    async def judge_responses(self, prompt: str, responses: List[Dict]) -> Dict:
        judge = self._get_judge_model()
        provider = judge['provider'].upper()
        self.log(f"[JUDGE] [{provider}] Analyzing {len(responses)} responses...", "INFO")

        candidates_text = "\n\n".join([
            f"=== VARIANT #{i+1} ({r['candidate']['name']}) ===\n{r['code']}"
            for i, r in enumerate(responses)
        ])

        judge_prompt = f"""You are an expert programmer and judge. Choose the best variant.

TASK: {prompt}

VARIANTS:
{candidates_text}

CRITERIA: correctness, logic, completeness, readability.

Return ONLY the code of the best variant WITHOUT markdown and explanations.

ANSWER (code only):"""

        messages = [{"role": "user", "content": judge_prompt}]

        try:
            best_code = await self._query_model(judge, messages, timeout=120.0)
            self.log(f"[OK] [{provider}] Judge selected: {len(best_code)} chars", "SUCCESS")
            return {"code": best_code, "error": None, "judge": judge}
        except Exception as e:
            self.log(f"[ERR] [{provider}] Judge error: {str(e)[:60]}", "ERROR")
            return {"code": None, "error": str(e), "judge": judge}

    async def stream_task(self, prompt: str, mode: str = "fast", model: str = None, provider: str = None, system_prompt: str = None) -> AsyncGenerator[Dict, None]:
        start_time = time.perf_counter()
        first_token_time = None
        total_chars = 0
        # 5.2: RunContext на каждый стрим (facade уже импортирован); отмена завершает worker
        ctx = RunContext()
        self.last_run_context = ctx

        target_provider = (provider or "ollama").lower()
        target_model = (model or "").strip()

        if target_provider == "all" and not target_model:
            async for ev in self._ollama_chat_fallback(prompt, "all", "", system_prompt=system_prompt):
                if ev.get("type") == "chunk":
                    if first_token_time is None:
                        first_token_time = time.perf_counter() - start_time
                    total_chars += len(ev.get("content", ""))
                yield ev
            return
        elif not target_model:
            if target_provider in ("bionic", "lmstudio", "strata"):
                try:
                    client = self._clients.get(target_provider)
                    if client:
                        models_resp = await client.models.list()
                        chat_models = [m.id for m in (models_resp.data or []) if 'embed' not in m.id.lower()]
                        if chat_models:
                            target_model = chat_models[0]
                        elif models_resp.data:
                            target_model = models_resp.data[0].id
                except Exception:
                    pass
                if not target_model:
                    target_model = "default"
            else:
                candidates = [c for c in self._get_candidates() if c["provider"] == target_provider]
                target_model = candidates[0]["model"] if candidates else "qwen2.5-coder:1.5b"

        sys_msg = (system_prompt or "").strip() or "You are a helpful AI assistant and expert programmer. Answer clearly and concisely in the user's language. When writing code, return clean code without markdown code fences."
        messages = [
            {"role": "system", "content": sys_msg},
            {"role": "user", "content": prompt}
        ]

        self.log(f"[STREAM] {target_provider} / {target_model}", "INFO")

        try:
            if target_provider == "ollama":
                # 5.2: bounded очередь с backpressure вместо неограниченной asyncio.Queue()
                queue = BoundedStreamQueue(maxsize=1000)
                loop = asyncio.get_running_loop()
                stop_flag = {"stop": False}

                m_cfg = self.get_model_settings(target_model)
                def worker(cfg=m_cfg):
                    try:
                        stream = self._ollama.chat(model=target_model, messages=messages, stream=True, options={"num_predict": cfg["num_predict"], "num_ctx": cfg["num_ctx"], "temperature": cfg["temperature"]})
                        for part in stream:
                            if stop_flag["stop"] or ctx.cancelled:
                                break
                            chunk = part.get("message", {}).get("content", "")
                            if chunk:
                                loop.call_soon_threadsafe(queue.put_nowait, ("chunk", chunk))
                        loop.call_soon_threadsafe(queue.put_nowait, ("done", None))
                    except Exception as err:
                        loop.call_soon_threadsafe(queue.put_nowait, ("error", str(err)))

                fut = loop.run_in_executor(None, worker)
                try:
                    while True:
                        kind, val = await queue.get()
                        if kind == "chunk":
                            if first_token_time is None:
                                first_token_time = time.perf_counter() - start_time
                            total_chars += len(val)
                            yield {"type": "chunk", "content": val}
                        elif kind == "error":
                            raise Exception(val)
                        elif kind == "done":
                            break
                finally:
                    stop_flag["stop"] = True
                    ctx.cancellation.cancel()
                    if not fut.done():
                        fut.cancel()

            elif target_provider in ("groq", "openrouter", "together", "bionic", "lmstudio", "strata"):
                client = self._clients.get(target_provider)
                if not client:
                    raise Exception(f"Client {target_provider} not initialized")
                stream = await client.chat.completions.create(
                    model=target_model,
                    messages=messages,
                    temperature=0.3,
                    stream=True
                )
                async for part in stream:
                    delta = part.choices[0].delta.content if part.choices else None
                    if delta:
                        if first_token_time is None:
                            first_token_time = time.perf_counter() - start_time
                        total_chars += len(delta)
                        yield {"type": "chunk", "content": delta}
            else:
                res = await self.run_task(prompt, mode=mode, model=target_model, provider=target_provider)
                text = res.get("result", "") if isinstance(res, dict) else (res or "")
                ok = bool(res.get("success", True)) if isinstance(res, dict) else True
                first_token_time = time.perf_counter() - start_time
                total_chars = len(text)
                if not ok:
                    yield {"type": "error", "error": res.get("error", "generation failed"), "providers": res.get("providers", [])}
                elif text:
                    yield {"type": "chunk", "content": text}

            elapsed = max(time.perf_counter() - start_time, 0.001)
            est_tokens = max(1, total_chars // 4)
            tps = round(est_tokens / elapsed, 1)
            provenance = {"mode": "stream", "provider": target_provider, "model": target_model,
                          "prompt_sha256": _prompt_sha(prompt)}
            self._record_run("stream", target_provider, target_model, elapsed,
                             first_token_time, est_tokens, tps, provenance=provenance)
            yield {
                "type": "meta",
                "provider": target_provider,
                "model": target_model,
                "elapsed_sec": round(elapsed, 2),
                "ttft_sec": round(first_token_time or elapsed, 2),
                "tokens": est_tokens,
                "tps": tps,
                "provenance": provenance
            }
            yield {"type": "done"}
        except asyncio.CancelledError:
            self.log(f"[STREAM] Cancelled: {target_provider}/{target_model}", "WARN")
            raise
        except Exception as e:
            self.log(f"[STREAM ERR] {str(e)[:120]}", "ERROR")
            yield {"type": "error", "error": str(e)}

    async def _resolve_default_model(self, provider: str) -> str:
        prov = (provider or "ollama").lower()
        if prov == "ollama":
            try:
                loop = asyncio.get_running_loop()
                listed = await loop.run_in_executor(None, self._ollama.list)
                models = listed.get("models", []) if isinstance(listed, dict) else getattr(listed, "models", [])
                for m in models:
                    name = m.get("name") if isinstance(m, dict) else getattr(m, "model", "")
                    if name and "embed" not in name.lower():
                        return name
            except Exception:
                pass
            return "qwen2.5-coder:14b"
        if prov in ("bionic", "lmstudio", "strata"):
            try:
                client = self._clients.get(prov)
                if client:
                    resp = await client.models.list()
                    chat_models = [m.id for m in (resp.data or []) if "embed" not in m.id.lower()]
                    if chat_models:
                        return chat_models[0]
                    if resp.data:
                        return resp.data[0].id
            except Exception:
                pass
            return "default"
        candidates = [c for c in self._get_candidates() if c["provider"] == prov]
        return candidates[0]["model"] if candidates else "qwen2.5-coder:14b"

    async def stream_council(self, prompt: str, agents: List[Dict], judge: Dict = None) -> AsyncGenerator[Dict, None]:
        start_time = time.perf_counter()
        psha = _prompt_sha(prompt)
        all_done = []
        active_agents = [a for a in (agents or []) if a.get("enabled", True)]
        if not active_agents:
            yield {"type": "error", "error": "Нет активных агентов для консилиума"}
            return

        self.log(f"[COUNCIL] Starting with {len(active_agents)} agents", "INFO")
        yield {"type": "status", "content": f"⏳ Консилиум: параллельный опрос {len(active_agents)} агентов..."}

        async def ask_agent(ag: Dict) -> Dict:
            t0 = time.perf_counter()
            name = ag.get("name") or "Agent"
            prov = (ag.get("provider") or "ollama").lower()
            if prov == "all":
                prov = "ollama"
            mdl = (ag.get("model") or "").strip()
            if not mdl:
                mdl = await self._resolve_default_model(prov)
            sys_msg = (ag.get("systemPrompt") or ag.get("system_prompt") or "").strip() or (
                "You are a helpful AI assistant and expert engineer. Answer clearly and concisely in the user's language."
            )
            messages = [
                {"role": "system", "content": sys_msg},
                {"role": "user", "content": prompt}
            ]
            try:
                text = await self._query_model({"provider": prov, "model": mdl, "name": name}, messages, timeout=120.0)
                elapsed = round(time.perf_counter() - t0, 2)
                self.log(f"[COUNCIL OK] {name} ({prov}/{mdl}) in {elapsed}s", "SUCCESS")
                return {"name": name, "provider": prov, "model": mdl, "elapsed_sec": elapsed, "content": text,
                        "error": None, "prompt_sha256": psha}
            except Exception as err:
                elapsed = round(time.perf_counter() - t0, 2)
                self.log(f"[COUNCIL ERR] {name}: {str(err)[:100]}", "ERROR")
                return {"name": name, "provider": prov, "model": mdl, "elapsed_sec": elapsed, "content": None,
                        "error": str(err), "prompt_sha256": psha}

        tasks = [asyncio.create_task(ask_agent(ag)) for ag in active_agents]
        valid_responses = []
        try:
            for fut in asyncio.as_completed(tasks):
                res = await fut
                all_done.append(res)
                yield {"type": "agent_done", **res}
                if res.get("content"):
                    valid_responses.append(res)
        except asyncio.CancelledError:
            for t in tasks:
                if not t.done():
                    t.cancel()
            raise

        if not valid_responses:
            yield {"type": "error", "error": "Ни один из активных агентов не смог сформировать ответ"}
            return

        if len(valid_responses) == 1:
            only = valid_responses[0]
            total_elapsed = max(time.perf_counter() - start_time, 0.001)
            est_tokens = max(1, len(only["content"]) // 4)
            tps = round(est_tokens / total_elapsed, 1)
            provenance = {
                "mode": "council",
                "prompt_sha256": psha,
                "agents": [{"name": r.get("name"), "provider": r.get("provider"), "model": r.get("model"),
                            "elapsed_sec": r.get("elapsed_sec"), "ok": bool(r.get("content"))} for r in all_done],
                "judge": None,
                "criteria": list(JUDGE_CRITERIA),
            }
            self._record_run("council", only["provider"], only["model"], total_elapsed,
                             only["elapsed_sec"], est_tokens, tps, provenance=provenance)
            yield {"type": "single_winner", "name": only["name"], "content": only["content"]}
            yield {
                "type": "meta",
                "provider": only["provider"],
                "model": only["model"],
                "elapsed_sec": round(total_elapsed, 2),
                "ttft_sec": only["elapsed_sec"],
                "tokens": est_tokens,
                "tps": tps,
                "provenance": provenance
            }
            yield {"type": "done"}
            return

        if judge and isinstance(judge, dict):
            j_name = judge.get("name") or "Judge"
            j_prov = (judge.get("provider") or "ollama").lower()
            if j_prov == "all":
                j_prov = "ollama"
            j_mdl = (judge.get("model") or "").strip() or await self._resolve_default_model(j_prov)
            j_sys = (judge.get("systemPrompt") or judge.get("system_prompt") or "").strip()
        else:
            fallback_j = self._get_judge_model()
            j_name = fallback_j["name"]
            j_prov = fallback_j["provider"]
            j_mdl = fallback_j["model"]
            j_sys = ""

        yield {"type": "status", "content": f"⚖️ Судья ({j_name} • {j_prov}/{j_mdl}) анализирует {len(valid_responses)} ответов..."}

        variants_block = "\n\n".join([
            f"=== ОТВЕТ АГЕНТА #{i+1}: {r['name']} ({r['provider']}/{r['model']}) ===\n{r['content']}"
            for i, r in enumerate(valid_responses)
        ])
        judge_instruction = (
            f"{j_sys}\n\n" if j_sys else ""
        ) + (
            "Ты выступаешь в роли Судьи консилиума ИИ-агентов. Проанализируй предложенные ниже ответы на задачу пользователя, "
            "сравни их по точности, полноте, логике и практической пользе. Сформируй лучший итоговый ответ (выбери сильнейший вариант или объедини лучшие части, исправив возможные неточности). "
            "Отвечай на языке пользователя чётко и по делу.\n\n"
            f"ЗАДАЧА ПОЛЬЗОВАТЕЛЯ:\n{prompt}\n\n"
            f"ВАРИАНТЫ АГЕНТОВ:\n{variants_block}\n\n"
            "ИТОГОВЫЙ ВЕРДИКТ СУДЬИ:"
        )

        judge_messages = [{"role": "user", "content": judge_instruction}]
        judge_t0 = time.perf_counter()
        first_token_time = None
        judge_chars = 0
        judge_text = ""

        try:
            if j_prov in ("groq", "openrouter", "together", "bionic", "lmstudio", "strata") and self._clients.get(j_prov):
                client = self._clients[j_prov]
                stream = await client.chat.completions.create(
                    model=j_mdl,
                    messages=judge_messages,
                    temperature=0.2,
                    stream=True
                )
                async for part in stream:
                    delta = part.choices[0].delta.content if part.choices else None
                    if delta:
                        if first_token_time is None:
                            first_token_time = time.perf_counter() - judge_t0
                        judge_chars += len(delta)
                        judge_text += delta
                        yield {"type": "judge_chunk", "judge_name": j_name, "content": delta}
            else:
                verdict = await self._query_model({"provider": j_prov, "model": j_mdl, "name": j_name}, judge_messages, timeout=120.0)
                first_token_time = time.perf_counter() - judge_t0
                judge_chars = len(verdict or "")
                judge_text = verdict or ""
                yield {"type": "judge_chunk", "judge_name": j_name, "content": verdict or ""}

            total_elapsed = max(time.perf_counter() - start_time, 0.001)
            est_tokens = max(1, judge_chars // 4)
            tps = round(est_tokens / max(time.perf_counter() - judge_t0, 0.001), 1)
            winner_idx = self._parse_judge_winner(judge_text, valid_responses)
            provenance = {
                "mode": "council",
                "prompt_sha256": psha,
                "agents": [{"name": r.get("name"), "provider": r.get("provider"), "model": r.get("model"),
                            "elapsed_sec": r.get("elapsed_sec"), "ok": bool(r.get("content"))} for r in all_done],
                "judge": {"name": j_name, "provider": j_prov, "model": j_mdl},
                "criteria": list(JUDGE_CRITERIA),
                "winner_index": winner_idx,
            }
            self._record_run("council", f"council->{j_prov}", j_mdl, total_elapsed,
                             first_token_time, est_tokens, tps, provenance=provenance)
            yield {
                "type": "judge_verdict",
                "judge": provenance["judge"],
                "winner_index": winner_idx,
                "winner_name": valid_responses[winner_idx]["name"] if winner_idx is not None else None,
                "criteria": list(JUDGE_CRITERIA)
            }
            yield {
                "type": "meta",
                "provider": f"council→{j_prov}",
                "model": j_mdl,
                "elapsed_sec": round(total_elapsed, 2),
                "ttft_sec": round(first_token_time or total_elapsed, 2),
                "tokens": est_tokens,
                "tps": tps,
                "provenance": provenance
            }
            yield {"type": "done"}
        except Exception as e:
            self.log(f"[COUNCIL JUDGE ERR] {str(e)[:120]}", "ERROR")
            yield {"type": "error", "error": f"Ошибка судьи ({j_name}): {str(e)}"}

    async def stream_pipeline(self, prompt: str, steps: List[Dict]) -> AsyncGenerator[Dict, None]:
        start_time = time.perf_counter()
        valid_steps = [s for s in (steps or []) if isinstance(s, dict)]
        if not valid_steps:
            yield {"type": "error", "error": "В цепочке нет ни одного шага"}
            return

        total_steps = len(valid_steps)
        self.log(f"[PIPELINE] Starting {total_steps}-step pipeline", "INFO")
        previous_output = ""
        total_chars = 0
        first_token_time = None
        last_prov = "ollama"
        last_mdl = "default"
        psha = _prompt_sha(prompt)
        steps_prov = []

        try:
            for idx, step in enumerate(valid_steps):
                step_num = idx + 1
                name = step.get("name") or f"Шаг {step_num}"
                prov = (step.get("provider") or "ollama").lower()
                if prov == "all":
                    prov = "ollama"
                mdl = (step.get("model") or "").strip()
                if not mdl:
                    mdl = await self._resolve_default_model(prov)
                last_prov = prov
                last_mdl = mdl

                sys_msg = (step.get("systemPrompt") or step.get("system_prompt") or "").strip() or (
                    "You are a helpful AI assistant and expert engineer. Answer clearly and concisely in the user's language."
                )
                step_instr = (step.get("instruction") or "").strip()

                if previous_output:
                    compact_prev = previous_output[-8000:] if len(previous_output) > 8000 else previous_output
                    prev_block = compact_prev
                else:
                    prev_block = "(предыдущий этап вернул пустой ответ)"

                _v_issues = self.verify_code_draft(previous_output) if previous_output else []
                _v_note = ("\n\nЗАМЕЧАНИЯ ПРОВЕРКИ ПРЕДЫДУЩЕГО ШАГА: " + "; ".join(_v_issues)) if _v_issues else ""
                if idx == 0:
                    step_user_prompt = f"{prompt}\n\nИнструкция этапа: {step_instr}" if step_instr else prompt
                else:
                    self.log(f"[PIPELINE] Step {step_num} receives prev_output len={len(previous_output)}", "INFO")
                    extra = f"\n\nИнструкция текущего этапа ({name}): {step_instr}" if step_instr else ""
                    is_last_step = (step_num == total_steps)
                    final_rule = (
                        "\n\nВАЖНО: Это финальный шаг цепочки. Не пересказывай предыдущие шаги и не оставляй черновиков. "
                        "Выдай один готовый, полностью рабочий итоговый вариант, где все найденные проблемы реально исправлены."
                        if is_last_step else
                        "\n\nВАЖНО: Не пересказывай весь текст впустую — укажи конкретные ошибки/улучшения или дай точный доработанный результат."
                    )
                    step_user_prompt = (
                        f"ИСХОДНАЯ ЗАДАЧА ПОЛЬЗОВАТЕЛЯ:\n{prompt}\n\n"
                        f"--- РЕЗУЛЬТАТ ШАГА {idx} ---\n{prev_block}\n--- КОНЕЦ РЕЗУЛЬТАТА ШАГА {idx} ---{extra}{_v_note}{final_rule}"
                    )

                messages = [
                    {"role": "system", "content": sys_msg},
                    {"role": "user", "content": step_user_prompt}
                ]

                step_t0 = time.perf_counter()
                step_chunks: List[str] = []
                yield {
                    "type": "step_start",
                    "step": step_num,
                    "total": total_steps,
                    "name": name,
                    "provider": prov,
                    "model": mdl
                }

                m_cfg = self.get_model_settings(mdl)
                if prov == "ollama":
                    queue: asyncio.Queue = asyncio.Queue()
                    loop = asyncio.get_running_loop()
                    stop_flag = {"stop": False}
                    ollama_client = getattr(self, "_ollama", None) or ollama

                    def worker(m_name=mdl, msgs=messages, q=queue, sf=stop_flag, cli=ollama_client, cfg=m_cfg):
                        try:
                            stream = cli.chat(model=m_name, messages=msgs, stream=True, options={"num_predict": cfg["num_predict"], "num_ctx": cfg["num_ctx"], "temperature": cfg["temperature"]})
                            for part in stream:
                                if sf["stop"]:
                                    break
                                if isinstance(part, dict):
                                    msg = part.get("message") or {}
                                    chunk = msg.get("content", "") if isinstance(msg, dict) else getattr(msg, "content", "")
                                else:
                                    msg = getattr(part, "message", None)
                                    chunk = getattr(msg, "content", "") if msg is not None else ""
                                if chunk:
                                    loop.call_soon_threadsafe(q.put_nowait, ("chunk", chunk))
                            loop.call_soon_threadsafe(q.put_nowait, ("done", None))
                        except Exception as err:
                            loop.call_soon_threadsafe(q.put_nowait, ("error", str(err)))

                    fut = loop.run_in_executor(None, worker)
                    try:
                        while True:
                            kind, val = await queue.get()
                            if kind == "chunk":
                                if first_token_time is None:
                                    first_token_time = time.perf_counter() - start_time
                                total_chars += len(val)
                                step_chunks.append(val)
                                yield {"type": "step_chunk", "step": step_num, "content": val}
                            elif kind == "error":
                                raise Exception(val)
                            elif kind == "done":
                                break
                    finally:
                        stop_flag["stop"] = True
                        if not fut.done():
                            fut.cancel()

                elif prov in ("groq", "openrouter", "together", "bionic", "lmstudio", "strata") and self._clients.get(prov):
                    client = self._clients[prov]
                    stream = await client.chat.completions.create(
                        model=mdl,
                        messages=messages,
                        temperature=0.3,
                        stream=True
                    )
                    async for part in stream:
                        delta = part.choices[0].delta.content if part.choices else None
                        if delta:
                            if first_token_time is None:
                                first_token_time = time.perf_counter() - start_time
                            total_chars += len(delta)
                            step_chunks.append(delta)
                            yield {"type": "step_chunk", "step": step_num, "content": delta}
                else:
                    res_text = await self._query_model({"provider": prov, "model": mdl, "name": name}, messages, timeout=120.0)
                    if first_token_time is None:
                        first_token_time = time.perf_counter() - start_time
                    total_chars += len(res_text or "")
                    step_chunks.append(res_text or "")
                    yield {"type": "step_chunk", "step": step_num, "content": res_text or ""}

                raw_step_out = "".join(step_chunks).strip()
                clean_step_out = raw_step_out.replace("```html", "").replace("```javascript", "").replace("```js", "").replace("```", "").strip()
                check_issues = self.verify_code_draft(clean_step_out)
                if check_issues:
                    self.log(f"[PIPELINE CHECK WARN] Step {step_num}: {', '.join(check_issues)}", "WARN")
                    step_instr = (step_instr + "\n" if step_instr else "") + "ОБЯЗАТЕЛЬНО ИСПРАВЬ ЗАМЕЧАНИЯ ПРОВЕРКИ: " + "; ".join(check_issues) + ". Не используй внешние ссылки (http/https/cdn) и не оставляй заглушек."
                previous_output = clean_step_out
                step_elapsed = round(time.perf_counter() - step_t0, 2)
                if previous_output:
                    self.log(f"[PIPELINE STEP {step_num}/{total_steps} OK] {name} ({len(previous_output)} chars) in {step_elapsed}s", "SUCCESS")
                else:
                    self.log(f"[PIPELINE STEP {step_num}/{total_steps} EMPTY] {name} returned 0 chars in {step_elapsed}s", "WARN")
                steps_prov.append({"step": step_num, "name": name, "provider": prov, "model": mdl,
                                   "elapsed_sec": step_elapsed, "chars": len(previous_output)})
                yield {"type": "step_done", "step": step_num, "total": total_steps, "name": name,
                       "provider": prov, "model": mdl, "elapsed_sec": step_elapsed}

            total_elapsed = max(time.perf_counter() - start_time, 0.001)
            est_tokens = max(1, total_chars // 4)
            tps = round(est_tokens / total_elapsed, 1)
            provenance = {
                "mode": "pipeline",
                "prompt_sha256": psha,
                "steps": steps_prov,
                "chain": "sequential: step N+1 consumes output of step N (prompt_sha256 tracks input)",
            }
            self._record_run("pipeline", f"pipeline({total_steps})->{last_prov}", last_mdl, total_elapsed,
                             first_token_time, est_tokens, tps, provenance=provenance)
            yield {
                "type": "meta",
                "provider": f"pipeline({total_steps})→{last_prov}",
                "model": last_mdl,
                "elapsed_sec": round(total_elapsed, 2),
                "ttft_sec": round(first_token_time or total_elapsed, 2),
                "tokens": est_tokens,
                "tps": tps,
                "provenance": provenance
            }
            yield {"type": "done"}
        except asyncio.CancelledError:
            self.log("[PIPELINE] Cancelled", "WARN")
            raise
        except Exception as e:
            self.log(f"[PIPELINE ERR] {str(e)[:120]}", "ERROR")
            yield {"type": "error", "error": str(e)}

    # --- AI-04 (R-021): bootstrap-контекст агента (ROADMAP+HANDOFF, read-only) ---

    def bootstrap_context(self, docs=None, max_chars: int = None) -> Dict:
        """
        ROADMAP+HANDOFF как bootstrap-контекст агента. Только чтение (allowlist, safe_path),
        лениво — НЕ подмешивается в дефолтный system prompt (local-first: не раздуваем контекст)."""
        names = [str(d).strip().upper() for d in (docs or []) if str(d).strip()] or list(BOOTSTRAP_DOCS)
        total = max(500, min(int(max_chars or BOOTSTRAP_MAX_CHARS), 40000))  # BOOTSTRAP_MAX_CHARS определена ниже по модулю
        per = max(500, total // max(1, len(names)))
        blocks = []
        docs_out = []
        for n in names:
            r = read_bootstrap_doc(n, max_chars=per)
            docs_out.append({k: r[k] for k in ('doc', 'path', 'chars', 'truncated', 'error') if k in r})
            if 'content' in r:
                blocks.append('--- BOOTSTRAP DOC: %s (%s) [read-only] ---\n%s' % (n, r.get('path', ''), r['content']))
        context = '\n\n'.join(blocks)
        return {'read_only': True, 'docs': docs_out, 'chars': len(context), 'context': context}


# --- AI-04 (R-021): bootstrap-документы агента (allowlist, read-only) ---

BOOTSTRAP_DOCS = {
    'ROADMAP': 'docs/ROADMAP_CONSOLIDATED.md',  # P7: живой план вместо deprecated ROADMAP.md
    'HANDOFF': 'docs/HANDOFF.md',
}
BOOTSTRAP_VIRTUAL = {'JOURNAL': 'data/roadmap/journal.jsonl'}  # P7: рендер из журнала, не сырой файл

BOOTSTRAP_MAX_CHARS = 12000


def read_bootstrap_doc(name, max_chars: int = 4000) -> Dict:
    """Read-only чтение bootstrap-документа из allowlist BOOTSTRAP_DOCS (safe_path, внутри BASE)."""
    from patch_engine import safe_path, read_text
    key = str(name or '').strip().upper()
    if key in BOOTSTRAP_VIRTUAL:  # P7: summary журнала (journal.jsonl или §13), не сырой файл
        from core import roadmap_journal as rj
        rel = BOOTSTRAP_VIRTUAL[key]
        try:
            # limit с запасом: в §13 RELEASE-строки лежат в хвосте, иначе в первые max_chars не попадут LANE-строки
            txt = rj.recent_records_markdown(None, limit=200)
        except Exception as exc:
            return {'doc': key, 'path': rel, 'error': 'journal_unavailable: %s' % str(exc)[:120]}
        marker = '\n... [обрезано по max_chars]'
        truncated = len(txt) > max_chars
        if truncated:
            txt = txt[:max(0, max_chars - len(marker))] + marker
        return {'doc': key, 'path': rel, 'chars': len(txt), 'truncated': truncated, 'content': txt}
    rel = BOOTSTRAP_DOCS.get(key)
    if rel is None:
        return {'doc': key, 'error': 'unknown bootstrap doc (allowlist: %s)' % ', '.join(sorted(BOOTSTRAP_DOCS) + sorted(BOOTSTRAP_VIRTUAL))}
    fp = safe_path(rel)
    if not fp or not os.path.isfile(fp):
        return {'doc': key, 'error': 'not found: %s' % rel}
    txt = read_text(fp)
    marker = '\n... [обрезано по max_chars]'
    truncated = len(txt) > max_chars
    if truncated:
        txt = txt[:max(0, max_chars - len(marker))] + marker
    return {'doc': key, 'path': rel, 'chars': len(txt), 'truncated': truncated, 'content': txt}
