# -*- coding: utf-8 -*-
"""core.mcp.transports — MCP-03 (R-044): stdio + SSE + streamable HTTP transports.

launch/stop/health, изоляция секретов (минимальный env дочернего процесса + резолв секретов из OS env без логирования),
redaction в логах (api.shared.redact_text через obs), SSRF-gate: любой URL MCP-сервера проходит guards.validate_url,
а для удалённых (sse/streamable) дополнительно требуется loopback (local-first). Malformed-ответы → McpTransportError, ядро не падает.
"""
import ipaddress
import json
import os
import queue
import re
import subprocess
import threading
import time
from urllib.parse import urlparse

from guards import validate_url

MCP_PROTOCOL_VERSION = '2024-11-05'
DEFAULT_TIMEOUT = 30.0
ENV_KEY_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
BASE_ENV_ALLOWLIST = {
    'PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT', 'NUMBER_OF_PROCESSORS',
    'PROCESSOR_ARCHITECTURE', 'PROCESSOR_LEVEL', 'HOME', 'USERPROFILE', 'APPDATA',
    'LOCALAPPDATA', 'TEMP', 'TMP', 'LANG', 'LC_ALL', 'TZ',
}


class McpTransportError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def validate_mcp_url(url, allowed_hosts=None):
    """SSRF-gate для URL удалённого MCP-сервера (sse/streamable): guards.validate_url + только loopback (local-first); при наличии allowed_hosts — хост обязан быть в allowlist. -> (ok, reason)."""
    ok, why = validate_url(url)
    if not ok:
        return False, why
    try:
        parts = urlparse(str(url).strip())
    except ValueError:
        return False, 'URL не распознан'
    host = (parts.hostname or '').lower()
    if not host:
        return False, 'URL без хоста'
    try:
        literal = ipaddress.ip_address(host)
        addresses = [literal]
    except ValueError:
        import socket
        try:
            addresses = [ipaddress.ip_address(str(i[4][0]).split('%')[0]) for i in socket.getaddrinfo(host, None)]
        except OSError:
            return False, 'хост %s не резолвится' % host
    if not addresses:
        return False, 'хост %s не резолвится' % host
    try:
        from core import privacy as _privacy
        _privacy_on = bool(_privacy.is_enabled())
    except Exception:
        _privacy_on = False
    for ip in addresses:
        if not ip.is_loopback:
            if _privacy_on:
                return False, '%s — privacy_mode=ON: внешний MCP-вызов запрещён fail-closed (R-099, lane29 issue #159)' % ip
            return False, '%s — не loopback (local-first: SSE/streamable только loopback)' % ip
    if allowed_hosts:
        allowed = {str(h).strip().lower() for h in allowed_hosts if str(h).strip()}
        if allowed and host not in allowed:
            return False, 'хост %s не в allowlist allowed_hosts' % host
    return True, ''


def base_child_env(os_env=None):
    """Минимальный env дочернего MCP-процесса: только allowlist системных переменных (изоляция секретов)."""
    src = os_env if os_env is not None else os.environ
    return {k: src[k] for k in BASE_ENV_ALLOWLIST if k in src}


class StdioTransport:
    """stdio transport: newline-delimited JSON-RPC поверх pipes дочернего процесса (MCP stdio spec)."""

    kind = 'stdio'

    def __init__(self, command, args=None, env=None, cwd=None, timeout=DEFAULT_TIMEOUT):
        if not command or not isinstance(command, str):
            raise McpTransportError('invalid_config', 'stdio server: command обязателен')
        self.command = command
        self.args = [str(a) for a in (args or [])]
        self.env = env if env is not None else base_child_env()
        self.cwd = cwd
        self.timeout = timeout
        self.proc = None
        self._qid = 0
        self._lock = threading.Lock()
        self._queue = queue.Queue()
        self._stderr_tail = []
        self.malformed_count = 0
        self._reader = None
        self._err_reader = None

    def start(self):
        if self.proc is not None:
            return
        try:
            self.proc = subprocess.Popen(
                [self.command] + self.args,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=self.env, cwd=self.cwd,
                text=True, encoding='utf-8', errors='replace', bufsize=1,
                start_new_session=(os.name != 'nt'),
            )
        except OSError as e:
            raise McpTransportError('launch_failed', 'не удалось запустить MCP-server: %s' % str(e)[:200])
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._err_reader = threading.Thread(target=self._err_loop, daemon=True)
        self._reader.start()
        self._err_reader.start()

    def _read_loop(self):
        try:
            for line in self.proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    self.malformed_count += 1
                    continue
                self._queue.put(msg)
        except (ValueError, OSError):
            pass
        finally:
            self._queue.put({'__closed__': True})

    def _err_loop(self):
        try:
            for line in self.proc.stderr:
                self._stderr_tail.append(line.rstrip('\n'))
                if len(self._stderr_tail) > 50:
                    self._stderr_tail.pop(0)
        except (ValueError, OSError):
            pass

    def stderr_tail(self, redact=True):
        from api.shared import redact_text
        tail = list(self._stderr_tail)
        if redact:
            tail = [redact_text(x) for x in tail]
        return tail

    def request(self, method, params=None, timeout=None):
        if self.proc is None:
            raise McpTransportError('not_started', 'transport не запущен')
        with self._lock:
            self._qid += 1
            mid = self._qid
        payload = {'jsonrpc': '2.0', 'id': mid, 'method': method}
        if params is not None:
            payload['params'] = params
        try:
            self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + '\n')
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError) as e:
            raise McpTransportError('transport_closed', 'stdin закрыт: %s' % str(e)[:120])
        deadline = time.monotonic() + (timeout or self.timeout)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise McpTransportError('timeout', 'таймаут ответа MCP-server на %s (%.1fs)' % (method, timeout or self.timeout))
            try:
                msg = self._queue.get(timeout=remaining)
            except queue.Empty:
                raise McpTransportError('timeout', 'таймаут ответа MCP-server на %s' % method)
            if isinstance(msg, dict) and msg.get('__closed__'):
                raise McpTransportError('transport_closed', 'MCP-server закрыл stdout (code=%s)' % self.proc.poll())
            if not isinstance(msg, dict) or msg.get('id') != mid:
                continue
            if 'error' in msg and msg['error'] is not None:
                err = msg['error']
                raise McpTransportError('rpc_error', str(err.get('message', err))[:300])
            return msg.get('result')

    def notify(self, method, params=None):
        if self.proc is None:
            return
        payload = {'jsonrpc': '2.0', 'method': method}
        if params is not None:
            payload['params'] = params
        try:
            self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + '\n')
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError):
            pass

    def close(self):
        proc = self.proc
        self.proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except OSError:
                pass


class HttpTransport:
    """SSE / streamable HTTP transport (loopback-only URL): POST JSON-RPC, ответ JSON или SSE (data: {...})."""

    def __init__(self, url, kind='streamable', timeout=DEFAULT_TIMEOUT, headers=None, allowed_hosts=None):
        if kind not in ('sse', 'streamable'):
            raise McpTransportError('invalid_config', 'http transport: kind должен быть sse|streamable')
        ok, why = validate_mcp_url(url, allowed_hosts=allowed_hosts)
        if not ok:
            raise McpTransportError('url_rejected', 'URL MCP-сервера отклонён: %s' % why)
        self.url = str(url).strip()
        self.kind = kind
        self.timeout = timeout
        self.headers = {str(k): str(v) for k, v in (headers or {}).items()}
        self._qid = 0
        self._lock = threading.Lock()
        self.malformed_count = 0
        self._started = False

    def start(self):
        self._started = True

    def request(self, method, params=None, timeout=None):
        import requests
        if not self._started:
            raise McpTransportError('not_started', 'transport не запущен')
        with self._lock:
            self._qid += 1
            mid = self._qid
        payload = {'jsonrpc': '2.0', 'id': mid, 'method': method}
        if params is not None:
            payload['params'] = params
        try:
            req_headers = {'Accept': 'application/json, text/event-stream',
                           'Content-Type': 'application/json'}
            req_headers.update(self.headers)
            r = requests.post(self.url, json=payload, timeout=timeout or self.timeout,
                              headers=req_headers)
        except requests.RequestException as e:
            raise McpTransportError('transport_closed', 'HTTP ошибка: %s' % str(e)[:200])
        if r.status_code >= 400:
            raise McpTransportError('http_error', 'HTTP %d от MCP-сервера' % r.status_code)
        ctype = (r.headers.get('content-type') or '').lower()
        if 'text/event-stream' in ctype:
            result = self._parse_sse(r.text, mid)
        else:
            try:
                msg = r.json()
            except ValueError:
                self.malformed_count += 1
                raise McpTransportError('malformed_response', 'ответ не JSON (content-type %s)' % ctype[:60])
            if isinstance(msg, list):
                msg = next((m for m in msg if isinstance(m, dict) and m.get('id') == mid), None)
            if not isinstance(msg, dict):
                self.malformed_count += 1
                raise McpTransportError('malformed_response', 'нет JSON-RPC сообщения с id=%s' % mid)
            if 'error' in msg and msg['error'] is not None:
                raise McpTransportError('rpc_error', str(msg['error'].get('message', msg['error']))[:300])
            return msg.get('result')
        if result is None:
            self.malformed_count += 1
            raise McpTransportError('malformed_response', 'в SSE-потоке нет сообщения с id=%s' % mid)
        if isinstance(result, dict) and result.get('error'):
            raise McpTransportError('rpc_error', str(result['error'].get('message', result['error']))[:300])
        return result.get('result') if isinstance(result, dict) else result

    def _parse_sse(self, body, mid):
        for block in body.split('\n\n'):
            data_lines = [ln[5:].strip() for ln in block.split('\n') if ln.startswith('data:')]
            for data in data_lines:
                if not data:
                    continue
                try:
                    msg = json.loads(data)
                except ValueError:
                    self.malformed_count += 1
                    continue
                if isinstance(msg, dict) and msg.get('id') == mid:
                    return msg
        return None

    def notify(self, method, params=None):
        pass

    def close(self):
        self._started = False


def make_transport(cfg):
    """Фабрика transport по конфигу сервера: {'transport': 'stdio', command, args, env, cwd} | {'transport': 'sse'|'streamable', 'url'}."""
    kind = str(cfg.get('transport') or 'stdio').lower()
    timeout = float(cfg.get('timeout_sec') or DEFAULT_TIMEOUT)
    if kind == 'stdio':
        return StdioTransport(cfg.get('command'), args=cfg.get('args'), env=cfg.get('_resolved_env'), cwd=cfg.get('cwd'), timeout=timeout)
    return HttpTransport(cfg.get('url'), kind=kind, timeout=timeout,
                         headers=cfg.get('_resolved_headers'), allowed_hosts=cfg.get('allowed_hosts'))


def health(transport, timeout=5.0):
    """health-check: JSON-RPC ping → {'ok': True, 'latency_ms': int} или McpTransportError."""
    t0 = time.perf_counter()
    transport.request('ping', timeout=timeout)
    return {'ok': True, 'latency_ms': int((time.perf_counter() - t0) * 1000)}
