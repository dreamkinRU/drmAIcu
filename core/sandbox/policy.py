# -*- coding: utf-8 -*-
"""core.sandbox.policy — SandboxPolicy: allowlist сети/файлов, trusted signers, per-plugin worker policy.

Хранение: `data/sandbox/policy.json` (runtime, .gitignore), STORAGE_CONTRACT §8.1 envelope
`{owner: "core/sandbox", schema_version: 1, data: {...}}`, atomic replace, fail closed на corrupt/unknown schema.
Default-deny: пустые allowlist = всё запрещено (приёмка R-060: плагин без прав сети/файлов в allowlist не запускается).
"""
import os

import guards

DEFAULT_DATA = {
    'network': [],
    'files': [],
    'trusted_signers': [],
    'enforce': False,
    'workers': {},
    'require_signature': False,
    'signing_keys_path': '',
}

_LOOPBACK = {'localhost', '127.0.0.1', '::1', '0.0.0.0'}


def _norm_host(host):
    h = str(host or '').strip().lower().rstrip('.')
    if h.startswith('[') and h.endswith(']'):
        h = h[1:-1]
    if ':' in h and not h.startswith('::'):
        h = h.split(':', 1)[0] if h.count(':') == 1 else h
    try:
        from urllib.parse import urlparse
        if '://' in h:
            h = (urlparse(h).hostname or h).lower()
    except Exception:
        pass
    return h


class SandboxPolicy:
    """Allowlist сети (домены/хосты) и файлов (префиксы путей) + trusted signers + per-plugin workers.

    - `allows_network(host)`: allow при точном совпадении или суффиксе домена (`.example.com` ⊂ `example.com`), `*` — любой хост;
    - `allows_path(path)`: realpath должен лежать под одним из префиксов `files`; symlink/reparse → deny (FILE-01);
    - `worker_config(plugin_id)` / `effective_for(plugin_id)`: per-plugin override из `workers[plugin_id]`.
    """

    def __init__(self, data=None, path=None):
        data = dict(DEFAULT_DATA, **(data or {}))
        self.path = path
        self.network = sorted({str(x) for x in data.get('network') or []})
        self.files = sorted({str(x) for x in data.get('files') or []})
        self.trusted_signers = sorted({str(x) for x in data.get('trusted_signers') or []})
        # 5.1 Stage 2 (SEC-007): require_signature=True — пакет без криптографической подписи отклоняется
        self.require_signature = bool(data.get('require_signature'))
        self.signing_keys_path = str(data.get('signing_keys_path') or '')
        self.enforce = bool(data.get('enforce'))
        workers = data.get('workers') or {}
        self.workers = {str(k): dict(v) for k, v in workers.items() if isinstance(v, dict)}

    def allows_network(self, host) -> bool:
        h = _norm_host(host)
        if not h:
            return False
        for a in self.network:
            a = _norm_host(a)
            if not a:
                continue
            if a == '*':
                return True
            if h == a or h.endswith('.' + a):
                return True
        return False

    def allows_path(self, path) -> bool:
        try:
            p = os.path.realpath(str(path or ''))
        except Exception:
            return False
        if not p or guards.is_link_or_reparse(str(path or '')):
            return False
        for prefix in self.files:
            base = os.path.realpath(str(prefix))
            if not base:
                continue
            if p == base or p.startswith(base.rstrip(os.sep) + os.sep):
                return True
        return False

    def worker_config(self, plugin_id) -> dict:
        return dict(self.workers.get(str(plugin_id or ''), {}))

    def effective_for(self, plugin_id):
        """SandboxPolicy с per-plugin override (workers[plugin_id]: {enabled, network, files})."""
        w = self.worker_config(plugin_id)
        data = self.to_dict()
        if 'network' in w:
            data['network'] = sorted({str(x) for x in w.get('network') or []})
        if 'files' in w:
            data['files'] = sorted({str(x) for x in w.get('files') or []})
        if 'trusted_signers' in w:
            data['trusted_signers'] = sorted({str(x) for x in w.get('trusted_signers') or []})
        return SandboxPolicy(data, path=self.path)

    def allow_network(self, host):
        h = _norm_host(host)
        if not h:
            raise ValueError('empty host')
        if h not in self.network:
            self.network.append(h)
            self.network.sort()

    def allow_path(self, prefix):
        p = os.path.realpath(str(prefix or ''))
        if not p:
            raise ValueError('empty path prefix')
        if p not in self.files:
            self.files.append(p)
            self.files.sort()

    def set_worker(self, plugin_id, cfg):
        if not str(plugin_id or '').strip():
            raise ValueError('empty plugin_id')
        self.workers[str(plugin_id)] = dict(cfg or {})

    def to_dict(self) -> dict:
        return {
            'network': list(self.network),
            'files': list(self.files),
            'trusted_signers': list(self.trusted_signers),
            'require_signature': self.require_signature,
            'signing_keys_path': self.signing_keys_path,
            'enforce': self.enforce,
            'workers': {k: dict(v) for k, v in self.workers.items()},
        }

    def save(self, path=None):
        path = path or self.path
        if not path:
            raise ValueError('policy path not set')
        guards.atomic_write_json(path, guards.storage_envelope('core/sandbox', self.to_dict()))


def load_policy(path=None) -> SandboxPolicy:
    """Fail closed: missing → default (deny-all allowlists); corrupt/unknown schema → default + флаг в detail.

    Пустой/битый policy НЕ даёт прав: allowlist остаются пустыми."""
    from . import POLICY_PATH
    path = path or POLICY_PATH
    state = guards.load_json_storage(path)
    if state.get('state') == 'OK' and isinstance(state.get('data'), dict):
        return SandboxPolicy(state['data'], path=path)
    return SandboxPolicy(dict(DEFAULT_DATA), path=path)
