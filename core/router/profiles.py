"""lane49 R-172 ROUTER-PROFILES (issue #198): presets private/balanced/vibe_coding + select + hot-reload data/router/policy.json по mtime (как R-118).

Read-only: list_profiles()/active_profile() (кеш policy по mtime, fail-closed на unknown schema — см. policy.load_policy).
Mutating: select_profile() — WRITE: single-use confirmation token (TTL 15 мин, core/plugins/confirmations.py, как для WRITE в R-118/R-120), затем атомарная запись preset в policy.json (guards.atomic_write_json) + obs `router.profile.selected` с correlation_id.
Fail-closed: невалидный preset не применяется (400); private — deny-by-default (no_cloud не отключается task-ом, см. policy.apply_to_task). Модуль stdlib-only на import.
"""
import os
import threading

from core import obs
from core.router import policy as rpol

CONFIRMATION_PLUGIN = 'core/router'
CONFIRMATION_CAPABILITY = 'profile.select'

PROFILES = {
    'private': {
        'label': 'Private',
        'description': 'Только локальные модели: allow_cloud=false, облако выключено (deny-by-default, R-147).',
        'no_cloud': True,
        'allow_cloud': False,
        'chain': ['local'],
        'preferred_provider_by_kind': {},
    },
    'balanced': {
        'label': 'Balanced',
        'description': 'local → cloud free → cloud paid (opt-in); failover только по quota 429 (ADR-12 §12.1 вариант A).',
        'no_cloud': False,
        'allow_cloud': True,
        'chain': ['local', 'cloud_free', 'cloud_paid_opt_in'],
        'preferred_provider_by_kind': {},
    },
    'vibe_coding': {
        'label': 'Vibe Coding',
        'description': 'code-задачи начинаются с local.coder (ADR-12/§12.1), далее balanced-цепочка.',
        'no_cloud': False,
        'allow_cloud': True,
        'chain': ['local_coder', 'local', 'cloud_free', 'cloud_paid_opt_in'],
        'preferred_provider_by_kind': {'code': 'local.coder'},
    },
}

_lock = threading.RLock()


def _base():
    return os.environ.get('DRMAICU_BASE') or os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))


def confirmations_path(base=None):
    return os.path.join(base or _base(), 'data', 'router', 'confirmations.json')


def _confirmation_manager(base=None):
    from core.plugins.confirmations import ConfirmationManager
    path = confirmations_path(base)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return ConfirmationManager(path=path)


def list_profiles(base=None):
    """Read-only: 3 preseta + active profile + текущая policy (hot-reload по mtime)."""
    pol = rpol.load_policy(base)
    return {
        'profiles': [dict({'id': pid}, **meta) for pid, meta in PROFILES.items()],
        'active': pol.get('active_profile'),
        'policy': pol,
    }


def active_profile(base=None):
    """Read-only: активный preset из policy.json (None — ручная policy)."""
    return rpol.load_policy(base).get('active_profile')


def select_profile(profile, confirmation_token=None, base=None, correlation_id=None):
    """
    Mutating (REST origin-guard + WRITE token): применить preset к policy.json (atomic, hot-reload по mtime).

    Без token → {'code': 'confirmation_required', 'confirmation_id': ...} (single-use, TTL 15 мин).
    С валидным token → запись preset (replace preferred_provider_by_kind) + obs router.profile.selected.
    Невалидный preset → fail-closed, state не меняется.
    """
    pid = str(profile or '')
    if pid not in PROFILES:
        return {'success': False, 'code': 'invalid_profile',
                'error': 'unknown profile %r (expected one of: %s)' % (pid, ', '.join(sorted(PROFILES))),
                'active': active_profile(base)}
    params = {'profile': pid}
    if not confirmation_token:
        item = _confirmation_manager(base).create(CONFIRMATION_PLUGIN, CONFIRMATION_CAPABILITY, params, 'write', 'write')
        return {'success': False, 'code': 'confirmation_required', 'confirmation_id': item['id'],
                'expires_in': item.get('expires_in', 900), 'profile': pid, 'active': active_profile(base)}
    from core.plugins.confirmations import ConfirmationError
    try:
        _confirmation_manager(base).consume(str(confirmation_token), CONFIRMATION_PLUGIN, CONFIRMATION_CAPABILITY, 'write', 'write', params)
    except ConfirmationError as e:
        return {'success': False, 'code': 'confirmation_invalid', 'error': str(e), 'profile': pid,
                'active': active_profile(base)}
    preset = PROFILES[pid]
    with _lock:
        r = rpol.save_policy_full({
            'no_cloud': preset['no_cloud'],
            'preferred_provider_by_kind': dict(preset['preferred_provider_by_kind']),
            'active_profile': pid,
        }, base=base)
    if not r.get('success'):
        return {'success': False, 'code': 'write_failed', 'error': r.get('error') or 'write failed',
                'profile': pid, 'active': active_profile(base)}
    active = active_profile(base)
    try:
        obs.emit('router.profile.selected',
                 'profile %s: chain=%s no_cloud=%s' % (pid, '->'.join(preset['chain']), preset['no_cloud']),
                 level='info', correlation_id=correlation_id or None,
                 profile=pid, chain=list(preset['chain']), no_cloud=preset['no_cloud'])
        obs.inc('router.profile.selected', profile=pid)
    except Exception:
        pass
    return {'success': True, 'active': active, 'profile': pid, 'policy': r.get('policy')}
