# -*- coding: utf-8 -*-
"""core.mcp.auth — MCP-04 (R-045): auth & permission bridging между MCP и Capability Gateway.

Единый формат identity (без секретов), sync permissions (классификация MCP tool → permission Gateway,
по умолчанию CRITICAL для всех MCP tools — ADR-10), изоляция секретов (env дочернего процесса — только
allowlist + явный резолв из OS env, значения никогда не логируются, redaction через SEC-02).

Threat-model (фиксируется здесь и в docs/MCP_INTEGRATION.md):
- auth bridging: единый principal drmAIcu-local; внешний MCP-клиент (IDE) аутентифицируется по факту loopback/stdio,
  секреты не покидают процесс (redaction в логах/obs).
- sync permissions: tool→capability→permission регистрируется в Gateway с классом read/write/critical;
  WRITE/CRITICAL исполняются только через confirmation (single-use token, TTL 15 мин) — как и все capabilities.
- malicious MCP-server: stdio — по умолчанию; SSE/streamable — только loopback (validate_mcp_url);
  default CRITICAL для нераспознанных tools; OS-sandbox вынесен в SANDBOX-01/02 (R-060/R-061, Phase D).
"""
import os
import re

from core.plugins.permissions import permission_level
from .transports import BASE_ENV_ALLOWLIST, ENV_KEY_RE, base_child_env

MCP_IDENTITY_PRINCIPAL = 'drmAIcu-local'

PERMISSION_CLASSES = ('read', 'write', 'critical')

BRIDGE_ACTION = {'read': 'read', 'write': 'write', 'critical': 'delete'}

READ_VERBS = ('read', 'get', 'list', 'search', 'query', 'show', 'stat', 'inspect', 'describe', 'lookup', 'view', 'peek', 'diff', 'fetch', 'load')
CRITICAL_VERBS = ('delete', 'drop', 'remove', 'purge', 'merge', 'reset', 'destroy', 'wipe', 'rm', 'uninstall', 'revert')
WRITE_VERBS = ('write', 'create', 'update', 'edit', 'set', 'apply', 'run', 'exec', 'execute', 'push', 'commit', 'move', 'rename', 'mkdir', 'touch', 'install', 'patch', 'save', 'send', 'call')

THREAT_MODEL = {
    'auth_bridging': {
        'risk': 'MCP-клиент (IDE) или MCP-server притворяется доверенным principal',
        'mitigation': 'единый identity drmAIcu-local; server-export только stdio + loopback HTTP; mutating REST — origin-guard SEC-01; секреты не в identity и не в логах (SEC-02 redaction)',
    },
    'permission_sync': {
        'risk': 'MCP tool с mutating-эффектом исполняется как READ (drift permissions)',
        'mitigation': 'классификация при регистрации в Gateway (read/write/critical), default CRITICAL; WRITE/CRITICAL — только через confirmation single-use token TTL 15 мин; PUT /api/mcp/permissions синхронизирует override и перeregister',
    },
    'malicious_mcp_server': {
        'risk': 'внешний MCP-server возвращает malformed/вредоносные ответы или запрашивает секреты через env',
        'mitigation': 'malformed-ответы → McpTransportError без падения ядра; env дочернего процесса — allowlist + явный резолв, значения маскируются; удалённые серверы — loopback-only (SSRF validate_url); OS-sandbox — SANDBOX-01/02 (R-060/R-061, Phase D)',
    },
}


def identity():
    """Единый формат identity MCP↔Gateway (без секретов)."""
    return {
        'principal': MCP_IDENTITY_PRINCIPAL,
        'transport_binding': 'stdio|loopback-http',
        'scopes': ['mcp.read', 'mcp.write', 'mcp.critical'],
        'confirmation': 'write/critical — single-use token TTL 15 мин через Capability Gateway',
    }


def classify_tool(name, overrides=None):
    """Класс MCP tool → 'read'|'write'|'critical'. Override из конфига wins; default — critical (ADR-10)."""
    nm = str(name or '').lower()
    if overrides and nm in {str(k).lower(): v for k, v in overrides.items()}:
        cls = str(overrides[[k for k in overrides if str(k).lower() == nm][0]]).lower()
        if cls in PERMISSION_CLASSES:
            return cls
    base = re.split(r'[^a-z0-9]+', nm)
    verbs = [p for p in base if p]
    if any(any(v in p for v in CRITICAL_VERBS) for p in verbs):
        return 'critical'
    if any(any(v in p for v in WRITE_VERBS) for p in verbs):
        return 'write'
    if any(any(v in p for v in READ_VERBS) for p in verbs):
        return 'read'
    return 'critical'


def tool_permission(server_id, tool_name, overrides=None):
    """Gateway permission для MCP tool → (permission 'mcp.<server>.<action>', cls); action валидируется permission_level."""
    cls = classify_tool(tool_name, overrides)
    return 'mcp.%s.%s' % (sanitize_id(server_id), BRIDGE_ACTION[cls]), cls


def sanitize_id(value):
    """→ [a-z0-9_]+ (для capability id: CAPABILITY_ID_RE)."""
    return re.sub(r'[^a-z0-9_]+', '_', str(value or '').lower()).strip('_') or 'x'


def bridge_rows(tools):
    """sync permissions: строки tool→capability→permission→level→policy (level из permission_level Gateway)."""
    rows = []
    for t in tools:
        permission, cls = tool_permission(t['server'], t['tool'], t.get('overrides'))
        try:
            level = permission_level(permission)
        except ValueError:
            level = 'critical'
        rows.append({
            'server': t['server'], 'tool': t['tool'], 'capability': t['capability'],
            'cls': cls, 'permission': permission, 'level': level,
            'policy': {'read': 'auto', 'write': 'confirm', 'critical': 'critical'}[level],
            'synced': True,
        })
    return rows


def sanitize_env(env_cfg, os_env=None, resolver=None):
    """
    Резолв env дочернего MCP-процесса: {'secret': 'NAME'} / '${NAME}' → resolver(name) (secrets store, core/plugins/secrets.py), затем OS env; значения не возвращаются в логи.

    resolver — опциональный callable(name) → value|None (Lane13 MCP2: секреты из SecretManager имеют приоритет над OS env).
    Возвращает (env_dict, resolved_names). Некорректные ключи пропускаются."""
    src = os_env if os_env is not None else os.environ
    out = base_child_env(src)
    resolved = []
    if not isinstance(env_cfg, dict):
        return out, resolved
    for key, val in env_cfg.items():
        if not ENV_KEY_RE.match(str(key)):
            continue
        if isinstance(val, dict) and 'secret' in val:
            name = str(val['secret'])
            if ENV_KEY_RE.match(name):
                v = resolver(name) if callable(resolver) else None
                if v is None:
                    v = src.get(name)
                if v:
                    out[str(key)] = v
                    resolved.append(str(key))
            continue
        if isinstance(val, str):
            m = re.fullmatch(r'\$\{([A-Za-z_][A-Za-z0-9_]*)\}', val.strip())
            if m:
                name = m.group(1)
                v = resolver(name) if callable(resolver) else None
                if v is None:
                    v = src.get(name)
                if v:
                    out[str(key)] = v
                    resolved.append(str(key))
                continue
            out[str(key)] = val
    return out, resolved

def redacted_server_cfg(cfg):
    """Копия конфига сервера для API/логов: env-значения маскируются, URL без userinfo."""
    import copy
    from urllib.parse import urlparse, urlunparse
    safe = copy.deepcopy(cfg) if isinstance(cfg, dict) else {}
    env = safe.get('env')
    if isinstance(env, dict):
        safe['env'] = {k: '***' for k in env}
    headers = safe.get('headers')
    if isinstance(headers, dict):
        safe['headers'] = {k: '***' for k in headers}
    url = safe.get('url')
    if isinstance(url, str):
        try:
            p = urlparse(url)
            safe['url'] = urlunparse((p.scheme, p.netloc.split('@')[-1], p.path, '', '', ''))
        except ValueError:
            safe['url'] = '***'
    safe.pop('_resolved_env', None)
    safe.pop('_resolved_headers', None)
    return safe


def allowed_env_keys():
    return sorted(BASE_ENV_ALLOWLIST)


# Lane15 MCP-SERVER (§8.3: R-079, issue #135): server-export drmAIcu наружу — ТОЛЬКО READ на первом этапе.
EXPORT_STAGE_READ_ONLY = True


def export_read_only(permission):
    """R-079: экспортируется ли capability наружу как MCP tool — только класс read (fail closed: write/critical/unknown → False)."""
    try:
        return permission_level(permission) == 'read'
    except ValueError:
        return False
