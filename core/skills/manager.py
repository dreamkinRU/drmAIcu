# -*- coding: utf-8 -*-
"""core.skills.manager \u2014 SkillManager: SKILL-02 (R-039) loader & cache + hot-reload, SKILL-03 (R-040)
CRUD .md-навыков с rev-бэкапами, SKILL-04 (R-041) локальный индекс пакетов и импорт.

Данные: data/skills/<name>/skill.md + tool.schema.json; runtime-артефакты в data/skills/.staging/,
data/skills/.backups/ и data/skills/index.json (gitignored). Индекс \u2014 STORAGE_CONTRACT envelope
(owner + schema_version, atomic replace, fail closed на unknown schema_version).

Вызов capabilities \u2014 ТОЛЬКО через Capability Gateway плагинов (core/plugins, R-016/R-018):
<skill>.<cap> -> target <plugin>.<cap> -> PluginManager.exec (permissions + single-use confirmation
tokens, TTL 15 мин, params-hash). unknown capability / malformed params / replay token \u2192 структурная
ошибка, не падение. Метрика: skill_execution_latency_p50 \u2264 200 ms (кольцо последних вызовов + core/obs).
"""
import difflib
import hashlib
import json
import os
import shutil
import threading
import time
import uuid
from collections import deque

from guards import atomic_write_json, is_link_or_reparse, load_json_storage, storage_envelope

from . import contract_v2
from . import import_guard
from .contract_v2 import FILES_NAMESPACE, contract_version_of, normalize_access, validate_contract
from .import_guard import DEFAULT_ACCESS, ReviewTokenStore
from .models import (CAPABILITY_ID_RE, RP_SKILL_ID, SKILL_FORMAT_VERSION, SkillCapability, SkillRecord,
                     parse_frontmatter, validate_gate)
from .schema import validate_params, validate_schema

SKILL_MD = 'skill.md'
TOOL_SCHEMA = 'tool.schema.json'

MAX_SKILL_MD_BYTES = 200 * 1024
MAX_SCHEMA_BYTES = 1024 * 1024
PACKAGE_ALLOWED_FILES = {SKILL_MD, TOOL_SCHEMA}

LATENCY_WINDOW = 512
INDEX_SCHEMA_VERSION = 1
INDEX_OWNER = 'core/skills'


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(65536), b''):
            h.update(chunk)
    return h.hexdigest()


def _sha256_text(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _atomic_write_text(path, text):
    """Атомарная запись текста (STORAGE_CONTRACT §2/§3): tmp O_EXCL|O_NOFOLLOW -> fsync -> os.replace."""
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
            fd = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY
                         | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0), 0o600)
            break
        except FileExistsError:
            attempt += 1
            if attempt > 100:
                raise
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(candidate, path)
    except BaseException:
        try:
            os.unlink(candidate)
        except OSError:
            pass
        raise


def _read_text(path):
    with open(path, 'r', encoding='utf-8', newline='') as f:
        return f.read()


def _plugin_manager():
    """Lazy: core.plugins.routes тянет fastapi; в unit-тестах менеджер подменяют через set_manager."""
    try:
        from core.plugins import routes as _plugin_routes
        return _plugin_routes.get_manager()
    except Exception:
        return None


class SkillManager:
    def __init__(self, base_dir, skills_dir=None):
        self.base = os.path.abspath(base_dir)
        self.skills_dir = os.path.abspath(skills_dir) if skills_dir else os.path.join(self.base, 'data', 'skills')
        for sub in ('', '.staging', '.backups'):
            os.makedirs(os.path.join(self.skills_dir, sub), exist_ok=True)
        self.index_path = os.path.join(self.skills_dir, 'index.json')
        self._cache = {}
        self._lock = threading.RLock()
        self._latencies = deque(maxlen=LATENCY_WINDOW)
        self._exec_count = 0
        self._exec_errors = 0
        # R-076 (lane14): single-use review tokens для import-before-trust + кэш имён из index.json (для imported-флага)
        self._reviews = ReviewTokenStore()
        self._index_sig = None
        self._index_names_cache = set()
        self.reload()

    # ------------------------------------------------------------- paths / load

    def skill_path(self, name):
        if not isinstance(name, str) or not RP_SKILL_ID.match(name):
            raise ValueError('invalid skill name: %r' % (name,))
        root = os.path.realpath(self.skills_dir)
        p = os.path.realpath(os.path.join(root, name))
        if os.path.dirname(p) != root:
            raise ValueError('skill path escapes skills dir: %r' % (name,))
        return p

    def _sig(self, path):
        try:
            a = os.stat(os.path.join(path, SKILL_MD))
            b = os.stat(os.path.join(path, TOOL_SCHEMA))
            return (a.st_mtime_ns, a.st_size, b.st_mtime_ns, b.st_size)
        except OSError:
            return None

    def _load_skill_dir(self, name, path, sig):
        errors = []
        content = ''
        schema_text = ''
        try:
            content = _read_text(os.path.join(path, SKILL_MD))
        except Exception as e:
            errors.append('skill.md unreadable: %s' % e)
        try:
            schema_text = _read_text(os.path.join(path, TOOL_SCHEMA))
        except Exception as e:
            errors.append('tool.schema.json unreadable: %s' % e)
        if content and len(content.encode('utf-8')) > MAX_SKILL_MD_BYTES:
            errors.append('skill.md exceeds %d bytes' % MAX_SKILL_MD_BYTES)
        if schema_text and len(schema_text.encode('utf-8')) > MAX_SCHEMA_BYTES:
            errors.append('tool.schema.json exceeds %d bytes' % MAX_SCHEMA_BYTES)
        meta, body, fm_errors = parse_frontmatter(content)
        errors.extend(fm_errors)
        schema = None
        if schema_text:
            try:
                schema = json.loads(schema_text)
            except Exception as e:
                errors.append('tool.schema.json is not valid JSON: %s' % e)
            else:
                errors.extend(validate_schema(schema))
        if meta is not None:
            errors.extend(validate_contract(meta, name))
        gate = meta.get('gate') if isinstance(meta, dict) else None
        if gate is not None:
            errors.extend(validate_gate(gate))
        skill_access = normalize_access(meta.get('access')) if isinstance(meta, dict) else None
        caps = []
        if isinstance(meta, dict) and isinstance(meta.get('capabilities'), list):
            for entry in meta['capabilities']:
                if isinstance(entry, str) and CAPABILITY_ID_RE.match(entry):
                    caps.append(SkillCapability(name=entry.partition('.')[2], target=entry,
                                                access=skill_access or ''))
                elif isinstance(entry, dict) and isinstance(entry.get('target'), str) \
                        and CAPABILITY_ID_RE.match(entry['target']):
                    acc = normalize_access(entry.get('access')) or skill_access or ''
                    caps.append(SkillCapability(name=entry['target'].partition('.')[2],
                                                target=entry['target'], access=acc))
        files = {}
        for rel in (SKILL_MD, TOOL_SCHEMA):
            fp = os.path.join(path, rel)
            if os.path.isfile(fp) and not is_link_or_reparse(fp):
                files[rel] = _sha256_file(fp)
        return SkillRecord(name=name, meta=meta if isinstance(meta, dict) else {}, instructions=body or '',
                           schema=schema, capabilities=caps, path=path, sig=sig, errors=errors,
                           files=files, loaded_at=time.strftime('%Y-%m-%dT%H:%M:%S'),
                           contract_version=contract_version_of(meta) if isinstance(meta, dict) else SKILL_FORMAT_VERSION,
                           access=skill_access or '',
                           gate=gate if isinstance(gate, list) else [])

    def reload(self):
        """Полная перезагрузка: сканирует data/skills/, валидирует каждый каталог, обновляет cache."""
        with self._lock:
            self._cache = {}
            self._sync_locked(force=True)
            return [r.public() for r in self._cache.values()]

    def _sync(self):
        """Hot-reload: сравнивает сигнатуры (mtime_ns,size) файлов и перечитывает только изменённые."""
        with self._lock:
            self._sync_locked(force=False)

    def _sync_locked(self, force):
        try:
            names = sorted(n for n in os.listdir(self.skills_dir)
                           if not n.startswith('.') and RP_SKILL_ID.match(n))
        except OSError:
            names = []
        seen = set()
        indexed = self._index_imported()
        for name in names:
            p = os.path.join(self.skills_dir, name)
            if not os.path.isdir(p) or is_link_or_reparse(p):
                continue
            seen.add(name)
            sig = self._sig(p)
            old = self._cache.get(name)
            if not force and old is not None and old.sig == sig:
                old.imported = name in indexed
                continue
            rec = self._load_skill_dir(name, p, sig)
            rec.imported = name in indexed
            self._cache[name] = rec
        for name in list(self._cache):
            if name not in seen:
                del self._cache[name]

    # ------------------------------------------------------------- read API

    def list_skills(self):
        self._sync()
        with self._lock:
            return [r.public() for r in sorted(self._cache.values(), key=lambda r: r.name)]

    def get(self, name):
        self._sync()
        with self._lock:
            return self._cache.get(name)

    def source(self, name):
        """-> (skill_md, tool_schema_text) или None."""
        rec = self.get(name)
        if rec is None:
            return None
        p = self.skill_path(name)
        out = []
        for rel in (SKILL_MD, TOOL_SCHEMA):
            fp = os.path.join(p, rel)
            out.append(_read_text(fp) if os.path.isfile(fp) else '')
        return tuple(out)

    def capabilities(self):
        """Список capabilities <skill>.<cap> в формате Capability Gateway (id/permission/policy/schema/source)."""
        self._sync()
        mgr = _plugin_manager()
        out = []
        with self._lock:
            recs = [r for r in self._cache.values() if r.valid]
        for rec in sorted(recs, key=lambda r: r.name):
            for c in rec.capabilities:
                permission = None
                policy = None
                if mgr is not None:
                    plugin_id = c.target.partition('.')[0]
                    try:
                        info = mgr.info(plugin_id)
                        for pc in info.get('capabilities') or []:
                            if pc.get('name') in (c.target, c.name):
                                permission = pc.get('permission')
                                policy = pc.get('policy')
                                break
                    except Exception:
                        pass
                level = None
                if permission:
                    try:
                        from core.plugins.permissions import permission_level
                        level = permission_level(permission)
                    except Exception:
                        level = None
                # R-067 fix (doc-vs-code, только core/skills): level — нормализованный класс доступа
                # ('read'/'write'/'critical'), а не полная строка permission; R-076: импортированный пакет
                # без явного access получает минимальный default READ (а не резолв из gateway level).
                access = c.access or (DEFAULT_ACCESS if rec.imported else (level.upper() if level else None))
                out.append({
                    'id': '%s.%s' % (rec.name, c.name),
                    'name': c.name,
                    'target': c.target,
                    'skill': rec.name,
                    'permission': permission,
                    'level': level,
                    'policy': policy,
                    'access': access,
                    'contract_version': rec.contract_version,
                    'schema': rec.schema,
                    'description': rec.meta.get('description', ''),
                    'source': 'skill:%s' % rec.name,
                })
        return out

    # ------------------------------------------------------------- exec через gateway (R-039)

    def latency_p50_ms(self):
        with self._lock:
            if not self._latencies:
                return None
            vals = sorted(self._latencies)
            return vals[min(len(vals) - 1, int(round(0.5 * (len(vals) - 1))))]

    def metrics(self):
        with self._lock:
            return {
                'skill_execution_latency_p50_ms': self.latency_p50_ms(),
                'exec_count': self._exec_count,
                'exec_errors': self._exec_errors,
                'latency_window': self._latencies.maxlen,
            }

    def exec_capability(self, cap_id, params=None, confirmation_token=None):
        t0 = time.perf_counter()

        def _done(out):
            dt = (time.perf_counter() - t0) * 1000.0
            with self._lock:
                self._latencies.append(dt)
                self._exec_count += 1
                if not out.get('success', True):
                    self._exec_errors += 1
            try:
                from core import obs
                obs.inc('skills_exec_total')
                if not out.get('success', True):
                    obs.inc('skills_exec_error_total')
                obs.gauge('skill_execution_latency_p50_ms', self.latency_p50_ms() or 0.0)
            except Exception:
                pass
            return out

        cid = str(cap_id or '').strip()
        if not CAPABILITY_ID_RE.match(cid):
            return _done({'success': False, 'code': 'invalid_capability_id',
                          'error': 'invalid capability id: %r' % (cap_id,)})
        if params is not None and not isinstance(params, dict):
            return _done({'success': False, 'code': 'invalid_params', 'error': 'params must be an object'})
        params = params or {}
        skill_name, _, cap_name = cid.partition('.')
        self._sync()
        with self._lock:
            rec = self._cache.get(skill_name)
        if rec is None or rec.errors:
            return _done({'success': False, 'code': 'unknown_capability',
                          'error': 'unknown capability: %s' % cid})
        cap = next((c for c in rec.capabilities if c.name == cap_name), None)
        if cap is None:
            return _done({'success': False, 'code': 'unknown_capability',
                          'error': 'unknown capability: %s (skill %s has: %s)' % (
                              cid, skill_name, ', '.join(c.name for c in rec.capabilities) or '-')})
        perr = validate_params(rec.schema, params)
        if perr:
            return _done({'success': False, 'code': 'invalid_params', 'capability': cid,
                          'errors': perr, 'error': '; '.join(perr)})
        if cap.target.startswith(FILES_NAMESPACE):
            # R-075 (lane12 SKILL2): файловые скиллы — единый exec через FileSkillOps в границах FILE-01;
            # WRITE/CRITICAL — только через single-use confirmation token gateway (R-018).
            from .fileskill import FileSkillOps
            mgr0 = _plugin_manager()
            ops = FileSkillOps(self.base,
                               confirmations=getattr(mgr0, 'confirmations', None) if mgr0 is not None else None)
            return _done(ops.exec_capability(cap.target, params,
                                             confirmation_token=confirmation_token,
                                             declared_access=cap.access or None))
        mgr = _plugin_manager()
        if mgr is None:
            return _done({'success': False, 'code': 'gateway_unavailable',
                          'error': 'Capability Gateway (core/plugins) is unavailable'})
        plugin_id = cap.target.partition('.')[0]
        from core.plugins.api import GatewayBlocked
        from core.plugins.confirmations import ConfirmationError
        from core.plugins.manager import PluginNotRunningError
        from core.plugins.permissions import PermissionDenied
        try:
            r = mgr.exec(plugin_id, cap.target, params=params, confirmation_token=confirmation_token)
        except PluginNotRunningError as e:
            return _done({'success': False, 'code': 'plugin_not_running', 'capability': cid, 'error': str(e)})
        except GatewayBlocked as e:
            return _done({'success': False, 'code': e.code, 'capability': cid, 'error': e.message})
        except PermissionDenied as e:
            return _done({'success': False, 'code': 'permission_denied', 'capability': cid, 'error': str(e)})
        except ConfirmationError as e:
            return _done({'success': False, 'code': 'confirmation_invalid', 'capability': cid, 'error': str(e)})
        except Exception as e:
            return _done({'success': False, 'code': 'capability_failed', 'capability': cid, 'error': str(e)[:200]})
        out = {'success': True, 'capability': cid, 'skill': skill_name, 'target': cap.target}
        if isinstance(r, dict):
            out.update(r)
        else:
            out.update({'status': 'done', 'result': r})
        return _done(out)

    # ------------------------------------------------------------- CRUD .md-навыков (R-040)

    @staticmethod
    def _file_caps_blocked(meta):
        """-> target первого capabilities-entry в reserved-namespace files.* | None (R-075)."""
        if not isinstance(meta, dict) or not isinstance(meta.get('capabilities'), list):
            return None
        for entry in meta['capabilities']:
            t = entry if isinstance(entry, str) else (entry.get('target') if isinstance(entry, dict) else None)
            if isinstance(t, str) and t.startswith(FILES_NAMESPACE):
                return t
        return None

    def _validate_pair(self, name, content, schema_text, allow_file_caps=True):
        errors = []
        if not isinstance(content, str) or not content.strip():
            errors.append('skill.md content is empty')
        if content and len(content.encode('utf-8')) > MAX_SKILL_MD_BYTES:
            errors.append('skill.md exceeds %d bytes' % MAX_SKILL_MD_BYTES)
        if not isinstance(schema_text, str) or not schema_text.strip():
            errors.append('tool.schema.json content is empty')
        if schema_text and len(schema_text.encode('utf-8')) > MAX_SCHEMA_BYTES:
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
                blocked = self._file_caps_blocked(meta)
                if blocked:
                    errors.append('file-skill capability %r requires a signed marketplace package '
                                  '(rev/validate obligatory, R-075)' % blocked)
        return errors, meta, schema

    def _write_skill_files(self, path, content, schema_text):
        _atomic_write_text(os.path.join(path, SKILL_MD), content)
        try:
            normalized = json.dumps(json.loads(schema_text), ensure_ascii=False, indent=2) + '\n'
        except Exception:
            normalized = schema_text
        _atomic_write_text(os.path.join(path, TOOL_SCHEMA), normalized)

    def _backup_current(self, name, rev):
        p = self.skill_path(name)
        backup_dir = os.path.join(self.skills_dir, '.backups', name, rev)
        os.makedirs(backup_dir, exist_ok=True)
        for rel in (SKILL_MD, TOOL_SCHEMA):
            fp = os.path.join(p, rel)
            if os.path.isfile(fp) and not is_link_or_reparse(fp):
                shutil.copy2(fp, os.path.join(backup_dir, rel))
        return backup_dir

    def _restore_backup(self, name, rev):
        p = self.skill_path(name)
        backup_dir = os.path.join(self.skills_dir, '.backups', name, rev)
        if not os.path.isdir(backup_dir):
            raise KeyError(rev)
        for rel in (SKILL_MD, TOOL_SCHEMA):
            src = os.path.join(backup_dir, rel)
            if os.path.isfile(src):
                _atomic_write_text(os.path.join(p, rel), _read_text(src))

    def list_backups(self, name):
        self.skill_path(name)
        bdir = os.path.join(self.skills_dir, '.backups', name)
        if not os.path.isdir(bdir):
            return []
        return sorted(os.listdir(bdir))

    def create_skill(self, name, content, schema_text):
        try:
            p = self.skill_path(name)
        except ValueError as e:
            return {'success': False, 'code': 'invalid_name', 'error': str(e)}
        if os.path.exists(p) or is_link_or_reparse(p):
            return {'success': False, 'code': 'already_exists', 'error': 'skill already exists: %s' % name}
        errors, meta, _schema = self._validate_pair(name, content, schema_text, allow_file_caps=False)
        blocked = self._file_caps_blocked(meta)
        if blocked:
            return {'success': False, 'code': 'marketplace_required',
                    'error': 'file-skill capability %r: unsigned local create is forbidden — '
                             'install via signed marketplace package (rev/validate, R-075)' % blocked}
        if errors:
            return {'success': False, 'code': 'invalid_skill', 'errors': errors}
        os.makedirs(p, exist_ok=True)
        if is_link_or_reparse(p):
            shutil.rmtree(p, ignore_errors=True)
            return {'success': False, 'code': 'invalid_path', 'error': 'skill path is a link/reparse point'}
        self._write_skill_files(p, content, schema_text)
        self._sync()
        rec = self._cache.get(name)
        if rec is None or rec.errors:
            shutil.rmtree(p, ignore_errors=True)
            self._sync()
            return {'success': False, 'code': 'invalid_skill',
                    'errors': rec.errors if rec else ['load failed']}
        self._index_upsert(rec)
        return {'success': True, 'skill': rec.public(details=True)}

    def update_skill(self, name, content=None, schema_text=None):
        try:
            p = self.skill_path(name)
        except ValueError as e:
            return {'success': False, 'code': 'invalid_name', 'error': str(e)}
        rec = self.get(name)
        if rec is None or not os.path.isdir(p):
            return {'success': False, 'code': 'not_found', 'error': 'skill not found: %s' % name}
        cur_md, cur_schema = self.source(name)
        new_content = content if content is not None else cur_md
        new_schema = schema_text if schema_text is not None else cur_schema
        errors, meta, _schema = self._validate_pair(name, new_content, new_schema, allow_file_caps=False)
        blocked = self._file_caps_blocked(meta)
        if blocked:
            return {'success': False, 'code': 'marketplace_required',
                    'error': 'file-skill capability %r: unsigned local update is forbidden — '
                             'install via signed marketplace package (rev/validate, R-075)' % blocked}
        if errors:
            return {'success': False, 'code': 'invalid_skill', 'errors': errors}
        rev = time.strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]
        self._backup_current(name, rev)
        self._write_skill_files(p, new_content, new_schema)
        self._sync()
        rec2 = self._cache.get(name)
        if rec2 is None or rec2.errors:
            self._restore_backup(name, rev)
            self._sync()
            return {'success': False, 'code': 'invalid_skill', 'rolled_back': True,
                    'errors': rec2.errors if rec2 else ['load failed']}
        self._index_upsert(rec2)
        return {'success': True, 'rev': rev, 'skill': rec2.public(details=True)}

    def validate_draft(self, name, content=None, schema_text=None):
        """Dry-run валидация без записи (для UI-кнопки Validate)."""
        if name is not None:
            try:
                self.skill_path(name)
            except ValueError as e:
                return {'success': False, 'code': 'invalid_name', 'error': str(e), 'errors': [str(e)]}
        if name is not None and self.get(name) is not None:
            cur_md, cur_schema = self.source(name)
            content = content if content is not None else cur_md
            schema_text = schema_text if schema_text is not None else cur_schema
        errors, _meta, _schema = self._validate_pair(name or 'draft', content or '', schema_text or '')
        return {'success': not errors, 'errors': errors}

    def preview_diff(self, name, content=None, schema_text=None):
        """Preview diff (unified) будущего изменения относительно текущего навыка + валидация."""
        try:
            p = self.skill_path(name)
        except ValueError as e:
            return {'success': False, 'code': 'invalid_name', 'error': str(e)}
        exists = os.path.isdir(p) and not is_link_or_reparse(p)
        cur = self.source(name) if exists else ('', '')
        pairs = []
        if content is not None:
            pairs.append((SKILL_MD, cur[0], content))
        if schema_text is not None:
            pairs.append((TOOL_SCHEMA, cur[1], schema_text))
        diff_parts = []
        for rel, old, new in pairs:
            d = difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                     fromfile='a/%s' % rel, tofile='b/%s' % rel)
            diff_parts.append(''.join(d))
        new_content = content if content is not None else cur[0]
        new_schema = schema_text if schema_text is not None else cur[1]
        errors, _meta, _schema = self._validate_pair(name, new_content, new_schema)
        return {'success': True, 'name': name, 'diff': ''.join(diff_parts), 'errors': errors,
                'changed': bool(diff_parts)}

    def rollback_skill(self, name, rev=None):
        """R-076 rollback; R-181 (lane58, issue #232): опциональный `rev` — восстановить конкретный backup
        (по умолчанию последний)."""
        try:
            self.skill_path(name)
        except ValueError as e:
            return {'success': False, 'code': 'invalid_name', 'error': str(e)}
        revs = self.list_backups(name)
        if not revs:
            return {'success': False, 'code': 'no_backup', 'error': 'no backups for skill: %s' % name}
        if rev is None:
            rev = revs[-1]
        elif rev not in revs:
            return {'success': False, 'code': 'no_backup',
                    'error': 'no backup rev %r for skill: %s (have: %s)' % (rev, name, ', '.join(revs))}
        self._restore_backup(name, rev)
        self._sync()
        rec = self._cache.get(name)
        if rec is not None and rec.valid:
            self._index_upsert(rec)
        return {'success': True, 'restored_rev': rev,
                'skill': rec.public(details=True) if rec else None}

    def delete_skill(self, name):
        try:
            p = self.skill_path(name)
        except ValueError as e:
            return {'success': False, 'code': 'invalid_name', 'error': str(e)}
        if not os.path.isdir(p) or is_link_or_reparse(p):
            return {'success': False, 'code': 'not_found', 'error': 'skill not found: %s' % name}
        rev = 'deleted-' + time.strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]
        backup_dir = os.path.join(self.skills_dir, '.backups', name, rev)
        os.makedirs(backup_dir, exist_ok=True)
        for rel in (SKILL_MD, TOOL_SCHEMA):
            fp = os.path.join(p, rel)
            if os.path.isfile(fp) and not is_link_or_reparse(fp):
                shutil.copy2(fp, os.path.join(backup_dir, rel))
        shutil.rmtree(p, ignore_errors=True)
        self._sync()
        self._index_remove(name)
        return {'success': True, 'deleted': name, 'backup_rev': rev}

    # ------------------------------------------------------------- локальный индекс пакетов (R-041)

    def _load_index(self):
        """-> (packages:dict, error:str|None). Fail closed на unknown schema_version (STORAGE_CONTRACT §5)."""
        res = load_json_storage(self.index_path, INDEX_SCHEMA_VERSION)
        if res['state'] == 'OK':
            data = res['data']
            packages = data.get('packages') if isinstance(data, dict) else {}
            return (packages if isinstance(packages, dict) else {}), None
        if res['state'] == 'MISSING':
            return {}, None
        return None, '%s: %s' % (res['state'], res.get('error', ''))

    def _index_imported(self):
        """R-076: имена ИМПОРТИРОВАННЫХ пакетов из index.json (запись с rev/imported_at или source != 'local';
        кэш по сигнатуре файла) — для imported-флага SkillRecord и default access READ."""
        try:
            st = os.stat(self.index_path)
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            return set()
        if self._index_sig != sig:
            packages, err = self._load_index()
            names = set()
            if not err and isinstance(packages, dict):
                for n, e in packages.items():
                    if isinstance(e, dict) and (e.get('rev') or e.get('imported_at')
                                                or (e.get('source') not in (None, 'local'))):
                        names.add(n)
            self._index_names_cache = names
            self._index_sig = sig
        return self._index_names_cache

    def _save_index(self, packages):
        payload = storage_envelope(INDEX_OWNER, {'packages': packages}, INDEX_SCHEMA_VERSION)
        atomic_write_json(self.index_path, payload)

    def _index_upsert(self, rec):
        if not rec.valid:
            return
        try:
            packages, err = self._load_index()
            if err:
                return
            packages[rec.name] = {
                'version': rec.meta.get('version', ''),
                'files': dict(rec.files),
                'source': 'local',
                'updated_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
            }
            self._save_index(packages)
        except Exception:
            pass

    def _index_remove(self, name):
        try:
            packages, err = self._load_index()
            if err or name not in packages:
                return
            del packages[name]
            self._save_index(packages)
        except Exception:
            pass

    def index(self):
        packages, err = self._load_index()
        if err:
            return {'success': False, 'code': 'index_unavailable', 'error': err}
        return {'success': True,
                'index': {'schema_version': INDEX_SCHEMA_VERSION, 'owner': INDEX_OWNER,
                          'packages': packages or {}}}

    def preview_import(self, source):
        """R-076 (lane14 SKILL-IMPORT, issue #134): diff-просмотр пакета ДО установки — никаких записей на диск.

        scan (injection fail closed) + sha256 + manifest verify (если есть — всегда) + sandbox contract
        (lazy, fail closed если недоступен) + contract validate + unified diff vs текущей установки.
        Возвращает single-use `review_token` (TTL 15 мин, привязка к source + content hash),
        который можно предъявить в `import_package(review_token=...)`.
        """
        src = str(source or '').strip()
        if not src:
            return {'success': False, 'code': 'invalid_source',
                    'error': 'source required (local package directory or .zip)'}

        def _current(name):
            try:
                if self.get(name) is not None:
                    cur = self.source(name)
                    return {SKILL_MD: cur[0], TOOL_SCHEMA: cur[1]}
            except Exception:
                pass
            return {}

        rep = import_guard.review_package(src, self.base, current_provider=_current)
        out = {'success': bool(rep.get('ok')), 'code': rep.get('code'), 'error': rep.get('error'),
               'source': rep.get('source'), 'name': rep.get('name'), 'version': rep.get('version'),
               'files': rep.get('files'), 'content_hash': rep.get('content_hash'),
               'diff': rep.get('diff'), 'changed': rep.get('changed'), 'errors': rep.get('errors') or [],
               'signed': bool(rep.get('signed')), 'checks': rep.get('checks')}
        if rep.get('files'):
            issued = self._reviews.issue(rep['source'], rep['content_hash'])
            out['review_token'] = issued['token']
            out['review_token_ttl'] = issued['ttl']
        return out

    def validate_installed(self, name):
        """R-076: rev/validate установленного пакета — sha256 файлов на диске vs index.json (read-only, fail closed report)."""
        try:
            p = self.skill_path(name)
        except ValueError as e:
            return {'success': False, 'code': 'invalid_name', 'error': str(e)}
        if not os.path.isdir(p) or is_link_or_reparse(p):
            return {'success': False, 'code': 'not_found', 'error': 'skill not found: %s' % name}
        packages, err = self._load_index()
        if err:
            return {'success': False, 'code': 'index_unavailable', 'error': err}
        entry = packages.get(name) if isinstance(packages, dict) else None
        actual = {}
        for rel in (SKILL_MD, TOOL_SCHEMA):
            fp = os.path.join(p, rel)
            if os.path.isfile(fp) and not is_link_or_reparse(fp):
                actual[rel] = _sha256_file(fp)
        if not isinstance(entry, dict):
            return {'success': True, 'ok': True, 'indexed': False, 'name': name,
                    'note': 'not in index (local create/update)', 'files': actual}
        expected = entry.get('files') if isinstance(entry.get('files'), dict) else {}
        mismatches = {}
        for rel in sorted(set(expected) | set(actual)):
            if expected.get(rel) != actual.get(rel):
                mismatches[rel] = {'expected': expected.get(rel), 'actual': actual.get(rel)}
        rec = self.get(name)
        valid = bool(rec is not None and rec.valid)
        return {'success': True, 'ok': not mismatches and valid, 'indexed': True, 'name': name,
                'rev': entry.get('rev'), 'version': entry.get('version', ''),
                'mismatches': mismatches, 'valid': valid,
                'errors': list(rec.errors) if rec is not None else ['not loaded']}

    def import_package(self, source, source_label=None, signed=False, review_token=None, sandbox_verified=False):
        """SKILL-04 (R-041) + R-076 (lane14 SKILL-IMPORT, issue #134): импорт пакета БЕЗ доверия к коду.

        Пакет = данные (skill.md + tool.schema.json [+ manifest.json]); код пакета никогда не исполняется.
        Пайплайн (все шаги fail closed, `core/skills/import_guard.py`):
        scan (allowlist + symlink/reparse + zip-traversal + лимиты) → sha256/content hash →
        [review_token: single-use, привязка к source+hash] → manifest.json: подпись+hash проверяются ВСЕГДА
        (verified → signed=True) → sandbox-контракт `core.sandbox.verify_package` (lazy; недоступен → fail closed;
        `sandbox_verified=True` — sandbox уже проверен вызывающим, например marketplace) →
        contract validate → staging → rev-бэкап → запись → повторный hash установленных файлов (rev/validate
        обязателен, mismatch → rollback `hash_mismatch`) → index.json {files sha256, rev, revs, signed, ...} + audit.

        R-075 (lane12 SKILL2): пакеты с file-skill capabilities (`files.*`) принимаются ТОЛЬКО как signed
        marketplace package — иначе fail closed `marketplace_required`.
        Разрешения по умолчанию минимальные: импортированный пакет без явного access → READ (R-076).
        """
        src = os.path.realpath(str(source or '').strip())
        files, code, report = import_guard.scan_package(src, allow_manifest=True)
        if files is None:
            return {'success': False, 'code': code,
                    'error': report[-1] if report else (code or 'invalid source'), 'errors': list(report)}
        hashes = import_guard.hash_files(files)
        content_hash = import_guard.content_hash_of(hashes)
        if review_token is not None:
            ok_tok, terr = self._reviews.consume(review_token, src, content_hash)
            if not ok_tok:
                return {'success': False, 'code': 'review_token_invalid', 'error': terr}
        # вызывающий (marketplace после rev/validate, или signed=True) уже проверил sandbox-контракт
        caller_verified = sandbox_verified or signed
        manifest = import_guard.verify_manifest(src, self.base)
        if manifest.get('present') and not manifest.get('ok'):
            return {'success': False, 'code': manifest.get('reason') or 'signature_invalid',
                    'error': 'manifest verification failed (fail closed, R-076): %s' % manifest.get('reason')}
        if manifest.get('present') and manifest.get('ok'):
            signed = True
        sandbox_info = {'ok': True, 'reason': 'verified_by_caller', 'signer': ''}
        if not caller_verified:
            sv = import_guard.sandbox_verify(src)
            sandbox_info = {'ok': bool(sv.get('ok')), 'reason': sv.get('reason') or '',
                            'signer': sv.get('signer') or ''}
            if sv.get('reason') in import_guard.SANDBOX_FAIL_CLOSED_REASONS:
                return {'success': False, 'code': sv['reason'],
                        'error': 'sandbox contract fail closed (R-076): %s' % sv['reason']}
            if signed and not sv.get('ok'):
                return {'success': False, 'code': sv.get('reason') or 'sandbox_rejected',
                        'error': 'sandbox rejected signed package: %s' % (sv.get('reason') or '')}
            if signed and sv.get('hash') and manifest.get('hash') and sv['hash'] != manifest['hash']:
                return {'success': False, 'code': 'hash_mismatch',
                        'error': 'sandbox hash does not match manifest hash'}
        try:
            content = files[SKILL_MD].decode('utf-8')
            schema_text = files[TOOL_SCHEMA].decode('utf-8')
        except UnicodeDecodeError as e:
            return {'success': False, 'code': 'invalid_package',
                    'error': 'package files must be UTF-8: %s' % e}
        errors, meta, _schema = self._validate_pair(None, content, schema_text, allow_file_caps=signed)
        name = meta.get('name') if isinstance(meta, dict) else None
        if not isinstance(name, str) or not RP_SKILL_ID.match(name or ''):
            errors.append('package skill name is invalid: %r' % (name,))
        blocked = self._file_caps_blocked(meta)
        if blocked and not signed:
            return {'success': False, 'code': 'marketplace_required',
                    'error': 'file-skill capability %r in package %r: unsigned local import is forbidden — '
                             'install via signed marketplace package (rev/validate obligatory, R-075)'
                             % (blocked, name)}
        if errors:
            return {'success': False, 'code': 'invalid_skill', 'errors': errors}
        checks = {'injection': {'ok': True, 'reason': 'ok', 'files': sorted(files)},
                  'manifest': {'present': bool(manifest.get('present')), 'ok': manifest.get('ok'),
                               'reason': manifest.get('reason'), 'signer': manifest.get('signer'),
                               'hash': manifest.get('hash')},
                  'sandbox': sandbox_info,
                  'access_default': DEFAULT_ACCESS}
        staging = os.path.join(self.skills_dir, '.staging', name)
        shutil.rmtree(staging, ignore_errors=True)
        os.makedirs(staging, exist_ok=True)
        try:
            for rel in sorted(files):
                fp = os.path.join(staging, rel)
                fd = os.open(fp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_BINARY', 0)
                             | getattr(os, 'O_NOFOLLOW', 0), 0o600)
                with os.fdopen(fd, 'wb') as f:
                    f.write(files[rel])
            p = self.skill_path(name)
            exists = os.path.isdir(p) and not is_link_or_reparse(p)
            diff = self.preview_diff(name, content, schema_text)['diff']
            rev = time.strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]

            def _rollback():
                if exists:
                    self._restore_backup(name, rev)
                else:
                    shutil.rmtree(p, ignore_errors=True)
                shutil.rmtree(staging, ignore_errors=True)
                self._sync()

            if exists:
                self._backup_current(name, rev)
                shutil.rmtree(p, ignore_errors=True)
            os.makedirs(p, exist_ok=True)
            if is_link_or_reparse(p):
                shutil.rmtree(p, ignore_errors=True)
                shutil.rmtree(staging, ignore_errors=True)
                return {'success': False, 'code': 'invalid_path',
                        'error': 'skill path is a link/reparse point'}
            for rel in sorted(files):
                shutil.copyfile(os.path.join(staging, rel), os.path.join(p, rel))
            shutil.rmtree(staging, ignore_errors=True)
            self._sync()
            rec = self._cache.get(name)
            if rec is None or rec.errors:
                _rollback()
                return {'success': False, 'code': 'invalid_skill', 'rolled_back': exists,
                        'errors': rec.errors if rec else ['load failed']}
            # R-076: rev/validate обязателен — повторно хэшируем установленные файлы и сверяем с пакетом
            installed = {rel: _sha256_file(os.path.join(p, rel)) for rel in (SKILL_MD, TOOL_SCHEMA)}
            if installed != {rel: hashes[rel] for rel in (SKILL_MD, TOOL_SCHEMA)}:
                _rollback()
                return {'success': False, 'code': 'hash_mismatch', 'rolled_back': exists,
                        'error': 'installed files hash mismatch after import (fail closed)'}
            packages, ierr = self._load_index()
            if ierr:
                _rollback()
                return {'success': False, 'code': 'index_unavailable', 'error': ierr}
            prev = packages.get(name) if isinstance(packages.get(name), dict) else {}
            revs = [r for r in (prev.get('revs') or ([prev['rev']] if prev.get('rev') else []))
                    if isinstance(r, str)]
            revs.append(rev)
            entry = {
                'version': meta.get('version', ''),
                'files': installed,
                'source': source_label or src,
                'imported_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
                'rev': rev,
                'revs': revs[-50:],
                'signed': signed,
                'manifest_hash': manifest.get('hash') if manifest.get('present') else None,
                'content_hash': content_hash,
            }
            packages[name] = entry
            self._save_index(packages)
            self._index_sig = None
            try:
                from . import provenance
                provenance.record(self.base, {
                    'event': 'import', 'name': name, 'version': entry['version'], 'rev': rev,
                    'source': entry['source'], 'hash': content_hash, 'signed': signed,
                    'signer': manifest.get('signer'), 'sandbox': sandbox_info.get('reason') or 'ok',
                    'reviewed': review_token is not None,
                })
            except Exception:
                pass
            return {'success': True, 'name': name, 'rev': rev, 'diff': diff, 'entry': entry,
                    'checks': checks, 'skill': rec.public(details=True)}
        except ValueError as e:
            shutil.rmtree(staging, ignore_errors=True)
            return {'success': False, 'code': 'invalid_name', 'error': str(e)}
        except Exception as e:
            shutil.rmtree(staging, ignore_errors=True)
            return {'success': False, 'code': 'import_failed', 'error': str(e)[:200]}

    def install_marketplace_package(self, path):
        """MKT-01 (R-062, lane8 MKT, issue #119): install пакета marketplace — подпись/hash/revocation
        проверяются ДО распаковки в data/skills (core/skills/marketplace, lazy-import; fail closed)."""
        from . import marketplace as _mkt
        return _mkt.install_package(path, mgr=self)


_manager = None
_manager_lock = threading.Lock()


def get_skill_manager():
    """Lazy singleton на <base>/data/skills (как core.plugins.routes.get_manager); тесты \u2014 через set_skill_manager()."""
    global _manager
    with _manager_lock:
        if _manager is None:
            base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            _manager = SkillManager(base)
        return _manager


def set_skill_manager(m):
    global _manager
    with _manager_lock:
        _manager = m
