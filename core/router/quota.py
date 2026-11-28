# -*- coding: utf-8 -*-
"""core.router.quota — R-051 / LLM-ROUTER-02: cloud quota tracker per provider (ADR-12/ADR-16).

Дневные/часовые лимиты free-tier провайдеров (Groq 30k tok/h + 14.4k req/day, OpenRouter/Gemini/HF
free, Together), auto-refresh из rate-limit headers (ADR-16: x-ratelimit-*), hard-stop по daily
cost cap. НИКАКОГО silent fallback на paid: consume() при исчерпании — hard-stop
(ok=False, code='tokens_hour_exhausted'|'req_day_exhausted'|'daily_cost_cap_exceeded').

Секреты/API-ключи НЕ хранятся и НЕ логируются (только OS credential store, SEC-02) — в state
только счётчики/лимиты/заголовки-оценки. Персистентность: data/router/quota.json —
STORAGE_CONTRACT §8.1 envelope (owner 'core/router', schema_version=1, atomic replace,
fail closed на unknown schema — такой файл не перезаписывается).

Модуль stdlib-only на import.
"""
import os
import threading
import time
from datetime import datetime, timezone

from guards import atomic_write_json, load_json_storage, storage_envelope, storage_write_guard
from core import obs

QUOTA_SCHEMA_VERSION = 1
QUOTA_OWNER = 'core/router'

HOUR_SEC = 3600

PROVIDER_LIMITS = {
    'groq': {'tokens_hour': 30000, 'req_day': 14400, 'free': True},
    'openrouter': {'tokens_hour': None, 'req_day': 50, 'free': True},
    'gemini': {'tokens_hour': None, 'req_day': 1500, 'free': True},
    'huggingface': {'tokens_hour': None, 'req_day': None, 'free': True},
    'together': {'tokens_hour': None, 'req_day': None, 'free': False},
}

DEFAULT_DAILY_COST_CAP_USD = None

_HEADER_MAP = {
    'x-ratelimit-limit-requests': 'limit_requests',
    'x-ratelimit-remaining-requests': 'remaining_requests',
    'x-ratelimit-limit-tokens': 'limit_tokens',
    'x-ratelimit-remaining-tokens': 'remaining_tokens',
    'x-ratelimit-reset-requests': 'reset_requests_epoch',
    'x-ratelimit-reset-tokens': 'reset_tokens_epoch',
    'retry-after': 'retry_after_sec',
}


def _hour_window(now):
    return int(now // HOUR_SEC) * HOUR_SEC


def _day_key(now):
    return datetime.fromtimestamp(now, tz=timezone.utc).strftime('%Y-%m-%d')


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


class QuotaExceeded(Exception):
    """Hard-stop: .code ('tokens_hour_exhausted'|'req_day_exhausted'|'daily_cost_cap_exceeded'), .remaining."""

    def __init__(self, code, message, remaining=None):
        super().__init__(message)
        self.code = code
        self.remaining = remaining or {}


class QuotaTracker:
    """Per-provider quota state: hour/day windows + server header estimates + daily cost cap."""

    def __init__(self, data_dir, limits=None, daily_cost_cap_usd=None):
        self.data_dir = os.path.abspath(data_dir)
        os.makedirs(self.data_dir, exist_ok=True)
        self.quota_path = os.path.join(self.data_dir, 'quota.json')
        self.limits = dict(PROVIDER_LIMITS)
        if limits:
            for pid, lim in limits.items():
                base = dict(self.limits.get(pid, {}))
                base.update({k: v for k, v in lim.items() if v is not None or k in lim})
                self.limits[pid] = base
        self.daily_cost_cap_usd = daily_cost_cap_usd
        self._lock = threading.RLock()
        self._providers = {}
        self._load_error = ''
        self._load()

    # ---------------------------------------------------------- persistence

    def _load(self):
        res = load_json_storage(self.quota_path, QUOTA_SCHEMA_VERSION)
        if res['state'] == 'OK' and isinstance(res['data'], dict):
            providers = res['data'].get('providers')
            if isinstance(providers, dict):
                self._providers = {str(k): dict(v) for k, v in providers.items() if isinstance(v, dict)}
            self._load_error = ''
        elif res['state'] == 'MISSING':
            self._load_error = ''
        else:
            self._load_error = '%s: %s' % (res['state'], res.get('error', ''))

    def _save(self):
        guard_err = storage_write_guard(self.quota_path, QUOTA_SCHEMA_VERSION)
        if guard_err:
            self._load_error = (self._load_error + ' | ' if self._load_error else '') + guard_err
            return False
        payload = storage_envelope(QUOTA_OWNER, {'providers': self._providers}, QUOTA_SCHEMA_VERSION)
        atomic_write_json(self.quota_path, payload)
        return True

    # ---------------------------------------------------------- state helpers

    def _provider_state(self, provider, now):
        pid = str(provider or '')
        st = self._providers.setdefault(pid, {})
        hour = st.setdefault('hour', {})
        if hour.get('window') != _hour_window(now):
            hour['window'] = _hour_window(now)
            hour['tokens'] = 0
            hour['requests'] = 0
        day = st.setdefault('day', {})
        if day.get('date') != _day_key(now):
            day['date'] = _day_key(now)
            day['tokens'] = 0
            day['requests'] = 0
            day['cost_usd'] = 0.0
        return st, hour, day

    def limits_for(self, provider):
        pid = str(provider or '')
        lim = dict(self.limits.get(pid, {}))
        lim.setdefault('free', pid in PROVIDER_LIMITS and bool(PROVIDER_LIMITS[pid].get('free')))
        return lim

    # ---------------------------------------------------------- remaining

    def remaining(self, provider, now=None):
        """-> {'tokens_hour': int|None, 'req_day': int|None, 'daily_cost_cap_usd': float|None, used..., hard_stopped, reason, free}."""
        now = time.time() if now is None else float(now)
        pid = str(provider or '')
        with self._lock:
            st, hour, day = self._provider_state(pid, now)
            lim = self.limits_for(pid)
            headers = st.get('headers') if isinstance(st.get('headers'), dict) else {}
            tokens_hour_limit = lim.get('tokens_hour')
            req_day_limit = lim.get('req_day')
            cap = self.daily_cost_cap_usd
            if cap is None:
                cap = st.get('daily_cost_cap_usd')
            used_tokens_hour = int(hour.get('tokens', 0))
            used_req_day = int(day.get('requests', 0))
            used_cost_day = round(float(day.get('cost_usd', 0.0)), 6)
            rem_tokens = None if tokens_hour_limit is None else max(0, int(tokens_hour_limit) - used_tokens_hour)
            rem_req = None if req_day_limit is None else max(0, int(req_day_limit) - used_req_day)
            if headers.get('remaining_tokens') is not None and _num(headers.get('remaining_tokens')) is not None:
                h = int(_num(headers['remaining_tokens']))
                rem_tokens = h if rem_tokens is None else min(rem_tokens, max(0, h))
            if headers.get('remaining_requests') is not None and _num(headers.get('remaining_requests')) is not None:
                h = int(_num(headers['remaining_requests']))
                rem_req = h if rem_req is None else min(rem_req, max(0, h))
            hard_stopped = False
            reason = ''
            if rem_tokens is not None and rem_tokens <= 0:
                hard_stopped = True
                reason = 'tokens_hour_exhausted'
            elif rem_req is not None and rem_req <= 0:
                hard_stopped = True
                reason = 'req_day_exhausted'
            elif cap is not None and used_cost_day >= float(cap):
                hard_stopped = True
                reason = 'daily_cost_cap_exceeded'
            return {
                'provider': pid,
                'tokens_hour': rem_tokens,
                'req_day': rem_req,
                'daily_cost_cap_usd': None if cap is None else round(float(cap), 6),
                'used_tokens_hour': used_tokens_hour,
                'used_req_day': used_req_day,
                'used_cost_day_usd': used_cost_day,
                'hour_window': hour.get('window'),
                'day': day.get('date'),
                'free': bool(lim.get('free', False)),
                'hard_stopped': hard_stopped,
                'reason': reason,
                'limits': {'tokens_hour': tokens_hour_limit, 'req_day': req_day_limit},
                'load_error': self._load_error,
            }

    def remaining_all(self, now=None):
        now = time.time() if now is None else float(now)
        with self._lock:
            pids = sorted(set(self._providers) | set(self.limits))
        return [self.remaining(pid, now=now) for pid in pids]

    # ---------------------------------------------------------- consume (hard-stop)

    def consume(self, provider, tokens, cost_usd=0.0, now=None, request=True):
        """Hard-stop семантика: при исчерпании лимита — ok=False + code, счётчики НЕ списываются.

        -> {'ok': bool, 'code': 'ok'|..., 'remaining': {...}, 'saved': bool}.
        """
        now = time.time() if now is None else float(now)
        pid = str(provider or '')
        tokens = max(0, int(tokens or 0))
        cost_usd = max(0.0, float(cost_usd or 0.0))
        with self._lock:
            rem = self.remaining(pid, now=now)
            if rem['hard_stopped']:
                code = rem['reason']
            else:
                code = 'ok'
                lim = self.limits_for(pid)
                th = lim.get('tokens_hour')
                rd = lim.get('req_day')
                cap = self.daily_cost_cap_usd if self.daily_cost_cap_usd is not None else rem['daily_cost_cap_usd']
                if th is not None and rem['used_tokens_hour'] + tokens > int(th):
                    code = 'tokens_hour_exhausted'
                elif rd is not None and rem['used_req_day'] + (1 if request else 0) > int(rd):
                    code = 'req_day_exhausted'
                elif cap is not None and rem['used_cost_day_usd'] + cost_usd > float(cap) + 1e-9:
                    code = 'daily_cost_cap_exceeded'
            if code != 'ok':
                rem = dict(rem)
                rem['hard_stopped'] = True
                rem['reason'] = code
                try:
                    obs.inc('router.quota.hard_stop', provider=pid, code=code)
                    obs.emit('router.quota.hard_stop', 'hard-stop %s: %s (used tokens_hour=%d req_day=%d cost_day=$%.4f)' % (
                        pid, code, rem['used_tokens_hour'], rem['used_req_day'], rem['used_cost_day_usd']),
                        level='warning', provider=pid, code=code,
                        used_tokens_hour=rem['used_tokens_hour'], used_req_day=rem['used_req_day'])
                except Exception:
                    pass
                return {'ok': False, 'code': code, 'remaining': rem, 'saved': False, 'load_error': self._load_error}
            st, hour, day = self._provider_state(pid, now)
            hour['tokens'] = int(hour.get('tokens', 0)) + tokens
            day['tokens'] = int(day.get('tokens', 0)) + tokens
            if request:
                hour['requests'] = int(hour.get('requests', 0)) + 1
                day['requests'] = int(day.get('requests', 0)) + 1
            day['cost_usd'] = round(float(day.get('cost_usd', 0.0)) + cost_usd, 6)
            saved = self._save()
            rem_after = self.remaining(pid, now=now)
        try:
            obs.inc('router.quota.consume', provider=pid)
            obs.gauge('router.quota.burn_tokens_per_hour.%s' % pid, int(hour.get('tokens', 0)))
            obs.emit('router.quota.consume', 'consume %s tokens=%d cost=$%.6f -> tokens_hour left=%s req_day left=%s' % (
                pid, tokens, cost_usd, rem_after['tokens_hour'], rem_after['req_day']),
                level='info', provider=pid, tokens=tokens, cost_usd=cost_usd,
                tokens_hour_left=rem_after['tokens_hour'], req_day_left=rem_after['req_day'])
        except Exception:
            pass
        return {'ok': True, 'code': 'ok', 'remaining': rem_after, 'saved': saved, 'load_error': self._load_error}

    def try_consume(self, provider, tokens, cost_usd=0.0, now=None):
        """Исключение-вариант hard-stop (для engine-failover): бросает QuotaExceeded."""
        res = self.consume(provider, tokens, cost_usd=cost_usd, now=now)
        if not res['ok']:
            raise QuotaExceeded(res['code'], 'quota hard-stop: %s %s' % (provider, res['code']), remaining=res['remaining'])
        return res

    # ---------------------------------------------------------- headers (ADR-16)

    def apply_headers(self, provider, headers, now=None):
        """Auto-refresh из rate-limit headers ответа провайдера (ADR-16). Только оценки, без секретов."""
        now = time.time() if now is None else float(now)
        pid = str(provider or '')
        parsed = {}
        for k, v in (headers or {}).items():
            lk = str(k).lower()
            if lk in _HEADER_MAP:
                n = _num(v)
                parsed[_HEADER_MAP[lk]] = n if n is not None else str(v)
        with self._lock:
            st, _, _ = self._provider_state(pid, now)
            snap = st.setdefault('headers', {})
            snap.update(parsed)
            snap['ts'] = now
            saved = self._save()
            rem = self.remaining(pid, now=now)
        try:
            obs.emit('router.quota.headers', 'headers %s refreshed (%d keys)' % (pid, len(parsed)),
                     level='info', provider=pid, keys=len(parsed))
        except Exception:
            pass
        return {'ok': True, 'parsed': len(parsed), 'saved': saved, 'remaining': rem}

    # ---------------------------------------------------------- reset / views

    def reset(self, provider=None, now=None):
        with self._lock:
            if provider:
                self._providers.pop(str(provider), None)
            else:
                self._providers = {}
            saved = self._save()
        try:
            obs.emit('router.quota.reset', 'reset quota state provider=%s' % (provider or 'all'), level='info')
        except Exception:
            pass
        return {'ok': True, 'saved': saved, 'provider': provider or 'all'}

    def snapshot(self, now=None):
        now = time.time() if now is None else float(now)
        with self._lock:
            return {'providers': {pid: dict(st) for pid, st in self._providers.items()},
                    'limits': {pid: dict(lim) for pid, lim in self.limits.items()},
                    'daily_cost_cap_usd': self.daily_cost_cap_usd,
                    'load_error': self._load_error}

    def configure(self, data_dir=None, limits=None, daily_cost_cap_usd=None):
        """Смена data_dir (тесты; base или сам router-dir) и/или лимитов; пересоздаёт state на новом пути."""
        with self._lock:
            if limits:
                for pid, lim in limits.items():
                    base = dict(self.limits.get(pid, {}))
                    base.update(lim)
                    self.limits[pid] = base
            if daily_cost_cap_usd is not None:
                self.daily_cost_cap_usd = daily_cost_cap_usd
            if data_dir:
                d = os.path.abspath(data_dir)
                if os.path.basename(d) != 'router':
                    d = os.path.join(d, 'data', 'router')
                self.data_dir = d
                os.makedirs(self.data_dir, exist_ok=True)
                self.quota_path = os.path.join(self.data_dir, 'quota.json')
                self._providers = {}
                self._load_error = ''
                self._load()


_tracker = None
_tracker_lock = threading.Lock()
_data_dir = None


def default_data_dir():
    if _data_dir:
        d = os.path.abspath(_data_dir)
        return d if os.path.basename(d) == 'router' else os.path.join(d, 'data', 'router')
    from .matrix import _default_base
    return os.path.join(_default_base(), 'data', 'router')


def configure(data_dir=None, limits=None, daily_cost_cap_usd=None):
    global _data_dir, _tracker
    with _tracker_lock:
        _data_dir = os.path.abspath(data_dir) if data_dir else None
        _tracker = None
        return default_data_dir()


def get_quota_tracker():
    global _tracker
    with _tracker_lock:
        if _tracker is None:
            _tracker = QuotaTracker(default_data_dir())
        return _tracker


def set_quota_tracker(t):
    global _tracker
    with _tracker_lock:
        _tracker = t
        return _tracker


def reset():
    global _tracker
    with _tracker_lock:
        _tracker = None


def remaining(provider, now=None):
    return get_quota_tracker().remaining(provider, now=now)


def consume(provider, tokens, cost_usd=0.0, now=None):
    return get_quota_tracker().consume(provider, tokens, cost_usd=cost_usd, now=now)
