# -*- coding: utf-8 -*-
"""api.shared — общие зависимости API-слоя.

Единое место для путей, конфига, лога ядра и реестра движка.
Роутеры импортируют отсюда; main.py только собирает приложение.
"""
import ipaddress
import json
import os
import re
import sys
import threading
import importlib
from datetime import datetime
from urllib.parse import urlparse

from fastapi import Request
from fastapi.responses import JSONResponse

import patch_engine as _pe
from guards import is_critical_rel, is_doc_rel, validate_url  # noqa: F401 (реэкспорт для роутеров)

BASE = _pe.BASE
PATCH_DIR = _pe.PATCH_DIR
ARCHIVE_DIR = _pe.ARCHIVE_DIR
BACKUP_DIR = _pe.BACKUP_DIR
MANIFEST = _pe.MANIFEST
CONFIG = os.path.join(BASE, 'settings.json')
ENGINE = os.path.join(BASE, 'agent_engine.py')
RESTART_FLAG = os.path.join(BASE, 'restart.flag')
PROJ_ARCHIVE = os.path.join(BASE, 'project_archive')
IMPORTANT = os.path.join(BASE, '.project-important.json')
LOG = []
SKIP = {'node_modules', '.git', '__pycache__', '.venv', 'venv', '.vscode', '.idea', 'dist', 'project_archive', '.vite', '.pytest_cache'}

for d in (PATCH_DIR, ARCHIVE_DIR, BACKUP_DIR, PROJ_ARCHIVE):
    os.makedirs(d, exist_ok=True)


def redact_text(value):
    """SEC-02 redaction: токены/пароли/bearer/URL userinfo/credential query params/JSON-поля с секретами -> ***."""
    text = str(value or '')
    text = re.sub(r'(?i)(https?://)[^/@\s:]+:[^/@\s]+@', r'\1***@', text)
    text = re.sub(r'(?i)(authorization\s*:\s*bearer\s+)\S+', r'\1***', text)
    text = re.sub(r'(?i)([?&](?:access_token|token|password|passwd|secret|api_key|apikey|signature)=)[^&\s]+', r'\1***', text)
    text = re.sub(r'(?i)\b(password|passwd|token|secret|api[_-]?key|key)\s*([=:]\s*)["\']?[^\s"\'&,]+', r'\1\2***', text)
    text = re.sub(r'(?i)("(?:password|passwd|token|secret|api[_-]?key|authorization)"\s*:\s*")[^"]*(")', r'\1***\2', text)
    return text


def log(msg, lvl='INFO'):
    msg = redact_text(msg)
    t = datetime.now().strftime('%H:%M:%S')
    LOG.append({'time': t, 'level': lvl.lower(), 'message': msg, 'source': 'Core'})
    if len(LOG) > 500:
        LOG.pop(0)
    print('[' + t + '] [' + lvl + '] ' + msg)


def install_quiet_disconnect_handler():
    """Windows ProactorEventLoop: при обрыве клиентского соединения (WinError 10054)
    _ProactorBasePipeTransport._call_connection_lost вызывает sock.shutdown на уже
    закрытом сокете и падает внутри callback event loop — asyncio печатает шумный
    traceback. На loopback-сервере ConnectionResetError/BrokenPipeError — всегда
    штатный disconnect пира, глушим только их, остальное уходит в default-handler."""
    import asyncio
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    def _handler(loop, context):
        exc = context.get('exception')
        if isinstance(exc, (ConnectionResetError, BrokenPipeError)):
            return
        loop.default_exception_handler(context)
    loop.set_exception_handler(_handler)


# --- SEC-01/R-014: централизованный loopback + Origin guard для mutating API ---

MUTATING_METHODS = {'POST', 'PUT', 'PATCH', 'DELETE'}


class GuardRejected(Exception):
    """Отказ origin/host guard: .code (origin_required/origin_rejected/host_rejected/cross_site_rejected/client_rejected), .status."""

    def __init__(self, message, code, status=403):
        super().__init__(message)
        self.code = code
        self.status = status


def check_local_browser_request(request: Request, require_origin=True):
    """Loopback + Origin guard для mutating API (единая точка в api/shared.py; main.py подключает middleware).

    WRITE (require_origin=True): Origin обязателен и должен быть loopback http; Host — loopback; клиент — loopback;
    Sec-Fetch-Site: cross-site отклоняется. Без Origin запрос проходит только когда require_origin=False (READ).
    """
    origin = request.headers.get('origin')
    if not origin and require_origin:
        raise GuardRejected('Для изменяющих операций требуется заголовок Origin.', 'origin_required')
    if origin:
        try:
            parsed = urlparse(origin)
            host = parsed.hostname
        except (ValueError, TypeError):
            raise GuardRejected('Некорректный Origin.', 'origin_rejected')
        try:
            origin_ip = ipaddress.ip_address(host) if host else None
        except ValueError:
            origin_ip = None
        allowed_name = host in ('localhost', '127.0.0.1', '::1')
        allowed_ip = bool(origin_ip and origin_ip.is_loopback)
        if parsed.scheme != 'http' or not (allowed_name or allowed_ip):
            raise GuardRejected('Операция доступна только из локального браузера.', 'origin_rejected')
    host_header = request.headers.get('host', '')
    try:
        request_host = urlparse('//' + host_header).hostname
        host_ip = ipaddress.ip_address(request_host) if request_host else None
    except ValueError:
        host_ip = None
    if not (request_host in ('localhost', '127.0.0.1', '::1') or (host_ip and host_ip.is_loopback)):
        raise GuardRejected('Host header не является локальным интерфейсом.', 'host_rejected')
    fetch_site = request.headers.get('sec-fetch-site', '').lower()
    if fetch_site == 'cross-site':
        raise GuardRejected('Cross-site запрос отклонён.', 'cross_site_rejected')
    client_host = request.client.host if request.client else ''
    try:
        client_loopback = ipaddress.ip_address(client_host).is_loopback
    except ValueError:
        client_loopback = client_host == 'localhost'
    if not client_loopback and client_host != 'testclient':
        raise GuardRejected('Запрос должен поступать с локального компьютера.', 'client_rejected')


async def local_origin_guard(request: Request, call_next):
    """Guard-middleware (подключается в main.py): все mutating /api/* — check_local_browser_request(require_origin=True) + аудит в LOG (с redaction)."""
    if request.method in MUTATING_METHODS and request.url.path.startswith('/api/'):
        try:
            check_local_browser_request(request, require_origin=True)
        except GuardRejected as e:
            log('API guard: %s %s отклонён (%s)' % (request.method, request.url.path, e.code), 'WARNING')
            return JSONResponse({'success': False, 'error': str(e), 'code': e.code}, status_code=e.status)
        log('API audit: %s %s origin=%s client=%s' % (
            request.method, request.url.path,
            request.headers.get('origin', '-'),
            request.client.host if request.client else '-',
        ), 'AUDIT')
    return await call_next(request)


def _iter_api_routes(routes):
    """Рекурсивно разворачивает маршруты, включая NiceGUI _IncludedRouter (original_router) и Mount (.routes)."""
    for route in routes:
        original = getattr(route, 'original_router', None)
        if original is not None and hasattr(original, 'routes'):
            yield from _iter_api_routes(original.routes)
            continue
        sub = getattr(route, 'routes', None)
        if sub and not getattr(route, 'path', None):
            yield from _iter_api_routes(sub)
            continue
        yield route


def audit_mutating_routes(app):
    """Карта доверия (SEC-01): все mutating REST-маршруты /api/* и их guard."""
    routes = []
    root = getattr(app, 'router', app)
    for route in _iter_api_routes(getattr(root, 'routes', getattr(app, 'routes', []))):
        methods = getattr(route, 'methods', None) or set()
        mutating = sorted(methods & MUTATING_METHODS)
        path = getattr(route, 'path', '')
        if not mutating or not path.startswith('/api/'):
            continue
        if path.startswith('/api/plugins/'):
            guard = 'plugin-router dependency (validate_local_browser_origin) + global middleware (require_origin)'
        elif path.startswith('/api/updates/'):
            guard = 'routes_updates _check_local_browser_request + global middleware (require_origin)'
        else:
            guard = 'global middleware local_origin_guard (require_origin=True)'
        routes.append({'path': path, 'methods': mutating, 'guard': guard})
    return {
        'mutating_api': routes,
        'count': len(routes),
        'guard': {
            'middleware': 'api.shared.local_origin_guard (wired in main.py)',
            'require_origin': True,
            'loopback_only': True,
            'ssrf': 'guards.validate_url — link-local/metadata/multicast/reserved и private/loopback без allowlist отклоняются',
            'redaction': 'api.shared.redact_text применяется в log() и audit-записях; секреты — только OS credential store (Windows Credential Manager / keyring)',
        },
    }


def human(n):
    if n < 1024:
        return str(n) + ' B'
    if n < 1048576:
        return str(round(n / 1024, 1)) + ' KB'
    return str(round(n / 1048576, 1)) + ' MB'


def load_cfg():
    if os.path.exists(CONFIG):
        try:
            with open(CONFIG, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return {'ollama_url': 'http://localhost:11434'}


# --- Реестр AI-движка (один на процесс, используется агентными и provider-роутерами) ---

engine_obj = None
lock = threading.Lock()


def get_engine():
    global engine_obj
    with lock:
        if engine_obj is not None:
            return engine_obj
        try:
            if 'agent_engine' in sys.modules:
                importlib.reload(sys.modules['agent_engine'])
            else:
                import agent_engine  # noqa: F401 (sys.modules side effect)
            engine_obj = sys.modules['agent_engine'].AgentEngine(load_cfg(), log_callback=log)
            log('Engine loaded', 'SUCCESS')
        except Exception as e:
            log('Engine error: ' + str(e), 'ERROR')
        return engine_obj


def rebuild_engine():
    """Пересобрать движок после смены конфигурации провайдеров."""
    global engine_obj
    with lock:
        if engine_obj is not None:
            try:
                importlib.reload(sys.modules['agent_engine'])
                engine_obj = sys.modules['agent_engine'].AgentEngine(load_cfg(), log_callback=log)
            except Exception as e:
                log('Engine rebuild error: ' + str(e), 'ERROR')
