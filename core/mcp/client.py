# -*- coding: utf-8 -*-
"""core.mcp.client — MCP-01 (R-042): MCP client adapter, внешние MCP-servers → capabilities Capability Gateway (R-018).

Конфиг серверов — data/mcp/servers.json (STORAGE_CONTRACT §8.1 envelope, owner 'mcp'; Lane13 MCP2 — core/mcp/external.py; по умолчанию пусто). Секреты env/headers — через core/plugins/secrets.py (redaction SEC-02).
При start: launch transport (stdio по умолчанию; sse/streamable — loopback-only), initialize handshake,
tools/list → регистрация capabilities 'mcp.<server>.<tool>' в Capability Gateway с обязательной
classification permission (read/write/critical, default critical — ADR-10). Исполнение — только через
Gateway: READ auto, WRITE/CRITICAL → confirmation (single-use token TTL 15 мин). Метрика mcp_tool_call_latency_p50.
"""
import os
import re
import threading
import time

from core.plugins.permissions import permission_level
from . import auth
from . import external as mcp_external
from .transports import MCP_PROTOCOL_VERSION, McpTransportError, health, make_transport

SERVER_ID_RE = re.compile(r'^[a-z][a-z0-9_-]{0,63}$')
TRANSPORTS = ('stdio', 'sse', 'streamable')


def _base():
    try:
        import patch_engine
        return patch_engine.BASE
    except Exception:
        return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def default_data_dir():
    return os.path.join(_base(), 'data', 'mcp')


def servers_file(data_dir=None):
    return os.path.join(data_dir or default_data_dir(), 'servers.json')


def _log(msg, lvl='INFO'):
    try:
        from api.shared import log
        log(msg, lvl)
    except Exception:
        print('[%s] %s' % (lvl, msg))


def _obs_emit(kind, message, level='info', **fields):
    try:
        from core import obs
        obs.emit(kind, message, level=level, **fields)
    except Exception:
        pass


def validate_server_cfg(raw):
    """
    Валидация записи сервера из servers.json. → (cfg, errors)."""
    errors = []
    cfg = dict(raw) if isinstance(raw, dict) else {}
    sid = str(cfg.get('id') or '')
    if not SERVER_ID_RE.match(sid):
        errors.append('id должен match ^[a-z][a-z0-9_-]{0,63}$')
    transport = str(cfg.get('transport') or 'stdio').lower()
    if transport not in TRANSPORTS:
        errors.append('transport должен быть stdio|sse|streamable')
    cfg['transport'] = transport
    if transport == 'stdio':
        if not str(cfg.get('command') or '').strip():
            errors.append('stdio: command обязателен')
        cfg['args'] = [str(a) for a in (cfg.get('args') or [])]
        if cfg.get('cwd') is not None and not isinstance(cfg['cwd'], str):
            errors.append('cwd должен быть строкой')
    else:
        from .transports import validate_mcp_url
        ah = cfg.get('allowed_hosts')
        if ah is not None:
            if not isinstance(ah, list) or not all(isinstance(h, str) and h.strip() for h in ah):
                errors.append('allowed_hosts должен быть массивом строк')
                ah = None
            else:
                cfg['allowed_hosts'] = [h.strip().lower() for h in ah]
        ok, why = validate_mcp_url(cfg.get('url') or '', allowed_hosts=ah)
        if not ok:
            errors.append('url: %s' % why)
    env = cfg.get('env')
    if env is not None and not isinstance(env, dict):
        errors.append('env должен быть object')
    headers = cfg.get('headers')
    if headers is not None:
        if not isinstance(headers, dict):
            errors.append('headers должен быть object')
        else:
            for hk, hv in headers.items():
                if not mcp_external.HEADER_NAME_RE.match(str(hk)):
                    errors.append('headers[%s]: invalid header name' % hk)
                elif not (isinstance(hv, str) or (isinstance(hv, dict) and 'secret' in hv)):
                    errors.append('headers[%s] должен быть строкой | {"secret": "NAME"} | ${NAME}' % hk)
    tp = cfg.get('tool_permissions')
    if tp is not None:
        if not isinstance(tp, dict):
            errors.append('tool_permissions должен быть object')
        else:
            for k, v in tp.items():
                if str(v).lower() not in auth.PERMISSION_CLASSES:
                    errors.append('tool_permissions[%s] должен быть read|write|critical' % k)
    cfg.setdefault('enabled', True)
    cfg.setdefault('timeout_sec', 30)
    return cfg, errors
def load_servers(path=None):
    """
    → {'servers': [cfg...], 'errors': {sid: [...]}}. Envelope/legacy читается через core.mcp.external (STORAGE_CONTRACT §8.1);
    MISSING/CORRUPT/UNKNOWN_SCHEMA → пусто, fail closed. Невалидные записи помечаются error, не роняют остальные."""
    path = path or servers_file()
    out = {'servers': [], 'errors': {}}
    raw = mcp_external.read_servers_file(path)
    if raw['state'] != 'OK':
        return out
    items = raw['servers']
    seen = set()
    for item in items:
        cfg, errors = validate_server_cfg(item)
        sid = str(cfg.get('id') or '')
        if sid in seen:
            errors.append('duplicate id')
        seen.add(sid)
        if errors:
            out['errors'][sid or '?'] = errors
            cfg['state'] = 'error'
            cfg['last_error'] = '; '.join(errors)
        out['servers'].append(cfg)
    return out
def save_servers(servers, path=None):
    """Запись servers.json: STORAGE_CONTRACT §8.1 envelope {owner: 'mcp', schema_version: 1, data: {servers}} (core.mcp.external.write_servers_file); fail closed на unknown schema_version, no downgrade."""
    path = path or servers_file()
    mcp_external.write_servers_file(servers, path)
def _percentile(values, pct):
    if not values:
        return None
    vals = sorted(values)
    k = max(0, min(len(vals) - 1, int(round((pct / 100.0) * (len(vals) - 1)))))
    return vals[k]


class McpServerConnection:
    """Одно подключение к внешнему MCP-server: launch/stop/health, tools, call_tool (с метрикой latency)."""

    def __init__(self, cfg, data_dir=None, secrets=None):
        self.cfg = cfg
        self.id = str(cfg.get('id'))
        self.data_dir = data_dir
        self.secrets = secrets
        self.state = 'stopped'
        self.last_error = None
        self.tools = []
        self.transport = None
        self._latencies = []
        self._lock = threading.Lock()

    def _resolved_env(self):
        env_cfg = self.cfg.get('env') if isinstance(self.cfg.get('env'), dict) else {}
        secrets, sid = self.secrets, self.id

        def _resolver(name):
            if secrets is not None:
                return secrets.get(sid, name)
            return None
        env, resolved = auth.sanitize_env(env_cfg, resolver=_resolver if secrets is not None else None)
        _obs_emit('mcp.server.env', 'env resolved for %s: %s' % (self.id, ','.join(sorted(resolved)) or '-'), level='info', server=self.id)
        return env

    def _resolved_headers(self):
        """HTTP headers (sse/streamable) с резолвом secret-ref через secrets store; имена в obs, значения — нет."""
        headers_cfg = self.cfg.get('headers') if isinstance(self.cfg.get('headers'), dict) else {}
        headers, resolved = mcp_external.resolve_headers_map(headers_cfg, self.id, self.secrets)
        _obs_emit('mcp.server.headers', 'headers resolved for %s: %s' % (self.id, ','.join(sorted(resolved)) or '-'), level='info', server=self.id)
        return headers

    def _redact(self, text):
        """SEC-02: секреты сервера и credential-паттерны → redacted перед записью в last_error/логи."""
        t = str(text)
        if self.secrets is not None:
            try:
                t = self.secrets.redact(self.id, t)
            except Exception:
                pass
        try:
            from api.shared import redact_text
            t = redact_text(t)
        except Exception:
            pass
        return t[:200]
    def start(self):
        with self._lock:
            if self.state == 'running':
                return {'success': True, 'state': self.state}
            self.state = 'connecting'
            self.last_error = None
        try:
            cfg = dict(self.cfg)
            cfg['_resolved_env'] = self._resolved_env()
            cfg['_resolved_headers'] = self._resolved_headers()
            self.transport = make_transport(cfg)
            self.transport.start()
            client_info = {'name': 'drmAIcu', 'version': _version()}
            result = self.transport.request('initialize', {
                'protocolVersion': MCP_PROTOCOL_VERSION,
                'capabilities': {},
                'clientInfo': client_info,
            }, timeout=min(float(self.cfg.get('timeout_sec') or 30), 30))
            self.transport.notify('notifications/initialized')
            tools_result = self.transport.request('tools/list', {}, timeout=float(self.cfg.get('timeout_sec') or 30))
            self.tools = list((tools_result or {}).get('tools') or [])
            with self._lock:
                self.state = 'running'
            _log('MCP server %s запущен: tools=%d' % (self.id, len(self.tools)), 'SUCCESS')
            _obs_emit('mcp.server.start', 'MCP server started', level='info', server=self.id, tools=len(self.tools))
            return {'success': True, 'state': 'running', 'server_info': (result or {}).get('serverInfo'), 'tools_count': len(self.tools)}
        except McpTransportError as e:
            with self._lock:
                self.state = 'error'
                self.last_error = self._redact('%s: %s' % (e.code, e.message))
            _log('MCP server %s ошибка: %s' % (self.id, self.last_error), 'ERROR')
            _obs_emit('mcp.server.error', 'MCP server error: %s' % e.code, level='error', server=self.id)
            return {'success': False, 'code': e.code, 'error': e.message, 'state': 'error'}
        except Exception as e:
            with self._lock:
                self.state = 'error'
                self.last_error = self._redact(str(e)[:200])
            return {'success': False, 'code': 'error', 'error': self.last_error, 'state': 'error'}

    def stop(self):
        with self._lock:
            transport = self.transport
            self.transport = None
            self.state = 'stopped'
            self.tools = []
        if transport is not None:
            try:
                transport.close()
            except Exception:
                pass
        _obs_emit('mcp.server.stop', 'MCP server stopped', level='info', server=self.id)
        return {'success': True, 'state': 'stopped'}

    def health(self):
        if self.state != 'running' or self.transport is None:
            return {'success': True, 'state': self.state, 'healthy': False, 'latency_ms': None}
        try:
            r = health(self.transport, timeout=5.0)
            return {'success': True, 'state': 'running', 'healthy': True, 'latency_ms': r['latency_ms']}
        except McpTransportError as e:
            with self._lock:
                self.state = 'error'
                self.last_error = self._redact('%s: %s' % (e.code, e.message))
            return {'success': False, 'code': e.code, 'error': self.last_error, 'state': 'error', 'healthy': False}

    def call_tool(self, name, arguments):
        if self.state != 'running' or self.transport is None:
            raise McpTransportError('not_started', 'MCP server %s не запущен' % self.id)
        t0 = time.perf_counter()
        try:
            result = self.transport.request('tools/call', {'name': name, 'arguments': arguments or {}},
                                            timeout=float(self.cfg.get('timeout_sec') or 30))
        except McpTransportError:
            raise
        latency_ms = int((time.perf_counter() - t0) * 1000)
        with self._lock:
            self._latencies.append(latency_ms)
            if len(self._latencies) > 500:
                self._latencies.pop(0)
        _obs_emit('mcp.tool_call', 'mcp tool call %s.%s' % (self.id, name), level='info',
                  server=self.id, tool=name, latency_ms=latency_ms)
        return result

    def latency_snapshot(self):
        with self._lock:
            return list(self._latencies)


def _version():
    try:
        from version import VERSION
        return VERSION
    except Exception:
        return '0.0.0'


class McpClientManager:
    """Менеджер внешних MCP-servers: конфиг data/mcp/servers.json, подключения, регистрация capabilities в Gateway."""

    def __init__(self, data_dir=None, gateway=None, secrets=None):
        self.data_dir = data_dir or default_data_dir()
        self._gateway = gateway
        self._secrets = secrets
        self._lock = threading.RLock()
        self._conns = {}
        os.makedirs(self.data_dir, exist_ok=True)
        if not os.path.exists(servers_file(self.data_dir)):
            save_servers([], servers_file(self.data_dir))

    def _secrets_mgr(self):
        """Lane13 MCP2: секреты через core/plugins/secrets.py (McpSecrets, data/plugins/secrets/mcp.<sid>.secrets.json)."""
        if self._secrets is None:
            self._secrets = mcp_external.McpSecrets(mcp_external.default_secrets_dir(self.data_dir))
        return self._secrets

    def _gw(self):
        gw = self._gateway
        if callable(gw):
            try:
                return gw()
            except Exception:
                return None
        if gw is not None:
            return gw
        try:
            from api.shared import get_engine
            e = get_engine()
            return getattr(e, 'gateway', None) if e is not None else None
        except Exception:
            return None

    def _server_cfgs(self):
        return load_servers(servers_file(self.data_dir))

    def list_servers(self):
        data = self._server_cfgs()
        out = []
        for cfg in data['servers']:
            sid = str(cfg.get('id') or '')
            with self._lock:
                conn = self._conns.get(sid)
            state = conn.state if conn else ('error' if sid in data['errors'] else 'stopped')
            last_error = (conn.last_error if conn else None) or data['errors'].get(sid, [None])[0]
            out.append({
                'id': sid,
                'name': str(cfg.get('name') or sid),
                'transport': cfg.get('transport', 'stdio'),
                'enabled': bool(cfg.get('enabled', True)),
                'state': state,
                'last_error': last_error,
                'tools_count': len(conn.tools) if conn else 0,
                'config': auth.redacted_server_cfg(cfg),
                'secrets_keys': self._secrets_mgr().keys(sid),
            })
        return out

    def _get_cfg(self, sid):
        data = self._server_cfgs()
        for cfg in data['servers']:
            if str(cfg.get('id')) == sid:
                if sid in data['errors']:
                    raise McpTransportError('invalid_config', '; '.join(data['errors'][sid]))
                return cfg
        raise McpTransportError('unknown_server', 'unknown MCP server: %s' % sid)

    def _conn(self, sid):
        with self._lock:
            conn = self._conns.get(sid)
            if conn is None:
                conn = McpServerConnection(self._get_cfg(sid), data_dir=self.data_dir, secrets=self._secrets_mgr())
                self._conns[sid] = conn
            elif conn.secrets is None:
                conn.secrets = self._secrets_mgr()
            return conn

    def start_server(self, sid):
        try:
            conn = self._conn(sid)
        except McpTransportError as e:
            return {'success': False, 'code': e.code, 'error': e.message, 'state': 'error'}
        r = conn.start()
        if r.get('success'):
            self.register_capabilities()
        return r

    def stop_server(self, sid):
        with self._lock:
            conn = self._conns.get(sid)
        if conn is None:
            return {'success': True, 'state': 'stopped'}
        r = conn.stop()
        self.unregister_server(sid)
        return r

    def health_server(self, sid):
        try:
            conn = self._conn(sid)
        except McpTransportError as e:
            return {'success': False, 'code': e.code, 'error': e.message, 'state': 'error', 'healthy': False}
        return conn.health()

    def health_all(self):
        """Lane13 MCP2 (R-078): health всех сконфигурированных серверов → {'success', 'servers': {sid: health}}."""
        servers = {}
        for cfg in self._server_cfgs()['servers']:
            sid = str(cfg.get('id') or '')
            if not sid:
                continue
            try:
                servers[sid] = self.health_server(sid)
            except McpTransportError as e:
                servers[sid] = {'success': False, 'code': e.code, 'error': e.message, 'healthy': False}
        return {'success': True, 'servers': servers}

    def restart_server(self, sid):
        """Lane13 MCP2 (R-078): stop + перечитать конфиг/секреты + start."""
        self.stop_server(sid)
        try:
            with self._lock:
                if sid in self._conns:
                    self._conns[sid].cfg = self._get_cfg(sid)
                    self._conns[sid].secrets = self._secrets_mgr()
        except McpTransportError:
            pass
        return self.start_server(sid)
    def start_enabled(self):
        for cfg in self._server_cfgs()['servers']:
            if cfg.get('enabled', True) and str(cfg.get('id')) not in (self._server_cfgs()['errors'] or {}):
                try:
                    self.start_server(str(cfg['id']))
                except McpTransportError:
                    continue

    def _tool_cap_id(self, sid, tool_name):
        return 'mcp.%s.%s' % (auth.sanitize_id(sid), auth.sanitize_id(tool_name))

    def register_capabilities(self):
        """Регистрация tools всех running servers как capabilities 'mcp.<server>.<tool>' в Capability Gateway."""
        gw = self._gw()
        if gw is None:
            return 0
        import agent_engine as AE
        count = 0
        with self._lock:
            conns = list(self._conns.values())
        for conn in conns:
            if conn.state != 'running':
                continue
            overrides = conn.cfg.get('tool_permissions') if isinstance(conn.cfg.get('tool_permissions'), dict) else None
            for tool in conn.tools:
                name = str(tool.get('name') or '')
                if not name:
                    continue
                cap_id = self._tool_cap_id(conn.id, name)
                permission, cls = auth.tool_permission(conn.id, name, overrides)
                handler = self._make_handler(conn, name)
                cap = AE.AgentCapability(
                    cap_id, permission, handler,
                    schema={'type': 'object'},
                    description='MCP tool %s.%s (%s) — %s' % (conn.id, name, cls, str(tool.get('description') or '')[:160]),
                    source='mcp:%s' % conn.id)
                try:
                    gw.register(cap)
                except ValueError:
                    with gw._lock:
                        gw._caps.pop(cap_id, None)
                    gw.register(cap)
                count += 1
        return count

    def _make_handler(self, conn, tool_name):
        def handler(params):
            result = conn.call_tool(tool_name, params if isinstance(params, dict) else {})
            return {'server': conn.id, 'tool': tool_name, 'mcp_result': result}
        return handler

    def unregister_server(self, sid):
        gw = self._gw()
        if gw is None:
            return
        prefix = 'mcp.%s.' % auth.sanitize_id(sid)
        with gw._lock:
            for cid in [c for c in list(gw._caps.keys()) if c.startswith(prefix)]:
                gw._caps.pop(cid, None)

    def list_tools(self):
        out = []
        with self._lock:
            conns = list(self._conns.values())
        for conn in conns:
            overrides = conn.cfg.get('tool_permissions') if isinstance(conn.cfg.get('tool_permissions'), dict) else None
            for tool in conn.tools:
                name = str(tool.get('name') or '')
                if not name:
                    continue
                cap_id = self._tool_cap_id(conn.id, name)
                permission, cls = auth.tool_permission(conn.id, name, overrides)
                try:
                    level = permission_level(permission)
                except ValueError:
                    level = 'critical'
                out.append({
                    'server': conn.id, 'tool': name, 'capability': cap_id,
                    'permission': permission, 'cls': cls, 'level': level,
                    'policy': {'read': 'auto', 'write': 'confirm', 'critical': 'critical'}[level],
                    'server_state': conn.state,
                    'input_schema': tool.get('inputSchema'),
                    'description': str(tool.get('description') or '')[:300],
                })
        return out

    def permissions(self):
        return auth.bridge_rows([{'server': t['server'], 'tool': t['tool'], 'capability': t['capability'],
                                  'overrides': self._overrides(t['server'])} for t in self.list_tools()])

    def _overrides(self, sid):
        try:
            cfg = self._get_cfg(sid)
        except McpTransportError:
            return None
        tp = cfg.get('tool_permissions')
        return tp if isinstance(tp, dict) else None

    def update_permissions(self, sid, tool_permissions):
        """PUT: override классификации tool→read|write|critical, persist в servers.json, re-register в Gateway."""
        if not isinstance(tool_permissions, dict):
            return {'success': False, 'code': 'invalid_params', 'error': 'tool_permissions must be an object'}
        for k, v in tool_permissions.items():
            if str(v).lower() not in auth.PERMISSION_CLASSES:
                return {'success': False, 'code': 'invalid_params', 'error': 'tool_permissions[%s] must be read|write|critical' % k}
            if not str(k).strip():
                return {'success': False, 'code': 'invalid_params', 'error': 'empty tool name'}
        path = servers_file(self.data_dir)
        data = load_servers(path)
        found = False
        servers = []
        for cfg in data['servers']:
            if str(cfg.get('id')) == sid:
                cfg['tool_permissions'] = {str(k): str(v).lower() for k, v in tool_permissions.items()}
                found = True
            servers.append({k: v for k, v in cfg.items() if k not in ('state', 'last_error', '_resolved_env')})
        if not found:
            return {'success': False, 'code': 'unknown_server', 'error': 'unknown MCP server: %s' % sid}
        save_servers(servers, path)
        with self._lock:
            if sid in self._conns:
                self._conns[sid].cfg = self._get_cfg(sid)
        self.unregister_server(sid)
        self.register_capabilities()
        _log('MCP permissions обновлены для %s: %s' % (sid, ','.join(sorted(tool_permissions))), 'AUDIT')
        return {'success': True, 'server': sid, 'tool_permissions': tool_permissions}

    def call(self, server, tool, params=None, confirmation_token=None):
        """Исполнение MCP tool строго через Capability Gateway (WRITE/CRITICAL → confirmation)."""
        cap_id = self._tool_cap_id(server, tool)
        gw = self._gw()
        if gw is None:
            return {'success': False, 'code': 'gateway_unavailable', 'error': 'Capability Gateway недоступен'}
        return gw.execute(cap_id, params=params if isinstance(params, dict) else {},
                          confirmation_token=confirmation_token or None)

    def metrics(self):
        lat = []
        with self._lock:
            conns = list(self._conns.values())
        for conn in conns:
            lat.extend(conn.latency_snapshot())
        return {
            'mcp_tool_call_latency_p50': _percentile(lat, 50),
            'mcp_tool_call_latency_p95': _percentile(lat, 95),
            'mcp_tool_call_count': len(lat),
            'target_p50_ms': 150,
        }

    def export_config(self):
        """MCP-02 (R-043): конфиг подключения drmAIcu как MCP-server к внешним IDE (stdio, read-only tools)."""
        base = _base()
        entry = {
            'command': 'python',
            'args': ['-m', 'core.mcp.server'],
            'cwd': base,
        }
        return {
            'server_name': 'drmAIcu',
            'transport': 'stdio',
            'entry': entry,
            'ide_config': {'mcpServers': {'drmAIcu': entry}},
            'notes': 'Только READ capabilities на первом этапе; мутирующие операции — отдельное ручное подтверждение в Gateway.',
        }
