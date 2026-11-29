# -*- coding: utf-8 -*-
"""api.routes_screen_auto — lane4 SCREEN-AUTO Phase C (issue #107): R-048/SCREEN-03 + R-049/SCREEN-04.

Read-only: GET /api/screen-auto/status, /api/screen-auto/capabilities, /api/screen-auto/metrics,
/api/screen-auto/journal.
Mutating (POST, guard: глобальный local_origin_guard в main.py + локальная проверка как в routes_voice):
/api/screen-auto/action и /api/screen-auto/batch — ТОЛЬКО через Capability Gateway (R-018) как capabilities
screen.* (WRITE → confirmation_required, CRITICAL screen.delete → confirmation token); /api/screen-auto/gate/check —
VLM pre-check (R-049, без выполнения действия); /api/screen-auto/abort — fail-safe abort batch. lane18 R-085: read-only GET /api/screen-auto/uia/audit + mutating POST /api/screen-auto/uia/audit/run (аудит UIA, read-only enumeration).
lane22 R-087 (UIA-02): UIA-first действия (клик/ввод текста/hotkeys, core/screen/uia_actions.py) — read-only GET /api/screen-auto/uia/actions (specs/limits/rate);
mutating (origin-guard): POST /api/screen-auto/uia/resolve (dry-run резолв target: vision-index → UIA element → coords, без ввода и без confirmation),
POST /api/screen-auto/uia/action — через Gateway как capability screen.uia.<action> (WRITE → confirm; params.dry_run — план без ввода).
Все ответы — JSONResponse({'success': ...}); метрики screen.* — в core/obs (OBS-01), correlation ID — X-Correlation-ID.
"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core import obs as _obs
from core.screen import automation as _automation
from core.screen import gate as _gate_mod
from core.screen import guardrails as _guardrails
from core.screen import uia_actions as _uia_actions_mod
from core.screen import uia_audit as _uia_audit
from .shared import GuardRejected, check_local_browser_request

router = APIRouter()


def _guard(request):
    """Локальная проверка mutating-запроса (как routes_voice.s_md_post); глобальный middleware — в main.py."""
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


def _auto():
    return _automation.get_automation()


def _gate():
    return _gate_mod.get_gate()


def _uia():
    return _uia_actions_mod.get_actions()


def _engine():
    from .shared import get_engine
    return get_engine()


def _exec(capability_id, params, confirmation_token=None):
    """Выполнение через Capability Gateway (R-018): screen.* capabilities регистрируются runtime (idempotent)."""
    engine = _engine()
    if engine is None:
        return {'success': False, 'code': 'engine_unavailable', 'error': 'Engine not loaded'}
    gw = getattr(engine, 'gateway', None)
    if gw is not None:
        _auto().register_capabilities(gw)
    return engine.execute_capability(capability_id, params=params, confirmation_token=confirmation_token)


def _exec_uia(capability_id, params, confirmation_token=None):
    """
    lane22 R-087: выполнение через Capability Gateway (R-018): screen.uia.* capabilities регистрируются runtime (idempotent).
    """
    engine = _engine()
    if engine is None:
        return {'success': False, 'code': 'engine_unavailable', 'error': 'Engine not loaded'}
    gw = getattr(engine, 'gateway', None)
    if gw is not None:
        _uia().register_capabilities(gw)
    return engine.execute_capability(capability_id, params=params, confirmation_token=confirmation_token)


def _unwrap(r, cid):
    """Gateway возвращает {'success': True, 'status': 'done', 'result': {...}} — result наружу + correlation_id."""
    r = dict(r) if isinstance(r, dict) else {'success': False, 'code': 'capability_failed', 'error': str(r)[:200]}
    if r.get('status') == 'done' and isinstance(r.get('result'), dict):
        inner = dict(r['result'])
        inner.setdefault('capability', r.get('capability'))
        inner['correlation_id'] = cid
        return inner
    r['correlation_id'] = cid
    return r


def _static_capabilities():
    """screen.* capabilities без engine (статический реестр automation.ACTION_SPECS)."""
    out = []
    for name, spec in _automation.ACTION_SPECS.items():
        level = 'critical' if spec['permission'] == 'screen.delete' else 'write'
        out.append({
            'id': 'screen.' + name,
            'permission': spec['permission'],
            'level': level,
            'policy': 'critical' if level == 'critical' else 'confirm',
            'schema': _automation.capability_schema(name),
            'description': spec['description'],
            'source': 'builtin:screen-auto',
        })
    return out


def _engine_screen_caps():
    engine = _engine()
    if engine is None:
        return None
    gw = getattr(engine, 'gateway', None)
    if gw is None:
        return None
    try:
        _auto().register_capabilities(gw)
        return [c for c in gw.list_capabilities() if str(c.get('id') or '').startswith('screen.')]
    except Exception:
        return None


@router.get('/api/screen-auto/status')
def s_screen_auto_status(request: Request):
    """Read-only: backends (lazy-probe), autonomous всегда False, abort flag, screen size, capabilities, gate, ресурсы."""
    cid = _cid(request)
    auto = _auto()
    caps = _engine_screen_caps() or _static_capabilities()
    _obs.emit('api.screen-auto.status', 'read screen-auto status', correlation_id=cid, path='/api/screen-auto/status')
    return JSONResponse({
        'success': True,
        'correlation_id': cid,
        'backends': auto.backend_info(),
        'autonomous': False,
        'abort_set': auto.abort_set(),
        'screen': auto.screen_size_safe(),
        'capabilities': caps,
        'gate': {'available': _gate().available(), 'target_success_rate_min': _gate_mod.GATE_TARGET_SUCCESS_RATE},
        'limits': {'max_text_len': _automation.MAX_TEXT_LEN,
                   'max_clipboard_len': _automation.MAX_CLIPBOARD_LEN,
                   'max_batch_steps': _automation.MAX_BATCH_STEPS},
        'resources': _obs.sample_resources(),
    })


@router.get('/api/screen-auto/capabilities')
def s_screen_auto_capabilities(request: Request):
    """Read-only: список capabilities screen.* (из gateway engine, если доступен, иначе статический реестр)."""
    cid = _cid(request)
    caps = _engine_screen_caps() or _static_capabilities()
    _obs.emit('api.screen-auto.capabilities', 'read screen capabilities', correlation_id=cid, count=len(caps))
    return JSONResponse({'success': True, 'correlation_id': cid, 'capabilities': caps})


@router.get('/api/screen-auto/metrics')
def s_screen_auto_metrics(request: Request, limit: int = 100):
    """Read-only: screen.* counters/gauges из OBS-01 + gate stats (computer_use_success_rate) + ресурсы RAM/VRAM."""
    cid = _cid(request)
    snap = _obs.snapshot_metrics()
    counters = {k: v for k, v in snap.get('counters', {}).items() if k.startswith('screen.')}
    gauges = {k: v for k, v in snap.get('gauges', {}).items() if k.startswith('screen.')}
    events = _obs.query(limit=limit, search='screen')
    _obs.emit('api.screen-auto.metrics', 'read screen-auto metrics', correlation_id=cid, path='/api/screen-auto/metrics')
    return JSONResponse({
        'success': True,
        'correlation_id': cid,
        'counters': counters,
        'gauges': gauges,
        'events': events,
        'resources': snap.get('resources'),
        'gate': _gate().gate_stats(),
        'targets': {'computer_use_success_rate_min': _gate_mod.GATE_TARGET_SUCCESS_RATE,
                    'max_batch_steps': _automation.MAX_BATCH_STEPS,
                    'max_text_len': _automation.MAX_TEXT_LEN},
    })


@router.get('/api/screen-auto/journal')
def s_screen_auto_journal(request: Request, limit: int = 50):
    """Read-only: journal data/screen/automation.jsonl (уже redacted при записи, SEC-02; без содержимого ввода)."""
    cid = _cid(request)
    _obs.emit('api.screen-auto.journal', 'read screen-auto journal', correlation_id=cid, path='/api/screen-auto/journal')
    return JSONResponse({'success': True, 'correlation_id': cid, 'journal': _auto().journal_read(limit=limit)})


@router.post('/api/screen-auto/action')
def s_screen_auto_action(payload: dict, request: Request = None):
    """R-048: одно OS-действие через Gateway как capability screen.<action> (WRITE→confirm, CRITICAL→token)."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    action = str(payload.get('action') or '').strip().lower()
    if action not in _automation.ACTION_SPECS:
        return JSONResponse({'success': False, 'code': 'invalid_action', 'correlation_id': cid,
                             'error': 'unknown action: %r' % (payload.get('action'),),
                             'known': sorted('screen.' + n for n in _automation.ACTION_SPECS)}, status_code=400)
    params = payload.get('params')
    params = params if isinstance(params, dict) else {}
    token = payload.get('confirmation_token') or None
    r = _unwrap(_exec('screen.' + action, params, token), cid)
    _obs.emit('api.screen-auto.action', 'screen action via api', correlation_id=cid,
              action=action, status=r.get('status'), code=r.get('code'))
    return JSONResponse(r)


@router.post('/api/screen-auto/batch')
def s_screen_auto_batch(payload: dict, request: Request = None):
    """R-048: batch-цепочка через capability screen.batch — выполняется ТОЛЬКО после подтверждения (WRITE)."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    steps = payload.get('steps')
    if not isinstance(steps, list) or not (1 <= len(steps) <= _automation.MAX_BATCH_STEPS):
        return JSONResponse({'success': False, 'code': 'invalid_params', 'correlation_id': cid,
                             'error': 'steps required (array 1..%d)' % _automation.MAX_BATCH_STEPS}, status_code=400)
    token = payload.get('confirmation_token') or None
    r = _unwrap(_exec('screen.batch', {'steps': steps}, token), cid)
    _obs.emit('api.screen-auto.batch', 'screen batch via api', correlation_id=cid,
              steps=len(steps), status=r.get('status'), code=r.get('code'))
    return JSONResponse(r)


@router.post('/api/screen-auto/gate/check')
def s_screen_auto_gate_check(payload: dict, request: Request = None):
    """R-049: VLM pre-check шага БЕЗ выполнения действия (capture + vision → verdict allowed/blocked)."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    step = payload.get('step')
    if not isinstance(step, dict) or not str(step.get('action') or '').strip():
        return JSONResponse({'success': False, 'code': 'invalid_params', 'correlation_id': cid,
                             'error': 'step required: {"action": "...", "target": "...", "critical": bool}'},
                            status_code=400)
    verdict = _gate().precheck(step)
    verdict['correlation_id'] = cid
    _obs.emit('api.screen-auto.gate.check', 'gate precheck via api', correlation_id=cid,
              action=step.get('action'), allowed=verdict.get('allowed'), reason=verdict.get('reason'))
    return JSONResponse({'success': True, 'verdict': verdict})


# ---------------------------------------------------------------------------
# UIA audit (lane18 SCREEN-UIA, issue #138): R-085 / SCR-01 — аудит UIA/pywinauto на Windows.
# Read-only enumeration UIA-дерева (никаких действий на экране, CRITICAL-gate не требуется).
# Read-only: GET /api/screen-auto/uia/audit (probe + кэшированный отчёт data/screen/uia_audit.json).
# Mutating (запись отчёта в локальный файл, origin-guard SEC-01): POST /api/screen-auto/uia/audit/run.
# ---------------------------------------------------------------------------


@router.get('/api/screen-auto/uia/audit')
def s_screen_auto_uia_audit(request: Request):
    """R-085: read-only статус аудита UIA: probe backends (comtypes/pywinauto/win32api) + кэшированная матрица «приложение → доступно»."""
    cid = _cid(request)
    st = _uia_audit.audit_status()
    _obs.emit('api.screen-auto.uia.audit', 'read uia audit status', correlation_id=cid,
              path='/api/screen-auto/uia/audit', report_available=st.get('report_available'))
    return JSONResponse({'success': True, 'correlation_id': cid,
                         'backends': st.get('backends'), 'report_available': st.get('report_available'),
                         'report_at': st.get('report_at'), 'summary': st.get('summary'),
                         'report_path': st.get('report_path'),
                         'report': _uia_audit.load_audit()})


@router.post('/api/screen-auto/uia/audit/run')
def s_screen_auto_uia_audit_run(payload: dict, request: Request = None):
    """R-085: запуск аудита UIA на машине (read-only enumeration, запись data/screen/uia_audit.json). Body: {targets?, max_apps?, max_depth?, max_nodes?}."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    payload = payload if isinstance(payload, dict) else {}
    targets = payload.get('targets')
    if targets is not None and not isinstance(targets, list):
        return JSONResponse({'success': False, 'code': 'invalid_params', 'correlation_id': cid,
                             'error': 'targets должен быть массивом строк'}, status_code=400)
    targets = [str(t) for t in (targets or []) if str(t).strip()][:20]
    try:
        report = _uia_audit.run_audit(targets=targets or None,
                                      max_apps=payload.get('max_apps'),
                                      max_depth=payload.get('max_depth'),
                                      max_nodes=payload.get('max_nodes'))
    except _uia_audit.UIAUnavailable as e:
        _obs.emit('api.screen-auto.uia.audit.run', 'uia unavailable', level='error', correlation_id=cid, error=str(e)[:120])
        return JSONResponse({'success': False, 'code': 'uia_unavailable', 'correlation_id': cid,
                             'error': str(e)[:300]}, status_code=503)
    _obs.emit('api.screen-auto.uia.audit.run', 'uia audit run via api', correlation_id=cid,
              apps=report.get('summary', {}).get('apps_total'))
    return JSONResponse({'success': True, 'correlation_id': cid, 'report': report})


# ---------------------------------------------------------------------------
# UIA-first действия (lane22 SCREEN-UIA2, issue #147): R-087 / SCR-03 (UIA-02) — core/screen/uia_actions.py.
# Резолв: vision-index (R-086) → UIA element (Name/AutomationId → Invoke/Value pattern) → vision-fallback (bbox_abs →
# координаты). Mutating — через Capability Gateway (screen.uia.* = WRITE/confirm) + origin-guard SEC-01.
# Read-only: GET /api/screen-auto/uia/actions (action specs, backends, index, limits, rate-limit).
# Mutating: POST /api/screen-auto/uia/resolve — dry-run резолв (без ввода, без confirmation; может обновить пустой индекс);
#           POST /api/screen-auto/uia/action {action, params, confirmation_token?} — capability screen.uia.<action>.
# ---------------------------------------------------------------------------


@router.get('/api/screen-auto/uia/actions')
def s_screen_auto_uia_actions_status(request: Request):
    """R-087: read-only статус UIA-first действий: specs screen.uia.*, backends, index, limits, rate-limit, abort."""
    cid = _cid(request)
    st = _uia().status()
    _obs.emit('api.screen-auto.uia.actions', 'read uia actions status', correlation_id=cid,
              path='/api/screen-auto/uia/actions', index_available=st.get('index_available'))
    out = {'success': True, 'correlation_id': cid}
    out.update(st)
    return JSONResponse(out)


@router.post('/api/screen-auto/uia/resolve')
def s_screen_auto_uia_resolve(payload: dict, request: Request = None):
    """R-087 dry-run: резолв target (x/y → coords; иначе vision-index → UIA-first → vision-fallback) БЕЗ ввода и без confirmation. Body: {target?, x?, y?, monitor?}."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    payload = payload if isinstance(payload, dict) else {}
    target = str(payload.get('target') or '').strip()
    x, y = payload.get('x'), payload.get('y')
    if not target and (x is None or y is None):
        return JSONResponse({'success': False, 'code': 'empty_target', 'correlation_id': cid,
                             'error': 'target required (or x/y)'}, status_code=400)
    try:
        monitor = int(payload.get('monitor') or 0)
    except (TypeError, ValueError):
        monitor = 0
    res = _uia().resolve(target=target or None, x=x, y=y, monitor=monitor)
    res = _uia_actions_mod.public_resolution(res)
    ok = res.get('backend') is not None
    _obs.inc('screen.uia.resolve', backend=res.get('backend') or 'none')
    _obs.emit('api.screen-auto.uia.resolve', 'uia resolve (dry-run) via api', correlation_id=cid,
              target=target or None, backend=res.get('backend'), code=res.get('code'))
    return JSONResponse({'success': ok, 'correlation_id': cid, 'dry_run': True,
                         'code': res.get('code'), 'resolution': res})


@router.post('/api/screen-auto/uia/action')
def s_screen_auto_uia_action(payload: dict, request: Request = None):
    """R-087: UIA-first действие через Gateway как capability screen.uia.<action> (WRITE → confirm, single-use token). Body: {action, params{target?,text?,keys?,dry_run?,...}, confirmation_token?}."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    action = str(payload.get('action') or '').strip().lower()
    if action not in _uia_actions_mod.UIA_ACTION_SPECS:
        return JSONResponse({'success': False, 'code': 'invalid_action', 'correlation_id': cid,
                             'error': 'unknown action: %r' % (payload.get('action'),),
                             'known': sorted('screen.uia.' + n for n in _uia_actions_mod.UIA_ACTION_SPECS)},
                            status_code=400)
    params = payload.get('params')
    params = params if isinstance(params, dict) else {}
    token = payload.get('confirmation_token') or None
    r = _unwrap(_exec_uia('screen.uia.' + action, params, token), cid)
    _obs.emit('api.screen-auto.uia.action', 'uia action via api', correlation_id=cid,
              action=action, status=r.get('status'), code=r.get('code'))
    return JSONResponse(r)


@router.post('/api/screen-auto/abort')
def s_screen_auto_abort(payload: dict, request: Request = None):
    """Fail-safe: установить abort-флаг — batch остановится между шагами, новые действия отклоняются."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    _auto().abort()
    _uia().abort()
    _obs.inc('screen.abort', amount=1)
    _obs.emit('api.screen-auto.abort', 'screen automation abort requested', level='warning', correlation_id=cid)
    return JSONResponse({'success': True, 'correlation_id': cid, 'aborted': True})


# ---------------------------------------------------------------------------
# Guardrails (lane23 SCREEN-GUARD, issue #148): R-088 / SCR-04 — whitelist/blacklist приложений и окон
# (по process name / window title), запрет на💯/injection в системные окна (UAC, Credential UI, пароли —
# эвристики AutomationId/Name/ClassName), политика в data/screen/guardrails.json (gitignored, envelope
# STORAGE_CONTRACT, fail-closed). Fail-closed: неизвестное приложение/окно → действие блокируется.
# Read-only: GET /api/screen-auto/guardrails, GET /api/screen-auto/guardrails/violations.
# Mutating (origin-guard SEC-01): POST /api/screen-auto/guardrails/check (pre-check; нарушения → OBS-01
# `screen.guardrails.violation` + journal), POST /api/screen-auto/guardrails/policy (обновление политики,
# atomic write, refuse overwrite при unknown schema_version).
# ---------------------------------------------------------------------------


@router.get('/api/screen-auto/guardrails')
def s_screen_auto_guardrails(request: Request):
    """R-088: read-only статус guardrails: policy (merged) + state файла data/screen/guardrails.json + violations (OBS-01)."""
    cid = _cid(request)
    st = _guardrails.status()
    _obs.emit('api.screen-auto.guardrails', 'read guardrails status', correlation_id=cid,
              path='/api/screen-auto/guardrails', state=st['state'], violations=st['violations']['total'])
    return JSONResponse({'success': True, 'correlation_id': cid, 'state': st['state'], 'error': st['error'],
                         'policy_path': st['policy_path'], 'policy': st['policy'],
                         'violations': st['violations'], 'defaults': st['defaults']})


@router.get('/api/screen-auto/guardrails/violations')
def s_screen_auto_guardrails_violations(request: Request, limit: int = 50):
    """R-088: read-only журнал нарушений guardrails: counters screen.guardrails.* + события OBS-01 (search=guardrails)."""
    cid = _cid(request)
    try:
        limit = max(1, min(int(limit), 200))
    except (TypeError, ValueError):
        limit = 50
    snap = _obs.snapshot_metrics()
    counters = {k: v for k, v in snap.get('counters', {}).items() if k.startswith('screen.guardrails.')}
    events = _obs.query(limit=limit, search='guardrails')
    _obs.emit('api.screen-auto.guardrails.violations', 'read guardrails violations', correlation_id=cid,
              path='/api/screen-auto/guardrails/violations', total=sum(counters.values()))
    return JSONResponse({'success': True, 'correlation_id': cid, 'counters': counters, 'violations': events})


@router.post('/api/screen-auto/guardrails/check')
def s_screen_auto_guardrails_check(payload: dict, request: Request = None):
    """R-088: pre-check действия против guardrails (fail-closed). Body: {action?, params?, context?{title?, process?, element?}} → verdict."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    payload = payload if isinstance(payload, dict) else {}
    action = str(payload.get('action') or '').strip() or None
    params = payload.get('params')
    params = params if isinstance(params, dict) else {}
    context = payload.get('context')
    context = context if isinstance(context, dict) else {}
    verdict = _guardrails.check_action(action, params, context=context, correlation_id=cid)
    verdict['correlation_id'] = cid
    _obs.emit('api.screen-auto.guardrails.check', 'guardrails check via api', correlation_id=cid,
              action=action, allowed=verdict['allowed'], reasons=len(verdict['reasons']))
    return JSONResponse({'success': True, 'correlation_id': cid, 'verdict': verdict})


@router.post('/api/screen-auto/guardrails/policy')
def s_screen_auto_guardrails_policy(payload: dict, request: Request = None):
    """R-088: mutating (origin-guard) обновление политики guardrails. Body: {policy: {...}} — merge с дефолтами, валидация, atomic save."""
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    cid = _cid(request)
    payload = payload if isinstance(payload, dict) else {}
    data = payload.get('policy')
    if not isinstance(data, dict):
        return JSONResponse({'success': False, 'code': 'invalid_params', 'correlation_id': cid,
                             'error': 'policy required (object)'}, status_code=400)
    errors = _guardrails.validate_policy(data)
    if errors:
        return JSONResponse({'success': False, 'code': 'invalid_policy', 'correlation_id': cid,
                             'errors': errors}, status_code=400)
    try:
        merged = _guardrails.save_policy(data)
    except _guardrails.GuardrailPolicyLocked as e:
        return JSONResponse({'success': False, 'code': 'policy_locked', 'correlation_id': cid,
                             'error': str(e)}, status_code=409)
    except ValueError as e:
        return JSONResponse({'success': False, 'code': 'invalid_policy', 'correlation_id': cid,
                             'error': str(e)}, status_code=400)
    st = _guardrails.status()
    _obs.emit('api.screen-auto.guardrails.policy', 'guardrails policy updated via api', level='warning',
              correlation_id=cid, enabled=merged['enabled'], unknown=merged['unknown'])
    return JSONResponse({'success': True, 'correlation_id': cid, 'policy': merged,
                         'policy_path': st['policy_path'], 'state': st['state']})
