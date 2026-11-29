# -*- coding: utf-8 -*-
"""api.routes_sandbox — lane5 SANDBOX (issue #116, R-060/R-061): OS-sandbox сторонних Python-плагинов и MCP-servers.

Read-only: GET /api/sandbox/status (check_runtime + policy + sandbox.* counters), /api/sandbox/policy,
/api/sandbox/violations (journal data/sandbox/violations.jsonl), /api/sandbox/metrics (OBS-01 sandbox.*).
Mutating (POST, origin-guard SEC-01 как в routes_failover/routes_voice):
/api/sandbox/verify (verify_package — fail closed контракт lane8),
/api/sandbox/check (policy allows network/file; deny -> violation journal + counter sandbox_violations_blocked),
/api/sandbox/policy/allow (CRITICAL — single-use confirmation token TTL 15 мин через ConfirmationManager, R-018).
Все ответы — JSONResponse({'success': ...}); метрики — core/obs (read-only вызовы); correlation ID — из X-Correlation-ID.
"""
import threading

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core import obs as _obs
from core import sandbox as _sb
from .shared import GuardRejected, check_local_browser_request

router = APIRouter()

_CONFIRMATIONS = None
_CONFIRM_LOCK = threading.Lock()


def _guard(request):
    """Локальная проверка mutating-запроса (как routes_failover._guard); глобальный middleware — в main.py."""
    if request is not None:
        try:
            check_local_browser_request(request, require_origin=True)
        except GuardRejected as e:
            return JSONResponse({'success': False, 'error': str(e), 'code': e.code}, status_code=e.status)
    return None


def _cid(request):
    cid = _obs.correlation_from_request(request)
    _obs.bind_correlation_id(cid)
    return cid


def _confirmations():
    """In-memory ConfirmationManager (single-use token TTL 15 мин, params-hash) — контракт Capability Gateway R-018."""
    global _CONFIRMATIONS
    with _CONFIRM_LOCK:
        if _CONFIRMATIONS is None:
            from core.plugins.confirmations import ConfirmationManager
            _CONFIRMATIONS = ConfirmationManager(path=None)
        return _CONFIRMATIONS


def _policy_summary(policy):
    d = policy.to_dict()
    return d


@router.get('/api/sandbox/status')
def s_sandbox_status(request: Request):
    """Read-only: check_runtime() (какой OS-sandbox доступен), policy, workers, counters sandbox.*, ресурсы."""
    cid = _cid(request)
    runtime = _sb.check_runtime()
    policy = _sb.load_policy()
    snap = _obs.snapshot_metrics()
    counters = {k: v for k, v in snap.get('counters', {}).items() if k.startswith('sandbox')}
    r = {
        'success': True,
        'correlation_id': cid,
        'runtime': runtime,
        'policy': _policy_summary(policy),
        'counters': counters,
        'resources': _obs.sample_resources(),
        'targets': {'metric': 'sandbox_violations_blocked'},
    }
    _obs.emit('api.sandbox.status', 'read sandbox status', correlation_id=cid, path='/api/sandbox/status',
              sandbox_method=runtime.get('sandbox'))
    return JSONResponse(r)


@router.get('/api/sandbox/policy')
def s_sandbox_policy(request: Request):
    """Read-only: полный allowlist политики (сеть/файлы/trusted signers/workers) из data/sandbox/policy.json."""
    cid = _cid(request)
    policy = _sb.load_policy()
    _obs.emit('api.sandbox.policy', 'read sandbox policy', correlation_id=cid, path='/api/sandbox/policy')
    return JSONResponse({'success': True, 'correlation_id': cid, 'policy': _policy_summary(policy)})


@router.get('/api/sandbox/violations')
def s_sandbox_violations(request: Request, limit: int = 50):
    """Read-only: journal блокировок (data/sandbox/violations.jsonl, redaction SEC-02)."""
    cid = _cid(request)
    _obs.emit('api.sandbox.violations', 'read sandbox violations', correlation_id=cid, path='/api/sandbox/violations')
    return JSONResponse({'success': True, 'correlation_id': cid,
                         'violations': _sb.violations_read(limit=limit)})


@router.get('/api/sandbox/metrics')
def s_sandbox_metrics(request: Request, limit: int = 100):
    """Read-only: sandbox.* counters/gauges + последние sandbox-события (OBS-01)."""
    cid = _cid(request)
    snap = _obs.snapshot_metrics()
    counters = {k: v for k, v in snap.get('counters', {}).items() if k.startswith('sandbox')}
    gauges = {k: v for k, v in snap.get('gauges', {}).items() if k.startswith('sandbox')}
    events = _obs.query(limit=limit, search='sandbox')
    _obs.emit('api.sandbox.metrics', 'read sandbox metrics', correlation_id=cid, path='/api/sandbox/metrics')
    return JSONResponse({
        'success': True,
        'correlation_id': cid,
        'counters': counters,
        'gauges': gauges,
        'events': events,
        'resources': snap.get('resources'),
        'targets': {'metric': 'sandbox_violations_blocked'},
    })


@router.post('/api/sandbox/verify')
def s_sandbox_verify(payload: dict, request: Request = None):
    """verify_package(path) — контракт lane8: {ok, reason, signer, hash}, fail closed при любой ошибке."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    path = str(payload.get('path') or '')
    if not path.strip():
        return JSONResponse({'success': False, 'code': 'empty_path', 'error': 'path обязателен'}, status_code=400)
    result = _sb.verify_package(path)
    _obs.emit('api.sandbox.verify', 'verify package', correlation_id=cid, path='/api/sandbox/verify',
              ok=result.get('ok'), reason=result.get('reason'))
    if not result.get('ok'):
        _sb.record_violation('verify_failed', target=path, detail=result.get('reason'), correlation_id=cid)
    return JSONResponse({'success': True, 'correlation_id': cid, 'verification': result})


@router.post('/api/sandbox/check')
def s_sandbox_check(payload: dict, request: Request = None):
    """Проверка allowlist: {kind: 'network'|'file', target} -> {allowed}. Deny -> violation journal + sandbox_violations_blocked."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    kind = str(payload.get('kind') or '')
    target = str(payload.get('target') or '')
    if kind not in ('network', 'file') or not target.strip():
        return JSONResponse({'success': False, 'code': 'bad_request',
                             'error': "kind: 'network'|'file', target обязателен"}, status_code=400)
    policy = _sb.load_policy()
    if kind == 'network':
        allowed = policy.allows_network(target)
    else:
        allowed = policy.allows_path(target)
    if not allowed:
        _sb.record_violation('%s_blocked' % kind, target=target,
                             detail='not in policy allowlist', correlation_id=cid)
    _obs.emit('api.sandbox.check', 'sandbox policy check', correlation_id=cid, check_kind=kind, allowed=allowed)
    return JSONResponse({'success': True, 'correlation_id': cid, 'kind': kind, 'target': target,
                         'allowed': allowed, 'policy_enforce': policy.enforce})


@router.post('/api/sandbox/policy/allow')
def s_sandbox_policy_allow(payload: dict, request: Request = None):
    """CRITICAL: добавить запись в allowlist ({kind: 'network'|'file'|'trusted_signer', value}).

    Требуется single-use confirmation token (Capability Gateway contract R-018: TTL 15 мин, params-hash).
    Без token — создаётся pending confirmation (status confirmation_required); с token — consume + apply + save."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    kind = str(payload.get('kind') or '')
    value = str(payload.get('value') or '')
    if kind not in ('network', 'file', 'trusted_signer') or not value.strip():
        return JSONResponse({'success': False, 'code': 'bad_request',
                             'error': "kind: 'network'|'file'|'trusted_signer', value обязателен"}, status_code=400)
    params = {'kind': kind, 'value': value}
    token = str(payload.get('confirmation_token') or '')
    mgr = _confirmations()
    from core.plugins.confirmations import ConfirmationError
    if not token:
        conf = mgr.create('sandbox', 'sandbox.policy.allow', params, 'critical', 'critical')
        _obs.emit('api.sandbox.policy.allow', 'confirmation required for policy allow', correlation_id=cid,
                  allow_kind=kind, status='confirmation_required')
        return JSONResponse({'success': True, 'status': 'confirmation_required', 'correlation_id': cid,
                             'confirmation': conf})
    try:
        mgr.consume(token, plugin_id='sandbox', capability='sandbox.policy.allow',
                    permission='critical', policy='critical', params=params)
    except ConfirmationError as e:
        return JSONResponse({'success': False, 'code': 'confirmation_invalid', 'error': str(e)},
                            status_code=409)
    policy = _sb.load_policy()
    try:
        if kind == 'network':
            policy.allow_network(value)
        elif kind == 'file':
            policy.allow_path(value)
        else:
            if value not in policy.trusted_signers:
                policy.trusted_signers.append(value)
                policy.trusted_signers.sort()
        policy.save()
    except (ValueError, OSError) as e:
        return JSONResponse({'success': False, 'code': 'policy_error', 'error': str(e)}, status_code=422)
    _sb.record_violation('policy_allow', target='%s:%s' % (kind, value),
                         detail='allowlist entry added via confirmed CRITICAL op', correlation_id=cid)
    _obs.inc('sandbox.policy.allow')
    _obs.emit('api.sandbox.policy.allow', 'policy allowlist updated (confirmed)', correlation_id=cid, allow_kind=kind)
    return JSONResponse({'success': True, 'correlation_id': cid, 'status': 'applied',
                         'policy': _policy_summary(_sb.load_policy())})
