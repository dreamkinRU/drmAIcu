# -*- coding: utf-8 -*-
"""core.quota — R-171 QUOTA-LEDGER (lane48, issue #197, Wave 9 v4.1+ §9.4).

SQLite-леджер data/quota/ledger.db (см. core/quota/ledger.py): usage(provider, model, window,
used_tokens, used_requests, reset_at) + cooldowns; запись из router/failover (usage после ответа,
429/Retry-After → counter+cooldown); hard-stop дневного бюджета из settings.json в router/matrix;
REST /api/quota/* (api/routes_quota.py); CLI `drmaicu usage` (cli.py).

Синглтон как в core/router/quota.py: get_ledger()/set_ledger()/configure()/reset();
тесты изолируются через configure(tmp_path) / set_ledger(...). Только runtime-хранилище
в data/quota/** (в .gitignore).
"""
import os
import threading

from .ledger import (CONFIRMATION_CAPABILITY, CONFIRMATION_PLUGIN, LEDGER_OWNER, LEDGER_SCHEMA_VERSION,
                     QuotaLedger, STATUS_OK, STATUS_UNAVAILABLE, WINDOWS)

__all__ = [
    'QuotaLedger', 'LEDGER_SCHEMA_VERSION', 'LEDGER_OWNER', 'WINDOWS',
    'STATUS_OK', 'STATUS_UNAVAILABLE', 'CONFIRMATION_PLUGIN', 'CONFIRMATION_CAPABILITY',
    'default_data_dir', 'configure', 'get_ledger', 'set_ledger', 'reset',
    'record_usage', 'record_rate_limit', 'check', 'summary', 'ledger_rows', 'reset_ledger', 'status',
]

_ledger = None
_lock = threading.Lock()
_data_dir = None
_kwargs = {}


def _base():
    return os.environ.get('DRMAICU_BASE') or os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))


def default_data_dir():
    if _data_dir:
        d = os.path.abspath(_data_dir)
        return d if os.path.basename(d) == 'quota' else os.path.join(d, 'data', 'quota')
    return os.path.join(_base(), 'data', 'quota')


def configure(data_dir=None, **ledger_kwargs):
    """Тесты/стартап: задать data dir (base или сам data/quota) + kwargs QuotaLedger (limits/settings_path/now_fn); сброс синглтона."""
    global _data_dir, _ledger, _kwargs
    with _lock:
        _data_dir = os.path.abspath(data_dir) if data_dir else None
        _kwargs = dict(ledger_kwargs)
        _ledger = None
        return default_data_dir()


def get_ledger():
    global _ledger
    with _lock:
        if _ledger is None:
            _ledger = QuotaLedger(default_data_dir(), **_kwargs)
        return _ledger


def set_ledger(ledger):
    """Тесты: подмена синглтона."""
    global _ledger
    with _lock:
        _ledger = ledger
        return _ledger


def reset():
    """Сброс синглтона (тесты)."""
    global _ledger
    with _lock:
        _ledger = None


def record_usage(provider, model='', tokens=0, requests=1, now=None, correlation_id=''):
    return get_ledger().record_usage(provider, model=model, tokens=tokens, requests=requests, now=now,
                                     correlation_id=correlation_id)


def record_rate_limit(provider, model='', retry_after_sec=None, reason='quota_429', now=None, correlation_id=''):
    return get_ledger().record_rate_limit(provider, model=model, retry_after_sec=retry_after_sec, reason=reason,
                                          now=now, correlation_id=correlation_id)


def check(provider, model=None, now=None):
    return get_ledger().check(provider, model=model, now=now)


def summary(provider=None, now=None):
    return get_ledger().summary(provider=provider, now=now)


def ledger_rows(limit=200, provider=None, window=None, current_only=False):
    return get_ledger().ledger_rows(limit=limit, provider=provider, window=window, current_only=current_only)


def reset_ledger(provider=None, model=None, now=None):
    return get_ledger().reset(provider=provider, model=model, now=now)


def status():
    return get_ledger().status()
