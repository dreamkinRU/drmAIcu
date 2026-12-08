# -*- coding: utf-8 -*-
"""core.sandbox — OS-sandbox для сторонних Python-плагинов и MCP-servers (Phase D, §6 ROADMAP_CONSOLIDATED).

Lane5 SANDBOX (issue #116, R-060/R-061):
- R-060 · SANDBOX-01 (Windows, P1): AppContainer / restricted token — `windows.py`;
- R-061 · SANDBOX-02 (Linux, P2): namespaces + seccomp — `linux.py`;
- `policy.py` — SandboxPolicy: allowlist сети/файлов, trusted signers, per-plugin worker policy;
- `violations.py` — append-only journal нарушений + метрика `sandbox_violations_blocked` (OBS-01).

Контракт для lane8 (фиксируется здесь, не ломать):
- `verify_package(path: str) -> dict` — `{ok: bool, reason: str, signer: str, hash: str}`, fail closed при любой ошибке;
- `SandboxPolicy` — allowlist сети/файлов и изменения политики плагина;
- `check_runtime() -> dict` — какой OS-sandbox доступен на текущей ОС.

Local-first: изоляция процессов локальная, облако не используется. Nikakих внешних сетевых вызовов из sandbox-кода.
Runtime-хранилище — только `data/sandbox/**` (см. `data/sandbox/README.md`).
"""
import hashlib
import os
import sys
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SANDBOX_DIR = os.path.join(BASE, 'data', 'sandbox')
POLICY_PATH = os.path.join(SANDBOX_DIR, 'policy.json')
VIOLATIONS_PATH = os.path.join(SANDBOX_DIR, 'violations.jsonl')
CONFIG_PATH = os.path.join(SANDBOX_DIR, 'config.json')

MAX_PACKAGE_BYTES = 512 * 1024 * 1024
_CHUNK = 1024 * 1024


class SandboxBlocked(RuntimeError):
    """Fail-closed: политика требует OS-sandbox, но он недоступен/запрещён — запуск блокируется."""


def _utc_now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _hash_file(path):
    h = hashlib.sha256()
    size = 0
    with open(path, 'rb') as f:
        while True:
            chunk = f.read(_CHUNK)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_PACKAGE_BYTES:
                raise ValueError('package exceeds %d bytes' % MAX_PACKAGE_BYTES)
            h.update(chunk)
    return h.hexdigest()


def _hash_dir(path):
    h = hashlib.sha256()
    total = 0
    for root, dirs, files in os.walk(path):
        dirs.sort()
        for name in sorted(files):
            fp = os.path.join(root, name)
            import guards
            if guards.is_link_or_reparse(fp):
                raise ValueError('symlink/reparse point inside package: %s' % fp)
            rel = os.path.relpath(fp, path).replace(os.sep, '/')
            with open(fp, 'rb') as f:
                data = f.read()
            total += len(data)
            if total > MAX_PACKAGE_BYTES:
                raise ValueError('package exceeds %d bytes' % MAX_PACKAGE_BYTES)
            h.update(rel.encode('utf-8'))
            h.update(b'\0')
            h.update(hashlib.sha256(data).digest())
    return h.hexdigest()


def _read_signer(path, is_dir):
    sidecar = os.path.join(path, 'package.sig') if is_dir else path + '.sig'
    try:
        with open(sidecar, 'r', encoding='utf-8', errors='replace') as f:
            signer = f.readline().strip()
    except OSError:
        return ''
    return signer[:200]


def _read_signature(path, is_dir):
    """5.1 Stage 2 (SEC-007): вторая строка sidecar — `hmac-sha256:<hex>` (криптографическая подпись поверх hash пакета)."""
    sidecar = os.path.join(path, 'package.sig') if is_dir else path + '.sig'
    try:
        with open(sidecar, 'r', encoding='utf-8', errors='replace') as f:
            lines = f.read().splitlines()
    except OSError:
        return ''
    for line in lines[1:]:
        line = line.strip()
        if line.startswith('hmac-sha256:'):
            return line[len('hmac-sha256:'):].strip()[:128]
    return ''


def _load_signing_keys(policy) -> dict:
    """Ключи подписи из gitignored-файла (signing_keys_path в policy или data/sandbox/signing_keys.json): {signer: hex_key}."""
    import json as _json
    path = getattr(policy, 'signing_keys_path', '') or os.path.join('data', 'sandbox', 'signing_keys.json')
    if not os.path.isabs(path):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), path)
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = _json.load(f)
        return {str(k): str(v) for k, v in (data.get('keys') or {}).items()}
    except (OSError, ValueError):
        return {}


def _verify_signature(signer, package_hash, signature, keys) -> bool:
    """HMAC-SHA256(key, package_hash) == signature; fail closed при любой ошибке."""
    import hashlib
    import hmac
    key_hex = keys.get(signer)
    if not key_hex or not signature:
        return False
    try:
        key = bytes.fromhex(key_hex)
    except ValueError:
        return False
    expected = hmac.new(key, package_hash.encode('utf-8'), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def verify_package(path: str) -> dict:
    """Контракт lane8: `verify_package(path) -> {ok, reason, signer, hash}` — fail closed при любой ошибке.

    - `path` — файл пакета или каталог пакета; symlink/reparse point отклоняется (FILE-01);
    - `hash` — sha256 (для каталога: sha256 по отсортированному списку `relpath + sha256(bytes)`);
    - `signer` — из sidecar `<path>.sig` (файл) или `<path>/package.sig` (каталог), первая строка;
      если sidecar нет — `ok=False, reason='unsigned package...'`;
    - если в политике задан непустой `trusted_signers` — signer обязан входить в него, иначе fail closed;
    - любой exception → `ok=False` (никаких partial-успехов).
    """
    result = {'ok': False, 'reason': '', 'signer': '', 'hash': ''}
    try:
        import guards
        raw = str(path or '').strip()
        if not raw:
            result['reason'] = 'empty path'
            return result
        p = os.path.abspath(raw)
        if guards.is_link_or_reparse(p):
            result['reason'] = 'package path is symlink/reparse point: %s' % p
            return result
        if not os.path.exists(p):
            result['reason'] = 'package not found: %s' % p
            return result
        is_dir = os.path.isdir(p)
        result['hash'] = _hash_dir(p) if is_dir else _hash_file(p)
        signer = _read_signer(p, is_dir)
        if not signer:
            result['reason'] = 'unsigned package (missing .sig sidecar): %s' % p
            return result
        result['signer'] = signer
        try:
            from .policy import load_policy
            policy = load_policy()
            trusted = policy.trusted_signers
        except Exception:
            policy = None
            trusted = []
        if trusted and signer not in trusted:
            result['reason'] = 'untrusted signer (not in policy.trusted_signers): %s' % signer
            return result
        # 5.1 Stage 2 (SEC-007): криптографическая подпись HMAC-SHA256 поверх hash пакета
        signature = _read_signature(p, is_dir)
        if signature:
            keys = _load_signing_keys(policy) if policy is not None else {}
            if not _verify_signature(signer, result['hash'], signature, keys):
                result['reason'] = 'invalid package signature (hmac-sha256 mismatch): %s' % p
                return result
        elif policy is not None and getattr(policy, 'require_signature', False):
            result['reason'] = 'unsigned package (policy.require_signature=true): %s' % p
            return result
        result['ok'] = True
        result['reason'] = 'ok'
        return result
    except Exception as e:
        result['ok'] = False
        result['reason'] = 'verify error (fail closed): %s' % str(e)[:300]
        return result


def check_runtime() -> dict:
    """Контракт lane8: какой OS-sandbox доступен на текущей ОС.

    -> `{platform, sandbox, available, detail, checked_at}`;
    `sandbox` = 'appcontainer' | 'restricted_token' (Windows) | 'namespaces+seccomp' | 'namespaces' (Linux) | 'none'."""
    plat = sys.platform
    try:
        if plat == 'win32':
            from . import windows
            r = windows.check_runtime()
        elif plat.startswith('linux'):
            from . import linux
            r = linux.check_runtime()
        else:
            r = {'platform': plat, 'sandbox': 'none', 'available': False,
                 'detail': {'reason': 'unsupported OS (sandbox: Windows AppContainer / Linux namespaces+seccomp)'}}
    except Exception as e:
        r = {'platform': plat, 'sandbox': 'none', 'available': False,
             'detail': {'error': 'check_runtime error (fail closed): %s' % str(e)[:200]}}
    r['platform'] = plat
    r['checked_at'] = _utc_now()
    return r


def build_launch_spec(argv, policy=None, plugin_id=None) -> dict:
    """Спецификация запуска процесса в OS-sandbox по политике.

    -> `{available, method, argv, capabilities: {network, files}, plugin_id, detail}`.
    Недоступный sandbox → `available=False` (вызывающий код обязан fail closed)."""
    from .policy import load_policy
    policy = policy or load_policy()
    effective = policy.effective_for(plugin_id)
    argv = [str(a) for a in (argv or [])]
    plat = sys.platform
    if plat == 'win32':
        from . import windows
        spec = windows.build_launch_spec(argv, effective)
    elif plat.startswith('linux'):
        from . import linux
        spec = linux.build_launch_spec(argv, effective)
    else:
        spec = {'available': False, 'method': 'none', 'argv': argv,
                'capabilities': {'network': list(effective.network), 'files': list(effective.files)},
                'detail': {'reason': 'unsupported OS'}}
    spec['plugin_id'] = plugin_id or ''
    return spec


def prepare_worker_launch(plugin_id, argv, popen_kwargs) -> tuple:
    """Lane5 интеграция (core/plugins/worker_process.py): `(popen_kwargs, spec|None)` для запуска worker.

    Политика плагина `data/sandbox/policy.json -> workers[plugin_id].enabled=true` требует OS-sandbox.
    Fail closed: sandbox недоступен → `record_violation('sandbox_unavailable')` + raise SandboxBlocked.
    По умолчанию (нет записи в workers) — worker стартует как раньше (обратная совместимость)."""
    from .policy import load_policy
    from .violations import record_violation
    policy = load_policy()
    wcfg = policy.worker_config(plugin_id)
    if not wcfg.get('enabled'):
        return popen_kwargs, None
    spec = build_launch_spec(argv, policy=policy, plugin_id=plugin_id)
    if not spec.get('available'):
        record_violation('sandbox_unavailable', target=plugin_id,
                         detail='method=%s platform=%s' % (spec.get('method'), sys.platform))
        raise SandboxBlocked('OS-sandbox required by policy for plugin %r but unavailable (method=%s)'
                             % (plugin_id, spec.get('method')))
    kwargs = dict(popen_kwargs)
    plat = sys.platform
    if plat == 'win32':
        kwargs['sandbox_launch'] = (list(spec['argv']), spec)
    elif plat.startswith('linux'):
        from . import linux
        kwargs = linux.apply_to_popen(kwargs, policy.effective_for(plugin_id))
    return kwargs, spec


from .policy import SandboxPolicy, load_policy  # noqa: E402
from .violations import record_violation, violations_read  # noqa: E402

__all__ = [
    'BASE', 'SANDBOX_DIR', 'POLICY_PATH', 'VIOLATIONS_PATH', 'CONFIG_PATH', 'MAX_PACKAGE_BYTES',
    'SandboxBlocked', 'verify_package', 'check_runtime', 'build_launch_spec', 'prepare_worker_launch',
    'SandboxPolicy', 'load_policy', 'record_violation', 'violations_read',
]
