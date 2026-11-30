"""lane32 R-073 (LOC-01b) — llama.cpp провайдер (GGUF напрямую, горячая смена).

Управление внешним `llama-server` (или in-process llama-cpp-python не используем —
внешний процесс, как второй локальный движок рядом с Ollama):
- start/stop/status — subprocess llama-server -m <gguf> --port 8090 (8080 занят backend)
- health — GET <base>/v1/models (OpenAI-compatible, SSRF-guard validate_url)
- chat — POST <base>/v1/chat/completions
- VRAM-учёт через ResourceGovernor (core.providers_profile.admit_local_model / release_claim),
  n_gpu_layers: auto = full GPU offload если VRAM хватает, иначе CPU (0)
- hot-swap модели — llama-server не меняет модель без рестарта, поэтому stop+start (fail-closed)
- регистрация модели в core.model_registry как provider='llamacpp', kind='local', file={path, sha256, size_gb}

Read-only к остальному проекту; инъекции popen_factory/http_post для тестов.
Модуль stdlib-only на import (providers_profile/model_registry — lazy import внутри методов).
"""

import hashlib
import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request

DEFAULT_PORT = 8090  # 8080 занят backend drmAIcu
DEFAULT_BASE = 'http://127.0.0.1:%d/v1' % DEFAULT_PORT
DEFAULT_BINARY = 'llama-server'


def binary_available():
    """Внешний llama-server в PATH (решение владельца 30.11.2026: встроенный llama.cpp делаем, §12.5 R-073)."""
    import shutil
    return bool(shutil.which(DEFAULT_BINARY))


def embedded_available():
    """In-process llama-cpp-python установлен (lazy-probe, без импорта тяжёлого модуля)."""
    import importlib.util
    try:
        return importlib.util.find_spec('llama_cpp') is not None
    except (ImportError, ValueError):
        return False


def engine_modes():
    """Доступные режимы движка llama.cpp: {'external_server': bool, 'embedded': bool}."""
    return {'external_server': binary_available(), 'embedded': embedded_available()}
VRAM_RESERVE_GB = 1.0
START_WAIT_SEC = 20.0
START_POLL_SEC = 0.5


class LlamaCppError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _sha256_file(path):
    h = hashlib.sha256()
    try:
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b''):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _assert_local_url(url):
    """llamacpp — локальный провайдер: только loopback/private/link-local (иначе SSRF на внешний ресурс)."""
    import ipaddress
    from urllib.parse import urlparse
    from guards import validate_url
    ok, why = validate_url(url)
    if not ok:
        raise LlamaCppError('url_rejected', 'URL отклонён SSRF-gate: %s (%s)' % (url, why))
    host = (urlparse(str(url)).hostname or '').strip('[]')
    if host in ('localhost',):
        return
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        raise LlamaCppError('url_rejected', 'llamacpp — только локальный хост (не IP-литерал/домен): %s' % host)
    if not (ip.is_loopback or ip.is_private or ip.is_link_local):
        raise LlamaCppError('url_rejected', 'llamacpp — только loopback/private/link-local, отклонён: %s' % host)


def _http_json(method, url, payload=None, timeout=5.0, http_request=None):
    """HTTP JSON (stdlib). SSRF-guard: validate_url + local-only для llamacpp. http_request — инъекция для тестов."""
    _assert_local_url(url)
    data = None
    headers = {'Accept': 'application/json'}
    if payload is not None:
        data = json.dumps(payload).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = http_request or urllib.request.urlopen
    with opener(req, timeout=float(timeout)) as resp:
        raw = resp.read(4 * 1024 * 1024)
    return json.loads(raw.decode('utf-8', 'replace') or '{}')


class LlamaCppProvider:
    """Управление llama-server + OpenAI-compatible клиент. Все внешние вызовы — через инъекции."""

    def __init__(self, config=None, base_url=None, data_dir=None, popen_factory=None,
                 http_request=None, port=None):
        cfg = config if isinstance(config, dict) else {}
        self.base_url = str(base_url or cfg.get('llamacpp_url') or DEFAULT_BASE).rstrip('/')
        self.port = int(port or cfg.get('llamacpp_port') or DEFAULT_PORT)
        if not base_url and not cfg.get('llamacpp_url'):
            self.base_url = ('http://127.0.0.1:%d/v1' % self.port)
        self.binary = str(cfg.get('llamacpp_binary') or DEFAULT_BINARY)
        self.models_dir = os.path.abspath(data_dir or os.path.join('data', 'models'))
        self._popen = popen_factory or subprocess.Popen
        self._http = http_request
        self._lock = threading.RLock()
        self._proc = None
        self._model_path = None
        self._claim_id = None
        self._started_at = None

    # ------------------------------------------------------------- health / models

    def health(self, timeout=2.0):
        """GET <base>/models -> {'ok', 'models': [...], 'latency_ms'}; fail-closed."""
        t0 = time.perf_counter()
        try:
            data = _http_json('GET', self.base_url + '/models', timeout=timeout, http_request=self._http)
            models = [str(m.get('id', '')) for m in (data.get('data') or []) if m.get('id')]
            return {'ok': True, 'models': models, 'latency_ms': int((time.perf_counter() - t0) * 1000)}
        except Exception as e:
            return {'ok': False, 'models': [], 'error': '%s: %s' % (type(e).__name__, str(e)[:120]),
                    'latency_ms': int((time.perf_counter() - t0) * 1000)}

    def list_models(self, timeout=3.0):
        h = self.health(timeout=timeout)
        if not h['ok']:
            raise LlamaCppError('server_down', h.get('error') or 'llama-server не отвечает')
        return h['models']

    def status(self):
        with self._lock:
            running = self._proc is not None and self._proc.poll() is None
            h = self.health()
            return {
                'provider': 'llamacpp',
                'base_url': self.base_url,
                'port': self.port,
                'running': running,
                'pid': self._proc.pid if running else None,
                'model': os.path.basename(self._model_path) if self._model_path else None,
                'model_path': self._model_path,
                'claim_id': self._claim_id,
                'started_at': self._started_at,
                'health': h,
            }

    # ------------------------------------------------------------- VRAM / n_gpu_layers

    def _vram_free_gb(self):
        try:
            from core.providers_profile import resource_view
            return float((resource_view() or {}).get('vram_free_gb') or 0.0)
        except Exception:
            return None

    def _resolve_n_gpu_layers(self, model_path, n_gpu_layers):
        if n_gpu_layers not in (None, 'auto'):
            try:
                return max(0, int(n_gpu_layers))
            except (TypeError, ValueError):
                raise LlamaCppError('bad_param', 'n_gpu_layers должен быть int или "auto"')
        size_gb = 0.0
        try:
            size_gb = os.path.getsize(model_path) / (1024.0 ** 3)
        except OSError:
            pass
        free = self._vram_free_gb()
        if free is None or size_gb <= 0:
            return 999  # нет данных о VRAM — full offload (пусть llama-server сам решит)
        return 999 if size_gb + VRAM_RESERVE_GB <= free else 0

    # ------------------------------------------------------------- start / stop / hot-swap

    def start(self, model_path, n_gpu_layers='auto', ctx_size=None, port=None, extra_args=None, wait_sec=START_WAIT_SEC):
        """Запуск llama-server. Fail-closed: модель не найдена / порт занят / VRAM claim отклонён."""
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                raise LlamaCppError('already_running', 'llama-server уже запущен (pid %s)' % self._proc.pid)
            path = os.path.abspath(str(model_path or ''))
            if not path or not os.path.isfile(path):
                raise LlamaCppError('model_not_found', 'GGUF-файл не найден: %s' % model_path)
            if not path.lower().endswith('.gguf'):
                raise LlamaCppError('not_gguf', 'ожидается .gguf файл: %s' % path)
            if port is not None and int(port) != self.port:  # явная смена порта — перестраиваем base_url
                self.port = int(port)
                self.base_url = 'http://127.0.0.1:%d/v1' % self.port
            port = self.port
            ngl = self._resolve_n_gpu_layers(path, n_gpu_layers)
            size_gb = os.path.getsize(path) / (1024.0 ** 3)

            from core.providers_profile import admit_local_model
            claim = admit_local_model('router', size_gb, model=os.path.basename(path))
            if not claim.get('ok'):
                raise LlamaCppError('vram_exhausted', 'VRAM claim отклонён: %s' % claim.get('reason'))
            self._claim_id = claim.get('claim_id')

            args = [self.binary, '-m', path, '--port', str(port), '-ngl', str(ngl)]
            if ctx_size:
                args += ['-c', str(int(ctx_size))]
            for a in (extra_args or []):
                args.append(str(a))
            try:
                proc = self._popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception as e:
                self._release_claim()
                raise LlamaCppError('spawn_failed', 'не удалось запустить %s: %s' % (self.binary, str(e)[:120]))
            self._proc = proc
            self._model_path = path
            self._started_at = time.time()

            deadline = time.time() + float(wait_sec)
            healthy = False
            while time.time() < deadline:
                if proc.poll() is not None:
                    break
                if self.health(timeout=1.0)['ok']:
                    healthy = True
                    break
                time.sleep(START_POLL_SEC)
            if not healthy:
                self.stop()
                raise LlamaCppError('health_timeout', 'llama-server не ответил на /v1/models за %s сек' % wait_sec)

            self._register_model(path, size_gb)
            return {'ok': True, 'pid': proc.pid, 'model': os.path.basename(path), 'port': port,
                    'n_gpu_layers': ngl, 'vram_gb': round(size_gb, 2), 'claim_id': self._claim_id}

    def stop(self):
        with self._lock:
            proc, self._proc = self._proc, None
            model, self._model_path = self._model_path, None
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            self._release_claim()
            self._started_at = None
            return {'ok': True, 'stopped': True, 'model': os.path.basename(model) if model else None}

    def hot_swap(self, model_path, **kwargs):
        """Смена модели: llama-server не умеет менять модель на лету — честный stop+start (fail-closed)."""
        with self._lock:
            was_running = self._proc is not None and self._proc.poll() is None
        if not was_running:
            return self.start(model_path, **kwargs)
        old = self.status().get('model')
        self.stop()
        res = self.start(model_path, **kwargs)
        res['hot_swap'] = True
        res['restarted'] = True
        res['previous_model'] = old
        return res

    def _release_claim(self):
        cid, self._claim_id = self._claim_id, None
        if cid:
            try:
                from core.providers_profile import release_claim
                release_claim(cid)
            except Exception:
                pass

    def _register_model(self, path, size_gb):
        try:
            from core import model_registry
            reg = model_registry.get_registry()
            reg.upsert('llamacpp', os.path.basename(path), size_gb=round(size_gb, 2),
                       kind='local', source='llamacpp',
                       file={'path': path.replace(os.sep, '/'), 'sha256': _sha256_file(path),
                             'size_gb': round(size_gb, 2)})
        except Exception:
            pass

    # ------------------------------------------------------------- chat (OpenAI-compatible)

    def chat(self, messages, model=None, temperature=0.3, max_tokens=None, timeout=60.0):
        """POST <base>/v1/chat/completions -> {'ok', 'content', 'model', 'usage'}; fail-closed."""
        if not isinstance(messages, list) or not messages:
            raise LlamaCppError('bad_param', 'messages должен быть непустым списком')
        if not model:
            models = self.list_models()
            if not models:
                raise LlamaCppError('no_model', 'на сервере нет загруженной модели')
            model = models[0]
        payload = {'model': model, 'messages': messages, 'temperature': float(temperature)}
        if max_tokens:
            payload['max_tokens'] = int(max_tokens)
        try:
            data = _http_json('POST', self.base_url + '/chat/completions', payload=payload,
                              timeout=timeout, http_request=self._http)
        except LlamaCppError:
            raise
        except Exception as e:
            raise LlamaCppError('request_failed', '%s: %s' % (type(e).__name__, str(e)[:120]))
        try:
            content = data['choices'][0]['message']['content']
        except (KeyError, IndexError, TypeError):
            raise LlamaCppError('bad_response', 'нет choices[0].message.content в ответе')
        return {'ok': True, 'content': content, 'model': data.get('model') or model,
                'usage': data.get('usage') or {}}


def default_provider(config=None, **kwargs):
    return LlamaCppProvider(config=config, **kwargs)
