# -*- coding: utf-8 -*-
"""api.routes_mcp — REST MCP-интеграции (§4.3: R-042..R-045 / MCP-01..04; Lane13 MCP2 §8.3: R-077/R-078, issue #128).

Read-only: GET /api/mcp/{overview,servers,health,servers/{sid}/health,tools,permissions,export,metrics}, GET /api/mcp/servers/{sid}/secrets (только keys), GET /api/mcp/sse; Lane15 R-079: GET /api/mcp/server/{tools,export} (экспортируемые READ tools drmAIcu как MCP-server).
Mutating (глобальный origin-guard SEC-01 в main.py, require_origin=True): POST /api/mcp/servers (upsert конфига, envelope servers.json),
DELETE /api/mcp/servers/{sid}, POST /api/mcp/servers/{sid}/{start,stop,restart}, POST /api/mcp/servers/{sid}/secrets (write-only, в ответе только keys),
DELETE /api/mcp/servers/{sid}/secrets/{key}, POST /api/mcp/tools/call (WRITE/CRITICAL MCP-операции — через confirmation Gateway),
PUT /api/mcp/permissions, POST /api/mcp/rpc (streamable HTTP JSON-RPC, read-only tools). Все ответы {'success': ...}; секреты маскируются (SEC-02).
"""
import json
import os

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from core.mcp import auth
from core.mcp import capability_export
from core.mcp.client import McpClientManager, McpTransportError, servers_file
from core.mcp.external import ExternalServerOps
from core.mcp.server import McpServerCore
from core.mcp.transports import MCP_PROTOCOL_VERSION
from .shared import BASE, log
from core.plugins.confirmations import ConfirmationManager, ConfirmationError

_MCP_CM = None


def _mcp_cm():
    """Wave 18 (R-198): single-use confirmation tokens для деструктивного MCP restart (TTL 15 мин)."""
    global _MCP_CM
    if _MCP_CM is None:
        _MCP_CM = ConfirmationManager(path=os.path.join(BASE, 'data', 'mcp', 'confirmations.json'))
    return _MCP_CM


def _require_token(body, operation, params):
    if not isinstance(body, dict):
        body = {}
    token = body.get('confirmation_token')
    cm = _mcp_cm()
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

router = APIRouter()

_manager = None
_ops = None


def get_mcp_manager():
    global _manager
    if _manager is None:
        _manager = McpClientManager()
    return _manager


def set_mcp_manager(m):
    global _manager, _ops
    _manager = m
    _ops = None


def get_external_ops():
    """Lane13 MCP2: ExternalServerOps поверх текущего manager (CRUD servers.json + secrets + health_all)."""
    global _ops
    m = get_mcp_manager()
    if _ops is None or _ops.manager is not m:
        _ops = ExternalServerOps(m)
    return _ops


def _err(e, status=400):
    if isinstance(e, McpTransportError):
        return JSONResponse({'success': False, 'code': e.code, 'error': e.message}, status_code=status)
    return JSONResponse({'success': False, 'code': 'error', 'error': str(e)[:300]}, status_code=status)


@router.get('/api/mcp/overview')
def s_mcp_overview():
    m = get_mcp_manager()
    m.start_enabled()
    return JSONResponse({'success': True,
                         'servers': m.list_servers(),
                         'tools': m.list_tools(),
                         'metrics': m.metrics(),
                         'identity': auth.identity()})


@router.get('/api/mcp/servers')
def s_mcp_servers():
    return JSONResponse({'success': True, 'servers': get_mcp_manager().list_servers()})


@router.post('/api/mcp/servers/{sid}/start')
def s_mcp_server_start(sid: str):
    try:
        r = get_mcp_manager().start_server(sid)
    except McpTransportError as e:
        return _err(e)
    log('MCP start %s → %s' % (sid, r.get('state')), 'AUDIT')
    return JSONResponse(r)


@router.post('/api/mcp/servers/{sid}/stop')
def s_mcp_server_stop(sid: str):
    r = get_mcp_manager().stop_server(sid)
    log('MCP stop %s' % sid, 'AUDIT')
    return JSONResponse(r)


@router.get('/api/mcp/servers/{sid}/health')
def s_mcp_server_health(sid: str):
    try:
        r = get_mcp_manager().health_server(sid)
    except McpTransportError as e:
        return _err(e)
    return JSONResponse({'success': True, **r})


@router.get('/api/mcp/health')
def s_mcp_health_all():
    """Lane13 MCP2 (R-078): health всех сконфигурированных внешних MCP-серверов (read-only)."""
    return JSONResponse(get_external_ops().health_all())


@router.get('/api/mcp/domain/status')
def s_mcp_domain_status():
    """lane43 R-121 (issue #191): единый read-only доменный статус MCP — серверы, tools→capabilities mapping, метрики mcp.*, ресурсы. Без side-effects (не вызывает start_enabled)."""
    from core.mcp.domain import mcp_domain_status
    return JSONResponse({'success': True, **mcp_domain_status(get_mcp_manager())})


@router.post('/api/mcp/servers')
def s_mcp_server_upsert(payload: dict):
    """Lane13 MCP2 (R-077/R-078): upsert внешнего MCP-сервера (validate + persist в servers.json envelope; autostart — опционально)."""
    autostart = bool(payload.get('autostart'))
    cfg = {k: v for k, v in payload.items() if k != 'autostart'}
    r = get_external_ops().upsert_server(cfg, autostart=autostart)
    if r.get('success'):
        log('MCP upsert server %s (replaced=%s)' % (cfg.get('id'), r.get('replaced')), 'AUDIT')
    return JSONResponse(r, status_code=200 if r.get('success') else 422)


@router.delete('/api/mcp/servers/{sid}')
def s_mcp_server_delete(sid: str):
    """Lane13 MCP2: stop + удалить сервер из servers.json (секреты в secrets store остаются)."""
    r = get_external_ops().remove_server(sid)
    if r.get('success'):
        log('MCP delete server %s' % sid, 'AUDIT')
    return JSONResponse(r, status_code=200 if r.get('success') else 404 if r.get('code') == 'unknown_server' else 422)


@router.post('/api/mcp/servers/{sid}/restart')
def s_mcp_server_restart(sid: str, payload: dict = {}):
    """Lane13 MCP2 (R-078): restart соединения (перечитывает конфиг и секреты).
    Wave 18 (R-198): деструктивно — single-use confirmation token."""
    ok, err = _require_token(payload, 'mcp.server.restart', {'sid': str(sid)})
    if err is not None:
        return err
    try:
        r = get_mcp_manager().restart_server(sid)
    except McpTransportError as e:
        return _err(e)
    log('MCP restart %s → %s' % (sid, r.get('state')), 'AUDIT')
    return JSONResponse(r)


@router.get('/api/mcp/servers/{sid}/secrets')
def s_mcp_server_secret_keys(sid: str):
    """Lane13 MCP2 (R-077): keys секретов сервера (mcp.<sid> в data/plugins/secrets) — read-only, значения не отдаём."""
    keys = get_external_ops().secret_keys(sid)
    if keys is None:
        return JSONResponse({'success': False, 'code': 'unknown_server', 'error': 'unknown MCP server: %s' % sid}, status_code=404)
    return JSONResponse({'success': True, 'server': sid, 'keys': keys})


@router.post('/api/mcp/servers/{sid}/secrets')
def s_mcp_server_secrets_put(sid: str, payload: dict):
    """Lane13 MCP2 (R-077): write-only запись секретов в core/plugins/secrets.py (mcp.<sid>); в ответе только keys."""
    r = get_external_ops().set_secrets(sid, payload.get('secrets'))
    if r.get('success'):
        log('MCP secrets set %s keys=%s' % (sid, ','.join(r.get('keys') or [])), 'AUDIT')
    return JSONResponse(r, status_code=200 if r.get('success') else 422)


@router.delete('/api/mcp/servers/{sid}/secrets/{key}')
def s_mcp_server_secret_delete(sid: str, key: str):
    r = get_external_ops().delete_secret(sid, key)
    if r.get('success'):
        log('MCP secret delete %s/%s' % (sid, key), 'AUDIT')
    return JSONResponse(r, status_code=200 if r.get('success') else 404 if r.get('code') == 'unknown_server' else 422)


@router.get('/api/mcp/tools')
def s_mcp_tools():
    return JSONResponse({'success': True, 'tools': get_mcp_manager().list_tools()})


@router.post('/api/mcp/tools/call')
def s_mcp_tool_call(payload: dict):
    """MCP tool call строго через Capability Gateway: READ auto, WRITE/CRITICAL → confirmation_required + token."""
    server = str(payload.get('server') or '')
    tool = str(payload.get('tool') or '')
    if not server or not tool:
        return JSONResponse({'success': False, 'code': 'invalid_params', 'error': 'server и tool обязательны'}, status_code=422)
    r = get_mcp_manager().call(server, tool,
                               params=payload.get('params') or {},
                               confirmation_token=payload.get('confirmation_token') or None)
    if r.get('status') == 'confirmation_required':
        log('MCP tool call %s.%s → confirmation_required' % (server, tool), 'AUDIT')
    return JSONResponse(r)


@router.get('/api/mcp/permissions')
def s_mcp_permissions():
    m = get_mcp_manager()
    return JSONResponse({'success': True, 'identity': auth.identity(), 'rows': m.permissions(),
                         'threat_model': auth.THREAT_MODEL})


@router.put('/api/mcp/permissions')
def s_mcp_permissions_put(payload: dict):
    sid = str(payload.get('server') or '')
    r = get_mcp_manager().update_permissions(sid, payload.get('tool_permissions'))
    return JSONResponse(r, status_code=200 if r.get('success') else 422)


@router.get('/api/mcp/export')
def s_mcp_export():
    """MCP-02 (R-043): конфиг drmAIcu как MCP-server для IDE (Cursor / Claude Desktop / Cline), stdio, READ-only."""
    return JSONResponse({'success': True, **get_mcp_manager().export_config()})


@router.get('/api/mcp/metrics')
def s_mcp_metrics():
    return JSONResponse({'success': True, **get_mcp_manager().metrics()})


@router.get('/api/mcp/server/tools')
def s_mcp_server_tools():
    """Lane15 MCP-SERVER (R-079, issue #135): экспортируемые наружу READ tools drmAIcu как MCP-server (read-only список; каждый tool → capability с классом read, fail closed)."""
    core = McpServerCore(export_own=True)  # R-079: + свои READ tools drmai_*
    tools = []
    for t in core._read_tools():
        pub = {k: v for k, v in t.items() if not k.startswith('_')}
        pub['capability'] = t.get('_capability')
        pub['permission'] = t.get('_permission')
        pub['cls'] = t.get('_cls')
        pub['source'] = t.get('_source')
        tools.append(pub)
    return JSONResponse({'success': True, 'read_only': True, 'stage': capability_export.EXPORT_STAGE,
                         'identity': auth.identity(), 'tools_count': len(tools), 'tools': tools})


@router.get('/api/mcp/server/export')
def s_mcp_server_export():
    """Lane15 MCP-SERVER (R-079): манифест server-export drmAIcu для внешних MCP-клиентов — transports (stdio + SSE/streamable HTTP), read-only stage, IDE-config, tools_count."""
    core = McpServerCore(export_own=True)  # R-079: + свои READ tools drmai_*
    tools = core._read_tools()
    entry = {'command': 'python', 'args': ['-m', 'core.mcp.server'], 'cwd': BASE}
    return JSONResponse({'success': True, 'server_name': 'drmAIcu', 'protocol_version': MCP_PROTOCOL_VERSION,
                         'read_only': True, 'stage': capability_export.EXPORT_STAGE,
                         'transports': {'stdio': entry, 'http': {'rpc': '/api/mcp/rpc', 'sse': '/api/mcp/sse'}},
                         'ide_config': {'mcpServers': {'drmAIcu': entry}},
                         'tools_count': len(tools), 'tool_names': sorted(t['name'] for t in tools),
                         'identity': auth.identity()})


@router.post('/api/mcp/rpc')
async def s_mcp_rpc(request: Request):
    """MCP-02/03: streamable HTTP JSON-RPC endpoint (loopback-guard на mutating; read-only tools)."""
    raw = await request.body()
    core = McpServerCore(export_own=True)  # R-079: + свои READ tools drmai_*
    resp = core.handle_payload(raw)
    accept = (request.headers.get('accept') or '').lower()
    wants_sse = 'text/event-stream' in accept and 'application/json' not in accept
    if wants_sse and resp is not None:
        body = ''.join('event: message\ndata: %s\n\n' % json.dumps(r, ensure_ascii=False)
                       for r in (resp if isinstance(resp, list) else [resp]))
        return StreamingResponse(iter([body]), media_type='text/event-stream')
    if resp is None:
        return JSONResponse({'jsonrpc': '2.0', 'result': None}, status_code=202)
    return JSONResponse(resp)


@router.get('/api/mcp/sse')
async def s_mcp_sse():
    """MCP-03: SSE transport endpoint (legacy SSE): отдаёт endpoint для POST JSON-RPC, затем keepalive."""
    async def gen():
        yield 'event: endpoint\ndata: /api/mcp/rpc\n\n'
        while True:
            yield ': keepalive\n\n'
    return StreamingResponse(gen(), media_type='text/event-stream')


@router.get('/api/mcp/config-path')
def s_mcp_config_path():
    return JSONResponse({'success': True, 'servers_file': servers_file(), 'base': BASE})
