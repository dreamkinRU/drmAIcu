# -*- coding: utf-8 -*-
"""core.mcp.external — Lane13 MCP2 (§8.3: R-077/R-078, issue #128): внешние MCP-серверы (stdio + HTTP/SSE).

- Конфиг `data/mcp/servers.json` — STORAGE_CONTRACT §8.1 envelope `{owner: "mcp", schema_version: 1, data: {servers: [...]}}`; legacy top-level `{"schema_version": 1, "servers": [...]}` читается как legacy (миграция в envelope при записи); atomic write (`guards.atomic_write_json`), fail closed на unknown schema_version (`guards.storage_write_guard`, no downgrade), symlink/reparse — отказ.
- Секреты — ТОЛЬКО через `core/plugins/secrets.py` (SecretManager, `data/plugins/secrets/mcp.<sid>.secrets.json`, права 0600): env/headers `{"secret": "NAME"}` / `${NAME}` резолвятся из secrets store, затем из OS env; значения никогда не попадают в API/логи (redaction SEC-02: `SecretManager.redact` + `api.shared.redact_text`).
- SSRF-guard: URL sse/streamable — только через `guards.validate_url` + loopback (`transports.validate_mcp_url`); allowlist host при наличии `cfg.allowed_hosts`.
- `ExternalServerOps` — CRUD servers.json + launch/stop/restart/health_all + secrets (в API только keys; set — write-only) поверх `McpClientManager`.
"""
import json
import os
import re

from guards import atomic_write_json, is_link_or_reparse, storage_envelope, storage_write_guard
from .transports import ENV_KEY_RE, base_child_env

SERVERS_OWNER = 'mcp'
SERVERS_SCHEMA_VERSION = 1
SECRET_NAMESPACE_PREFIX = 'mcp.'
HEADER_NAME_RE = re.compile(r'^[A-Za-z0-9-]+$')
RUNTIME_KEYS = ('state', 'last_error', '_resolved_env', '_resolved_headers')


def default_secrets_dir(data_dir=None):
    """data/plugins/secrets (рядом с data/mcp): BASE/data/mcp → BASE/data/plugins/secrets."""
    if data_dir:
        return os.path.join(os.path.dirname(os.path.abspath(data_dir)), 'plugins', 'secrets')
    try:
        import patch_engine
        base = patch_engine.BASE
    except Exception:
        base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, 'data', 'plugins', 'secrets')


def read_servers_file(path):
    """
    Fail-closed чтение servers.json (STORAGE_CONTRACT §2/§5/§8.1).

    → {'state': OK|MISSING|CORRUPT|UNKNOWN_SCHEMA, 'servers': [...], 'error': str, 'legacy': bool}.
    Envelope {owner, schema_version, data:{servers}} или legacy {schema_version, servers}; unknown schema_version → UNKNOWN_SCHEMA (no downgrade)."""
    path = str(path)
    if not os.path.exists(path) or is_link_or_reparse(path):
        return {'state': 'MISSING', 'servers': [], 'error': '', 'legacy': False}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            raw = json.load(f)
    except Exception as e:
        return {'state': 'CORRUPT', 'servers': [], 'error': str(e)[:200], 'legacy': False}
    if not isinstance(raw, dict):
        return {'state': 'CORRUPT', 'servers': [], 'error': 'not a JSON object', 'legacy': False}
    version = raw.get('schema_version')
    if version is not None and version != SERVERS_SCHEMA_VERSION:
        return {'state': 'UNKNOWN_SCHEMA', 'servers': [], 'legacy': False,
                'error': 'unknown schema_version %r (expected %r) — fail closed, no downgrade' % (version, SERVERS_SCHEMA_VERSION)}
    data = raw.get('data')
    if isinstance(data, dict) and 'servers' in data:
        servers = data.get('servers')
        legacy = False
    elif 'servers' in raw:
        servers = raw.get('servers')
        legacy = True
    else:
        return {'state': 'CORRUPT', 'servers': [], 'error': 'missing servers key', 'legacy': bool(version is None)}
    if not isinstance(servers, list):
        return {'state': 'CORRUPT', 'servers': [], 'error': 'servers is not a list', 'legacy': legacy}
    return {'state': 'OK', 'servers': servers, 'error': '', 'legacy': legacy}


def strip_runtime_keys(servers):
    """Убрать runtime-поля (state/last_error/_resolved_*) перед записью в servers.json."""
    return [{k: v for k, v in c.items() if k not in RUNTIME_KEYS} if isinstance(c, dict) else c for c in servers]


def write_servers_file(servers, path):
    """
    Atomic write envelope {owner: "mcp", schema_version: 1, data: {servers: [...]}} (STORAGE_CONTRACT §8.1).

    Fail closed: существующий файл с unknown schema_version → ValueError (storage_write_guard, no downgrade); symlink/reparse → отказ (atomic_write_json)."""
    path = str(path)
    err = storage_write_guard(path, SERVERS_SCHEMA_VERSION)
    if err:
        raise ValueError(err)
    atomic_write_json(path, storage_envelope(SERVERS_OWNER, {'servers': strip_runtime_keys(servers)}, SERVERS_SCHEMA_VERSION))


class McpSecrets:
    """Обёртка над core/plugins/secrets.SecretManager для MCP: plugin_id `mcp.<sid>` (data/plugins/secrets/mcp.<sid>.secrets.json, 0600)."""

    def __init__(self, dir_path=None):
        from core.plugins.secrets import SecretManager
        self._sm = SecretManager(dir_path or default_secrets_dir())

    @staticmethod
    def namespace(sid):
        return SECRET_NAMESPACE_PREFIX + str(sid)

    def get(self, sid, key):
        try:
            return self._sm.get_secret(self.namespace(sid), key)
        except Exception:
            return None

    def set(self, sid, key, value):
        self._sm.set_secret(self.namespace(sid), key, value)

    def keys(self, sid):
        try:
            return self._sm.keys(self.namespace(sid))
        except Exception:
            return []

    def remove(self, sid, key):
        self._sm.remove_secret(self.namespace(sid), key)

    def redact(self, sid, text):
        """SEC-02: значения секретов этого сервера → ***REDACTED***, затем общий redact_text."""
        if not isinstance(text, str) or not text:
            return text
        try:
            text = self._sm.redact(self.namespace(sid), text)
        except Exception:
            pass
        try:
            from api.shared import redact_text
            text = redact_text(text)
        except Exception:
            pass
        return text


def resolve_ref(value, sid, secrets=None, os_env=None):
    """
    Резолв secret-ref: {'secret': 'NAME'} | '${NAME}' → (value, source 'secrets'|'os_env'); literal str → (value, 'literal'); unresolved → (None, None).

    Порядок: secrets store (core/plugins/secrets.py) → OS env. Значения обратно не выдаются (только в child env/headers)."""
    src = os_env if os_env is not None else os.environ
    if isinstance(value, dict) and 'secret' in value:
        name = str(value['secret'])
        if not ENV_KEY_RE.match(name):
            return None, None
        if secrets is not None:
            v = secrets.get(sid, name)
            if v:
                return v, 'secrets'
        if src.get(name):
            return src[name], 'os_env'
        return None, None
    if isinstance(value, str):
        m = re.fullmatch(r'\$\{([A-Za-z_][A-Za-z0-9_]*)\}', value.strip())
        if m:
            name = m.group(1)
            if secrets is not None:
                v = secrets.get(sid, name)
                if v:
                    return v, 'secrets'
            if src.get(name):
                return src[name], 'os_env'
            return None, None
        return value, 'literal'
    return None, None


def resolve_env_map(env_cfg, sid, secrets=None, os_env=None):
    """→ (env_dict: base allowlist + резолвнутые значения, resolved_names, sources {key: source})."""
    out = base_child_env(os_env)
    resolved = []
    sources = {}
    if not isinstance(env_cfg, dict):
        return out, resolved, sources
    for key, val in env_cfg.items():
        if not ENV_KEY_RE.match(str(key)):
            continue
        v, src = resolve_ref(val, sid, secrets, os_env)
        if v is not None:
            out[str(key)] = v
            if src in ('secrets', 'os_env'):
                resolved.append(str(key))
                sources[str(key)] = src
    return out, resolved, sources


def resolve_headers_map(headers_cfg, sid, secrets=None, os_env=None):
    """→ (headers dict с резолвнутыми secret-ref, resolved_names). Невалидные/нерезолвнутые refs пропускаются (fail closed для header)."""
    out = {}
    resolved = []
    if not isinstance(headers_cfg, dict):
        return out, resolved
    for key, val in headers_cfg.items():
        k = str(key)
        if not HEADER_NAME_RE.match(k):
            continue
        v, _src = resolve_ref(val, sid, secrets, os_env)
        if v is not None:
            out[k] = v
            resolved.append(k)
    return out, resolved


def redact_server_cfg(cfg, sid=None, secrets=None):
    """Redacted копия конфига для API/логов: env/headers → '***', URL без userinfo, без _resolved_*."""
    from .auth import redacted_server_cfg as _redact
    safe = _redact(cfg)
    headers = safe.get('headers')
    if isinstance(headers, dict):
        safe['headers'] = {k: '***' for k in headers}
    return safe


class ExternalServerOps:
    """Lane13 MCP2: CRUD внешних MCP-серверов (servers.json, envelope) + launch/stop/restart/health_all + secrets поверх McpClientManager."""

    def __init__(self, manager, secrets=None):
        self.manager = manager
        self.secrets = secrets or McpSecrets(default_secrets_dir(getattr(manager, 'data_dir', None)))

    def _path(self):
        from .client import servers_file
        return servers_file(self.manager.data_dir)

    def _raw(self):
        return read_servers_file(self._path())

    def _exists(self, sid):
        raw = self._raw()
        return raw['state'] == 'OK' and any(isinstance(c, dict) and str(c.get('id')) == sid for c in raw['servers'])

    def _refresh_conn(self, sid):
        try:
            cfg = self.manager._get_cfg(sid)
        except Exception:
            return
        with self.manager._lock:
            if sid in self.manager._conns:
                self.manager._conns[sid].cfg = cfg
                self.manager._conns[sid].secrets = self.secrets

    def upsert_server(self, cfg_raw, autostart=False):
        """POST /api/mcp/servers: validate → persist (envelope) → (autostart) start. → {'success', 'server': redacted, 'replaced'} | error."""
        from .client import validate_server_cfg
        if not isinstance(cfg_raw, dict):
            return {'success': False, 'code': 'invalid_params', 'error': 'server config must be an object'}
        cfg, errors = validate_server_cfg(cfg_raw)
        if errors:
            return {'success': False, 'code': 'invalid_config', 'error': '; '.join(errors)}
        raw = self._raw()
        if raw['state'] != 'OK':
            return {'success': False, 'code': raw['state'].lower(), 'error': raw['error'] or raw['state']}
        sid = str(cfg['id'])
        out = []
        replaced = False
        for c in raw['servers']:
            if isinstance(c, dict) and str(c.get('id')) == sid:
                merged = dict(c)
                merged.update(cfg)
                out.append(merged)
                replaced = True
            else:
                out.append(c)
        if not replaced:
            out.append(cfg)
        try:
            write_servers_file(out, self._path())
        except ValueError as e:
            return {'success': False, 'code': 'write_guard', 'error': str(e)[:200]}
        self._refresh_conn(sid)
        r = {'success': True, 'server': redact_server_cfg(cfg, sid, self.secrets), 'replaced': replaced}
        if autostart and cfg.get('enabled', True):
            r['start'] = self.manager.start_server(sid)
        return r

    def remove_server(self, sid):
        """DELETE /api/mcp/servers/{sid}: stop + убрать из servers.json (секреты остаются в secrets store)."""
        self.manager.stop_server(sid)
        raw = self._raw()
        if raw['state'] != 'OK':
            return {'success': False, 'code': raw['state'].lower(), 'error': raw['error'] or raw['state']}
        kept = [c for c in raw['servers'] if not (isinstance(c, dict) and str(c.get('id')) == sid)]
        if len(kept) == len(raw['servers']):
            return {'success': False, 'code': 'unknown_server', 'error': 'unknown MCP server: %s' % sid}
        try:
            write_servers_file(kept, self._path())
        except ValueError as e:
            return {'success': False, 'code': 'write_guard', 'error': str(e)[:200]}
        with self.manager._lock:
            self.manager._conns.pop(sid, None)
        return {'success': True, 'removed': sid}

    def set_enabled(self, sid, enabled):
        """PATCH-like: enabled flag в servers.json (без автозапуска)."""
        raw = self._raw()
        if raw['state'] != 'OK':
            return {'success': False, 'code': raw['state'].lower(), 'error': raw['error'] or raw['state']}
        out = []
        found = False
        for c in raw['servers']:
            if isinstance(c, dict) and str(c.get('id')) == sid:
                c = dict(c)
                c['enabled'] = bool(enabled)
                found = True
            out.append(c)
        if not found:
            return {'success': False, 'code': 'unknown_server', 'error': 'unknown MCP server: %s' % sid}
        try:
            write_servers_file(out, self._path())
        except ValueError as e:
            return {'success': False, 'code': 'write_guard', 'error': str(e)[:200]}
        self._refresh_conn(sid)
        return {'success': True, 'server': sid, 'enabled': bool(enabled)}

    def restart_server(self, sid):
        """stop + start (перечитывает конфиг и секреты)."""
        self.manager.stop_server(sid)
        self._refresh_conn(sid)
        return self.manager.start_server(sid)

    def health_all(self):
        """GET /api/mcp/health: {sid: health} для всех сконфигурированных серверов (значения секретов не попадают в ответ)."""
        servers = {}
        data = self.manager._server_cfgs()
        for cfg in data['servers']:
            sid = str(cfg.get('id') or '')
            if not sid:
                continue
            try:
                servers[sid] = self.manager.health_server(sid)
            except Exception as e:
                servers[sid] = {'success': False, 'code': 'error', 'error': str(e)[:200], 'healthy': False}
        return {'success': True, 'servers': servers}

    def secret_keys(self, sid):
        if not self._exists(sid):
            return None
        return self.secrets.keys(sid)

    def set_secrets(self, sid, mapping):
        """Write-only: {KEY: value} → SecretManager (mcp.<sid>). → {'success', 'keys': [...]} — значения не возвращаются."""
        if not self._exists(sid):
            return {'success': False, 'code': 'unknown_server', 'error': 'unknown MCP server: %s' % sid}
        if not isinstance(mapping, dict) or not mapping:
            return {'success': False, 'code': 'invalid_params', 'error': 'secrets must be a non-empty object'}
        for k, v in mapping.items():
            if not ENV_KEY_RE.match(str(k)):
                return {'success': False, 'code': 'invalid_params', 'error': 'invalid secret key: %r' % k}
            if not isinstance(v, str) or not v:
                return {'success': False, 'code': 'invalid_params', 'error': 'secret %s must be a non-empty string' % k}
        for k, v in mapping.items():
            self.secrets.set(sid, str(k), v)
        return {'success': True, 'server': sid, 'keys': self.secrets.keys(sid)}

    def delete_secret(self, sid, key):
        if not self._exists(sid):
            return {'success': False, 'code': 'unknown_server', 'error': 'unknown MCP server: %s' % sid}
        self.secrets.remove(sid, key)
        return {'success': True, 'server': sid, 'keys': self.secrets.keys(sid)}
