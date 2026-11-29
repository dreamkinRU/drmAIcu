# -*- coding: utf-8 -*-
"""core.voice.local_models — lane27 OFFLINE-VOICE (issue #157, §9.1 R-107/R-108): загрузка/кэш локальных voice-моделей.

Модели живут в data/voice/models/ (gitignored, НЕ коммитятся): asr/<file>/ (HF-snapshot faster-whisper, нужен model.bin),
tts/<file>.onnx (+ <file>.onnx.json), wakeword/<file>.onnx. Каталог — data/voice/models.json (в git, read-only здесь).
Скачивание — опционально, с прогрессом: ASR через huggingface_hub.snapshot_download (lazy import, repo_id из каталога),
TTS/wakeword — по URL из каталога через HTTP с SSRF-gate guards.validate_url (только публичный http/https,
loopback/private/link-local/metadata отклоняются). Прогресс — progress_snapshot() (kind:id → state/bytes/total).
stdlib-only на import; huggingface_hub/urllib — lazy. В тестах — инъекция hf_snapshot/http_get, без сети.
"""
import os
import shutil
import threading
import time

from . import store as _store

KINDS = ('asr', 'tts', 'wakeword')
LOCAL_PROVIDER_PREFIX = 'local:'


class LocalModelError(Exception):
    """Ошибка загрузки/поиска локальной модели: .code (unknown_model/bad_kind/bad_name/url_rejected/huggingface_hub_missing/download_failed)."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _base(base_dir=None):
    return base_dir or _store.VOICE_DIR


def models_root(base_dir=None):
    """Корень кэша моделей: data/voice/models/ (gitignored)."""
    return os.path.join(_base(base_dir), 'models')


def _safe_name(name):
    s = str(name or '').strip()
    if not s or s in ('.', '..') or '/' in s or '\\' in s or '\x00' in s:
        raise LocalModelError('bad_name', 'некорректное имя модели: %r' % (name,))
    return s


def catalog_entries(kind, base_dir=None):
    """Записи каталога data/voice/models.json для kind — список dict {id, kind, ...поля записи}."""
    if str(kind) not in KINDS:
        raise LocalModelError('bad_kind', 'неизвестный kind модели: %r (ожидается %s)' % (kind, list(KINDS)))
    catalog = _store.load_catalog(base_dir)
    out = []
    if kind == 'asr':
        for tier, info in ((catalog.get('asr') or {}).get('tiers') or {}).items():
            info = info or {}
            out.append({'id': str(tier), 'kind': 'asr', 'model': info.get('model', ''),
                        'repo': info.get('repo', ''), 'vram_gb': info.get('vram_gb'),
                        'file': info.get('file') or info.get('model') or str(tier)})
    elif kind == 'tts':
        for v in (catalog.get('tts') or {}).get('voices') or []:
            v = v or {}
            out.append({'id': str(v.get('id', '')), 'kind': 'tts', 'language': v.get('language', ''),
                        'quality': v.get('quality', ''), 'file': v.get('file') or v.get('id', ''),
                        'url': v.get('url', ''), 'config_url': v.get('config_url', '')})
    else:
        for name, info in ((catalog.get('wakeword') or {}).get('models') or {}).items():
            info = info or {}
            out.append({'id': str(name), 'kind': 'wakeword', 'file': info.get('file') or (str(name) + '.onnx'),
                        'url': info.get('url', '')})
    return [e for e in out if e.get('id')]


def find_entry(kind, id, base_dir=None):
    """Запись каталога по (kind, id) или None."""
    for e in catalog_entries(kind, base_dir):
        if e['id'] == str(id or ''):
            return e
    return None


def local_path(kind, id, base_dir=None):
    """Абсолютный путь модели в data/voice/models/<kind>/<file> (asr — каталог snapshot, tts/wakeword — файл)."""
    entry = find_entry(kind, id, base_dir)
    if entry is None:
        raise LocalModelError('unknown_model', 'модель не в каталоге models.json: %s/%s' % (kind, id))
    rel = os.path.join('models', str(kind), _safe_name(entry.get('file') or entry['id']))
    return os.path.join(_base(base_dir), rel)


def is_installed(kind, id, base_dir=None):
    """Установлена ли модель локально: asr — каталог с model.bin; tts/wakeword — файл существует."""
    try:
        path = local_path(kind, id, base_dir)
    except LocalModelError:
        return False
    if kind == 'asr':
        return os.path.isdir(path) and os.path.isfile(os.path.join(path, 'model.bin'))
    return os.path.isfile(path)


def path_size(path):
    """Размер файла/каталога в байтах (для каталога — сумма файлов, walk с защитой)."""
    try:
        if os.path.isfile(path):
            return os.path.getsize(path)
        total = 0
        for root, _dirs, files in os.walk(path):
            for fn in files:
                try:
                    total += os.path.getsize(os.path.join(root, fn))
                except OSError:
                    pass
        return total
    except OSError:
        return 0


def list_models(base_dir=None):
    """Каталог + installed/bytes/path для всех моделей (read-only, без сети)."""
    rows = []
    for kind in KINDS:
        for e in catalog_entries(kind, base_dir):
            try:
                path = local_path(kind, e['id'], base_dir)
                installed = is_installed(kind, e['id'], base_dir)
                size = path_size(path) if installed else 0
                rel = os.path.relpath(path, _base(base_dir)).replace(os.sep, '/')
            except LocalModelError:
                installed, size, rel = False, 0, ''
            row = dict(e)
            row['installed'] = installed
            row['bytes'] = size
            row['path'] = rel
            rows.append(row)
    return rows


_PROGRESS = {}
_PL_LOCK = threading.RLock()


def _progress_set(key, state, **fields):
    with _PL_LOCK:
        row = _PROGRESS.get(key) or {}
        row['state'] = state
        row.update(fields)
        row['updated_at'] = time.time()
        _PROGRESS[key] = row


def progress_snapshot():
    """Текущий прогресс скачиваний: {'<kind>:<id>': {state, bytes, total, error?, updated_at}}."""
    with _PL_LOCK:
        return {k: dict(v) for k, v in _PROGRESS.items()}


def hub_available():
    """huggingface_hub доступен (lazy-probe, без сети)."""
    try:
        import huggingface_hub  # noqa: F401
        return {'available': True, 'detail': 'huggingface_hub %s' % getattr(huggingface_hub, '__version__', '?')}
    except Exception as e:
        return {'available': False, 'detail': 'huggingface_hub не установлен (pip install huggingface_hub): %s' % str(e)[:120]}


def _url_ok(url):
    """SSRF-gate для скачивания моделей: validate_url (схема/host/link-local/metadata/reserved) + явный запрет
    loopback/private (validate_url без allow-списка их пропускает — как asr._cloud_url_ok)."""
    from guards import validate_url
    ok, why = validate_url(url)
    if not ok:
        return False, why
    import ipaddress
    from urllib.parse import urlparse
    host = (urlparse(str(url)).hostname or '').lower()
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return True, ''
    if ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return False, 'URL скачивания модели не должен быть loopback/private: %s' % ip
    return True, ''


def _default_http_get(url, dest, timeout=120.0, progress=None):
    """HTTP GET url → dest (SSRF-gate _url_ok: только публичный http/https). Возвращает кол-во байт."""
    ok, why = _url_ok(url)
    if not ok:
        raise LocalModelError('url_rejected', 'URL отклонён SSRF-gate: %s (%s)' % (url, why))
    import urllib.request
    req = urllib.request.Request(str(url), headers={'User-Agent': 'drmAIcu-local-models/1.0'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        total = None
        try:
            total = int(r.headers.get('Content-Length') or 0) or None
        except (TypeError, ValueError):
            total = None
        done = 0
        with open(dest, 'wb') as f:
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if progress is not None:
                    progress(done, total)
    return done


def _download_asr(entry, path, hf_snapshot=None, progress_cb=None):
    """ASR: HF-snapshot (repo_id из каталога) → path (каталог с model.bin). Атомарно: .part → rename."""
    repo = str(entry.get('model') or '')
    if not repo:
        raise LocalModelError('bad_catalog', 'у asr-записи нет model (repo_id) в каталоге')
    if hf_snapshot is None:
        try:
            from huggingface_hub import snapshot_download as hf_snapshot
        except Exception as e:
            raise LocalModelError('huggingface_hub_missing',
                                  'huggingface_hub не установлен (pip install huggingface_hub): %s' % str(e)[:120])
    os.makedirs(os.path.dirname(path), exist_ok=True)
    part = path + '.part'
    if os.path.isdir(part):
        shutil.rmtree(part, ignore_errors=True)
    if progress_cb is not None:
        progress_cb(0, None)
    hf_snapshot(repo_id=repo, local_dir=part)
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    os.rename(part, path)


def _download_files(urls, path, http_get=None, progress_cb=None):
    """TTS/wakeword: скачать url → path (и config_url → path + '.json'). Каждый файл — через .part → os.replace."""
    getter = http_get or _default_http_get
    os.makedirs(os.path.dirname(path), exist_ok=True)
    for url in urls:
        if not url:
            continue
        dest = path if url == urls[0] else path + '.json'
        part = dest + '.part'
        done = getter(url, part, progress=progress_cb)
        os.replace(part, dest)
        if progress_cb is not None and os.path.isfile(dest):
            progress_cb(done, done)


def download(kind, id, base_dir=None, hf_snapshot=None, http_get=None, progress_cb=None):
    """Скачать модель (kind, id) из каталога в data/voice/models/. Опционально, с прогрессом.

    Возвращает {'success': True, 'downloaded'/'already_installed', 'installed', 'backend', 'path', 'bytes'}
    или {'success': False, 'code': ...} — без raise (API-friendly)."""
    kind = str(kind or '')
    mid = str(id or '')
    key = '%s:%s' % (kind, mid)
    if kind not in KINDS:
        return {'success': False, 'code': 'bad_kind', 'kind': kind, 'id': mid,
                'error': 'неизвестный kind: %r (ожидается %s)' % (kind, list(KINDS))}
    try:
        entry = find_entry(kind, mid, base_dir)
        if entry is None:
            return {'success': False, 'code': 'unknown_model', 'kind': kind, 'id': mid,
                    'error': 'модель не в каталоге models.json: %s/%s' % (kind, mid)}
        path = local_path(kind, mid, base_dir)
    except LocalModelError as e:
        return {'success': False, 'code': e.code, 'kind': kind, 'id': mid, 'error': e.message}
    if is_installed(kind, mid, base_dir):
        return {'success': True, 'kind': kind, 'id': mid, 'already_installed': True, 'downloaded': False,
                'installed': True, 'path': os.path.relpath(path, _base(base_dir)).replace(os.sep, '/'), 'bytes': path_size(path)}
    _progress_set(key, 'downloading', file=entry.get('file', ''), model=entry.get('model', ''))
    try:
        if kind == 'asr':
            _download_asr(entry, path, hf_snapshot=hf_snapshot, progress_cb=progress_cb)
            backend = 'huggingface_hub'
        else:
            urls = [entry.get('url', '')]
            if kind == 'tts' and entry.get('config_url'):
                urls.append(entry['config_url'])
            for u in urls:
                if u:
                    ok, why = _url_ok(u)
                    if not ok:
                        raise LocalModelError('url_rejected', 'URL отклонён SSRF-gate: %s (%s)' % (u, why))
            _download_files(urls, path, http_get=http_get, progress_cb=progress_cb)
            backend = 'https'
    except LocalModelError as e:
        _progress_set(key, 'error', error=e.message)
        return {'success': False, 'code': e.code, 'kind': kind, 'id': mid, 'error': e.message}
    except Exception as e:
        _progress_set(key, 'error', error=str(e)[:200])
        return {'success': False, 'code': 'download_failed', 'kind': kind, 'id': mid, 'error': str(e)[:200]}
    installed = is_installed(kind, mid, base_dir)
    size = path_size(path) if installed else 0
    _progress_set(key, 'done', bytes=size, total=size)
    if progress_cb is not None:
        progress_cb(size, size)
    return {'success': True, 'kind': kind, 'id': mid, 'downloaded': True, 'already_installed': False,
            'installed': installed, 'backend': backend, 'path': os.path.relpath(path, _base(base_dir)).replace(os.sep, '/'),
            'bytes': size}


def remove(kind, id, base_dir=None):
    """Удалить модель из кэша data/voice/models/ (cache management; не вызывается из REST в lane27)."""
    try:
        path = local_path(kind, id, base_dir)
    except LocalModelError as e:
        return {'success': False, 'code': e.code, 'error': e.message}
    with _PL_LOCK:
        _PROGRESS.pop('%s:%s' % (kind, id), None)
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    elif os.path.isfile(path):
        os.remove(path)
    for suffix in ('.json',):
        extra = path + suffix
        if os.path.isfile(extra):
            os.remove(extra)
    return {'success': True, 'removed': True, 'kind': kind, 'id': id}
