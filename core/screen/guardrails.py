# -*- coding: utf-8 -*-
"""core.screen.guardrails — lane23 SCREEN-GUARD (issue #148): R-088 / SCR-04 guardrails для экранных действий.

Политика guardrails хранится в `data/screen/guardrails.json` (runtime, .gitignore), STORAGE_CONTRACT §8.1
envelope (`guards.storage_envelope('core/screen', data, 1)` + `guards.atomic_write_json`), чтение fail-closed
(`guards.load_json_storage`: corrupt/unknown schema → default-политика, unknown='block').

- whitelist/blacklist приложений (по process name, напр. `chrome.exe`) и окон (по window title);
- запрет на💯/injection в системные окна (UAC, Credential UI, Windows Security, пароли) — эвристики
  по title/process (`system_windows.patterns`) и по AutomationId/Name/ClassName элемента (`sensitive.patterns`);
- fail-closed: неизвестное приложение/окно (не в whitelist, whitelist непуст; либо `unknown='block'` при пустом
  whitelist) → действие БЛОКИРУЕТСЯ, а не разрешается;
- нарушения логируются в OBS-01 (counter `screen.guardrails.violation:reason=...,action=...` + event
  `screen.guardrails.violation`) и в journal `data/screen/journal.jsonl` (`kind=guardrails_violation`, redaction SEC-02);
- R-089: `redact_element` — redaction sensitive-полей (пароли) в READ-контексте экрана (см. uia_audit.read_context).

Модуль stdlib-only на import (guards/core.obs/core.screen); enforcement вызывается из своих эндпоинтов
`api/routes_screen_auto.py` (`POST /api/screen-auto/guardrails/check`) — lane22 (uia_actions) подключает
`check_action` в пайплайн действий. REST изменения политики — mutating с origin-guard SEC-01.
"""
import os
import threading

import guards
from core import obs as _obs
from core import screen as _screen
from core.screen import gate as _gate

SCHEMA_VERSION = 1
POLICY_FILENAME = 'guardrails.json'
POLICY_OWNER = 'core/screen'

MAX_LIST_ITEMS = 200
MAX_ITEM_LEN = 200

# Системные окна: UAC / Credential UI / Windows Security / sign-in — туда нельзя ничего вводить/кликать.
DEFAULT_SYSTEM_WINDOW_PATTERNS = [
    'user account control',
    'windows security',
    'windows hello',
    'credential',
    'sign in',
    'do you want to allow',
    'authentication',
]

# Sensitive-поля (пароли, ключи, коды): эвристики по AutomationId/Name/ClassName элемента и по target-строке.
DEFAULT_SENSITIVE_PATTERNS = [
    'password',
    'passwd',
    'passphrase',
    'pwd',
    'credential',
    'secret',
    'api key',
    'apikey',
    'private key',
    'cvv',
    'card number',
    'security code',
    'pin code',
]

DEFAULT_DATA = {
    'enabled': True,
    'unknown': 'block',
    'apps': {'whitelist': [], 'blacklist': []},
    'windows': {'whitelist': [], 'blacklist': []},
    'system_windows': {'block': True, 'patterns': list(DEFAULT_SYSTEM_WINDOW_PATTERNS)},
    'sensitive': {'block': True, 'patterns': list(DEFAULT_SENSITIVE_PATTERNS)},
    'redact_values': True,
}

_POLICY_KEYS = {'enabled', 'unknown', 'apps', 'windows', 'system_windows', 'sensitive', 'redact_values'}
_LIST_KEYS = {'whitelist', 'blacklist'}
_BLOCK_KEYS = {'block', 'patterns'}


class GuardrailPolicyLocked(ValueError):
    """Fail-closed: существующий policy-файл с unknown schema_version — перезапись запрещена (no downgrade)."""


_LOCK = threading.RLock()


def _base(base_dir=None):
    return base_dir or _screen.SCREEN_DIR


def policy_path(base_dir=None):
    return os.path.join(_base(base_dir), POLICY_FILENAME)


def _norm_name(text):
    """Нормализация process name / exe: lower + collapse whitespace (точки сохраняются)."""
    return ' '.join(str(text or '').strip().lower().split())


def match_any(patterns, text):
    """
    -> совпавший pattern (str) или None. Substring/equality по нормализованному тексту:
    title/target — через gate.normalize (alnum+space), process name — через _norm_name."""
    raw = str(text or '').strip()
    if not raw or not patterns:
        return None
    t = _norm_name(raw) if ('.' in raw and ' ' not in raw) else _gate.normalize(raw)
    for p in patterns:
        pn = _norm_name(p) if ('.' in str(p) and ' ' not in str(p)) else _gate.normalize(p)
        if pn and (pn == t or pn in t):
            return str(p)
    return None


def _merge_defaults(data):
    merged = _screen._deep_merge(DEFAULT_DATA, data if isinstance(data, dict) else {})
    merged['apps'] = {k: sorted({str(x) for x in (merged.get('apps') or {}).get(k) or []})
                      for k in _LIST_KEYS}
    merged['windows'] = {k: sorted({str(x) for x in (merged.get('windows') or {}).get(k) or []})
                         for k in _LIST_KEYS}
    for key in ('system_windows', 'sensitive'):
        block = merged.get(key) or {}
        merged[key] = {'block': bool(block.get('block', True)),
                       'patterns': sorted({str(x) for x in block.get('patterns') or []})}
    merged['enabled'] = bool(merged.get('enabled', True))
    merged['unknown'] = 'allow' if merged.get('unknown') == 'allow' else 'block'
    merged['redact_values'] = bool(merged.get('redact_values', True))
    return merged


def load_policy_state(base_dir=None):
    """-> (policy dict, state, error): state = OK|MISSING|CORRUPT|UNKNOWN_SCHEMA. Fail-closed: не-OK → DEFAULT_DATA."""
    path = policy_path(base_dir)
    res = guards.load_json_storage(path, SCHEMA_VERSION)
    state = res.get('state') or 'MISSING'
    if state == 'OK' and isinstance(res.get('data'), dict):
        return _merge_defaults(res['data']), state, ''
    return _merge_defaults({}), state, res.get('error') or ''


def load_policy(base_dir=None):
    """Текущая политика (deep-merged с дефолтами). Corrupt/unknown schema → дефолты (fail-closed, unknown='block')."""
    policy, _state, _err = load_policy_state(base_dir)
    return policy


def validate_policy(data):
    """Валидация incoming policy (для REST). -> список ошибок (пустой = ок)."""
    errors = []
    if not isinstance(data, dict):
        return ['policy must be an object']
    for key in data:
        if key not in _POLICY_KEYS:
            errors.append('unknown key: %r' % (key,))
    if 'enabled' in data and not isinstance(data['enabled'], bool):
        errors.append('enabled must be bool')
    if 'redact_values' in data and not isinstance(data['redact_values'], bool):
        errors.append('redact_values must be bool')
    if 'unknown' in data and data['unknown'] not in ('block', 'allow'):
        errors.append("unknown must be 'block' or 'allow'")

    def _check_list_block(key, allowed):
        val = data.get(key)
        if val is None:
            return
        if not isinstance(val, dict):
            errors.append('%s must be an object' % key)
            return
        for k in val:
            if k not in allowed:
                errors.append('%s: unknown key %r' % (key, k))
        if 'block' in val and not isinstance(val['block'], bool):
            errors.append('%s.block must be bool' % key)
        for k in allowed - {'block'}:
            lst = val.get(k)
            if lst is None:
                continue
            if not isinstance(lst, list) or len(lst) > MAX_LIST_ITEMS:
                errors.append('%s.%s must be a list (<= %d)' % (key, k, MAX_LIST_ITEMS))
                continue
            for item in lst:
                if not isinstance(item, str) or not (1 <= len(item) <= MAX_ITEM_LEN):
                    errors.append('%s.%s: items must be non-empty strings (<= %d chars)' % (key, k, MAX_ITEM_LEN))
                    break

    _check_list_block('apps', _LIST_KEYS)
    _check_list_block('windows', _LIST_KEYS)
    _check_list_block('system_windows', _BLOCK_KEYS)
    _check_list_block('sensitive', _BLOCK_KEYS)
    return errors


def save_policy(data, base_dir=None):
    """
    Atomic save политики (envelope schema_version=1). Fail-closed: unknown schema существующего файла →
    GuardrailPolicyLocked (no downgrade, как guards.storage_write_guard). -> merged policy dict.
    """
    errors = validate_policy(data)
    if errors:
        raise ValueError('; '.join(errors))
    merged = _merge_defaults(data)
    path = policy_path(base_dir)
    with _LOCK:
        lock_err = guards.storage_write_guard(path, SCHEMA_VERSION)
        if lock_err:
            raise GuardrailPolicyLocked(lock_err)
        guards.atomic_write_json(path, guards.storage_envelope(POLICY_OWNER, merged, SCHEMA_VERSION))
    _screen.journal_append({'kind': 'guardrails_policy', 'updated': sorted(merged.keys())}, base_dir=_base(base_dir))
    _obs.inc('screen.guardrails.policy', result='updated')
    _obs.emit('screen.guardrails.policy', 'guardrails policy updated', level='warning',
              enabled=merged['enabled'], unknown=merged['unknown'],
              apps_wl=len(merged['apps']['whitelist']), windows_wl=len(merged['windows']['whitelist']))
    return merged


def is_system_window(title=None, process=None, policy=None):
    """-> совпавший pattern или None: системное окно (UAC/Credential UI/...), куда нельзя инжектить ввод."""
    policy = policy if policy is not None else load_policy()
    block = policy.get('system_windows') or {}
    if not block.get('block', True):
        return None
    patterns = block.get('patterns') or []
    return match_any(patterns, title) or match_any(patterns, process)


def is_sensitive_element(name=None, automation_id=None, class_name=None, policy=None):
    """-> совпавший pattern или None: sensitive-поле (пароль/ключ) по AutomationId/Name/ClassName."""
    policy = policy if policy is not None else load_policy()
    sens = policy.get('sensitive') or {}
    if not sens.get('block', True):
        return None
    patterns = sens.get('patterns') or []
    for field in (name, automation_id, class_name):
        hit = match_any(patterns, field)
        if hit:
            return hit
    return None


def redact_element(node, policy=None):
    """
    R-089 redaction UIA-ноды для READ-контекста: sensitive-поле (пароль/Credential) → name/automation_id '***',
    плюс SEC-02 redact_obj (секреты в текстах). -> node dict (+ 'sensitive': bool)."""
    policy = policy if policy is not None else load_policy()
    node = dict(node or {})
    hit = is_sensitive_element(node.get('name'), node.get('automation_id'), node.get('class_name'), policy)
    node['sensitive'] = bool(hit)
    if hit and policy.get('redact_values', True):
        node['name'] = '***'
        node['automation_id'] = '***'
    return _screen.redact_obj(node)


def _record_violation(reason, action=None, base_dir=None, correlation_id=None):
    action_label = str(action or 'check')[:40]
    _obs.inc('screen.guardrails.violation', reason=reason, action=action_label)
    _obs.emit('screen.guardrails.violation',
              'guardrails BLOCKED: %s (action=%s)' % (reason, action_label),
              level='warning', reason=reason, action=action_label,
              correlation_id=correlation_id or None)
    _screen.journal_append({'kind': 'guardrails_violation', 'reason': reason, 'action': action_label},
                           base_dir=_base(base_dir))


def check_target(action=None, target=None, window_title=None, process=None, element=None,
                 policy=None, base_dir=None, correlation_id=None):
    """
    Проверка цели действия против guardrails. -> verdict:
    {'allowed', 'action', 'target', 'reasons', 'checks', 'policy_enabled'}.
    Fail-closed: неизвестное приложение/окно → block ('app_unknown'/'window_unknown'/'app_not_whitelisted'/...).
    """
    policy = policy if policy is not None else load_policy(base_dir)
    action = str(action or '').strip() or None
    target = str(target or '').strip() or None
    window_title = str(window_title or '').strip() or None
    process = str(process or '').strip() or None
    checks = {}
    reasons = []
    if not policy.get('enabled', True):
        checks['enabled'] = 'guardrails_disabled'
        return {'allowed': True, 'action': action, 'target': target, 'reasons': [],
                'checks': checks, 'policy_enabled': False}

    sys_hit = is_system_window(window_title, process, policy)
    checks['system_window'] = ('system_window' if sys_hit else None)
    if sys_hit:
        reasons.append('system_window')

    apps = policy.get('apps') or {}
    app_wl, app_bl = apps.get('whitelist') or [], apps.get('blacklist') or []
    if match_any(app_bl, process):
        checks['app'] = 'app_blacklisted'
        reasons.append('app_blacklisted')
    elif not process:
        checks['app'] = 'app_unknown' if (app_wl or policy.get('unknown', 'block') != 'allow') else None
        if checks['app']:
            reasons.append(checks['app'])
    elif app_wl:
        checks['app'] = None if match_any(app_wl, process) else 'app_not_whitelisted'
        if checks['app']:
            reasons.append(checks['app'])
    else:
        checks['app'] = None if policy.get('unknown', 'block') == 'allow' else 'app_unknown'
        if checks['app']:
            reasons.append(checks['app'])

    wins = policy.get('windows') or {}
    win_wl, win_bl = wins.get('whitelist') or [], wins.get('blacklist') or []
    if match_any(win_bl, window_title):
        checks['window'] = 'window_blacklisted'
        reasons.append('window_blacklisted')
    elif not window_title:
        checks['window'] = 'window_unknown' if (win_wl or policy.get('unknown', 'block') != 'allow') else None
    elif win_wl:
        checks['window'] = None if match_any(win_wl, window_title) else 'window_not_whitelisted'
    else:
        checks['window'] = None if policy.get('unknown', 'block') == 'allow' else 'window_unknown'
    if checks['window']:
        reasons.append(checks['window'])

    sens = policy.get('sensitive') or {}
    if sens.get('block', True):
        if target and match_any(sens.get('patterns'), target):
            checks['sensitive'] = 'sensitive_target'
            reasons.append('sensitive_target')
        elif isinstance(element, dict):
            el_hit = is_sensitive_element(element.get('name'), element.get('automation_id'),
                                          element.get('class_name'), policy)
            checks['sensitive'] = 'sensitive_element' if el_hit else None
            if el_hit:
                reasons.append('sensitive_element')
        else:
            checks['sensitive'] = None
    else:
        checks['sensitive'] = None

    allowed = not reasons
    if not allowed:
        for r in reasons:
            _record_violation(r, action=action, base_dir=base_dir, correlation_id=correlation_id)
    _obs.inc('screen.guardrails.check', result='allowed' if allowed else 'blocked', action=action or 'check')
    return {'allowed': allowed, 'action': action, 'target': target, 'reasons': reasons,
            'checks': checks, 'policy_enabled': True}


def check_action(action=None, params=None, context=None, policy=None, base_dir=None, correlation_id=None):
    """
    Pre-check экранного действия (R-088): params — из capability screen.<action>; context —
    {'window_title'|'title', 'process'|'process_name', 'element': {name, automation_id, class_name}}
    (активное окно из READ-контекста, lane22). -> verdict check_target (+ 'params_errors' если action неизвестен).
    """
    params = params if isinstance(params, dict) else {}
    context = context if isinstance(context, dict) else {}
    target = params.get('target')
    window_title = context.get('window_title') or context.get('title')
    process = context.get('process') or context.get('process_name')
    element = context.get('element')
    if not window_title and isinstance(context.get('window'), dict):
        window_title = window_title or (context['window'].get('title'))
        process = process or (context['window'].get('process'))
    verdict = check_target(action=action, target=target, window_title=window_title, process=process,
                           element=element, policy=policy, base_dir=base_dir, correlation_id=correlation_id)
    from core.screen import automation as _automation
    known = set(_automation.ACTION_SPECS)
    try:
        from core.screen import uia_actions as _uia_actions  # lane22 R-087 / lane55 R-176 action types
        known |= set(_uia_actions.UIA_ACTION_SPECS)
    except Exception:
        pass
    if action and action not in known:
        verdict['reasons'] = list(verdict['reasons']) + ['unknown_action']
        verdict['allowed'] = False
    return verdict


def violation_summary():
    """{'total', 'by_reason'} из counters OBS-01 (screen.guardrails.violation:reason=...,action=...)."""
    snap = _obs.snapshot_metrics()
    by_reason = {}
    total = 0
    for key, value in (snap.get('counters') or {}).items():
        if not key.startswith('screen.guardrails.violation:'):
            continue
        total += int(value)
        for part in key.split(':', 1)[1].split(','):
            if part.startswith('reason='):
                reason = part[len('reason='):]
                by_reason[reason] = by_reason.get(reason, 0) + int(value)
    return {'total': total, 'by_reason': by_reason}


def status(base_dir=None):
    """Read-only статус: policy (merged), state файла, path, violations summary (OBS-01)."""
    policy, state, err = load_policy_state(base_dir)
    return {
        'policy': policy,
        'state': state,
        'error': err,
        'policy_path': os.path.relpath(policy_path(base_dir), _base(base_dir)),
        'violations': violation_summary(),
        'defaults': {'system_window_patterns': list(DEFAULT_SYSTEM_WINDOW_PATTERNS),
                     'sensitive_patterns': list(DEFAULT_SENSITIVE_PATTERNS)},
    }
