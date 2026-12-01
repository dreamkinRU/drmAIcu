# -*- coding: utf-8 -*-
"""core.skills.marketplace — MKT-01 (R-062, lane8 MKT, issue #119): локальный маркетплейс пакетов навыков
с подписью/verification. v1.0 — БЕЗ публикации (ADR-07): импорт только из локальной папки или .zip,
никаких внешних URL (SSRF-guard `guards.validate_url` на любом внешнем вводе).

Пакет = каталог или .zip с файлами `skill.md` + `tool.schema.json` + `manifest.json` (подпись + hash).
Манифест: `{schema_version, package{name,version}, files{rel: sha256}, hash, signature{alg,key_id,value}}`;
content hash = sha256(canonical JSON payload), подпись = HMAC-SHA256(key, hash), ключи — локальные
32-байтные файлы `data/skills/marketplace/keys/<key_id>.key` (gitignored, 0600, O_EXCL|O_NOFOLLOW).

Fail closed: неподписанный/повреждённый пакет (missing_manifest / hash_mismatch / signature_invalid /
unknown_key / injection_rejected) НЕ устанавливается; rev/validate обязателен. Revocation (R-063):
пакет из revoked-листа не ставится и удаляется из индекса (+ установленный навык удаляется из data/skills).

Sandbox-контракт (lane5, вливется первым): `from core.sandbox import verify_package` →
`verify_package(path) -> {ok, reason, signer, hash}` — lazy-import; если модуль недоступен → fail closed
(`sandbox_unavailable`). Хеш sandbox сверяется с хешем манифеста.

Хранилища (STORAGE_CONTRACT envelope, atomic replace, fail closed на unknown schema_version):
`data/skills/marketplace/index.json` (packages), `revoked.json` (revoked-лист), `audit.jsonl`
(append-only, core/skills/provenance.py), `keys/` и `.staging/` — gitignored.

Экспорты (контракт issue #119): `sign_package(path, key_id)`, `verify_package_manifest(path) -> dict`,
`install_package(path) -> dict` (fail closed без валидной подписи), `revoke(package_id)` +
`list_packages()`, `chain(package_id)`, `audit_tail(n)`, `generate_key(key_id)`, singleton
`get_marketplace()` / `set_marketplace()` (как в core/skills/manager.py).

R-181 (lane58, issue #232, волна 10): поверх signing — `preview_install(path)` (single-use review_token,
как R-146), `install_package(path, review_token=...)` (обязателен при update), `verify_installed(package_id)`,
`packs()`, `rollback_pack(package_id, rev=None)`.
"""
import hashlib
import hmac
import json
import os
import re
import shutil
import threading
import time
import uuid
import zipfile

from guards import (atomic_write_json, is_link_or_reparse, load_json_storage, storage_envelope,
                    storage_write_guard)

from .manager import (MAX_SCHEMA_BYTES, MAX_SKILL_MD_BYTES, PACKAGE_ALLOWED_FILES, SKILL_MD,
                      TOOL_SCHEMA, _sha256_text)
from .models import RP_SKILL_ID, RP_VERSION, parse_frontmatter
from . import provenance

MANIFEST = 'manifest.json'
MKT_SCHEMA_VERSION = 1
MKT_OWNER = 'core/skills/marketplace'
SIG_ALG = 'HMAC-SHA256'
KEY_BYTES = 32
MAX_MANIFEST_BYTES = 64 * 1024
PACKAGE_ALLOWED = frozenset(PACKAGE_ALLOWED_FILES) | {MANIFEST}
RP_KEY_ID = re.compile(r'^[a-z][a-z0-9_-]{0,63}$')
RP_SHA256 = re.compile(r'^[0-9a-f]{64}$')


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _canonical_payload(name, version, files):
    return json.dumps({
        'schema_version': MKT_SCHEMA_VERSION,
        'package': {'name': name, 'version': version},
        'files': dict(files),
    }, sort_keys=True, separators=(',', ':'))


def _content_hash(name, version, files):
    return _sha256_text(_canonical_payload(name, version, files))


def _audit(base, event):
    """Best-effort audit-запись (как _index_upsert в manager): падение аудита не роняет операцию."""
    try:
        provenance.record(base, event)
    except Exception:
        pass


def _sandbox_verify(path):
    """lane5-контракт: lazy `from core.sandbox import verify_package`; недоступен → fail closed."""
    try:
        from core.sandbox import verify_package as _vp
    except Exception:
        return {'ok': False, 'reason': 'sandbox_unavailable'}
    try:
        r = _vp(str(path))
    except Exception:
        return {'ok': False, 'reason': 'sandbox_error'}
    if not isinstance(r, dict):
        return {'ok': False, 'reason': 'sandbox_error'}
    r.setdefault('ok', False)
    r.setdefault('reason', '')
    return r


class Marketplace:
    def __init__(self, base_dir):
        self.base = os.path.abspath(base_dir)
        self.dir = os.path.join(self.base, 'data', 'skills', 'marketplace')
        os.makedirs(self.dir, exist_ok=True)
        for sub in ('keys', '.staging'):
            os.makedirs(os.path.join(self.dir, sub), exist_ok=True)
        self.index_path = os.path.join(self.dir, 'index.json')
        self.revoked_path = os.path.join(self.dir, 'revoked.json')
        self._lock = threading.RLock()

    # ------------------------------------------------------------- keys

    def _key_path(self, key_id):
        if not isinstance(key_id, str) or not RP_KEY_ID.match(key_id):
            raise ValueError('invalid key_id: %r' % (key_id,))
        root = os.path.realpath(os.path.join(self.dir, 'keys'))
        p = os.path.realpath(os.path.join(root, key_id + '.key'))
        if os.path.dirname(p) != root:
            raise ValueError('key path escapes keys dir: %r' % (key_id,))
        return p

    def generate_key(self, key_id):
        """Создать локальный ключ подписи (os.urandom(32), O_EXCL|O_NOFOLLOW, 0600). -> dict"""
        try:
            p = self._key_path(key_id)
        except ValueError as e:
            return {'success': False, 'code': 'invalid_key_id', 'error': str(e)}
        if os.path.exists(p) and not is_link_or_reparse(p):
            return {'success': True, 'key_id': key_id, 'created': False, 'path': p}
        if is_link_or_reparse(p):
            return {'success': False, 'code': 'invalid_key', 'error': 'key path is a link/reparse point'}
        os.makedirs(os.path.dirname(p), exist_ok=True)
        fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_BINARY', 0)
                     | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            os.write(fd, os.urandom(KEY_BYTES))
            os.fsync(fd)
        finally:
            os.close(fd)
        return {'success': True, 'key_id': key_id, 'created': True, 'path': p}

    def _load_key(self, key_id):
        try:
            p = self._key_path(key_id)
        except ValueError:
            return None
        if not os.path.isfile(p) or is_link_or_reparse(p):
            return None
        try:
            with open(p, 'rb') as f:
                key = f.read()
        except OSError:
            return None
        return key if len(key) == KEY_BYTES else None

    def list_keys(self):
        kdir = os.path.join(self.dir, 'keys')
        try:
            return sorted(n[:-4] for n in os.listdir(kdir) if n.endswith('.key'))
        except OSError:
            return []

    # ------------------------------------------------------------- storage (envelope, fail closed)

    def _load_json(self, path):
        res = load_json_storage(path, MKT_SCHEMA_VERSION)
        if res['state'] == 'OK':
            return res['data'], None
        if res['state'] == 'MISSING':
            return {}, None
        return None, '%s: %s' % (res['state'], res.get('error', ''))

    def _packages(self):
        data, err = self._load_json(self.index_path)
        if err:
            return None, err
        packages = data.get('packages') if isinstance(data, dict) else {}
        return (packages if isinstance(packages, dict) else {}), None

    def _save_packages(self, packages):
        atomic_write_json(self.index_path,
                          storage_envelope(MKT_OWNER, {'packages': packages}, MKT_SCHEMA_VERSION))

    def _revoked(self):
        data, err = self._load_json(self.revoked_path)
        if err:
            return None, err
        revoked = data.get('revoked') if isinstance(data, dict) else {}
        return (revoked if isinstance(revoked, dict) else {}), None

    def _save_revoked(self, revoked):
        atomic_write_json(self.revoked_path,
                          storage_envelope(MKT_OWNER, {'revoked': revoked}, MKT_SCHEMA_VERSION))

    # ------------------------------------------------------------- package reading (dir | zip)

    def _read_package(self, path):
        """-> (files: dict[rel, bytes], err: str|None). Только skill.md/tool.schema.json/manifest.json (root),
        никаких links/reparse/zip-traversal/symlink-entries — иначе injection_rejected."""
        p = os.path.realpath(str(path or ''))
        if not p or not os.path.exists(p) or is_link_or_reparse(p):
            return None, 'not_found'
        if os.path.isdir(p):
            files = {}
            for root, dirs, names in os.walk(p):
                for d in dirs:
                    if is_link_or_reparse(os.path.join(root, d)):
                        return None, 'injection_rejected'
                for fn in names:
                    fp = os.path.join(root, fn)
                    rel = os.path.relpath(fp, p).replace(os.sep, '/')
                    if rel not in PACKAGE_ALLOWED:
                        return None, 'injection_rejected'
                    if is_link_or_reparse(fp) or not os.path.isfile(fp):
                        return None, 'injection_rejected'
                    cap = MAX_MANIFEST_BYTES if rel == MANIFEST else (
                        MAX_SKILL_MD_BYTES if rel == SKILL_MD else MAX_SCHEMA_BYTES)
                    if os.path.getsize(fp) > cap:
                        return None, 'injection_rejected'
                    with open(fp, 'rb') as f:
                        files[rel] = f.read()
            return files, None
        if os.path.isfile(p) and p.lower().endswith('.zip'):
            files = {}
            try:
                with zipfile.ZipFile(p) as z:
                    for info in z.infolist():
                        name = info.filename.replace('\\', '/')
                        if name.endswith('/'):
                            continue
                        if name not in PACKAGE_ALLOWED:
                            return None, 'injection_rejected'
                        if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                            return None, 'injection_rejected'
                        if name in files:
                            return None, 'injection_rejected'
                        cap = MAX_MANIFEST_BYTES if name == MANIFEST else (
                            MAX_SKILL_MD_BYTES if name == SKILL_MD else MAX_SCHEMA_BYTES)
                        if info.file_size > cap:
                            return None, 'injection_rejected'
                        files[name] = z.read(info)
            except zipfile.BadZipFile:
                return None, 'invalid_package'
            except OSError:
                return None, 'invalid_package'
            return files, None
        return None, 'invalid_package'

    # ------------------------------------------------------------- manifest verify (fail closed)

    def verify_package_manifest(self, path):
        """-> {ok, reason, signer, hash, package, files, alg}. Fail closed: любая ошибка → ok=False."""
        files, err = self._read_package(path)
        if err:
            return {'ok': False, 'reason': err, 'signer': None, 'hash': None}
        raw = files.get(MANIFEST)
        if raw is None:
            return {'ok': False, 'reason': 'missing_manifest', 'signer': None, 'hash': None}
        try:
            m = json.loads(raw.decode('utf-8'))
        except Exception:
            return {'ok': False, 'reason': 'manifest_invalid', 'signer': None, 'hash': None}
        if not isinstance(m, dict) or m.get('schema_version') != MKT_SCHEMA_VERSION:
            return {'ok': False, 'reason': 'unknown_schema', 'signer': None, 'hash': None}
        pkg = m.get('package')
        mf = m.get('files')
        sig = m.get('signature')
        if (not isinstance(pkg, dict) or not isinstance(pkg.get('name'), str)
                or not RP_SKILL_ID.match(pkg['name']) or not isinstance(pkg.get('version'), str)
                or not RP_VERSION.match(pkg['version'])):
            return {'ok': False, 'reason': 'manifest_invalid', 'signer': None, 'hash': None}
        if (not isinstance(mf, dict) or set(mf) != set(PACKAGE_ALLOWED_FILES)
                or not all(isinstance(v, str) and RP_SHA256.match(v) for v in mf.values())):
            return {'ok': False, 'reason': 'manifest_invalid', 'signer': None, 'hash': None}
        if (not isinstance(sig, dict) or sig.get('alg') != SIG_ALG
                or not isinstance(sig.get('key_id'), str) or not RP_KEY_ID.match(sig['key_id'])
                or not isinstance(sig.get('value'), str) or not RP_SHA256.match(sig['value'])):
            return {'ok': False, 'reason': 'manifest_invalid', 'signer': None, 'hash': None}
        if not isinstance(m.get('hash'), str) or not RP_SHA256.match(m['hash']):
            return {'ok': False, 'reason': 'manifest_invalid', 'signer': None, 'hash': None}
        for rel in PACKAGE_ALLOWED_FILES:
            if rel not in files:
                return {'ok': False, 'reason': 'invalid_package', 'signer': None, 'hash': None}
            if _sha256_bytes(files[rel]) != mf[rel]:
                return {'ok': False, 'reason': 'hash_mismatch', 'signer': None, 'hash': None}
        content_hash = _content_hash(pkg['name'], pkg['version'], mf)
        if m['hash'] != content_hash:
            return {'ok': False, 'reason': 'manifest_invalid', 'signer': None, 'hash': None}
        key = self._load_key(sig['key_id'])
        if key is None:
            return {'ok': False, 'reason': 'unknown_key', 'signer': None, 'hash': None}
        expected = hmac.new(key, content_hash.encode('ascii'), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, sig['value']):
            return {'ok': False, 'reason': 'signature_invalid', 'signer': None, 'hash': None}
        return {'ok': True, 'reason': 'ok', 'signer': sig['key_id'], 'key_id': sig['key_id'],
                'hash': content_hash, 'alg': SIG_ALG,
                'package': {'name': pkg['name'], 'version': pkg['version']},
                'files': dict(mf)}

    # ------------------------------------------------------------- sign

    def sign_package(self, path, key_id):
        """Подписать пакет (dir → manifest.json в каталог; .zip → рядом `<stem>.signed.zip`).
        Ключ создаётся локально, если его ещё нет (key_created=True)."""
        if not isinstance(key_id, str) or not RP_KEY_ID.match(key_id):
            return {'success': False, 'code': 'invalid_key_id',
                    'error': 'key_id must match [a-z][a-z0-9_-]{0,63}'}
        files, err = self._read_package(path)
        if err:
            return {'success': False, 'code': err, 'error': 'cannot read package: %s' % err}
        if SKILL_MD not in files or TOOL_SCHEMA not in files:
            return {'success': False, 'code': 'invalid_package',
                    'error': 'package must contain %s + %s' % (SKILL_MD, TOOL_SCHEMA)}
        try:
            meta, _body, fm_errors = parse_frontmatter(files[SKILL_MD].decode('utf-8'))
        except Exception as e:
            return {'success': False, 'code': 'invalid_package', 'error': 'skill.md unreadable: %s' % e}
        if fm_errors or not isinstance(meta, dict):
            return {'success': False, 'code': 'invalid_package',
                    'errors': fm_errors or ['skill.md frontmatter missing']}
        name = meta.get('name')
        version = meta.get('version')
        if not isinstance(name, str) or not RP_SKILL_ID.match(name):
            return {'success': False, 'code': 'invalid_package', 'error': 'invalid skill name: %r' % (name,)}
        if not isinstance(version, str) or not RP_VERSION.match(version):
            return {'success': False, 'code': 'invalid_package', 'error': 'invalid version: %r' % (version,)}
        payload_files = {rel: _sha256_bytes(files[rel]) for rel in PACKAGE_ALLOWED_FILES}
        content_hash = _content_hash(name, version, payload_files)
        g = self.generate_key(key_id)
        if not g.get('success'):
            return g
        key = self._load_key(key_id)
        sig_value = hmac.new(key, content_hash.encode('ascii'), hashlib.sha256).hexdigest()
        manifest = {
            'schema_version': MKT_SCHEMA_VERSION,
            'package': {'name': name, 'version': version},
            'files': payload_files,
            'hash': content_hash,
            'signature': {'alg': SIG_ALG, 'key_id': key_id, 'value': sig_value},
            'signed_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
        }
        src = os.path.realpath(str(path))
        if os.path.isdir(src):
            target = os.path.join(src, MANIFEST)
            if is_link_or_reparse(target):
                return {'success': False, 'code': 'injection_rejected', 'error': 'manifest.json is a link'}
            atomic_write_json(target, manifest)
            signed_path = src
        else:
            out = src[:-4] + '.signed.zip' if src.lower().endswith('.zip') else src + '.signed.zip'
            if is_link_or_reparse(out):
                return {'success': False, 'code': 'injection_rejected', 'error': 'signed zip path is a link'}
            tmp = out + '.tmp.' + uuid.uuid4().hex[:8]
            try:
                with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as z:
                    for rel in sorted(PACKAGE_ALLOWED_FILES):
                        info = zipfile.ZipInfo(rel, date_time=(1980, 1, 1, 0, 0, 0))
                        info.external_attr = 0o600 << 16
                        z.writestr(info, files[rel])
                    info = zipfile.ZipInfo(MANIFEST, date_time=(1980, 1, 1, 0, 0, 0))
                    info.external_attr = 0o600 << 16
                    z.writestr(info, json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
                os.replace(tmp, out)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
            signed_path = out
        pid = '%s@%s' % (name, version)
        _audit(self.base, {
            'event': 'sign', 'package_id': pid, 'name': name, 'version': version,
            'hash': content_hash, 'signer': key_id, 'source': str(path),
        })
        return {'success': True, 'package_id': pid, 'name': name, 'version': version,
                'hash': content_hash, 'signer': key_id, 'key_created': g.get('created', False),
                'signed_path': signed_path, 'manifest': manifest}

    # ------------------------------------------------------------- install (fail closed)

    def install_package(self, path, mgr=None, review_token=None):
        """Установка подписанного пакета в data/skills (R-062) + R-181 (b, lane58, issue #232):
        опциональный single-use `review_token` (выдан preview_install, привязка к realpath(source)+content hash,
        как R-146); обязателен для UPDATE уже установленного навыка (fail closed `review_token_required`).
        Fail closed: без валидной подписи — отказ;
        sandbox-контракт lane5 обязателен (недоступен → sandbox_unavailable); revoked → revoked."""
        v = self.verify_package_manifest(path)
        if not v.get('ok'):
            _audit(self.base, {
                'event': 'install_rejected', 'reason': v.get('reason'),
                'source': str(path or ''), 'signer': None, 'hash': None,
            })
            return {'success': False, 'code': v.get('reason', 'signature_invalid'),
                    'error': 'package verification failed: %s' % v.get('reason')}
        pid = '%s@%s' % (v['package']['name'], v['package']['version'])
        sv = _sandbox_verify(path)
        if not sv.get('ok'):
            _audit(self.base, {
                'event': 'install_rejected', 'package_id': pid, 'name': v['package']['name'],
                'version': v['package']['version'], 'reason': sv.get('reason') or 'sandbox_rejected',
                'signer': v['signer'], 'hash': v['hash'], 'source': str(path or ''),
            })
            return {'success': False, 'code': sv.get('reason') or 'sandbox_rejected',
                    'error': 'sandbox rejected package: %s' % (sv.get('reason') or '')}
        if sv.get('hash') and sv['hash'] != v['hash']:
            _audit(self.base, {
                'event': 'install_rejected', 'package_id': pid, 'name': v['package']['name'],
                'version': v['package']['version'], 'reason': 'hash_mismatch',
                'signer': v['signer'], 'hash': v['hash'], 'source': str(path or ''),
            })
            return {'success': False, 'code': 'hash_mismatch',
                    'error': 'sandbox hash does not match manifest hash'}
        for sp in (self.index_path, self.revoked_path):
            gerr = storage_write_guard(sp, MKT_SCHEMA_VERSION)
            if gerr:
                _audit(self.base, {'event': 'install_rejected', 'package_id': pid,
                                  'reason': 'index_unavailable', 'signer': v['signer'],
                                  'hash': v['hash'], 'source': str(path or '')})
                return {'success': False, 'code': 'index_unavailable', 'error': gerr}
        revoked, rerr = self._revoked()
        if rerr:
            return {'success': False, 'code': 'revoked_unavailable', 'error': rerr}
        names_revoked = {r.get('name') for r in revoked.values() if isinstance(r, dict)}
        if pid in revoked or v['package']['name'] in names_revoked:
            _audit(self.base, {
                'event': 'install_rejected', 'package_id': pid, 'name': v['package']['name'],
                'version': v['package']['version'], 'reason': 'revoked',
                'signer': v['signer'], 'hash': v['hash'], 'source': str(path or ''),
            })
            return {'success': False, 'code': 'revoked',
                    'error': 'package is revoked: %s' % pid}
        if mgr is None:
            from .manager import get_skill_manager
            mgr = get_skill_manager()
        # R-181 (b): single-use review_token (как R-146); обязателен для update установленного навыка
        is_update = mgr.get(v['package']['name']) is not None
        if review_token is not None:
            files_tok, err_tok = self._read_package(path)
            if err_tok:
                return {'success': False, 'code': err_tok, 'error': 'cannot re-read package: %s' % err_tok}
            from . import import_guard
            ch = import_guard.content_hash_of(import_guard.hash_files(files_tok))
            ok_tok, terr = mgr._reviews.consume(review_token, os.path.realpath(str(path)), ch)
            if not ok_tok:
                _audit(self.base, {
                    'event': 'install_rejected', 'package_id': pid, 'name': v['package']['name'],
                    'version': v['package']['version'], 'reason': 'review_token_invalid',
                    'signer': v['signer'], 'hash': v['hash'], 'source': str(path or ''),
                })
                return {'success': False, 'code': 'review_token_invalid', 'error': terr}
        elif is_update:
            _audit(self.base, {
                'event': 'install_rejected', 'package_id': pid, 'name': v['package']['name'],
                'version': v['package']['version'], 'reason': 'review_token_required',
                'signer': v['signer'], 'hash': v['hash'], 'source': str(path or ''),
            })
            return {'success': False, 'code': 'review_token_required',
                    'error': 'update of installed skill %r requires single-use review_token '
                             'from install preview (R-146/R-181)' % v['package']['name'],
                    'update': True}
        files, err = self._read_package(path)
        if err:
            return {'success': False, 'code': err, 'error': 'cannot re-read package: %s' % err}
        staging = os.path.join(self.dir, '.staging', uuid.uuid4().hex)
        os.makedirs(staging, exist_ok=True)
        try:
            for rel in PACKAGE_ALLOWED_FILES:
                fp = os.path.join(staging, rel)
                fd = os.open(fp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_BINARY', 0)
                             | getattr(os, 'O_NOFOLLOW', 0), 0o600)
                with os.fdopen(fd, 'wb') as f:
                    f.write(files[rel])
            # R-075 (lane12 SKILL2): signed=True — package прошёл rev/validate (подпись + revocation + sandbox),
            # поэтому file-skill capabilities (files.*) допустимы; unsigned local import отклоняется manager'ом.
            # R-076 (lane14): sandbox-контракт уже проверен выше на исходном path → sandbox_verified=True.
            r = mgr.import_package(staging, source_label=str(path), signed=True, sandbox_verified=True)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        if not r.get('success'):
            _audit(self.base, {
                'event': 'install_rejected', 'package_id': pid, 'name': v['package']['name'],
                'version': v['package']['version'], 'reason': r.get('code') or 'import_failed',
                'signer': v['signer'], 'hash': v['hash'], 'source': str(path or ''),
            })
            return r
        author = ''
        try:
            meta, _b, _e = parse_frontmatter(files[SKILL_MD].decode('utf-8'))
            if isinstance(meta, dict) and isinstance(meta.get('author'), str):
                author = meta['author']
        except Exception:
            pass
        prov = provenance.provenance_record(
            pid, v['package']['name'], v['package']['version'], v['signer'], v['key_id'],
            str(path), v['hash'], v['files'], v['alg'],
            sandbox=sv.get('reason') or 'ok', author=author)
        try:
            with self._lock:
                packages, ierr = self._packages()
                if ierr:
                    raise RuntimeError(ierr)
                entry = {
                    'package_id': pid,
                    'name': v['package']['name'],
                    'version': v['package']['version'],
                    'hash': v['hash'],
                    'signer': v['signer'],
                    'key_id': v['key_id'],
                    'alg': v['alg'],
                    'source': str(path),
                    'installed_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
                    'files': dict(v['files']),
                    'provenance': prov,
                }
                packages[pid] = entry
                self._save_packages(packages)
        except Exception as e:
            # fail closed: индекс маркетплейса не записан -> откатываем установку навыка
            try:
                mgr.delete_skill(v['package']['name'])
            except Exception:
                pass
            _audit(self.base, {'event': 'install_rejected', 'package_id': pid,
                              'reason': 'index_unavailable', 'signer': v['signer'],
                              'hash': v['hash'], 'source': str(path or '')})
            return {'success': False, 'code': 'index_unavailable', 'error': str(e)[:200]}
        _audit(self.base, {
            'event': 'update' if is_update else 'install', 'package_id': pid, 'name': v['package']['name'],
            'version': v['package']['version'], 'hash': v['hash'], 'signer': v['signer'],
            'source': str(path), 'sandbox': sv.get('reason') or 'ok', 'provenance': prov,
            'reviewed': review_token is not None, 'update': is_update,
        })
        return {'success': True, 'package_id': pid, 'name': v['package']['name'],
                'version': v['package']['version'], 'hash': v['hash'], 'signer': v['signer'],
                'update': is_update, 'reviewed': review_token is not None,
                'entry': entry, 'rev': r.get('rev'), 'diff': r.get('diff'),
                'skill': r.get('skill')}

    # ------------------------------------------------------------- revocation (R-063)

    def revoke(self, package_id, reason=''):
        """Revocation пакета: revoked-лист + удаление из index.json + удаление установленного навыка
        из data/skills (с rev-бэкапом). Пакет с таким id/name больше не ставится (fail closed)."""
        pid_in = str(package_id or '').strip()
        if not pid_in:
            return {'success': False, 'code': 'invalid_package_id', 'error': 'package_id required'}
        by_name = '@' not in pid_in
        with self._lock:
            packages, ierr = self._packages()
            if ierr:
                return {'success': False, 'code': 'index_unavailable', 'error': ierr}
            revoked, rerr = self._revoked()
            if rerr:
                return {'success': False, 'code': 'revoked_unavailable', 'error': rerr}
            targets = []
            for pid, e in packages.items():
                if not isinstance(e, dict):
                    continue
                if pid == pid_in or (by_name and e.get('name') == pid_in):
                    targets.append((pid, e))
            if not targets and not by_name and pid_in in revoked:
                targets = [(pid_in, revoked[pid_in])]
            if not targets and by_name and pid_in in revoked:
                targets = [(pid_in, revoked[pid_in])]
            if not targets:
                return {'success': False, 'code': 'not_found',
                        'error': 'package not in marketplace index: %s' % pid_in}
            ts = time.strftime('%Y-%m-%dT%H:%M:%S')
            revoked_ids = []
            names = set()
            for pid, e in targets:
                name = e.get('name') or pid.split('@')[0]
                version = e.get('version', '')
                revoked[pid] = {'name': name, 'version': version, 'revoked_at': ts,
                                'reason': str(reason or ''), 'by': 'local'}
                revoked_ids.append(pid)
                names.add(name)
                packages.pop(pid, None)
            try:
                self._save_packages(packages)
                self._save_revoked(revoked)
            except Exception as e:
                return {'success': False, 'code': 'storage_error', 'error': str(e)[:200]}
        removed = []
        try:
            from .manager import get_skill_manager
            mgr = get_skill_manager()
            for name in sorted(names):
                if mgr.get(name) is not None:
                    dr = mgr.delete_skill(name)
                    if dr.get('success'):
                        removed.append(name)
        except Exception:
            pass
        for pid in revoked_ids:
            _audit(self.base, {
                'event': 'revoke', 'package_id': pid,
                'name': next((e.get('name') for p, e in targets if p == pid), ''),
                'reason': str(reason or ''), 'removed_skills': removed,
            })
        return {'success': True, 'revoked': revoked_ids, 'removed_skills': removed,
                'revoked_at': ts, 'reason': str(reason or '')}

    # ------------------------------------------------------------- rollback pack (R-181, lane58)

    def _resolve_package(self, package_id):
        """Поиск пакета в index по package_id или по имени (семантика как у revoke).
        Возвращает (pid, entry, packages, revoked, err)."""
        pid_in = str(package_id or '').strip()
        if not pid_in:
            return None, None, None, None, {'success': False, 'code': 'invalid_package_id',
                                            'error': 'package_id required'}
        by_name = '@' not in pid_in
        packages, ierr = self._packages()
        if ierr:
            return None, None, None, None, {'success': False, 'code': 'index_unavailable', 'error': ierr}
        revoked, rerr = self._revoked()
        if rerr:
            return None, None, None, None, {'success': False, 'code': 'revoked_unavailable', 'error': rerr}
        matches = [(pid, e) for pid, e in packages.items()
                   if isinstance(e, dict) and (pid == pid_in or (by_name and e.get('name') == pid_in))]
        if matches:
            # по имени — последний установленный (installed_at, затем порядок вставки), чтобы rollback откатывал свежую версию
            pid, e = max(enumerate(matches),
                         key=lambda t: (str(t[1][1].get('installed_at') or ''), t[0]))[1]
            return pid, e, packages, revoked, None
        if pid_in in revoked:
            return pid_in, revoked[pid_in], packages, revoked, None
        return None, None, packages, revoked, {'success': False, 'code': 'not_found',
                                               'error': 'package not in marketplace index: %s' % pid_in}

    def list_package_backups(self, package_id):
        """R-181 lane58, read-only: rev-бэкапы skill'а, связанного с пакетом (manager.list_backups)."""
        pid, entry, _packages, revoked, err = self._resolve_package(package_id)
        if err:
            return err
        if pid in revoked:
            return {'success': False, 'code': 'revoked', 'error': 'package is revoked: %s' % pid}
        name = entry.get('name') or pid.split('@')[0]
        from .manager import get_skill_manager
        mgr = get_skill_manager()
        return {'success': True, 'package_id': pid, 'name': name, 'backups': mgr.list_backups(name)}

    def rollback_package(self, package_id, reason=''):
        """R-181 lane58: откат установленного пакета к состоянию ДО его install — восстановление
        skill из последнего rev-бэкапа (manager.rollback_skill), отметка rolled_back в index, audit.
        Fail closed: invalid_package_id / index_unavailable / not_found / revoked / no_backup."""
        with self._lock:
            pid, entry, packages, revoked, err = self._resolve_package(package_id)
            if err:
                return err
            if pid in revoked:
                _audit(self.base, {'event': 'rollback_rejected', 'package_id': pid, 'reason': 'revoked'})
                return {'success': False, 'code': 'revoked', 'error': 'package is revoked: %s' % pid}
            name = entry.get('name') or pid.split('@')[0]
            from .manager import get_skill_manager
            mgr = get_skill_manager()
            r = mgr.rollback_skill(name)
            if not r.get('success'):
                _audit(self.base, {'event': 'rollback_rejected', 'package_id': pid,
                                  'reason': r.get('code')})
                return {'success': False, 'code': r.get('code') or 'rollback_failed',
                        'error': r.get('error', '')}
            ts = time.strftime('%Y-%m-%dT%H:%M:%S')
            entry['rolled_back'] = {'from_package': pid, 'restored_rev': r.get('restored_rev'),
                                    'at': ts, 'reason': str(reason or '')}
            # index должен отражать восстановленную версию, иначе verify_installed увидит mismatch
            restored = r.get('restored_rev')
            if restored:
                entry['version'] = restored
                try:
                    sp = mgr.skill_path(name)
                    files = {}
                    for rel in (SKILL_MD, TOOL_SCHEMA):
                        fp = os.path.join(sp, rel)
                        if os.path.isfile(fp) and not is_link_or_reparse(fp):
                            with open(fp, 'rb') as f:
                                files[rel] = _sha256_bytes(f.read())
                    if files:
                        entry['files'] = files
                except (ValueError, OSError):
                    pass
            try:
                self._save_packages(packages)
            except Exception as e:
                return {'success': False, 'code': 'storage_error', 'error': str(e)[:200]}
        _audit(self.base, {'event': 'rollback_package', 'package_id': pid, 'name': name,
                          'restored_rev': r.get('restored_rev'), 'reason': str(reason or '')})
        verify = self.verify_installed(pid, mgr=mgr)
        return {'success': True, 'package_id': pid, 'name': name,
                'restored_rev': r.get('restored_rev'), 'rolled_back': entry['rolled_back'],
                'skill': r.get('skill'), 'verify': verify}
    # ------------------------------------------------------------- R-181 (lane58, issue #232): verify/rollback_pack + review-token install/update


    def _revoked_names_ids(self):
        revoked, rerr = self._revoked()
        if rerr:
            return None, rerr
        ids = set(revoked)
        names = {r.get('name') for r in revoked.values() if isinstance(r, dict)}
        return (ids, names), None

    def verify_installed(self, package_id, mgr=None):
        """R-181 (a): verify установленного пакета — index vs revoked vs диск (sha256 файлов навыка).
        Read-only, fail closed report: ok=False при любой проблеме."""
        pid, entry, _pkgs, _rev, err = self._resolve_package(package_id)
        if err:
            return err
        if pid is None:
            return entry
        if mgr is None:
            from .manager import get_skill_manager
            mgr = get_skill_manager()
        rev, rerr = self._revoked_names_ids()
        if rerr:
            return {'success': False, 'code': 'revoked_unavailable', 'error': rerr}
        revoked_ids, revoked_names = rev
        name = entry.get('name') or ''
        pid_revoked = pid in revoked_ids or name in revoked_names
        if pid_revoked:
            # revoked-пакет отсутствует в index: verify fail-closed как not_found
            return {'success': False, 'code': 'not_found',
                    'error': 'package not in marketplace index: %s' % package_id}
        expected = entry.get('files') if isinstance(entry.get('files'), dict) else {}
        rec = mgr.get(name) if name else None
        installed = rec is not None
        actual = {}
        mismatches = {}
        if installed:
            try:
                p = mgr.skill_path(name)
                for rel in sorted(set(expected) | {SKILL_MD, TOOL_SCHEMA}):
                    fp = os.path.join(p, rel)
                    if os.path.isfile(fp) and not is_link_or_reparse(fp):
                        with open(fp, 'rb') as f:
                            actual[rel] = _sha256_bytes(f.read())
            except (ValueError, OSError):
                installed = False
        for rel in sorted(set(expected) | set(actual)):
            if expected.get(rel) != actual.get(rel):
                mismatches[rel] = {'expected': expected.get(rel), 'actual': actual.get(rel)}
        valid = bool(rec is not None and rec.valid)
        ok = bool(installed and not pid_revoked and not mismatches and valid)
        return {'success': True, 'ok': ok, 'package_id': pid, 'name': name,
                'version': entry.get('version', ''), 'hash': entry.get('hash'),
                'signer': entry.get('signer'), 'revoked': pid_revoked, 'installed': installed,
                'valid': valid, 'mismatches': mismatches,
                'errors': list(rec.errors) if rec is not None else ['not loaded']}

    def packs(self, mgr=None):
        """R-181 (a): витрина установленных пакетов — index + backups/revs навыка (read-only)."""
        packages, err = self._packages()
        if err:
            return {'success': False, 'code': 'index_unavailable', 'error': err}
        rev, rerr = self._revoked_names_ids()
        if rerr:
            return {'success': False, 'code': 'revoked_unavailable', 'error': rerr}
        revoked_ids, revoked_names = rev
        if mgr is None:
            from .manager import get_skill_manager
            mgr = get_skill_manager()
        out = []
        for pid, e in sorted((packages or {}).items()):
            if not isinstance(e, dict):
                continue
            name = e.get('name') or ''
            try:
                backups = mgr.list_backups(name) if name else []
            except Exception:
                backups = []
            out.append({
                'package_id': pid, 'name': name, 'version': e.get('version', ''),
                'hash': e.get('hash'), 'signer': e.get('signer'),
                'installed': mgr.get(name) is not None if name else False,
                'revoked': pid in revoked_ids or name in revoked_names,
                'installed_at': e.get('installed_at', ''),
                'backups': backups,
            })
        return {'success': True, 'packs': out}

    def rollback_pack(self, package_id, rev=None, mgr=None):
        """R-181 (a): rollback_pack — восстановить навык пакета из rev-бэкапа (последний или указанный `rev`),
        обновить index.json (rolled_back) + audit. Fail closed: not_found / not_installed / no_backup."""
        pid, entry, _pkgs, _rev, err = self._resolve_package(package_id)
        if err:
            return err
        if pid is None:
            return entry
        if mgr is None:
            from .manager import get_skill_manager
            mgr = get_skill_manager()
        name = entry.get('name') or ''
        if not name or mgr.get(name) is None:
            _audit(self.base, {'event': 'rollback_rejected', 'package_id': pid,
                              'reason': 'not_installed', 'name': name})
            return {'success': False, 'code': 'not_installed',
                    'error': 'skill not installed: %s (package %s)' % (name, pid)}
        r = mgr.rollback_skill(name, rev=rev)
        if not r.get('success'):
            _audit(self.base, {'event': 'rollback_rejected', 'package_id': pid, 'name': name,
                              'reason': r.get('code') or 'rollback_failed', 'rev': rev})
            return {'success': False, 'code': r.get('code') or 'rollback_failed',
                    'error': r.get('error', ''), 'package_id': pid}
        restored = r.get('restored_rev')
        with self._lock:
            packages, ierr = self._packages()
            if ierr:
                return {'success': False, 'code': 'index_unavailable', 'error': ierr}
            e = packages.get(pid)
            if isinstance(e, dict):
                e['rolled_back'] = {'rev': restored, 'at': time.strftime('%Y-%m-%dT%H:%M:%S'),
                                    'package_id': pid}
                packages[pid] = e
                try:
                    self._save_packages(packages)
                except Exception as ex:
                    return {'success': False, 'code': 'storage_error', 'error': str(ex)[:200]}
        # после rollback диск соответствует предыдущему rev — verify против записи того же имени,
        # чьи files совпадают с диском (приоритет у запрошенного pid)
        v = self.verify_installed(pid, mgr=mgr)
        if not v.get('ok'):
            packages_all, _perr = self._packages()
            for pid2, e2 in sorted((packages_all or {}).items()):
                if isinstance(e2, dict) and e2.get('name') == name and pid2 != pid:
                    v2 = self.verify_installed(pid2, mgr=mgr)
                    if v2.get('ok'):
                        v = v2
                        break
        _audit(self.base, {'event': 'rollback', 'package_id': pid, 'name': name,
                          'restored_rev': restored, 'requested_rev': rev,
                          'verify_ok': bool(v.get('ok'))})
        return {'success': True, 'package_id': pid, 'name': name, 'restored_rev': restored,
                'verify': v}

    def preview_install(self, path, mgr=None):
        """R-181 (b): preview install/update — verify manifest + sandbox + revoked + diff vs текущий +
        single-use review_token (привязка к realpath(source) + content hash, как R-146)."""
        if mgr is None:
            from .manager import get_skill_manager
            mgr = get_skill_manager()
        v = self.verify_package_manifest(path)
        if not v.get('ok'):
            return {'success': False, 'code': v.get('reason', 'signature_invalid'),
                    'error': 'package verification failed: %s' % v.get('reason')}
        pid = '%s@%s' % (v['package']['name'], v['package']['version'])
        sv = _sandbox_verify(path)
        if not sv.get('ok'):
            return {'success': False, 'code': sv.get('reason') or 'sandbox_rejected',
                    'error': 'sandbox rejected package: %s' % (sv.get('reason') or '')}
        rev, rerr = self._revoked_names_ids()
        if rerr:
            return {'success': False, 'code': 'revoked_unavailable', 'error': rerr}
        revoked_ids, revoked_names = rev
        if pid in revoked_ids or v['package']['name'] in revoked_names:
            return {'success': False, 'code': 'revoked', 'error': 'package is revoked: %s' % pid}
        files, err = self._read_package(path)
        if err:
            return {'success': False, 'code': err, 'error': 'cannot re-read package: %s' % err}
        from . import import_guard
        content_hash = import_guard.content_hash_of(import_guard.hash_files(files))
        name = v['package']['name']
        is_update = mgr.get(name) is not None
        diff = ''
        if is_update:
            try:
                diff = mgr.preview_diff(name, files[SKILL_MD].decode('utf-8'),
                                        files[TOOL_SCHEMA].decode('utf-8')).get('diff', '')
            except Exception:
                diff = ''
        issued = mgr._reviews.issue(os.path.realpath(str(path)), content_hash)
        return {'success': True, 'package_id': pid, 'name': name,
                'version': v['package']['version'], 'hash': v['hash'], 'signer': v['signer'],
                'update': is_update, 'diff': diff,
                'review_token': issued['token'], 'review_token_ttl': issued['ttl'],
                'checks': {'manifest': {'ok': True, 'signer': v['signer'], 'hash': v['hash']},
                           'sandbox': {'ok': True, 'reason': sv.get('reason') or 'ok'}}}

    # ------------------------------------------------------------- read API

    def list(self):
        packages, err = self._packages()
        if err:
            return {'success': False, 'code': 'index_unavailable', 'error': err}
        revoked, rerr = self._revoked()
        if rerr:
            return {'success': False, 'code': 'revoked_unavailable', 'error': rerr}
        return {'success': True,
                'marketplace': {'schema_version': MKT_SCHEMA_VERSION, 'owner': MKT_OWNER,
                                'packages': packages or {}, 'revoked': revoked or {},
                                'keys': self.list_keys()}}

    def chain(self, package_id):
        return provenance.chain(self.base, package_id=package_id)

    def audit_tail(self, n=200):
        return provenance.tail(self.base, n)


_marketplace = None
_marketplace_lock = threading.Lock()


def get_marketplace():
    """Lazy singleton на <base>/data/skills/marketplace (как get_skill_manager); тесты — через set_marketplace()."""
    global _marketplace
    with _marketplace_lock:
        if _marketplace is None:
            base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            _marketplace = Marketplace(base)
        return _marketplace


def set_marketplace(m):
    global _marketplace
    with _marketplace_lock:
        _marketplace = m


def sign_package(path, key_id, base_dir=None):
    return (get_marketplace() if base_dir is None else Marketplace(base_dir)).sign_package(path, key_id)


def verify_package_manifest(path, base_dir=None):
    return (get_marketplace() if base_dir is None else Marketplace(base_dir)).verify_package_manifest(path)


def install_package(path, mgr=None, review_token=None, base_dir=None):
    return (get_marketplace() if base_dir is None else Marketplace(base_dir)).install_package(
        path, mgr=mgr, review_token=review_token)


def preview_install(path, mgr=None, base_dir=None):
    return (get_marketplace() if base_dir is None else Marketplace(base_dir)).preview_install(path, mgr=mgr)


def verify_installed(package_id, mgr=None, base_dir=None):
    return (get_marketplace() if base_dir is None else Marketplace(base_dir)).verify_installed(package_id, mgr=mgr)


def packs(mgr=None, base_dir=None):
    return (get_marketplace() if base_dir is None else Marketplace(base_dir)).packs(mgr=mgr)


def rollback_pack(package_id, rev=None, mgr=None, base_dir=None):
    return (get_marketplace() if base_dir is None else Marketplace(base_dir)).rollback_pack(
        package_id, rev=rev, mgr=mgr)


def revoke(package_id, reason='', base_dir=None):
    return (get_marketplace() if base_dir is None else Marketplace(base_dir)).revoke(package_id, reason=reason)


def list_package_backups(package_id, base_dir=None):
    return (get_marketplace() if base_dir is None else Marketplace(base_dir)).list_package_backups(package_id)


def rollback_package(package_id, reason='', base_dir=None):
    return (get_marketplace() if base_dir is None else Marketplace(base_dir)).rollback_package(package_id, reason=reason)


def list_packages(base_dir=None):
    return (get_marketplace() if base_dir is None else Marketplace(base_dir)).list()
