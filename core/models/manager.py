# -*- coding: utf-8 -*-
"""core.models.manager — lane28 MODEL-MGMT (issue #158): R-095 (LOCAL-01) Local Model Manager.

Скачивание локальных моделей (GGUF) через huggingface_hub (lazy-import) с прогрессом и отменой,
кэш `data/models/cache/`, удаление, импорт в Ollama (`POST /api/create`, Modelfile `FROM <file>`).

- Persistence: `data/models/manager.json` — envelope STORAGE_CONTRACT §8.1
  (owner 'core/models/manager', schema_version=1, atomic_write_json, fail closed на unknown schema —
  файл НЕ перезаписывается). Runtime в .gitignore, в git — только data/models/README.md + fixtures.
- Jobs: фоновые потоки; прогресс (bytes_done/bytes_total) пишется в state не чаще 1 раза в 0.5 с;
  отмена — threading.Event между chunk'ами (partial .tmp удаляется); после restart jobs
  'queued'/'downloading' помечаются 'interrupted'.
- Регистрация: по завершении скачивания — `core.model_registry.upsert(provider='llamacpp',
  model='<repo_id>/<filename>', kind='local', source='manager', file={path, sha256, repo_id, revision})`;
  при delete — `remove`. Импорт в Ollama — `upsert(provider='ollama', model=<name>, source='manager')`.
- Безопасность: HF-токен — ТОЛЬКО в Authorization-заголовке исходящего запроса (и в HfApi при резолве
  default-файла), никогда не в state/логи/obs (SEC-02). Все исходящие URL — `guards.validate_url`,
  каждый redirect-hop валидируется (SSRF). Скачивание — только по явному mutating-действию
  (origin-guard на REST-слое, SEC-01).

Модуль stdlib-only на import (huggingface_hub — lazy внутри `_resolve_hf_url`/`_default_gguf`).
"""
import hashlib
import os
import re
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

from guards import atomic_write_json, load_json_storage, storage_envelope, storage_write_guard, validate_url
from core import obs

MANAGER_SCHEMA_VERSION = 1
MANAGER_OWNER = 'core/models/manager'

# R-095: GGUF-файлы llama.cpp регистрируются в model_registry под этим provider (kind=local — см. EXTRA_LOCAL_KINDS)
MANAGER_PROVIDER = 'llamacpp'

DEFAULT_CHUNK_BYTES = 1024 * 1024
_PROGRESS_SAVE_INTERVAL_SEC = 0.5
_REPO_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*$')
_FILE_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_./-]*$')


class _Cancelled(Exception):
    pass


def _now_iso():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def validate_repo_id(repo_id):
    """HF repo_id: `org/name`, без путей/пробелов."""
    rid = str(repo_id or '').strip()
    if not _REPO_RE.match(rid):
        return False, 'repo_id должен быть вида "org/name" (a-z 0-9 . _ -), получено %r' % repo_id
    if '..' in rid:
        return False, 'repo_id не должен содержать ".."'
    return True, rid


def validate_filename(filename):
    """GGUF filename: относительный путь без `..`, бэкслэшей и абсолютных путей, суффикс .gguf."""
    fn = str(filename or '').strip()
    if not fn:
        return False, 'filename пустой'
    if fn.startswith('/') or '\\' in fn or '..' in fn.split('/') or ':' in fn:
        return False, 'filename небезопасный путь: %r' % filename
    if not _FILE_RE.match(fn):
        return False, 'filename содержит недопустимые символы: %r' % filename
    if not fn.lower().endswith('.gguf'):
        return False, 'ожидается GGUF-файл (*.gguf), получено %r' % filename
    return True, fn


def _cache_relpath(repo_id, filename):
    return os.path.join(repo_id.replace('/', os.sep), filename)


class _ValidatingRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Каждый redirect-hop валидируется guards.validate_url (SSRF: без link-local/metadata/reserved)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        ok, why = validate_url(newurl)
        if not ok:
            raise urllib.error.URLError('redirect отклонён SSRF-guard: %s (%s)' % (newurl, why))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener():
    return urllib.request.build_opener(_ValidatingRedirectHandler)


def _resolve_hf_url(repo_id, filename, revision=None):
    """URL файла на HF CDN через huggingface_hub (lazy). Без huggingface_hub — явная ошибка."""
    try:
        from huggingface_hub import hf_hub_url
    except Exception as e:
        raise RuntimeError('huggingface_hub не установлен (pip install huggingface_hub): %s' % type(e).__name__) from e
    return hf_hub_url(repo_id=repo_id, filename=filename, revision=revision or 'main')


def _default_gguf(repo_id, revision=None, token=None):
    """Первый *.gguf в репо (для filename=None). Токен — только в HfApi, не логируется."""
    try:
        from huggingface_hub import HfApi
    except Exception as e:
        raise RuntimeError('huggingface_hub не установлен; укажите filename явно: %s' % type(e).__name__) from e
    files = HfApi(token=token or None).list_repo_files(repo_id=repo_id, revision=revision or 'main')
    ggufs = sorted(f for f in files if str(f).lower().endswith('.gguf'))
    if not ggufs:
        raise RuntimeError('в репо %s нет *.gguf файлов' % repo_id)
    return ggufs[0]


def _hf_fetch(url, tmp_path, headers=None, progress_cb=None, cancel_ev=None, chunk=DEFAULT_CHUNK_BYTES, timeout=60.0):
    """Скачивание url → tmp_path chunk'ами с прогрессом и отменой. Возвращает {bytes,total,sha256}."""
    ok, why = validate_url(url)
    if not ok:
        raise RuntimeError('URL отклонён SSRF-guard: %s' % why)
    req = urllib.request.Request(url, headers={'Accept': '*/*', **(headers or {})})
    done = 0
    total = None
    h = hashlib.sha256()
    with _opener().open(req, timeout=timeout) as resp:
        try:
            total = int(resp.headers.get('Content-Length') or 0) or None
        except (TypeError, ValueError):
            total = None
        with open(tmp_path, 'wb') as f:
            while True:
                if cancel_ev is not None and cancel_ev.is_set():
                    raise _Cancelled()
                b = resp.read(chunk)
                if not b:
                    break
                f.write(b)
                h.update(b)
                done += len(b)
                if progress_cb:
                    progress_cb(done, total)
    return {'bytes': done, 'total': total, 'sha256': h.hexdigest()}


def _ollama_create(base_url, name, gguf_abs_path, progress_cb=None, cancel_ev=None, timeout=120.0):
    """Импорт GGUF в Ollama: POST /api/create (stream), Modelfile `FROM <abs path>`. Локальный URL — validate_url."""
    ok, why = validate_url(base_url)
    if not ok:
        raise RuntimeError('URL отклонён SSRF-guard: %s' % why)
    import json as _json
    body = _json.dumps({'name': name, 'modelfile': 'FROM %s\n' % gguf_abs_path, 'stream': True}).encode('utf-8')
    req = urllib.request.Request(base_url.rstrip('/') + '/api/create', data=body,
                                 headers={'Content-Type': 'application/json'})
    done_lines = 0
    with _opener().open(req, timeout=timeout) as resp:
        while True:
            if cancel_ev is not None and cancel_ev.is_set():
                raise _Cancelled()
            line = resp.readline()
            if not line:
                break
            done_lines += 1
            if progress_cb:
                progress_cb(done_lines, None)
            try:
                obj = _json.loads(line.decode('utf-8', 'replace') or '{}')
            except ValueError:
                continue
            if obj.get('error'):
                raise RuntimeError('ollama /api/create: %s' % obs._redact(str(obj['error'])[:200]))
    return {'lines': done_lines}


class LocalModelManager:
    """Кэш GGUF + jobs (download/import) + интеграция с model_registry. Fail closed на unknown schema state."""

    def __init__(self, data_dir, download_fn=None, create_fn=None):
        self.data_dir = os.path.abspath(data_dir)
        self.cache_dir = os.path.join(self.data_dir, 'cache')
        self.state_path = os.path.join(self.data_dir, 'manager.json')
        os.makedirs(self.cache_dir, exist_ok=True)
        self._lock = threading.RLock()
        self._jobs = {}
        self._files = {}
        self._cancels = {}
        self._seq = 0
        self._load_error = ''
        self._download_fn = download_fn
        self._create_fn = create_fn
        self._load()
        with self._lock:
            changed = False
            for j in self._jobs.values():
                if j.get('status') in ('queued', 'downloading'):
                    j['status'] = 'interrupted'
                    j['error'] = 'interrupted by restart'
                    j['finished_at'] = _now_iso()
                    changed = True
            if changed:
                self._save()

    # ---------------------------------------------------------- persistence

    def _load(self):
        res = load_json_storage(self.state_path, MANAGER_SCHEMA_VERSION)
        if res['state'] == 'OK' and isinstance(res['data'], dict):
            jobs = res['data'].get('jobs')
            files = res['data'].get('files')
            if isinstance(jobs, dict):
                self._jobs = {str(k): dict(v) for k, v in jobs.items() if isinstance(v, dict)}
            if isinstance(files, dict):
                self._files = {str(k): dict(v) for k, v in files.items() if isinstance(v, dict)}
            self._load_error = ''
        elif res['state'] == 'MISSING':
            self._load_error = ''
        else:
            self._load_error = '%s: %s' % (res['state'], res.get('error', ''))

    def _save(self):
        guard_err = storage_write_guard(self.state_path, MANAGER_SCHEMA_VERSION)
        if guard_err:
            self._load_error = (self._load_error + ' | ' if self._load_error else '') + guard_err
            return False
        payload = storage_envelope(MANAGER_OWNER, {'jobs': self._jobs, 'files': self._files}, MANAGER_SCHEMA_VERSION)
        atomic_write_json(self.state_path, payload)
        return True

    # ---------------------------------------------------------- jobs

    def _new_job(self, kind, repo_id=None, filename=None, name=None, revision=None):
        with self._lock:
            self._seq += 1
            jid = 'job-%d-%d' % (self._seq, int(time.time()))
            job = {'id': jid, 'kind': kind, 'repo_id': repo_id, 'filename': filename, 'name': name,
                   'revision': revision or 'main', 'status': 'queued', 'progress': 0.0,
                   'bytes_done': 0, 'bytes_total': None, 'started_at': _now_iso(), 'finished_at': None,
                   'error': '', 'path': None, 'size_gb': None, 'sha256': None}
            self._jobs[jid] = job
            self._cancels[jid] = threading.Event()
            self._save()
            return dict(job)

    def _update_job(self, jid, **patch):
        with self._lock:
            job = self._jobs.get(jid)
            if job is None:
                return None
            job.update(patch)
            if patch.get('bytes_total'):
                job['progress'] = round(min(1.0, job.get('bytes_done', 0) / float(job['bytes_total'])), 4)
            elif 'bytes_done' in patch:
                bt = job.get('bytes_total')
                job['progress'] = round(min(1.0, job['bytes_done'] / float(bt)), 4) if bt else job.get('progress', 0.0)
            return dict(job)

    def _save_throttled(self, jid, force=False):
        now = time.time()
        with self._lock:
            job = self._jobs.get(jid)
            if job is None:
                return
            last = getattr(self, '_last_save_ts', {})
            if force or now - last.get(jid, 0) >= _PROGRESS_SAVE_INTERVAL_SEC:
                last[jid] = now
                self._save()

    def start_download(self, repo_id, filename=None, revision=None, token=None, download_fn=None):
        """R-095: старт job скачивания GGUF. Только по явному вызову (REST mutating + origin-guard).

        token — HF token (gated repos): ТОЛЬКО в Authorization-заголовке, никогда не сохраняется.
        Возвращает {'ok', 'job', 'error'} (job — без токена)."""
        ok, rid = validate_repo_id(repo_id)
        if not ok:
            return {'ok': False, 'error': rid}
        fn = filename
        if fn:
            ok, fn = validate_filename(fn)
            if not ok:
                return {'ok': False, 'error': fn}
        job = self._new_job('download', repo_id=rid, filename=fn, revision=revision)
        t = threading.Thread(target=self._run_download, args=(job['id'], rid, fn, revision, token, download_fn),
                             daemon=True, name='model-dl-%s' % job['id'])
        t.start()
        return {'ok': True, 'job': self.get_job(job['id'])}

    def start_import_ollama(self, name, repo_id, filename, base_url, revision=None):
        """R-095: импорт скачанного GGUF в Ollama (POST /api/create). base_url — локальный, validate_url."""
        ok, rid = validate_repo_id(repo_id)
        if not ok:
            return {'ok': False, 'error': rid}
        ok, fn = validate_filename(filename)
        if not ok:
            return {'ok': False, 'error': fn}
        nm = str(name or '').strip()
        if not nm or ':' in nm or '/' in nm or '\\' in nm:
            return {'ok': False, 'error': 'некорректное имя модели ollama: %r' % name}
        ok, why = validate_url(base_url)
        if not ok:
            return {'ok': False, 'error': 'URL отклонён SSRF-guard: %s' % why}
        job = self._new_job('import-ollama', repo_id=rid, filename=fn, name=nm, revision=revision)
        t = threading.Thread(target=self._run_import, args=(job['id'], nm, rid, fn, base_url), daemon=True,
                             name='model-import-%s' % job['id'])
        t.start()
        return {'ok': True, 'job': self.get_job(job['id'])}

    def _run_download(self, jid, repo_id, filename, revision, token, download_fn):
        cancel_ev = self._cancels.get(jid)
        try:
            if not filename:
                filename = _default_gguf(repo_id, revision, token)
                ok, filename = validate_filename(filename)
                if not ok:
                    raise RuntimeError(filename)
                self._update_job(jid, filename=filename)
            url = _resolve_hf_url(repo_id, filename, revision)
            dest_rel = _cache_relpath(repo_id, filename)
            dest = os.path.join(self.cache_dir, dest_rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            tmp = dest + '.tmp'
            self._update_job(jid, status='downloading', path=dest_rel)
            headers = {'Authorization': 'Bearer %s' % token} if token else None
            fetch = download_fn or self._download_fn or _hf_fetch

            def _progress(done, total):
                self._update_job(jid, bytes_done=done, bytes_total=total)
                self._save_throttled(jid)

            self._save_throttled(jid, force=True)
            res = fetch(url, tmp, headers=headers, progress_cb=_progress, cancel_ev=cancel_ev)
            os.replace(tmp, dest)
            size_gb = round(os.path.getsize(dest) / 1073741824.0, 2)
            job = self._update_job(jid, status='done', bytes_done=res['bytes'], bytes_total=res['total'] or res['bytes'],
                                    sha256=res['sha256'], size_gb=size_gb, progress=1.0, finished_at=_now_iso())
            self._save_throttled(jid, force=True)
            key = '%s/%s' % (repo_id, filename)
            with self._lock:
                self._files[key] = {'repo_id': repo_id, 'filename': filename, 'path': dest_rel,
                                    'size_gb': size_gb, 'sha256': res['sha256'], 'revision': revision or 'main',
                                    'added_at': _now_iso()}
                self._save()
            try:
                from core import model_registry as mr
                from core.providers_profile import guess_quant
                mr.get_registry().upsert(MANAGER_PROVIDER, key, size_gb=size_gb, quant=guess_quant(filename),
                                         source='manager', kind='local',
                                         file={'path': dest_rel, 'sha256': res['sha256'], 'repo_id': repo_id,
                                               'revision': revision or 'main', 'backend': 'llama.cpp'})
            except Exception:
                pass
            try:
                obs.emit('models.manager.download', 'done %s (%s GB, sha256=%s)' % (key, size_gb, res['sha256'][:12]),
                         level='info', provider=MANAGER_PROVIDER, model=key, size_gb=size_gb)
                obs.inc('models.manager.downloads', provider=MANAGER_PROVIDER)
                obs.gauge('models.manager.bytes_downloaded', res['bytes'])
            except Exception:
                pass
            return job
        except _Cancelled:
            self._cleanup_tmp(jid, repo_id, filename)
            self._update_job(jid, status='cancelled', finished_at=_now_iso(), error='cancelled by user')
            self._save_throttled(jid, force=True)
            try:
                obs.emit('models.manager.cancel', 'cancelled %s' % jid, level='info', job=jid)
                obs.inc('models.manager.cancels')
            except Exception:
                pass
        except Exception as e:
            self._cleanup_tmp(jid, repo_id, filename)
            err = obs._redact('%s: %s' % (type(e).__name__, str(e)[:200]))
            self._update_job(jid, status='error', finished_at=_now_iso(), error=err)
            self._save_throttled(jid, force=True)
            try:
                obs.emit('models.manager.error', 'job %s: %s' % (jid, err), level='warning', job=jid)
            except Exception:
                pass
        return self.get_job(jid)

    def _run_import(self, jid, name, repo_id, filename, base_url):
        cancel_ev = self._cancels.get(jid)
        try:
            key = '%s/%s' % (repo_id, filename)
            with self._lock:
                finfo = self._files.get(key)
            if not finfo:
                raise RuntimeError('файл не в кэше: %s (сначала скачайте)' % key)
            gguf_abs = os.path.join(self.cache_dir, finfo['path'])
            if not os.path.isfile(gguf_abs):
                raise RuntimeError('файл отсутствует на диске: %s' % finfo['path'])
            self._update_job(jid, status='downloading', path=finfo['path'])
            create = self._create_fn or _ollama_create

            def _progress(lines, total):
                self._update_job(jid, bytes_done=lines, bytes_total=total)
                self._save_throttled(jid)

            create(base_url, name, gguf_abs, progress_cb=_progress, cancel_ev=cancel_ev)
            self._update_job(jid, status='done', progress=1.0, finished_at=_now_iso(), path=finfo['path'])
            self._save_throttled(jid, force=True)
            try:
                from core import model_registry as mr
                mr.get_registry().upsert('ollama', name, size_gb=finfo.get('size_gb'), source='manager')
            except Exception:
                pass
            try:
                obs.emit('models.manager.import', 'ollama import %s from %s' % (name, key), level='info',
                         provider='ollama', model=name)
                obs.inc('models.manager.imports')
            except Exception:
                pass
        except _Cancelled:
            self._update_job(jid, status='cancelled', finished_at=_now_iso(), error='cancelled by user')
            self._save_throttled(jid, force=True)
            try:
                obs.inc('models.manager.cancels')
            except Exception:
                pass
        except Exception as e:
            err = obs._redact('%s: %s' % (type(e).__name__, str(e)[:200]))
            self._update_job(jid, status='error', finished_at=_now_iso(), error=err)
            self._save_throttled(jid, force=True)
            try:
                obs.emit('models.manager.error', 'job %s: %s' % (jid, err), level='warning', job=jid)
            except Exception:
                pass
        return self.get_job(jid)

    def _cleanup_tmp(self, jid, repo_id, filename):
        if not repo_id or not filename:
            return
        tmp = os.path.join(self.cache_dir, _cache_relpath(repo_id, filename)) + '.tmp'
        try:
            if os.path.isfile(tmp):
                os.remove(tmp)
        except OSError:
            pass

    def cancel(self, job_id):
        jid = str(job_id or '')
        with self._lock:
            job = self._jobs.get(jid)
            ev = self._cancels.get(jid)
        if job is None:
            return {'ok': False, 'error': 'job not found: %r' % job_id}
        if ev is not None:
            ev.set()
        if job.get('status') == 'queued':
            self._update_job(jid, status='cancelled', finished_at=_now_iso(), error='cancelled by user')
            self._save()
        return {'ok': True, 'job': self.get_job(jid)}

    def delete(self, repo_id, filename):
        """Удалить GGUF из кэша + запись files + registry (llamacpp). Только по явному действию."""
        ok, rid = validate_repo_id(repo_id)
        if not ok:
            return {'ok': False, 'error': rid}
        ok, fn = validate_filename(filename)
        if not ok:
            return {'ok': False, 'error': fn}
        key = '%s/%s' % (rid, fn)
        removed = False
        with self._lock:
            finfo = self._files.pop(key, None)
            if finfo:
                removed = True
            for suffix in ('', '.tmp'):
                p = os.path.join(self.cache_dir, _cache_relpath(rid, fn)) + suffix
                try:
                    if os.path.isfile(p):
                        os.remove(p)
                        removed = True
                except OSError:
                    pass
            self._save()
        try:
            from core import model_registry as mr
            mr.get_registry().remove(MANAGER_PROVIDER, key)
        except Exception:
            pass
        try:
            obs.emit('models.manager.delete', 'delete %s' % key, level='info', provider=MANAGER_PROVIDER, model=key)
            obs.inc('models.manager.deletes')
        except Exception:
            pass
        return {'ok': True, 'removed': removed, 'key': key}

    # ---------------------------------------------------------- read-only views

    def get_job(self, job_id):
        with self._lock:
            job = self._jobs.get(str(job_id or ''))
            return dict(job) if job else None

    def list_jobs(self, limit=100):
        with self._lock:
            jobs = [dict(j) for j in self._jobs.values()]
        jobs.sort(key=lambda j: j.get('started_at') or '', reverse=True)
        return jobs[:max(1, int(limit))]

    def list_cache(self):
        with self._lock:
            files = [dict(v) for v in self._files.values()]
        files.sort(key=lambda f: (f.get('repo_id') or '', f.get('filename') or ''))
        partials = []
        for root, _dirs, names in os.walk(self.cache_dir):
            for n in names:
                if n.endswith('.tmp'):
                    p = os.path.join(root, n)
                    try:
                        partials.append({'path': os.path.relpath(p, self.cache_dir),
                                         'size_gb': round(os.path.getsize(p) / 1073741824.0, 2)})
                    except OSError:
                        pass
        return {'files': files, 'partials': partials,
                'total_gb': round(sum(float(f.get('size_gb') or 0) for f in files), 2)}

    def stats(self):
        with self._lock:
            jobs = list(self._jobs.values())
            by_status = {}
            for j in jobs:
                by_status[j.get('status') or ''] = by_status.get(j.get('status') or '', 0) + 1
            return {'jobs': len(jobs), 'by_status': by_status,
                    'files': len(self._files),
                    'cache_gb': round(sum(float(f.get('size_gb') or 0) for f in self._files.values()), 2),
                    'cache_dir': self.cache_dir, 'load_error': self._load_error, 'path': self.state_path}


_manager = None
_manager_lock = threading.Lock()
_data_dir = None


def _default_base():
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def default_data_dir():
    base = _data_dir or _default_base()
    return os.path.join(base, 'data', 'models')


def configure(data_dir=None):
    """Тесты/стартап: задать data dir и сбросить singleton."""
    global _data_dir, _manager
    with _manager_lock:
        _data_dir = os.path.abspath(data_dir) if data_dir else None
        _manager = None
        return default_data_dir()


def get_manager():
    global _manager
    with _manager_lock:
        if _manager is None:
            _manager = LocalModelManager(default_data_dir())
        return _manager


def set_manager(m):
    global _manager
    with _manager_lock:
        _manager = m
        return _manager


def reset():
    """Сброс singleton (tests)."""
    global _manager
    with _manager_lock:
        _manager = None
