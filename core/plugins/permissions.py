"""Permission Manager: уровни READ/WRITE/CRITICAL, выдача/отзыв (stdlib-only)."""
import json
import os
import threading

from .models import PermissionLevel

from .atomicio import atomic_write_json

CRITICAL_PERMISSIONS = {
    'repos.remote.delete',
    'repos.history.drop',
}

# Lane5 SANDBOX (issue #116, R-060/R-061): allowlist сети/файлов плагина задаётся через permissions
# вида `sandbox.net.<host>` / `sandbox.fs.<path>` — см. sandbox_allowlist() и core/sandbox/policy.py.
SANDBOX_NET_PREFIX = 'sandbox.net.'
SANDBOX_FS_PREFIX = 'sandbox.fs.'


def permission_level(permission):
    full = str(permission or '').lower()
    if full.startswith(SANDBOX_NET_PREFIX) or full.startswith(SANDBOX_FS_PREFIX):
        return PermissionLevel.WRITE.value
    p = full.split('.')
    action = p[-1] if p else ''
    if full in CRITICAL_PERMISSIONS or action in ('merge', 'delete'):
        return PermissionLevel.CRITICAL.value
    if action in ('write', 'sync'):
        return PermissionLevel.WRITE.value
    if action == 'read':
        return PermissionLevel.READ.value
    raise ValueError('unknown permission: %r' % permission)


class PermissionDenied(Exception):
    def __init__(self, permission, reason='permission not granted'):
        super().__init__(reason)
        self.permission = permission
        self.reason = reason


class PermissionManager:
    """Разрешения плагинов в data/plugins/permissions.json (раздельно от настроек)."""

    def __init__(self, path, debug=False):
        self.path = path
        self.debug = debug
        self._lock = threading.Lock()
        self._grants = {}
        self._load()

    def _load(self):
        try:
            with open(self.path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, dict):
                self._grants = {k: set(v) for k, v in data.items() if isinstance(v, list)}
        except (OSError, ValueError):
            self._grants = {}

    def _save(self):
        with self._lock:
            # atomic_write_json: retry при WinError 5 (антивирус/облако держат файл)
            atomic_write_json(self.path, {k: sorted(v) for k, v in self._grants.items()})

    def declared_ok(self, manifest_permissions):
        """Раскладка заявленных разрешений по уровням."""
        out = []
        for p in manifest_permissions or []:
            out.append({'permission': p, 'level': permission_level(p)})
        return out

    def levels_of(self, manifest_permissions):
        """Раскладка заявленных разрешений по уровням."""
        out = {}
        for p in manifest_permissions or []:
            out[p] = permission_level(p)
        return out

    def grant(self, plugin_id, permission):
        permission_level(permission)
        with self._lock:
            self._grants.setdefault(plugin_id, set()).add(permission)
        self._save()

    def revoke(self, plugin_id, permission):
        with self._lock:
            g = self._grants.get(plugin_id, set())
            g.discard(permission)
        self._save()

    def is_granted(self, plugin_id, permission):
        return permission in self._grants.get(plugin_id, set())

    def granted_for(self, plugin_id):
        return sorted(self._grants.get(plugin_id, set()))

    def status_for(self, plugin_id, manifest_permissions):
        """[{permission, level, granted}] — для UI и PUT-валидации."""
        out = []
        for p in manifest_permissions or []:
            out.append({
                'permission': p,
                'level': permission_level(p),
                'granted': self.is_granted(plugin_id, p),
            })
        return out

    def grant_all_of_level(self, plugin_id, manifest_permissions, level):
        for p in manifest_permissions or []:
            if permission_level(p) == level:
                self.grant(plugin_id, p)

    def remove_plugin(self, plugin_id):
        with self._lock:
            self._grants.pop(plugin_id, None)
        self._save()


# lane46 R-147 (issue #194): deny-by-default для НОВЫХ/unknown permissions —
# неизвестный permission трактуется как CRITICAL (нужен confirmation), а не как read.
UNKNOWN_PERMISSION_DEFAULT_LEVEL = PermissionLevel.CRITICAL.value


def is_known_permission(permission):
    """True — permission классифицируется встроенной схемой; False — unknown (deny-by-default)."""
    try:
        permission_level(permission)
        return True
    except ValueError:
        return False


def classify_permission(permission):
    """Как permission_level, но не бросает ValueError: unknown -> CRITICAL (deny-by-default)."""
    try:
        return permission_level(permission)
    except ValueError:
        return UNKNOWN_PERMISSION_DEFAULT_LEVEL


def sandbox_allowlist(manifest_permissions):
    """Allowlist сети/файлов плагина из задекларированных permissions: `sandbox.net.<host>`, `sandbox.fs.<path>`.

    -> {'network': [...], 'files': [...]} — подаётся в SandboxPolicy.workers[plugin_id] (core/sandbox/policy.py)."""
    net, files = [], []
    for p in manifest_permissions or []:
        pl = str(p)
        if pl.startswith(SANDBOX_NET_PREFIX):
            net.append(pl[len(SANDBOX_NET_PREFIX):])
        elif pl.startswith(SANDBOX_FS_PREFIX):
            files.append(pl[len(SANDBOX_FS_PREFIX):])
    return {'network': sorted(set(net)), 'files': sorted(set(files))}
