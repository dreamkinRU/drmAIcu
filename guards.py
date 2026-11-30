"""UI-free security guards: защита критичных файлов и SSRF-гейт для исходящих URL.

Модуль не тянет nicegui/fastapi — импортируется и панелью (main.py), и тестами.
"""
import ipaddress
import json
import os
import socket
import stat
from urllib.parse import urlparse

CRIT_FILES = {'main.py', 'patch_engine.py', 'agent_engine.py', 'guards.py', 'settings.json', 'config.json', 'agents.json', 'pipelines.json', 'launcher.bat', 'sync.bat', 'package.json', 'package-lock.json', 'vite.config.js', 'tsconfig.json', 'index.html', 'README.md', '.project-important.json', '.project-history.json', 'patch_manifest.json'}
CRIT_DIRS = ('src/', 'patch/', 'docs/', 'tests/', 'core/', 'plugins/', 'data/plugins/')

CRIT_FILES_LOWER = {f.lower() for f in CRIT_FILES}
CRIT_DIRS_LOWER = tuple(d.lower() for d in CRIT_DIRS)

MD_EXT = '.md'

STORAGE_SCHEMA_VERSION = 1


def is_link_or_reparse(path):
    """True — сам path является symlink/reparse point (lstat, без следования ссылке)."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    return bool(getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400))


def storage_envelope(owner, data, schema_version=STORAGE_SCHEMA_VERSION):
    """STORAGE_CONTRACT-обёртка: owner + schema_version + data."""
    return {'owner': str(owner), 'schema_version': int(schema_version), 'data': data}


def atomic_write_json(path, payload):
    """Атомарная запись JSON по STORAGE_CONTRACT §2/§3: tmp (O_EXCL|O_NOFOLLOW) -> flush -> fsync -> os.replace -> fsync dir.

    Fail closed: target или tmp, являющиеся symlink/reparse point, отклоняются — перезапись чужого файла исключена.
    """
    path = str(path)
    if is_link_or_reparse(path):
        raise ValueError('target is symlink/reparse point: %s' % path)
    directory = os.path.dirname(os.path.abspath(path)) or '.'
    os.makedirs(directory, exist_ok=True)
    tmp = path + '.tmp'
    attempt = 0
    fd = None
    candidate = None
    while True:
        candidate = tmp if attempt == 0 else '%s.%02d' % (tmp, attempt)
        if is_link_or_reparse(candidate):
            raise ValueError('temp file is symlink/reparse point: %s' % candidate)
        try:
            fd = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0), 0o600)
            break
        except FileExistsError:
            attempt += 1
            if attempt > 100:
                raise
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(candidate, path)
    except BaseException:
        try:
            os.unlink(candidate)
        except OSError:
            pass
        raise
    try:
        dfd = os.open(directory, os.O_RDONLY | getattr(os, 'O_BINARY', 0))
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def load_json_storage(path, expected_schema=STORAGE_SCHEMA_VERSION):
    """Fail-closed чтение JSON-storage по STORAGE_CONTRACT §2/§5.

    -> {'state': OK|MISSING|CORRUPT|UNKNOWN_SCHEMA, 'data': ..., 'error': ...}.
    Legacy-файл без schema_version читается как OK (миграция при записи); неизвестная schema_version — fail closed, данные не возвращаются и файл не перезаписывается.
    """
    if not os.path.exists(path):
        return {'state': 'MISSING', 'data': None, 'error': ''}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            raw = json.load(f)
    except Exception as e:
        return {'state': 'CORRUPT', 'data': None, 'error': str(e)}
    if not isinstance(raw, dict):
        return {'state': 'CORRUPT', 'data': None, 'error': 'not a JSON object'}
    version = raw.get('schema_version')
    if version is None:
        return {'state': 'OK', 'data': raw, 'error': '', 'legacy': True}
    if version != expected_schema:
        return {'state': 'UNKNOWN_SCHEMA', 'data': None,
                'error': 'unknown schema_version %r (expected %r) — fail closed, no downgrade' % (version, expected_schema)}
    return {'state': 'OK', 'data': raw.get('data'), 'error': ''}


def storage_write_guard(path, expected_schema=STORAGE_SCHEMA_VERSION):
    """Fail-closed guard перед записью: существующий файл с unknown schema_version запрещает перезапись (no downgrade). -> error str или None."""
    if not os.path.exists(path) or is_link_or_reparse(path):
        return None
    res = load_json_storage(path, expected_schema)
    if res['state'] == 'UNKNOWN_SCHEMA':
        return res['error']
    return None


def is_critical_rel(rel):
    """True — rel-путь указывает на критичный файл/каталог проекта.

    Сравнение case-insensitive: файловая система Windows не различает регистр,
    поэтому 'MAIN.PY' и 'settings.JSON' — те же критичные цели.
    """
    if not rel:
        return False
    norm = str(rel).replace('\\', '/')
    if os.path.basename(norm).lower() in CRIT_FILES_LOWER:
        return True
    return norm.lower().startswith(CRIT_DIRS_LOWER)


def is_doc_rel(name):
    """True — путь разрешён для маршрута /api/md (чтение/запись Markdown).

    Разрешены только *.md в корне проекта и в docs/. Исходники, конфиги и
    прочие файлы через MD-маршрут недоступны.
    """
    if not name:
        return False
    norm = str(name).replace('\\', '/')
    parts = norm.split('/')
    if any(q == '' for q in parts):
        return False
    if any(q in ('.', '..') for q in parts):
        return False
    if not parts[-1].lower().endswith(MD_EXT):
        return False
    return len(parts) == 1 or parts[0] == 'docs'


# lane46 R-147 (issue #194): deny-by-default guard для unknown permissions.
def unknown_permission_guard(permission):
    """-> str ошибки или None. Unknown permission -> deny (трактуется как CRITICAL, нужен confirmation)."""
    from core.plugins.permissions import is_known_permission
    if not is_known_permission(permission):
        return 'unknown permission denied by default (CRITICAL): %r' % (permission,)
    return None


def validate_url(url, allowed_hosts=None):
    """SSRF-gate для исходящих HTTP-запросов. Возвращает (ok, reason).

    Правила:
    - схема только http/https, хост обязателен, без user:pass@;
    - ссылка-литерал или резолв: запрещены link-local/metadata
      (169.254.0.0/16, fe80::/10 — в т.ч. 169.254.169.254), multicast,
      reserved и unspecified-адреса;
    - если задан allowed_hosts — хост обязан входить в allow-лист, а
      резолвиться во внешние (публичные) адреса: секретные запросы не
      должны уходить на loopback/внутренние сети.
    """
    raw = str(url or '').strip()
    try:
        parts = urlparse(raw)
    except ValueError:
        return False, 'URL не распознан'
    if parts.scheme not in ('http', 'https'):
        return False, f'схема {parts.scheme!r} не разрешена — только http/https'
    host = (parts.hostname or '').lower()
    if not host:
        return False, 'URL без хоста'
    if parts.username is not None or parts.password is not None:
        return False, 'URL с логином/паролем запрещён'
    try:
        port = parts.port
        if port is not None and not (0 < port < 65536):
            return False, f'некорректный порт {parts.port}'
    except ValueError:
        return False, 'некорректный порт'
    if allowed_hosts is not None and host not in {h.lower() for h in allowed_hosts}:
        return False, f'хост {host} не входит в allow-лист провайдера'

    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    addresses = []
    if literal is not None:
        addresses.append((literal, None))
    else:
        try:
            addr_infos = socket.getaddrinfo(host, None)
        except OSError:
            return False, f'хост {host} не резолвится'
        for info in addr_infos:
            try:
                ip = ipaddress.ip_address(str(info[4][0]).split('%')[0])
            except ValueError:
                return False, f'не удалось разобрать адрес {info[4][0]}'
            addresses.append((ip, None))

    for ip, _ in addresses:
        if ip.is_link_local:
            return False, f'{ip} — link-local/metadata адрес запрещён'
        if ip.is_multicast or ip.is_unspecified:
            return False, f'{ip} — зарезервированный адрес запрещён'
        if ip.is_loopback or ip.is_private:
            if allowed_hosts is not None:
                return False, f'{ip} — внутренний адрес запрещён для внешнего провайдера'
            continue
        if ip.is_reserved:
            return False, f'{ip} — зарезервированный адрес запрещён'
    return True, ''
