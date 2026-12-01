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

R-090 (lane19 QUOTA-AUDIT, issue #144, QUOTA-01): аудит лимитов/ошибок провайдеров —
`classify_response()` (единый разбор 429/401/402/quota/rate-limit из HTTP-ответа: status + body +
headers Retry-After / x-ratelimit-*; класс `quota_exhausted|auth_failed|rate_limited|server_error|unknown`;
fail-closed: неизвестная ошибка НЕ считается quota) + `record_error()`/`error_audit()` —
daily/weekly счётчики, окна (UTC day / ISO week), источник (source) в state `providers.<pid>.audit`.
Никаких внешних вызовов: запись по recorded ответам/логам.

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

# ---------------------------------------------------------------- R-090 QUOTA-AUDIT (lane19, issue #144)

ERROR_QUOTA_EXHAUSTED = 'quota_exhausted'
ERROR_AUTH_FAILED = 'auth_failed'
ERROR_RATE_LIMITED = 'rate_limited'
ERROR_SERVER_ERROR = 'server_error'
ERROR_UNKNOWN = 'unknown'

ERROR_CLASSES = (ERROR_QUOTA_EXHAUSTED, ERROR_AUTH_FAILED, ERROR_RATE_LIMITED, ERROR_SERVER_ERROR, ERROR_UNKNOWN)

#: классы, считающиеся quota/limit; fail-closed: ERROR_UNKNOWN НЕ входит (неизвестная ошибка != quota)
QUOTA_ERROR_CLASSES = frozenset({ERROR_QUOTA_EXHAUSTED, ERROR_RATE_LIMITED})

_QUOTA_TEXT_PATTERNS = ('insufficient_quota', 'quota_exceeded', 'quota exhausted', 'quota exceeded',
                        'quota limit', 'daily quota', 'monthly quota', 'out of quota', 'quota',
                        'payment required', 'billing', 'out of credits')
_RATE_TEXT_PATTERNS = ('rate limit', 'rate_limit', 'ratelimit', 'too many requests', '429')
_AUTH_TEXT_PATTERNS = ('unauthorized', 'invalid api key', 'invalid_api_key', 'authentication', 'forbidden', 'api key', '401', '403')


def _has_any(text, patterns):
    return any(p in text for p in patterns)


def _headers_lower(headers):
    return {str(k).lower(): str(v) for k, v in (headers or {}).items()}


def _body_text(body):
    """Текст ошибки из body ответа: dict (error.message/code/type, message/detail/...), str, list."""
    if body is None:
        return ''
    if isinstance(body, dict):
        parts = []
        err = body.get('error')
        if isinstance(err, dict):
            for k in ('message', 'code', 'type', 'status'):
                if err.get(k) is not None:
                    parts.append(str(err[k]))
        elif err is not None:
            parts.append(str(err))
        for k in ('message', 'detail', 'msg', 'description', 'code'):
            v = body.get(k)
            if isinstance(v, str):
                parts.append(v)
        return ' '.join(parts)
    if isinstance(body, (list, tuple)):
        return ' '.join(_body_text(x) for x in body)
    return str(body)


def _first_num(hdrs, keys):
    for k in keys:
        if k in hdrs:
            n = _num(hdrs[k])
            if n is not None:
                return int(n) if float(n).is_integer() else round(float(n), 3)
    return None


def _parse_retry_after_sec(hdrs):
    return _first_num(hdrs, ('retry-after', 'retry-after-seconds', 'x-ratelimit-reset-seconds'))


def _parse_ratelimit_hint(hdrs):
    """x-ratelimit-* / Retry-After -> {'remaining','limit','reset_sec'}; None, если заголовков нет.

    Только числовые оценки — raw-значения заголовков (в т.ч. Authorization) НЕ сохраняются (SEC-02).
    """
    out = {
        'remaining': _first_num(hdrs, ('x-ratelimit-remaining', 'x-ratelimit-remaining-requests', 'x-ratelimit-remaining-tokens')),
        'limit': _first_num(hdrs, ('x-ratelimit-limit', 'x-ratelimit-limit-requests', 'x-ratelimit-limit-tokens')),
        'reset_sec': _first_num(hdrs, ('x-ratelimit-reset', 'x-ratelimit-reset-requests', 'x-ratelimit-reset-tokens', 'x-ratelimit-reset-seconds')),
    }
    if all(v is None for v in out.values()) and 'retry-after' not in hdrs:
        return None
    return out


def classify_response(status_code=None, headers=None, body=None, error=None):
    """R-090: единый разбор recorded HTTP-ответа провайдера -> класс ошибки.

    Источники: status code, body (error.message/code/...), headers (Retry-After, x-ratelimit-*), error text.
    -> {'class': quota_exhausted|auth_failed|rate_limited|server_error|unknown, 'is_quota', 'status_code',
        'retry_after_sec', 'rate_limit', 'detail'}.
    Fail-closed: неизвестная ошибка -> 'unknown', is_quota=False (НЕ считается quota).
    """
    hdrs = _headers_lower(headers)
    text = ('%s %s' % (_body_text(body), error or '')).strip().lower()
    try:
        code = int(status_code) if status_code is not None else None
    except (TypeError, ValueError):
        code = None
    retry_after = _parse_retry_after_sec(hdrs)
    rl = _parse_ratelimit_hint(hdrs)
    if code == 429:
        cls = ERROR_QUOTA_EXHAUSTED if _has_any(text, _QUOTA_TEXT_PATTERNS) else ERROR_RATE_LIMITED
    elif code in (401, 403):
        cls = ERROR_AUTH_FAILED
    elif code == 402:
        cls = ERROR_QUOTA_EXHAUSTED
    elif code is not None and 500 <= code < 600:
        cls = ERROR_SERVER_ERROR
    elif _has_any(text, _QUOTA_TEXT_PATTERNS):
        cls = ERROR_QUOTA_EXHAUSTED
    elif _has_any(text, _RATE_TEXT_PATTERNS):
        cls = ERROR_RATE_LIMITED
    elif _has_any(text, _AUTH_TEXT_PATTERNS):
        cls = ERROR_AUTH_FAILED
    elif rl is not None and rl.get('remaining') == 0:
        cls = ERROR_RATE_LIMITED
    else:
        cls = ERROR_UNKNOWN
    detail = ' '.join(text.split())[:200]
    try:
        detail = obs._redact(detail)
    except Exception:
        pass
    return {'class': cls, 'is_quota': cls in QUOTA_ERROR_CLASSES, 'status_code': code,
            'retry_after_sec': retry_after, 'rate_limit': rl, 'detail': detail}


def _hour_window(now):
    return int(now // HOUR_SEC) * HOUR_SEC


def _day_key(now):
    return datetime.fromtimestamp(now, tz=timezone.utc).strftime('%Y-%m-%d')


def _week_key(now):
    return datetime.fromtimestamp(now, tz=timezone.utc).strftime('%G-W%V')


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
                'audit': self._audit_view(pid, now),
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
            if rem.get('hard_stopped'):  # R-183: алерт при исчерпании free-tier, обнаруженном из headers (ADR-16)
                code = str(rem.get('reason') or 'exhausted')
                obs.inc('router.quota.hard_stop', provider=pid, code=code)
                obs.emit('router.quota.hard_stop', 'hard-stop %s: %s (via rate-limit headers)' % (pid, code),
                         level='warning', provider=pid, code=code)
        except Exception:
            pass
        return {'ok': True, 'parsed': len(parsed), 'saved': saved, 'remaining': rem}

    # ---------------------------------------------------------- R-090 error audit (QUOTA-01, lane19 issue #144)

    def _audit_state(self, provider, now):
        """State аудита per provider: providers.<pid>.audit {total, by_class, sources, last, day{date,...}, week{week,...}}.

        Окна: day = UTC date, week = ISO week; при смене окна счётчики окна сбрасываются.
        """
        pid = str(provider or '')
        st = self._providers.setdefault(pid, {})
        au = st.setdefault('audit', {})
        day_key = _day_key(now)
        d = au.setdefault('day', {})
        if d.get('date') != day_key:
            d['date'] = day_key
            d['total'] = 0
            d['quota_events'] = 0
            d['by_class'] = {}
        week_key = _week_key(now)
        w = au.setdefault('week', {})
        if w.get('week') != week_key:
            w['week'] = week_key
            w['total'] = 0
            w['quota_events'] = 0
            w['by_class'] = {}
        au.setdefault('total', 0)
        au.setdefault('by_class', {})
        au.setdefault('sources', {})
        au.setdefault('last', None)
        return st, au, d, w

    def record_error(self, provider, status_code=None, headers=None, body=None, error=None, source='', now=None):
        """R-090: записать recorded ошибку/лимит провайдера (без сетевых вызовов — по ответам/логам).

        Классификация — classify_response(); daily/weekly счётчики + окно + источник в state (quota.json).
        Fail-closed: unknown НЕ считается quota. Секреты не сохраняются (только класс/status/числовые rate-limit оценки, detail redacted).
        -> {'ok', 'provider', 'class', 'is_quota', 'status_code', 'retry_after_sec', 'source', 'saved', 'audit', 'load_error'}.
        """
        now = time.time() if now is None else float(now)
        pid = str(provider or '')
        cls = classify_response(status_code=status_code, headers=headers, body=body, error=error)
        src = str(source or 'unknown')[:40]
        c = cls['class']
        with self._lock:
            _, au, d, w = self._audit_state(pid, now)
            au['total'] = int(au.get('total', 0)) + 1
            au['by_class'][c] = int(au.get('by_class', {}).get(c, 0)) + 1
            for win in (d, w):
                win['total'] = int(win.get('total', 0)) + 1
                bc = win.setdefault('by_class', {})
                bc[c] = int(bc.get(c, 0)) + 1
                if cls['is_quota']:
                    win['quota_events'] = int(win.get('quota_events', 0)) + 1
            au['sources'][src] = int(au.get('sources', {}).get(src, 0)) + 1
            au['last'] = {'ts': now, 'class': c, 'status_code': cls['status_code'], 'is_quota': cls['is_quota'],
                          'retry_after_sec': cls['retry_after_sec'], 'source': src, 'detail': cls['detail'][:200]}
            saved = self._save()
            view = self._audit_view(pid, now)
        try:
            obs.inc('router.quota.error', provider=pid, **{'class': c})
            obs.emit('router.quota.error', 'provider error %s: class=%s status=%s is_quota=%s source=%s retry_after=%s' % (
                pid, c, cls['status_code'], cls['is_quota'], src, cls['retry_after_sec']),
                level='warning' if cls['is_quota'] else 'info', provider=pid, status_code=cls['status_code'],
                err_class=c, is_quota=cls['is_quota'], source=src, retry_after_sec=cls['retry_after_sec'])
        except Exception:
            pass
        return {'ok': True, 'provider': pid, 'class': c, 'is_quota': cls['is_quota'],
                'status_code': cls['status_code'], 'retry_after_sec': cls['retry_after_sec'],
                'source': src, 'saved': saved, 'audit': view, 'load_error': self._load_error}

    def _audit_view(self, pid, now):
        with self._lock:
            _, au, d, w = self._audit_state(pid, now)
            last = au.get('last')
            return {'provider': pid,
                    'total': int(au.get('total', 0)),
                    'by_class': dict(au.get('by_class', {})),
                    'sources': dict(au.get('sources', {})),
                    'last': dict(last) if isinstance(last, dict) else None,
                    'day': {'date': d.get('date'), 'total': int(d.get('total', 0)),
                            'quota_events': int(d.get('quota_events', 0)), 'by_class': dict(d.get('by_class', {}))},
                    'week': {'week': w.get('week'), 'total': int(w.get('total', 0)),
                             'quota_events': int(w.get('quota_events', 0)), 'by_class': dict(w.get('by_class', {}))},
                    'load_error': self._load_error}

    def error_audit(self, provider=None, now=None):
        """R-090 view: аудит ошибок/лимитов одного провайдера или всех известных (limit/tracker)."""
        now = time.time() if now is None else float(now)
        if provider:
            return self._audit_view(str(provider), now)
        with self._lock:
            pids = sorted(set(self._providers) | set(self.limits))
        return [self._audit_view(pid, now) for pid in pids]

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


def record_error(provider, status_code=None, headers=None, body=None, error=None, source='', now=None):
    """R-090: module-level record_error -> QuotaTracker.record_error (см. выше)."""
    return get_quota_tracker().record_error(provider, status_code=status_code, headers=headers, body=body,
                                            error=error, source=source, now=now)


def error_audit(provider=None, now=None):
    """R-090: module-level error_audit -> QuotaTracker.error_audit (view всех или одного провайдера)."""
    return get_quota_tracker().error_audit(provider, now=now)
