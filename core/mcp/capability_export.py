# -*- coding: utf-8 -*-
"""core.mcp.capability_export — Lane15 MCP-SERVER (§8.3: R-079, issue #135): drmAIcu как MCP-сервер, экспорт capabilities внешним MCP-клиентам (IDE и др.).

ТОЛЬКО READ на первом этапе: каждый экспортируемый tool обязан иметь capability с обязательной классификацией
`export_class(record) == 'read'` (permission_level(permission) == 'read'); WRITE/CRITICAL НЕ экспортируются
(fail closed) — tools/list их не содержит, tools/call по ним → JSON-RPC -32602.

Свои READ-tools (namespace `drmai_`): диагностика (`drmai.diagnostics.read`), состояние обновлений
(`drmai.updates.status`, read-only из core/updater без process lock), repos READ (`drmai_repos_*`
— делегирование в Gateway capabilities `repos.*` с permission `repos.read`, auto). Gateway READ-capabilities
(builtin + plugins + внешние MCP-servers `mcp.<server>.<tool>`) экспортируются отдельно в core/mcp/server.py.

Секреты — ТОЛЬКО через secrets-модуль (core/plugins/secrets.py, data/plugins/secrets/mcp.<sid>.secrets.json):
значения никогда не попадают в tools/list/tools/call и логи — redaction SEC-02 (`redact()`: api.shared.redact_text
+ SecretManager.redact по всем mcp.* namespace) и OBS-01 (core.obs._redact_fields в emit).

Transports — stdio (`python -m core.mcp.server`) + SSE/streamable HTTP (`POST /api/mcp/rpc`, `GET /api/mcp/sse`) —
см. core/mcp/server.py и core/mcp/transports.py. REST (read-only): GET /api/mcp/server/tools, GET /api/mcp/server/export.
"""
import json
import os
import platform

from core.plugins.permissions import permission_level

EXPORT_NAMESPACE = 'drmai'
EXPORT_STAGE = 'read-only (R-079, первый этап)'


def _version():
    try:
        from version import VERSION
        return VERSION
    except Exception:
        return '0.0.0'


def export_class(record):
    """
    Обязательная классификация экспортируемого tool: 'read' | 'blocked' (fail closed).

    record — dict с 'permission'; класс = permission_level(permission); всё, что не READ
    (write/critical/unknown permission), → 'blocked' и НЕ экспортируется."""
    try:
        level = permission_level((record or {}).get('permission') or '')
    except ValueError:
        return 'blocked'
    return 'read' if level == 'read' else 'blocked'


def redact(text, secrets_dir=None):
    """
    SEC-02/OBS-01 redaction текста ответа/лога: api.shared.redact_text (токены/пароли/URL userinfo/credential query)
    + SecretManager.redact по всем mcp.* secrets (значения из secrets store, len>=6 → ***REDACTED***).
    Никогда не логирует значения. best-effort, не бросает."""
    if not isinstance(text, str) or not text:
        return text
    try:
        from api.shared import redact_text
        text = redact_text(text)
    except Exception:
        pass
    try:
        from core.mcp.external import default_secrets_dir
        sdir = secrets_dir or default_secrets_dir()
        if os.path.isdir(sdir):
            for fn in sorted(os.listdir(sdir)):
                if not fn.startswith('mcp.') or not fn.endswith('.secrets.json'):
                    continue
                try:
                    with open(os.path.join(sdir, fn), 'r', encoding='utf-8') as f:
                        data = json.load(f)
                except (OSError, ValueError):
                    continue
                if not isinstance(data, dict):
                    continue
                for v in data.values():
                    if isinstance(v, str) and len(v) >= 6 and v in text:
                        text = text.replace(v, '***REDACTED***')
    except Exception:
        pass
    return text


def _gw(gateway):
    if gateway is not None:
        return gateway() if callable(gateway) else gateway
    try:
        from api.shared import get_engine
        e = get_engine()
        return getattr(e, 'gateway', None) if e is not None else None
    except Exception:
        return None


def _diagnostics(params, ctx):
    """drmai.diagnostics.read — read-only диагностика drmAIcu: версия/платформа, Gateway capabilities по уровням, внешние MCP-servers, identity."""
    gw = _gw(ctx.get('gateway'))
    out = {
        'server': 'drmAIcu',
        'export_stage': EXPORT_STAGE,
        'version': _version(),
        'python': platform.python_version(),
        'platform': platform.platform(),
        'gateway': {'available': gw is not None, 'capabilities': [], 'by_level': {}},
        'mcp_external_servers': [],
    }
    try:
        from . import auth
        out['identity'] = auth.identity()
    except Exception:
        pass
    if gw is not None:
        try:
            caps = gw.list_capabilities()
        except Exception:
            caps = []
        by_level = {}
        read_caps = []
        for c in caps:
            lvl = c.get('level') or 'unknown'
            by_level[lvl] = by_level.get(lvl, 0) + 1
            if lvl == 'read':
                read_caps.append(c.get('id'))
        out['gateway'] = {'available': True, 'capabilities': sorted(read_caps), 'by_level': by_level}
    mgr = ctx.get('manager')
    if mgr is not None:
        try:
            out['mcp_external_servers'] = [
                {'id': s.get('id'), 'transport': s.get('transport'), 'state': s.get('state'), 'tools_count': s.get('tools_count')}
                for s in mgr.list_servers()
            ]
        except Exception:
            pass
    return {'success': True, 'diagnostics': out}


def _updates_status(params, ctx):
    """drmai.updates.status — read-only состояние обновлений (core/updater: versions/progress/diagnostics, БЕЗ process lock и без записи journal)."""
    sections = {}
    try:
        from core.updater.manager import manager as um
        try:
            sections['versions'] = um.versions().get('versions')
        except Exception as e:
            sections['versions'] = {'error': str(e)[:200]}
        try:
            sections['progress'] = um.progress().get('progress')
        except Exception as e:
            sections['progress'] = {'error': str(e)[:200]}
        try:
            diag = um.diagnostics().get('diagnostics') or {}
            journal = diag.get('journal') or {}
            sections['journal'] = {k: journal.get(k) for k in ('id', 'state', 'active_step', 'ahead', 'behind', 'error_code', 'updated_at', 'created_at')}
            sections['restart'] = diag.get('restart')
            sections['frontend'] = diag.get('frontend')
        except Exception as e:
            sections['journal'] = {'error': str(e)[:200]}
        versions = sections.get('versions') or {}
        installed, cached = versions.get('installed'), versions.get('cached_remote')
        sections['update_available'] = bool(installed and cached and installed != cached)
    except Exception as e:
        sections['error'] = str(e)[:200]
    return {'success': True, 'updates': sections}


def _repos_delegate(capability, schema, description):
    """READ-tool drmai_repos_* → Gateway capability repos.* (permission repos.read, policy auto)."""
    def handler(params, ctx):
        gw = _gw(ctx.get('gateway'))
        if gw is None:
            return {'success': False, 'code': 'gateway_unavailable', 'capability': capability,
                    'error': 'Capability Gateway unavailable (engine not loaded)'}
        return gw.execute(capability, params=params if isinstance(params, dict) else {}, confirmation_token=None)
    return {
        'name': 'drmai_' + capability.replace('.', '_'),
        'capability': capability,
        'permission': 'repos.read',
        'description': description + ' [READ, делегирование в Gateway %s]' % capability,
        'inputSchema': schema,
        'handler': handler,
        'source': 'drmai:repos',
    }


_PATH_PROP = {'path': {'type': 'string', 'description': 'абсолютный путь к git-репозиторию (валидируется repos_service.validate)'}}


def _own_tool_records():
    """Свои READ-tools drmAIcu (каждый с обязательной классификацией read через export_class)."""
    records = [
        {
            'name': 'drmai_diagnostics',
            'capability': 'drmai.diagnostics.read',
            'permission': 'drmai.read',
            'description': 'Диагностика drmAIcu (read-only): версия, платформа, Gateway capabilities по уровням, внешние MCP-servers, identity [READ]',
            'inputSchema': {'type': 'object', 'properties': {}},
            'handler': _diagnostics,
            'source': 'drmai',
        },
        {
            'name': 'drmai_updates_status',
            'capability': 'drmai.updates.status',
            'permission': 'drmai.read',
            'description': 'Состояние обновлений drmAIcu (read-only: версии running/installed/cached_remote, прогресс, journal-статус, update_available) [READ]',
            'inputSchema': {'type': 'object', 'properties': {}},
            'handler': _updates_status,
            'source': 'drmai',
        },
        _repos_delegate('repos.diagnostics', {'type': 'object', 'properties': {}},
                        'Диагностика Git CLI (repos.diagnostics)'),
        _repos_delegate('repos.status', {'type': 'object', 'required': ['path'], 'properties': _PATH_PROP},
                        'Статус репозитория: ветка, upstream, ahead/behind, изменения'),
        _repos_delegate('repos.log', {'type': 'object', 'required': ['path'],
                                      'properties': {**_PATH_PROP, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 200, 'default': 30}}},
                        'История коммитов (git log)'),
        _repos_delegate('repos.branches', {'type': 'object', 'required': ['path'], 'properties': _PATH_PROP},
                        'Список веток (локальные и удалённые)'),
        _repos_delegate('repos.remote', {'type': 'object', 'required': ['path'], 'properties': _PATH_PROP},
                        'Remote-репозитории (URL без credentials)'),
        _repos_delegate('repos.diff', {'type': 'object', 'required': ['path'],
                                       'properties': {**_PATH_PROP, 'staged': {'type': 'boolean', 'default': False}}},
                        'git diff (staged/unstaged)'),
        _repos_delegate('repos.read_file', {'type': 'object', 'required': ['path', 'rel'],
                                            'properties': {**_PATH_PROP, 'rel': {'type': 'string', 'description': 'относительный путь файла в репозитории (allowlist, ≤512 КБ)'}}},
                        'Чтение файла репозитория (защищённый allowlist)'),
    ]
    return records


def exported_tools(gateway=None, manager=None):
    """
    Список экспортируемых READ tools: [{name, capability, permission, cls, description, inputSchema, handler, source}].

    Fail closed: записи, whose export_class != 'read', пропускаются. Каждый tool обязан иметь capability
    с классом read (обязательная классификация, ADR-10)."""
    ctx = {'gateway': gateway, 'manager': manager}
    out = []
    seen = set()
    for rec in _own_tool_records():
        if export_class(rec) != 'read':
            continue
        if rec['name'] in seen:
            continue
        seen.add(rec['name'])
        out.append({**rec, 'cls': 'read', 'ctx': ctx})
    return out


def public_tool(record):
    """Публичное MCP tool schema + метаданные (без handler/ctx): {name, description, inputSchema, capability, permission, cls, source}."""
    return {
        'name': record['name'],
        'description': record['description'],
        'inputSchema': record.get('inputSchema') or {'type': 'object'},
        'capability': record['capability'],
        'permission': record['permission'],
        'cls': record.get('cls') or export_class(record),
        'source': record.get('source', 'drmai'),
    }


def find_export_tool(name, gateway=None, manager=None):
    """→ record | None. Повторная проверка класса при вызове (fail closed): только read."""
    nm = str(name or '')
    for rec in exported_tools(gateway=gateway, manager=manager):
        if rec['name'] == nm and rec['cls'] == 'read':
            return rec
    return None


def call_export_tool(name, arguments, gateway=None, manager=None):
    """
    Вызов своего READ tool (fail closed): неизвестный tool или класс != read → {'success': False, 'code': 'not_exported_read_only'}.
    handler вызывается с ctx {gateway, manager}; исключения → capability_failed, никогда не бросает."""
    rec = find_export_tool(name, gateway=gateway, manager=manager)
    if rec is None:
        return {'success': False, 'code': 'not_exported_read_only',
                'error': 'tool %r не экспортируется (только READ, R-079): unknown или write/critical' % (name,)}
    try:
        result = rec['handler'](arguments if isinstance(arguments, dict) else {}, rec['ctx'])
    except Exception as e:
        return {'success': False, 'code': 'capability_failed', 'capability': rec['capability'], 'error': str(e)[:200]}
    if not isinstance(result, dict):
        result = {'success': True, 'result': result}
    result.setdefault('capability', rec['capability'])
    result.setdefault('permission', rec['permission'])
    result.setdefault('cls', 'read')
    return result
