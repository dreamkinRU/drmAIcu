# -*- coding: utf-8 -*-
"""core.skills.fileskill — SKILL-03 file skills (R-075, lane12 SKILL2, issue #127).

Файловые операции строго в границах FILE-01 (docs/STORAGE_CONTRACT.md §8.1, docs/ROADMAP.md §4 FILE-01):
- пути — ТОЛЬКО через safe_path-confinement (правила patch_engine.safe_path: запрет traversal/`\\`/drive/NUL,
  realpath-containment внутри project base) — fail closed, никакого symlink-escape;
- symlink/reparse point: никогда не auto-delete, не удаляется через API, не используется как target
  atomic-записи, не следует при обзоре/поиске (категория `link`, action `keep`);
- critical/system-области (guards.is_critical_rel) = класс CRITICAL; удаление их через API запрещено;
- secrets (data/plugins/secrets/) никогда не читаются/не ищутся (SEC-02);
- WRITE (files.write) — ТОЛЬКО через single-use confirmation token (R-018, TTL 15 мин, params-hash);
  files.delete = CRITICAL (critical-подтверждение); запись в critical-путь поднимает класс до CRITICAL.

Файловые скиллы (capabilities с target `files.*`) регистрируются в Gateway как обычные
`<skill>.<cap>` и исполняются через единый exec (manager.exec_capability → FileSkillOps.exec_capability),
а устанавливаются ТОЛЬКО через signed marketplace package (rev/validate обязателен — manager отклоняет
unsigned local create/import с code `marketplace_required`).
"""
import hashlib
import os
import re

from guards import is_critical_rel, is_link_or_reparse

from .contract_v2 import ACCESS_POLICY, ACCESS_RANK, FILE_CAPS, FILES_NAMESPACE, normalize_access

MAX_READ_BYTES = 1024 * 1024
MAX_WRITE_BYTES = 1024 * 1024
MAX_LIST_ENTRIES = 1000
MAX_SEARCH_MATCHES = 200
MAX_SEARCH_FILES = 2000
MAX_SEARCH_FILE_BYTES = 512 * 1024

SKIP_DIRS = {'.git', '.hg', '.svn', 'node_modules', '__pycache__', '.venv', 'venv', 'dist', '.vite', '.pytest_cache'}
SECRET_PREFIXES = ('data/plugins/secrets/',)
FILES_PLUGIN_ID = 'files'


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(65536), b''):
            h.update(chunk)
    return h.hexdigest()


def safe_rel(base, rel):
    """
    patch_engine.safe_path-эквивалент, confinement к `base` (B28-hardening: NUL/backslash/drive-запрет,
    normpath + realpath commonpath). -> abs path | None (fail closed, escape → None).
    """
    if rel is None:
        return None
    rel = str(rel)
    if not rel or chr(0) in rel:
        return None
    if '\\' in rel or re.match(r'^[A-Za-z]:', rel):
        return None
    p = os.path.normpath(os.path.join(base, rel))
    try:
        real_p = os.path.realpath(p)
        real_base = os.path.realpath(base)
        if os.path.commonpath([real_base, real_p]) != real_base:
            return None
    except ValueError:
        return None
    return p


class FileOpError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


class FileSkillOps:
    """Файловые операции одного project base; confirmation — ConfirmationManager gateway (R-018)."""

    def __init__(self, base_dir, confirmations=None):
        self.base = os.path.abspath(base_dir)
        self.confirmations = confirmations

    def _resolve(self, rel):
        """
        -> (abs_path|None, code|None). code='link_forbidden' — финальный путь сам symlink/reparse (FILE-01 keep);
        code='path_forbidden' — invalid/escape (fail closed, никакого symlink-escape через realpath-containment).
        В проде (base == patch_engine.BASE) confinement — literally через patch_engine.safe_path.
        """
        if rel is None:
            return None, 'path_forbidden'
        s = str(rel)
        if not s or chr(0) in s or '\\' in s or re.match(r'^[A-Za-z]:', s):
            return None, 'path_forbidden'
        p = os.path.normpath(os.path.join(self.base, s))
        if is_link_or_reparse(p):
            return p, 'link_forbidden'
        import patch_engine
        if os.path.realpath(self.base) == os.path.realpath(getattr(patch_engine, 'BASE', '') or ''):
            sp = patch_engine.safe_path(s)
            return (sp, None) if sp is not None else (None, 'path_forbidden')
        try:
            real_p = os.path.realpath(p)
            real_base = os.path.realpath(self.base)
            if os.path.commonpath([real_base, real_p]) != real_base:
                return None, 'path_forbidden'
        except ValueError:
            return None, 'path_forbidden'
        return p, None

    def _resolve_or_raise(self, rel):
        p, code = self._resolve(rel)
        if code == 'link_forbidden':
            raise FileOpError('link_forbidden', 'symlink/reparse point (FILE-01 keep): %s' % rel)
        if p is None:
            raise FileOpError('path_forbidden', 'path escapes project base or is invalid (fail closed): %r' % rel)
        return p, os.path.relpath(p, self.base).replace(os.sep, '/')

    # ------------------------------------------------------------- exec (access-class enforcement)

    def exec_capability(self, target, params=None, confirmation_token=None, declared_access=None, confirmations=None):
        """
        Единый вход для `<skill>.<cap>` с target `files.*`: класс доступа из FILE_CAPS (declared должен
        совпадать, иначе fail closed), WRITE/CRITICAL — только через single-use confirmation token.
        """
        target = str(target or '')
        if not target.startswith(FILES_NAMESPACE):
            return {'success': False, 'code': 'unknown_capability',
                    'error': 'not a file capability: %r' % target}
        builtin = FILE_CAPS.get(target)
        if builtin is None:
            return {'success': False, 'code': 'unknown_capability',
                    'error': 'unknown file capability: %s (allowed: %s)' % (target, ', '.join(sorted(FILE_CAPS)))}
        declared = normalize_access(declared_access)
        if declared is not None and ACCESS_RANK[declared] != ACCESS_RANK[builtin]:
            return {'success': False, 'code': 'access_mismatch',
                    'error': 'declared access %s does not match %s for %s' % (declared, builtin, target)}
        if params is not None and not isinstance(params, dict):
            return {'success': False, 'code': 'invalid_params', 'error': 'params must be an object'}
        params = params or {}
        rel = params.get('path', params.get('rel', ''))
        effective = builtin
        if builtin == 'WRITE' and isinstance(rel, str) and is_critical_rel(rel):
            effective = 'CRITICAL'
        policy = ACCESS_POLICY[effective]
        try:
            if effective == 'READ':
                if confirmation_token:
                    return {'success': False, 'code': 'unexpected_confirmation',
                            'error': 'READ capability does not take a confirmation token'}
                payload = self._dispatch_read(target, params)
            else:
                cm = confirmations or self.confirmations
                if cm is None:
                    return {'success': False, 'code': 'gateway_unavailable',
                            'error': 'Capability Gateway (core/plugins) unavailable — %s confirmation required for %s'
                                     % (effective, target)}
                if confirmation_token:
                    from core.plugins.confirmations import ConfirmationError
                    try:
                        cm.consume(str(confirmation_token), FILES_PLUGIN_ID, target, target, policy, params)
                    except ConfirmationError as e:
                        return {'success': False, 'code': 'confirmation_invalid', 'error': str(e)}
                else:
                    item = cm.create(FILES_PLUGIN_ID, target, params, target, policy)
                    return {'success': False, 'code': 'confirmation_required', 'access': effective,
                            'confirmation': item,
                            'error': '%s confirmation required for %s (single-use token, TTL 15 min)' % (effective, target)}
                if target == 'files.write':
                    payload = self.op_write(params.get('path'), params.get('content'),
                                            expected_sha=params.get('expected_sha'))
                else:
                    payload = self.op_delete(params.get('path'))
        except FileOpError as e:
            return {'success': False, 'code': e.code, 'error': e.message, 'access': effective}
        except Exception as e:
            return {'success': False, 'code': 'file_op_failed', 'error': str(e)[:200], 'access': effective}
        return {'success': True, 'capability': target, 'access': effective, 'result': payload}

    def _dispatch_read(self, target, params):
        if target == 'files.read':
            return self.op_read(params.get('path'), max_bytes=params.get('max_bytes'))
        if target == 'files.list':
            return self.op_list(params.get('path', ''), max_entries=params.get('max_entries'))
        if target == 'files.search':
            return self.op_search(params.get('pattern'), rel=params.get('path', ''),
                                  max_results=params.get('max_results'))
        raise FileOpError('unknown_capability', 'unknown file capability: %s' % target)

    # ------------------------------------------------------------- READ ops (FILE-01: no link-follow, secrets skipped)

    def op_read(self, rel, max_bytes=None):
        if not isinstance(rel, str) or not rel.strip():
            raise FileOpError('invalid_params', 'path is required')
        p, relp = self._resolve_or_raise(rel)
        if not os.path.isfile(p):
            raise FileOpError('not_found', 'file not found: %s' % relp)
        cap = max_bytes if isinstance(max_bytes, int) and not isinstance(max_bytes, bool) and 0 < max_bytes <= MAX_READ_BYTES else MAX_READ_BYTES
        with open(p, 'rb') as f:
            data = f.read(cap + 1)
        truncated = len(data) > cap
        if truncated:
            data = data[:cap]
        return {'path': relp, 'size': os.path.getsize(p), 'sha256': _sha256_bytes(data), 'truncated': truncated,
                'critical': is_critical_rel(relp), 'content': data.decode('utf-8', errors='replace')}

    def op_list(self, rel='', max_entries=None):
        if rel is None:
            rel = ''
        if not isinstance(rel, str):
            raise FileOpError('invalid_params', 'path must be a string')
        p, _relp = self._resolve_or_raise(rel or '.')
        if not os.path.isdir(p):
            raise FileOpError('not_a_directory', 'not a directory: %s' % (rel or '.'))
        cap = max_entries if isinstance(max_entries, int) and not isinstance(max_entries, bool) and 0 < max_entries <= MAX_LIST_ENTRIES else MAX_LIST_ENTRIES
        entries = []
        truncated = False
        for root, dirs, files in os.walk(p, followlinks=False):
            # link-директории не отсекаем из обзора (показываем type 'link'), но os.walk в них не заходит (followlinks=False)
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for name in sorted(dirs) + sorted(files):
                if len(entries) >= cap:
                    truncated = True
                    break
                full = os.path.join(root, name)
                relp = os.path.relpath(full, self.base).replace(os.sep, '/')
                if any(relp == sp.rstrip('/') or relp.startswith(sp) for sp in SECRET_PREFIXES):
                    continue
                link = is_link_or_reparse(full)
                entries.append({
                    'path': relp,
                    'type': 'link' if link else ('dir' if os.path.isdir(full) else 'file'),
                    'size': 0 if link or os.path.isdir(full) else os.path.getsize(full),
                    'critical': is_critical_rel(relp),
                })
            if truncated:
                break
        return {'root': rel or '.', 'entries': entries, 'truncated': truncated}

    def op_search(self, pattern, rel='', max_results=None):
        if not isinstance(pattern, str) or not pattern:
            raise FileOpError('invalid_params', 'pattern is required')
        try:
            rx = re.compile(pattern)
        except re.error as e:
            raise FileOpError('invalid_pattern', 'invalid regex: %s' % e)
        root, _relp = self._resolve_or_raise(rel or '.')
        cap = max_results if isinstance(max_results, int) and not isinstance(max_results, bool) and 0 < max_results <= MAX_SEARCH_MATCHES else MAX_SEARCH_MATCHES
        matches = []
        state = {'scanned': 0, 'skipped_links': 0, 'truncated': False}

        def scan_file(fp, relp):
            if state['scanned'] >= MAX_SEARCH_FILES or len(matches) >= cap:
                state['truncated'] = True
                return
            try:
                if os.path.getsize(fp) > MAX_SEARCH_FILE_BYTES:
                    return
                with open(fp, 'rb') as f:
                    raw = f.read()
            except OSError:
                return
            state['scanned'] += 1
            text = raw.decode('utf-8', errors='replace')
            for ln, line in enumerate(text.splitlines(), 1):
                if rx.search(line):
                    matches.append({'path': relp, 'line': ln, 'text': line[:500],
                                    'critical': is_critical_rel(relp)})
                    if len(matches) >= cap:
                        state['truncated'] = True
                        return

        def skip_secret(relp):
            return any(relp == sp.rstrip('/') or relp.startswith(sp) for sp in SECRET_PREFIXES)

        if os.path.isfile(root):
            scan_file(root, rel or os.path.basename(root))
        else:
            for r, dirs, files in os.walk(root, followlinks=False):
                dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
                for name in sorted(files):
                    full = os.path.join(r, name)
                    relp = os.path.relpath(full, self.base).replace(os.sep, '/')
                    if skip_secret(relp):
                        continue
                    if is_link_or_reparse(full):
                        state['skipped_links'] += 1
                        continue
                    scan_file(full, relp)
                    if state['truncated']:
                        break
                if state['truncated']:
                    break
        return {'pattern': pattern, 'root': rel or '.', 'matches': matches,
                'scanned_files': state['scanned'], 'skipped_links': state['skipped_links'],
                'truncated': state['truncated']}

    # ------------------------------------------------------------- WRITE/CRITICAL ops (после consume token)

    def op_write(self, rel, content, expected_sha=None):
        if not isinstance(rel, str) or not rel.strip():
            raise FileOpError('invalid_params', 'path is required')
        if not isinstance(content, str):
            raise FileOpError('invalid_params', 'content must be a string')
        data = content.encode('utf-8')
        if len(data) > MAX_WRITE_BYTES:
            raise FileOpError('content_too_large', 'content exceeds %d bytes' % MAX_WRITE_BYTES)
        p, relp = self._resolve_or_raise(rel)
        if is_link_or_reparse(p):
            raise FileOpError('link_forbidden',
                              'symlink/reparse point is never an atomic-write target (FILE-01): %s' % relp)
        if expected_sha is not None:
            if not isinstance(expected_sha, str) or not re.match(r'^[0-9a-f]{64}$', expected_sha):
                raise FileOpError('invalid_params', 'expected_sha must be a sha256 hex')
            if not os.path.isfile(p) or _sha256_file(p) != expected_sha:
                raise FileOpError('sha_mismatch', 'expected_sha does not match current content of %s' % rel)
        from .manager import _atomic_write_text
        _atomic_write_text(p, content)
        return {'path': relp, 'size': len(data), 'sha256': _sha256_bytes(data),
                'critical': is_critical_rel(relp)}

    def op_delete(self, rel):
        if not isinstance(rel, str) or not rel.strip():
            raise FileOpError('invalid_params', 'path is required')
        p, relp = self._resolve_or_raise(rel)
        if is_link_or_reparse(p):
            raise FileOpError('link_forbidden',
                              'symlink/reparse point is never deleted via API (FILE-01 keep): %s' % relp)
        if is_critical_rel(relp):
            raise FileOpError('critical_forbidden',
                              'critical/system area — delete is manual only (FILE-01): %s' % relp)
        if not os.path.isfile(p):
            raise FileOpError('not_found', 'file not found: %s' % relp)
        sha = _sha256_file(p)
        os.remove(p)
        return {'deleted': relp, 'sha256': sha}


def get_file_ops(base_dir, confirmations=None):
    """Новый stateless FileSkillOps на project base (подтверждения — из gateway, если доступен)."""
    return FileSkillOps(base_dir, confirmations=confirmations)
