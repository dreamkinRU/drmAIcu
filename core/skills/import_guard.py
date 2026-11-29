# -*- coding: utf-8 -*-
"""core.skills.import_guard — SKILL-04 (R-076, lane14 SKILL-IMPORT, issue #134): import-before-trust guard пакетов навыков.

Никакого доверия к коду пакета: пакет = данные (skill.md + tool.schema.json [+ manifest.json]), код никогда не исполняется.

Пайплайн (все шаги fail closed):
1. `scan_package(path, allow_manifest)` — чтение dir/.zip: allowlist файлов, запрет symlink/reparse (и dir, и file),
   zip-traversal/symlink-entries/dup-entries, лимиты размеров; source обязан быть локальным (dir или .zip), realpath-containment.
2. `hash_files` / `content_hash_of` — sha256 каждого файла + content hash (канонический JSON, как в manifest marketplace).
3. `verify_manifest(path, base_dir)` — если в пакете есть manifest.json, подпись + hash проверяются ВСЕГДА
   (lazy `core.skills.marketplace.Marketplace.verify_package_manifest`, fail closed: missing/hash_mismatch/signature_invalid/unknown_key).
4. `sandbox_verify(path)` — lazy `from core.sandbox import verify_package`; модуль недоступен → fail closed (`sandbox_unavailable`).
5. `validate_skill_files(content, schema_text, name, allow_file_caps)` — frontmatter + JSON Schema + contract v2 (fail closed при load).
6. `build_diff(old, new)` — unified diff для diff-просмотра ДО установки.
7. `review_package(...)` — полный review без единой записи: scan + hashes + manifest + sandbox + validate + diff → report.
8. `ReviewTokenStore` — single-use review token (TTL 15 мин, привязка к realpath(source) + content hash),
   который обязан предъявить install (`SkillManager.import_package(review_token=...)`).

Разрешения по умолчанию минимальные: импортированный пакет без явного access получает READ (`DEFAULT_ACCESS`).
"""
import difflib
import hashlib
import json
import os
import secrets
import threading
import time
import zipfile

from guards import is_link_or_reparse

from .contract_v2 import FILES_NAMESPACE, validate_contract
from .models import RP_SKILL_ID, parse_frontmatter
from .schema import validate_schema

SKILL_MD = 'skill.md'
TOOL_SCHEMA = 'tool.schema.json'
MANIFEST = 'manifest.json'

MAX_SKILL_MD_BYTES = 200 * 1024
MAX_SCHEMA_BYTES = 1024 * 1024
MAX_MANIFEST_BYTES = 64 * 1024

UNSIGNED_ALLOWED = frozenset({SKILL_MD, TOOL_SCHEMA})
SIGNED_ALLOWED = UNSIGNED_ALLOWED | {MANIFEST}

DEFAULT_ACCESS = 'READ'

REVIEW_TOKEN_TTL = 900
REVIEW_TOKENS_MAX = 256

SANDBOX_FAIL_CLOSED_REASONS = ('sandbox_unavailable', 'sandbox_error')


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def hash_files(files):
    """-> {rel: sha256(bytes)} для всех файлов пакета."""
    return {rel: _sha256_bytes(data) for rel, data in sorted(files.items())}


def content_hash_of(files_hashes):
    """sha256 канонического JSON {files: {rel: sha256}} — тот же алгоритм, что content hash манифеста marketplace."""
    payload = json.dumps({'files': dict(files_hashes)}, sort_keys=True, separators=(',', ':'))
    return _sha256_bytes(payload.encode('utf-8'))


def _size_cap(rel):
    if rel == MANIFEST:
        return MAX_MANIFEST_BYTES
    if rel == SKILL_MD:
        return MAX_SKILL_MD_BYTES
    return MAX_SCHEMA_BYTES


def scan_package(path, allow_manifest=False):
    """-> (files: dict[rel, bytes] | None, code: str | None, report: list[str]).

    Fail closed: пустой/несуществующий source, symlink/reparse самого пакета, чужие файлы, links внутри,
    zip-traversal/symlink-entries/dup/oversize → code ('invalid_source'/'invalid_package'/'injection_rejected').
    """
    allowed = SIGNED_ALLOWED if allow_manifest else UNSIGNED_ALLOWED
    raw = str(path or '').strip()
    if not raw:
        return None, 'invalid_source', ['empty source path']
    p = os.path.realpath(raw)
    if is_link_or_reparse(p) or not os.path.exists(p):
        return None, 'invalid_source', [
            'source must be an existing local package (dir or .zip), not a link: %s' % raw]
    if os.path.isdir(p):
        files = {}
        for root, dirs, names in os.walk(p, followlinks=False):
            for d in dirs:
                dp = os.path.join(root, d)
                if is_link_or_reparse(dp):
                    return None, 'injection_rejected', [
                        'package contains a link dir: %s' % os.path.relpath(dp, p).replace(os.sep, '/')]
            for fn in names:
                fp = os.path.join(root, fn)
                rel = os.path.relpath(fp, p).replace(os.sep, '/')
                if rel not in allowed:
                    return None, 'injection_rejected', [
                        'package file not allowed: %s (only %s; skill code is never executed)'
                        % (rel, ', '.join(sorted(allowed)))]
                if is_link_or_reparse(fp) or not os.path.isfile(fp):
                    return None, 'injection_rejected', ['package file is a link: %s' % rel]
                if os.path.getsize(fp) > _size_cap(rel):
                    return None, 'injection_rejected', ['package file too large (>%d bytes): %s' % (_size_cap(rel), rel)]
                with open(fp, 'rb') as f:
                    files[rel] = f.read()
        if SKILL_MD not in files or TOOL_SCHEMA not in files:
            return None, 'invalid_package', ['package must contain %s + %s' % (SKILL_MD, TOOL_SCHEMA)]
        return files, None, ['scanned dir: %d file(s)' % len(files)]
    if os.path.isfile(p) and p.lower().endswith('.zip'):
        files = {}
        try:
            with zipfile.ZipFile(p) as z:
                for info in z.infolist():
                    name = info.filename.replace('\\', '/')
                    if name.endswith('/'):
                        continue
                    if name not in allowed:
                        return None, 'injection_rejected', [
                            'zip entry not allowed (traversal/extra file): %s' % name]
                    if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                        return None, 'injection_rejected', ['zip entry is a symlink: %s' % name]
                    if name in files:
                        return None, 'injection_rejected', ['duplicate zip entry: %s' % name]
                    if info.file_size > _size_cap(name):
                        return None, 'injection_rejected', ['zip entry too large: %s' % name]
                    files[name] = z.read(info)
        except zipfile.BadZipFile:
            return None, 'invalid_package', ['not a valid .zip: %s' % raw]
        except OSError:
            return None, 'invalid_package', ['cannot read .zip: %s' % raw]
        if SKILL_MD not in files or TOOL_SCHEMA not in files:
            return None, 'invalid_package', ['zip must contain %s + %s' % (SKILL_MD, TOOL_SCHEMA)]
        return files, None, ['scanned zip: %d file(s)' % len(files)]
    return None, 'invalid_package', ['unsupported package source (dir or .zip only; no remote URLs, ADR-07): %s' % raw]


def build_diff(old, new):
    """-> unified diff (str) между старыми и новыми текстами файлов {rel: text}."""
    parts = []
    for rel in sorted(set(old or {}) | set(new or {})):
        o = (old or {}).get(rel, '')
        n = (new or {}).get(rel, '')
        if o == n:
            continue
        d = difflib.unified_diff(o.splitlines(True), n.splitlines(True),
                                 fromfile='a/%s' % rel, tofile='b/%s' % rel)
        parts.append(''.join(d))
    return ''.join(parts)


def file_caps_blocked(meta):
    """-> первый capabilities-target в reserved-namespace files.* | None (R-075)."""
    if not isinstance(meta, dict) or not isinstance(meta.get('capabilities'), list):
        return None
    for entry in meta['capabilities']:
        t = entry if isinstance(entry, str) else (entry.get('target') if isinstance(entry, dict) else None)
        if isinstance(t, str) and t.startswith(FILES_NAMESPACE):
            return t
    return None


def validate_skill_files(content, schema_text, name=None, allow_file_caps=True):
    """-> (errors, meta, schema). Frontmatter + JSON Schema + contract v2; fail closed (любая ошибка → errors)."""
    errors = []
    if not isinstance(content, str) or not content.strip():
        errors.append('skill.md content is empty')
    elif len(content.encode('utf-8')) > MAX_SKILL_MD_BYTES:
        errors.append('skill.md exceeds %d bytes' % MAX_SKILL_MD_BYTES)
    if not isinstance(schema_text, str) or not schema_text.strip():
        errors.append('tool.schema.json content is empty')
    elif len(schema_text.encode('utf-8')) > MAX_SCHEMA_BYTES:
        errors.append('tool.schema.json exceeds %d bytes' % MAX_SCHEMA_BYTES)
    meta = None
    if isinstance(content, str) and content:
        meta, _body, fm_errors = parse_frontmatter(content)
        errors.extend(fm_errors)
    schema = None
    if isinstance(schema_text, str) and schema_text.strip():
        try:
            schema = json.loads(schema_text)
        except Exception as e:
            errors.append('tool.schema.json is not valid JSON: %s' % e)
        else:
            errors.extend(validate_schema(schema))
    if meta is not None:
        errors.extend(validate_contract(meta, name))
        if not allow_file_caps:
            blocked = file_caps_blocked(meta)
            if blocked:
                errors.append('file-skill capability %r requires a signed marketplace package '
                              '(rev/validate obligatory, R-075)' % blocked)
    return errors, meta, schema


def sandbox_verify(path):
    """lane5-контракт: lazy `from core.sandbox import verify_package`; недоступен/ошибка → fail closed."""
    try:
        from core.sandbox import verify_package as _vp
    except Exception:
        return {'ok': False, 'reason': 'sandbox_unavailable', 'signer': '', 'hash': ''}
    try:
        r = _vp(str(path))
    except Exception:
        return {'ok': False, 'reason': 'sandbox_error', 'signer': '', 'hash': ''}
    if not isinstance(r, dict):
        return {'ok': False, 'reason': 'sandbox_error', 'signer': '', 'hash': ''}
    r.setdefault('ok', False)
    r.setdefault('reason', '')
    r.setdefault('signer', '')
    r.setdefault('hash', '')
    return r


def verify_manifest(path, base_dir):
    """Если в пакете есть manifest.json — подпись + hash проверяются ВСЕГДА (fail closed).

    -> {'present': bool, 'ok': bool|None, 'reason', 'signer', 'hash', 'alg', 'package', 'files'}.
    ok=None означает «манифеста нет» (unsigned local package — допустимо, но default access = READ).
    """
    files, code, _rep = scan_package(path, allow_manifest=True)
    if files is None:
        return {'present': False, 'ok': False, 'reason': code or 'unreadable', 'signer': None, 'hash': None}
    if MANIFEST not in files:
        return {'present': False, 'ok': None, 'reason': 'no manifest (unsigned local package)',
                'signer': None, 'hash': None}
    try:
        from .marketplace import Marketplace
        v = Marketplace(os.path.abspath(base_dir)).verify_package_manifest(path)
    except Exception as e:
        return {'present': True, 'ok': False, 'reason': 'manifest_error: %s' % e, 'signer': None, 'hash': None}
    return {'present': True, 'ok': bool(v.get('ok')), 'reason': v.get('reason'),
            'signer': v.get('signer'), 'hash': v.get('hash'), 'alg': v.get('alg'),
            'package': v.get('package'), 'files': v.get('files')}


def review_package(path, base_dir, current_provider=None, allow_file_caps=False):
    """Полный import-before-trust review БЕЗ единой записи на диск.

    `current_provider(name) -> {rel: text}` — текущие установленные файлы для diff (может вернуть {}).
    -> report: {ok, code, source, name, version, files(hash), content_hash, diff, changed, errors,
                signed, checks: {injection, manifest, sandbox, access_default}}.
    """
    files, code, report = scan_package(path, allow_manifest=True)
    checks = {'injection': {'ok': files is not None, 'reason': code or 'ok',
                            'files': sorted(files) if files else []}}
    if files is None:
        return {'ok': False, 'code': code, 'error': report[-1] if report else code,
                'source': str(path or ''), 'errors': list(report), 'checks': checks}
    src = os.path.realpath(str(path))
    hashes = hash_files(files)
    content_hash = content_hash_of(hashes)
    try:
        content = files[SKILL_MD].decode('utf-8')
        schema_text = files[TOOL_SCHEMA].decode('utf-8')
    except UnicodeDecodeError as e:
        return {'ok': False, 'code': 'invalid_package', 'error': 'package files must be UTF-8: %s' % e,
                'source': src, 'files': hashes, 'content_hash': content_hash, 'errors': ['not UTF-8'],
                'checks': checks}
    manifest = verify_manifest(src, base_dir)
    checks['manifest'] = {'present': manifest.get('present', False), 'ok': manifest.get('ok'),
                          'reason': manifest.get('reason'), 'signer': manifest.get('signer'),
                          'hash': manifest.get('hash')}
    if manifest.get('present') and not manifest.get('ok'):
        return {'ok': False, 'code': manifest.get('reason') or 'signature_invalid',
                'error': 'manifest verification failed (fail closed): %s' % manifest.get('reason'),
                'source': src, 'files': hashes, 'content_hash': content_hash, 'errors': [manifest.get('reason') or 'manifest invalid'],
                'checks': checks}
    signed = bool(manifest.get('present') and manifest.get('ok'))
    allow_caps = allow_file_caps or signed
    errors, meta, _schema = validate_skill_files(content, schema_text, name=None, allow_file_caps=allow_caps)
    name = meta.get('name') if isinstance(meta, dict) else None
    if not isinstance(name, str) or not RP_SKILL_ID.match(name or ''):
        errors.append('package skill name is invalid: %r' % (name,))
    version = meta.get('version') if isinstance(meta, dict) else None
    sandbox = sandbox_verify(src)
    checks['sandbox'] = {'ok': bool(sandbox.get('ok')), 'reason': sandbox.get('reason') or '',
                         'signer': sandbox.get('signer') or ''}
    checks['access_default'] = DEFAULT_ACCESS
    sandbox_code = None
    if sandbox.get('reason') in SANDBOX_FAIL_CLOSED_REASONS:
        sandbox_code = sandbox['reason']
    elif signed and not sandbox.get('ok'):
        sandbox_code = sandbox.get('reason') or 'sandbox_rejected'
    elif signed and sandbox.get('hash') and manifest.get('hash') and sandbox['hash'] != manifest['hash']:
        sandbox_code = 'hash_mismatch'
    if sandbox_code:
        return {'ok': False, 'code': sandbox_code,
                'error': 'sandbox contract failed closed: %s' % sandbox_code,
                'source': src, 'name': name, 'version': version, 'files': hashes,
                'content_hash': content_hash, 'errors': errors or [sandbox_code],
                'signed': signed, 'checks': checks}
    current = {}
    if name and current_provider is not None:
        try:
            current = current_provider(name) or {}
        except Exception:
            current = {}
    new_texts = {SKILL_MD: content, TOOL_SCHEMA: schema_text}
    diff = build_diff(current, new_texts)
    return {'ok': not errors, 'code': None if not errors else 'invalid_skill',
            'source': src, 'name': name, 'version': version if isinstance(version, str) else '',
            'files': hashes, 'content_hash': content_hash,
            'diff': diff, 'changed': bool(diff), 'errors': errors,
            'signed': signed, 'checks': checks}


class ReviewTokenStore:
    """Single-use review tokens (TTL 15 мин, привязка к realpath(source) + content hash). In-memory, как engine-gateway confirmations."""

    def __init__(self, ttl=REVIEW_TOKEN_TTL, max_tokens=REVIEW_TOKENS_MAX):
        self.ttl = ttl
        self.max_tokens = max_tokens
        self._lock = threading.RLock()
        self._tokens = {}

    def issue(self, source, content_hash):
        token = secrets.token_urlsafe(24)
        with self._lock:
            now = time.time()
            for k in [k for k, v in self._tokens.items() if v['expires'] <= now]:
                del self._tokens[k]
            if len(self._tokens) >= self.max_tokens:
                oldest = min(self._tokens, key=lambda k: self._tokens[k]['expires'])
                del self._tokens[oldest]
            self._tokens[token] = {'source': os.path.realpath(str(source)), 'hash': content_hash,
                                    'expires': now + self.ttl, 'used': False}
        return {'token': token, 'ttl': self.ttl}

    def consume(self, token, source, content_hash):
        """-> (ok: bool, error: str | None). Single-use: повтор/expired/чужой source или hash → отказ."""
        if not isinstance(token, str) or not token:
            return False, 'review_token required'
        with self._lock:
            entry = self._tokens.get(token)
            if entry is None:
                return False, 'unknown review_token'
            if entry['used']:
                return False, 'review_token already used (single-use)'
            if entry['expires'] <= time.time():
                del self._tokens[token]
                return False, 'review_token expired (TTL %ds)' % self.ttl
            if entry['source'] != os.path.realpath(str(source)) or entry['hash'] != content_hash:
                return False, 'review_token does not match this package (source/content hash)'
            entry['used'] = True
            del self._tokens[token]
            return True, None
