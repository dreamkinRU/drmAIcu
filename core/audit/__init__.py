# -*- coding: utf-8 -*-
"""core.audit — lane10 AUDIT (§8.1 Фаза 0, issue #125): R-066/R-067/R-068.

Read-only валидаторы инвариантов аудита: инвентарь провайдеров (R-066),
Capability Gateway + plugin-контракты (R-067), MCP-мост (R-068). Модуль
stdlib-only на import; тяжёлые модули (agent_engine и т.п.) импортируются
лениво внутри функций. Никаких сетевых вызовов и мутаций — только чтение
кода/каталогов/доков. Отчёты: docs/AUDIT_PROVIDERS.md, docs/AUDIT_GATEWAY.md,
docs/AUDIT_MCP.md.
"""
import json
import os
import re

AUDIT_LANE = 'lane10'
AUDIT_ISSUE = 125
AUDIT_BASE_COMMIT = '9793878'
AUDIT_R_IDS = ('R-066', 'R-067', 'R-068')

AUDIT_REPORTS = {
    'R-066': 'docs/AUDIT_PROVIDERS.md',
    'R-067': 'docs/AUDIT_GATEWAY.md',
    'R-068': 'docs/AUDIT_MCP.md',
}

CAPABILITY_ID_RE = re.compile(r'^[a-z][a-z0-9_]*\.[a-z0-9_.]+$')

LEVELS = ('read', 'write', 'critical')
POLICY_BY_LEVEL = {'read': 'auto', 'write': 'confirm', 'critical': 'critical'}

LOCAL_PROVIDERS = frozenset({'ollama', 'bionic', 'lmstudio', 'strata', 'llamacpp'})  # lane32 R-073
CLOUD_PROVIDERS = frozenset({'groq', 'openrouter', 'together', 'huggingface', 'gemini'})

CONFIRMATION_TTL_SECONDS = 900

PROVIDER_KINDS = ('local', 'cloud')
PROVIDER_STREAMING = ('native', 'sse', 'none')
PROVIDER_AUTH = ('none', 'optional', 'required')

_SECRET_PATTERNS = (
    re.compile(r'(?i)bearer\s+[A-Za-z0-9._~+/=-]{10,}'),
    re.compile(r'\bsk-[A-Za-z0-9_-]{16,}'),
    re.compile(r'(?i)["\'](?:api[_-]?key|token|secret|password|passwd)["\']\s*:\s*["\'][^"\'}\s]{8,}["\']'),
    re.compile(r'(?i)(?:api[_-]?key|secret|password|passwd)\s*[:=]\s*["\']?[A-Za-z0-9_.-]{16,}'),
)


def _base():
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# ---------------------------------------------------------- R-066 providers

def provider_protocol_meta():
    """agent_engine.PROVIDER_PROTOCOL_META (ленивый import, read-only)."""
    import agent_engine
    return dict(agent_engine.PROVIDER_PROTOCOL_META)


def validate_provider_meta(pid, meta):
    """Инварианты записи PROVIDER_PROTOCOL_META -> список ошибок (пусто = ок)."""
    errors = []
    pid = str(pid or '')
    meta = meta if isinstance(meta, dict) else {}
    kind = str(meta.get('kind') or '')
    if kind not in PROVIDER_KINDS:
        errors.append('%s: kind must be local|cloud' % pid)
    elif kind == 'local' and pid not in LOCAL_PROVIDERS:
        errors.append('%s: local kind but not in LOCAL_PROVIDERS' % pid)
    elif kind == 'cloud' and pid not in CLOUD_PROVIDERS:
        errors.append('%s: cloud kind but not in CLOUD_PROVIDERS' % pid)
    if not str(meta.get('protocol') or '').strip():
        errors.append('%s: protocol empty' % pid)
    if str(meta.get('streaming') or '') not in PROVIDER_STREAMING:
        errors.append('%s: streaming must be native|sse|none' % pid)
    if str(meta.get('auth') or '') not in PROVIDER_AUTH:
        errors.append('%s: auth must be none|optional|required' % pid)
    try:
        timeout = float(meta.get('timeout_sec') or 0)
        if timeout <= 0:
            raise ValueError
    except (TypeError, ValueError):
        errors.append('%s: timeout_sec must be > 0' % pid)
    health = str(meta.get('health_path') or '')
    if not health.startswith('/'):
        errors.append('%s: health_path must start with /' % pid)
    if kind == 'local':
        if not str(meta.get('url_key') or '').strip() or not str(meta.get('default_url') or '').strip():
            errors.append('%s: local provider needs url_key + default_url' % pid)
    else:
        if not str(meta.get('key') or '').strip():
            errors.append('%s: cloud provider needs key (config key name)' % pid)
        base = str(meta.get('base_url') or '')
        if base and not base.startswith('https://'):
            errors.append('%s: cloud base_url must be https' % pid)
    return errors


def provider_inventory():
    """Фактическая матрица провайдеров из кода: [{id, kind, ..., errors}]."""
    out = []
    for pid, meta in sorted(provider_protocol_meta().items()):
        row = {'id': pid}
        row.update(meta)
        row['errors'] = validate_provider_meta(pid, meta)
        out.append(row)
    return out


def router_provider_sets():
    """core.router.matrix LOCAL/CLOUD_PROVIDERS (источник правды для router)."""
    from core.router import matrix
    return {'local': set(matrix.LOCAL_PROVIDERS), 'cloud': set(matrix.CLOUD_PROVIDERS)}


def catalog_providers(base=None):
    """data/router/providers.json (tracked seed-каталог failover-цепочки)."""
    path = os.path.join(base or _base(), 'data', 'router', 'providers.json')
    with open(path, 'r', encoding='utf-8') as f:
        raw = json.load(f)
    providers = raw.get('providers')
    return providers if isinstance(providers, dict) else {}


def quota_limits():
    """core.router.quota.PROVIDER_LIMITS (free-tier лимиты cloud)."""
    from core.router.quota import PROVIDER_LIMITS
    return {str(k): dict(v) for k, v in PROVIDER_LIMITS.items()}


def classify_trigger(status_code=None, kind=None):
    """core.router.triggers.classify_error: 429 -> 'quota_429', остальное -> None."""
    from core.router.triggers import classify_error
    return classify_error(status_code=status_code, kind=kind)


def switch_triggers():
    from core.router.triggers import SWITCH_TRIGGERS
    return set(SWITCH_TRIGGERS)


def failover_defaults():
    from core.router.failover import DEFAULT_CONFIG
    return dict(DEFAULT_CONFIG)


# ---------------------------------------------------------- R-067 gateway

def permission_level(permission):
    """core.plugins.permissions.permission_level -> read|write|critical."""
    from core.plugins.permissions import permission_level as _pl
    return _pl(permission)


def gateway_policy(level):
    """Политика подтверждения по уровню (зеркало GATEWAY_POLICY_BY_LEVEL)."""
    if level not in POLICY_BY_LEVEL:
        raise ValueError('unknown permission level: %r' % (level,))
    return POLICY_BY_LEVEL[level]


def minimum_policy(plugin_id, permission):
    """core.plugins.api._minimum_policy (с allowlist AUTO_CONFIRMED_CAPABILITIES)."""
    from core.plugins.api import _minimum_policy as _mp
    return _mp(plugin_id, permission, permission_level(permission))


def auto_confirmed_capabilities():
    from core.plugins.api import AUTO_CONFIRMED_CAPABILITIES
    return set(AUTO_CONFIRMED_CAPABILITIES)


def validate_capability_row(row):
    """Инвариант строки capability (gateway.list_capabilities / MCP tools) -> errors."""
    errors = []
    row = row if isinstance(row, dict) else {}
    cid = str(row.get('id') or row.get('capability') or '')
    if not CAPABILITY_ID_RE.match(cid):
        errors.append('invalid capability id: %r' % cid)
    level = str(row.get('level') or '')
    if level not in LEVELS:
        errors.append('unknown level: %r' % level)
    else:
        policy = str(row.get('policy') or '')
        if policy != POLICY_BY_LEVEL[level]:
            errors.append('policy %r != expected %r for level %r' % (policy, POLICY_BY_LEVEL[level], level))
    return errors


def validate_confirmation_item(item, ttl=CONFIRMATION_TTL_SECONDS):
    """Инвариант pending-подтверждения ConfirmationManager -> errors."""
    errors = []
    item = item if isinstance(item, dict) else {}
    for key in ('id', 'plugin', 'capability', 'params_hash', 'permission', 'policy', 'created', 'expires_in'):
        if key not in item:
            errors.append('missing field: %s' % key)
    if not re.fullmatch(r'[0-9a-f]{64}', str(item.get('params_hash') or '')):
        errors.append('params_hash must be sha256 hex (64 chars)')
    if item.get('expires_in') != ttl:
        errors.append('expires_in must be %s (TTL 15 мин)' % ttl)
    if str(item.get('policy') or '') not in ('confirm', 'critical'):
        errors.append('policy must be confirm|critical (auto не требует token)')
    return errors


def builtin_capability_ids():
    """ID встроенных capabilities engine-gateway (agent_engine)."""
    import agent_engine
    gw = agent_engine.CapabilityGateway(engine=None)
    return sorted(gw._caps.keys())


# ---------------------------------------------------------- R-068 MCP

def mcp_tool_capability(server, tool, overrides=None):
    """MCP tool -> capability row: {capability, permission, cls, level, policy}."""
    from core.mcp import auth
    permission, cls = auth.tool_permission(server, tool, overrides)
    level = permission_level(permission)
    cap_id = 'mcp.%s.%s' % (auth.sanitize_id(server), auth.sanitize_id(tool))
    return {
        'id': cap_id,
        'server': str(server),
        'tool': str(tool),
        'capability': cap_id,
        'permission': permission,
        'cls': cls,
        'level': level,
        'policy': POLICY_BY_LEVEL[level],
    }


def validate_mcp_server_cfg(cfg):
    """core.mcp.client.validate_server_cfg -> список ошибок (пусто = ок)."""
    from core.mcp.client import validate_server_cfg as _v
    _cfg, errors = _v(cfg)
    return list(errors)


def validate_mcp_url(url):
    """core.mcp.transports.validate_mcp_url: loopback-only для sse/streamable -> (ok, reason)."""
    from core.mcp.transports import validate_mcp_url as _v
    return _v(url)


# ---------------------------------------------------------- отчёты / секреты

def scan_for_secrets(text):
    """Паттерны секретов, найденные в тексте (для проверки отчётов/логов)."""
    return [p.pattern for p in _SECRET_PATTERNS if p.search(text or '')]


def report_path(rid, base=None):
    if rid not in AUDIT_REPORTS:
        raise KeyError('unknown audit R-ID: %r' % (rid,))
    return os.path.join(base or _base(), AUDIT_REPORTS[rid])


def read_report(rid, base=None):
    with open(report_path(rid, base), 'r', encoding='utf-8') as f:
        return f.read()


def check_report(rid, base=None, min_lines=40):
    """Отчёт существует, содержит R-ID, без секретов, не пустой -> errors."""
    errors = []
    path = report_path(rid, base)
    if not os.path.isfile(path):
        return ['report missing: %s' % AUDIT_REPORTS[rid]]
    text = read_report(rid, base)
    if rid not in text:
        errors.append('report does not mention %s' % rid)
    if len(text.splitlines()) < min_lines:
        errors.append('report suspiciously short (< %d lines)' % min_lines)
    for pattern in scan_for_secrets(text):
        errors.append('possible secret pattern in report: %s' % pattern)
    return errors


def audit_reports(base=None):
    """Проверка всех трёх отчётов lane10 -> {R-ID: [errors]}."""
    return {rid: check_report(rid, base) for rid in AUDIT_R_IDS}


# ---------------------------------------------------------- lane46 R-147 (issue #194)

def permission_policy_report():
    """R-147: снимок политики READ/WRITE/CRITICAL + deny-by-default для unknown permissions (read-only)."""
    from core.plugins import permissions as P
    return {
        'levels': list(LEVELS),
        'policy_by_level': dict(POLICY_BY_LEVEL),
        'unknown_permission_default_level': P.UNKNOWN_PERMISSION_DEFAULT_LEVEL,
        'critical_permissions': sorted(P.CRITICAL_PERMISSIONS),
        'classify_unknown_example': P.classify_permission('brand.new.action'),
        'classify_known_example': P.classify_permission('repos.read'),
    }
