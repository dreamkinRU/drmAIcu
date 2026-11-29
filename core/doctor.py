# -*- coding: utf-8 -*-
"""core.doctor — R-127 · OPS-01 (lane33, issue #163): строго read-only диагностика окружения.

Проверки: python, node, git, ollama (бинарник + HTTP GET /api/tags), порты 8080/5173,
права на запись в data/ (os.access — без создания файлов), размер dist/, свободное место на диске,
git-репозиторий (ветка + грязные файлы), зависимости (fastapi/requests), версия приложения (version.py).

Отчёт: overall ok/warn/error + по каждой проверке {id, name, status, detail, recommendation}.
Без mutating-действий: только чтение (os.stat/os.access/listdir/walk, socket connect, HTTP GET,
subprocess с флагами --version). Цель R-127: на чистой машине первый ответ ≤15 мин — весь doctor
ограничен таймаутами (subprocess ≤5 с, HTTP ≤2 с, socket ≤0.5 с), бюджет — TIME_BUDGET_MS.

REST: read-only GET /api/doctor (api/routes_doctor.py, регистрация в api/__init__.py).
CLI: python -m core.doctor [--base DIR] [--json]. Exit code: 0 при overall ok/warn, 1 при error.
"""
import argparse
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone

STATUS_OK = 'ok'
STATUS_WARN = 'warn'
STATUS_ERROR = 'error'
STATUSES = (STATUS_OK, STATUS_WARN, STATUS_ERROR)

CHECK_IDS = (
    'python', 'node', 'git', 'ollama', 'port_8080', 'port_5173',
    'data_writable', 'dist', 'disk_free', 'git_repo', 'deps', 'app_version',
)

TIME_BUDGET_MS = 15 * 60 * 1000
_SUBPROC_TIMEOUT = 5
_HTTP_TIMEOUT = 2.0
_SOCK_TIMEOUT = 0.5
_DIST_WALK_CAP = 50000

DEFAULT_OLLAMA_URL = 'http://localhost:11434'


def _default_base():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _human(n):
    n = float(n)
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if n < 1024 or unit == 'TB':
            return ('%d %s' % (n, unit)) if unit == 'B' else ('%.1f %s' % (n, unit))
        n /= 1024
    return '%.1f TB' % n


def _check(cid, name, status, detail, recommendation=''):
    if status not in STATUSES:
        raise ValueError('bad status: %r' % status)
    return {'id': cid, 'name': name, 'status': status,
            'detail': str(detail), 'recommendation': str(recommendation or '')}


def _run_version(cmd, timeout=_SUBPROC_TIMEOUT):
    """subprocess без shell, только read-only команды (--version и т.п.). None — команда недоступна."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if r.returncode == 0:
            return (r.stdout or r.stderr or '').strip().splitlines()[0].strip()
    except Exception:
        pass
    return None


def _http_get_json(url, timeout=_HTTP_TIMEOUT):
    """Read-only HTTP GET (urllib, stdlib). None — сервер не ответил."""
    import urllib.request
    import urllib.error
    try:
        req = urllib.request.Request(url, headers={'Accept': 'application/json'})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode('utf-8', 'replace') or '{}')
    except Exception:
        pass
    return None


def _ollama_url(base):
    """URL из settings.json (read-only); содержимое конфига (ключи) в отчёт не попадает."""
    try:
        with open(os.path.join(base, 'settings.json'), 'r', encoding='utf-8') as f:
            cfg = json.load(f)
        url = cfg.get('ollama_url')
        if isinstance(url, str) and url.startswith('http://'):
            return url.rstrip('/')
    except Exception:
        pass
    return DEFAULT_OLLAMA_URL


def _port_open(port):
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=_SOCK_TIMEOUT):
            return True
    except Exception:
        return False


def check_python(base=None):
    v = sys.version_info
    detail = 'Python %d.%d.%d (%s)' % (v.major, v.minor, v.micro, sys.executable)
    if v >= (3, 12):
        return _check('python', 'Python', STATUS_OK, detail)
    if v >= (3, 10):
        return _check('python', 'Python', STATUS_WARN, detail,
                      'Рекомендуется Python 3.12+ (см. docs/OPERATIONS.md §1): pip install -r requirements.txt.')
    return _check('python', 'Python', STATUS_ERROR, detail,
                  'Установите Python 3.12+ и добавьте в PATH (docs/OPERATIONS.md §1).')


def check_node(base=None):
    path = shutil.which('node')
    if not path:
        return _check('node', 'Node.js', STATUS_ERROR, 'node не найден в PATH',
                      'Установите Node.js 22 (LTS) и добавьте в PATH (docs/OPERATIONS.md §1); затем npm ci.')
    ver = _run_version(['node', '--version']) or ''
    m = re.search(r'v(\d+)', ver)
    major = int(m.group(1)) if m else 0
    detail = 'Node.js %s (%s)' % (ver or '?', path)
    if major >= 20:
        return _check('node', 'Node.js', STATUS_OK, detail)
    if major >= 18:
        return _check('node', 'Node.js', STATUS_WARN, detail,
                      'Рекомендуется Node.js 22 (LTS) — возможны несовместимости сборки Vite.')
    return _check('node', 'Node.js', STATUS_ERROR, detail,
                  'Node.js слишком старый — установите Node.js 22 (LTS).')


def check_git(base=None):
    path = shutil.which('git')
    if not path:
        return _check('git', 'Git', STATUS_ERROR, 'git не найден в PATH',
                      'Установите Git CLI и добавьте в PATH; для Mega — git config --global --add safe.directory <путь> (docs/OPERATIONS.md §1).')
    ver = _run_version(['git', '--version']) or ''
    return _check('git', 'Git', STATUS_OK, '%s (%s)' % (ver or 'установлен', path))


def check_ollama(base):
    binary = shutil.which('ollama')
    tags = _http_get_json(_ollama_url(base) + '/api/tags')
    if tags is not None:
        models = tags.get('models') or []
        return _check('ollama', 'Ollama (локальный LLM)', STATUS_OK,
                      'сервер онлайн (%s), моделей загружено/доступно: %d' % (_ollama_url(base), len(models)))
    if binary:
        return _check('ollama', 'Ollama (локальный LLM)', STATUS_WARN,
                      'бинарник найден (%s), но сервер не отвечает на %s' % (binary, _ollama_url(base)),
                      'Запустите `ollama serve` (или launcher поднимет его); без локальной модели работаем через облачного провайдера.')
    return _check('ollama', 'Ollama (локальный LLM)', STATUS_WARN,
                  'ollama не найден в PATH и сервер не отвечает',
                  'Установите Ollama (https://ollama.com) для local-first, либо настройте облачного провайдера (Groq/OpenRouter) в settings.json.')


def check_port(port, cid, name, rec):
    if _port_open(port):
        return _check(cid, name, STATUS_OK, 'порт %d открыт (процесс слушает 127.0.0.1)' % port)
    return _check(cid, name, STATUS_WARN, 'порт %d закрыт' % port, rec)


def check_data_writable(base):
    data = os.path.join(base, 'data')
    if not os.path.isdir(data):
        if os.access(base, os.W_OK):
            return _check('data_writable', 'Права на запись в data/', STATUS_WARN,
                          'data/ не существует — будет создана при старте приложения',
                          'При проблемах с Mega-синхронизацией проверьте блокировки файлов (docs/HANDOFF.md §7).')
        return _check('data_writable', 'Права на запись в data/', STATUS_ERROR,
                      'data/ не существует и нет прав на запись в %s' % base,
                      'Запустите из папки проекта или выдайте права на запись (Mega не должна блокировать файлы).')
    if os.access(data, os.W_OK) and os.access(data, os.X_OK):
        return _check('data_writable', 'Права на запись в data/', STATUS_OK, 'data/ доступна на запись (os.access W_OK|X_OK)')
    return _check('data_writable', 'Права на запись в data/', STATUS_ERROR,
                  'нет прав на запись в %s' % data,
                  'Выдайте права на запись (или снимите блокировку Mega); без data/ состояние плагинов/журналы не сохранятся.')


def check_dist(base):
    dist = os.path.join(base, 'dist')
    if not os.path.isdir(dist):
        return _check('dist', 'Frontend-сборка dist/', STATUS_WARN,
                      'dist/ отсутствует',
                      'Выполните npm ci && npm run build — launcher.bat сделает это автоматически при первом запуске.')
    total = 0
    files = 0
    for root, _dirs, names in os.walk(dist):
        for n in names:
            files += 1
            if files > _DIST_WALK_CAP:
                break
            try:
                total += os.path.getsize(os.path.join(root, n))
            except OSError:
                pass
    return _check('dist', 'Frontend-сборка dist/', STATUS_OK,
                  'dist/ собрана: %d файлов, %s' % (files, _human(total)))


def check_disk_free(base):
    try:
        free = shutil.disk_usage(base).free
    except Exception as e:
        return _check('disk_free', 'Свободное место на диске', STATUS_WARN, 'не удалось определить: %s' % e)
    detail = 'свободно %s на %s' % (_human(free), base)
    if free >= 5 * 1024 ** 3:
        return _check('disk_free', 'Свободное место на диске', STATUS_OK, detail)
    if free >= 1 * 1024 ** 3:
        return _check('disk_free', 'Свободное место на диске', STATUS_WARN, detail,
                      'Мало места — освободите ≥5 ГБ (модели Ollama занимают единицы ГБ).')
    return _check('disk_free', 'Свободное место на диске', STATUS_ERROR, detail,
                  'Критически мало места (<1 ГБ) — освободите диск, иначе загрузка моделей и бэкапы упадут.')


def check_git_repo(base):
    if not os.path.isdir(os.path.join(base, '.git')):
        return _check('git_repo', 'Git-репозиторий проекта', STATUS_WARN,
                      '%s — не git-репозиторий (portable-копия)' % base,
                      'Для self-update (Update Manager) склонируйте репозиторий: git clone <remote> (docs/OPERATIONS.md §4).')
    branch = _run_version(['git', '-C', base, 'rev-parse', '--abbrev-ref', 'HEAD'])
    if branch is None:
        return _check('git_repo', 'Git-репозиторий проекта', STATUS_ERROR,
                      '.git есть, но git-команда не выполнилась (проверьте safe.directory)',
                      'git config --global --add safe.directory %s (docs/OPERATIONS.md §1, dubious ownership).' % base.replace('\\', '/'))
    dirty = _run_version(['git', '-C', base, 'status', '--porcelain'])
    n_dirty = len([l for l in (dirty or '').splitlines() if l.strip()]) if dirty is not None else 0
    detail = 'ветка %s, несохранённых изменений: %d' % (branch, n_dirty)
    if n_dirty:
        return _check('git_repo', 'Git-репозиторий проекта', STATUS_WARN, detail,
                      'Есть несохранённые изменения — self-update (POST /api/updates/check) откажется, пока дерево грязное.')
    return _check('git_repo', 'Git-репозиторий проекта', STATUS_OK, detail)


def check_deps(base=None):
    missing = [m for m in ('fastapi', 'requests') if importlib.util.find_spec(m) is None]
    if not missing:
        return _check('deps', 'Python-зависимости', STATUS_OK, 'fastapi и requests импортируются')
    if 'fastapi' in missing:
        return _check('deps', 'Python-зависимости', STATUS_ERROR,
                      'не найдены модули: %s' % ', '.join(missing),
                      'pip install -r requirements.txt (docs/OPERATIONS.md §1).')
    return _check('deps', 'Python-зависимости', STATUS_WARN,
                  'не найдены модули: %s' % ', '.join(missing),
                  'pip install -r requirements.txt — часть провайдеров/запросов будет недоступна.')


def check_app_version(base):
    ver = ''
    try:
        from version import VERSION
        ver = VERSION
    except Exception:
        try:
            with open(os.path.join(base, 'version.py'), 'r', encoding='utf-8') as f:
                m = re.search(r"VERSION\s*=\s*'([^']+)'", f.read())
            ver = m.group(1) if m else ''
        except Exception:
            ver = ''
    if ver:
        return _check('app_version', 'Версия приложения', STATUS_OK,
                      'drmAIcu v%s (version.py), платформа %s' % (ver, sys.platform))
    return _check('app_version', 'Версия приложения', STATUS_WARN, 'version.py не прочитан',
                  'Проверьте, что version.py лежит в корне проекта — UI берёт версию из GET /api/version.')


_CHECKS = (
    check_python,
    check_node,
    check_git,
    check_ollama,
    check_data_writable,
    check_dist,
    check_disk_free,
    check_git_repo,
    check_deps,
    check_app_version,
)


def run_doctor(base=None):
    """Полный read-only отчёт doctor. base — корень проекта (по умолчанию корень репозитория)."""
    base = os.path.abspath(base) if base else _default_base()
    started = time.time()
    checks = []
    for fn in _CHECKS:
        try:
            checks.append(fn(base))
        except Exception as e:
            checks.append(_check(fn.__name__.replace('check_', ''), 'Проверка', STATUS_ERROR,
                                 'внутренняя ошибка: %s' % e, 'Сообщите разработчику (issue на GitHub).'))
    checks.append(check_port(8080, 'port_8080', 'Порт backend :8080', 'Backend не запущен — запустите launcher.bat (или python main.py).'))
    checks.append(check_port(5173, 'port_5173', 'Порт Vite dev :5173', 'Vite dev не запущен — запустите launcher.bat; production-режим раздаёт dist/ самим backend.'))
    duration_ms = int((time.time() - started) * 1000)
    counts = {s: 0 for s in STATUSES}
    for c in checks:
        counts[c['status']] = counts.get(c['status'], 0) + 1
    if counts.get(STATUS_ERROR):
        overall = STATUS_ERROR
    elif counts.get(STATUS_WARN):
        overall = STATUS_WARN
    else:
        overall = STATUS_OK
    try:
        from version import VERSION
        app_version = VERSION
    except Exception:
        app_version = ''
    return {
        'success': True,
        'tool': 'doctor',
        'read_only': True,
        'app_version': app_version,
        'platform': sys.platform,
        'base': base,
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'duration_ms': duration_ms,
        'time_budget_ms': TIME_BUDGET_MS,
        'overall': overall,
        'counts': counts,
        'checks': checks,
    }


def _print_human(report, stream):
    marks = {STATUS_OK: 'OK', STATUS_WARN: 'WARN', STATUS_ERROR: 'ERROR'}
    stream.write('drmAIcu doctor — %s (за %d мс, бюджет %d мс)\n' % (
        report['overall'].upper(), report['duration_ms'], report['time_budget_ms']))
    stream.write('база: %s · версия %s · платформа %s\n' % (report['base'], report.get('app_version') or '?', report['platform']))
    for c in report['checks']:
        stream.write('[%s] %s — %s\n' % (marks.get(c['status'], '?'), c['name'], c['detail']))
        if c.get('recommendation'):
            stream.write('       совет: %s\n' % c['recommendation'])
    stream.write('итог: ok=%d warn=%d error=%d → %s\n' % (
        report['counts'].get(STATUS_OK, 0), report['counts'].get(STATUS_WARN, 0),
        report['counts'].get(STATUS_ERROR, 0), report['overall'].upper()))


def main(argv=None):
    parser = argparse.ArgumentParser(prog='core.doctor', description='drmAIcu doctor — read-only диагностика окружения (R-127)')
    parser.add_argument('--base', default=None, help='корень проекта (по умолчанию корень репозитория)')
    parser.add_argument('--json', action='store_true', help='вывести только JSON-отчёт')
    args = parser.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    report = run_doctor(base=args.base)
    if args.json:
        print(json.dumps(report, ensure_ascii=True, indent=2))
    else:
        _print_human(report, sys.stdout)
    return 0 if report['overall'] in (STATUS_OK, STATUS_WARN) else 1


if __name__ == '__main__':
    sys.exit(main())
